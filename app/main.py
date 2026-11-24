"""Builds the FastAPI app: security settings, request logging, routes, errors.

The /docs page is created automatically by FastAPI from the routes and the
request/response classes, so it's always up to date with the code.
"""

import time
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.errors import register_error_handlers
from app.logger import bold, cyan, gray, green, log, red, yellow
from app.modules.auth.routes import router as auth_router
from app.modules.coupons.routes import admin_router as admin_coupons_router
from app.modules.coupons.routes import customer_router as customer_coupons_router
from app.modules.coupons.routes import mediator_router
from app.modules.users.routes import admin_router as admin_users_router
from app.modules.profiles.routes import admin_router as admin_profiles_router
from app.modules.profiles.routes import customer_router as customer_profile_router
from app.modules.profiles.routes import photo_router as profile_photo_router
from app.modules.leads.routes import admin_router as admin_leads_router
from app.modules.leads.routes import router as leads_router
from app.modules.notifications.routes import router as notifications_router
from app.modules.payments.routes import admin_router as admin_payments_router
from app.modules.payments.routes import mediator_router as mediator_topups_router
from app.modules.payments.routes import webhook_router as payments_webhook_router
from app.modules.reports.routes import router as reports_router
from app.modules.users.routes import router as users_router
from app.modules.wallet.routes import admin_router as admin_wallet_router
from app.modules.wallet.routes import mediator_router as mediator_wallet_router

DESCRIPTION = """
Backend for the Haldi Matrimony coupon and scratch-card app.

**How to try it here:**
1. Open **Auth → POST /auth/login**, click *Try it out*, then *Execute* (the example is the local Admin).
2. Copy the `accessToken` from the response.
3. Click the green **Authorize** button at the top, paste the token, and click *Authorize*.
4. Now every other endpoint works with *Try it out*. The token lasts 15 minutes; log in again when you get `401`.

Money values are strings with 2 decimals (`"500.00"`). Dates are UTC in ISO format.
Every error looks like `{ "error": { "code", "message", "details" } }`, and `message` is safe to show users.
"""

TAGS = [
    {"name": "Auth", "description": "Sign up, log in, stay logged in, log out"},
    {"name": "Account", "description": "Who is logged in"},
    {"name": "Admin: Mediators", "description": "Admin manages mediator accounts"},
    {"name": "Admin: Coupons", "description": "Admin creates batches, generates codes and assigns them to mediators"},
    {"name": "Mediator", "description": "Mediator's coupons: dispatch scratch cards, confirm delivery, customers"},
    {"name": "Customer: Profile", "description": "The customer's matrimony profile: fill in, photos, Terms, submit"},
    {"name": "Admin: Profiles", "description": "Direct Upload, search, edit, approve or reject profiles"},
    {"name": "Customer: Scratch cards", "description": "Customer claims a delivered scratch card with its code"},
    {"name": "Mediator: Wallet", "description": "Mediator's wallet balance and statement"},
    {"name": "Admin: Wallets", "description": "Admin sees every mediator's wallet"},
    {"name": "Notifications", "description": "Push registration and the in-app notification list (every role)"},
    {"name": "Website leads", "description": "Forms on the landing website (notify me, call back, OTP)"},
    {"name": "Admin: Website leads", "description": "Admin follows up the website leads"},
    {"name": "Admin: Reports", "description": "Dashboard numbers and CSV (Excel) downloads"},
    {"name": "Payments: Razorpay webhook", "description": "Called by Razorpay's servers, not by the app"},
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once when the server starts (and again after each auto-restart).
    base = f"http://localhost:{settings.PORT}"
    log.success("STARTUP", "Server is running. Waiting for requests...")
    log.plain()
    log.plain(f"  {bold('API')}          {cyan(base + '/api/v1')}")
    log.plain(f"  {bold('API docs')}     {cyan(base + '/docs')}   {gray('<- open in your browser, try every endpoint')}")
    log.plain(f"  {bold('Health')}       {cyan(base + '/health')}")
    log.plain()
    log.plain(gray("  How to read the log below. Each request prints a small block:"))
    log.plain(gray("    line 1  what was asked, in words:  ") + green("✔ OK") + gray(" worked, ")
              + yellow("! REFUSED") + gray(" the caller did something wrong, ") + red("✖ FAILED") + gray(" bug in our code"))
    log.plain(gray("    line 2  the address, the result code, how long it took, and who asked"))
    log.plain(gray("    Why/Fix lines appear only when something was refused or failed"))
    log.plain(gray("  Press Ctrl+C to stop."))
    log.plain()
    yield
    log.info("SHUTDOWN", "Stopping: closing the database connection...")
    engine.dispose()
    log.success("SHUTDOWN", "Stopped cleanly. Bye!")


app = FastAPI(
    title="Haldi Matrimony API",
    version="0.2.0",
    description=DESCRIPTION,
    openapi_tags=TAGS,
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True},  # keeps your token after a page refresh
    redoc_url=None,
)

register_error_handlers(app)

# Only affects browsers (the admin dashboard). Mobile apps aren't limited by CORS.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

_QUIET_PATHS = ("/docs", "/openapi.json", "/favicon.ico")


@app.middleware("http")
async def log_and_secure(request: Request, call_next):
    """Prints one line for every request when it finishes, and adds security headers.

        17:42:05  → 201 POST /api/v1/admin/batches  41 ms  [ADMIN #1]
        17:42:09  → 409 POST /api/v1/mediator/coupons/7/share  12 ms  [MEDIATOR #3]  This coupon was already ...
    """
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        _log_request(request, 500, start)
        raise
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith(_QUIET_PATHS):
        _log_request(request, response.status_code, start)
    return response


# What each status code means, in words.
_STATUS_WORDS = {
    200: "OK", 201: "Created", 204: "Done", 307: "Redirected",
    400: "Bad input", 401: "Login needed or failed", 403: "Not allowed", 404: "Not found",
    405: "Wrong method", 409: "Conflict", 429: "Too many tries", 500: "Server error",
}


def _log_request(request: Request, status: int, start: float) -> None:
    """Prints a small block for every request, for example:

        23:23:21  ✖ REFUSED   Create a mediator account
                     POST /api/v1/admin/mediators  →  403 Not allowed  ·  2 ms  ·  by CUSTOMER #18
                     Why:  You don't have access to this
                     Fix:  Only ADMIN can do this, but you are logged in as CUSTOMER #18. ...
    """
    ms = (time.perf_counter() - start) * 1000
    user = getattr(request.state, "user", None)
    who = f"{user.role} #{user.id}" if user else "guest (not logged in)"
    reason = getattr(request.state, "error_message", None)
    hint = getattr(request.state, "log_hint", None)
    url = request.url.path + (f"?{request.url.query}" if request.url.query else "")

    # The route's summary is the plain-English name shown in /docs ("Create a coupon batch").
    route = request.scope.get("route")
    action = getattr(route, "summary", None) or getattr(route, "name", None) or "Unknown address"

    if status >= 500:
        icon, label, color = red("✖"), "FAILED", red
    elif status >= 400:
        icon, label, color = yellow("!"), "REFUSED", yellow
    else:
        icon, label, color = green("✔"), "OK", green

    pad = " " * 13
    words = _STATUS_WORDS.get(status, "")
    log.request(f"{icon} {bold(color(label.ljust(9)))} {bold(action)}")
    log.plain(f"{pad}{gray(f'{request.method} {url}')}  →  {color(f'{status} {words}')}"
              f"  {gray(f'·  {ms:.0f} ms  ·  by {who}')}")
    if reason:
        log.plain(f"{pad}{yellow('Why:')}  {reason}")
    if hint:
        log.plain(f"{pad}{cyan('Fix:')}  {hint}")


# ------------------------------------------------------------ Small helper routes
@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/docs/", include_in_schema=False)
def docs_with_slash():
    # Serve the docs page directly at /docs/ too. A redirect to /docs loops forever in
    # browsers (like VS Code's built-in one) that add the trailing slash back.
    return get_swagger_ui_html(openapi_url=app.openapi_url, title=f"{app.title} - docs",
                               swagger_ui_parameters=app.swagger_ui_parameters)


@app.get("/api/v1/docs", include_in_schema=False)
def docs_redirect():
    return RedirectResponse("/docs")  # common mistake, send them to the right place


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)  # browsers ask for a tab icon; we have none


@app.get("/health", tags=["Health"], summary="Health check: is the server and database alive?")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    from datetime import datetime, timezone
    return {"status": "ok", "time": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}


# ------------------------------------------------------------ API v1
# All app routes live under /api/v1. When a breaking change is needed later,
# add /api/v2 so old app versions on people's phones keep working.
v1 = APIRouter(prefix="/api/v1")


@v1.get("", include_in_schema=False, summary="Welcome message at the API base address")
@v1.get("/", include_in_schema=False, summary="Welcome message at the API base address")
def api_info():
    return {
        "name": "Haldi Matrimony API",
        "version": "v1",
        "message": "This is the base address. Every endpoint starts here, e.g. POST /api/v1/auth/login. "
                   "Open /docs to see and try them all.",
        "docs": "/docs",
    }


v1.include_router(auth_router)
v1.include_router(users_router)
v1.include_router(admin_users_router)
v1.include_router(admin_coupons_router)
v1.include_router(mediator_router)
v1.include_router(customer_coupons_router)
v1.include_router(customer_profile_router)
v1.include_router(profile_photo_router)
v1.include_router(admin_profiles_router)
v1.include_router(mediator_wallet_router)
v1.include_router(mediator_topups_router)
v1.include_router(payments_webhook_router)
v1.include_router(admin_payments_router)
v1.include_router(notifications_router)
v1.include_router(leads_router)
v1.include_router(admin_leads_router)
v1.include_router(reports_router)
v1.include_router(admin_wallet_router)
app.include_router(v1)
