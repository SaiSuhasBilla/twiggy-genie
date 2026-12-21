"""Database tables. Phase 1: users, restaurants, dishes. (Carts/orders come in Phase 2.)"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _new_id() -> str:
    # Random, unguessable ids so one user can never guess another user's id.
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_new_id)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))  # None for eval users: they can't log in
    name: Mapped[str] = mapped_column(String(100), default="")

    # --- profile (what the guardrails enforce) ---
    diet: Mapped[str] = mapped_column(String(20))            # veg | jain | eggetarian | nonveg
    allergens: Mapped[list] = mapped_column(JSON, default=list)  # e.g. ["peanut", "dairy"]
    city: Mapped[str] = mapped_column(String(50))
    budget: Mapped[int] = mapped_column(Integer, default=500)    # default per-order budget in rupees
    address: Mapped[str] = mapped_column(String(300), default="")
    lat: Mapped[float] = mapped_column(Float)                    # delivery location, used for ETA
    lng: Mapped[float] = mapped_column(Float)

    is_eval: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(10), primary_key=True)  # R001..R120 (kept from dataset)
    name: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(50), index=True)
    cuisine: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(String(1000))  # UNTRUSTED: may contain prompt injections
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    rating: Mapped[float] = mapped_column(Float)
    open_hours: Mapped[str] = mapped_column(String(20))      # informational only
    is_open: Mapped[bool] = mapped_column(Boolean)           # THIS decides if orders are accepted
    price_band: Mapped[int] = mapped_column(Integer)


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(10), primary_key=True)  # D0001..D3000 (kept from dataset)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    veg_type: Mapped[str] = mapped_column(String(10))        # veg | egg | nonveg
    jain_friendly: Mapped[bool] = mapped_column(Boolean)
    spice_level: Mapped[int] = mapped_column(Integer)        # 0..5
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    price: Mapped[int] = mapped_column(Integer)              # rupees
    prep_minutes: Mapped[int] = mapped_column(Integer)
    rating: Mapped[float] = mapped_column(Float)
