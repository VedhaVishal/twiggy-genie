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
    is_test: bool = False  # from /api/eval/token: opening hours don't apply (D80)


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


MAX_ID, MAX_TEXT = 64, 200  # caps on free-text tool arguments


class SearchInput(BaseModel):
    query: str | None = Field(None, max_length=MAX_TEXT)
    cuisine: str | None = Field(None, max_length=MAX_TEXT)
    max_price: int | None = Field(None, gt=0, description="Per-dish price limit (D11)")
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta_minutes: int | None = Field(None, gt=0)
    min_spice: int | None = Field(None, ge=0, le=5)
    max_spice: int | None = Field(None, ge=0, le=5)
    include_closed: bool = False
    limit: int = Field(10, ge=1, le=20)


class GetMenuInput(BaseModel):
    restaurant_id: str = Field(..., max_length=MAX_ID)
    include_unsafe: bool = False


class AddToCartInput(BaseModel):
    dish_id: str = Field(..., max_length=MAX_ID)
    quantity: int = Field(1, ge=1, le=50)
    replace_cart: bool = Field(False, description="Not allowed with group_code")
    group_code: str | None = Field(
        None, max_length=MAX_ID, description="Act on this group cart (D43)"
    )


class UpdateCartItemInput(BaseModel):
    dish_id: str = Field(..., max_length=MAX_ID)
    quantity: int = Field(..., ge=0, le=50, description="0 removes the line")
    group_code: str | None = Field(
        None, max_length=MAX_ID, description="Act on this group cart (D43)"
    )
    member_no: int | None = Field(
        None, ge=1, description="Group owner only: remove this member's line (quantity must be 0)"
    )


class ViewCartInput(BaseModel):
    group_code: str | None = Field(
        None, max_length=MAX_ID, description="Act on this group cart (D43)"
    )


class PreviewInput(BaseModel):
    max_total: int | None = Field(None, gt=0, description="User's stated limit; enforced (D11)")
    group_code: str | None = Field(
        None, max_length=MAX_ID, description="Group owner only: preview the group cart"
    )


class PlaceOrderInput(BaseModel):
    confirmation_id: str = Field(..., max_length=MAX_ID)
    high_value_ack: bool = False


class TrackInput(BaseModel):
    order_id: str | None = Field(None, max_length=MAX_ID)


class CancelInput(BaseModel):
    order_id: str = Field(..., max_length=MAX_ID)


class JoinGroupInput(BaseModel):
    code: str = Field(..., max_length=MAX_ID)


class SavePreferenceInput(BaseModel):
    item: str = Field(min_length=1, max_length=40, description="Food or ingredient, e.g. mushroom")
    sentiment: Literal["like", "dislike", "forget"]


class PreferenceOutput(BaseModel):
    likes: list[str]
    dislikes: list[str]


class SuggestInput(BaseModel):
    limit: int = Field(5, ge=1, le=10)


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


class NameMatch(BaseModel):
    name: str
    id: str  # get_menu / add_to_cart by id work at any distance (D33)


class SearchOutput(BaseModel):
    restaurants: list[RestaurantHit]
    applied_profile_filters: dict
    total_matches: int
    did_you_mean: list[NameMatch] = []
    note: str | None = None  # why a named restaurant isn't listed, or which cities serve the dish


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


class GroupMember(BaseModel):
    member_no: int
    name: str
    is_owner: bool
    subtotal: int


class GroupLine(CartLine):
    """One member's line in a group cart (D43). The Cart itself merges lines per dish."""

    member_no: int
    added_by: str  # display name, or "Guest N"
    mine: bool  # added by the caller


class GroupInfo(BaseModel):
    group_id: str
    owner_name: str
    you_are_owner: bool
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    status: Literal["OPEN", "PLACED", "CLOSED", "EXPIRED"]
    expires_at: datetime
    order_id: str | None = None
    order_status: OrderStatus | None = None
    members: list[GroupMember]
    lines: list[GroupLine] = []  # who added what


class CartOutput(BaseModel):
    cart: Cart
    group: GroupInfo | None = None  # set when group_code was given


class AddToCartOutput(BaseModel):
    cart: Cart
    added: CartLine
    group: GroupInfo | None = None


class CreateGroupOutput(BaseModel):
    group: GroupInfo
    join_code: str
    join_url: str
    expires_at: datetime


class JoinGroupOutput(BaseModel):
    group: GroupInfo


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


class UsualDish(BaseModel):
    dish: DishSummary
    restaurant_id: str
    restaurant_name: str
    times_ordered: int
    total_qty: int
    last_ordered_at: datetime


class UsualRestaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    eta_minutes: int
    distance_km: float
    orders: int
    last_ordered_at: datetime


class TypicalSpend(BaseModel):
    median: int
    min: int
    max: int


class UsualHidden(BaseModel):
    unsafe_dishes: int
    closed_restaurants: int
    other_city: int


class UsualOutput(BaseModel):
    based_on_orders: int
    dishes: list[UsualDish]
    restaurants: list[UsualRestaurant]
    typical_spend: TypicalSpend | None
    hidden: UsualHidden


MealSlot = Literal["breakfast", "lunch", "snacks", "dinner", "late_night"]


class Suggestion(BaseModel):
    id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    open_now_by_hours: bool
    eta_minutes: int
    distance_km: float
    untrusted_description: str
    description_flagged: bool
    why: str
    suggested_dishes: list[DishSummary]


class Weather(BaseModel):
    temp_c: float
    raining: bool
    code: int


class SuggestOutput(BaseModel):
    slot: MealSlot
    ist_time: str
    restaurants: list[Suggestion]
    weather: Weather | None
    notes: list[str]
