from decimal import Decimal
import uuid

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    Account,
    AttributeValue,
    Cart,
    CartItem,
    Product,
    ProductConfiguration,
)


def get_or_create_cart_key(request: Request) -> str:
    cart_key = request.session.get("cart_id")
    if not cart_key:
        cart_key = uuid.uuid4().hex
        request.session["cart_id"] = cart_key
    return cart_key


def _cart_item_options():
    return (
        selectinload(CartItem.product)
        .selectinload(Product.category),
        selectinload(CartItem.product)
        .selectinload(Product.configurations)
        .selectinload(ProductConfiguration.attribute_values)
        .selectinload(AttributeValue.attribute),
        selectinload(CartItem.attribute_values).selectinload(AttributeValue.attribute),
    )


async def get_cart_items(
    request: Request,
    db: AsyncSession,
    user: Account | None,
) -> list[CartItem]:
    if user is not None:
        stmt = (
            select(CartItem)
            .options(*_cart_item_options())
            .where(CartItem.user_id == user.id, CartItem.is_active.is_(True))
            .order_by(CartItem.id.asc())
        )
        res = await db.execute(stmt)
        return list(res.scalars().unique().all())

    cart_key = request.session.get("cart_id")
    if not cart_key:
        return []
    stmt = (
        select(CartItem)
        .options(*_cart_item_options())
        .join(Cart, CartItem.cart_id == Cart.id)
        .where(Cart.cart_id == cart_key, CartItem.is_active.is_(True))
        .order_by(CartItem.id.asc())
    )
    res = await db.execute(stmt)
    return list(res.scalars().unique().all())


async def get_cart_summary(
    request: Request,
    db: AsyncSession,
    user: Account | None,
) -> dict:
    items = await get_cart_items(request, db, user)
    total = Decimal("0.00")
    quantity = 0
    for item in items:
        total += item.price * item.quantity
        quantity += item.quantity
    return {
        "total": total,
        "quantity": quantity,
        "cart_items": items,
        "grand_total": total,
    }


async def merge_guest_cart(
    request: Request,
    db: AsyncSession,
    user: Account,
) -> None:
    """Merge any anonymous session cart into the authenticated user's cart."""
    cart_key = request.session.get("cart_id")
    if not cart_key:
        return

    cart_res = await db.execute(select(Cart).where(Cart.cart_id == cart_key))
    guest_cart = cart_res.scalar_one_or_none()
    if guest_cart is None:
        return

    guest_items_res = await db.execute(
        select(CartItem)
        .options(selectinload(CartItem.attribute_values))
        .where(CartItem.cart_id == guest_cart.id)
    )
    guest_items = list(guest_items_res.scalars().unique().all())
    if not guest_items:
        return

    user_items_res = await db.execute(
        select(CartItem)
        .options(selectinload(CartItem.attribute_values))
        .where(CartItem.user_id == user.id)
    )
    user_items = list(user_items_res.scalars().unique().all())

    for g_item in guest_items:
        g_sig = g_item.signature
        existing = next(
            (
                ui
                for ui in user_items
                if ui.product_id == g_item.product_id and ui.signature == g_sig
            ),
            None,
        )
        if existing:
            existing.quantity += g_item.quantity
            await db.delete(g_item)
        else:
            g_item.user_id = user.id
            g_item.cart_id = None
            user_items.append(g_item)

    await db.commit()
