from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.mixins import SoftDeleteMixin, utcnow

if TYPE_CHECKING:
    from app.models.account import Account
    from app.models.category import Category


product_config_attribute_values = Table(
    "product_configuration_attribute_values",
    Base.metadata,
    Column(
        "configuration_id",
        ForeignKey("product_configurations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "attribute_value_id",
        ForeignKey("attribute_values.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Product(SoftDeleteMixin, Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    product_name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    images: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    modified_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    category: Mapped["Category"] = relationship("Category", back_populates="products")
    configurations: Mapped[list["ProductConfiguration"]] = relationship(
        "ProductConfiguration",
        back_populates="product",
        cascade="all, delete-orphan",
    )
    reviews: Mapped[list["ReviewRating"]] = relationship(
        "ReviewRating",
        back_populates="product",
        cascade="all, delete-orphan",
    )
    gallery: Mapped[list["ProductGallery"]] = relationship(
        "ProductGallery",
        back_populates="product",
        cascade="all, delete-orphan",
    )

    def get_url(self) -> str:
        return f"/store/category/{self.category.slug}/{self.slug}/"

    @property
    def image_url(self) -> str:
        return f"/media/{self.images}" if self.images else ""

    @property
    def active_configurations(self) -> list["ProductConfiguration"]:
        return [c for c in self.configurations if c.is_active and not c.is_deleted]

    @property
    def price(self) -> Decimal:
        configs = self.active_configurations
        if not configs:
            return Decimal("0.00")
        return min(c.price for c in configs)

    @property
    def total_stock(self) -> int:
        return sum(c.stock for c in self.active_configurations)

    @property
    def average_review(self) -> float:
        active = [r.rating for r in self.reviews if r.status]
        if not active:
            return 0.0
        return float(sum(active) / len(active))

    @property
    def count_review(self) -> int:
        return sum(1 for r in self.reviews if r.status)

    @property
    def attribute_groups(self) -> dict[str, list["AttributeValue"]]:
        grouped: dict[str, dict[int, AttributeValue]] = {}
        for config in self.active_configurations:
            for av in config.attribute_values:
                attr_name = av.attribute.name
                grouped.setdefault(attr_name, {})[av.id] = av
        return {
            name: sorted(vals.values(), key=lambda x: x.value.lower())
            for name, vals in sorted(grouped.items(), key=lambda item: item[0].lower())
        }

    def __repr__(self) -> str:
        return f"<Product {self.product_name}>"


class Attribute(Base):
    __tablename__ = "attributes"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)

    values: Mapped[list["AttributeValue"]] = relationship(
        "AttributeValue",
        back_populates="attribute",
        cascade="all, delete-orphan",
        order_by="AttributeValue.value",
    )

    def __repr__(self) -> str:
        return f"<Attribute {self.name}>"


class AttributeValue(Base):
    __tablename__ = "attribute_values"
    __table_args__ = (UniqueConstraint("attribute_id", "value", name="uq_attr_value"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    attribute_id: Mapped[int] = mapped_column(
        ForeignKey("attributes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    value: Mapped[str] = mapped_column(String(100), nullable=False)

    attribute: Mapped["Attribute"] = relationship("Attribute", back_populates="values")

    def __str__(self) -> str:
        return f"{self.attribute.name}: {self.value}"

    def __repr__(self) -> str:
        return f"<AttributeValue {self.value}>"


class ProductConfiguration(SoftDeleteMixin, Base):
    __tablename__ = "product_configurations"
    __table_args__ = (
        UniqueConstraint("product_id", "configuration_signature", name="uq_product_config_sig"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stock: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    price: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), default=Decimal("0.00"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )
    configuration_signature: Mapped[str] = mapped_column(
        String(255), default="", index=True, nullable=False
    )

    product: Mapped["Product"] = relationship("Product", back_populates="configurations")
    attribute_values: Mapped[list["AttributeValue"]] = relationship(
        "AttributeValue",
        secondary=product_config_attribute_values,
    )

    @staticmethod
    def build_signature(attribute_values: list["AttributeValue"]) -> str:
        av_ids = sorted(str(av.id) for av in attribute_values)
        return "_".join(av_ids) if av_ids else ""

    def sync_signature(self) -> str:
        self.configuration_signature = self.build_signature(self.attribute_values)
        return self.configuration_signature

    def __repr__(self) -> str:
        return f"<ProductConfiguration id={self.id} product_id={self.product_id}>"


class ReviewRating(Base):
    __tablename__ = "review_ratings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    review: Mapped[str] = mapped_column(Text, default="", nullable=False)
    rating: Mapped[float] = mapped_column(Float, nullable=False)
    ip: Mapped[str] = mapped_column(String(45), default="", nullable=False)
    status: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    product: Mapped["Product"] = relationship("Product", back_populates="reviews")
    user: Mapped["Account"] = relationship("Account", back_populates="reviews")


class ProductGallery(Base):
    __tablename__ = "product_gallery"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image: Mapped[str] = mapped_column(String(255), nullable=False)

    product: Mapped["Product"] = relationship("Product", back_populates="gallery")

    @property
    def image_url(self) -> str:
        return f"/media/{self.image}" if self.image else ""
