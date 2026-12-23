from sqlalchemy import ForeignKey, Integer, Boolean, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Rider(Base):

    __tablename__ = "riders"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        unique=True,
        nullable=False
    )

    capacity: Mapped[int] = mapped_column(
        Integer,
        default=2,
        nullable=False
    )

    active_orders: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False
    )

    is_available: Mapped[bool] = mapped_column(
        Boolean,
        default=True
    )

    last_seen: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    user = relationship(
        "User",
        back_populates="rider"
    )