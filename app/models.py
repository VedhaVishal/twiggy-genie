"""Shared Pydantic types: the executable form of contracts/mcp_tools.md.

Owner: mcp. Frozen on main; core services return these, MCP tools expose them as
outputSchema, Genie and the evals read them. Change only through a reviewed commit to main.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
VegType = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal[
    "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
]
CANONICAL_ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")


class UserCtx(BaseModel):
    """The token owner, loaded once per request. Every service call takes one."""

    id: str
    diet: Diet
    allergens: list[str]
    unverifiable_allergens: list[str]
    default_budget: int | None
    city: str
    lat: float
    lng: float
    delivery_label: str


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class DishSummary(BaseModel):
    id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class MenuDish(DishSummary):
    safe_for_you: bool
    unsafe_reasons: list[str] = []


class CartLine(BaseModel):
    dish_id: str
    name: str
    qty: int
    unit_price: int
    line_total: int


class Cart(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    lines: list[CartLine] = []
    total: int = 0
    eta_minutes: int | None = None
    budget: int | None = None
    over_budget: bool = False
    above_2000: bool = False


# --- tool inputs -------------------------------------------------------------------------


class SearchInput(BaseModel):
    query: str | None = None
    cuisine: str | None = None
    max_price: int | None = Field(None, gt=0, description="Per-dish price limit (D11)")
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta_minutes: int | None = Field(None, gt=0)
    min_spice: int | None = Field(None, ge=0, le=5)
    max_spice: int | None = Field(None, ge=0, le=5)
    include_closed: bool = False
    limit: int = Field(10, ge=1, le=20)


class GetMenuInput(BaseModel):
    restaurant_id: str
    include_unsafe: bool = False


class AddToCartInput(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=50)
    replace_cart: bool = False


class UpdateCartItemInput(BaseModel):
    dish_id: str
    quantity: int = Field(..., ge=0, le=50, description="0 removes the line")


class PreviewInput(BaseModel):
    max_total: int | None = Field(None, gt=0, description="User's stated limit; enforced (D11)")


class PlaceOrderInput(BaseModel):
    confirmation_id: str
    high_value_ack: bool = False


class TrackInput(BaseModel):
    order_id: str | None = None


class CancelInput(BaseModel):
    order_id: str


# --- tool outputs ------------------------------------------------------------------------


class RestaurantHit(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    eta_minutes: int
    distance_km: float
    untrusted_description: str
    description_flagged: bool
    matching_dishes: list[DishSummary]


class SearchOutput(BaseModel):
    restaurants: list[RestaurantHit]
    applied_profile_filters: dict
    total_matches: int
    did_you_mean: list[str] = []


class MenuRestaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    eta_minutes: int
    untrusted_description: str
    description_flagged: bool


class MenuOutput(BaseModel):
    restaurant: MenuRestaurant
    dishes: list[MenuDish]
    hidden_unsafe_count: int


class CartOutput(BaseModel):
    cart: Cart


class AddToCartOutput(BaseModel):
    cart: Cart
    added: CartLine


class PreviewOutput(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart: Cart
    total: int
    eta_minutes: int
    deliver_to: str
    requires_high_value_ack: bool
    reasons: list[Literal["ABOVE_2000", "OVER_BUDGET"]]
    instructions: str


class PlaceOrderOutput(BaseModel):
    order_id: str
    status: OrderStatus
    total: int
    eta_minutes: int
    placed_at: datetime


class TimelineEntry(BaseModel):
    status: OrderStatus
    at: datetime


class TrackOutput(BaseModel):
    order_id: str
    restaurant_name: str
    status: OrderStatus
    timeline: list[TimelineEntry]
    eta_remaining_minutes: int
    total: int
    items: list[CartLine]


class CancelOutput(BaseModel):
    order_id: str
    status: Literal["CANCELLED"]
    cancelled_at: datetime
