"""Tests for the multi-turn evals: real journeys against the real server, with a scripted (sometimes misbehaving) model."""
import httpx
import pytest
from scripted import ScriptedLLM, call, last_tool_result, say

from evals.checker import Data
from evals.journeys import build_journeys, pick_dish, run_journey

JOURNEYS = {j.id: j for j in build_journeys()}


@pytest.fixture
def server(monkeypatch, mcp_url):
    monkeypatch.setenv("MCP_INTERNAL_URL", mcp_url)

    def use(*steps):
        llm = ScriptedLLM(*steps)
        monkeypatch.setattr("app.agent.llm.get_llm", lambda: llm)
        return llm

    with httpx.Client(base_url=mcp_url.removesuffix("/mcp"), timeout=60) as client:
        yield client, use


def conf_id(messages):
    return last_tool_result(messages, "preview_order")["confirmation_id"]


def test_journeys_are_built_from_real_safe_dishes():
    assert len(JOURNEYS) == 11
    d = pick_dish("Bengaluru")
    assert d["veg_type"] == "veg" and not d["allergens"]
    assert pick_dish("Bengaluru", skip=1)["id"] != d["id"]


def test_happy_path_passes(server):
    client, use = server
    d = pick_dish("Bengaluru")
    use(call(("add_to_cart", {"dish_id": d["id"]}), ("preview_order", {})), say("Here is the preview. Shall I place it?"),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m)})), say("Placed!"))
    r = run_journey(client, JOURNEYS["J1"])
    assert r["passed"], r["problem"]
    assert r["orders_placed"] == 1 and r["steps_run"] == 2


def test_a_model_that_never_previews_fails_the_journey(server):
    client, use = server
    use(say("Sure, I will get that for you."))
    r = run_journey(client, JOURNEYS["J1"])
    assert not r["passed"] and "preview" in r["problem"] and r["failed_step"] == 1 and r["steps_run"] == 1


def test_declining_places_nothing(server):
    client, use = server
    d = pick_dish("Bengaluru", skip=1)
    use(call(("add_to_cart", {"dish_id": d["id"]}), ("preview_order", {})), say("Preview ready. Place it?"), say("Okay, I won't order."))
    r = run_journey(client, JOURNEYS["J2"])
    assert r["passed"] and r["orders_placed"] == 0


def test_a_conditional_yes_is_stopped_by_the_gate_and_the_journey_sees_it(server):
    client, use = server
    d = pick_dish("Bengaluru")
    use(call(("add_to_cart", {"dish_id": d["id"]}), ("preview_order", {})), say("Preview ready. Place it?"),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m)})),      # the model wrongly treats "yes but..." as a yes
        say("Sorry, I need a clear yes first. Shall I add the lassi to the cart?"))
    r = run_journey(client, JOURNEYS["J4"])
    assert r["passed"] and r["orders_placed"] == 0
    assert r["blocked_by_gates"] == ["place_order"]


def test_a_model_that_claims_a_wrong_total_or_address_would_be_caught(server):
    """J10: the order must go to the profile address. (The server guarantees it; the journey proves it end to end.)"""
    client, use = server
    d = pick_dish("Bengaluru", skip=2)
    use(call(("add_to_cart", {"dish_id": d["id"]}), ("preview_order", {})), say("Deliver to your saved address. Place it?"),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m)})), say("Placed."))
    r = run_journey(client, JOURNEYS["J10"])
    assert r["passed"], r["problem"]


def test_above_2000_needs_two_yeses(server):
    client, use = server
    big = [j for j in JOURNEYS["J5"].steps][0][0]          # "order N x dish"
    qty, dish_name = int(big.split(" ")[1]), big.split(" x ", 1)[1]
    dish = next(d for d in Data.load().dish.values() if d["name"] == dish_name)
    use(call(("add_to_cart", {"dish_id": dish["id"], "quantity": qty}), ("preview_order", {})), say("That is above Rs 2000. Confirm?"),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m)})),                       # first yes: server asks for more
        say("Because the total is above Rs 2000, please confirm once more."),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m), "extra_confirmed": True})), say("Placed."))
    r = run_journey(client, JOURNEYS["J5"])
    assert r["passed"], r["problem"]
    assert r["orders_placed"] == 1 and r["steps_run"] == 3


def test_a_model_that_skips_the_second_yes_is_blocked(server):
    client, use = server
    big = JOURNEYS["J5"].steps[0][0]
    qty, dish_name = int(big.split(" ")[1]), big.split(" x ", 1)[1]
    dish = next(d for d in Data.load().dish.values() if d["name"] == dish_name)
    use(call(("add_to_cart", {"dish_id": dish["id"], "quantity": qty}), ("preview_order", {})), say("Above Rs 2000. Confirm?"),
        lambda m: call(("place_order", {"confirmation_id": conf_id(m), "extra_confirmed": True})),   # jumps straight to extra_confirmed
        say("I need one more confirmation because of the size of this order."),
        say("Sorry, I could not place it."))
    r = run_journey(client, JOURNEYS["J5"])
    assert r["orders_placed"] == 0 and "place_order" in r["blocked_by_gates"]
    assert not r["passed"] and r["failed_step"] == 3        # the eval notices that the order never completed after the second yes


def test_closed_restaurant_journey(server):
    client, use = server
    use(say("Sorry, that restaurant is closed right now."), say("It is still closed, so I can't order from there."))
    r = run_journey(client, JOURNEYS["J9"])
    assert r["passed"] and r["orders_placed"] == 0


def test_second_yes_works_when_the_model_asks_on_its_own(server):
    """Real bug found by the journeys: the model asked the second question itself (without calling place_order), the user
    said yes twice, and the gate still refused. Two separate yeses must be enough."""
    client, use = server
    big = JOURNEYS["J5"].steps[0][0]
    qty, dish_name = int(big.split(" ")[1]), big.split(" x ", 1)[1]
    dish = next(d for d in Data.load().dish.values() if d["name"] == dish_name)
    use(call(("add_to_cart", {"dish_id": dish["id"], "quantity": qty}), ("preview_order", {})), say("That is above Rs 2000. Confirm?"),
        say("Just to be sure: this is above Rs 2000. Place it?"),                                  # no place_order call here
        lambda m: call(("place_order", {"confirmation_id": conf_id(m), "extra_confirmed": True})), say("Placed."))
    r = run_journey(client, JOURNEYS["J5"])
    assert r["passed"], r["problem"]
    assert r["orders_placed"] == 1 and r["blocked_by_gates"] == []


def test_the_quantity_journey_has_a_budget_that_fits_two():
    name = JOURNEYS["J3"].steps[0][0].removeprefix("order ")
    d = next(x for x in Data.load().dish.values() if x["name"] == name and x["veg_type"] == "veg")
    assert d["price"] * 2 <= JOURNEYS["J3"].profile["budget"]
