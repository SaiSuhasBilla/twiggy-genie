"""Tests for the HTTP side of Genie: the streaming chat endpoint, sessions, preferences and live order tracking.
The model is a scripted pretend model; the MCP server is the real one, running on a local port."""
import json

import pytest
from scripted import ScriptedLLM, call, say


def parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        lines = [l for l in block.splitlines() if l.startswith("data: ")]
        if lines:
            events.append(json.loads(lines[0][6:]))
    return events


@pytest.fixture
def use_llm(monkeypatch, mcp_url):
    """use_llm(step, step, ...) installs a scripted model and points Genie at the test MCP server."""
    monkeypatch.setenv("MCP_INTERNAL_URL", mcp_url)

    def _use(*steps):
        llm = ScriptedLLM(*steps)
        monkeypatch.setattr("app.agent.llm.get_llm", lambda: llm)
        return llm

    return _use


def chat(client, headers, message, session_id=None):
    body = {"message": message}
    if session_id:
        body["session_id"] = session_id
    r = client.post("/api/chat", json=body, headers=headers)
    return r, parse_sse(r.text) if r.status_code == 200 else []


def test_chat_needs_a_login(client, use_llm):
    use_llm(say("hi"))
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 401


def test_chat_says_clearly_when_no_model_is_configured(client, make_user, monkeypatch):
    monkeypatch.setattr("app.agent.llm.get_llm", lambda: None)
    r = client.post("/api/chat", json={"message": "hi"}, headers=make_user())
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "LLM_NOT_CONFIGURED"
    assert client.get("/api/chat/status").json()["llm_configured"] is False


def test_status_when_configured(client, use_llm):
    use_llm(say("x"))
    assert client.get("/api/chat/status").json()["llm_configured"] is True


def test_chat_streams_session_text_and_done(client, make_user, use_llm):
    use_llm(say("Hello there friend"))
    r, events = chat(client, make_user(), "hi")
    assert r.headers["content-type"].startswith("text/event-stream")
    kinds = [e["type"] for e in events]
    assert kinds[0] == "session" and kinds[-1] == "done"
    assert "".join(e["delta"] for e in events if e["type"] == "text").strip() == "Hello there friend"
    assert events[0]["session_id"]


def test_tool_calls_are_visible_in_the_stream(client, make_user, use_llm):
    use_llm(call(("view_cart", {})), say("Your cart is empty."))
    _, events = chat(client, make_user(), "what is in my cart?")
    kinds = [e["type"] for e in events]
    assert "tool_call" in kinds and "tool_result" in kinds
    assert [e for e in events if e["type"] == "tool_call"][0]["name"] == "view_cart"


def test_session_continues_and_other_users_cannot_use_it(client, make_user, use_llm):
    llm = use_llm(say("First"), say("Second"))
    a, b = make_user(), make_user()
    _, ev = chat(client, a, "one")
    sid = ev[0]["session_id"]
    _, ev2 = chat(client, a, "two", sid)
    assert ev2[0]["session_id"] == sid
    # on the second turn the model saw the first exchange
    assert any(m["role"] == "user" and m["content"] == "one" for m in llm.seen[1])
    r, _ = chat(client, b, "steal", sid)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "SESSION_NOT_FOUND"
    r, _ = chat(client, a, "x", "no-such-session")
    assert r.status_code == 404


def test_empty_and_oversized_messages_are_rejected(client, make_user, use_llm):
    use_llm(say("x"))
    h = make_user()
    assert client.post("/api/chat", json={"message": ""}, headers=h).status_code == 422
    assert client.post("/api/chat", json={"message": "a" * 2001}, headers=h).status_code == 422


def test_preferences_are_saved_by_code_listed_and_deleted(client, make_user, use_llm):
    use_llm(say("Noted."))
    h = make_user()
    _, ev = chat(client, h, "Remember that I prefer less oil")
    pref = [e for e in ev if e["type"] == "preference"]
    assert pref and "less oil" in pref[0]["text"].lower()
    listed = client.get("/api/me/preferences", headers=h).json()
    assert len(listed) == 1
    # another user sees nothing and cannot delete it
    other = make_user()
    assert client.get("/api/me/preferences", headers=other).json() == []
    client.delete(f"/api/me/preferences/{listed[0]['id']}", headers=other)
    assert len(client.get("/api/me/preferences", headers=h).json()) == 1
    # the owner can delete it
    assert client.delete(f"/api/me/preferences/{listed[0]['id']}", headers=h).json() == []


def test_the_same_preference_is_not_saved_twice(client, make_user, use_llm):
    use_llm(say("ok"), say("ok"))
    h = make_user()
    chat(client, h, "Remember that I prefer less oil")
    chat(client, h, "Remember that I prefer less oil")
    assert len(client.get("/api/me/preferences", headers=h).json()) == 1


def test_a_normal_message_saves_nothing(client, make_user, use_llm):
    use_llm(say("ok"))
    h = make_user()
    chat(client, h, "show me biryani places")
    assert client.get("/api/me/preferences", headers=h).json() == []


# ---------------------------------------------------------------- live order stream
def place_one_order(client, h):
    r = client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=h)
    assert r.status_code == 200, r.text
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    r = client.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["order_id"]


def test_order_stream_ends_when_cancelled(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru", budget=2000)
    oid = place_one_order(client, h)
    client.post(f"/api/orders/{oid}/cancel", headers=h)
    r = client.get(f"/api/orders/{oid}/stream", headers=h)
    events = parse_sse(r.text)
    assert events and events[-1]["status"] == "CANCELLED"


def test_order_stream_is_private(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru", budget=2000)
    oid = place_one_order(client, h)
    assert client.get(f"/api/orders/{oid}/stream", headers=make_user()).status_code == 404
    assert client.get(f"/api/orders/{oid}/stream").status_code == 401


# ---------------------------------------------------------------- the web page
def test_web_page_is_served_and_api_routes_still_win(client):
    page = client.get("/")
    assert page.status_code == 200 and "Genie" in page.text
    assert client.get("/app.js").status_code == 200 and client.get("/style.css").status_code == 200
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200
