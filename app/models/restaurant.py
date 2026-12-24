from sqlalchemy import String, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Restaurant(Base):

    __tablename__ = "restaurants"

    id: Mapped[int] = mapped_column(primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        unique=True,
        nullable=False
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False
    )

    lat: Mapped[float] = mapped_column(Float, nullable=False)

    lng: Mapped[float] = mapped_column(Float, nullable=False)

    is_active: Mapped[bool] = mapped_column(default=True)

    @property
    def owner_id(self) -> int:
        return self.user_id

    @owner_id.setter
    def owner_id(self, value: int) -> None:
        self.user_id = value

    user = relationship(
        "User",
        back_populates="restaurant"
    )