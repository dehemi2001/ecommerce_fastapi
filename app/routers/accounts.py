import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import assert_csrf, get_current_user, require_user
from app.models import (
    Account,
    AttributeValue,
    Order,
    OrderProduct,
    UserProfile,
    utcnow,
)
from app.security import (
    hash_password,
    make_activation_token,
    make_password_reset_token,
    verify_activation_token,
    verify_password,
    verify_password_reset_token,
)
from app.services.cart import merge_guest_cart
from app.services.email import send_plain_email
from app.services.media import save_image_upload
from app.templating import add_flash, render_template, templates

router = APIRouter(prefix="/accounts", tags=["accounts"])


def _safe_next_url(next_url: str | None) -> str:
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return ""


async def _ensure_profile(db: AsyncSession, user: Account) -> UserProfile:
    if user.profile is not None:
        return user.profile
    res = await db.execute(select(UserProfile).where(UserProfile.user_id == user.id))
    profile = res.scalar_one_or_none()
    if profile is None:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
        await db.commit()
        await db.refresh(profile)
    return profile


@router.get("/register/", name="register")
async def register_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(
        request,
        db,
        "accounts/register.html",
        {"form_data": {}, "errors": [], "next": _safe_next_url(request.query_params.get("next"))},
        user=user,
    )


@router.post("/register/")
async def register_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    first_name = str(form.get("first_name", "")).strip()
    last_name = str(form.get("last_name", "")).strip()
    phone_number = str(form.get("phone_number", "")).strip()
    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    confirm_password = str(form.get("confirm_password", ""))
    next_url = _safe_next_url(str(form.get("next", "")))

    errors: list[str] = []
    if not first_name or not last_name or not email or not password:
        errors.append("Please fill in all required fields.")
    if password != confirm_password:
        errors.append("Password does not match!")
    if len(password) < 6:
        errors.append("Password must be at least 6 characters.")

    if not errors:
        existing_res = await db.execute(select(Account).where(Account.email == email))
        if existing_res.scalar_one_or_none() is not None:
            errors.append("An account with this email already exists.")

    if errors:
        return await render_template(
            request,
            db,
            "accounts/register.html",
            {
                "form_data": {
                    "first_name": first_name,
                    "last_name": last_name,
                    "phone_number": phone_number,
                    "email": email,
                },
                "errors": errors,
                "next": next_url,
            },
            user=user,
            status_code=400,
        )

    base_username = email.split("@")[0][:40]
    username = base_username
    suffix = 1
    while (
        await db.execute(select(Account.id).where(Account.username == username))
    ).first() is not None:
        username = f"{base_username}_{suffix}"
        suffix += 1

    new_user = Account(
        first_name=first_name,
        last_name=last_name,
        username=username,
        email=email,
        phone_number=phone_number,
        password_hash=hash_password(password),
        is_active=False,
    )
    db.add(new_user)
    await db.flush()
    db.add(UserProfile(user_id=new_user.id))
    await db.commit()
    await db.refresh(new_user)

    token = make_activation_token(new_user.id, new_user.email)
    activate_url = str(request.base_url).rstrip("/") + f"/accounts/activate/{token}/"
    body = templates.env.get_template("accounts/account_verification_email.html").render(
        user=new_user,
        activate_url=activate_url,
    )
    await send_plain_email(
        db,
        subject="Please activate your account",
        body=body,
        to_email=email,
    )

    redirect_url = f"/accounts/login/?command=verification&email={quote(email)}"
    if next_url:
        redirect_url += f"&next={quote(next_url, safe='/?=&')}"
    return RedirectResponse(url=redirect_url, status_code=303)


@router.get("/activate/{token}/", name="activate")
async def activate_account(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    payload = verify_activation_token(token)
    if payload is None:
        add_flash(request, "Invalid or expired activation link.", "error")
        return RedirectResponse(url="/accounts/register/", status_code=303)

    res = await db.execute(select(Account).where(Account.id == int(payload["uid"])))
    account = res.scalar_one_or_none()
    if account is None or account.email != payload.get("email"):
        add_flash(request, "Invalid activation link.", "error")
        return RedirectResponse(url="/accounts/register/", status_code=303)

    account.is_active = True
    await db.commit()
    add_flash(request, "Congratulations! Your account is activated.", "success")
    return RedirectResponse(url="/accounts/login/", status_code=303)


@router.get("/login/", name="login")
async def login_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    next_url = _safe_next_url(request.query_params.get("next"))
    if next_url:
        request.session["next"] = next_url
    return await render_template(
        request,
        db,
        "accounts/login.html",
        {
            "command": request.query_params.get("command", ""),
            "email": request.query_params.get("email", ""),
            "next": next_url or _safe_next_url(request.session.get("next")),
        },
        user=user,
    )


@router.post("/login/")
async def login_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    email = str(form.get("email", "")).strip().lower()
    password = str(form.get("password", ""))
    next_url = _safe_next_url(str(form.get("next", ""))) or _safe_next_url(
        request.session.get("next")
    )

    res = await db.execute(select(Account).where(func.lower(Account.email) == email))
    account = res.scalar_one_or_none()

    if account is None or not account.is_active:
        add_flash(request, "Invalid login credentials.", "error")
        return RedirectResponse(url="/accounts/login/", status_code=303)

    valid, needs_rehash = verify_password(password, account.password_hash)
    if not valid:
        add_flash(request, "Invalid login credentials.", "error")
        return RedirectResponse(url="/accounts/login/", status_code=303)

    if needs_rehash:
        account.password_hash = hash_password(password)
    account.last_login = utcnow()
    await db.commit()

    await merge_guest_cart(request, db, account)

    request.session["user_id"] = account.id
    request.session["last_activity"] = int(time.time())
    request.session.pop("next", None)

    add_flash(request, "You are now logged in.", "success")
    return RedirectResponse(url=next_url or "/accounts/dashboard/", status_code=303)


@router.get("/logout/", name="logout")
async def logout(
    request: Request,
    _user: Account = Depends(require_user),
):
    request.session.pop("user_id", None)
    request.session.pop("last_activity", None)
    add_flash(request, "You are logged out.", "success")
    return RedirectResponse(url="/accounts/login/", status_code=303)


@router.get("/forgotPassword/", name="forgotPassword")
async def forgot_password_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(request, db, "accounts/forgotPassword.html", user=user)


@router.post("/forgotPassword/")
async def forgot_password_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    email = str(form.get("email", "")).strip().lower()
    res = await db.execute(select(Account).where(func.lower(Account.email) == email))
    account = res.scalar_one_or_none()
    if account is None:
        add_flash(request, "Account does not exist!", "error")
        return RedirectResponse(url="/accounts/forgotPassword/", status_code=303)

    token = make_password_reset_token(account.id, account.password_hash)
    reset_url = (
        str(request.base_url).rstrip("/")
        + f"/accounts/resetpassword_validate/{token}/"
    )
    body = templates.env.get_template("accounts/reset_password_email.html").render(
        user=account,
        reset_url=reset_url,
    )
    await send_plain_email(
        db,
        subject="Reset your password",
        body=body,
        to_email=account.email,
    )
    add_flash(
        request,
        "Password reset email has been sent to your email address.",
        "success",
    )
    return RedirectResponse(url="/accounts/login/", status_code=303)


@router.get("/resetpassword_validate/{token}/", name="resetpassword_validate")
async def reset_password_validate(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    raw_payload = verify_password_reset_token(token)
    if raw_payload is None:
        add_flash(request, "This link has expired.", "error")
        return RedirectResponse(url="/accounts/login/", status_code=303)

    res = await db.execute(select(Account).where(Account.id == int(raw_payload["uid"])))
    account = res.scalar_one_or_none()
    if account is None or verify_password_reset_token(token, account.password_hash) is None:
        add_flash(request, "This link has expired.", "error")
        return RedirectResponse(url="/accounts/login/", status_code=303)

    request.session["reset_uid"] = account.id
    add_flash(request, "Please reset your password.", "success")
    return RedirectResponse(url="/accounts/resetPassword/", status_code=303)


@router.get("/resetPassword/", name="resetPassword")
async def reset_password_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    if not request.session.get("reset_uid"):
        add_flash(request, "Please request a password reset link first.", "error")
        return RedirectResponse(url="/accounts/forgotPassword/", status_code=303)
    return await render_template(request, db, "accounts/resetPassword.html", user=user)


@router.post("/resetPassword/")
async def reset_password_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    uid = request.session.get("reset_uid")
    if not uid:
        add_flash(request, "Password reset session expired.", "error")
        return RedirectResponse(url="/accounts/forgotPassword/", status_code=303)

    password = str(form.get("password", ""))
    confirm_password = str(form.get("confirm_password", ""))
    if not password or password != confirm_password:
        add_flash(request, "Passwords do not match!", "error")
        return RedirectResponse(url="/accounts/resetPassword/", status_code=303)

    res = await db.execute(select(Account).where(Account.id == int(uid)))
    account = res.scalar_one_or_none()
    if account is None:
        add_flash(request, "Account not found.", "error")
        return RedirectResponse(url="/accounts/login/", status_code=303)

    account.password_hash = hash_password(password)
    await db.commit()
    request.session.pop("reset_uid", None)
    add_flash(request, "Password reset successful!", "success")
    return RedirectResponse(url="/accounts/login/", status_code=303)


@router.get("/", name="accounts_root")
@router.get("/dashboard/", name="dashboard")
async def dashboard(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    cnt_res = await db.execute(
        select(func.count(Order.id)).where(
            Order.user_id == user.id,
            Order.is_ordered.is_(True),
        )
    )
    orders_count = int(cnt_res.scalar() or 0)
    userprofile = await _ensure_profile(db, user)
    return await render_template(
        request,
        db,
        "accounts/dashboard.html",
        {"orders_count": orders_count, "userprofile": userprofile},
        user=user,
    )


@router.get("/my_orders/", name="my_orders")
async def my_orders(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    res = await db.execute(
        select(Order)
        .where(Order.user_id == user.id, Order.is_ordered.is_(True))
        .order_by(Order.created_at.desc())
    )
    orders = list(res.scalars().all())
    return await render_template(
        request, db, "accounts/my_orders.html", {"orders": orders}, user=user
    )


@router.get("/edit_profile/", name="edit_profile")
async def edit_profile_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    userprofile = await _ensure_profile(db, user)
    return await render_template(
        request, db, "accounts/edit_profile.html", {"userprofile": userprofile}, user=user
    )


@router.post("/edit_profile/")
async def edit_profile_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    userprofile = await _ensure_profile(db, user)
    user.first_name = str(form.get("first_name", user.first_name)).strip() or user.first_name
    user.last_name = str(form.get("last_name", user.last_name)).strip() or user.last_name
    user.phone_number = str(form.get("phone_number", "")).strip()

    userprofile.address_line_1 = str(form.get("address_line_1", "")).strip()
    userprofile.address_line_2 = str(form.get("address_line_2", "")).strip()
    userprofile.city = str(form.get("city", "")).strip()
    userprofile.state = str(form.get("state", "")).strip()
    userprofile.country = str(form.get("country", "")).strip()

    upload = form.get("profile_picture")
    if upload and getattr(upload, "filename", ""):
        try:
            new_path = await save_image_upload(
                upload, "userprofile", old_relative_path=userprofile.profile_picture
            )
            if new_path:
                userprofile.profile_picture = new_path
        except ValueError as exc:
            add_flash(request, str(exc), "error")
            return RedirectResponse(url="/accounts/edit_profile/", status_code=303)

    await db.commit()
    add_flash(request, "Your profile has been updated.", "success")
    return RedirectResponse(url="/accounts/edit_profile/", status_code=303)


@router.get("/change_password/", name="change_password")
async def change_password_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    return await render_template(request, db, "accounts/change_password.html", user=user)


@router.post("/change_password/")
async def change_password_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    current_password = str(form.get("current_password", ""))
    new_password = str(form.get("new_password", ""))
    confirm_password = str(form.get("confirm_password", ""))

    if new_password != confirm_password:
        add_flash(request, "Passwords do not match!", "error")
        return RedirectResponse(url="/accounts/change_password/", status_code=303)

    valid, _ = verify_password(current_password, user.password_hash)
    if not valid:
        add_flash(request, "Please enter a valid current password.", "error")
        return RedirectResponse(url="/accounts/change_password/", status_code=303)

    user.password_hash = hash_password(new_password)
    await db.commit()
    add_flash(request, "Password updated successfully!", "success")
    return RedirectResponse(url="/accounts/change_password/", status_code=303)


@router.get("/order_detail/{order_number}/", name="order_detail")
async def order_detail(
    order_number: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.payment),
            selectinload(Order.items).selectinload(OrderProduct.product),
            selectinload(Order.items)
            .selectinload(OrderProduct.attribute_values)
            .selectinload(AttributeValue.attribute),
        )
        .where(Order.order_number == order_number)
    )
    order = res.scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != user.id and not (user.is_admin or user.is_staff or user.is_superadmin):
        raise HTTPException(status_code=403, detail="Not authorized to view this order")

    subtotal = sum(i.product_price * i.quantity for i in order.items)
    return await render_template(
        request,
        db,
        "accounts/order_detail.html",
        {"order": order, "order_detail": order.items, "subtotal": subtotal},
        user=user,
    )
