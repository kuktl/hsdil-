"""Passwords and login tokens.

- Passwords are never stored. We store a bcrypt "hash": a scrambled version that
  can be checked but not turned back into the password.
- Access token (JWT): short-lived (15 min) "ID card" the app sends with every request.
- Refresh token: long-lived (30 days) random string, used once to get new tokens.
  Only its SHA-256 hash is stored in the database.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def check_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


# A pre-computed hash used when the phone number doesn't exist, so a wrong phone
# takes the same time as a wrong password. This stops attackers from discovering
# which phone numbers are registered by timing the response.
DUMMY_HASH = hash_password("not-a-real-password")


def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "typ": "access",
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_MINUTES),
    }
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_access_token(token: str) -> tuple[int, str]:
    """Returns (user_id, role). Raises jwt.PyJWTError if expired, tampered with, or not
    an access token (e.g. someone sends a sign-up token instead)."""
    data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    if data.get("typ", "access") != "access" or "sub" not in data or "role" not in data:
        raise jwt.InvalidTokenError("not an access token")
    return int(data["sub"]), data["role"]


# ---------------------------------------------------------------- OTP sign-up
SIGNUP_TOKEN_MINUTES = 10


def create_signup_token(phone: str) -> str:
    """Proof that this phone number was just verified by OTP. Lets a new person finish
    signing up (name, role) within 10 minutes. It can't be used to call anything else."""
    now = datetime.now(timezone.utc)
    payload = {"typ": "signup", "phone": phone, "iat": now, "exp": now + timedelta(minutes=SIGNUP_TOKEN_MINUTES)}
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_signup_token(token: str) -> str:
    """Returns the verified phone number. Raises jwt.PyJWTError if expired, tampered with,
    or not a sign-up token."""
    data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    if data.get("typ") != "signup" or "phone" not in data:
        raise jwt.InvalidTokenError("not a sign-up token")
    return data["phone"]


def hash_otp(phone: str, code: str) -> str:
    """OTP codes are stored only as a keyed hash, so a database leak doesn't reveal them."""
    return hmac.new(settings.JWT_ACCESS_SECRET.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def otp_matches(phone: str, code: str, code_hash: str) -> bool:
    return hmac.compare_digest(hash_otp(phone, code), code_hash)


def new_refresh_token() -> str:
    return secrets.token_hex(32)  # 64 random characters


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
