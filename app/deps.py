"""Authentication and role-check dependencies."""

from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.errors import forbidden, unauthorized
from app.security import read_access_token

_bearer = HTTPBearer(auto_error=False, description="The accessToken returned by login")


@dataclass
class CurrentUser:
    id: int
    role: str


def require_auth(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    # request.state.log_hint / .user are read by the request logger in app.main.
    if creds is None or creds.scheme.lower() != "bearer":
        request.state.log_hint = "Send the accessToken in the Authorization header (Bearer)."
        raise unauthorized("Missing access token")
    try:
        user_id, role = read_access_token(creds.credentials)
    except jwt.PyJWTError:
        request.state.log_hint = "The access token is expired or invalid; refresh it or log in again."
        raise unauthorized("Access token expired or invalid") from None
    user = CurrentUser(id=user_id, role=role)
    request.state.user = user
    return user


def require_role(*roles: str):
    def checker(request: Request, user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.role not in roles:
            request.state.log_hint = f"Requires {' or '.join(roles)}; caller is {user.role} #{user.id}."
            raise forbidden()
        return user

    return checker
