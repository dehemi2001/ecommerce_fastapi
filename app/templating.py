from dataclasses import dataclass
from decimal import Decimal
import math
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import Account, Cart, CartItem, Category, Company
from app.security import generate_csrf_token

settings = get_settings()
templates = Jinja2Templates(directory=str(settings.templates_dir))


def format_lkr(value: Any) -> str:
    try:
        dec = Decimal(str(value))
        return f"{dec:,.2f}"
    except Exception:
        return str(value)


def capfirst(value: Any) -> str:
    s = str(value or "")
    return s[0].upper() + s[1:] if s else ""


templates.env.filters["lkr"] = format_lkr
templates.env.filters["capfirst"] = capfirst
templates.env.globals["paypal_client_id"] = settings.paypal_client_id


@dataclass
class Page:
    items: list[Any]
    number: int
    per_page: int
    total_count: int

    @property
    def num_pages(self) -> int:
        return max(1, math.ceil(self.total_count / self.per_page)) if self.total_count else 1

    @property
    def has_other_pages(self) -> bool:
        return self.num_pages > 1

    @property
    def has_previous(self) -> bool:
        return self.number > 1

    @property
    def has_next(self) -> bool:
        return self.number < self.num_pages

    @property
    def previous_page_number(self) -> int:
        return max(1, self.number - 1)

    @property
    def next_page_number(self) -> int:
        return min(self.num_pages, self.number + 1)

    @property
    def page_range(self) -> range:
        return range(1, self.num_pages + 1)


def add_flash(request: Request, message: str, category: str = "info") -> None:
    """Queue a Bootstrap-compatible flash message in the user's session.

    Maps 'error' -> 'danger' to match Django's MESSAGE_TAGS.
    """
    tag = "danger" if category == "error" else category
    flashes = list(request.session.get("flashes", []))
    flashes.append({"category": tag, "message": message})
    request.session["flashes"] = flashes


def pop_flashes(request: Request) -> list[dict[str, str]]:
    flashes = request.session.pop("flashes", [])
    return flashes if isinstance(flashes, list) else []


def get_csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not token:
        token = generate_csrf_token()
        request.session["csrf_token"] = token
    return token


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


async def build_base_context(
    request: Request,
    db: AsyncSession,
    user: Account | None = None,
    include_flashes: bool = True,
) -> dict[str, Any]:
    company_res = await db.execute(select(Company).limit(1))
    company = company_res.scalar_one_or_none()

    cat_res = await db.execute(
        select(Category)
        .where(Category.is_deleted.is_(False))
        .order_by(Category.category_name.asc())
    )
    links = list(cat_res.scalars().all())

    cart_count = 0
    if not request.url.path.startswith("/admin"):
        if user is not None:
            cnt_res = await db.execute(
                select(func.coalesce(func.sum(CartItem.quantity), 0)).where(
                    CartItem.user_id == user.id,
                    CartItem.is_active.is_(True),
                )
            )
            cart_count = int(cnt_res.scalar() or 0)
        else:
            guest_cart_key = request.session.get("cart_id")
            if guest_cart_key:
                cnt_res = await db.execute(
                    select(func.coalesce(func.sum(CartItem.quantity), 0))
                    .join(Cart, CartItem.cart_id == Cart.id)
                    .where(
                        Cart.cart_id == guest_cart_key,
                        CartItem.is_active.is_(True),
                    )
                )
                cart_count = int(cnt_res.scalar() or 0)

    return {
        "request": request,
        "company": company,
        "links": links,
        "cart_count": cart_count,
        "user": user,
        "csrf_token": get_csrf_token(request),
        "messages": pop_flashes(request) if include_flashes else [],
        "paypal_client_id": get_settings().paypal_client_id,
    }


async def render_template(
    request: Request,
    db: AsyncSession,
    template_name: str,
    context: dict[str, Any] | None = None,
    user: Account | None = None,
    status_code: int = 200,
    include_flashes: bool = True,
) -> HTMLResponse:
    base = await build_base_context(
        request, db, user=user, include_flashes=include_flashes
    )
    if context:
        base.update(context)
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context=base,
        status_code=status_code,
    )
