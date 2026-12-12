from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from typing import Any

from itsdangerous import BadSignature, URLSafeSerializer
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from .access import USER_YOSEF, can_access_path, home_path_for

AUTH_COOKIE_NAME = "auth_user"
WEALTH_API_PREFIX = "/api/wealth"


def _secret_key() -> str:
    # SESSION_SECRET_KEY is validated at app startup in main.py — we just read it here.
    # No hardcoded fallback: a leaked default key would let anyone forge auth cookies.
    secret_key = os.environ.get("SESSION_SECRET_KEY")
    if not secret_key:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return "pytest-only-not-for-production"
        raise RuntimeError("SESSION_SECRET_KEY must be set before AuthMiddleware is initialized")
    return secret_key


def auth_cookie_serializer() -> URLSafeSerializer:
    """Signer of the `auth_user` fallback cookie (the login route signs with the same key + salt)."""
    return URLSafeSerializer(_secret_key(), salt="auth-user")


def user_from_session_or_cookie(request: Request, serializer: URLSafeSerializer | None = None,
                                logger: logging.Logger | None = None) -> Any:
    """The logged-in user of a request: the session first, then the signed `auth_user` cookie.

    Returns the session user object (``{"username": ...}``) or None.
    """
    logger = logger or logging.getLogger(__name__)
    path = request.url.path
    method = (request.method or "GET").upper()
    try:
        if "session" in request.scope:
            user_obj = request.session.get("user")
            if user_obj:
                return user_obj
    except Exception as session_error:
        logger.warning("AuthMiddleware: session access failed", extra={
            "path": path,
            "method": method,
            "session_error_type": type(session_error).__name__,
        })

    try:
        token = request.cookies.get(AUTH_COOKIE_NAME)
        if token:
            data = (serializer or auth_cookie_serializer()).loads(token)
            username = (data or {}).get("u")
            if username:
                return {"username": username}
    except BadSignature:
        logger.warning("AuthMiddleware: invalid auth cookie signature", extra={
            "path": path,
            "method": method,
        })
    except Exception as e:
        logger.warning("AuthMiddleware: cookie auth error", extra={
            "path": path,
            "method": method,
            "error_type": type(e).__name__,
        })
    return None


def request_user(request: Request) -> Any:
    """The user of any request, @public routes included.

    AuthMiddleware stores the user on `request.state` for guarded routes (and stands
    Yosef in for every request when auth is disabled under pytest); a @public route
    skips that step, so fall back to resolving the session / cookie here.
    """
    user = getattr(request.state, "user", None)
    if user:
        return user
    return user_from_session_or_cookie(request)


class AuthMiddleware(BaseHTTPMiddleware):
    """Auth guard middleware.

    - Allows static assets and service worker.
    - Allows routes marked @public (provided via regex+methods tuples).
    - Requires a logged-in session user for all other routes.
    - For GET: redirects to /login?next=...; for non-GET: redirects to /login.
    """

    def __init__(
        self,
        app: Any,
        public_route_matchers: Iterable[tuple[Any, set[str]]],
        auth_enabled: bool = True,
    ) -> None:
        super().__init__(app)
        self.public_route_matchers: list[tuple[Any, set[str]]] = list(public_route_matchers)
        self.auth_enabled = auth_enabled
        self.logger = logging.getLogger(__name__)
        # Fallback cookie-based auth (signed).
        self.secret_key = _secret_key()
        self.serializer = URLSafeSerializer(self.secret_key, salt="auth-user")
        self.cookie_name = AUTH_COOKIE_NAME

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self.auth_enabled:
            # Auth is only disabled under pytest. Present a full-access user so
            # per-module permission checks downstream behave like a signed-in
            # owner instead of an anonymous caller.
            try:
                request.state.user = {"username": USER_YOSEF}
            except Exception:
                pass
            return await call_next(request)

        path = request.url.path
        method = (request.method or "GET").upper()

        # Lightweight per-request log. We deliberately do NOT log cookies, headers,
        # or the full session dict — those contain auth tokens that would leak if
        # log files are ever exposed.
        auth_logger = logging.getLogger("app.auth")
        is_production = os.environ.get("RAILWAY_ENVIRONMENT") is not None or os.environ.get("ENVIRONMENT") == "production"
        if not is_production:
            auth_logger.debug(f"Request: {method} {path}")

        # Allow unauthenticated access to static and service worker
        if path.startswith("/static/") or path == "/sw.js":
            return await call_next(request)
        # Always allow health endpoint
        if path == "/health":
            return await call_next(request)

        # Allow @public endpoints
        try:
            for regex, methods in self.public_route_matchers:
                try:
                    if regex.match(path) and (not methods or method in methods):
                        self.logger.debug("AuthMiddleware: public route allowed", extra={
                            "path": path,
                            "method": method,
                        })
                        return await call_next(request)
                except Exception:
                    # Best-effort; ignore a broken matcher
                    continue
        except Exception:
            self.logger.exception("AuthMiddleware: error checking public matchers")

        # Require a session user for everything else (session first, then the signed cookie)
        user_obj = user_from_session_or_cookie(request, self.serializer, self.logger)
        user_in_session = bool(user_obj)

        if user_in_session:
            # Expose the resolved user to routes/templates (works for both the
            # session and the signed-cookie fallback).
            try:
                request.state.user = user_obj
            except Exception:
                pass

            # Module-level access: some users only own part of the app.
            if not can_access_path(user_obj, path):
                self.logger.info("AuthMiddleware: module access denied", extra={
                    "path": path,
                    "method": method,
                })
                # The wealth API answers every blocked call with 403, reads included;
                # other modules keep redirecting a blocked GET to the user's home.
                if method == "GET" and not path.startswith(WEALTH_API_PREFIX):
                    return RedirectResponse(url=home_path_for(user_obj), status_code=302)
                return JSONResponse({"detail": "אין לך הרשאה לפעולה הזו"}, status_code=403)

            return await call_next(request)

        # Not authenticated -> always go to /login (no next param)
        if method == "GET":
            # Special-case: avoid loop for /logout
            if path == "/logout":
                return RedirectResponse(url="/login", status_code=302)
            self.logger.info("AuthMiddleware: redirecting unauthenticated GET", extra={
                "path": path,
            })
            return RedirectResponse(url="/login", status_code=302)

        self.logger.info("AuthMiddleware: redirecting unauthenticated non-GET", extra={
            "path": path,
            "method": method,
        })
        return RedirectResponse(url="/login", status_code=302)


