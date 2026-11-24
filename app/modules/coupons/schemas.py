import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field, model_validator

from app.modules.common import CamelModel, Name, Phone


def _money(v: object) -> Decimal:
    """Accept a number or numeric string; return an exact two-decimal Decimal."""
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        raise ValueError("Enter an amount") from None
    if not d.is_finite() or d <= 0:
        raise ValueError("Must be more than 0")
    if d > 10_000_000:
        raise ValueError("Amount is too large")
    return d.quantize(Decimal("0.01"))


def _discount(v: int) -> int:
    if not 20 <= v <= 30:
        raise ValueError("Discount must be 20% to 30%")
    return v


def _future(v: datetime) -> datetime:
    if v.tzinfo is None:
        v = v.replace(tzinfo=UTC)
    if v <= datetime.now(UTC):
        raise ValueError("Expiry must be in the future")
    return v


def _batch_name(v: str) -> str:
    v = v.strip()
    if not 2 <= len(v) <= 100:
        raise ValueError("Name must be 2 to 100 characters")
    return v


def _count(v: int) -> int:
    if v < 1:
        raise ValueError("Must be at least 1")
    if v > 5000:
        raise ValueError("At most 5000 coupons per request")
    return v


Money = Annotated[Decimal, BeforeValidator(_money)]
Count = Annotated[int, AfterValidator(_count)]


class CreateBatchIn(CamelModel):
    name: Annotated[str, AfterValidator(_batch_name)]
    value: Money  # moved from the mediator wallet to the company wallet on claim
    price: Money
    discount_pct: Annotated[int, AfterValidator(_discount)]
    expires_at: Annotated[datetime, AfterValidator(_future)]

    model_config = {
        "json_schema_extra": {
            "example": {
                "name": "Diwali Offer",
                "value": 500,
                "price": 450,
                "discountPct": 25,
                "expiresAt": "2026-12-31T18:29:59Z",
            }
        }
    }


class GenerateIn(CamelModel):
    count: Count

    model_config = {"json_schema_extra": {"example": {"count": 50}}}


class AssignIn(CamelModel):
    """Assign either an exact card range (fromCard..toCard) or the next `count` unassigned cards."""

    mediator_id: int
    from_card: str | None = Field(None, description="First card number of the pack, e.g. B12-00001")
    to_card: str | None = Field(None, description="Last card number of the pack, e.g. B12-00050")
    count: Count | None = None

    @model_validator(mode="after")
    def _one_way(self):
        has_range = self.from_card is not None or self.to_card is not None
        if has_range and (self.from_card is None or self.to_card is None):
            raise ValueError("Send both fromCard and toCard")
        if has_range == (self.count is not None):
            raise ValueError("Send either fromCard + toCard (the exact pack) or count, not both")
        return self

    model_config = {"json_schema_extra": {"example": {"mediatorId": 2, "fromCard": "B12-00001", "toCard": "B12-00050"}}}


def _address(v: str) -> str:
    v = " ".join(v.split())
    if not 10 <= len(v) <= 300:
        raise ValueError("Enter the full delivery address (10 to 300 characters)")
    return v


def _coupon_code(v: str) -> str:
    """Normalise a typed code (any case, spaces, optional "HM-" prefix) to HM-XXXXXXXX."""
    v = re.sub(r"[\s-]", "", v.upper())
    v = v[2:] if v.startswith("HM") and len(v) == 10 else v
    if not re.fullmatch(r"[A-Z0-9]{8}", v):
        raise ValueError("Enter the 8-character code from your scratch card")
    return "HM-" + v


class DispatchIn(CamelModel):
    customer_name: Name
    customer_phone: Phone
    address: Annotated[str, AfterValidator(_address)]

    model_config = {
        "json_schema_extra": {
            "example": {
                "customerName": "Anita Rao",
                "customerPhone": "9876543210",
                "address": "12-3-45, Gandhi Nagar, Vijayawada, Andhra Pradesh 520003",
            }
        }
    }


class ClaimIn(CamelModel):
    code: Annotated[str, AfterValidator(_coupon_code)]

    model_config = {"json_schema_extra": {"example": {"code": "HM-7KQ2XW9P"}}}


class Counts(CamelModel):
    total: int
    created: int
    assigned: int
    dispatched: int
    delivered: int
    claimed: int


class BatchOut(CamelModel):
    id: int
    name: str
    value: Decimal
    price: Decimal
    discount_pct: int
    expires_at: datetime
    created_by_id: int
    created_at: datetime
    expired: bool
    counts: Counts
    card_numbers: str | None  # e.g. "B12-00001 to B12-00500"
    export_count: int
    last_exported_at: datetime | None
    printed_at: datetime | None


class BatchResponse(CamelModel):
    batch: BatchOut


class BatchList(CamelModel):
    data: list[BatchOut]
    page: int
    limit: int
    total: int


class GenerateOut(CamelModel):
    generated: int
    batch: BatchOut


class AssignOut(CamelModel):
    assigned: int
    first_card: str
    last_card: str
    batch: BatchOut


class CouponOut(CamelModel):
    id: int
    card_no: str
    code: str | None  # null for mediators
    status: str
    batch_id: int
    batch_name: str
    value: Decimal
    discount_pct: int
    expires_at: datetime
    mediator_id: int | None
    customer_id: int | None
    delivery_name: str | None
    delivery_phone: str | None
    delivery_address: str | None
    assigned_at: datetime | None
    dispatched_at: datetime | None
    delivered_at: datetime | None
    claimed_at: datetime | None
    created_at: datetime
    expired: bool  # never true once claimed
    mediator_name: str | None = None  # admin list only


class CouponList(CamelModel):
    data: list[CouponOut]
    page: int
    limit: int
    total: int


class Summary(CamelModel):
    available: int
    dispatched: int
    delivered: int
    claimed: int
    expired: int


class SummaryOut(CamelModel):
    summary: Summary


class DispatchOut(CamelModel):
    coupon: CouponOut
    customer_message: str  # text the mediator can forward to the customer


class CouponResponse(CamelModel):
    coupon: CouponOut


class CustomerRow(CamelModel):
    phone: str | None
    name: str | None
    coupons_sent: int
    coupons_delivered: int
    coupons_claimed: int
    last_dispatched_at: datetime | None


class ClaimedCoupon(CamelModel):
    id: int
    card_no: str
    code: str
    batch_name: str
    discount_pct: int
    claimed_at: datetime


class ClaimOut(CamelModel):
    coupon: ClaimedCoupon
    message: str


class ClaimedList(CamelModel):
    data: list[ClaimedCoupon]
    page: int
    limit: int
    total: int


class CustomerList(CamelModel):
    data: list[CustomerRow]
    page: int
    limit: int
    total: int
