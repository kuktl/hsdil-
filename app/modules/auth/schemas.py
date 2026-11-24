"""Rules for what the app is allowed to send to /auth, and the shape of the answers."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from app.modules.common import CamelModel, Email, Name, Password, Phone


# ----------------------------------------------------------------- OTP (Customers, Mediators)
class OtpSendIn(CamelModel):
    phone: Phone

    model_config = {"json_schema_extra": {"example": {"phone": "9876543210"}}}


class OtpSendOut(CamelModel):
    sent: bool
    expires_in_seconds: int          # the code works for this long
    resend_after_seconds: int        # show "Resend in 00:30" for this long
    dev_code: str | None = None      # DEVELOPMENT ONLY: the code itself, so testing needs no SMS


def _six_digits(v: str) -> str:
    v = v.strip()
    if not re.fullmatch(r"\d{6}", v):
        raise ValueError("Enter the 6-digit code")
    return v


class OtpVerifyIn(CamelModel):
    phone: Phone
    code: Annotated[str, AfterValidator(_six_digits)] = Field(description="The 6-digit code")

    @model_validator(mode="before")
    @classmethod
    def _accept_otp_name(cls, data):
        """The landing website sends the code as "otp"; the app sends "code". Both work."""
        if isinstance(data, dict) and "code" not in data and "otp" in data:
            data = {**data, "code": data["otp"]}
        return data

    model_config = {"json_schema_extra": {"example": {"phone": "9876543210", "code": "123456"}}}


class CompleteSignupIn(CamelModel):
    signup_token: str = Field(min_length=20, max_length=1000)
    # Admins can't sign up themselves; only Customers and Mediators can.
    role: Literal["CUSTOMER", "MEDIATOR"]
    name: Name
    email: Email | None = None

    model_config = {"json_schema_extra": {"example": {
        "signupToken": "paste-the-signupToken-from-verify-here", "role": "CUSTOMER", "name": "Priya Sharma"}}}


# ----------------------------------------------------------------- Password (Admins only)
class LoginIn(CamelModel):
    phone: Phone
    password: str = Field(min_length=1, max_length=72)

    model_config = {"json_schema_extra": {"example": {"phone": "9000000000", "password": "your-admin-password"}}}


class RefreshIn(CamelModel):
    refresh_token: str = Field(min_length=20, max_length=200)

    model_config = {"json_schema_extra": {"example": {"refreshToken": "paste-the-refreshToken-from-login-here"}}}


class ChangePasswordIn(CamelModel):
    current_password: str = Field(min_length=1, max_length=72)
    new_password: Password  # same rules as sign-up: 8 to 72 characters

    model_config = {"json_schema_extra": {"example": {
        "currentPassword": "your-current-password", "newPassword": "MyNewPassword2026"}}}


# ----------------------------------------------------------------- Responses
class PublicUser(CamelModel):
    """The shape of a user we send back to the app. Never includes the password hash."""

    id: int
    role: str
    name: str
    phone: str
    email: str | None
    status: str
    created_at: datetime


class TokensOut(CamelModel):
    access_token: str
    refresh_token: str
    refresh_token_expires_at: datetime


class SessionOut(TokensOut):
    user: PublicUser


class OtpVerifyOut(CamelModel):
    """Two possible answers:
    isNewUser = false -> logged in: user + tokens (same as SessionOut)
    isNewUser = true  -> new number: signupToken, then call /auth/otp/complete-signup"""

    is_new_user: bool
    user: PublicUser | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    refresh_token_expires_at: datetime | None = None
    signup_token: str | None = None
    signup_token_expires_in_seconds: int | None = None
