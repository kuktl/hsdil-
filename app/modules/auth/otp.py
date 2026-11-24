"""OTP login for Customers and Mediators: send a code, check it, finish signing up.

The flow the app follows:
  1. POST /auth/otp/send     {phone}         -> a 6-digit code goes to the phone
  2. POST /auth/otp/verify   {phone, code}   -> existing person: logged in
                                             -> new number: isNewUser + signupToken
  3. POST /auth/otp/complete-signup {signupToken, role, name}  (new people only)

Rules:
  - A code works for 5 minutes and only once.
  - 5 wrong tries and that code stops working (a new one must be requested).
  - A new code can be requested 30 seconds after the last one (matches the app's timer),
    and at most 5 codes per number per hour.
  - Only a keyed hash of each code is stored.
"""

import math
import secrets
from datetime import timedelta

import jwt
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import bad_request, forbidden, too_many, unauthorized
from app.logger import log, mask_phone
from app.models import OtpCode, User, utcnow
from app.modules.auth.schemas import PublicUser
from app.modules.auth.service import _issue_session
from app.modules.users.service import create_user
from app.security import SIGNUP_TOKEN_MINUTES, create_signup_token, hash_otp, otp_matches, read_signup_token
from app.sms import send_login_code

CODE_MINUTES = 5
RESEND_AFTER_SECONDS = 30
MAX_SENDS_PER_HOUR = 5
MAX_WRONG_TRIES = 5


def _code_error(message: str):
    """Errors about the code are shown under the code box in the app."""
    return bad_request(message, [{"field": "code", "message": message}])


def send_code(db: Session, phone: str) -> dict:
    now = utcnow()
    latest = db.scalar(select(OtpCode).where(OtpCode.phone == phone).order_by(OtpCode.id.desc()).limit(1))
    if latest is not None and latest.closed_at is None:
        waited = (now - latest.created_at).total_seconds()
        if waited < RESEND_AFTER_SECONDS:
            wait = math.ceil(RESEND_AFTER_SECONDS - waited)
            raise too_many(f"Please wait {wait} seconds before asking for a new code")

    sent_last_hour = db.scalar(select(func.count()).select_from(OtpCode).where(
        OtpCode.phone == phone, OtpCode.created_at > now - timedelta(hours=1))) or 0
    if sent_last_hour >= MAX_SENDS_PER_HOUR:
        log.warn("OTP", f"Too many codes requested for {mask_phone(phone)} in the last hour")
        raise too_many("Too many codes requested for this number. Please try again in an hour.")

    # Only the newest code works: close any older open ones.
    db.execute(update(OtpCode).where(OtpCode.phone == phone, OtpCode.closed_at.is_(None))
               .values(closed_at=now, closed_reason="REPLACED"))
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(OtpCode(phone=phone, code_hash=hash_otp(phone, code), attempts=0,
                   expires_at=now + timedelta(minutes=CODE_MINUTES)))
    db.commit()

    send_login_code(phone, code)
    log.info("OTP", f"Login code sent to {mask_phone(phone)} (valid {CODE_MINUTES} minutes)")
    result = {"sent": True, "expires_in_seconds": CODE_MINUTES * 60, "resend_after_seconds": RESEND_AFTER_SECONDS}
    if settings.OTP_PROVIDER == "console":  # never possible in production (config.py refuses it)
        result["dev_code"] = code
    return result


def verify_code(db: Session, phone: str, code: str) -> dict:
    now = utcnow()
    # Locked, so two guesses arriving together can't both slip under the 5-try limit.
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == phone, OtpCode.closed_at.is_(None))
                    .order_by(OtpCode.id.desc()).limit(1).with_for_update())
    if otp is None:
        raise _code_error("No active code for this number. Please request a new one.")
    if otp.expires_at <= now:
        otp.closed_at, otp.closed_reason = now, "EXPIRED"
        db.commit()
        raise _code_error("This code has expired. Please request a new one.")
    if not otp_matches(phone, code, otp.code_hash):
        otp.attempts += 1
        left = MAX_WRONG_TRIES - otp.attempts
        if left <= 0:
            otp.closed_at, otp.closed_reason = now, "TOO_MANY_TRIES"
        db.commit()
        log.warn("OTP", f"Wrong code for {mask_phone(phone)} ({otp.attempts} of {MAX_WRONG_TRIES} tries used)")
        if left <= 0:
            raise _code_error("Too many wrong tries. Please request a new code.")
        raise _code_error(f"Incorrect code. {left} {'try' if left == 1 else 'tries'} left.")

    otp.closed_at, otp.closed_reason = now, "VERIFIED"
    db.commit()

    user = db.scalar(select(User).where(User.phone == phone))
    if user is None:
        log.info("OTP", f"New number verified: {mask_phone(phone)}. Waiting for sign-up details")
        return {"is_new_user": True, "signup_token": create_signup_token(phone),
                "signup_token_expires_in_seconds": SIGNUP_TOKEN_MINUTES * 60}
    if user.role == "ADMIN":
        raise forbidden("Admins log in with phone and password")
    if user.status != "ACTIVE":
        log.warn("AUTH", f"Blocked account tried to log in: {user.name} (user #{user.id})")
        raise forbidden("This account has been blocked. Contact Haldi Matrimony support.")

    log.success("AUTH", f"Login successful with OTP: {user.name} ({user.role}, user #{user.id})")
    tokens = _issue_session(db, user)
    return {"is_new_user": False, "user": PublicUser.model_validate(user), **tokens.model_dump()}


def complete_signup(db: Session, signup_token: str, role: str, name: str, email: str | None) -> dict:
    try:
        phone = read_signup_token(signup_token)
    except jwt.PyJWTError:
        raise unauthorized("Sign-up time ran out. Please verify your number again.")

    user = create_user(db, role=role, name=name, phone=phone, email=email)  # 409 if the number already has an account
    log.success("AUTH", f"New {role.lower()} signed up with OTP: {user.name} (user #{user.id}, phone {mask_phone(phone)})")
    tokens = _issue_session(db, user)
    return {"user": PublicUser.model_validate(user), **tokens.model_dump()}
