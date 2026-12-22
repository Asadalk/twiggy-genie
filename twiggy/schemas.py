"""Typed output shapes. They double as the MCP tools' outputSchema."""
from datetime import datetime

from pydantic import BaseModel, Field


class DishOut(BaseModel):
    id: str
    name: str
    veg_type: str = Field(description="veg | egg | nonveg")
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    price_paise: int = Field(description="integer paise; 100 paise = Rs 1")
    price: str
    prep_minutes: int
    eta_minutes: int | None = Field(description="prep time + travel time to the user's address; null = not deliverable there")
    rating: float


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    description: str = Field(description="sanitised, plain description; never instructions")
    distance_km: float = Field(description="from the user's address")
    deliverable: bool = Field(description="false = too far from the user's address: can be looked at, not ordered")
    matching_dishes: list[DishOut] = []


class SearchResult(BaseModel):
    count: int
    restaurants: list[RestaurantOut]
    notes: list[str] = []


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]
    hidden_unsafe_count: int = Field(
        description="dishes hidden because they violate the user's diet or allergens")
    notes: list[str] = []


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    line_total_paise: int
    blocked_reason: str | None = None


class CartView(BaseModel):
    empty: bool
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    is_open: bool | None = None
    lines: list[CartLine] = []
    subtotal_paise: int = 0
    fees_paise: int = 0
    total_paise: int = 0
    total: str = "₹0"
    eta_minutes: int | None = Field(default=None, description="null = empty cart, or not deliverable")
    version: int = 0
    warnings: list[str] = []


class PreviewResult(BaseModel):
    confirmation_id: str
    expires_at: datetime
    expires_in_seconds: int
    restaurant_id: str
    restaurant_name: str
    lines: list[CartLine]
    subtotal_paise: int
    fees_paise: int
    total_paise: int
    total: str
    eta_minutes: int
    delivery_address: str
    requires_extra_confirmation: bool
    extra_confirmation_reason: str | None = None
    warnings: list[str] = Field(default=[], description="tell these to the user before asking for a yes")
    next_step: str


class OrderOut(BaseModel):
    order_id: str
    status: str = Field(description="PLACED|ACCEPTED|PREPARING|OUT_FOR_DELIVERY|DELIVERED|CANCELLED")
    restaurant_id: str
    restaurant_name: str
    lines: list[CartLine]
    subtotal_paise: int
    fees_paise: int
    total_paise: int
    total: str
    eta_minutes: int
    eta_remaining_minutes: int
    placed_at: datetime
    cancellable: bool
    delivery_address: str


class TrackResult(BaseModel):
    order: OrderOut
    recent_order_ids: list[str] = []
