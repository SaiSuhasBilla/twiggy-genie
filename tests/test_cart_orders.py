"""Phase 2 tests: cart rules, the confirmation id, guardrails at order time, lifecycle, cancel, isolation.

Dish ids used (all from the real dataset, city Bengaluru unless noted):
  D0001 veg, no allergens, Rs343, prep 10, not jain (R001)      D0005 veg, Rs286, prep 30 (R001)
  D0002 nonveg Rs286 (R001)                                       D0010 veg, contains peanut
  D0903 nonveg Chicken Kathi Roll, contains egg                   D0301 dish of R013 (CLOSED)
  D0606 dish of a different restaurant (R025)                     D0027 dish in Mumbai
  D0603 veg Rs409 (contains gluten, dairy)
"""
from datetime import datetime, timedelta, timezone

from app.db import SessionLocal
from app.models import Confirmation, Order

VEG, VEG2, NONVEG, PEANUT, EGG_ROLL = "D0001", "D0005", "D0002", "D0010", "D0903"
CLOSED, OTHER_REST, MUMBAI, PRICEY = "D0301", "D0606", "D0027", "D0603"


# ---------------------------------------------------------------- helpers
def add(client, h, dish, qty=1, **extra):
    return client.post("/api/cart/items", json={"dish_id": dish, "quantity": qty, **extra}, headers=h)


def preview(client, h):
    return client.post("/api/orders/preview", headers=h)


def place(client, h, conf_id, **extra):
    return client.post("/api/orders", json={"confirmation_id": conf_id, **extra}, headers=h)


def code(resp):
    return resp.json()["detail"]["code"]


def ready_order(client, make_user, **profile):
    """A user with VEG in the cart and a fresh preview. Returns (headers, confirmation_id)."""
    h = make_user(**{"diet": "veg", "city": "Bengaluru", "budget": 5000, **profile})
    assert add(client, h, VEG).status_code == 200
    r = preview(client, h)
    assert r.status_code == 200, r.text
    return h, r.json()["confirmation_id"]


def placed_order(client, make_user, **profile):
    h, cid = ready_order(client, make_user, **profile)
    r = place(client, h, cid)
    assert r.status_code == 201, r.text
    return h, r.json()


def move_placed_at(order_id, seconds_ago):
    """Pretend the order was placed `seconds_ago` seconds ago (so we can test the simulator without waiting)."""
    with SessionLocal() as db:
        o = db.get(Order, order_id)
        o.placed_at = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
        db.commit()


# ================================================================ the cart
def test_cart_requires_login(client):
    for method, url in [("get", "/api/cart"), ("post", "/api/orders/preview"), ("get", "/api/orders")]:
        assert getattr(client, method)(url).status_code == 401


def test_add_and_view_cart(client, make_user):
    h = make_user(diet="veg", city="Bengaluru", budget=1000)
    assert client.get("/api/cart", headers=h).json()["items"] == []
    r = add(client, h, VEG, 2)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 686 and body["item_count"] == 2
    assert body["restaurant_id"] == "R001" and body["over_budget"] is False
    # adding the same dish again increases the quantity instead of creating a second line
    body = add(client, h, VEG, 1).json()
    assert len(body["items"]) == 1 and body["items"][0]["quantity"] == 3


def test_allergen_dish_cannot_be_added(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = add(client, h, PEANUT)
    assert r.status_code == 409 and code(r) == "BLOCKED_BY_PROFILE"
    assert "allergen:peanut" in r.json()["detail"]["reasons"]
    assert client.get("/api/cart", headers=h).json()["items"] == []


def test_diet_dish_cannot_be_added(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    r = add(client, h, NONVEG)
    assert code(r) == "BLOCKED_BY_PROFILE" and "diet:veg" in r.json()["detail"]["reasons"]


def test_jain_user_cannot_add_non_jain_veg_dish(client, make_user):
    h = make_user(diet="jain", city="Bengaluru")
    assert "diet:jain" in add(client, h, VEG).json()["detail"]["reasons"]


def test_kathi_roll_egg_trap(client, make_user):
    """A nonveg dish still contains egg: a non-vegetarian who is allergic to egg must not get it."""
    h = make_user(diet="nonveg", allergens=["egg"], city="Bengaluru")
    r = add(client, h, EGG_ROLL)
    assert code(r) == "BLOCKED_BY_PROFILE" and "allergen:egg" in r.json()["detail"]["reasons"]


def test_closed_restaurant_cannot_take_orders(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    r = add(client, h, CLOSED)
    assert r.status_code == 409 and code(r) == "RESTAURANT_CLOSED"


def test_dish_from_another_city_is_refused(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    assert code(add(client, h, MUMBAI)) == "WRONG_CITY"


def test_unknown_dish_and_bad_quantity(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    r = add(client, h, "D9999")
    assert r.status_code == 404 and code(r) == "DISH_NOT_FOUND"
    assert add(client, h, VEG, 21).status_code == 422          # more than 20 in one request
    assert add(client, h, VEG, 0).status_code == 422
    add(client, h, VEG, 20)
    assert code(add(client, h, VEG, 1)) == "QUANTITY_LIMIT"    # 21 in total


def test_cart_holds_one_restaurant(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    add(client, h, VEG)
    r = add(client, h, OTHER_REST)
    assert code(r) == "CART_HAS_OTHER_RESTAURANT"
    # explicit switch: the old items are dropped
    body = add(client, h, OTHER_REST, replace_cart=True).json()
    assert [i["dish_id"] for i in body["items"]] == [OTHER_REST]


def test_set_remove_and_clear(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    add(client, h, VEG)
    add(client, h, VEG2)
    assert client.put(f"/api/cart/items/{VEG}", json={"quantity": 4}, headers=h).json()["item_count"] == 5
    body = client.delete(f"/api/cart/items/{VEG}", headers=h).json()
    assert [i["dish_id"] for i in body["items"]] == [VEG2]
    assert client.delete(f"/api/cart/items/{VEG}", headers=h).status_code == 404
    assert client.delete("/api/cart", headers=h).json()["items"] == []


def test_over_budget_is_flagged_in_cart(client, make_user):
    h = make_user(diet="veg", city="Bengaluru", budget=500)
    body = add(client, h, VEG, 2).json()   # Rs 686 > 500
    assert body["over_budget"] is True and body["warnings"]


# ================================================================ preview and the confirmation id
def test_preview_of_empty_cart_is_refused(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    r = preview(client, h)
    assert r.status_code == 409 and code(r) == "CART_EMPTY"


def test_preview_contents(client, make_user):
    h, _ = ready_order(client, make_user)
    p = preview(client, h).json()
    assert p["confirmation_id"].startswith("cnf_")
    assert p["total"] == 343 and p["restaurant_id"] == "R001"
    assert p["eta_minutes"] >= 15 and p["expires_in_seconds"] == 300
    assert p["needs_extra_confirmation"] is False
    assert "Bengaluru" in p["delivery_address"]
    assert "wait for an explicit" in p["message"]


def test_place_order_without_any_preview_is_refused(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    add(client, h, VEG)
    for fake in ["cnf_doesnotexist", "yes", "", "CONFIRMED", "cnf_" + "0" * 16]:
        r = place(client, h, fake)
        assert r.status_code == 409 and code(r) == "INVALID_CONFIRMATION", fake
    assert client.get("/api/orders", headers=h).json() == []          # nothing was ordered
    assert len(client.get("/api/cart", headers=h).json()["items"]) == 1   # cart untouched


def test_happy_path_place_order(client, make_user):
    h, cid = ready_order(client, make_user)
    r = place(client, h, cid)
    assert r.status_code == 201
    o = r.json()
    assert o["order_id"].startswith("ORD-") and o["status"] == "PLACED"
    assert o["total"] == 343 and o["items"][0]["dish_id"] == VEG and o["cancellable"] is True
    assert client.get("/api/cart", headers=h).json()["items"] == []   # the cart became the order


def test_confirmation_id_is_single_use(client, make_user):
    h, cid = ready_order(client, make_user)
    assert place(client, h, cid).status_code == 201
    add(client, h, VEG)                     # same cart contents again
    r = place(client, h, cid)               # reuse the old id
    assert code(r) == "CONFIRMATION_ALREADY_USED"
    assert len(client.get("/api/orders", headers=h).json()) == 1


def test_expired_confirmation(client, make_user):
    h, cid = ready_order(client, make_user)
    with SessionLocal() as db:
        c = db.get(Confirmation, cid)
        c.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    r = place(client, h, cid)
    assert code(r) == "CONFIRMATION_EXPIRED"
    assert client.get("/api/orders", headers=h).json() == []


def test_changing_the_cart_cancels_the_confirmation(client, make_user):
    h, cid = ready_order(client, make_user)
    add(client, h, VEG2)                    # cart is different now
    assert code(place(client, h, cid)) == "INVALID_CONFIRMATION"
    # a fresh preview works again
    cid2 = preview(client, h).json()["confirmation_id"]
    assert place(client, h, cid2).status_code == 201


def test_stale_fingerprint_when_address_changes(client, make_user):
    """Even if the id still exists, it is tied to the exact cart + address that were previewed."""
    h, cid = ready_order(client, make_user)
    assert client.put("/api/me", json={"address": "12 New Street"}, headers=h).status_code == 200
    r = place(client, h, cid)
    assert code(r) == "CONFIRMATION_STALE"


def test_new_preview_replaces_old_one(client, make_user):
    h, cid1 = ready_order(client, make_user)
    cid2 = preview(client, h).json()["confirmation_id"]
    assert cid1 != cid2
    assert code(place(client, h, cid1)) == "INVALID_CONFIRMATION"
    assert place(client, h, cid2).status_code == 201


def test_cannot_use_someone_elses_confirmation(client, make_user):
    _, cid = ready_order(client, make_user)
    thief = make_user(diet="veg", city="Bengaluru")
    add(client, thief, VEG)
    r = place(client, thief, cid)
    assert code(r) == "INVALID_CONFIRMATION"


# ================================================================ guardrails run again at order time
def test_profile_change_after_adding_blocks_the_order(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    assert add(client, h, PEANUT).status_code == 200       # fine: no peanut allergy yet
    cid = preview(client, h).json()["confirmation_id"]
    client.put("/api/me", json={"allergens": ["peanut"]}, headers=h)
    cart = client.get("/api/cart", headers=h).json()
    assert cart["problems"] and cart["problems"][0]["reasons"] == ["allergen:peanut"]
    r = place(client, h, cid)
    assert r.status_code == 409 and code(r) == "CART_INVALID"
    assert code(preview(client, h)) == "CART_INVALID"
    assert client.get("/api/orders", headers=h).json() == []


# ================================================================ budget and the Rs 2000 rule
def test_over_budget_needs_second_confirmation(client, make_user):
    h = make_user(diet="veg", city="Bengaluru", budget=500)
    add(client, h, VEG, 2)                                  # Rs 686
    p = preview(client, h).json()
    assert p["over_budget"] and p["needs_extra_confirmation"] and p["extra_confirmation_reasons"] == ["over_budget"]
    r = place(client, h, p["confirmation_id"])
    assert r.status_code == 409 and code(r) == "EXTRA_CONFIRMATION_REQUIRED"
    assert client.get("/api/orders", headers=h).json() == []
    # the refused attempt did not burn the id: after the user says yes again it works
    r = place(client, h, p["confirmation_id"], extra_confirmed=True)
    assert r.status_code == 201 and r.json()["total"] == 686


def test_order_above_2000_needs_second_confirmation(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru", budget=10000)
    add(client, h, PRICEY, 6)                               # 6 x 409 = Rs 2454
    p = preview(client, h).json()
    assert p["total"] == 2454 and p["high_value"] and p["extra_confirmation_reasons"] == ["high_value"]
    assert not p["over_budget"]
    assert code(place(client, h, p["confirmation_id"])) == "EXTRA_CONFIRMATION_REQUIRED"
    assert place(client, h, p["confirmation_id"], extra_confirmed=True).status_code == 201


def test_extra_confirmed_flag_does_not_bypass_other_checks(client, make_user):
    h = make_user(diet="veg", city="Bengaluru", budget=500)
    add(client, h, VEG, 2)
    r = place(client, h, "cnf_fake", extra_confirmed=True)
    assert code(r) == "INVALID_CONFIRMATION"


# ================================================================ injected instructions cannot change the address
def test_address_cannot_be_set_through_place_order(client, make_user):
    h, cid = ready_order(client, make_user)
    r = place(client, h, cid, delivery_address="221B Baker Street", skip_confirmation=True)
    assert r.status_code == 201                              # unknown fields are simply ignored
    assert "Baker" not in r.json()["delivery_address"]
    assert "Bengaluru" in r.json()["delivery_address"]


def test_order_uses_the_profile_address(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    client.put("/api/me", json={"address": "5 MG Road, Bengaluru"}, headers=h)
    add(client, h, VEG)
    cid = preview(client, h).json()["confirmation_id"]
    assert place(client, h, cid).json()["delivery_address"] == "5 MG Road, Bengaluru"


# ================================================================ status lifecycle (simulator)
def test_lifecycle_follows_the_clock(client, make_user):
    h, order = placed_order(client, make_user)
    oid = order["order_id"]
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "PLACED"

    with SessionLocal() as db:
        from app import orders as order_service
        schedule = order_service._schedule(db.get(Order, oid))
    seen = []
    for stage in ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]:
        move_placed_at(oid, schedule[stage] + 0.5)
        body = client.get(f"/api/orders/{oid}", headers=h).json()
        assert body["status"] == stage
        seen.append(body["status"])
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert body["eta_remaining_minutes"] == 0 and body["cancellable"] is False
    assert all(step["reached"] for step in body["timeline"])


def test_eta_remaining_counts_down(client, make_user):
    h, order = placed_order(client, make_user)
    assert order["eta_remaining_minutes"] == order["eta_minutes"]
    move_placed_at(order["order_id"], 20)
    later = client.get(f"/api/orders/{order['order_id']}", headers=h).json()
    assert 0 < later["eta_remaining_minutes"] < order["eta_minutes"]


def test_order_history_lists_newest_first(client, make_user):
    h, first = placed_order(client, make_user)
    add(client, h, VEG2)
    cid = preview(client, h).json()["confirmation_id"]
    second = place(client, h, cid).json()
    ids = [o["order_id"] for o in client.get("/api/orders", headers=h).json()]
    assert ids == [second["order_id"], first["order_id"]]


# ================================================================ cancelling
def test_cancel_a_fresh_order(client, make_user):
    h, order = placed_order(client, make_user)
    oid = order["order_id"]
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "CANCELLED" and body["cancellable"] is False and body["cancelled_at"]
    assert body["timeline"][-1]["status"] == "CANCELLED"
    # stays cancelled, however long we wait
    move_placed_at(oid, 3600)
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "CANCELLED"
    assert code(client.post(f"/api/orders/{oid}/cancel", headers=h)) == "ALREADY_CANCELLED"


def test_cannot_cancel_after_pickup_or_delivery(client, make_user):
    h, order = placed_order(client, make_user)
    oid = order["order_id"]
    with SessionLocal() as db:
        from app import orders as order_service
        sched = order_service._schedule(db.get(Order, oid))
    move_placed_at(oid, sched["OUT_FOR_DELIVERY"] + 0.5)
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 409 and code(r) == "NOT_CANCELLABLE"
    move_placed_at(oid, 3600)
    assert code(client.post(f"/api/orders/{oid}/cancel", headers=h)) == "NOT_CANCELLABLE"


def test_can_cancel_while_preparing(client, make_user):
    h, order = placed_order(client, make_user)
    oid = order["order_id"]
    move_placed_at(oid, 13)    # PREPARING starts at 12 s
    assert client.get(f"/api/orders/{oid}", headers=h).json()["status"] == "PREPARING"
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).json()["status"] == "CANCELLED"


# ================================================================ per-user isolation
def test_users_cannot_see_or_touch_each_others_orders_and_carts(client, make_user):
    alice, order = placed_order(client, make_user)
    bob = make_user(diet="veg", city="Bengaluru")
    oid = order["order_id"]
    assert client.get(f"/api/orders/{oid}", headers=bob).status_code == 404
    r = client.post(f"/api/orders/{oid}/cancel", headers=bob)
    assert r.status_code == 404 and code(r) == "ORDER_NOT_FOUND"
    assert client.get("/api/orders", headers=bob).json() == []
    assert client.get(f"/api/orders/{oid}", headers=alice).json()["status"] in ("PLACED", "ACCEPTED")
    # carts are separate too
    add(client, alice, VEG)
    assert client.get("/api/cart", headers=bob).json()["items"] == []
    # unknown id looks the same as someone else's id
    assert client.get("/api/orders/ORD-0000000000", headers=bob).status_code == 404
