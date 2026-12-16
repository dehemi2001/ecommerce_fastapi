from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Column, Date, ForeignKey, Integer, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.account import Account
    from app.models.store import AttributeValue, Product


cart_item_attribute_values = Table(
    "cart_item_attribute_values",
    Base.metadata,
    Column(
        "cart_item_id",
        ForeignKey("cart_items.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "attribute_value_id",
        ForeignKey("attribute_values.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Cart(Base):
    __tablename__ = "carts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    cart_id: Mapped[str] = mapped_column(String(250), unique=True, index=True, nullable=False)
    date_added: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)

    items: Mapped[list["CartItem"]] = relationship(
        "CartItem", back_populates="cart", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Cart {self.cart_id}>"


class CartItem(Base):
    __tablename__ = "cart_items"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cart_id: Mapped[int | None] = mapped_column(
        ForeignKey("carts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    user: Mapped["Account | None"] = relationship("Account")
    product: Mapped["Product"] = relationship("Product")
    cart: Mapped["Cart | None"] = relationship("Cart", back_populates="items")
    attribute_values: Mapped[list["AttributeValue"]] = relationship(
        "AttributeValue",
        secondary=cart_item_attribute_values,
    )

    @property
    def signature(self) -> str:
        av_ids = sorted(str(av.id) for av in self.attribute_values)
        return "_".join(av_ids)

    @property
    def price(self) -> Decimal:
        target_sig = self.signature
        for config in self.product.active_configurations:
            if config.configuration_signature == target_sig:
                return config.price
        return self.product.price

    @property
    def sub_total(self) -> Decimal:
        return self.price * self.quantity
