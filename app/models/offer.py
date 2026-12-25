import enum
from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Enum,
    Float,
    DateTime,
    func
)

from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class OfferStatus(str, enum.Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class DeliveryOffer(Base):

    __tablename__ = "delivery_offers"

    id: Mapped[int] = mapped_column(primary_key=True)

    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id"),
        nullable=False
    )

    rider_id: Mapped[int] = mapped_column(
        ForeignKey("riders.id"),
        nullable=False
    )

    status: Mapped[OfferStatus] = mapped_column(
        Enum(OfferStatus, values_callable=lambda statuses: [status.value for status in statuses]),
        default=OfferStatus.PENDING,
        server_default=OfferStatus.PENDING.value,
    )
    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )