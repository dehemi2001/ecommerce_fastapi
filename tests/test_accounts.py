import base64
import hashlib
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Account, UserProfile
from app.security import make_activation_token, make_password_reset_token
from tests.conftest import extract_csrf, login_client


async def test_register_activate_and_login(client, db_session: AsyncSession, seed_data):
    r = await client.get("/accounts/register/")
    csrf = extract_csrf(r.text)

    with patch("app.routers.accounts.send_plain_email", new_callable=AsyncMock) as mock_mail:
        resp = await client.post(
            "/accounts/register/",
            data={
                "csrf_token": csrf,
                "first_name": "Jane",
                "last_name": "Doe",
                "email": "jane@example.com",
                "phone_number": "+94771112222",
                "password": "securepassword",
                "confirm_password": "securepassword",
            },
        )
        assert resp.status_code == 303
        assert "command=verification" in resp.headers["location"]
        mock_mail.assert_awaited_once()

    user = (
        await db_session.execute(select(Account).where(Account.email == "jane@example.com"))
    ).scalar_one()
    assert user.is_active is False

    profile = (
        await db_session.execute(select(UserProfile).where(UserProfile.user_id == user.id))
    ).scalar_one_or_none()
    assert profile is not None

    # Activate via signed token
    token = make_activation_token(user.id, user.email)
    act_resp = await client.get(f"/accounts/activate/{token}/")
    assert act_resp.status_code == 303

    await db_session.refresh(user)
    assert user.is_active is True

    await login_client(client, "jane@example.com", "securepassword")
    dash = await client.get("/accounts/dashboard/")
    assert dash.status_code == 200
    assert "Jane Doe" in dash.text


async def test_legacy_django_pbkdf2_password_login_and_rehash(client, db_session: AsyncSession, seed_data):
    # Construct a genuine Django pbkdf2_sha256 hash
    salt = "testsalt1234"
    iterations = 10000
    dk = hashlib.pbkdf2_hmac("sha256", b"legacypass", salt.encode(), iterations)
    django_hash = f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(dk).decode()}"

    legacy_user = Account(
        email="legacy@example.com",
        username="legacy",
        first_name="Legacy",
        last_name="User",
        phone_number="",
        password_hash=django_hash,
        is_active=True,
    )
    db_session.add(legacy_user)
    await db_session.commit()

    await login_client(client, "legacy@example.com", "legacypass")
    await db_session.refresh(legacy_user)
    assert legacy_user.password_hash.startswith("$argon2")


async def test_password_reset_flow(client, db_session: AsyncSession, seed_data):
    user = seed_data["customer"]
    token = make_password_reset_token(user.id, user.password_hash)

    r_val = await client.get(f"/accounts/resetpassword_validate/{token}/")
    assert r_val.status_code == 303
    assert "/accounts/resetPassword/" in r_val.headers["location"]

    r_page = await client.get("/accounts/resetPassword/")
    csrf = extract_csrf(r_page.text)
    r_post = await client.post(
        "/accounts/resetPassword/",
        data={
            "csrf_token": csrf,
            "password": "newpassword123",
            "confirm_password": "newpassword123",
        },
    )
    assert r_post.status_code == 303
    assert "/accounts/login/" in r_post.headers["location"]

    # Login with new password works
    await login_client(client, user.email, "newpassword123")
    dash = await client.get("/accounts/dashboard/")
    assert dash.status_code == 200
