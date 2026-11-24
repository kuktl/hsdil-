"""Small helpers used in several places."""

import secrets
from dataclasses import dataclass

from fastapi import Query
from sqlalchemy.exc import IntegrityError

# ---------------------------------------------------------------- Coupon codes
# Letters and digits that can't be confused when read aloud or typed from a
# screenshot: no 0/O, 1/I/L. 31 characters.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_coupon_code() -> str:
    """Makes a code like "HM-7KQ2XW9P".

    Uses the "secrets" module (not "random"), so codes can't be predicted.
    31^8 is about 850 billion possibilities: with rate limiting on the claim
    endpoint, guessing a valid code is not realistic.
    """
    return "HM-" + "".join(secrets.choice(_ALPHABET) for _ in range(8))


# ---------------------------------------------------------------- Pagination
@dataclass
class Page:
    page: int
    limit: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


def pagination(
    page: int = Query(1, ge=1, description="Page number, starting at 1"),
    limit: int = Query(20, ge=1, le=100, description="Items per page (max 100)"),
) -> Page:
    """Reads ?page=2&limit=20 from the URL. Use with Depends(pagination)."""
    return Page(page=page, limit=limit)


# ---------------------------------------------------------------- Database
def is_duplicate_error(err: Exception) -> bool:
    """True when the database rejected a row because a unique column already has that value.

    PostgreSQL reports this with the error code "23505" (unique_violation). The pg8000
    driver puts the details in a dict like {"C": "23505", "M": "duplicate key ..."}.
    """
    if not isinstance(err, IntegrityError):
        return False
    orig = getattr(err, "orig", None)
    details = orig.args[0] if orig is not None and orig.args and isinstance(orig.args[0], dict) else {}
    return details.get("C") == "23505"
