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
