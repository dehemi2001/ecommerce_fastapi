from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import assert_csrf, get_current_user, require_user
from app.models import (
    Account,
    Attribute,
    AttributeValue,
    Cart,
    CartItem,
    Product,
    ProductConfiguration,
)
from app.services.cart import get_cart_summary, get_or_create_cart_key
from app.templating import add_flash, is_htmx, render_template

router = APIRouter(prefix="/cart", tags=["carts"])


async def _cart_response(
    request: Request,
    db: AsyncSession,
    user: Account | None,
):
    if is_htmx(request):
        summary = await get_cart_summary(request, db, user)
        return await render_template(
            request,
            db,
            "store/partials/cart_body.html",
            {**summary, "oob_nav_count": True},
            user=user,
            include_flashes=False,
        )
    return RedirectResponse(url="/cart/", status_code=303)


@router.get("/", name="cart")
async def cart_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    summary = await get_cart_summary(request, db, user)
    return await render_template(request, db, "store/cart.html", summary, user=user)


@router.post("/add_cart/{product_id}/", name="add_cart")
async def add_cart(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.configurations)
            .selectinload(ProductConfiguration.attribute_values)
            .selectinload(AttributeValue.attribute),
        )
        .where(Product.id == product_id, Product.is_deleted.is_(False))
    )
    product = prod_res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    av_objs: list[AttributeValue] = []
    for key, val in form.items():
        if key in ("csrf_token", "product_id") or not str(val).strip():
            continue
        av_res = await db.execute(
            select(AttributeValue)
            .join(Attribute, AttributeValue.attribute_id == Attribute.id)
            .where(
                func.lower(Attribute.name) == key.strip().lower(),
                func.lower(AttributeValue.value) == str(val).strip().lower(),
            )
        )
        av = av_res.scalar_one_or_none()
        if av is not None:
            av_objs.append(av)

    target_sig = ProductConfiguration.build_signature(av_objs)
    matched_config = next(
        (
            c
            for c in product.active_configurations
            if c.configuration_signature == target_sig
        ),
        None,
    )
    if matched_config is None or matched_config.stock <= 0:
        add_flash(
            request,
            "Sorry, this specific combination is currently out of stock.",
            "error",
        )
        if is_htmx(request):
            return await _cart_response(request, db, user)
        return RedirectResponse(url=product.get_url(), status_code=303)

    guest_cart: Cart | None = None
    if user is not None:
        items_res = await db.execute(
            select(CartItem)
            .options(selectinload(CartItem.attribute_values))
            .where(CartItem.product_id == product.id, CartItem.user_id == user.id)
        )
        existing_items = list(items_res.scalars().unique().all())
    else:
        cart_key = get_or_create_cart_key(request)
        cart_res = await db.execute(select(Cart).where(Cart.cart_id == cart_key))
        guest_cart = cart_res.scalar_one_or_none()
        if guest_cart is None:
            guest_cart = Cart(cart_id=cart_key)
            db.add(guest_cart)
            await db.flush()
        items_res = await db.execute(
            select(CartItem)
            .options(selectinload(CartItem.attribute_values))
            .where(
                CartItem.product_id == product.id,
                CartItem.cart_id == guest_cart.id,
            )
        )
        existing_items = list(items_res.scalars().unique().all())

    existing = next((i for i in existing_items if i.signature == target_sig), None)
    if existing is not None:
        existing.quantity += 1
    else:
        cart_item = CartItem(
            product_id=product.id,
            quantity=1,
            user_id=user.id if user is not None else None,
            cart_id=None if user is not None else guest_cart.id,
            is_active=True,
        )
        cart_item.attribute_values = av_objs
        db.add(cart_item)

    await db.commit()
    return await _cart_response(request, db, user)


async def _find_cart_item(
    request: Request,
    db: AsyncSession,
    user: Account | None,
    product_id: int,
    cart_item_id: int,
) -> CartItem | None:
    if user is not None:
        res = await db.execute(
            select(CartItem).where(
                CartItem.id == cart_item_id,
                CartItem.product_id == product_id,
                CartItem.user_id == user.id,
            )
        )
        return res.scalar_one_or_none()

    cart_key = request.session.get("cart_id")
    if not cart_key:
        return None
    res = await db.execute(
        select(CartItem)
        .join(Cart, CartItem.cart_id == Cart.id)
        .where(
            CartItem.id == cart_item_id,
            CartItem.product_id == product_id,
            Cart.cart_id == cart_key,
        )
    )
    return res.scalar_one_or_none()


@router.post("/remove_cart/{product_id}/{cart_item_id}/", name="remove_cart_post")
@router.get("/remove_cart/{product_id}/{cart_item_id}/", name="remove_cart")
async def remove_cart(
    product_id: int,
    cart_item_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    if request.method == "POST":
        form = await request.form()
        await assert_csrf(request, str(form.get("csrf_token", "")))

    item = await _find_cart_item(request, db, user, product_id, cart_item_id)
    if item is not None:
        if item.quantity > 1:
            item.quantity -= 1
        else:
            await db.delete(item)
        await db.commit()
    return await _cart_response(request, db, user)


@router.post("/remove_cart_item/{product_id}/{cart_item_id}/", name="remove_cart_item_post")
@router.get("/remove_cart_item/{product_id}/{cart_item_id}/", name="remove_cart_item")
async def remove_cart_item(
    product_id: int,
    cart_item_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    if request.method == "POST":
        form = await request.form()
        await assert_csrf(request, str(form.get("csrf_token", "")))

    item = await _find_cart_item(request, db, user, product_id, cart_item_id)
    if item is not None:
        await db.delete(item)
        await db.commit()
    return await _cart_response(request, db, user)


@router.get("/checkout/", name="checkout")
async def checkout(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    summary = await get_cart_summary(request, db, user)
    profile = user.profile
    summary["initial"] = {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone": user.phone_number,
        "address_line_1": profile.address_line_1 if profile else "",
        "address_line_2": profile.address_line_2 if profile else "",
        "city": profile.city if profile else "",
        "state": profile.state if profile else "",
        "country": profile.country if profile else "",
        "order_note": "",
    }
    return await render_template(request, db, "store/checkout.html", summary, user=user)
