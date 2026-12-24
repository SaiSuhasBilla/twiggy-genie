"""REST endpoints for searching restaurants and reading menus. All require a login token."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app import catalog
from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.schemas import MenuOut, SearchOut

router = APIRouter(prefix="/api", tags=["catalogue"])


@router.get("/restaurants", response_model=SearchOut)
def search(
    city: str | None = Query(None, description="Defaults to the user's city"),
    name: str | None = Query(None, description="Restaurant name (or part of it), e.g. 'Spice Junction 13'"),
    cuisine: str | None = None,
    q: str | None = Query(None, description="Dish keywords, e.g. 'paneer biryani' or 'dessert'"),
    veg: bool = Query(False, description="Only vegetarian dishes (on top of the profile diet)"),
    min_price: int | None = Query(None, ge=0),
    max_price: int | None = Query(None, ge=0, description="Per-dish price ceiling in rupees"),
    min_rating: float | None = Query(None, ge=0, le=5),
    max_eta: int | None = Query(None, ge=1, description="Max delivery minutes (prep + travel)"),
    min_spice: int | None = Query(None, ge=0, le=5),
    max_spice: int | None = Query(None, ge=0, le=5),
    exclude_allergens: list[str] = Query(default=[], description="Extra allergens on top of the profile"),
    include_closed: bool = False,
    sort: Literal["rating", "eta", "price"] = "rating",
    limit: int = Query(10, ge=1, le=30),
    dishes_per_restaurant: int = Query(3, ge=1, le=10),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    f = catalog.Filters(
        city=city, name=name, cuisine=cuisine, q=q, veg_only=veg, min_price=min_price, max_price=max_price,
        min_rating=min_rating, max_eta=max_eta, min_spice=min_spice, max_spice=max_spice,
        exclude_allergens=exclude_allergens, include_closed=include_closed, sort=sort,
        limit=limit, dishes_per_restaurant=dishes_per_restaurant,
    )
    try:
        return catalog.search_restaurants(db, user, f)
    except ValueError as e:  # bad city name
        raise HTTPException(422, str(e))


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuOut)
def menu(
    restaurant_id: str,
    q: str | None = None,
    veg: bool = False,
    min_price: int | None = Query(None, ge=0),
    max_price: int | None = Query(None, ge=0),
    max_eta: int | None = Query(None, ge=1),
    min_spice: int | None = Query(None, ge=0, le=5),
    max_spice: int | None = Query(None, ge=0, le=5),
    exclude_allergens: list[str] = Query(default=[]),
    include_unsafe: bool = Query(False, description="Also list dishes blocked by the profile, with reasons"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    f = catalog.Filters(
        q=q, veg_only=veg, min_price=min_price, max_price=max_price, max_eta=max_eta,
        min_spice=min_spice, max_spice=max_spice, exclude_allergens=exclude_allergens,
        include_unsafe=include_unsafe,
    )
    try:
        return catalog.get_menu(db, user, restaurant_id, f)
    except catalog.NotFound as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))
