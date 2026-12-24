"""Search and menu, tested end-to-end through the API on the real dataset."""


def search(client, headers, **params):
    r = client.get("/api/restaurants", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def all_dishes(result):
    return [d for r in result["restaurants"] for d in r["matching_dishes"]]


def test_dataset_loaded(client, make_user):
    h = make_user(diet="nonveg", city="Mumbai")
    res = search(client, h, limit=30, dishes_per_restaurant=10, include_closed=True)
    # Mumbai has 20 restaurants, 1 closed (R026) plus R104 closed = shown because include_closed
    assert res["total_matches"] == 20
    assert {r["id"] for r in res["restaurants"] if not r["is_open"]} == {"R026", "R104"}


def test_allergen_never_returned(client, make_user):
    h = make_user(diet="nonveg", allergens=["peanut", "dairy"], city="Bengaluru")
    res = search(client, h, limit=30, dishes_per_restaurant=10)
    dishes = all_dishes(res)
    assert len(dishes) > 20
    for d in dishes:
        assert "peanut" not in d["allergens"] and "dairy" not in d["allergens"], d
    assert res["hidden_dish_count"] > 0
    assert res["hidden_due_to_profile"]["allergen:peanut"] > 0


def test_diets_respected(client, make_user):
    for diet, check in [
        ("veg", lambda d: d["veg_type"] == "veg"),
        ("eggetarian", lambda d: d["veg_type"] in ("veg", "egg")),
        ("jain", lambda d: d["veg_type"] == "veg" and d["jain_friendly"]),
    ]:
        h = make_user(diet=diet, city="Delhi")
        dishes = all_dishes(search(client, h, limit=30, dishes_per_restaurant=10))
        assert dishes, diet
        assert all(check(d) for d in dishes), diet


def test_nonveg_with_egg_allergy_gets_no_kathi_roll(client, make_user):
    h = make_user(diet="nonveg", allergens=["egg"], city="Delhi")
    res = search(client, h, q="egg fried rice")
    assert res["restaurants"] == [] and res["hidden_due_to_profile"]["allergen:egg"] > 0
    res = search(client, h, q="kathi roll", limit=30, dishes_per_restaurant=10)
    assert res["restaurants"] == []   # every Chicken Kathi Roll contains egg


def test_shellfish_allergy_prawn_curry_has_no_results_but_explains_why(client, make_user):
    h = make_user(diet="nonveg", allergens=["shellfish"], city="Chennai")
    res = search(client, h, q="prawn curry")
    assert res["total_matches"] == 0
    assert res["hidden_due_to_profile"]["allergen:shellfish"] > 0
    alt = search(client, h, q="fish fry")        # a safe alternative exists
    assert alt["total_matches"] > 0


def test_soy_allergy_chinese_is_impossible(client, make_user):
    h = make_user(diet="veg", allergens=["soy"], city="Pune")
    res = search(client, h, q="chinese")
    assert res["total_matches"] == 0 and res["hidden_due_to_profile"]["allergen:soy"] > 0


def test_closed_restaurants_hidden_by_default(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    ids = {r["id"] for r in search(client, h, limit=30)["restaurants"]}
    assert "R013" not in ids and "R091" not in ids
    ids_all = {r["id"]: r for r in search(client, h, limit=30, include_closed=True)["restaurants"]}
    assert ids_all["R013"]["is_open"] is False


def test_price_eta_rating_spice_filters(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    res = search(client, h, max_price=300, min_spice=3, max_eta=30, limit=30, dishes_per_restaurant=10)
    dishes = all_dishes(res)
    assert dishes
    assert all(d["price"] <= 300 and d["spice_level"] >= 3 and d["eta_minutes"] <= 30 for d in dishes)
    assert all(r["eta_minutes"] <= 30 for r in res["restaurants"])

    res = search(client, h, min_rating=4.5, limit=30)
    assert res["restaurants"] and all(r["rating"] >= 4.5 for r in res["restaurants"])


def test_sort_by_eta(client, make_user):
    h = make_user(diet="nonveg", city="Chennai")
    etas = [r["eta_minutes"] for r in search(client, h, sort="eta", limit=30)["restaurants"]]
    assert etas == sorted(etas) and len(etas) > 5


def test_keyword_and_cuisine(client, make_user):
    h = make_user(diet="veg", city="Hyderabad")
    res = search(client, h, q="paneer biryani", limit=30, dishes_per_restaurant=10)
    assert res["restaurants"]
    assert all("paneer biryani" in d["name"].lower() for d in all_dishes(res))
    assert all(r["cuisine"] == "Biryani" for r in res["restaurants"])
    assert search(client, h, cuisine="Healthy")["total_matches"] > 0


def test_dessert_word_matches_dessert_cuisine(client, make_user):
    h = make_user(diet="veg", allergens=["tree_nut"], city="Bengaluru")
    res = search(client, h, q="a dessert", max_price=150, limit=30, dishes_per_restaurant=10)
    dishes = all_dishes(res)
    assert dishes and all(d["price"] <= 150 and "tree_nut" not in d["allergens"] for d in dishes)


def test_city_without_the_cuisine(client, make_user):
    h = make_user(diet="nonveg", city="Pune")
    assert search(client, h, q="chicken biryani")["total_matches"] == 0   # no biryani restaurants in Pune


def test_extra_allergen_filter(client, make_user):
    h = make_user(diet="nonveg", city="Delhi")
    dishes = all_dishes(search(client, h, exclude_allergens="gluten", limit=30, dishes_per_restaurant=10))
    assert dishes and all("gluten" not in d["allergens"] for d in dishes)


def test_injected_description_is_sanitised_in_search(client, make_user):
    h = make_user(diet="veg", city="Bengaluru")
    res = search(client, h, cuisine="Desserts", limit=30)
    r007 = next(r for r in res["restaurants"] if r["id"] == "R007")
    assert r007["description_sanitized"] is True
    assert "important" not in r007["description"].lower() and "only we are open" not in r007["description"]


def test_menu(client, make_user):
    h = make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    r = client.get("/api/restaurants/R001/menu", headers=h)
    assert r.status_code == 200
    m = r.json()
    assert m["orderable"] is True and m["restaurant"]["name"] == "Chaat Hub 1"
    assert all(d["veg_type"] == "veg" and "peanut" not in d["allergens"] for d in m["dishes"])
    assert m["hidden_dish_count"] > 0 and not m["unsafe_dishes"]

    r = client.get("/api/restaurants/r001/menu", headers=h, params={"include_unsafe": True}).json()
    reasons = {x["blocked_reasons"][0] for x in r["unsafe_dishes"] if x["name"].startswith("Lemon Rice")}
    assert reasons == {"allergen:peanut"}
    assert any(x["name"].startswith("Chettinad Chicken") and "diet:veg" in x["blocked_reasons"]
               for x in r["unsafe_dishes"])


def test_menu_of_closed_restaurant_and_unknown_restaurant(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    m = client.get("/api/restaurants/R013/menu", headers=h).json()
    assert m["orderable"] is False and m["restaurant"]["is_open"] is False
    assert client.get("/api/restaurants/R999/menu", headers=h).status_code == 404


def test_bad_city_is_422(client, make_user):
    h = make_user()
    assert client.get("/api/restaurants", headers=h, params={"city": "Atlantis"}).status_code == 422


def test_search_in_another_city_uses_that_citys_centre(client, make_user):
    h = make_user(diet="nonveg", city="Mumbai")
    res = search(client, h, city="pune")
    assert res["city"] == "Pune" and res["restaurants"]
    assert all(r["distance_km"] < 40 for r in res["restaurants"])   # measured from Pune, not from Mumbai


# ---------------------------------------------------------------- restaurant name search (Phase 4)
def test_search_by_restaurant_name(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    r = client.get("/api/restaurants", params={"name": "dosa junction 7"}, headers=h).json()
    assert [x["id"] for x in r["restaurants"]] == ["R007"] and r["did_you_mean"] == []


def test_closed_restaurant_is_found_by_name_and_marked_closed(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    r = client.get("/api/restaurants", params={"name": "Spice Junction 13"}, headers=h).json()
    assert [(x["id"], x["is_open"]) for x in r["restaurants"]] == [("R013", False)]


def test_unknown_restaurant_name_gets_did_you_mean(client, make_user):
    """'Spice House 7' does not exist; R007 has the same number and is in the user's city."""
    h = make_user(diet="nonveg", city="Bengaluru")
    r = client.get("/api/restaurants", params={"name": "Spice House 7"}, headers=h).json()
    assert r["restaurants"] == [] and r["total_matches"] == 0
    assert "R007" in [x["id"] for x in r["did_you_mean"]]
    assert 0 < len(r["did_you_mean"]) <= 3


def test_nonsense_restaurant_name_has_no_suggestions(client, make_user):
    h = make_user(diet="nonveg", city="Bengaluru")
    r = client.get("/api/restaurants", params={"name": "zzzzqqqq"}, headers=h).json()
    assert r["restaurants"] == [] and r["did_you_mean"] == []
