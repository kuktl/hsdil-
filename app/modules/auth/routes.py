import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import CurrentUser, require_auth
from app.errors import too_many
from app.modules.auth import otp, service
from app.modules.auth.schemas import (
    ChangePasswordIn,
    CompleteSignupIn,
    ForgotPasswordIn,
    ForgotPasswordOut,
    LoginIn,
    OtpSendIn,
    OtpSendOut,
    OtpVerifyIn,
    OtpVerifyOut,
    RefreshIn,
    ResetPasswordIn,
    SessionOut,
    TokensOut,
)

router = APIRouter(prefix="/auth", tags=["Auth"])

_WINDOW_SECONDS = 15 * 60
_LIMIT = 20 if settings.is_server else 500
_attempts: dict[str, deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def auth_rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _lock:
        recent = _attempts[ip]
        while recent and recent[0] < now - _WINDOW_SECONDS:
            recent.popleft()
        if len(recent) >= _LIMIT:
            raise too_many("Too many attempts. Try again in a few minutes.")
        recent.append(now)


@router.post(
    "/otp/send",
    response_model=OtpSendOut,
    response_model_exclude_none=True,
    summary="Send a login code (customers and mediators)",
    dependencies=[Depends(auth_rate_limit)],
    responses={429: {"description": "Asked again too soon, or too many codes this hour"}},
)
def otp_send(data: OtpSendIn, db: Session = Depends(get_db)):
    return otp.send_code(db, data.phone)


@router.post(
    "/otp/verify",
    response_model=OtpVerifyOut,
    response_model_exclude_none=True,
    summary="Verify a login code",
    dependencies=[Depends(auth_rate_limit)],
    responses={
        400: {"description": "Wrong, expired or used-up code"},
        403: {"description": "Account blocked, or an admin account"},
    },
)
def otp_verify(data: OtpVerifyIn, db: Session = Depends(get_db)):
    return otp.verify_code(db, data.phone, data.code)


@router.post(
    "/otp/complete-signup",
    status_code=201,
    response_model=SessionOut,
    summary="Complete sign-up for a new number",
    dependencies=[Depends(auth_rate_limit)],
    responses={
        401: {"description": "Signup token expired"},
        409: {"description": "This number already has an account"},
    },
)
def otp_complete_signup(data: CompleteSignupIn, db: Session = Depends(get_db)):
    return otp.complete_signup(db, data.signup_token, data.role, data.name, data.email, data.referral_code)


@router.post(
    "/login",
    response_model=SessionOut,
    summary="Admin login",
    dependencies=[Depends(auth_rate_limit)],
    responses={
        401: {"description": "Wrong phone or password"},
        403: {"description": "Account blocked, or not an admin"},
    },
)
def login(data: LoginIn, db: Session = Depends(get_db)):
    return service.login(db, data)


@router.post(
    "/password/forgot",
    response_model=ForgotPasswordOut,
    summary="Admin forgot password: send a code by SMS",
    description="Same answer for every number, so it can't reveal who is an admin. The code is never returned.",
    dependencies=[Depends(auth_rate_limit)],
    responses={429: {"description": "Asked again too soon, or too many codes this hour"}},
)
def password_forgot(data: ForgotPasswordIn, db: Session = Depends(get_db)):
    return otp.send_reset_code(db, data.phone)


@router.post(
    "/password/reset",
    response_model=SessionOut,
    summary="Admin forgot password: set a new password with the SMS code (logs in)",
    dependencies=[Depends(auth_rate_limit)],
    responses={400: {"description": "Wrong, expired or used-up code, or password not allowed"}},
)
def password_reset(data: ResetPasswordIn, db: Session = Depends(get_db)):
    return otp.reset_password(db, data.phone, data.code, data.new_password)


@router.post(
    "/refresh",
    response_model=SessionOut,
    summary="Refresh tokens (also returns the user)",
    responses={401: {"description": "Session expired, already used or logged out"}},
)
def refresh(data: RefreshIn, db: Session = Depends(get_db)):
    return service.refresh(db, data.refresh_token)


@router.post(
    "/change-password",
    response_model=TokensOut,
    summary="Change password",
    dependencies=[Depends(auth_rate_limit)],
    responses={400: {"description": "Current password wrong, or new password not allowed"}},
)
def change_password(data: ChangePasswordIn, me: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    return service.change_password(db, me.id, data.current_password, data.new_password)


@router.post("/logout", status_code=204, summary="Log out")
def logout(data: RefreshIn, db: Session = Depends(get_db)):
    service.logout(db, data.refresh_token)
    return Response(status_code=204)
