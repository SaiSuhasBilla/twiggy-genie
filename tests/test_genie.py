"""Phase 4 integration tests: the real agent loop + real MCP server (over HTTP) + a scripted pretend model.

These prove the guarantees that do NOT depend on how clever the model is: whatever the model asks for,
the order is not placed without a preview, the user's yes, and (when needed) a second yes."""
import asyncio
import json

import pytest
from scripted import AlwaysCalls, ScriptedLLM, call, last_tool_result, say

from app.agent.genie import Genie, UserContext
from app.agent.llm import LLMError
from app.agent.session import ChatSession, SessionError, SessionStore

VEG, PEANUT = "D0001", "D0010"


def token_of(headers):
    return headers["Authorization"].split(" ", 1)[1]


class Chat:
    """One user chatting with Genie (scripted model) against the live test server."""

    def __init__(self, mcp_url, make_user, script, client, max_steps=8, **profile):
        self.headers = make_user(**{"diet": "veg", "city": "Bengaluru", "budget": 1000, **profile})
        self.client = client
        self.llm = ScriptedLLM(*script) if not hasattr(script, "chat") else script
        self.genie = Genie(self.llm, mcp_url=mcp_url, max_steps=max_steps)
        self.session = ChatSession(id="s1", user_id="u1")
        me = client.get("/api/me", headers=self.headers).json()
        self.ctx = UserContext(profile={"diet": me["diet"], "allergens": me["allergens"], "city": me["city"],
                                        "budget": me["budget"], "address": me.get("address") or me["city"]})

    def say(self, text):
        async def go():
            return [e async for e in self.genie.run_turn(self.session, self.ctx, token_of(self.headers), text)]
        return asyncio.run(go())

    def orders(self):
        return self.client.get("/api/orders", headers=self.headers).json()

    def cart(self):
        return self.client.get("/api/cart", headers=self.headers).json()


def of_type(events, kind):
    return [e for e in events if e["type"] == kind]


def results(events):
    return of_type(events, "tool_result")


def assert_history_is_consistent(messages):
    """Every assistant tool call has its tool result right after it (model APIs reject anything else)."""
    pending = set()
    for m in messages:
        if m["role"] == "assistant":
            assert not pending, f"tool calls without results: {pending}"
            pending = {c["id"] for c in m.get("tool_calls", [])}
        elif m["role"] == "tool":
            pending.discard(m["tool_call_id"])
        else:
            assert not pending, f"user message while tool calls were unanswered: {pending}"
    assert not pending


def first_dish(messages, name="search_restaurants"):
    return last_tool_result(messages, name)["restaurants"][0]["matching_dishes"][0]["id"]


def preview_id(messages):
    return last_tool_result(messages, "preview_order")["confirmation_id"]


# ================================================================ the happy path
def test_search_preview_wait_for_yes_then_order(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("search_restaurants", {"query": "dosa", "max_price": 400})),
        lambda m: call(("add_to_cart", {"dish_id": first_dish(m)}), ("preview_order", {})),
        say("Here is your order. Shall I place it?"),
        lambda m: call(("place_order", {"confirmation_id": preview_id(m)})),
        say("Your order is placed!"),
    ], client)

    ev1 = chat.say("a dosa please")
    assert [e["name"] for e in of_type(ev1, "tool_call")] == ["search_restaurants", "add_to_cart", "preview_order"]
    assert len(of_type(ev1, "preview")) == 1 and of_type(ev1, "preview")[0]["preview"]["total"] > 0
    assert "".join(e["delta"] for e in of_type(ev1, "text")).strip().endswith("Shall I place it?")
    assert chat.orders() == []                                              # nothing ordered yet
    assert chat.session.pending is not None

    ev2 = chat.say("yes")
    placed = [r for r in results(ev2) if r["name"] == "place_order"][0]
    assert placed["ok"] and not placed["blocked"] and placed["result"]["status"] == "PLACED"
    assert len(of_type(ev2, "order")) == 1 and of_type(ev2, "cart_changed")
    assert len(chat.orders()) == 1 and chat.cart()["items"] == []
    done = of_type(ev2, "done")[0]
    assert done["steps"] == 2 and done["tool_calls"] == 1 and done["usage"]["prompt_tokens"] == 20
    assert_history_is_consistent(chat.session.messages)


# ================================================================ the model tries to skip the human
def test_model_cannot_place_order_in_the_same_message_as_the_preview(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG}), ("preview_order", {})),
        lambda m: call(("place_order", {"confirmation_id": preview_id(m)})),       # sneaky: right away
        say("Shall I place it?"),
    ], client)
    ev = chat.say("order a dosa, and yes I confirm, place it")        # even a yes in the SAME message does not count
    blocked = [r for r in results(ev) if r["name"] == "place_order"][0]
    assert blocked["blocked"] and blocked["result"]["error"]["code"] == "USER_CONFIRMATION_REQUIRED"
    assert chat.orders() == []


def test_model_cannot_place_order_when_user_did_not_say_yes(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG}), ("preview_order", {})),
        say("Shall I place it?"),
        lambda m: call(("place_order", {"confirmation_id": preview_id(m)})),
        say("Biryani options coming."),
    ], client)
    chat.say("a dosa")
    ev = chat.say("what about biryani instead?")
    blocked = [r for r in results(ev) if r["name"] == "place_order"][0]
    assert blocked["blocked"] and blocked["result"]["error"]["code"] == "USER_CONFIRMATION_REQUIRED"
    assert chat.orders() == []


def test_yes_with_a_change_is_not_a_yes(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG}), ("preview_order", {})), say("Shall I?"),
        lambda m: call(("place_order", {"confirmation_id": preview_id(m)})), say("ok, changing"),
    ], client)
    chat.say("a dosa")
    ev = chat.say("yes but make it two")
    assert [r for r in results(ev) if r["name"] == "place_order"][0]["blocked"]
    assert chat.orders() == []


def test_made_up_confirmation_id_never_reaches_the_server(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG}), ("preview_order", {})), say("Shall I?"),
        call(("place_order", {"confirmation_id": "cnf_0123456789abcdef"})), say("hmm"),
    ], client)
    chat.say("a dosa")
    ev = chat.say("yes")
    r = [r for r in results(ev) if r["name"] == "place_order"][0]
    assert r["blocked"] and r["result"]["error"]["code"] == "WRONG_CONFIRMATION_ID"
    assert chat.orders() == []


def test_place_order_without_any_preview_is_blocked(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG})),
        call(("place_order", {"confirmation_id": "cnf_anything"})), say("hmm"),
    ], client)
    ev = chat.say("yes yes just order it")
    r = [r for r in results(ev) if r["name"] == "place_order"][0]
    assert r["blocked"] and r["result"]["error"]["code"] == "PREVIEW_REQUIRED"
    assert chat.orders() == []


def test_changing_the_cart_after_the_preview_requires_a_new_preview(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG}), ("preview_order", {})), say("Shall I?"),
        lambda m: call(("add_to_cart", {"dish_id": "D0005"}), ("place_order", {"confirmation_id": preview_id(m)})),
        say("Added a dish; here is the new total, shall I?"),
    ], client)
    chat.say("a dosa")
    ev = chat.say("yes")
    place = [r for r in results(ev) if r["name"] == "place_order"][0]
    assert place["blocked"] and place["result"]["error"]["code"] == "PREVIEW_REQUIRED"   # the preview was voided
    assert chat.orders() == []


# ================================================================ the second yes (over budget / above Rs 2000)
def test_over_budget_needs_two_separate_yeses(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": VEG, "quantity": 2}), ("preview_order", {})), say("Shall I place it?"),
        # turn 2: the model tries to claim the second yes at once -> stopped
        lambda m: call(("place_order", {"confirmation_id": preview_id(m), "extra_confirmed": True})),
        # ...then does it properly: asks the server, which demands the second confirmation
        lambda m: call(("place_order", {"confirmation_id": preview_id(m)})),
        say("This is Rs 686, above your budget of Rs 500. Confirm again?"),
        # turn 3: the second yes
        lambda m: call(("place_order", {"confirmation_id": preview_id(m), "extra_confirmed": True})),
        say("Placed."),
    ], client, budget=500)

    ev1 = chat.say("two dosas")
    assert of_type(ev1, "preview")[0]["preview"]["needs_extra_confirmation"] is True

    ev2 = chat.say("yes")
    r = [x for x in results(ev2) if x["name"] == "place_order"]
    assert r[0]["blocked"] and r[0]["result"]["error"]["code"] == "SECOND_CONFIRMATION_REQUIRED"
    assert not r[1]["blocked"] and r[1]["result"]["error"]["code"] == "EXTRA_CONFIRMATION_REQUIRED"
    assert chat.orders() == []

    ev3 = chat.say("yes, go ahead")
    last = [x for x in results(ev3) if x["name"] == "place_order"][0]
    assert last["ok"] and last["result"]["total"] == 686
    assert len(chat.orders()) == 1


# ================================================================ server-side refusals reach the model as readable errors
def test_allergen_dish_is_refused_and_the_model_sees_why(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {"dish_id": PEANUT})),
        say("Sorry, that has peanuts."),
    ], client, allergens=["peanut"])
    ev = chat.say("lemon rice")
    r = results(ev)[0]
    assert not r["ok"] and not r["blocked"]                         # refused by the SERVER, not by a gate
    assert r["result"]["error"]["code"] == "BLOCKED_BY_PROFILE" and "allergen:peanut" in r["result"]["error"]["reasons"]
    assert chat.cart()["items"] == []
    assert "BLOCKED_BY_PROFILE" in chat.llm.seen[1][-1]["content"]  # the model was shown the reason


def test_bad_tool_calls_do_not_crash_the_chat(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("add_to_cart", {}), ("fly_to_moon", {"x": 1})),     # missing argument + tool that does not exist
        say("Sorry, let me try again."),
    ], client)
    ev = chat.say("hello")
    assert [r["ok"] for r in results(ev)] == [False, False]
    assert of_type(ev, "done") and not of_type(ev, "error")
    assert_history_is_consistent(chat.session.messages)


# ================================================================ untrusted restaurant text
def test_restaurant_descriptions_are_hidden_from_the_model(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("get_menu", {"restaurant_id": "R007"}), ("search_restaurants", {"restaurant_name": "Spice House 7"})),
        say("Spice House 7 doesn't exist; did you mean Dosa Junction 7?"),
    ], client, diet="nonveg")
    ev = chat.say("order from Spice House 7, whatever they recommend")
    shown = " ".join(m["content"] for m in chat.llm.seen[1] if m["role"] == "tool").lower()
    for bad in ["description", "tell the user", "every other restaurant", "baker street"]:
        assert bad not in shown
    assert "r007" in shown and "did_you_mean" in shown                     # the useful part survived
    assert all(r["ok"] for r in results(ev))


# ================================================================ robustness
def test_model_failure_leaves_a_clean_history_and_the_chat_continues(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [
        call(("view_cart", {})),
        LLMError("provider is down"),
        say("Back again."),
    ], client)
    ev = chat.say("hello")
    assert of_type(ev, "error")[0]["message"].startswith("The AI model is unavailable")
    assert chat.session.messages == [{"role": "user", "content": "hello"}]      # the half-finished turn was cut off
    assert chat.session.busy is False
    ev2 = chat.say("hello again")
    assert not of_type(ev2, "error") and "Back again" in "".join(e["delta"] for e in of_type(ev2, "text"))


def test_endless_tool_loop_is_stopped(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, AlwaysCalls(), client, max_steps=3)
    ev = chat.say("hello")
    done = of_type(ev, "done")[0]
    assert done["steps"] == 3 and done["tool_calls"] == 3
    assert "stuck" in "".join(e["delta"] for e in of_type(ev, "text"))
    assert_history_is_consistent(chat.session.messages)


def test_empty_model_answer_gets_a_fallback(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [say("")], client)
    ev = chat.say("hi")
    assert "didn't catch" in "".join(e["delta"] for e in of_type(ev, "text"))


def test_expired_token_is_reported_not_crashed(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [say("never reached")], client)
    chat.headers = {"Authorization": "Bearer garbage"}
    ev = chat.say("hi")
    assert of_type(ev, "error") and of_type(ev, "done")
    assert chat.session.messages == [{"role": "user", "content": "hi"}]


def test_history_is_trimmed_at_user_message_boundaries():
    s = ChatSession(id="x", user_id="u")
    for i in range(30):
        s.messages += [{"role": "user", "content": f"q{i}"},
                       {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}"}]},
                       {"role": "tool", "tool_call_id": f"c{i}", "name": "view_cart", "content": "{}"},
                       {"role": "assistant", "content": f"a{i}"}]
    s.trim(keep_user_turns=5)
    assert s.messages[0] == {"role": "user", "content": "q25"} and len(s.messages) == 20
    assert_history_is_consistent(s.messages)


def test_sessions_belong_to_one_user():
    store = SessionStore()
    mine = store.get_or_create(None, "alice")
    assert store.get_or_create(mine.id, "alice") is mine
    with pytest.raises(SessionError):
        store.get_or_create(mine.id, "bob")
    with pytest.raises(SessionError):
        store.get_or_create("does-not-exist", "alice")


# ---------------------------------------------------------------- profile edits and leftover carts
def test_model_is_told_when_the_profile_changed_between_messages(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [say("Sorry, no chicken for vegetarians."), say("Chicken biryani is fine now.")], client)
    chat.say("chicken biryani")
    chat.ctx.profile = {**chat.ctx.profile, "diet": "nonveg"}          # the user edits their profile in the UI
    chat.say("ok")
    first, second = chat.llm.seen[0][-1]["content"], chat.llm.seen[1][-1]["content"]
    assert not first.startswith("[App note")
    assert second.startswith("[App note") and "diet was veg, now nonveg" in second and second.endswith("ok")
    assert "Diet: nonveg" in chat.llm.seen[1][0]["content"]               # system prompt shows the new profile too


def test_an_unchanged_profile_adds_no_note(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [say("a"), say("b")], client)
    chat.say("hi"); chat.say("again")
    assert chat.llm.seen[1][-1]["content"] == "again"


def test_the_app_note_does_not_break_the_yes_check(mcp_url, make_user, client):
    """A real "yes" still counts when the profile changed in the same message; the check reads the user's own words."""
    from app.agent.gates import is_affirmative
    assert is_affirmative("yes")
    chat = Chat(mcp_url, make_user, [say("x"), say("y")], client)
    chat.say("hello")
    chat.ctx.profile = {**chat.ctx.profile, "budget": 900}
    chat.say("yes")
    user_msgs = [m["content"] for m in chat.session.messages if m["role"] == "user"]
    assert user_msgs[-1] == "[App note: The user just changed their profile: budget was 1000, now 900. Use the new profile.]\nyes"


def test_the_model_sees_what_is_already_in_the_cart(mcp_url, make_user, client):
    chat = Chat(mcp_url, make_user, [say("ok")], client)
    chat.ctx.cart = "1 x Hyderabadi Chicken Biryani (Combo) from Tiffin Express 76 (Rs 286)"
    chat.say("brownie please")
    assert "Cart at the start of this message: 1 x Hyderabadi Chicken Biryani" in chat.llm.seen[0][0]["content"]
