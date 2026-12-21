import time
from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.database import SessionLocal
from app.errors import forbidden, password_change_required, unauthorized
from app.models import User
from app.security import read_access_token

_bearer = HTTPBearer(auto_error=False, description="The accessToken returned by login")


@dataclass
class CurrentUser:
    id: int
    role: str
    must_change_password: bool = False


def require_auth(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    if creds is None or creds.scheme.lower() != "bearer":
        request.state.log_hint = "Send the accessToken in the Authorization header (Bearer)."
        raise unauthorized("Missing access token")
    try:
        user_id, role, must_change = read_access_token(creds.credentials)
    except jwt.PyJWTError:
        request.state.log_hint = "The access token is expired or invalid; refresh it or log in again."
        raise unauthorized("Access token expired or invalid") from None
    user = CurrentUser(id=user_id, role=role, must_change_password=must_change)
    request.state.user = user
    return user


# Admin access tokens are checked against the database, so a removed admin loses access within
# ADMIN_RECHECK_SECONDS instead of when their access token runs out. The answer is cached for
# that long so the dashboard doesn't pay a database round trip on every request.
_admin_active: dict[int, tuple[bool, float]] = {}


def forget_admin(user_id: int) -> None:
    """Re-check this admin on their next request (call after changing their status)."""
    _admin_active.pop(user_id, None)


def _admin_is_active(user_id: int) -> bool:
    cached = _admin_active.get(user_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    with SessionLocal() as db:
        u = db.get(User, user_id)
        ok = u is not None and u.role == "ADMIN" and u.status == "ACTIVE" and u.deleted_at is None
    _admin_active[user_id] = (ok, time.monotonic() + settings.ADMIN_RECHECK_SECONDS)
    return ok


def require_role(*roles: str):
    def checker(request: Request, user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.role not in roles:
            request.state.log_hint = f"Requires {' or '.join(roles)}; caller is {user.role} #{user.id}."
            raise forbidden()
        if user.role == "ADMIN":
            if not _admin_is_active(user.id):
                request.state.log_hint = f"Admin #{user.id} was removed or blocked."
                raise unauthorized("This admin account no longer has access")
            if user.must_change_password:
                request.state.log_hint = f"Admin #{user.id} has a temporary password; they must choose their own."
                raise password_change_required()
        return user

    return checker
