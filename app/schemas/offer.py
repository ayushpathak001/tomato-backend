from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class OfferStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class DeliveryOfferCreate(BaseModel):
    order_id: UUID | int
    rider_id: UUID | int
    ttl_seconds: int = Field(default=20, ge=5, le=120)
    distance_km: float | None = Field(default=None, ge=0.0)


class DeliveryOfferDecision(BaseModel):
    action: str = Field(pattern="^(accept|reject)$")
    reason: str | None = Field(default=None, max_length=200)


class DeliveryOfferResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID | int
    order_id: UUID | int
    rider_id: UUID | int
    status: OfferStatus
    distance_km: float | None = None
    expires_at: datetime
    created_at: datetime | None = None
    responded_at: datetime | None = None
