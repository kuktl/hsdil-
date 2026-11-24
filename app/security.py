"""Password hashing, JWTs, refresh tokens and OTP hashing."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt

from app.config import settings

SIGNUP_TOKEN_MINUTES = 10


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def check_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


# Checked against when the account doesn't exist, so response time doesn't reveal
# which phone numbers are registered.
DUMMY_HASH = hash_password("not-a-real-password")


def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "typ": "access",
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_MINUTES),
    }
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_access_token(token: str) -> tuple[int, str]:
    """Return (user_id, role); raise jwt.PyJWTError for invalid, expired or non-access tokens."""
    data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    if data.get("typ", "access") != "access" or "sub" not in data or "role" not in data:
        raise jwt.InvalidTokenError("not an access token")
    return int(data["sub"]), data["role"]


def create_signup_token(phone: str) -> str:
    """Short-lived proof that `phone` was verified by OTP, used to complete sign-up."""
    now = datetime.now(UTC)
    payload = {"typ": "signup", "phone": phone, "iat": now, "exp": now + timedelta(minutes=SIGNUP_TOKEN_MINUTES)}
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_signup_token(token: str) -> str:
    """Return the verified phone number; raise jwt.PyJWTError for anything else."""
    data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    if data.get("typ") != "signup" or "phone" not in data:
        raise jwt.InvalidTokenError("not a sign-up token")
    return data["phone"]


def hash_otp(phone: str, code: str) -> str:
    return hmac.new(settings.JWT_ACCESS_SECRET.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def otp_matches(phone: str, code: str, code_hash: str) -> bool:
    return hmac.compare_digest(hash_otp(phone, code), code_hash)


def new_refresh_token() -> str:
    return secrets.token_hex(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
