import enum
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    String,
    Float,
    Enum,
    JSON,
    Numeric,
    func,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class OrderStatus(str, enum.Enum):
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


class Order(Base):

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)

    customer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )

    restaurant_id: Mapped[int] = mapped_column(
        ForeignKey("restaurants.id"),
        nullable=False
    )

    rider_id: Mapped[int | None] = mapped_column(
        ForeignKey("riders.id"),
        nullable=True
    )

    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, values_callable=lambda statuses: [status.value for status in statuses]),
        default=OrderStatus.CREATED,
        server_default=OrderStatus.CREATED.value,
        nullable=False
    )

    total: Mapped[float] = mapped_column(
        Numeric(10, 2),
        nullable=False
    )

    delivery_lat: Mapped[float] = mapped_column(Float, nullable=False)

    delivery_lng: Mapped[float] = mapped_column(Float, nullable=False)

    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    items_json: Mapped[list | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    @property
    def total_cents(self) -> int:
        return int((self.total or 0) * 100)

    @total_cents.setter
    def total_cents(self, value: int) -> None:
        self.total = value / 100

    @property
    def dropoff_lat(self) -> float:
        return self.delivery_lat

    @dropoff_lat.setter
    def dropoff_lat(self, value: float) -> None:
        self.delivery_lat = value

    @property
    def dropoff_lng(self) -> float:
        return self.delivery_lng

    @dropoff_lng.setter
    def dropoff_lng(self, value: float) -> None:
        self.delivery_lng = value