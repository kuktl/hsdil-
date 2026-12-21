from datetime import datetime
from decimal import Decimal
from typing import Literal

from app.modules.auth.schemas import PublicUser
from app.modules.common import CamelModel, Email, Name, Password, Phone


class WalletOut(CamelModel):
    balance: Decimal


class ProfileOut(CamelModel):
    id: int
    profile_code: str
    status: str
    name: str
    is_complete: bool


class MembershipBadge(CamelModel):
    plan_code: str
    plan_name: str
    ends_at: datetime


class PartnerBadge(CamelModel):
    kyc_status: str
    partner_code: str


class MeOut(CamelModel):
    user: PublicUser
    wallet: WalletOut | None = None
    profile: ProfileOut | None = None
    membership: MembershipBadge | None = None
    partner: PartnerBadge | None = None


class CreateMediatorIn(CamelModel):
    name: Name
    phone: Phone
    email: Email | None = None

    model_config = {"json_schema_extra": {"example": {"name": "Ravi Kumar", "phone": "9812345678"}}}


class CreateAdminIn(CamelModel):
    name: Name
    phone: Phone
    email: Email | None = None
    password: Password

    model_config = {
        "json_schema_extra": {
            "example": {"name": "Priya (office)", "phone": "9876500000", "password": "FirstPassword2026"}
        }
    }


class AdminList(CamelModel):
    data: list[PublicUser]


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


class ResetPasswordIn(CamelModel):
    password: Password

    model_config = {"json_schema_extra": {"example": {"password": "Temporary2026"}}}


class StatusIn(CamelModel):
    status: Literal["ACTIVE", "BLOCKED"]

    model_config = {"json_schema_extra": {"example": {"status": "BLOCKED"}}}
