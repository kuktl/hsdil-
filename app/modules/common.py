"""Base schema and reusable field types. Validation messages are shown to end users."""

import re
from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """snake_case in Python, camelCase in JSON."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


def _phone(v: str) -> str:
    """Normalise an Indian mobile number ("+91 98765-43210", "09876543210", ...) to 10 digits."""
    digits = re.sub(r"[\s\-()]", "", str(v))
    for prefix in ("+91", "0091", "91", "0"):
        if digits.startswith(prefix) and len(digits) == len(prefix) + 10:
            digits = digits[len(prefix) :]
            break
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError("Enter a valid 10-digit mobile number")
    return digits


def _password(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(v) > 72:  # bcrypt limit
        raise ValueError("Password must be at most 72 characters")
    return v


def _name(v: str) -> str:
    v = v.strip()
    if len(v) < 2:
        raise ValueError("Name is too short")
    if len(v) > 100:
        raise ValueError("Name is too long")
    return v


def _email(v: str) -> str:
    v = v.strip().lower()
    try:
        validate_email(v, check_deliverability=False)
    except EmailNotValidError:
        raise ValueError("Enter a valid email") from None
    if len(v) > 150:
        raise ValueError("Email is too long")
    return v


Phone = Annotated[str, AfterValidator(_phone)]
Password = Annotated[str, AfterValidator(_password)]
Name = Annotated[str, AfterValidator(_name)]
Email = Annotated[str, AfterValidator(_email)]
