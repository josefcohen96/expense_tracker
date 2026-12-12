# --- imports ---
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path as FSPath

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware


# --- lifecycle: init DB and start/stop cron ---
# db, CronService and logger are bound further down; this only runs at startup.
@asynccontextmanager
async def _lifespan(app: FastAPI):
    try:
        db.initialise_database()
    except Exception:
        logger.exception("Database initialization failed")
        # Keep starting the app; routes like backup may help diagnose
    try:
        cron = CronService()
        cron.start()
        app.state.cron = cron
    except Exception:
        logger.exception("CronService failed to start")
    yield
    cron = getattr(app.state, "cron", None)
    if cron is not None:
        try:
            cron.stop()
        except Exception:
            logger.exception("CronService shutdown error")


# --- create app ---
app = FastAPI(title="Expense Tracker", version="0.2.0", lifespan=_lifespan)

# --- static (מצביעים ל-frontend) ---
ROOT_DIR = FSPath(__file__).resolve().parents[2]   # .../expense_tracker/app
FRONTEND_DIR = ROOT_DIR / "frontend"
STATIC_DIR = FRONTEND_DIR / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# --- sessions ---
# SESSION_SECRET_KEY must be provided via env var. Never hardcode a fallback —
# a checked-in default would let anyone with repo access forge session cookies.
# Skip the check only under pytest, where AUTH_ENABLED can also be disabled.
SESSION_SECRET_KEY = os.environ.get("SESSION_SECRET_KEY")
_running_pytest = os.environ.get("PYTEST_CURRENT_TEST") is not None
if not SESSION_SECRET_KEY:
    if _running_pytest:
        SESSION_SECRET_KEY = "pytest-only-not-for-production"
    else:
        raise RuntimeError(
            "SESSION_SECRET_KEY environment variable must be set. "
            "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(64))\""
        )

# Auto-detect HTTPS in production (Railway uses HTTPS)
is_production = os.environ.get("RAILWAY_ENVIRONMENT") is not None or os.environ.get("ENVIRONMENT") == "production"

# For Railway deployment, use more permissive cookie settings
if is_production:
    COOKIE_SAMESITE = "none"  # Railway requires 'none' for cross-site requests
    HTTPS_ONLY = True  # Railway uses HTTPS, so we need secure cookies
    SESSION_COOKIE_DOMAIN = None  # Let browser handle domain
else:
    COOKIE_SAMESITE = os.environ.get("COOKIE_SAMESITE", "lax")
    if COOKIE_SAMESITE not in {"lax", "strict", "none"}:
        COOKIE_SAMESITE = "lax"
    
    _secure_env = os.environ.get("COOKIE_SECURE")
    if _secure_env is not None:
        HTTPS_ONLY = str(_secure_env).strip().lower() in {"1", "true", "yes", "on"}
    else:
        HTTPS_ONLY = False  # Default to False for local development
    
    SESSION_COOKIE_DOMAIN = os.environ.get("SESSION_COOKIE_DOMAIN")

# Ensure correct scheme/host behind Railway proxy.
# ALLOWED_HOSTS can override via env var (comma-separated). Never use "*" in prod —
# it disables Host header validation entirely.
_default_allowed_hosts = [
    "expensetracker-production-2084.up.railway.app",
    "127.0.0.1",
    "localhost",
]
_allowed_hosts_env = os.environ.get("ALLOWED_HOSTS", "").strip()
if _allowed_hosts_env:
    allowed_hosts = [h.strip() for h in _allowed_hosts_env.split(",") if h.strip()]
else:
    allowed_hosts = _default_allowed_hosts
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=allowed_hosts,
)

session_kwargs = {
    "secret_key": SESSION_SECRET_KEY,
    "same_site": COOKIE_SAMESITE,
    "https_only": HTTPS_ONLY,
    "max_age": 86400,  # 24 hours
    "session_cookie": "session",
}
if SESSION_COOKIE_DOMAIN:
    session_kwargs["domain"] = SESSION_COOKIE_DOMAIN

# Log session configuration shape for debugging — never the secret_key itself.
print(f"Session configuration: https_only={HTTPS_ONLY}, same_site={COOKIE_SAMESITE}, domain={SESSION_COOKIE_DOMAIN}, is_production={is_production}")

# NOTE: SessionMiddleware is registered further down (after AuthMiddleware).
# Starlette's add_middleware() inserts each new middleware at the front of the
# stack, so the LAST middleware registered ends up outermost and runs FIRST on
# every request. AuthMiddleware reads request.session, so SessionMiddleware
# must be added after it — otherwise Auth runs before Session has decoded the
# cookie and request.session access fails.

from .services.logging_service import configure_logging, redirect_prints_to_logs
from .services.production_logging import log_environment_info, setup_production_logging

# --- logging (writes tracebacks to logs/server.log) ---
LOG_DIR = ROOT_DIR / "logs"

# Check if we're in production (Railway deployment)
is_production = os.environ.get("RAILWAY_ENVIRONMENT") is not None or os.environ.get("ENVIRONMENT") == "production"

if is_production:
    setup_production_logging(LOG_DIR)
    log_environment_info()
else:
    configure_logging(LOG_DIR)

logger = logging.getLogger(__name__)

# Redirect print statements to logs for production debugging
print_handler = redirect_prints_to_logs()
print_handler.__enter__()

from . import db
from .api.backup import router as backup_api
from .api.push import router as push_api
from .api.recurrences import router as recurrences_api
from .api.recurrences import system_router as system_api
from .api.renovation import router as renovation_api
from .api.shortcut import router as shortcut_api
from .api.spanish import router as spanish_api
from .api.statistics import router as statistics_api
from .api.today import router as today_api
from .api.transactions import router as transactions_api
from .api.wealth import router as wealth_api
from .api.wedding import router as wedding_api
from .api.workouts import router as workouts_api
from .auth import build_public_route_matchers, public

# --- include routers (אחרי app = FastAPI) ---
from .routes.auth import router as auth_router
from .routes.debug_logs import router as debug_logs_router
from .routes.finances import router as finances_router
from .routes.home import router as home_router
from .routes.partials import router as partials_router
from .routes.renovation import router as renovation_router
from .routes.wealth import router as wealth_router
from .routes.wedding import router as wedding_router
from .routes.workouts import router as workouts_router
from .services.auth_middleware import AuthMiddleware
from .services.cron_service import CronService

app.include_router(auth_router)
app.include_router(home_router)
app.include_router(finances_router)
app.include_router(wedding_router)
app.include_router(partials_router)
app.include_router(debug_logs_router)
app.include_router(workouts_router)
app.include_router(renovation_router)
app.include_router(wealth_router)
app.include_router(transactions_api)
app.include_router(recurrences_api)
app.include_router(system_api)
app.include_router(backup_api)
app.include_router(statistics_api)
app.include_router(wedding_api)
app.include_router(renovation_api)
app.include_router(workouts_api)
app.include_router(push_api)
app.include_router(spanish_api)
app.include_router(today_api)
app.include_router(shortcut_api)
app.include_router(wealth_api)


# Build public route matchers from routes decorated with @public
PUBLIC_ROUTE_MATCHERS = build_public_route_matchers(app)

# --- auth middleware ---
auth_enabled_env = os.environ.get("AUTH_ENABLED", "1")
running_pytest = os.environ.get("PYTEST_CURRENT_TEST") is not None
# Allow disabling auth only under pytest
auth_enabled = not (auth_enabled_env != "1" and running_pytest)

# Add AuthMiddleware BEFORE SessionMiddleware (see note above) so that, once
# both are registered, Session ends up outermost and runs first per request.
app.add_middleware(AuthMiddleware, public_route_matchers=PUBLIC_ROUTE_MATCHERS, auth_enabled=auth_enabled)

# Add SessionMiddleware last so it wraps AuthMiddleware and populates
# request.session before AuthMiddleware's dispatch runs.
try:
    app.add_middleware(SessionMiddleware, **session_kwargs)
    print("SessionMiddleware added successfully")
except Exception as e:
    print(f"Failed to add SessionMiddleware: {e}")
    # Fallback with minimal configuration
    app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET_KEY)

# Redirect root to expenses if needed (handled in pages router too)
@app.get("/health")
@public
async def health():
    return {"status": "ok"}


# (Old function-based auth middleware removed in favor of class-based one above)
