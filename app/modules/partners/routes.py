from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import AfterValidator, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.modules.common import CamelModel, Name, Phone
from app.modules.partners import service
from app.utils import Page, pagination


def _ifsc(v: str) -> str:
    v = v.strip().upper()
    if len(v) != 11 or not v[:4].isalpha() or v[4] != "0":
        raise ValueError("Enter a valid 11-character IFSC, e.g. SBIN0001234")
    return v


def _account(v: str) -> str:
    v = v.replace(" ", "")
    if not v.isdigit() or not 9 <= len(v) <= 18:
        raise ValueError("Enter the account number (9 to 18 digits)")
    return v


def _short(v: str) -> str:
    v = " ".join(v.split())
    if len(v) < 2:
        raise ValueError("Too short")
    return v


ShortText = Annotated[str, AfterValidator(_short), Field(max_length=150)]


class BankOut(CamelModel):
    holder: str | None
    bank_name: str | None
    ifsc: str | None
    account_last4: str | None
    label: str | None


class PartnerOut(CamelModel):
    user_id: int
    name: str
    phone: str
    partner_code: str
    business_name: str | None
    city: str | None
    kyc_status: Literal["NOT_SUBMITTED", "PENDING", "VERIFIED", "REJECTED"]
    kyc_note: str | None
    id_proof_type: str | None
    id_proof_number: str | None
    id_proof_has_back: bool
    kyc_submitted_at: datetime | None
    bank: BankOut
    referral_code: str
    referral_link: str
    in_stock: int
    coupons_sold: int
    families_joined: int


class PartnerList(CamelModel):
    data: list[PartnerOut]
    page: int
    limit: int
    total: int


class DetailsIn(CamelModel):
    name: Name | None = None
    business_name: ShortText | None = None
    city: ShortText | None = None


class BankIn(CamelModel):
    holder: Name
    bank_name: ShortText
    ifsc: Annotated[str, AfterValidator(_ifsc)]
    account_number: Annotated[str, AfterValidator(_account)]


class LedgerRow(CamelModel):
    id: int
    kind: str
    amount: Decimal
    title: str
    detail: str | None
    created_at: datetime


class LedgerList(CamelModel):
    data: list[LedgerRow]
    page: int
    limit: int
    total: int


class DashboardOut(CamelModel):
    name: str
    partner_code: str
    kyc_status: str
    kyc_note: str | None
    earned_this_month: Decimal
    change_percent: int | None
    withdrawable: Decimal
    next_payout_on: date
    in_stock: int
    sold_this_month: int
    redeemed: int
    recent: list[LedgerRow]


class PartnerCouponOut(CamelModel):
    id: int
    code: str
    card_no: str | None = Field(description="Number printed on the card, e.g. C12-007 (none for old pack coupons)")
    tier: str
    tier_code: str
    discount: Decimal
    bonus: Decimal
    status: Literal["AVAILABLE", "SOLD", "REDEEMED", "EXPIRED"]
    expires_at: datetime
    unit_cost: Decimal
    sold_to_name: str | None
    sold_to_phone: str | None
    sold_price: Decimal | None
    profit: Decimal | None
    shared_via: str | None
    sold_at: datetime | None
    redeemed_by_name: str | None
    redeemed_at: datetime | None
    bought_at: datetime


class CouponDetail(PartnerCouponOut):
    pack_name: str | None


class CouponCounts(CamelModel):
    all: int
    available: int
    sold: int
    redeemed: int
    expired: int


class CouponList(CamelModel):
    data: list[PartnerCouponOut]
    page: int
    limit: int
    total: int
    counts: CouponCounts


class NextCoupon(CamelModel):
    coupon: PartnerCouponOut | None


class SellIn(CamelModel):
    name: Name
    phone: Phone
    price: Decimal = Field(ge=0, decimal_places=2)
    via: Literal["WHATSAPP", "SMS", "COPY"]


class FamilyCounts(CamelModel):
    all: int
    joined: int
    pending: int


class FamilyList(CamelModel):
    data: list[PartnerCouponOut]
    page: int
    limit: int
    total: int
    counts: FamilyCounts


class MonthAmount(CamelModel):
    month: int
    amount: Decimal


class PayoutOut(CamelModel):
    id: int
    amount: Decimal
    status: Literal["REQUESTED", "PAID", "FAILED"]
    bank_label: str
    expected_on: date
    utr: str | None
    failure_reason: str | None
    created_at: datetime
    decided_at: datetime | None


class EarningsOut(CamelModel):
    year: int
    years: list[int]
    total: Decimal
    months: list[MonthAmount]
    withdrawable: Decimal
    min_payout: Decimal
    bank_label: str | None
    next_payout_on: date
    last_payout: PayoutOut | None


class PayoutList(CamelModel):
    data: list[PayoutOut]


class AdminPayout(PayoutOut):
    mediator_id: int
    mediator_name: str


class AdminPayoutList(CamelModel):
    data: list[AdminPayout]
    page: int
    limit: int
    total: int


class KycDecisionIn(CamelModel):
    decision: Literal["VERIFIED", "REJECTED"]
    note: str | None = Field(None, max_length=255)


class PayoutDecisionIn(CamelModel):
    status: Literal["PAID", "FAILED"]
    utr: str | None = Field(None, max_length=40, description="Bank reference when paid")
    reason: str | None = Field(None, max_length=255, description="Why it failed")


router = APIRouter(prefix="/partner", tags=["Mediator: Partner"])
mediator_only = require_role("MEDIATOR")


@router.get("/me", response_model=PartnerOut, summary="My partner profile, ID check and bank")
def me(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.me(db, me.id)


@router.post(
    "/registration",
    response_model=PartnerOut,
    summary="Send business details and an ID proof for verification",
    description="ID proof: Aadhaar, PAN, Voter ID or driving licence. `file` is the front (photo or PDF), "
    "`back` the back side (needed for every ID except PAN, unless the front is a PDF). Photos are "
    "checked for blur, light and the holder's photo on the front. Only the last 4 Aadhaar digits are kept.",
)
def register(
    name: Annotated[str, Form(min_length=2, max_length=100)],
    business_name: Annotated[str, Form(alias="businessName", min_length=2, max_length=150)],
    city: Annotated[str, Form(min_length=2, max_length=100)],
    id_proof_type: Annotated[
        Literal["AADHAAR", "PAN", "VOTER_ID", "DRIVING_LICENCE"], Form(alias="idProofType")
    ] = "AADHAAR",
    id_proof_number: Annotated[str | None, Form(alias="idProofNumber", max_length=30)] = None,
    file: UploadFile | None = File(None),
    back: UploadFile | None = File(None),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    front_data = file.file.read(8 * 1024 * 1024 + 1) if file is not None else None
    back_data = back.file.read(8 * 1024 * 1024 + 1) if back is not None else None
    return service.register(
        db,
        me.id,
        name.strip(),
        business_name.strip(),
        city.strip(),
        id_proof_type,
        id_proof_number,
        front_data,
        back_data,
    )


@router.patch("/me", response_model=PartnerOut, summary="Change my name, business name or city")
def update(data: DetailsIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.update_details(db, me.id, data.model_dump(exclude_unset=True, exclude_none=True))


@router.put("/bank", response_model=PartnerOut, summary="Save the bank account payouts go to")
def bank(data: BankIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.set_bank(db, me.id, data.holder, data.bank_name, data.ifsc, data.account_number)


@router.get("/dashboard", response_model=DashboardOut, summary="Home screen: earnings, stock and recent activity")
def dashboard(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.dashboard(db, me.id)


@router.get("/coupons", response_model=CouponList, summary="My coupons (the printed cards Haldi gave me)")
def coupons(
    status: Literal["AVAILABLE", "SOLD", "REDEEMED", "EXPIRED"] | None = Query(None),
    q: str | None = Query(None, max_length=50, description="Code, card number, family name or phone"),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    out = service.list_coupons(db, me.id, status, q, page.limit, page.offset)
    return {**out, "page": page.page, "limit": page.limit}


@router.get("/coupons/next", response_model=NextCoupon, summary="The next code to sell (soonest to expire)")
def next_coupon(
    tier: Literal["SILVER", "GOLD", "PLATINUM"] | None = Query(None),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    return {"coupon": service.first_available(db, me.id, tier)}


@router.get("/coupons/{id}", response_model=CouponDetail, summary="One coupon and its history")
def coupon(id: int, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.coupon_detail(db, me.id, id)


@router.post("/coupons/{id}/sell", response_model=PartnerCouponOut, summary="Mark a code as sold to a family")
def sell(id: int, data: SellIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.sell(db, me.id, id, data.name, data.phone, data.price, data.via)


@router.post(
    "/coupons/{id}/cancel-sale",
    response_model=PartnerCouponOut,
    summary="Undo a sale that wasn't used yet: the code goes back to Available",
)
def cancel_sale(id: int, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.cancel_sale(db, me.id, id)


@router.get("/families", response_model=FamilyList, summary="Families I sold codes to")
def families(
    status: Literal["JOINED", "PENDING"] | None = Query(None),
    q: str | None = Query(None, max_length=50),
    page: Page = Depends(pagination),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    out = service.families(db, me.id, status, q, page.limit, page.offset)
    return {**out, "page": page.page, "limit": page.limit}


@router.get("/earnings", response_model=EarningsOut, summary="Earnings by month and what can be withdrawn")
def earnings(
    year: int | None = Query(None, ge=2026, le=2100),
    me: CurrentUser = Depends(mediator_only),
    db: Session = Depends(get_db),
):
    return service.earnings(db, me.id, year)


@router.get("/transactions", response_model=LedgerList, summary="Sales, bonuses and payouts")
def transactions(
    page: Page = Depends(pagination), me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)
):
    return {**service.ledger(db, me.id, page.limit, page.offset), "page": page.page, "limit": page.limit}


@router.post("/payouts", status_code=201, response_model=PayoutOut, summary="Withdraw everything withdrawable")
def payout(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return service.request_payout(db, me.id)


@router.get("/payouts", response_model=PayoutList, summary="My payouts")
def payouts(me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    return {"data": service.my_payouts(db, me.id)}


admin_router = APIRouter(prefix="/admin/partners", tags=["Admin: Mediators"])
admin_only = require_role("ADMIN")


@admin_router.get("", response_model=PartnerList, summary="Mediators by ID-check status")
def kyc_queue(
    status: Literal["NOT_SUBMITTED", "PENDING", "VERIFIED", "REJECTED"] | None = Query(None),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    return {**service.kyc_queue(db, status, page.limit, page.offset), "page": page.page, "limit": page.limit}


@admin_router.get(
    "/{user_id}/id-proof",
    response_class=Response,
    summary="The ID proof a mediator uploaded (front, or the back with ?side=back)",
    responses={200: {"content": {"image/jpeg": {}, "image/png": {}, "application/pdf": {}}}},
)
def id_proof(
    user_id: int,
    side: Literal["front", "back"] = "front",
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    data, content_type = service.id_proof(db, user_id, side)
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, no-store"})


@admin_router.post("/{user_id}/kyc", response_model=PartnerOut, summary="Verify or reject a mediator's ID")
def decide_kyc(
    user_id: int, data: KycDecisionIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)
):
    return service.decide_kyc(db, admin.id, user_id, data.decision, data.note)


payout_admin_router = APIRouter(prefix="/admin/payouts", tags=["Admin: Wallets"])


@payout_admin_router.get("", response_model=AdminPayoutList, summary="Mediator payout requests")
def payout_queue(
    status: Literal["REQUESTED", "PAID", "FAILED"] | None = Query(None),
    mediator_id: int | None = Query(None, alias="mediatorId"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    return {
        **service.payout_queue(db, status, page.limit, page.offset, mediator_id),
        "page": page.page,
        "limit": page.limit,
    }


@payout_admin_router.post("/{id}", response_model=PayoutOut, summary="Mark a payout as sent or failed")
def decide_payout(
    id: int, data: PayoutDecisionIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)
):
    return service.decide_payout(db, admin.id, id, data.status, data.utr, data.reason)


# ---------- printed coupon batches ----------


class PrintBatchIn(CamelModel):
    mediator_id: int
    plan_code: Literal["SILVER", "GOLD", "PLATINUM"]
    count: int = Field(ge=1, le=service.MAX_BATCH)
    valid_days: int = Field(365, ge=7, le=730, description="How long the codes work, from today")
    note: str | None = Field(None, max_length=200)


class PrintBatchOut(CamelModel):
    id: int
    mediator_id: int
    mediator_name: str
    mediator_phone: str
    partner_code: str
    tier: str
    tier_code: str
    discount: Decimal
    bonus: Decimal
    count: int
    expires_at: datetime
    note: str | None
    created_at: datetime
    printed_at: datetime | None
    print_count: int
    handed_over_at: datetime | None
    first_card: str
    last_card: str
    in_stock: int
    sold: int
    redeemed: int


class PrintBatchList(CamelModel):
    data: list[PrintBatchOut]
    page: int
    limit: int
    total: int


class PrintBatchCard(CamelModel):
    id: int
    card_no: str
    code: str
    status: Literal["AVAILABLE", "SOLD", "REDEEMED", "EXPIRED"]
    sold_to_name: str | None


class PrintBatchDetail(PrintBatchOut):
    coupons: list[PrintBatchCard]


batch_admin_router = APIRouter(prefix="/admin/coupon-batches", tags=["Admin: Coupons"])


@batch_admin_router.get("", response_model=PrintBatchList, summary="Printed coupon batches, newest first")
def list_batches(
    mediator_id: int | None = Query(None, alias="mediatorId"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    return {**service.list_batches(db, mediator_id, page.limit, page.offset), "page": page.page, "limit": page.limit}


@batch_admin_router.post(
    "", status_code=201, response_model=PrintBatchOut, summary="Make coupons for a mediator (to print and hand over)"
)
def create_batch(data: PrintBatchIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return service.create_batch(db, admin.id, data.mediator_id, data.plan_code, data.count, data.valid_days, data.note)


@batch_admin_router.get("/{id}", response_model=PrintBatchDetail, summary="One batch with every card (the print sheet)")
def get_batch(id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return service.get_batch(db, id)


@batch_admin_router.post("/{id}/printed", response_model=PrintBatchDetail, summary="Note that the cards were printed")
def mark_printed(id: int, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return service.mark_printed(db, admin.id, id)


@batch_admin_router.post(
    "/{id}/handed-over", response_model=PrintBatchDetail, summary="Note that the mediator received the printed cards"
)
def mark_handed_over(id: int, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return service.mark_handed_over(db, admin.id, id)


@batch_admin_router.delete("/{id}", status_code=204, summary="Delete a batch made by mistake (no card used)")
def delete_batch(id: int, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    service.delete_batch(db, admin.id, id)
    return Response(status_code=204)
