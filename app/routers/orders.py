from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import assert_csrf, require_user
from app.models import Account, AttributeValue, Order, OrderProduct, Payment
from app.services.cart import get_cart_summary
from app.services.currency import convert_lkr_to_usd
from app.services.orders import finalize_order
from app.templating import add_flash, render_template

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("/place_order/", name="place_order")
async def place_order(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    summary = await get_cart_summary(request, db, user)
    if not summary["cart_items"]:
        return RedirectResponse(url="/store/", status_code=303)

    first_name = str(form.get("first_name", "")).strip()
    last_name = str(form.get("last_name", "")).strip()
    phone = str(form.get("phone", "")).strip()
    email = str(form.get("email", "")).strip()
    address_line_1 = str(form.get("address_line_1", "")).strip()
    address_line_2 = str(form.get("address_line_2", "")).strip()
    country = str(form.get("country", "")).strip()
    state = str(form.get("state", "")).strip()
    city = str(form.get("city", "")).strip()
    order_note = str(form.get("order_note", "")).strip()

    required_fields = [first_name, last_name, phone, email, address_line_1, country, state, city]
    if not all(required_fields):
        add_flash(request, "Please fill in all required billing address fields.", "error")
        summary["initial"] = {
            "first_name": first_name,
            "last_name": last_name,
            "phone": phone,
            "email": email,
            "address_line_1": address_line_1,
            "address_line_2": address_line_2,
            "country": country,
            "state": state,
            "city": city,
            "order_note": order_note,
        }
        return await render_template(
            request, db, "store/checkout.html", summary, user=user, status_code=400
        )

    grand_total = summary["grand_total"]
    order = Order(
        user_id=user.id,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        email=email,
        address_line_1=address_line_1,
        address_line_2=address_line_2,
        country=country,
        state=state,
        city=city,
        order_note=order_note,
        order_total=grand_total,
        ip=request.client.host if request.client else "",
        is_ordered=False,
    )
    db.add(order)
    await db.flush()

    order.order_number = f"{date.today().strftime('%Y%m%d')}{order.id}"
    await db.commit()
    await db.refresh(order)

    paypal_amount = await convert_lkr_to_usd(grand_total)
    return await render_template(
        request,
        db,
        "orders/payments.html",
        {
            "order": order,
            "cart_items": summary["cart_items"],
            "total": summary["total"],
            "grand_total": grand_total,
            "paypal_amount": f"{paypal_amount:.2f}",
        },
        user=user,
    )


@router.get("/place_order/")
async def place_order_get():
    return RedirectResponse(url="/cart/checkout/", status_code=303)


@router.post("/payments/", name="payments")
async def payments(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    await assert_csrf(request)
    body = await request.json()
    order_id = str(body.get("orderID", "")).strip()

    order_res = await db.execute(
        select(Order)
        .options(selectinload(Order.payment))
        .where(
            Order.user_id == user.id,
            Order.is_ordered.is_(False),
            Order.order_number == order_id,
        )
    )
    order = order_res.scalar_one_or_none()

    # Idempotency guard
    if order is None:
        existing_res = await db.execute(
            select(Order)
            .options(selectinload(Order.payment))
            .where(
                Order.user_id == user.id,
                Order.order_number == order_id,
                Order.is_ordered.is_(True),
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing and existing.payment:
            return JSONResponse(
                {
                    "order_number": existing.order_number,
                    "transID": existing.payment.payment_id,
                }
            )
        return JSONResponse({"error": "Order not found"}, status_code=404)

    payment_method = str(body.get("payment_method", "")).strip()
    if payment_method.lower() == "cod":
        payment = Payment(
            user_id=user.id,
            payment_id=f"COD-{order.order_number}",
            payment_method="COD",
            amount_paid=order.order_total,
            usd_amount=None,
            status="Pending",
        )
    else:
        usd_raw = body.get("usd_amount")
        usd_val: Decimal | None = None
        if usd_raw not in (None, ""):
            try:
                usd_val = Decimal(str(usd_raw))
            except InvalidOperation:
                usd_val = None
        payment = Payment(
            user_id=user.id,
            payment_id=str(body.get("transID", "")).strip(),
            payment_method=payment_method or "PayPal",
            amount_paid=order.order_total,
            usd_amount=usd_val,
            status=str(body.get("status", "COMPLETED")).strip(),
        )

    db.add(payment)
    await db.flush()
    order.payment_id = payment.id
    order.is_ordered = True
    await db.commit()
    await db.refresh(order)
    await db.refresh(payment)

    await finalize_order(db, user=user, order=order, payment=payment)

    return JSONResponse(
        {
            "order_number": order.order_number,
            "transID": payment.payment_id,
        }
    )


@router.get("/order_complete/", name="order_complete")
async def order_complete(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    order_number = request.query_params.get("order_number", "").strip()
    trans_id = request.query_params.get("payment_id", "").strip()

    order_res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.payment),
            selectinload(Order.items).selectinload(OrderProduct.product),
            selectinload(Order.items)
            .selectinload(OrderProduct.attribute_values)
            .selectinload(AttributeValue.attribute),
        )
        .where(
            Order.order_number == order_number,
            Order.is_ordered.is_(True),
            Order.user_id == user.id,
        )
    )
    order = order_res.scalar_one_or_none()
    if order is None or order.payment is None or order.payment.payment_id != trans_id:
        return RedirectResponse(url="/", status_code=303)

    subtotal = sum(item.product_price * item.quantity for item in order.items)
    return await render_template(
        request,
        db,
        "orders/order_complete.html",
        {
            "order": order,
            "ordered_products": order.items,
            "order_number": order.order_number,
            "transID": order.payment.payment_id,
            "payment": order.payment,
            "subtotal": subtotal,
        },
        user=user,
    )
