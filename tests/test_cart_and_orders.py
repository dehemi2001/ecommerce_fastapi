from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CartItem, Order, OrderProduct, Payment, ProductConfiguration
from app.models.order import ORDER_STATUS_DISPLAY
from app.services.currency import convert_lkr_to_usd
from app.services.orders import update_order_status
from app.templating import templates
from tests.conftest import extract_csrf, login_client


async def test_guest_cart_htmx_and_merge_on_login(client, db_session: AsyncSession, seed_data):
    product = seed_data["product"]
    customer = seed_data["customer"]

    # Visit product detail to obtain CSRF token
    r_prod = await client.get(product.get_url())
    csrf = extract_csrf(r_prod.text)

    # Guest adds item to cart
    r_add = await client.post(
        f"/cart/add_cart/{product.id}/",
        data={"csrf_token": csrf, "color": "Red", "specification": "256GB"},
    )
    assert r_add.status_code == 303

    r_cart = await client.get("/cart/")
    assert "ThinkPad X1" in r_cart.text
    assert "LKR 100.00" in r_cart.text

    # HTMX increment inside cart updates badge out-of-band
    r_inc = await client.post(
        f"/cart/add_cart/{product.id}/",
        data={"csrf_token": csrf, "color": "Red", "specification": "256GB"},
        headers={"HX-Request": "true"},
    )
    assert r_inc.status_code == 200
    assert 'hx-swap-oob="true">2<' in r_inc.text

    # Login merges guest cart into authenticated user
    await login_client(client, customer.email, "testpass123")

    items = list(
        (
            await db_session.execute(
                select(CartItem).where(CartItem.user_id == customer.id, CartItem.is_active.is_(True))
            )
        )
        .scalars()
        .all()
    )
    assert len(items) == 1
    assert items[0].quantity == 2


async def test_cod_order_placement_end_to_end_and_idempotency(
    client, db_session: AsyncSession, seed_data
):
    """Mirrors Django's CodOrderPlacementTest + verifies idempotency."""
    customer = seed_data["customer"]
    product = seed_data["product"]
    cfg1: ProductConfiguration = seed_data["cfg1"]

    await login_client(client, customer.email, "testpass123")

    # Add 2 units of Red / 256GB (LKR 100 each)
    r_prod = await client.get(product.get_url())
    csrf = extract_csrf(r_prod.text)
    for _ in range(2):
        await client.post(
            f"/cart/add_cart/{product.id}/",
            data={"csrf_token": csrf, "color": "Red", "specification": "256GB"},
        )

    # Place order
    with patch("app.routers.orders.convert_lkr_to_usd", new_callable=AsyncMock, return_value=0.66):
        r_place = await client.post(
            "/orders/place_order/",
            data={
                "csrf_token": csrf,
                "first_name": "Test",
                "last_name": "Customer",
                "phone": "+94771234567",
                "email": customer.email,
                "address_line_1": "123 Test St",
                "address_line_2": "",
                "country": "Sri Lanka",
                "state": "Western",
                "city": "Colombo",
                "order_note": "Call on arrival",
            },
        )
    assert r_place.status_code == 200
    assert "Cash on Delivery" in r_place.text

    order = (
        await db_session.execute(
            select(Order).where(Order.user_id == customer.id, Order.is_ordered.is_(False))
        )
    ).scalar_one()
    assert order.order_number.endswith(str(order.id))
    assert order.order_total == Decimal("200.00")

    # Finalize via COD
    with patch("app.services.orders.send_order_invoice_email", new_callable=AsyncMock) as mock_mail:
        r_pay = await client.post(
            "/orders/payments/",
            json={"orderID": order.order_number, "payment_method": "cod"},
            headers={"X-CSRFToken": csrf},
        )
        assert r_pay.status_code == 200
        payload = r_pay.json()
        assert payload["order_number"] == order.order_number
        assert payload["transID"] == f"COD-{order.order_number}"
        mock_mail.assert_awaited_once()

        # Idempotent re-post should not double-decrement stock or re-send email
        r_pay_again = await client.post(
            "/orders/payments/",
            json={"orderID": order.order_number, "payment_method": "cod"},
            headers={"X-CSRFToken": csrf},
        )
        assert r_pay_again.status_code == 200
        assert r_pay_again.json() == payload
        assert mock_mail.await_count == 1

    await db_session.refresh(order)
    assert order.is_ordered is True
    assert order.payment_id is not None

    # OrderProduct created, cart cleared, stock decremented from 10 -> 8
    ops = list(
        (await db_session.execute(select(OrderProduct).where(OrderProduct.order_id == order.id)))
        .scalars()
        .all()
    )
    assert len(ops) == 1
    assert ops[0].quantity == 2

    remaining_cart = list(
        (await db_session.execute(select(CartItem).where(CartItem.user_id == customer.id)))
        .scalars()
        .all()
    )
    assert remaining_cart == []

    await db_session.refresh(cfg1)
    assert cfg1.stock == 8

    # Order complete page renders cleanly
    r_done = await client.get(
        f"/orders/order_complete/?order_number={order.order_number}&payment_id={payload['transID']}"
    )
    assert r_done.status_code == 200
    assert "Payment Successful" in r_done.text


async def test_status_change_email_and_invoice_display(db_session: AsyncSession, seed_data):
    """Mirrors Django's StatusChangeEmailTest."""
    customer = seed_data["customer"]
    payment = Payment(
        user_id=customer.id,
        payment_id="TEST-123",
        payment_method="COD",
        amount_paid=Decimal("200.00"),
        status="Pending",
    )
    db_session.add(payment)
    await db_session.flush()

    order = Order(
        user_id=customer.id,
        payment_id=payment.id,
        order_number="202612161",
        first_name="Test",
        last_name="Customer",
        phone="+94771234567",
        email=customer.email,
        address_line_1="123 Test St",
        country="Sri Lanka",
        state="Western",
        city="Colombo",
        order_total=Decimal("200.00"),
        status="New",
        is_ordered=True,
    )
    db_session.add(order)
    await db_session.commit()

    # Unchanged status -> no email
    with patch("app.services.orders.send_order_invoice_email", new_callable=AsyncMock) as mock_mail:
        emailed = await update_order_status(db_session, order=order, new_status="New")
        assert emailed is False
        mock_mail.assert_not_awaited()

    # Change to Accepted -> sends exactly one invoice email
    with patch("app.services.orders.send_order_invoice_email", new_callable=AsyncMock) as mock_mail:
        emailed = await update_order_status(db_session, order=order, new_status="Accepted")
        assert emailed is True
        mock_mail.assert_awaited_once()
        assert mock_mail.call_args.kwargs["mail_subject"] == "Your order has been accepted"
        assert mock_mail.call_args.kwargs["user_email"] == customer.email

    # Invoice template renders New -> Pending and other statuses accurately
    tmpl = templates.env.get_template("orders/order_invoice_email.html")
    for raw_status, expected in ORDER_STATUS_DISPLAY.items():
        html = tmpl.render(
            order=order,
            ordered_products=[],
            subtotal=Decimal("200.00"),
            payment=payment,
            company=None,
            logo_cid=None,
            status=expected,
        )
        assert expected in html


async def test_currency_conversion_helper():
    usd = await convert_lkr_to_usd(Decimal("1000.00"), rate=0.0033)
    assert usd == 3.3
