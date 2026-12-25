import enum
from datetime import datetime

from sqlalchemy import Float, ForeignKey, Integer, Boolean, DateTime, Enum, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class RiderStatus(str, enum.Enum):
    OFFLINE = "offline"
    AVAILABLE = "available"
    BUSY = "busy"


class Rider(Base):

    __tablename__ = "riders"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        unique=True,
        nullable=False
    )

    active_orders: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False
    )

    is_online: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
    )

    max_active_orders: Mapped[int] = mapped_column(
        Integer,
        default=2,
        server_default="2",
        nullable=False,
    )

    status: Mapped[RiderStatus] = mapped_column(
        Enum(RiderStatus, values_callable=lambda roles: [role.value for role in roles]),
        default=RiderStatus.OFFLINE,
        server_default=RiderStatus.OFFLINE.value,
        nullable=False,
    )

    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)

    last_ping_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    @property
    def capacity(self) -> int:
        return self.max_active_orders

    @capacity.setter
    def capacity(self, value: int) -> None:
        self.max_active_orders = value

    @property
    def is_available(self) -> bool:
        return self.is_online

    @is_available.setter
    def is_available(self, value: bool) -> None:
        self.is_online = value

    last_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    user = relationship(
        "User",
        back_populates="rider"
    )