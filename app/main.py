from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.dependencies import LoginRequiredRedirect, build_login_redirect_url
from app.middleware import IdleSessionTimeoutMiddleware
from app.routers import accounts, admin, carts, orders, pages, store


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.media_root.mkdir(parents=True, exist_ok=True)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Ecommerce FastAPI",
        debug=settings.debug,
        lifespan=lifespan,
    )

    # Order matters: Starlette wraps middlewares LIFO, so adding IdleSessionTimeoutMiddleware
    # before SessionMiddleware makes SessionMiddleware run outer (populating request.session first).
    app.add_middleware(IdleSessionTimeoutMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="ecommerce_session",
        max_age=settings.session_expire_seconds * 24,
        same_site="lax",
    )

    @app.exception_handler(LoginRequiredRedirect)
    async def _login_redirect_handler(_request: Request, exc: LoginRequiredRedirect):
        return RedirectResponse(
            url=build_login_redirect_url(exc.next_url),
            status_code=303,
        )

    settings.media_root.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(settings.static_root)), name="static")
    app.mount("/media", StaticFiles(directory=str(settings.media_root)), name="media")

    app.include_router(pages.router)
    app.include_router(store.router)
    app.include_router(accounts.router)
    app.include_router(carts.router)
    app.include_router(orders.router)
    app.include_router(admin.router)
    return app


app = create_app()
