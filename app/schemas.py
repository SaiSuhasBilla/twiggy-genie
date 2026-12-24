"""Request and response shapes (Pydantic). FastAPI uses these to validate input,
shape output and generate the /docs page automatically."""
import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import vocab

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------- profile / auth
class ProfileUpdate(BaseModel):
    """Profile fields. Everything optional here; subclasses make some required."""
    name: str | None = Field(None, max_length=100)
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = Field(None, ge=1, le=100000)
    address: str | None = Field(None, max_length=300)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @field_validator("diet")
    @classmethod
    def _diet(cls, v):
        return None if v is None else vocab.normalize_diet(v)

    @field_validator("allergens")
    @classmethod
    def _allergens(cls, v):
        return None if v is None else vocab.normalize_allergens(v)

    @field_validator("city")
    @classmethod
    def _city(cls, v):
        return None if v is None else vocab.normalize_city(v)


class SignupIn(ProfileUpdate):
    email: str
    password: str = Field(min_length=8, max_length=128)
    diet: str   # required at signup: we never guess someone's diet
    city: str   # required: decides which restaurants they see

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("invalid email address")
        return v


class LoginIn(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        return v.strip().lower()


class EvalProfileIn(ProfileUpdate):
    """Body of POST /api/eval/token. Missing fields get safe defaults."""
    diet: str = "veg"          # unspecified -> strictest common choice, never serve meat by mistake
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(500, ge=1, le=100000)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str | None
    name: str
    diet: str
    allergens: list[str]
    city: str
    budget: int
    address: str
    lat: float
    lng: float


class AuthOut(BaseModel):
    token: str
    user: UserOut


# ---------------------------------------------------------------- catalogue
class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    eta_minutes: int            # prep + travel to the user's location
    rating: float
    blocked_reasons: list[str] = []   # only filled when include_unsafe=true


class RestaurantInfo(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    price_band: int
    is_open: bool               # false = cannot take orders
    open_hours: str
    description: str            # sanitised: instruction-like sentences removed
    description_sanitized: bool # true if something was removed
    distance_km: float
    travel_minutes: int


class RestaurantOut(RestaurantInfo):
    eta_minutes: int            # fastest matching dish: prep + travel
    matching_dish_count: int
    matching_dishes: list[DishOut]


class RestaurantRef(BaseModel):
    """A short pointer to a restaurant, used for 'did you mean' suggestions."""
    id: str
    name: str
    cuisine: str
    is_open: bool


class SearchOut(BaseModel):
    city: str
    profile_filters_applied: dict   # {"diet": ..., "allergens": [...]} - always enforced server-side
    total_matches: int
    restaurants: list[RestaurantOut]
    hidden_dish_count: int          # matching dishes hidden because they break the profile
    hidden_due_to_profile: dict[str, int]   # e.g. {"allergen:shellfish": 12}
    did_you_mean: list[RestaurantRef] = []  # only when a restaurant NAME was searched and nothing matched


class MenuOut(BaseModel):
    restaurant: RestaurantInfo
    orderable: bool
    profile_filters_applied: dict
    dishes: list[DishOut]
    hidden_dish_count: int
    hidden_due_to_profile: dict[str, int]
    unsafe_dishes: list[DishOut] = []   # only with include_unsafe=true; each has blocked_reasons


# ---------------------------------------------------------------- cart and orders (Phase 2)
class CartAddIn(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=20, description="How many to ADD to the cart")
    replace_cart: bool = Field(False, description="If the cart holds another restaurant's dishes, empty it first")


class CartSetIn(BaseModel):
    quantity: int = Field(ge=0, le=20, description="New exact quantity; 0 removes the dish")


class PlaceOrderIn(BaseModel):
    confirmation_id: str
    extra_confirmed: bool = Field(
        False,
        description="True only after the user explicitly agreed a SECOND time to the warning shown by "
                    "preview_order (over budget, or above Rs 2000)")


class CartLineOut(BaseModel):
    dish_id: str
    name: str
    veg_type: str
    allergens: list[str]
    unit_price: int
    quantity: int
    line_total: int


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLineOut] = []
    item_count: int = 0
    total: int = 0
    budget: int
    over_budget: bool = False
    high_value: bool = False
    warnings: list[str] = []
    problems: list[dict] = Field(default_factory=list, description="Lines that can't be ordered right now, with reasons")


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_in_seconds: int
    restaurant_id: str
    restaurant_name: str
    items: list[CartLineOut]
    total: int
    delivery_address: str
    eta_minutes: int
    budget: int
    over_budget: bool
    high_value: bool
    needs_extra_confirmation: bool
    extra_confirmation_reasons: list[str]
    message: str


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class TimelineStep(BaseModel):
    status: str
    reached: bool
    at: datetime | None = None


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemOut]
    total: int
    delivery_address: str
    placed_at: datetime
    eta_minutes: int
    eta_remaining_minutes: int
    cancellable: bool
    timeline: list[TimelineStep]
    cancelled_at: datetime | None = None
