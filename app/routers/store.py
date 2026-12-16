from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, or_, select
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
    Category,
    OrderProduct,
    Product,
    ProductConfiguration,
    ProductGallery,
    ReviewRating,
    product_config_attribute_values,
)
from app.templating import Page, add_flash, is_htmx, render_template, templates

router = APIRouter(prefix="/store", tags=["store"])

PER_PAGE = 6


async def _get_filter_attributes(db: AsyncSession) -> list[dict]:
    """Return attributes and values actually used by available, non-deleted products."""
    stmt = (
        select(AttributeValue)
        .options(selectinload(AttributeValue.attribute))
        .join(
            product_config_attribute_values,
            AttributeValue.id == product_config_attribute_values.c.attribute_value_id,
        )
        .join(
            ProductConfiguration,
            ProductConfiguration.id == product_config_attribute_values.c.configuration_id,
        )
        .join(Product, Product.id == ProductConfiguration.product_id)
        .where(
            Product.is_deleted.is_(False),
            Product.is_available.is_(True),
            ProductConfiguration.is_deleted.is_(False),
            ProductConfiguration.is_active.is_(True),
        )
        .distinct()
    )
    res = await db.execute(stmt)
    used_values = list(res.scalars().unique().all())

    grouped: dict[int, dict] = {}
    for av in used_values:
        entry = grouped.setdefault(
            av.attribute.id,
            {
                "id": av.attribute.id,
                "name": av.attribute.name,
                "used_values": [],
                "selected_ids": set(),
            },
        )
        entry["used_values"].append(av)

    attrs = sorted(grouped.values(), key=lambda x: x["name"].lower())
    for a in attrs:
        a["used_values"].sort(key=lambda v: v.value.lower())
    return attrs


def _parse_filters(request: Request) -> tuple[dict[int, list[int]], str, str, int]:
    selected: dict[int, list[int]] = {}
    for key in request.query_params.keys():
        if key.startswith("attr_"):
            try:
                attr_id = int(key[len("attr_") :])
            except ValueError:
                continue
            vals = request.query_params.getlist(key)
            ids = [int(v) for v in vals if v.isdigit()]
            if ids:
                selected[attr_id] = ids

    min_p = request.query_params.get("min_price", "").strip()
    max_p = request.query_params.get("max_price", "").strip()
    try:
        page_num = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page_num = 1
    return selected, min_p, max_p, page_num


def _filter_products_in_memory(
    products: list[Product],
    selected: dict[int, list[int]],
    min_p: str,
    max_p: str,
) -> list[Product]:
    """Apply faceted filtering: OR within each attribute, AND across attributes, plus price range."""
    min_dec: Decimal | None = None
    max_dec: Decimal | None = None
    if min_p:
        try:
            min_dec = Decimal(min_p)
        except InvalidOperation:
            min_dec = None
    if max_p:
        try:
            max_dec = Decimal(max_p)
        except InvalidOperation:
            max_dec = None

    filtered: list[Product] = []
    for product in products:
        active_configs = product.active_configurations

        # Faceted attribute match: AND across selected attributes, OR within values of each attribute
        ok = True
        for _attr_id, value_ids in selected.items():
            wanted = set(value_ids)
            has_match = any(
                any(av.id in wanted for av in cfg.attribute_values)
                for cfg in active_configs
            )
            if not has_match:
                ok = False
                break
        if not ok:
            continue

        if min_dec is not None or max_dec is not None:
            if not active_configs:
                continue
            p_price = product.price
            if min_dec is not None and p_price < min_dec:
                continue
            if max_dec is not None and p_price > max_dec:
                continue

        filtered.append(product)
    return filtered


def _build_filter_query(request: Request) -> str:
    pairs = [
        (k, v)
        for k, v in request.query_params.multi_items()
        if k != "page" and v != ""
    ]
    return urlencode(pairs)


async def _render_catalog(
    request: Request,
    db: AsyncSession,
    user: Account | None,
    products: list[Product],
    active_category: str | None = None,
    keyword: str = "",
):
    selected, min_p, max_p, page_num = _parse_filters(request)
    filtered = _filter_products_in_memory(products, selected, min_p, max_p)

    total_count = len(filtered)
    num_pages = max(1, (total_count + PER_PAGE - 1) // PER_PAGE) if total_count else 1
    page_num = min(page_num, num_pages)
    start = (page_num - 1) * PER_PAGE
    page_items = filtered[start : start + PER_PAGE]
    paged_products = Page(
        items=page_items,
        number=page_num,
        per_page=PER_PAGE,
        total_count=total_count,
    )

    attributes = await _get_filter_attributes(db)
    for attr in attributes:
        attr["selected_ids"] = set(selected.get(attr["id"], []))

    context = {
        "products": paged_products,
        "product_count": total_count,
        "attributes": attributes,
        "min_price": min_p,
        "max_price": max_p,
        "filter_query": _build_filter_query(request),
        "active_category": active_category,
        "keyword": keyword,
        "is_search": "/search" in request.url.path,
    }

    if is_htmx(request):
        return await render_template(
            request,
            db,
            "store/partials/product_grid.html",
            context,
            user=user,
            include_flashes=False,
        )
    return await render_template(request, db, "store/store.html", context, user=user)


async def _load_available_products(
    db: AsyncSession,
    category_id: int | None = None,
    keyword: str | None = None,
    order_newest: bool = False,
) -> list[Product]:
    stmt = (
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.configurations).selectinload(
                ProductConfiguration.attribute_values
            ),
            selectinload(Product.reviews),
        )
        .where(Product.is_deleted.is_(False), Product.is_available.is_(True))
    )
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if keyword is not None:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                Product.product_name.ilike(pattern),
                Product.description.ilike(pattern),
            )
        )
    stmt = stmt.order_by(
        Product.created_date.desc() if order_newest else Product.id.asc()
    )
    res = await db.execute(stmt)
    return list(res.scalars().unique().all())


@router.get("/", name="store")
async def store_list(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    products = await _load_available_products(db)
    return await _render_catalog(request, db, user, products)


@router.get("/search/", name="search")
async def search(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    keyword = request.query_params.get("keyword", "").strip()
    if keyword:
        products = await _load_available_products(db, keyword=keyword, order_newest=True)
    else:
        products = []
    return await _render_catalog(request, db, user, products, keyword=keyword)


@router.get("/get_variation_stock/", name="get_variation_stock")
async def get_variation_stock(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """JSON endpoint matching Django's store:get_variation_stock."""
    product_id_raw = request.query_params.get("product_id")
    if not product_id_raw or not product_id_raw.isdigit():
        return JSONResponse(
            {"stock": 0, "message": "Product ID missing."}, status_code=400
        )

    selected_attributes: dict[str, str] = {}
    for key, value in request.query_params.items():
        if key in ("product_id", "csrf_token", "csrfmiddlewaretoken") or not value.strip():
            continue
        selected_attributes[key.strip()] = value.strip()

    if not selected_attributes:
        return JSONResponse(
            {"stock": 0, "message": "Please select all options."}, status_code=400
        )

    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.configurations)
            .selectinload(ProductConfiguration.attribute_values)
            .selectinload(AttributeValue.attribute)
        )
        .where(Product.id == int(product_id_raw), Product.is_deleted.is_(False))
    )
    product = prod_res.scalar_one_or_none()
    if product is None:
        return JSONResponse({"stock": 0, "message": "Product not found."}, status_code=404)

    av_objs: list[AttributeValue] = []
    for attr_name, val in selected_attributes.items():
        av_res = await db.execute(
            select(AttributeValue)
            .join(Attribute, AttributeValue.attribute_id == Attribute.id)
            .where(
                func.lower(Attribute.name) == attr_name.lower(),
                func.lower(AttributeValue.value) == val.lower(),
            )
        )
        av = av_res.scalar_one_or_none()
        if av is None:
            return JSONResponse(
                {"stock": 0, "message": f"Selected value not found: {attr_name}={val}."},
                status_code=404,
            )
        av_objs.append(av)

    target_sig = ProductConfiguration.build_signature(av_objs)
    matched = next(
        (c for c in product.active_configurations if c.configuration_signature == target_sig),
        None,
    )
    stock = matched.stock if matched else 0
    price = str(matched.price if matched else product.price)
    message = f"In Stock: {stock}" if stock > 0 else "Out of Stock"
    return JSONResponse({"stock": stock, "price": price, "message": message})


@router.get("/variation-stock-fragment/", name="variation_stock_fragment")
async def variation_stock_fragment(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """HTMX partial that updates price (OOB), stock status, and Add to Cart button."""
    product_id_raw = request.query_params.get("product_id")
    if not product_id_raw or not product_id_raw.isdigit():
        return templates.TemplateResponse(
            request=request,
            name="store/partials/variation_status.html",
            context={"status_class": "text-warning", "message": "Invalid product.", "can_add": False, "price": None},
        )

    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.configurations)
            .selectinload(ProductConfiguration.attribute_values)
            .selectinload(AttributeValue.attribute)
        )
        .where(Product.id == int(product_id_raw), Product.is_deleted.is_(False))
    )
    product = prod_res.scalar_one_or_none()
    if product is None:
        return templates.TemplateResponse(
            request=request,
            name="store/partials/variation_status.html",
            context={"status_class": "text-danger", "message": "Product not found.", "can_add": False, "price": None},
        )

    expected_groups = product.attribute_groups
    selected_attributes: dict[str, str] = {}
    for attr_name in expected_groups.keys():
        val = request.query_params.get(attr_name.lower(), "").strip()
        if val:
            selected_attributes[attr_name.lower()] = val

    if len(selected_attributes) < len(expected_groups):
        return templates.TemplateResponse(
            request=request,
            name="store/partials/variation_status.html",
            context={
                "status_class": "text-info",
                "message": "Please select all options.",
                "can_add": False,
                "price": product.price,
            },
        )

    av_objs: list[AttributeValue] = []
    for attr_name, val in selected_attributes.items():
        av_res = await db.execute(
            select(AttributeValue)
            .join(Attribute, AttributeValue.attribute_id == Attribute.id)
            .where(
                func.lower(Attribute.name) == attr_name.lower(),
                func.lower(AttributeValue.value) == val.lower(),
            )
        )
        av = av_res.scalar_one_or_none()
        if av is None:
            return templates.TemplateResponse(
                request=request,
                name="store/partials/variation_status.html",
                context={
                    "status_class": "text-danger",
                    "message": "Out of Stock",
                    "can_add": False,
                    "price": product.price,
                },
            )
        av_objs.append(av)

    target_sig = ProductConfiguration.build_signature(av_objs)
    matched = next(
        (c for c in product.active_configurations if c.configuration_signature == target_sig),
        None,
    )
    stock = matched.stock if matched else 0
    price = matched.price if matched else product.price
    return templates.TemplateResponse(
        request=request,
        name="store/partials/variation_status.html",
        context={
            "status_class": "text-success" if stock > 0 else "text-danger",
            "message": f"In Stock: {stock}" if stock > 0 else "Out of Stock",
            "can_add": stock > 0,
            "price": price,
        },
    )


@router.get("/category/{category_slug}/", name="products_by_category")
async def products_by_category(
    category_slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    cat_res = await db.execute(
        select(Category).where(
            Category.slug == category_slug, Category.is_deleted.is_(False)
        )
    )
    category = cat_res.scalar_one_or_none()
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found")

    products = await _load_available_products(db, category_id=category.id)
    return await _render_catalog(
        request, db, user, products, active_category=category_slug
    )


@router.get("/category/{category_slug}/{product_slug}/", name="product_detail")
async def product_detail(
    category_slug: str,
    product_slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.configurations)
            .selectinload(ProductConfiguration.attribute_values)
            .selectinload(AttributeValue.attribute),
            selectinload(Product.gallery),
            selectinload(Product.reviews)
            .selectinload(ReviewRating.user)
            .selectinload(Account.profile),
        )
        .join(Category, Product.category_id == Category.id)
        .where(
            Category.slug == category_slug,
            Category.is_deleted.is_(False),
            Product.slug == product_slug,
            Product.is_deleted.is_(False),
        )
    )
    single_product = prod_res.scalar_one_or_none()
    if single_product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    in_cart = False
    if user is not None:
        ci_res = await db.execute(
            select(CartItem.id).where(
                CartItem.user_id == user.id,
                CartItem.product_id == single_product.id,
            )
        )
        in_cart = ci_res.first() is not None
    else:
        cart_key = request.session.get("cart_id")
        if cart_key:
            ci_res = await db.execute(
                select(CartItem.id)
                .join(Cart, CartItem.cart_id == Cart.id)
                .where(
                    Cart.cart_id == cart_key,
                    CartItem.product_id == single_product.id,
                )
            )
            in_cart = ci_res.first() is not None

    orderproduct = False
    if user is not None:
        op_res = await db.execute(
            select(OrderProduct.id).where(
                OrderProduct.user_id == user.id,
                OrderProduct.product_id == single_product.id,
            )
        )
        orderproduct = op_res.first() is not None

    active_reviews = sorted(
        [r for r in single_product.reviews if r.status],
        key=lambda r: r.updated_at,
        reverse=True,
    )
    reviews_ctx = []
    for r in active_reviews:
        avatar_url = ""
        if r.user and r.user.profile and r.user.profile.profile_picture:
            avatar_url = r.user.profile.profile_picture_url
        reviews_ctx.append({"obj": r, "avatar_url": avatar_url})

    return await render_template(
        request,
        db,
        "store/product_detail.html",
        {
            "single_product": single_product,
            "in_cart": in_cart,
            "orderproduct": orderproduct,
            "reviews": reviews_ctx,
            "product_gallery": single_product.gallery,
        },
        user=user,
    )


@router.post("/submit_review/{product_id}/", name="submit_review")
async def submit_review(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_user),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    referer = request.headers.get("referer") or "/store/"
    try:
        rating = float(form.get("rating", "0"))
    except ValueError:
        add_flash(request, "Please select a valid star rating.", "error")
        return RedirectResponse(url=referer, status_code=303)

    if rating < 0.5 or rating > 5.0:
        add_flash(request, "Rating must be between 0.5 and 5.", "error")
        return RedirectResponse(url=referer, status_code=303)

    subject = str(form.get("subject", "")).strip()[:100]
    review_text = str(form.get("review", "")).strip()[:500]
    client_ip = request.client.host if request.client else ""

    existing_res = await db.execute(
        select(ReviewRating).where(
            ReviewRating.user_id == user.id,
            ReviewRating.product_id == product_id,
        )
    )
    existing = existing_res.scalar_one_or_none()
    if existing:
        existing.subject = subject
        existing.review = review_text
        existing.rating = rating
        existing.ip = client_ip
        await db.commit()
        add_flash(request, "Thank you! Your review has been updated.", "success")
    else:
        db.add(
            ReviewRating(
                product_id=product_id,
                user_id=user.id,
                subject=subject,
                review=review_text,
                rating=rating,
                ip=client_ip,
                status=True,
            )
        )
        await db.commit()
        add_flash(request, "Thank you! Your review has been submitted.", "success")

    return RedirectResponse(url=referer, status_code=303)
