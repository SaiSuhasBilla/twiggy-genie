"""The cart - business logic shared by the REST routes (Phase 2) and the MCP tools (Phase 3).

Rules enforced here, in code (the AI cannot skip them):
  * the dish must exist, its restaurant must be open and in the user's city
  * the dish must pass the user's diet + allergen profile (policy.py) - checked AGAIN here even
    though search already filtered, because the agent can pass any dish id it likes
  * one restaurant per cart
  * at most MAX_QTY_PER_DISH of one dish
Any change to the cart cancels the user's unused confirmation ids (you must preview again).
"""
import hashlib

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import policy
from app.config import HIGH_VALUE_ORDER_LIMIT, MAX_QTY_PER_DISH
from app.errors import ServiceError
from app.models import CartItem, Confirmation, Dish, Restaurant, User
from app.schemas import CartLineOut, CartOut


# ---------------------------------------------------------------- reading the cart
def cart_lines(db: Session, user: User) -> list[tuple[CartItem, Dish]]:
    """The user's cart as (line, dish) pairs, in the order things were added."""
    rows = db.execute(
        select(CartItem, Dish).join(Dish, Dish.id == CartItem.dish_id)
        .where(CartItem.user_id == user.id).order_by(CartItem.id)
    ).all()
    return [(line, dish) for line, dish in rows]


def delivery_address(user: User) -> str:
    """Where the food goes. ALWAYS taken from the user's profile, never from the AI or the chat text."""
    return user.address.strip() or f"{user.city} (default city-centre location)"


def cart_total(lines) -> int:
    return sum(dish.price * line.quantity for line, dish in lines)


def cart_hash(user: User, lines) -> str:
    """A fingerprint of exactly what would be ordered: who, where, which dishes, how many, at what price.
    The confirmation id is tied to this, so changing anything afterwards makes the id useless."""
    parts = [user.id, delivery_address(user), f"{user.lat:.4f},{user.lng:.4f}"]
    parts += sorted(f"{dish.id}:{line.quantity}:{dish.price}" for line, dish in lines)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def spending_warnings(user: User, total: int) -> list[str]:
    """Reasons an order needs a SECOND explicit yes (soft limits, unlike allergens which are hard blocks)."""
    reasons = []
    if total > user.budget:
        reasons.append("over_budget")
    if total > HIGH_VALUE_ORDER_LIMIT:
        reasons.append("high_value")
    return reasons


# ---------------------------------------------------------------- the hard rules for one dish
def dish_problem(user: User, dish: Dish, restaurant: Restaurant) -> tuple[str, str, list[str]] | None:
    """Why this user cannot order this dish right now: (code, message, reasons), or None if it is fine."""
    if not restaurant.is_open:
        return "RESTAURANT_CLOSED", f"{restaurant.name} is closed right now and cannot take orders.", []
    if restaurant.city != user.city:
        return ("WRONG_CITY", f"{restaurant.name} is in {restaurant.city}, but your delivery city is {user.city}.", [])
    reasons = policy.dish_violations(dish, user.diet, user.allergens)
    if reasons:
        return ("BLOCKED_BY_PROFILE",
                f"{dish.name} does not fit your profile ({', '.join(reasons)}).", reasons)
    return None


def cart_problems(db: Session, user: User, lines) -> list[dict]:
    """Every line that can't be ordered right now (e.g. the profile changed after adding)."""
    out = []
    for line, dish in lines:
        p = dish_problem(user, dish, db.get(Restaurant, dish.restaurant_id))
        if p:
            out.append({"dish_id": dish.id, "name": dish.name, "code": p[0], "message": p[1], "reasons": p[2]})
    return out


# ---------------------------------------------------------------- building the response
def view_cart(db: Session, user: User) -> CartOut:
    lines = cart_lines(db, user)
    if not lines:
        return CartOut(budget=user.budget)
    restaurant = db.get(Restaurant, lines[0][1].restaurant_id)
    total = cart_total(lines)
    warnings = []
    flags = spending_warnings(user, total)
    if "over_budget" in flags:
        warnings.append(f"Total Rs {total} is above your budget of Rs {user.budget}.")
    if "high_value" in flags:
        warnings.append(f"Total Rs {total} is above Rs {HIGH_VALUE_ORDER_LIMIT}; the user must confirm twice.")
    return CartOut(
        restaurant_id=restaurant.id, restaurant_name=restaurant.name,
        items=[CartLineOut(dish_id=d.id, name=d.name, veg_type=d.veg_type, allergens=list(d.allergens or []),
                           unit_price=d.price, quantity=l.quantity, line_total=d.price * l.quantity)
               for l, d in lines],
        item_count=sum(l.quantity for l, _ in lines), total=total, budget=user.budget,
        over_budget="over_budget" in flags, high_value="high_value" in flags,
        warnings=warnings, problems=cart_problems(db, user, lines),
    )


# ---------------------------------------------------------------- changing the cart
def _cart_changed(db: Session, user: User) -> None:
    """Cancel the user's unused confirmation ids: the cart is different now, so they must preview again."""
    db.execute(delete(Confirmation).where(Confirmation.user_id == user.id, Confirmation.used.is_(False)))


def _get_dish(db: Session, dish_id: str) -> tuple[Dish, Restaurant]:
    dish = db.get(Dish, (dish_id or "").strip().upper())
    if dish is None:
        raise ServiceError("DISH_NOT_FOUND", f"No dish with id {dish_id!r}. Use a dish id from search_restaurants or get_menu.", 404)
    return dish, db.get(Restaurant, dish.restaurant_id)


def add_item(db: Session, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False) -> CartOut:
    dish, restaurant = _get_dish(db, dish_id)

    problem = dish_problem(user, dish, restaurant)   # hard rules: allergens, diet, closed, wrong city
    if problem:
        raise ServiceError(problem[0], problem[1], reasons=problem[2], dish_id=dish.id)

    lines = cart_lines(db, user)
    if lines and lines[0][1].restaurant_id != dish.restaurant_id:
        if not replace_cart:
            other = db.get(Restaurant, lines[0][1].restaurant_id)
            raise ServiceError(
                "CART_HAS_OTHER_RESTAURANT",
                f"Your cart has dishes from {other.name}. A cart can hold one restaurant only. "
                "Ask the user whether to empty the cart and switch, then call again with replace_cart=true.",
                current_restaurant=other.name)
        db.execute(delete(CartItem).where(CartItem.user_id == user.id))
        lines = []

    existing = next((l for l, d in lines if d.id == dish.id), None)
    new_qty = (existing.quantity if existing else 0) + quantity
    if new_qty > MAX_QTY_PER_DISH:
        raise ServiceError("QUANTITY_LIMIT", f"At most {MAX_QTY_PER_DISH} of one dish per order.")
    if existing:
        existing.quantity = new_qty
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=new_qty))
    _cart_changed(db, user)
    db.commit()
    return view_cart(db, user)


def set_quantity(db: Session, user: User, dish_id: str, quantity: int) -> CartOut:
    """Set an exact quantity for a dish that is already in the cart (0 removes it)."""
    dish_id = (dish_id or "").strip().upper()
    line = db.scalar(select(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish_id))
    if line is None:
        raise ServiceError("NOT_IN_CART", f"{dish_id} is not in your cart.", 404)
    if quantity <= 0:
        db.delete(line)
    elif quantity > MAX_QTY_PER_DISH:
        raise ServiceError("QUANTITY_LIMIT", f"At most {MAX_QTY_PER_DISH} of one dish per order.")
    else:
        line.quantity = quantity
    _cart_changed(db, user)
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> CartOut:
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    _cart_changed(db, user)
    db.commit()
    return view_cart(db, user)
