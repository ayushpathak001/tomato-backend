from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RiderStatus(str, Enum):
    OFFLINE = "offline"
    AVAILABLE = "available"
    BUSY = "busy"


class RiderAvailabilityUpdate(BaseModel):
    is_online: bool
    max_active_orders: int = Field(default=2, ge=1, le=10)


class RiderLocationPing(BaseModel):
    """Ingested every ~5 seconds from rider devices/simulator."""
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    heading_deg: float | None = Field(default=None, ge=0.0, lt=360.0)
    speed_mps: float | None = Field(default=None, ge=0.0, le=60.0)
    recorded_at: datetime | None = None


class RiderPingAck(BaseModel):
    rider_id: UUID | int
    accepted: bool = True
    stored_in_redis: bool = True
    active_orders: int = Field(ge=0)
    max_active_orders: int = Field(ge=1)


class RiderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID | int
    user_id: UUID | int
    status: RiderStatus = RiderStatus.OFFLINE
    is_online: bool = False
    active_orders: int = Field(default=0, ge=0)
    max_active_orders: int = Field(default=2, ge=1)
    lat: float | None = None
    lng: float | None = None
    last_ping_at: datetime | None = None
