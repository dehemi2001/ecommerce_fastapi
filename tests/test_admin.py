from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company, Order, Payment, Product, ProductConfiguration
from tests.conftest import extract_csrf, login_client


async def test_admin_access_control(client, seed_data):
    # Anonymous -> redirect to login
    r_anon = await client.get("/admin/")
    assert r_anon.status_code == 303

    # Regular customer -> 403 Forbidden
    await login_client(client, seed_data["customer"].email, "testpass123")
    r_cust = await client.get("/admin/")
    assert r_cust.status_code == 403


async def test_admin_soft_delete_restore_and_inline_config_edit(
    client, db_session: AsyncSession, seed_data
):
    await login_client(client, seed_data["admin"].email, "adminpass123")

    r_dash = await client.get("/admin/")
    assert r_dash.status_code == 200
    csrf = extract_csrf(r_dash.text)

    product: Product = seed_data["product"]
    r_del = await client.post(
        f"/admin/products/{product.id}/soft-delete/",
        data={"csrf_token": csrf},
    )
    assert r_del.status_code == 303
    await db_session.refresh(product)
    assert product.is_deleted is True
    assert product.is_available is False

    r_res = await client.post(
        f"/admin/products/{product.id}/restore/",
        data={"csrf_token": csrf},
    )
    assert r_res.status_code == 303
    await db_session.refresh(product)
    assert product.is_deleted is False
    assert product.is_available is True

    # HTMX inline edit of ProductConfiguration
    cfg1: ProductConfiguration = seed_data["cfg1"]
    r_inline = await client.post(
        f"/admin/configurations/{cfg1.id}/inline-update/",
        data={"csrf_token": csrf, "stock": "42", "price": "199.50", "is_active": "on"},
        headers={"HX-Request": "true"},
    )
    assert r_inline.status_code == 200
    assert "Saved" in r_inline.text
    await db_session.refresh(cfg1)
    assert cfg1.stock == 42
    assert cfg1.price == Decimal("199.50")


async def test_admin_order_status_change_and_company_singleton(
    client, db_session: AsyncSession, seed_data
):
    await login_client(client, seed_data["admin"].email, "adminpass123")
    r_co = await client.get("/admin/company/")
    csrf = extract_csrf(r_co.text)

    # Company singleton update never creates a second row
    await client.post(
        "/admin/company/",
        data={"csrf_token": csrf, "name": "Solid Computers Updated", "email": "hi@solid.lk"},
    )
    companies = list((await db_session.execute(select(Company))).scalars().all())
    assert len(companies) == 1
    assert companies[0].name == "Solid Computers Updated"

    # Order status change in admin triggers invoice email
    payment = Payment(
        user_id=seed_data["customer"].id,
        payment_id="COD-999",
        payment_method="COD",
        amount_paid=Decimal("100.00"),
        status="Pending",
    )
    db_session.add(payment)
    await db_session.flush()
    order = Order(
        user_id=seed_data["customer"].id,
        payment_id=payment.id,
        order_number="2026121699",
        first_name="Test",
        last_name="Customer",
        phone="+94771234567",
        email=seed_data["customer"].email,
        address_line_1="123 St",
        country="Sri Lanka",
        state="Western",
        city="Colombo",
        order_total=Decimal("100.00"),
        status="New",
        is_ordered=True,
    )
    db_session.add(order)
    await db_session.commit()

    with patch("app.services.orders.send_order_invoice_email", new_callable=AsyncMock) as mock_mail:
        resp = await client.post(
            f"/admin/orders/{order.id}/status/",
            data={"csrf_token": csrf, "status": "Completed"},
        )
        assert resp.status_code == 303
        mock_mail.assert_awaited_once()
        assert mock_mail.call_args.kwargs["mail_subject"] == "Your order has been completed"
