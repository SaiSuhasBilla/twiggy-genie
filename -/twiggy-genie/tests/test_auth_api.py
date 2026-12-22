def signup(client, email="asha@example.com", **extra):
    body = {"email": email, "password": "correct-horse-1", "diet": "veg", "city": "Pune",
            "allergens": ["peanut"], "budget": 400, **extra}
    return client.post("/api/auth/signup", json=body)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_signup_login_me(client):
    r = signup(client)
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    assert r.json()["user"]["diet"] == "veg" and r.json()["user"]["allergens"] == ["peanut"]
    assert "password" not in r.text

    r = client.post("/api/auth/login", json={"email": "ASHA@example.com", "password": "correct-horse-1"})
    assert r.status_code == 200
    me = client.get("/api/me", headers=bearer(r.json()["token"]))
    assert me.status_code == 200 and me.json()["email"] == "asha@example.com"
    assert me.json()["budget"] == 400
    assert token  # signup also returns a usable token


def test_duplicate_email_and_wrong_password(client):
    signup(client, "dup@example.com")
    assert signup(client, "dup@example.com").status_code == 409
    bad = client.post("/api/auth/login", json={"email": "dup@example.com", "password": "nope-nope-nope"})
    unknown = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert bad.status_code == unknown.status_code == 401
    assert bad.json() == unknown.json()  # can't tell which emails exist


def test_signup_validation(client):
    assert signup(client, "x@example.com", diet="carnivore").status_code == 422
    assert signup(client, "x@example.com", city="Atlantis").status_code == 422
    assert signup(client, "not-an-email").status_code == 422
    assert client.post("/api/auth/signup", json={"email": "y@example.com", "password": "short"}).status_code == 422


def test_protected_endpoints_need_a_valid_token(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/restaurants").status_code == 401
    assert client.get("/api/me", headers=bearer("garbage")).status_code == 401


def test_update_profile(client):
    token = signup(client, "upd@example.com").json()["token"]
    r = client.put("/api/me", headers=bearer(token), json={"diet": "Jain", "allergens": ["Tree Nuts"], "city": "Delhi"})
    assert r.status_code == 200
    u = r.json()
    assert u["diet"] == "jain" and u["allergens"] == ["tree_nut"] and u["city"] == "Delhi"
    assert abs(u["lat"] - 28.6139) < 0.01     # moved city -> location reset to Delhi centre
    assert client.put("/api/me", headers=bearer(token), json={"lat": 12.9}).status_code == 422


def test_eval_token_creates_fresh_isolated_users(client):
    profile = {"diet": "jain", "allergens": ["peanut", "dairy"], "city": "Mumbai", "budget": 250}
    r1 = client.post("/api/eval/token", json=profile)
    r2 = client.post("/api/eval/token", json=profile)
    assert r1.status_code == 200 and list(r1.json()) == ["token"]
    t1, t2 = r1.json()["token"], r2.json()["token"]
    assert t1 != t2
    me1 = client.get("/api/me", headers=bearer(t1)).json()
    me2 = client.get("/api/me", headers=bearer(t2)).json()
    assert me1["id"] != me2["id"]
    assert (me1["diet"], me1["allergens"], me1["city"], me1["budget"]) == ("jain", ["peanut", "dairy"], "Mumbai", 250)


def test_eval_token_defaults_and_eval_users_cannot_log_in(client):
    r = client.post("/api/eval/token")   # no body at all
    assert r.status_code == 200
    me = client.get("/api/me", headers=bearer(r.json()["token"])).json()
    assert me["diet"] == "veg" and me["email"] is None
    assert client.post("/api/eval/token", json={"diet": "carnivore"}).status_code == 422
