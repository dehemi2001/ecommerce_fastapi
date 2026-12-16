from urllib.parse import quote

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import Account
from app.security import verify_csrf_token


class LoginRequiredRedirect(Exception):
    def __init__(self, next_url: str = "/"):
        self.next_url = next_url


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Account | None:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    result = await db.execute(
        select(Account)
        .options(selectinload(Account.profile))
        .where(Account.id == int(user_id), Account.is_active.is_(True))
    )
    user = result.scalar_one_or_none()
    if user is None:
        request.session.pop("user_id", None)
    return user


async def require_user(
    request: Request,
    user: Account | None = Depends(get_current_user),
) -> Account:
    if user is None:
        next_path = request.url.path
        if request.url.query:
            next_path = f"{next_path}?{request.url.query}"
        raise LoginRequiredRedirect(next_url=next_path)
    return user


async def require_admin(
    request: Request,
    user: Account | None = Depends(get_current_user),
) -> Account:
    if user is None:
        next_path = request.url.path
        if request.url.query:
            next_path = f"{next_path}?{request.url.query}"
        raise LoginRequiredRedirect(next_url=next_path)
    if not (user.is_admin or user.is_staff or user.is_superadmin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return user


async def assert_csrf(request: Request, submitted_token: str | None = None) -> None:
    """Validate CSRF token from form field or X-CSRFToken header."""
    session_token = request.session.get("csrf_token")
    token = submitted_token or request.headers.get("X-CSRFToken")
    if not verify_csrf_token(session_token, token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token missing or invalid.",
        )


def build_login_redirect_url(next_url: str) -> str:
    return f"/accounts/login/?next={quote(next_url, safe='/?=&')}"
