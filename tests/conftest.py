import os
import tempfile

# Must happen BEFORE the app is imported: tests use their own throw-away database file.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SECRET_KEY"] = "test-secret-key-for-tests-only-0123456789"

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def client():
    from app.main import app

    with TestClient(app) as c:  # entering the context runs startup: create tables + seed data
        yield c


@pytest.fixture
def make_user(client):
    """make_user(diet="veg", allergens=["peanut"], city="Pune") -> auth headers for a brand-new user."""

    def _make(**profile):
        r = client.post("/api/eval/token", json=profile)
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    return _make


@pytest.fixture(scope="session")
def mcp_url(client):
    """Start the real app on a free port in a background thread; yield its /mcp URL.
    Lets tests talk to the server exactly like an AI assistant would (over HTTP)."""
    import socket
    import threading
    import time

    import uvicorn
    from app.main import app

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "test server did not start"
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=10)
