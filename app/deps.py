"""Security guards that run before route code ("dependencies" in FastAPI).

Use in a route like:
    @router.get("/batches")
    def list_batches(user: CurrentUser = Depends(require_role("ADMIN"))): ...
"""

from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.errors import forbidden, unauthorized
from app.security import read_access_token

# auto_error=False lets us return our own error shape. This also adds the
# green "Authorize" button to the /docs page.
_bearer = HTTPBearer(auto_error=False, description="Paste the accessToken from /auth/login")


@dataclass
class CurrentUser:
    id: int
    role: str


def require_auth(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    """Checks the "Authorization: Bearer <token>" header the app sends with each request."""
    # request.state.log_hint is only for the terminal: it tells the developer how to fix it.
    if creds is None or creds.scheme.lower() != "bearer":
        request.state.log_hint = ("No login token was sent. In /docs: log in, copy the accessToken, "
                                  "click Authorize and paste it.")
        raise unauthorized("Missing access token")
    try:
        user_id, role = read_access_token(creds.credentials)
    except jwt.PyJWTError:
        # Expired or tampered token. The app should call /auth/refresh and retry.
        request.state.log_hint = ("The login token has expired (they last 15 minutes) or is wrong. "
                                  "Log in again and paste the new accessToken in Authorize.")
        raise unauthorized("Access token expired or invalid")
    user = CurrentUser(id=user_id, role=role)
    request.state.user = user  # lets the terminal log show who made the request
    return user


def require_role(*roles: str):
    """Allows only the listed roles, e.g. require_role("ADMIN")."""

    def checker(request: Request, user: CurrentUser = Depends(require_auth)) -> CurrentUser:
        if user.role not in roles:
            request.state.log_hint = (
                f"Only {' or '.join(roles)} can do this, but you are logged in as {user.role} #{user.id}. "
                f"Log in as {roles[0]} and paste that accessToken in Authorize.")
            raise forbidden()
        return user

    return checker
