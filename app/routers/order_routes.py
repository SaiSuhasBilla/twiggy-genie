"""REST endpoints for orders. Thin wrappers: the rules live in app/orders.py."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import orders
from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.schemas import OrderOut, PlaceOrderIn, PreviewOut

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=PreviewOut)
def preview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Step 1: show what would be ordered and get a single-use confirmation id."""
    return orders.preview_order(db, user)


@router.post("", response_model=OrderOut, status_code=201)
def place(body: PlaceOrderIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Step 2: place the order. Needs the confirmation id from /preview."""
    return orders.place_order(db, user, body.confirmation_id, body.extra_confirmed)


@router.get("", response_model=list[OrderOut])
def my_orders(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return orders.list_orders(db, user)


@router.get("/{order_id}", response_model=OrderOut)
def track(order_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return orders.track_order(db, user, order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel(order_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return orders.cancel_order(db, user, order_id)
