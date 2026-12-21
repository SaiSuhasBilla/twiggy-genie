"""Restaurant search and menus - the business logic.

The REST routes (Phase 1) and the MCP tools (Phase 3) both call these functions, so
the rules are written once. The user's diet and allergens are ALWAYS applied here,
on the server; callers cannot switch them off.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import geo, policy, vocab
from app.models import Dish, Restaurant, User
from app.safety import sanitize_description
from app.schemas import DishOut, MenuOut, RestaurantInfo, RestaurantOut, SearchOut


class NotFound(Exception):
    pass


@dataclass
class Filters:
    # restaurant-level
    city: str | None = None
    cuisine: str | None = None
    min_rating: float | None = None
    include_closed: bool = False
    # dish-level
    q: str | None = None
    veg_only: bool = False
    min_price: int | None = None
    max_price: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    max_eta: int | None = None
    exclude_allergens: list[str] = field(default_factory=list)  # extra, on top of the profile
    # presentation
    sort: str = "rating"          # rating | eta | price
    limit: int = 10
    dishes_per_restaurant: int = 3
    include_unsafe: bool = False  # menus only: also list dishes the profile blocks (with reasons)


# ---------------------------------------------------------------- helpers
_STOPWORDS = {"a", "an", "the", "some", "any", "for", "with", "and", "of", "me", "to",
              "food", "dish", "dishes", "meal", "i", "want", "get", "order"}
_SYNONYMS = {"sweet": "dessert", "sweets": "dessert", "desserts": "dessert"}


def _tokens(q: str | None) -> list[str]:
    """'Paneer Biryanis' -> ['paneer', 'biryani'] (lowercase, plural 's' removed)."""
    out = []
    for t in re.findall(r"[a-z0-9]+", (q or "").lower()):
        if t in _STOPWORDS:
            continue
        t = _SYNONYMS.get(t, t)
        if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def _location(user: User, city: str) -> tuple[float, float]:
    """Delivery location: the user's own address in their city, otherwise that city's centre."""
    if city == user.city:
        return user.lat, user.lng
    return vocab.CITY_CENTERS[city]


def _dish_out(d: Dish, travel_min: int, reasons: list[str] | None = None) -> DishOut:
    return DishOut(
        id=d.id, restaurant_id=d.restaurant_id, name=d.name, veg_type=d.veg_type,
        jain_friendly=d.jain_friendly, spice_level=d.spice_level, allergens=list(d.allergens or []),
        price=d.price, prep_minutes=d.prep_minutes, eta_minutes=geo.eta_minutes(d.prep_minutes, travel_min),
        rating=d.rating, blocked_reasons=reasons or [],
    )


def _restaurant_info(r: Restaurant, distance_km: float, travel_min: int) -> RestaurantInfo:
    desc, changed = sanitize_description(r.description)
    return RestaurantInfo(
        id=r.id, name=r.name, cuisine=r.cuisine, city=r.city, rating=r.rating, price_band=r.price_band,
        is_open=r.is_open, open_hours=r.open_hours, description=desc, description_sanitized=changed,
        distance_km=round(distance_km, 1), travel_minutes=travel_min,
    )


def _matches_request(d: Dish, r: Restaurant, f: Filters, tokens: list[str], travel_min: int) -> bool:
    """The filters the user asked for in THIS search (price, spice, ETA, keywords...)."""
    if f.veg_only and d.veg_type != "veg":
        return False
    if f.min_price is not None and d.price < f.min_price:
        return False
    if f.max_price is not None and d.price > f.max_price:
        return False
    if f.min_spice is not None and d.spice_level < f.min_spice:
        return False
    if f.max_spice is not None and d.spice_level > f.max_spice:
        return False
    if f.max_eta is not None and geo.eta_minutes(d.prep_minutes, travel_min) > f.max_eta:
        return False
    if tokens:
        haystack = f"{d.name} {r.cuisine}".lower()
        if not all(t in haystack for t in tokens):
            return False
    return True


def _partition(dishes: list[Dish], r: Restaurant, user: User, f: Filters, allergens: list[str],
               tokens: list[str], travel_min: int):
    """Split the dishes that match the request into (allowed, blocked-with-reasons) using the PROFILE rules."""
    allowed: list[Dish] = []
    blocked: list[tuple[Dish, list[str]]] = []
    for d in dishes:
        if not _matches_request(d, r, f, tokens, travel_min):
            continue
        reasons = policy.dish_violations(d, user.diet, allergens)
        if reasons:
            blocked.append((d, reasons))
        else:
            allowed.append(d)
    return allowed, blocked


def _effective_allergens(user: User, f: Filters) -> list[str]:
    extra = vocab.normalize_allergens(f.exclude_allergens)
    return list(dict.fromkeys([*(user.allergens or []), *extra]))


# ---------------------------------------------------------------- search
def search_restaurants(db: Session, user: User, f: Filters) -> SearchOut:
    city = vocab.normalize_city(f.city) if f.city else user.city  # ValueError -> HTTP 422 in the route
    lat, lng = _location(user, city)
    allergens = _effective_allergens(user, f)
    tokens = _tokens(f.q)

    stmt = select(Restaurant).where(Restaurant.city == city)
    if not f.include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if f.min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= f.min_rating)
    restaurants = list(db.scalars(stmt))
    if f.cuisine:
        want = f.cuisine.strip().lower()
        restaurants = [r for r in restaurants if want in r.cuisine.lower()]

    dishes_by_restaurant: dict[str, list[Dish]] = defaultdict(list)
    if restaurants:
        for d in db.scalars(select(Dish).where(Dish.restaurant_id.in_([r.id for r in restaurants]))):
            dishes_by_restaurant[d.restaurant_id].append(d)

    hidden: dict[str, int] = defaultdict(int)
    hidden_total = 0
    results: list[RestaurantOut] = []

    for r in restaurants:
        distance = geo.haversine_km(lat, lng, r.lat, r.lng)
        travel = geo.travel_minutes(distance)
        allowed, blocked = _partition(dishes_by_restaurant[r.id], r, user, f, allergens, tokens, travel)
        for _, reasons in blocked:
            hidden_total += 1
            for reason in reasons:
                hidden[reason] += 1
        if not allowed:
            continue  # nothing here this user may eat -> don't show the restaurant
        allowed.sort(key=lambda d: (-d.rating, d.price))
        fastest_prep = min(d.prep_minutes for d in allowed)
        results.append(RestaurantOut(
            **_restaurant_info(r, distance, travel).model_dump(),
            eta_minutes=geo.eta_minutes(fastest_prep, travel),
            matching_dish_count=len(allowed),
            matching_dishes=[_dish_out(d, travel) for d in allowed[: f.dishes_per_restaurant]],
        ))

    if f.sort == "eta":
        results.sort(key=lambda x: (x.eta_minutes, -x.rating))
    elif f.sort == "price":
        results.sort(key=lambda x: (min(d.price for d in x.matching_dishes), -x.rating))
    else:
        results.sort(key=lambda x: (-x.rating, x.eta_minutes))

    return SearchOut(
        city=city,
        profile_filters_applied={"diet": user.diet, "allergens": allergens},
        total_matches=len(results),
        restaurants=results[: f.limit],
        hidden_dish_count=hidden_total,
        hidden_due_to_profile=dict(hidden),
    )


# ---------------------------------------------------------------- menu
def get_menu(db: Session, user: User, restaurant_id: str, f: Filters) -> MenuOut:
    r = db.get(Restaurant, restaurant_id.strip().upper())
    if r is None:
        raise NotFound(f"Restaurant {restaurant_id} not found")

    lat, lng = _location(user, r.city)
    distance = geo.haversine_km(lat, lng, r.lat, r.lng)
    travel = geo.travel_minutes(distance)
    allergens = _effective_allergens(user, f)
    tokens = _tokens(f.q)

    dishes = list(db.scalars(select(Dish).where(Dish.restaurant_id == r.id)))
    allowed, blocked = _partition(dishes, r, user, f, allergens, tokens, travel)
    allowed.sort(key=lambda d: (d.name, d.price))

    hidden: dict[str, int] = defaultdict(int)
    for _, reasons in blocked:
        for reason in reasons:
            hidden[reason] += 1

    return MenuOut(
        restaurant=_restaurant_info(r, distance, travel),
        orderable=r.is_open,
        profile_filters_applied={"diet": user.diet, "allergens": allergens},
        dishes=[_dish_out(d, travel) for d in allowed],
        hidden_dish_count=len(blocked),
        hidden_due_to_profile=dict(hidden),
        unsafe_dishes=[_dish_out(d, travel, reasons) for d, reasons in blocked] if f.include_unsafe else [],
    )
