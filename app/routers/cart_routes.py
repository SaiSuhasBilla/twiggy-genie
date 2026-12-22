"""REST endpoints for the cart. Thin wrappers: the rules live in app/cart.py."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import cart
from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.schemas import CartAddIn, CartOut, CartSetIn

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
def get_cart(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return cart.view_cart(db, user)


@router.post("/items", response_model=CartOut)
def add_to_cart(body: CartAddIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return cart.add_item(db, user, body.dish_id, body.quantity, body.replace_cart)


@router.put("/items/{dish_id}", response_model=CartOut)
def set_quantity(dish_id: str, body: CartSetIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return cart.set_quantity(db, user, dish_id, body.quantity)


@router.delete("/items/{dish_id}", response_model=CartOut)
def remove_item(dish_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return cart.set_quantity(db, user, dish_id, 0)


@router.delete("", response_model=CartOut)
def clear(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return cart.clear_cart(db, user)
