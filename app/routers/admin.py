from decimal import Decimal, InvalidOperation
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import assert_csrf, require_admin
from app.models import (
    ORDER_STATUSES,
    Account,
    Attribute,
    AttributeValue,
    Category,
    Company,
    Order,
    OrderProduct,
    Payment,
    Product,
    ProductConfiguration,
    ProductGallery,
    ReviewRating,
)
from app.services.media import delete_media_file, save_image_upload
from app.services.orders import update_order_status
from app.templating import Page, add_flash, is_htmx, render_template

router = APIRouter(prefix="/admin", tags=["admin"])


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "item"


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@router.get("/", name="admin_dashboard")
async def admin_dashboard(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    stats = {
        "products": (await db.execute(select(func.count(Product.id)).where(Product.is_deleted.is_(False)))).scalar() or 0,
        "categories": (await db.execute(select(func.count(Category.id)).where(Category.is_deleted.is_(False)))).scalar() or 0,
        "orders": (await db.execute(select(func.count(Order.id)).where(Order.is_ordered.is_(True)))).scalar() or 0,
        "revenue": (await db.execute(select(func.coalesce(func.sum(Order.order_total), 0)).where(Order.is_ordered.is_(True)))).scalar() or Decimal("0.00"),
        "accounts": (await db.execute(select(func.count(Account.id)))).scalar() or 0,
    }
    recent_res = await db.execute(
        select(Order)
        .options(selectinload(Order.payment))
        .where(Order.is_ordered.is_(True))
        .order_by(Order.created_at.desc())
        .limit(10)
    )
    recent_orders = list(recent_res.scalars().all())
    return await render_template(
        request,
        db,
        "admin/dashboard.html",
        {"stats": stats, "recent_orders": recent_orders},
        user=user,
    )


# ---------------------------------------------------------------------------
# Categories (with soft delete / restore)
# ---------------------------------------------------------------------------
@router.get("/categories/", name="admin_categories")
async def admin_categories(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    show_deleted = request.query_params.get("deleted", "all")
    stmt = select(Category).order_by(Category.id.desc())
    if show_deleted == "yes":
        stmt = stmt.where(Category.is_deleted.is_(True))
    elif show_deleted == "no":
        stmt = stmt.where(Category.is_deleted.is_(False))
    categories = list((await db.execute(stmt)).scalars().all())

    edit_id = request.query_params.get("edit")
    editing = None
    if edit_id and edit_id.isdigit():
        editing = (
            await db.execute(select(Category).where(Category.id == int(edit_id)))
        ).scalar_one_or_none()

    return await render_template(
        request,
        db,
        "admin/categories.html",
        {"categories": categories, "editing": editing, "show_deleted": show_deleted},
        user=user,
    )


@router.post("/categories/save/")
async def admin_category_save(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    cat_id = str(form.get("id", "")).strip()
    name = str(form.get("category_name", "")).strip()
    slug = str(form.get("slug", "")).strip() or _slugify(name)
    description = str(form.get("description", "")).strip()

    if not name:
        add_flash(request, "Category name is required.", "error")
        return RedirectResponse(url="/admin/categories/", status_code=303)

    if cat_id.isdigit():
        cat = (await db.execute(select(Category).where(Category.id == int(cat_id)))).scalar_one_or_none()
        if cat is None:
            raise HTTPException(status_code=404, detail="Category not found")
        cat.category_name = name
        cat.slug = slug
        cat.description = description
    else:
        cat = Category(category_name=name, slug=slug, description=description)
        db.add(cat)

    upload = form.get("cat_image")
    if upload and getattr(upload, "filename", ""):
        try:
            new_path = await save_image_upload(upload, "photos/categories", old_relative_path=cat.cat_image)
            if new_path:
                cat.cat_image = new_path
        except ValueError as exc:
            add_flash(request, str(exc), "error")
            return RedirectResponse(url="/admin/categories/", status_code=303)

    try:
        await db.commit()
        add_flash(request, f"Category '{name}' saved.", "success")
    except Exception:
        await db.rollback()
        add_flash(request, "Category name or slug already exists.", "error")
    return RedirectResponse(url="/admin/categories/", status_code=303)


@router.post("/categories/{category_id}/soft-delete/")
async def admin_category_soft_delete(
    category_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    cat = (await db.execute(select(Category).where(Category.id == category_id))).scalar_one_or_none()
    if cat:
        cat.soft_delete()
        await db.commit()
        add_flash(request, f"Category '{cat.category_name}' soft deleted.", "success")
    return RedirectResponse(url="/admin/categories/", status_code=303)


@router.post("/categories/{category_id}/restore/")
async def admin_category_restore(
    category_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    cat = (await db.execute(select(Category).where(Category.id == category_id))).scalar_one_or_none()
    if cat:
        cat.restore()
        await db.commit()
        add_flash(request, f"Category '{cat.category_name}' restored.", "success")
    return RedirectResponse(url="/admin/categories/", status_code=303)


# ---------------------------------------------------------------------------
# Products + Inline Gallery & Reviews
# ---------------------------------------------------------------------------
@router.get("/products/", name="admin_products")
async def admin_products(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    show_deleted = request.query_params.get("deleted", "all")
    q = request.query_params.get("q", "").strip()
    stmt = (
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.configurations))
        .order_by(Product.modified_date.desc())
    )
    if show_deleted == "yes":
        stmt = stmt.where(Product.is_deleted.is_(True))
    elif show_deleted == "no":
        stmt = stmt.where(Product.is_deleted.is_(False))
    if q:
        stmt = stmt.where(Product.product_name.ilike(f"%{q}%"))

    products = list((await db.execute(stmt)).scalars().unique().all())
    return await render_template(
        request,
        db,
        "admin/products.html",
        {"products": products, "show_deleted": show_deleted, "q": q},
        user=user,
    )


@router.get("/products/new/", name="admin_product_new")
async def admin_product_new(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    categories = list(
        (await db.execute(select(Category).where(Category.is_deleted.is_(False)).order_by(Category.category_name)))
        .scalars()
        .all()
    )
    return await render_template(
        request,
        db,
        "admin/product_form.html",
        {"product": None, "categories": categories},
        user=user,
    )


@router.get("/products/{product_id}/", name="admin_product_edit")
async def admin_product_edit(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.gallery),
            selectinload(Product.reviews).selectinload(ReviewRating.user),
        )
        .where(Product.id == product_id)
    )
    product = prod_res.scalar_one_or_none()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    categories = list(
        (await db.execute(select(Category).order_by(Category.category_name))).scalars().all()
    )
    return await render_template(
        request,
        db,
        "admin/product_form.html",
        {"product": product, "categories": categories},
        user=user,
    )


@router.post("/products/save/")
async def admin_product_save(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    prod_id = str(form.get("id", "")).strip()
    name = str(form.get("product_name", "")).strip()
    slug = str(form.get("slug", "")).strip() or _slugify(name)
    description = str(form.get("description", "")).strip()
    category_id_raw = str(form.get("category_id", "")).strip()
    is_available = form.get("is_available") == "on"

    if not name or not category_id_raw.isdigit():
        add_flash(request, "Product name and category are required.", "error")
        return RedirectResponse(url="/admin/products/", status_code=303)

    if prod_id.isdigit():
        product = (await db.execute(select(Product).where(Product.id == int(prod_id)))).scalar_one_or_none()
        if product is None:
            raise HTTPException(status_code=404, detail="Product not found")
        product.product_name = name
        product.slug = slug
        product.description = description
        product.category_id = int(category_id_raw)
        product.is_available = is_available
    else:
        product = Product(
            product_name=name,
            slug=slug,
            description=description,
            category_id=int(category_id_raw),
            is_available=is_available,
        )
        db.add(product)

    upload = form.get("images")
    if upload and getattr(upload, "filename", ""):
        try:
            new_path = await save_image_upload(
                upload, "photos/products", old_relative_path=product.images
            )
            if new_path:
                product.images = new_path
        except ValueError as exc:
            add_flash(request, str(exc), "error")
            return RedirectResponse(url="/admin/products/", status_code=303)

    try:
        await db.commit()
        await db.refresh(product)
        add_flash(request, f"Product '{product.product_name}' saved.", "success")
        return RedirectResponse(url=f"/admin/products/{product.id}/", status_code=303)
    except Exception:
        await db.rollback()
        add_flash(request, "Product name or slug already exists.", "error")
        return RedirectResponse(url="/admin/products/", status_code=303)


@router.post("/products/{product_id}/soft-delete/")
async def admin_product_soft_delete(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    product = (await db.execute(select(Product).where(Product.id == product_id))).scalar_one_or_none()
    if product:
        product.soft_delete()
        await db.commit()
        add_flash(request, f"Product '{product.product_name}' soft deleted.", "success")
    return RedirectResponse(url="/admin/products/", status_code=303)


@router.post("/products/{product_id}/restore/")
async def admin_product_restore(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    product = (await db.execute(select(Product).where(Product.id == product_id))).scalar_one_or_none()
    if product:
        product.restore()
        await db.commit()
        add_flash(request, f"Product '{product.product_name}' restored.", "success")
    return RedirectResponse(url="/admin/products/", status_code=303)


@router.post("/products/{product_id}/gallery/add/")
async def admin_gallery_add(
    product_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    upload = form.get("image")
    if upload and getattr(upload, "filename", ""):
        try:
            new_path = await save_image_upload(upload, "store/products")
            if new_path:
                db.add(ProductGallery(product_id=product_id, image=new_path))
                await db.commit()
                add_flash(request, "Gallery image added.", "success")
        except ValueError as exc:
            add_flash(request, str(exc), "error")
    return RedirectResponse(url=f"/admin/products/{product_id}/", status_code=303)


@router.post("/products/{product_id}/gallery/{gallery_id}/delete/")
async def admin_gallery_delete(
    product_id: int,
    gallery_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    item = (
        await db.execute(
            select(ProductGallery).where(
                ProductGallery.id == gallery_id, ProductGallery.product_id == product_id
            )
        )
    ).scalar_one_or_none()
    if item:
        old_path = item.image
        await db.delete(item)
        await db.commit()
        delete_media_file(old_path)
        add_flash(request, "Gallery image removed.", "success")
    return RedirectResponse(url=f"/admin/products/{product_id}/", status_code=303)


# ---------------------------------------------------------------------------
# Attributes & Values
# ---------------------------------------------------------------------------
@router.get("/attributes/", name="admin_attributes")
async def admin_attributes(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    attrs = list(
        (
            await db.execute(
                select(Attribute)
                .options(selectinload(Attribute.values))
                .order_by(Attribute.name.asc())
            )
        )
        .scalars()
        .unique()
        .all()
    )
    return await render_template(
        request, db, "admin/attributes.html", {"attributes": attrs}, user=user
    )


@router.post("/attributes/add/")
async def admin_attribute_add(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    name = str(form.get("name", "")).strip()
    if name:
        try:
            db.add(Attribute(name=name))
            await db.commit()
            add_flash(request, f"Attribute '{name}' created.", "success")
        except Exception:
            await db.rollback()
            add_flash(request, f"Attribute '{name}' already exists.", "error")
    return RedirectResponse(url="/admin/attributes/", status_code=303)


@router.post("/attributes/{attribute_id}/values/add/")
async def admin_attribute_value_add(
    attribute_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    val = str(form.get("value", "")).strip()
    if val:
        try:
            db.add(AttributeValue(attribute_id=attribute_id, value=val))
            await db.commit()
            add_flash(request, f"Added value '{val}'.", "success")
        except Exception:
            await db.rollback()
            add_flash(request, f"Value '{val}' already exists for this attribute.", "error")
    return RedirectResponse(url="/admin/attributes/", status_code=303)


@router.post("/attributes/values/{value_id}/delete/")
async def admin_attribute_value_delete(
    value_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    av = (await db.execute(select(AttributeValue).where(AttributeValue.id == value_id))).scalar_one_or_none()
    if av:
        await db.delete(av)
        await db.commit()
        add_flash(request, "Attribute value deleted.", "success")
    return RedirectResponse(url="/admin/attributes/", status_code=303)


# ---------------------------------------------------------------------------
# Product Configurations (with HTMX inline editing + soft delete / restore)
# ---------------------------------------------------------------------------
@router.get("/configurations/", name="admin_configurations")
async def admin_configurations(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    product_filter = request.query_params.get("product_id", "").strip()
    stmt = (
        select(ProductConfiguration)
        .options(
            selectinload(ProductConfiguration.product),
            selectinload(ProductConfiguration.attribute_values).selectinload(
                AttributeValue.attribute
            ),
        )
        .order_by(ProductConfiguration.updated_date.desc())
    )
    if product_filter.isdigit():
        stmt = stmt.where(ProductConfiguration.product_id == int(product_filter))

    configs = list((await db.execute(stmt)).scalars().unique().all())
    products = list(
        (await db.execute(select(Product).where(Product.is_deleted.is_(False)).order_by(Product.product_name)))
        .scalars()
        .all()
    )
    attributes = list(
        (
            await db.execute(
                select(Attribute)
                .options(selectinload(Attribute.values))
                .order_by(Attribute.name.asc())
            )
        )
        .scalars()
        .unique()
        .all()
    )
    return await render_template(
        request,
        db,
        "admin/configurations.html",
        {
            "configs": configs,
            "products": products,
            "attributes": attributes,
            "product_filter": product_filter,
        },
        user=user,
    )


@router.post("/configurations/add/")
async def admin_configuration_add(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    product_id_raw = str(form.get("product_id", "")).strip()
    if not product_id_raw.isdigit():
        add_flash(request, "Please choose a product.", "error")
        return RedirectResponse(url="/admin/configurations/", status_code=303)

    try:
        stock = max(0, int(form.get("stock", "0")))
        price = Decimal(str(form.get("price", "0")))
    except (ValueError, InvalidOperation):
        add_flash(request, "Invalid stock or price.", "error")
        return RedirectResponse(url="/admin/configurations/", status_code=303)

    av_ids: list[int] = []
    for key, val in form.items():
        if key.startswith("attr_") and str(val).isdigit():
            av_ids.append(int(val))

    av_objs: list[AttributeValue] = []
    if av_ids:
        av_objs = list(
            (await db.execute(select(AttributeValue).where(AttributeValue.id.in_(av_ids))))
            .scalars()
            .all()
        )
        # Ensure at most one value per attribute
        if len({av.attribute_id for av in av_objs}) != len(av_objs):
            add_flash(request, "Each attribute can only have one value per configuration.", "error")
            return RedirectResponse(url="/admin/configurations/", status_code=303)

    sig = ProductConfiguration.build_signature(av_objs)
    dup = (
        await db.execute(
            select(ProductConfiguration.id).where(
                ProductConfiguration.product_id == int(product_id_raw),
                ProductConfiguration.configuration_signature == sig,
            )
        )
    ).first()
    if dup is not None:
        add_flash(
            request,
            "This combination of attribute values already exists for this product.",
            "error",
        )
        return RedirectResponse(url="/admin/configurations/", status_code=303)

    cfg = ProductConfiguration(
        product_id=int(product_id_raw),
        stock=stock,
        price=price,
        is_active=form.get("is_active") == "on",
        configuration_signature=sig,
    )
    cfg.attribute_values = av_objs
    db.add(cfg)
    await db.commit()
    add_flash(request, "Configuration added.", "success")
    return RedirectResponse(url="/admin/configurations/", status_code=303)


@router.post("/configurations/{config_id}/inline-update/")
async def admin_configuration_inline_update(
    config_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    res = await db.execute(
        select(ProductConfiguration)
        .options(
            selectinload(ProductConfiguration.product),
            selectinload(ProductConfiguration.attribute_values).selectinload(
                AttributeValue.attribute
            ),
        )
        .where(ProductConfiguration.id == config_id)
    )
    cfg = res.scalar_one_or_none()
    if cfg is None:
        raise HTTPException(status_code=404, detail="Configuration not found")

    try:
        cfg.stock = max(0, int(form.get("stock", cfg.stock)))
        cfg.price = Decimal(str(form.get("price", cfg.price)))
        cfg.is_active = form.get("is_active") == "on"
        await db.commit()
        saved = True
    except (ValueError, InvalidOperation):
        saved = False

    if is_htmx(request):
        return await render_template(
            request,
            db,
            "admin/partials/config_row.html",
            {"cfg": cfg, "saved": saved},
            user=user,
            include_flashes=False,
        )
    add_flash(request, "Configuration updated." if saved else "Invalid values.", "success" if saved else "error")
    return RedirectResponse(url="/admin/configurations/", status_code=303)


@router.post("/configurations/{config_id}/soft-delete/")
async def admin_configuration_soft_delete(
    config_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    cfg = (await db.execute(select(ProductConfiguration).where(ProductConfiguration.id == config_id))).scalar_one_or_none()
    if cfg:
        cfg.soft_delete()
        await db.commit()
        add_flash(request, "Configuration soft deleted.", "success")
    return RedirectResponse(url="/admin/configurations/", status_code=303)


@router.post("/configurations/{config_id}/restore/")
async def admin_configuration_restore(
    config_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    cfg = (await db.execute(select(ProductConfiguration).where(ProductConfiguration.id == config_id))).scalar_one_or_none()
    if cfg:
        cfg.restore()
        await db.commit()
        add_flash(request, "Configuration restored.", "success")
    return RedirectResponse(url="/admin/configurations/", status_code=303)


# ---------------------------------------------------------------------------
# Orders & Status Updates (triggering invoice emails)
# ---------------------------------------------------------------------------
@router.get("/orders/", name="admin_orders")
async def admin_orders(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    status_filter = request.query_params.get("status", "").strip()
    q = request.query_params.get("q", "").strip()
    try:
        page_num = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        page_num = 1

    stmt = select(Order).options(selectinload(Order.payment)).order_by(Order.created_at.desc())
    if status_filter in ORDER_STATUSES:
        stmt = stmt.where(Order.status == status_filter)
    if q:
        pat = f"%{q}%"
        stmt = stmt.where(
            or_(
                Order.order_number.ilike(pat),
                Order.first_name.ilike(pat),
                Order.last_name.ilike(pat),
                Order.email.ilike(pat),
                Order.phone.ilike(pat),
            )
        )

    all_orders = list((await db.execute(stmt)).scalars().all())
    per_page = 20
    start = (page_num - 1) * per_page
    paged = Page(
        items=all_orders[start : start + per_page],
        number=page_num,
        per_page=per_page,
        total_count=len(all_orders),
    )
    return await render_template(
        request,
        db,
        "admin/orders.html",
        {
            "orders": paged,
            "statuses": ORDER_STATUSES,
            "status_filter": status_filter,
            "q": q,
        },
        user=user,
    )


@router.get("/orders/{order_id}/", name="admin_order_detail")
async def admin_order_detail(
    order_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    order = (
        await db.execute(
            select(Order)
            .options(
                selectinload(Order.payment),
                selectinload(Order.items).selectinload(OrderProduct.product),
                selectinload(Order.items)
                .selectinload(OrderProduct.attribute_values)
                .selectinload(AttributeValue.attribute),
            )
            .where(Order.id == order_id)
        )
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return await render_template(
        request,
        db,
        "admin/order_detail.html",
        {"order": order, "statuses": ORDER_STATUSES},
        user=user,
    )


@router.post("/orders/{order_id}/status/")
async def admin_order_status_update(
    order_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    new_status = str(form.get("status", "")).strip()
    if new_status not in ORDER_STATUSES:
        add_flash(request, "Invalid order status.", "error")
        return RedirectResponse(url=f"/admin/orders/{order_id}/", status_code=303)

    order = (await db.execute(select(Order).where(Order.id == order_id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")

    emailed = await update_order_status(db, order=order, new_status=new_status)
    msg = f"Order status updated to {new_status}."
    if emailed:
        msg += " Customer invoice email sent."
    add_flash(request, msg, "success")
    return RedirectResponse(url=f"/admin/orders/{order_id}/", status_code=303)


# ---------------------------------------------------------------------------
# Payments
# ---------------------------------------------------------------------------
@router.get("/payments/", name="admin_payments")
async def admin_payments(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    payments = list(
        (
            await db.execute(
                select(Payment)
                .options(selectinload(Payment.user))
                .order_by(Payment.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return await render_template(
        request, db, "admin/payments.html", {"payments": payments}, user=user
    )


# ---------------------------------------------------------------------------
# Accounts & Profiles
# ---------------------------------------------------------------------------
@router.get("/accounts/", name="admin_accounts")
async def admin_accounts(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    accounts = list(
        (
            await db.execute(
                select(Account)
                .options(selectinload(Account.profile))
                .order_by(Account.date_joined.desc())
            )
        )
        .scalars()
        .all()
    )
    return await render_template(
        request, db, "admin/accounts.html", {"accounts": accounts}, user=user
    )


@router.post("/accounts/{account_id}/toggle-active/")
async def admin_account_toggle_active(
    account_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))
    acc = (await db.execute(select(Account).where(Account.id == account_id))).scalar_one_or_none()
    if acc and acc.id != current_user.id:
        acc.is_active = not acc.is_active
        await db.commit()
        add_flash(request, f"Updated active status for {acc.email}.", "success")
    return RedirectResponse(url="/admin/accounts/", status_code=303)


# ---------------------------------------------------------------------------
# Company Singleton
# ---------------------------------------------------------------------------
@router.get("/company/", name="admin_company")
async def admin_company_get(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account = Depends(require_admin),
):
    company = (await db.execute(select(Company).limit(1))).scalar_one_or_none()
    return await render_template(
        request, db, "admin/company.html", {"company_obj": company}, user=user
    )


@router.post("/company/")
async def admin_company_post(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _user: Account = Depends(require_admin),
):
    form = await request.form()
    await assert_csrf(request, str(form.get("csrf_token", "")))

    company = (await db.execute(select(Company).limit(1))).scalar_one_or_none()
    if company is None:
        company = Company(name=str(form.get("name", "Store")).strip() or "Store")
        db.add(company)

    company.name = str(form.get("name", company.name)).strip() or company.name
    company.description = str(form.get("description", "")).strip()
    company.address = str(form.get("address", "")).strip()
    company.email = str(form.get("email", "")).strip()
    company.phone = str(form.get("phone", "")).strip()
    company.open_hours = str(form.get("open_hours", "")).strip()
    company.facebook_url = str(form.get("facebook_url", "")).strip()
    company.twitter_url = str(form.get("twitter_url", "")).strip()
    company.instagram_url = str(form.get("instagram_url", "")).strip()
    company.about_us = str(form.get("about_us", ""))
    company.terms_conditions = str(form.get("terms_conditions", ""))
    company.privacy_policy = str(form.get("privacy_policy", ""))

    for field_name in ("logo", "cover_image"):
        upload = form.get(field_name)
        if upload and getattr(upload, "filename", ""):
            try:
                old_val = getattr(company, field_name)
                new_path = await save_image_upload(upload, "company", old_relative_path=old_val)
                if new_path:
                    setattr(company, field_name, new_path)
            except ValueError as exc:
                add_flash(request, str(exc), "error")
                return RedirectResponse(url="/admin/company/", status_code=303)

    await db.commit()
    add_flash(request, "Company settings updated.", "success")
    return RedirectResponse(url="/admin/company/", status_code=303)
