from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class OrderStatus(str, Enum):
    PENDING_PAYMENT = "pending_payment"
    CREATED = "created"
    PLACED = "placed"
    ACCEPTED = "accepted"
    PREPARING = "preparing"
    READY = "ready"
    READY_FOR_DISPATCH = "ready_for_dispatch"
    DISPATCHING = "dispatching"
    ASSIGNED = "assigned"
    PICKED_UP = "picked_up"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class GeoPoint(BaseModel):
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)


class OrderItemInput(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    quantity: int = Field(ge=1, le=50)
    unit_price_cents: int = Field(ge=0)


class OrderCreate(BaseModel):
    restaurant_id: UUID | int
    items: list[OrderItemInput] = Field(min_length=1)
    dropoff: GeoPoint
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)


class OrderStatusUpdate(BaseModel):
    status: OrderStatus
    reason: str | None = Field(default=None, max_length=250)


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID | int
    customer_id: UUID | int
    restaurant_id: UUID | int
    rider_id: UUID | int | None = None
    status: OrderStatus
    total_cents: int = Field(ge=0)
    dropoff_lat: float
    dropoff_lng: float
    created_at: datetime | None = None
    updated_at: datetime | None = None


class OrderTrackingEvent(BaseModel):
    """Payload pushed over SSE or WebSocket to customers."""
    order_id: UUID | int
    status: OrderStatus
    rider_id: UUID | int | None = None
    rider_location: GeoPoint | None = None
    distance_km: float | None = Field(default=None, ge=0.0)
    eta_seconds: int | None = Field(default=None, ge=0)
    updated_at: datetime
