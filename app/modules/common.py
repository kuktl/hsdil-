"""Building blocks shared by all features: the base model and common field rules."""

import re
from typing import Annotated

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """Python code uses snake_case (discount_pct); the app sees camelCase (discountPct).

    Every request and response model inherits from this, so the JSON the mobile
    developer sees is consistent everywhere.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,   # we can still write discount_pct=25 in Python
        from_attributes=True,    # can be built straight from a database row
    )


# --------------------------------------------------------------- Field rules
# Each rule cleans the value and raises a clear message if it's wrong.
# The message is what the app shows the user, so keep it friendly.

def _phone(v: str) -> str:
    """Accepts how people and websites write Indian numbers: "98765 43210", "+919876543210",
    "91-98765-43210", "09876543210". Always stored as the plain 10 digits."""
    digits = re.sub(r"[\s\-()]", "", str(v))
    for prefix in ("+91", "0091", "91", "0"):
        if digits.startswith(prefix) and len(digits) == len(prefix) + 10:
            digits = digits[len(prefix):]
            break
    if not re.fullmatch(r"[6-9]\d{9}", digits):
        raise ValueError("Enter a valid 10-digit mobile number")
    return digits


def _password(v: str) -> str:
    if len(v) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(v) > 72:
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
        raise ValueError("Enter a valid email")
    if len(v) > 150:
        raise ValueError("Email is too long")
    return v


# Indian mobile number: 10 digits starting with 6, 7, 8 or 9
Phone = Annotated[str, AfterValidator(_phone)]
Password = Annotated[str, AfterValidator(_password)]
Name = Annotated[str, AfterValidator(_name)]
Email = Annotated[str, AfterValidator(_email)]
