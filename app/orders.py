"""Orders: preview -> confirmation id -> place -> track -> cancel.

THE KEY RULE (asked about in the walkthrough): place_order only works with a confirmation id that
preview_order created. The check lives HERE, in code. The AI is only told "show the preview and wait
for the user's yes"; even if it ignores that, place_order refuses:

    unknown id / someone else's id ........ INVALID_CONFIRMATION
    already used ............................ CONFIRMATION_ALREADY_USED
    older than CONFIRMATION_TTL_SECONDS ..... CONFIRMATION_EXPIRED
    cart changed since the preview .......... CONFIRMATION_STALE   (fingerprint no longer matches)
    dish no longer allowed / restaurant closed CART_INVALID       (guardrails run AGAIN)
    over budget or above Rs 2000 ............ EXTRA_CONFIRMATION_REQUIRED (needs a second explicit yes)

Order status is not advanced by a background job. It is worked out from the clock each time somebody
looks (see _schedule). That keeps it simple, survives server restarts and is easy to test.
"""
import math
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import cart, config, geo
from app.errors import ServiceError
from app.models import CartItem, Confirmation, Order, OrderItem, Restaurant, User
from app.schemas import (CartLineOut, OrderItemOut, OrderOut, PreviewOut, TimelineStep)

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = ("PLACED", "ACCEPTED", "PREPARING")   # once the rider has the food it can't be cancelled


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    """SQLite hands back datetimes without a timezone; ours are always UTC, so add it back."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ====================================================================== preview
def _checked_cart(db: Session, user: User):
    """Load the cart and run every hard rule on it. Used by BOTH preview and place."""
    lines = cart.cart_lines(db, user)
    if not lines:
        raise ServiceError("CART_EMPTY", "The cart is empty. Add dishes with add_to_cart first.")
    problems = cart.cart_problems(db, user, lines)
    if len({d.restaurant_id for _, d in lines}) > 1:
        problems.append({"code": "MIXED_RESTAURANTS", "message": "Cart holds more than one restaurant."})
    if problems:
        raise ServiceError("CART_INVALID", "Some items in the cart cannot be ordered: "
                           + "; ".join(p["message"] for p in problems), problems=problems)
    restaurant = db.get(Restaurant, lines[0][1].restaurant_id)
    prep = max(d.prep_minutes for _, d in lines)           # the kitchen cooks everything in parallel
    travel = geo.travel_minutes(geo.haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng))
    return lines, restaurant, prep, travel


def _line_out(line, dish) -> CartLineOut:
    return CartLineOut(dish_id=dish.id, name=dish.name, veg_type=dish.veg_type,
                       allergens=list(dish.allergens or []), unit_price=dish.price,
                       quantity=line.quantity, line_total=dish.price * line.quantity)


def preview_order(db: Session, user: User) -> PreviewOut:
    """Show exactly what would be ordered and hand out a single-use confirmation id."""
    lines, restaurant, prep, travel = _checked_cart(db, user)
    total = cart.cart_total(lines)
    flags = cart.spending_warnings(user, total)

    # Only one live confirmation per user: a new preview replaces the old one.
    db.execute(delete(Confirmation).where(Confirmation.user_id == user.id, Confirmation.used.is_(False)))
    conf = Confirmation(
        id="cnf_" + secrets.token_hex(8), user_id=user.id, cart_hash=cart.cart_hash(user, lines),
        expires_at=_now() + timedelta(seconds=config.CONFIRMATION_TTL_SECONDS),
    )
    db.add(conf)
    db.commit()

    message = "Show this preview to the user and wait for an explicit 'yes' before calling place_order."
    if flags:
        why = " and ".join({"over_budget": f"it is above their budget of Rs {user.budget}",
                            "high_value": f"it is above Rs {config.HIGH_VALUE_ORDER_LIMIT}"}[f] for f in flags)
        message += (f" This order needs a SECOND explicit confirmation because {why}. Tell the user, "
                    "ask again, and only after they agree call place_order with extra_confirmed=true.")
    return PreviewOut(
        confirmation_id=conf.id, expires_in_seconds=config.CONFIRMATION_TTL_SECONDS,
        restaurant_id=restaurant.id, restaurant_name=restaurant.name,
        items=[_line_out(l, d) for l, d in lines], total=total,
        delivery_address=cart.delivery_address(user), eta_minutes=geo.eta_minutes(prep, travel),
        budget=user.budget, over_budget="over_budget" in flags, high_value="high_value" in flags,
        needs_extra_confirmation=bool(flags), extra_confirmation_reasons=flags, message=message,
    )


# ====================================================================== place
def place_order(db: Session, user: User, confirmation_id: str, extra_confirmed: bool = False) -> OrderOut:
    """Place the order. Refuses unless the confirmation id is real, yours, unused, fresh and matches the cart."""
    conf = db.get(Confirmation, (confirmation_id or "").strip())
    if conf is None or conf.user_id != user.id:
        # same message for "doesn't exist" and "belongs to someone else": don't leak which ids exist
        raise ServiceError("INVALID_CONFIRMATION",
                           "Unknown confirmation id. Call preview_order, show the preview to the user, "
                           "get their 'yes', then use the confirmation_id it returned.")
    if conf.used:
        raise ServiceError("CONFIRMATION_ALREADY_USED", "This confirmation id was already used. Call preview_order again.")
    if _aware(conf.expires_at) < _now():
        raise ServiceError("CONFIRMATION_EXPIRED", "This confirmation id has expired. Call preview_order again and re-confirm with the user.")

    lines, restaurant, prep, travel = _checked_cart(db, user)   # guardrails run again, right before ordering
    if cart.cart_hash(user, lines) != conf.cart_hash:
        raise ServiceError("CONFIRMATION_STALE", "The cart or delivery address changed after the preview. "
                           "Call preview_order again and show the user the new preview.")

    total = cart.cart_total(lines)
    flags = cart.spending_warnings(user, total)
    if flags and not extra_confirmed:
        raise ServiceError(
            "EXTRA_CONFIRMATION_REQUIRED",
            f"This order (Rs {total}) needs a second explicit confirmation from the user ({', '.join(flags)}). "
            "Ask them again, then call place_order with extra_confirmed=true.",
            reasons=flags, total=total)

    # Claim the id with ONE atomic UPDATE ... WHERE used = false. If two requests race with the same id,
    # only one of them updates a row; the other sees rowcount 0 and is refused.
    claimed = db.execute(update(Confirmation)
                         .where(Confirmation.id == conf.id, Confirmation.used.is_(False))
                         .values(used=True)).rowcount
    if claimed != 1:
        db.rollback()
        raise ServiceError("CONFIRMATION_ALREADY_USED", "This confirmation id was already used.")

    order = Order(
        id="ORD-" + secrets.token_hex(5).upper(), user_id=user.id, restaurant_id=restaurant.id,
        status="PLACED", total=total, delivery_address=cart.delivery_address(user),
        prep_minutes=prep, travel_minutes=travel, placed_at=_now(),
    )
    db.add(order)
    db.flush()
    for line, dish in lines:
        db.add(OrderItem(order_id=order.id, dish_id=dish.id, name=dish.name,
                         unit_price=dish.price, quantity=line.quantity))
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))   # the cart is now an order
    db.commit()
    return order_out(db, order)


# ====================================================================== tracking (the simulator)
def _schedule(order: Order) -> dict[str, float]:
    """Seconds after placed_at at which each stage begins. One delivery minute = SIM_SECONDS_PER_MINUTE.
    Total time to DELIVERED corresponds to the quoted ETA (prep + travel)."""
    s = config.SIM_SECONDS_PER_MINUTE
    out_for_delivery = max(order.prep_minutes * s, config.SIM_PREPARE_AFTER_S + 6)
    return {
        "PLACED": 0.0,
        "ACCEPTED": float(config.SIM_ACCEPT_AFTER_S),
        "PREPARING": float(config.SIM_PREPARE_AFTER_S),
        "OUT_FOR_DELIVERY": out_for_delivery,
        "DELIVERED": out_for_delivery + order.travel_minutes * s,
    }


def _stage_at(order: Order, elapsed: float) -> str:
    current = "PLACED"
    for stage, start in _schedule(order).items():
        if elapsed >= start:
            current = stage
    return current


def refresh_status(db: Session, order: Order, now: datetime | None = None) -> Order:
    """Bring order.status up to date with the clock (cancelled and delivered orders never change)."""
    if order.status in ("CANCELLED", "DELIVERED"):
        return order
    elapsed = ((now or _now()) - _aware(order.placed_at)).total_seconds()
    new_status = _stage_at(order, elapsed)
    if new_status != order.status:
        order.status = new_status
        db.commit()
    return order


def order_out(db: Session, order: Order, now: datetime | None = None) -> OrderOut:
    now = now or _now()
    refresh_status(db, order, now)
    placed = _aware(order.placed_at)
    schedule = _schedule(order)
    cancelled = order.status == "CANCELLED"
    elapsed = ((_aware(order.cancelled_at) if cancelled else now) - placed).total_seconds()

    timeline = []
    for stage, start in schedule.items():
        reached = elapsed >= start
        if cancelled and not reached:
            continue                      # a cancelled order never reached these stages
        timeline.append(TimelineStep(status=stage, reached=reached, at=placed + timedelta(seconds=start)))
    if cancelled:
        timeline.append(TimelineStep(status="CANCELLED", reached=True, at=_aware(order.cancelled_at)))

    s = config.SIM_SECONDS_PER_MINUTE
    done = order.status in ("DELIVERED", "CANCELLED")
    remaining = 0 if done or s <= 0 else max(0, math.ceil((schedule["DELIVERED"] - elapsed) / s))

    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id))
    restaurant = db.get(Restaurant, order.restaurant_id)
    return OrderOut(
        order_id=order.id, status=order.status, restaurant_id=restaurant.id, restaurant_name=restaurant.name,
        items=[OrderItemOut(dish_id=i.dish_id, name=i.name, quantity=i.quantity, unit_price=i.unit_price,
                            line_total=i.unit_price * i.quantity) for i in items],
        total=order.total, delivery_address=order.delivery_address, placed_at=placed,
        eta_minutes=geo.eta_minutes(order.prep_minutes, order.travel_minutes),
        eta_remaining_minutes=remaining, cancellable=order.status in CANCELLABLE,
        timeline=timeline, cancelled_at=_aware(order.cancelled_at) if order.cancelled_at else None,
    )


def _get_own_order(db: Session, user: User, order_id: str | None) -> Order:
    """A user can only ever see their own orders. Someone else's id looks exactly like a missing one."""
    if order_id:
        order = db.get(Order, order_id.strip().upper())
        if order is None or order.user_id != user.id:
            raise ServiceError("ORDER_NOT_FOUND", f"No order {order_id!r} on your account.", 404)
        return order
    order = db.scalar(select(Order).where(Order.user_id == user.id)
                      .order_by(Order.placed_at.desc(), Order.id.desc()).limit(1))
    if order is None:
        raise ServiceError("ORDER_NOT_FOUND", "You have no orders yet.", 404)
    return order


def track_order(db: Session, user: User, order_id: str | None = None) -> OrderOut:
    """Status of one order (or the most recent one if no id is given)."""
    return order_out(db, _get_own_order(db, user, order_id))


def list_orders(db: Session, user: User, limit: int = 20) -> list[OrderOut]:
    orders = db.scalars(select(Order).where(Order.user_id == user.id)
                        .order_by(Order.placed_at.desc(), Order.id.desc()).limit(limit))
    return [order_out(db, o) for o in orders]


def cancel_order(db: Session, user: User, order_id: str) -> OrderOut:
    """Cancel an order that the rider has not picked up yet."""
    order = refresh_status(db, _get_own_order(db, user, order_id))
    if order.status == "CANCELLED":
        raise ServiceError("ALREADY_CANCELLED", "This order is already cancelled.")
    if order.status not in CANCELLABLE:
        raise ServiceError("NOT_CANCELLABLE",
                           f"Too late to cancel: the order is already {order.status}.", status_now=order.status)
    order.status = "CANCELLED"
    order.cancelled_at = _now()
    db.commit()
    return order_out(db, order)
