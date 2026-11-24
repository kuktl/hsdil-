"""The /api/v1/auth/... URLs."""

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
    ChangePasswordIn, CompleteSignupIn, LoginIn, OtpSendIn, OtpSendOut, OtpVerifyIn, OtpVerifyOut,
    RefreshIn, SessionOut, TokensOut,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


# ------------------------------------------------------------ Rate limiting
# In production: max 20 login/register attempts per 15 minutes from one IP
# address, to slow down password guessing. Relaxed in development.
_WINDOW_SECONDS = 15 * 60
_LIMIT = 20 if settings.is_production else 500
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


# ------------------------------------------------------------ OTP login (Customers, Mediators)
@router.post("/otp/send", response_model=OtpSendOut, response_model_exclude_none=True,
             summary="Send a 6-digit login code to a phone (Customers and Mediators)",
             dependencies=[Depends(auth_rate_limit)],
             responses={429: {"description": "Asked again too soon, or too many codes this hour"}})
def otp_send(data: OtpSendIn, db: Session = Depends(get_db)):
    return otp.send_code(db, data.phone)


@router.post("/otp/verify", response_model=OtpVerifyOut, response_model_exclude_none=True,
             summary="Check the code: logs in, or starts sign-up for a new number",
             dependencies=[Depends(auth_rate_limit)],
             responses={400: {"description": "Wrong, expired or used-up code"},
                        403: {"description": "Account blocked, or an Admin (Admins use password login)"}})
def otp_verify(data: OtpVerifyIn, db: Session = Depends(get_db)):
    return otp.verify_code(db, data.phone, data.code)


@router.post("/otp/complete-signup", status_code=201, response_model=SessionOut,
             summary="New number: give name and role to finish signing up",
             dependencies=[Depends(auth_rate_limit)],
             responses={401: {"description": "Sign-up time (10 minutes) ran out"},
                        409: {"description": "This number already has an account"}})
def otp_complete_signup(data: CompleteSignupIn, db: Session = Depends(get_db)):
    return otp.complete_signup(db, data.signup_token, data.role, data.name, data.email)


# ------------------------------------------------------------ Password login (Admins only)
@router.post("/login", response_model=SessionOut, summary="Admin login with phone and password",
             dependencies=[Depends(auth_rate_limit)],
             responses={401: {"description": "Wrong phone or password"},
                        403: {"description": "Account blocked, or not an Admin (use OTP)"}})
def login(data: LoginIn, db: Session = Depends(get_db)):
    return service.login(db, data)


@router.post("/refresh", response_model=TokensOut,
             summary="Swap a refresh token for new tokens (each refresh token works once)",
             responses={401: {"description": "Session expired, already used or logged out"}})
def refresh(data: RefreshIn, db: Session = Depends(get_db)):
    return service.refresh(db, data.refresh_token)


@router.post("/change-password", response_model=TokensOut,
             summary="Admin: change my password (logs out my other phones; this one gets new tokens)",
             dependencies=[Depends(auth_rate_limit)],
             responses={400: {"description": "Current password wrong, or new password not allowed"}})
def change_password(data: ChangePasswordIn, me: CurrentUser = Depends(require_auth),
                    db: Session = Depends(get_db)):
    return service.change_password(db, me.id, data.current_password, data.new_password)


@router.post("/logout", status_code=204, summary="Log out this phone")
def logout(data: RefreshIn, db: Session = Depends(get_db)):
    service.logout(db, data.refresh_token)
    return Response(status_code=204)
