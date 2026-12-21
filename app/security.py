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


def create_access_token(user_id: int, role: str, must_change_password: bool = False) -> str:
    now = datetime.now(UTC)
    payload = {
        "typ": "access",
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_MINUTES),
    }
    # In the token rather than looked up, so choosing a password (which issues a new token)
    # takes effect at once on every server.
    if must_change_password:
        payload["pwd"] = 1
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_access_token(token: str) -> tuple[int, str, bool]:
    """Returns (user id, role, must change password)."""
    data = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    if data.get("typ", "access") != "access" or "sub" not in data or "role" not in data:
        raise jwt.InvalidTokenError("not an access token")
    return int(data["sub"]), data["role"], bool(data.get("pwd"))


def create_signup_token(phone: str) -> str:
    now = datetime.now(UTC)
    payload = {"typ": "signup", "phone": phone, "iat": now, "exp": now + timedelta(minutes=SIGNUP_TOKEN_MINUTES)}
    return jwt.encode(payload, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_signup_token(token: str) -> str:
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
