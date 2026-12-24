import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from app.modules.common import CamelModel, Email, Name, Password, Phone


class OtpSendIn(CamelModel):
    phone: Phone

    model_config = {"json_schema_extra": {"example": {"phone": "9876543210"}}}


class OtpSendOut(CamelModel):
    sent: bool
    expires_in_seconds: int
    resend_after_seconds: int
    dev_code: str | None = None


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
        if isinstance(data, dict) and "code" not in data and "otp" in data:
            data = {**data, "code": data["otp"]}
        return data

    model_config = {"json_schema_extra": {"example": {"phone": "9876543210", "code": "123456"}}}


class CompleteSignupIn(CamelModel):
    signup_token: str = Field(min_length=20, max_length=1000)
    role: Literal["CUSTOMER", "MEDIATOR"]
    name: Name
    email: Email | None = None
    referral_code: str | None = Field(None, max_length=12, description="A mediator's referral code, if any")

    model_config = {
        "json_schema_extra": {
            "example": {
                "signupToken": "paste-the-signupToken-from-verify-here",
                "role": "CUSTOMER",
                "name": "Priya Sharma",
            }
        }
    }


class LoginIn(CamelModel):
    phone: Phone
    password: str = Field(min_length=1, max_length=72)

    model_config = {"json_schema_extra": {"example": {"phone": "9000000000", "password": "your-admin-password"}}}


class RefreshIn(CamelModel):
    refresh_token: str = Field(min_length=20, max_length=200)

    model_config = {"json_schema_extra": {"example": {"refreshToken": "paste-the-refreshToken-from-login-here"}}}


class ChangePasswordIn(CamelModel):
    current_password: str = Field(min_length=1, max_length=72)
    new_password: Password

    model_config = {
        "json_schema_extra": {
            "example": {"currentPassword": "your-current-password", "newPassword": "MyNewPassword2026"}
        }
    }


class ForgotPasswordIn(CamelModel):
    phone: Phone

    model_config = {"json_schema_extra": {"example": {"phone": "9000000000"}}}


class ForgotPasswordOut(CamelModel):
    sent: bool
    expires_in_seconds: int
    resend_after_seconds: int


class ResetPasswordIn(CamelModel):
    phone: Phone
    code: Annotated[str, AfterValidator(_six_digits)] = Field(description="The 6-digit code sent by SMS")
    new_password: Password

    model_config = {
        "json_schema_extra": {"example": {"phone": "9000000000", "code": "123456", "newPassword": "MyNewPassword2026"}}
    }


class PublicUser(CamelModel):
    id: int
    role: str
    name: str
    phone: str
    email: str | None
    status: str
    must_change_password: bool = False
    created_at: datetime


class TokensOut(CamelModel):
    access_token: str
    refresh_token: str
    refresh_token_expires_at: datetime


class SessionOut(TokensOut):
    user: PublicUser


class OtpVerifyOut(CamelModel):
    is_new_user: bool
    user: PublicUser | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    refresh_token_expires_at: datetime | None = None
    signup_token: str | None = None
    signup_token_expires_in_seconds: int | None = None
