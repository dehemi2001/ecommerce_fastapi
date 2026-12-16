from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.mixins import utcnow

if TYPE_CHECKING:
    from app.models.order import Order, Payment
    from app.models.store import ReviewRating


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    first_name: Mapped[str] = mapped_column(String(50), nullable=False)
    last_name: Mapped[str] = mapped_column(String(50), nullable=False)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    phone_number: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    date_joined: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_login: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=True
    )
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_staff: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    profile: Mapped["UserProfile | None"] = relationship(
        "UserProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    orders: Mapped[list["Order"]] = relationship("Order", back_populates="user")
    payments: Mapped[list["Payment"]] = relationship("Payment", back_populates="user")
    reviews: Mapped[list["ReviewRating"]] = relationship("ReviewRating", back_populates="user")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def is_authenticated(self) -> bool:
        return True

    def __repr__(self) -> str:
        return f"<Account {self.email}>"


class UserProfile(Base):
    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    address_line_1: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    address_line_2: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    profile_picture: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(50), default="", nullable=False)
    country: Mapped[str] = mapped_column(String(50), default="", nullable=False)

    user: Mapped["Account"] = relationship("Account", back_populates="profile")

    @property
    def full_address(self) -> str:
        return f"{self.address_line_1} {self.address_line_2}".strip()

    @property
    def profile_picture_url(self) -> str:
        return f"/media/{self.profile_picture}" if self.profile_picture else ""

    def __repr__(self) -> str:
        return f"<UserProfile user_id={self.user_id}>"
