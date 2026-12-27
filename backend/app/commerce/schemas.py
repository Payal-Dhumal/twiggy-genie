from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DishSummary(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    eta_minutes: int | None = None
    rating: float


class RestaurantSearchItem(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    eta_minutes: int
    matching_dishes: list[DishSummary] = Field(default_factory=list)


class SearchRestaurantsInput(BaseModel):
    query: str | None = None
    cuisine: str | None = None
    veg_only: bool | None = None
    jain_only: bool | None = None
    max_price: int | None = Field(default=None, ge=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    exclude_allergens: list[str] | None = None
    open_only: bool = False
    limit: int = Field(default=5, ge=1, le=25)


class SearchRestaurantsOutput(BaseModel):
    city: str
    effective_diet: str
    effective_allergens: list[str]
    restaurants: list[RestaurantSearchItem]


class GetMenuInput(BaseModel):
    restaurant_id: str
    max_price: int | None = Field(default=None, ge=0)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    exclude_allergens: list[str] | None = None


class GetMenuOutput(BaseModel):
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    eta_minutes: int
    effective_diet: str
    effective_allergens: list[str]
    dishes: list[DishSummary]
    hidden_count: int


class AddToCartInput(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False
    exclude_allergens: list[str] | None = None
    diet_override: str | None = None


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    prep_minutes: int


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    version: int
    items: list[CartItemOut]
    total: int
    eta_minutes: int | None = None
    effective_diet: str
    effective_allergens: list[str]
    budget: int | None = None
    warnings: list[str] = Field(default_factory=list)


class PreviewOrderOutput(BaseModel):
    confirmation_id: str
    expires_at: str
    restaurant_id: str
    restaurant_name: str
    items: list[CartItemOut]
    total: int
    eta_minutes: int
    address: str
    needs_high_value_ack: bool
    effective_diet: str
    effective_allergens: list[str]
    warnings: list[str] = Field(default_factory=list)


class PlaceOrderInput(BaseModel):
    confirmation_id: str
    acknowledged_total: int | None = None


class PlaceOrderOutput(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: str
    total: int
    eta_minutes: int
    address: str
    placed_at: str


class TimelineEntry(BaseModel):
    stage: str
    reached: bool
    at: str


class TrackOrderInput(BaseModel):
    order_id: str | None = None


class TrackOrderOutput(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: str
    total: int
    eta_minutes: int
    address: str
    placed_at: str
    cancelled_at: str | None = None
    can_cancel: bool
    items: list[CartItemOut]
    timeline: list[TimelineEntry]


class CancelOrderInput(BaseModel):
    order_id: str


class CancelOrderOutput(BaseModel):
    order_id: str
    status: str
    cancelled_at: str


class ProfileOut(BaseModel):
    user_id: str
    email: str
    address: str
    city: str
    lat: float | None = None
    lng: float | None = None
    diet: str
    allergens: list[str]
    default_budget: int | None = None
    is_eval: bool = False


class ProfileUpdateInput(BaseModel):
    address: str | None = Field(default=None, max_length=500)
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=0)
