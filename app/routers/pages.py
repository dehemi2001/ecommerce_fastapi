from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Account, Category, Product, ProductConfiguration
from app.templating import render_template

router = APIRouter()


@router.get("/", name="home")
async def home(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    cat_res = await db.execute(
        select(Category)
        .where(Category.is_deleted.is_(False))
        .order_by(Category.id.asc())
    )
    categories = list(cat_res.scalars().all())

    prod_res = await db.execute(
        select(Product)
        .options(
            selectinload(Product.category),
            selectinload(Product.configurations),
            selectinload(Product.reviews),
        )
        .where(Product.is_deleted.is_(False), Product.is_available.is_(True))
    )
    all_products = list(prod_res.scalars().unique().all())

    by_category: dict[int, list[Product]] = {}
    for p in all_products:
        by_category.setdefault(p.category_id, []).append(p)

    categories_products: dict[Category, list[Product]] = {}
    for cat in categories:
        cat_prods = by_category.get(cat.id, [])
        if cat_prods:
            cat_prods.sort(
                key=lambda p: (p.average_review, p.created_date),
                reverse=True,
            )
            categories_products[cat] = cat_prods[:4]

    return await render_template(
        request,
        db,
        "home.html",
        {"categories_products": categories_products},
        user=user,
    )


@router.get("/about-us/", name="about_us")
async def about_us(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(request, db, "pages/about_us.html", user=user)


@router.get("/contact-us/", name="contact_us")
async def contact_us(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(request, db, "pages/contact_us.html", user=user)


@router.get("/terms-and-conditions/", name="terms_conditions")
async def terms_conditions(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(request, db, "pages/terms_conditions.html", user=user)


@router.get("/privacy-policy/", name="privacy_policy")
async def privacy_policy(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: Account | None = Depends(get_current_user),
):
    return await render_template(request, db, "pages/privacy_policy.html", user=user)
