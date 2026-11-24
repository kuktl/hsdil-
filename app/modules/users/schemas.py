"""Shapes for "who am I" and Admin mediator management."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from app.modules.auth.schemas import PublicUser
from app.modules.common import CamelModel, Email, Name, Phone


class WalletOut(CamelModel):
    balance: Decimal


class ProfileOut(CamelModel):
    """Short version; the full profile is at GET /me/profile."""
    id: int
    profile_code: str
    status: str            # DRAFT, SUBMITTED, APPROVED, REJECTED or HIDDEN
    name: str
    is_complete: bool      # every required field, a photo and the Terms are done


class MeOut(CamelModel):
    user: PublicUser
    wallet: WalletOut | None = None     # only for mediators
    profile: ProfileOut | None = None   # only for customers


class CreateMediatorIn(CamelModel):
    name: Name
    phone: Phone
    email: Email | None = None
    # No password: the mediator logs in with an OTP code sent to this phone.

    model_config = {"json_schema_extra": {"example": {"name": "Ravi Kumar", "phone": "9812345678"}}}


class UserOut(CamelModel):
    user: PublicUser


class MediatorRow(CamelModel):
    id: int
    name: str
    phone: str
    email: str | None
    status: str
    created_at: datetime
    wallet_balance: Decimal | None


class MediatorList(CamelModel):
    data: list[MediatorRow]
    page: int
    limit: int
    total: int


class StatusIn(CamelModel):
    status: Literal["ACTIVE", "BLOCKED"]

    model_config = {"json_schema_extra": {"example": {"status": "BLOCKED"}}}
