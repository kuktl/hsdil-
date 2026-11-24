"""Shared helpers: coupon codes, pagination, database error checks."""

import secrets
from dataclasses import dataclass

from fastapi import Query
from sqlalchemy.exc import IntegrityError

# No 0/O or 1/I/L, so codes can be read and typed without confusion (31^8 ≈ 8.5e11 codes).
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_coupon_code() -> str:
    return "HM-" + "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))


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
    return Page(page=page, limit=limit)


def is_duplicate_error(err: Exception) -> bool:
    """True for a PostgreSQL unique violation (SQLSTATE 23505)."""
    if not isinstance(err, IntegrityError):
        return False
    orig = getattr(err, "orig", None)
    details = orig.args[0] if orig is not None and orig.args and isinstance(orig.args[0], dict) else {}
    return details.get("C") == "23505"
