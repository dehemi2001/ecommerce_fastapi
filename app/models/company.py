from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Company(Base):
    __tablename__ = "company"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    logo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cover_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    address: Mapped[str] = mapped_column(Text, default="", nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="", nullable=False)
    phone: Mapped[str] = mapped_column(String(30), default="", nullable=False)
    open_hours: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    facebook_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    twitter_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    instagram_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    about_us: Mapped[str] = mapped_column(Text, default="", nullable=False)
    terms_conditions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    privacy_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)

    @property
    def logo_url(self) -> str:
        return f"/media/{self.logo}" if self.logo else ""

    @property
    def cover_image_url(self) -> str:
        return f"/media/{self.cover_image}" if self.cover_image else ""

    def __repr__(self) -> str:
        return f"<Company {self.name}>"
