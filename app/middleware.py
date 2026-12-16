import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import RedirectResponse

from app.config import get_settings
from app.security import generate_csrf_token


class IdleSessionTimeoutMiddleware(BaseHTTPMiddleware):
    """Expires authenticated sessions after `session_expire_seconds` of inactivity,
    mirroring django-session-timeout, and ensures a CSRF token exists in session.
    """

    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        session = request.session

        if "csrf_token" not in session:
            session["csrf_token"] = generate_csrf_token()

        now = int(time.time())
        user_id = session.get("user_id")
        if user_id is not None:
            last_activity = session.get("last_activity")
            if last_activity is not None and (now - int(last_activity)) > settings.session_expire_seconds:
                cart_id = session.get("cart_id")
                session.clear()
                if cart_id:
                    session["cart_id"] = cart_id
                session["csrf_token"] = generate_csrf_token()
                session["flashes"] = [
                    {"category": "warning", "message": "Your session has expired. Please log in again."}
                ]
                return RedirectResponse(url="/accounts/login/", status_code=303)
            session["last_activity"] = now

        response = await call_next(request)
        return response
