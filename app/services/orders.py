from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    Account,
    AttributeValue,
    CartItem,
    Order,
    OrderProduct,
    Payment,
    Product,
    ProductConfiguration,
)
from app.services.email import send_order_invoice_email

STATUS_SUBJECTS = {
    "Accepted": "Your order has been accepted",
    "Completed": "Your order has been completed",
    "Cancelled": "Your order has been cancelled",
}


async def finalize_order(
    db: AsyncSession,
    *,
    user: Account,
    order: Order,
    payment: Payment,
) -> list[OrderProduct]:
    """Move cart items to OrderProduct, reduce stock, clear cart, and email invoice.

    Shared by both PayPal and Cash on Delivery flows.
    """
    cart_res = await db.execute(
        select(CartItem)
        .options(
            selectinload(CartItem.product)
            .selectinload(Product.configurations)
            .selectinload(ProductConfiguration.attribute_values),
            selectinload(CartItem.attribute_values).selectinload(AttributeValue.attribute),
        )
        .where(CartItem.user_id == user.id, CartItem.is_active.is_(True))
    )
    cart_items = list(cart_res.scalars().unique().all())

    created_order_products: list[OrderProduct] = []
    for item in cart_items:
        op = OrderProduct(
            order_id=order.id,
            payment_id=payment.id,
            user_id=user.id,
            product_id=item.product_id,
            quantity=item.quantity,
            product_price=item.price,
            ordered=True,
        )
        op.attribute_values = list(item.attribute_values)
        db.add(op)
        created_order_products.append(op)

        # Decrement matching ProductConfiguration stock
        target_sig = item.signature
        matched_config = next(
            (
                c
                for c in item.product.configurations
                if not c.is_deleted and c.configuration_signature == target_sig
            ),
            None,
        )
        if matched_config is not None:
            matched_config.stock = max(0, matched_config.stock - item.quantity)

        await db.delete(item)

    await db.commit()

    # Reload ordered products with relationships for invoice rendering
    op_res = await db.execute(
        select(OrderProduct)
        .options(
            selectinload(OrderProduct.product),
            selectinload(OrderProduct.attribute_values).selectinload(AttributeValue.attribute),
        )
        .where(OrderProduct.order_id == order.id)
    )
    ordered_products = list(op_res.scalars().unique().all())

    await send_order_invoice_email(
        db,
        order=order,
        payment=payment,
        ordered_products=ordered_products,
        user_email=user.email,
        mail_subject="Thank you for your order!",
    )
    return ordered_products


async def update_order_status(
    db: AsyncSession,
    *,
    order: Order,
    new_status: str,
) -> bool:
    """Update an order's status and send an invoice email if it transitioned to
    Accepted, Completed, or Cancelled (mirroring Django's orders/signals.py).

    Returns True if an email was triggered.
    """
    old_status = order.status
    order.status = new_status
    await db.commit()

    if old_status == new_status or new_status not in STATUS_SUBJECTS:
        return False

    # Ensure payment and items are loaded
    order_res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.payment),
            selectinload(Order.items).selectinload(OrderProduct.product),
            selectinload(Order.items)
            .selectinload(OrderProduct.attribute_values)
            .selectinload(AttributeValue.attribute),
        )
        .where(Order.id == order.id)
    )
    loaded = order_res.scalar_one()
    if loaded.payment is None:
        return False

    await send_order_invoice_email(
        db,
        order=loaded,
        payment=loaded.payment,
        ordered_products=loaded.items,
        user_email=loaded.email,
        mail_subject=STATUS_SUBJECTS[new_status],
    )
    return True
