import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.errors import register_error_handlers, server_error
from app.logger import bold, cyan, gray, green, log, red, yellow
from app.modules.auth.routes import router as auth_router
from app.modules.business.routes import router as business_router
from app.modules.coupons.routes import admin_router as admin_coupons_router
from app.modules.coupons.routes import customer_router as customer_coupons_router
from app.modules.coupons.routes import mediator_router as mediator_coupons_router
from app.modules.leads.routes import admin_router as admin_leads_router
from app.modules.leads.routes import router as leads_router
from app.modules.matching.routes import router as matching_router
from app.modules.membership.routes import router as membership_router
from app.modules.notifications.routes import router as notifications_router
from app.modules.partners.routes import admin_router as admin_partners_router
from app.modules.partners.routes import batch_admin_router, payout_admin_router
from app.modules.partners.routes import router as partner_router
from app.modules.payments.checkout_page import router as checkout_page_router
from app.modules.payments.routes import admin_router as admin_payments_router
from app.modules.payments.routes import mediator_router as mediator_topups_router
from app.modules.payments.routes import payer_router
from app.modules.payments.routes import webhook_router as payments_webhook_router
from app.modules.profiles.routes import admin_router as admin_profiles_router
from app.modules.profiles.routes import customer_router as customer_profile_router
from app.modules.profiles.routes import photo_router as profile_photo_router
from app.modules.reports.routes import router as reports_router
from app.modules.users.routes import admin_router as admin_users_router
from app.modules.users.routes import admins_router
from app.modules.users.routes import router as users_router
from app.modules.wallet.routes import admin_router as admin_wallet_router
from app.modules.wallet.routes import mediator_router as mediator_wallet_router
from app.modules.web.routes import router as web_router

DESCRIPTION = """
Backend for the Haldi Matrimony mobile app (customers and mediators) and admin dashboard.

Authenticate with `Authorization: Bearer <accessToken>`. Money values are strings with two
decimals (`"500.00"`); timestamps are UTC ISO 8601. Errors have the shape
`{"error": {"code", "message", "details"}}`, where `message` is safe to show to users.
"""

TAGS = [
    {"name": "Auth", "description": "OTP and admin login, sessions"},
    {"name": "Account", "description": "The current user"},
    {"name": "Customer: Profile", "description": "The customer's matrimony profile"},
    {"name": "Customer: Membership", "description": "Plans, coupon at checkout, my membership"},
    {"name": "Customer: Matches", "description": "Matches, search, profiles, interests, shortlist"},
    {"name": "Customer: Scratch cards", "description": "Claiming delivered scratch cards (old card model)"},
    {"name": "Mediator", "description": "Cards in hand, dispatch, delivery, customers"},
    {"name": "Mediator: Wallet", "description": "Wallet, withdrawals and online top-ups"},
    {"name": "Mediator: Partner", "description": "ID check, printed coupons, selling, earnings, payouts"},
    {"name": "Payments", "description": "Confirming any payment (membership, top-ups)"},
    {"name": "Notifications", "description": "In-app notifications and push devices"},
    {"name": "Website leads", "description": "Landing website forms"},
    {"name": "Admin: Mediators", "description": "Mediator accounts"},
    {"name": "Admin: Profiles", "description": "Profiles: hide, restore and direct upload"},
    {"name": "Admin: Coupons", "description": "Printed coupon batches for mediators (and old scratch cards)"},
    {"name": "Admin: Wallets", "description": "Company wallet, mediator wallets, payments"},
    {"name": "Admin: Website leads", "description": "Lead follow-up"},
    {"name": "Admin: Business", "description": "Memberships, plans, coupons, mediator figures"},
    {"name": "Admin: Reports", "description": "Old scratch-card figures and CSV exports"},
    {"name": "Payments: Razorpay webhook", "description": "Called by Razorpay"},
]

_STATUS_TEXT = {
    200: "OK", 201: "Created", 204: "No Content", 307: "Redirect", 400: "Bad Request", 401: "Unauthorized",
    403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed", 409: "Conflict", 429: "Too Many Requests",
    500: "Server Error",
}  # fmt: skip
_UNLOGGED_PATHS = ("/docs", "/openapi.json", "/favicon.ico")


@asynccontextmanager
async def lifespan(app: FastAPI):
    base = f"http://localhost:{settings.PORT}"
    log.success("STARTUP", "Server is running")
    log.plain(f"\n  {bold('API')}       {cyan(base + '/api/v1')}")
    log.plain(f"  {bold('Docs')}      {cyan(base + '/docs')}")
    log.plain(f"  {bold('Health')}    {cyan(base + '/health')}\n")
    yield
    engine.dispose()
    log.success("SHUTDOWN", "Stopped")


app = FastAPI(
    title="Haldi Matrimony API",
    version="1.0.0",
    description=DESCRIPTION,
    openapi_tags=TAGS,
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True},
    redoc_url=None,
)
register_error_handlers(app)


@app.middleware("http")
async def log_and_secure(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:  # e.g. the database briefly unreachable
        response = server_error(request, exc)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.method != "OPTIONS" and not request.url.path.startswith(_UNLOGGED_PATHS):  # skip CORS preflights
        _log_request(request, response.status_code, start)
    return response


# Added last, so it wraps everything above: every answer, errors included, carries CORS headers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # In development any local port works (Expo moves to 8082, 8083... when 8081 is busy).
    allow_origin_regex=None if settings.is_production else r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)


def _log_request(request: Request, status: int, start: float) -> None:
    ms = (time.perf_counter() - start) * 1000
    user = getattr(request.state, "user", None)
    caller = f"{user.role} #{user.id}" if user else "guest"
    route = request.scope.get("route")
    action = getattr(route, "summary", None) or getattr(route, "name", None) or "Unknown route"
    url = request.url.path + (f"?{request.url.query}" if request.url.query else "")

    if status >= 500:
        icon, label, color = red("✖"), "FAILED", red
    elif status >= 400:
        icon, label, color = yellow("!"), "REFUSED", yellow
    else:
        icon, label, color = green("✔"), "OK", green

    pad = " " * 13
    log.request(f"{icon} {bold(color(label.ljust(9)))} {bold(action)}")
    log.plain(
        f"{pad}{gray(f'{request.method} {url}')}  →  {color(f'{status} {_STATUS_TEXT.get(status, "")}')}"
        f"  {gray(f'·  {ms:.0f} ms  ·  {caller}')}"
    )
    if reason := getattr(request.state, "error_message", None):
        log.plain(f"{pad}{yellow('Why:')}  {reason}")
    if hint := getattr(request.state, "log_hint", None):
        log.plain(f"{pad}{cyan('Fix:')}  {hint}")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/docs/", include_in_schema=False)
def docs_trailing_slash():
    # Served directly: some embedded browsers re-add the slash and loop on a redirect.
    return get_swagger_ui_html(
        openapi_url=app.openapi_url, title=f"{app.title} - docs", swagger_ui_parameters=app.swagger_ui_parameters
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/health", tags=["Health"], summary="Liveness and database check")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "environment": settings.ENVIRONMENT,
        "time": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


v1 = APIRouter(prefix="/api/v1")
for router in (
    auth_router,
    users_router,
    customer_profile_router,
    profile_photo_router,
    membership_router,
    matching_router,
    partner_router,
    payer_router,
    checkout_page_router,
    customer_coupons_router,
    mediator_coupons_router,
    mediator_wallet_router,
    mediator_topups_router,
    notifications_router,
    leads_router,
    admin_users_router,
    admins_router,
    admin_profiles_router,
    admin_coupons_router,
    admin_wallet_router,
    admin_payments_router,
    admin_partners_router,
    batch_admin_router,
    business_router,
    payout_admin_router,
    admin_leads_router,
    reports_router,
    payments_webhook_router,
):
    v1.include_router(router)
app.include_router(v1)
app.include_router(web_router)  # privacy, terms, account deletion and membership pages
