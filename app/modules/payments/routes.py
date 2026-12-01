import json
import secrets
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AfterValidator, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import CurrentUser, require_role
from app.errors import bad_request, not_found
from app.integrations import razorpay as gateway
from app.logger import log
from app.models import Payment, User
from app.modules.common import CamelModel
from app.modules.coupons.schemas import Money
from app.modules.notifications.service import notify
from app.modules.payments import core
from app.modules.wallet.service import credit_tx, wallet_summary
from app.utils import Page, pagination

MIN_TOPUP, MAX_TOPUP = Decimal("100.00"), Decimal("200000.00")


def _topup_amount(v: Decimal) -> Decimal:
    if not MIN_TOPUP <= v <= MAX_TOPUP:
        raise ValueError(f"Top up between ₹{MIN_TOPUP:.0f} and ₹{MAX_TOPUP:.0f}")
    return v


class TopupIn(CamelModel):
    amount: Annotated[Money, AfterValidator(_topup_amount)]

    model_config = {"json_schema_extra": {"example": {"amount": 5000}}}


class TopupOrderOut(CamelModel):
    payment_id: int
    order_id: str
    amount: Decimal
    amount_paise: int
    currency: str
    key_id: str
    provider: str


class VerifyIn(CamelModel):
    order_id: str = Field(min_length=5, max_length=100, description="razorpay_order_id from Razorpay")
    payment_id: str = Field(min_length=5, max_length=100, description="razorpay_payment_id from Razorpay")
    signature: str = Field(min_length=10, max_length=200, description="razorpay_signature from Razorpay")


class PaymentOut(CamelModel):
    id: int
    mediator_id: int
    mediator_name: str | None = None
    purpose: str
    amount: Decimal
    status: str
    razorpay_order_id: str
    razorpay_payment_id: str | None
    paid_at: datetime | None
    failure_reason: str | None
    created_at: datetime


class TopupResult(CamelModel):
    payment: PaymentOut
    wallet_balance: Decimal
    message: str


class PaymentList(CamelModel):
    data: list[PaymentOut]
    page: int
    limit: int
    total: int


def _payment_dict(p: Payment, name: str | None = None) -> dict:
    return {
        **{
            c: getattr(p, c)
            for c in (
                "id",
                "mediator_id",
                "purpose",
                "amount",
                "status",
                "razorpay_order_id",
                "razorpay_payment_id",
                "paid_at",
                "failure_reason",
                "created_at",
            )
        },
        "mediator_name": name,
    }


def _credit_topup(db: Session, p: Payment) -> None:
    credit_tx(db, p.mediator_id, p.amount, f"payment:{p.id}", f"Online top-up ({p.razorpay_payment_id})")
    notify(db, p.mediator_id, "WALLET_TOPUP", "Wallet topped up", f"₹{p.amount} was added to your wallet.")


core.register("WALLET_TOPUP", _credit_topup)


def _mark_paid(db: Session, payment_id: int, razorpay_payment_id: str, via: str) -> Payment:
    return core.mark_paid(db, payment_id, razorpay_payment_id, via)


mediator_router = APIRouter(prefix="/mediator/wallet/topups", tags=["Mediator: Wallet"])
mediator_only = require_role("MEDIATOR")


@mediator_router.post(
    "",
    status_code=201,
    response_model=TopupOrderOut,
    summary="Start a wallet top-up: returns the order for Razorpay's payment screen",
)
def start_topup(data: TopupIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    paise = int(data.amount * 100)
    order_id = gateway.create_order(paise, receipt=f"topup-{me.id}-{secrets.token_hex(4)}")
    p = Payment(
        mediator_id=me.id, purpose="WALLET_TOPUP", amount=data.amount, razorpay_order_id=order_id, status="CREATED"
    )
    db.add(p)
    db.commit()
    log.info("PAYMENTS", f"Mediator #{me.id} started a ₹{data.amount} top-up (#{p.id}, order {order_id})")
    return {
        "payment_id": p.id,
        "order_id": order_id,
        "amount": data.amount,
        "amount_paise": paise,
        "currency": "INR",
        "key_id": gateway.key_id(),
        "provider": settings.PAYMENT_PROVIDER,
    }


@mediator_router.post(
    "/verify", response_model=TopupResult, summary="After paying: send Razorpay's order id, payment id and signature"
)
def verify_topup(data: VerifyIn, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    p = db.scalar(select(Payment).where(Payment.razorpay_order_id == data.order_id, Payment.mediator_id == me.id))
    if p is None:
        raise not_found("Top-up not found")
    if not gateway.signature_ok(data.order_id, data.payment_id, data.signature):
        log.warn("PAYMENTS", f"Top-up #{p.id}: the payment signature doesn't match. Not crediting the wallet.")
        raise bad_request(
            "This payment couldn't be confirmed. If money was taken, it will be added automatically "
            "or refunded by Razorpay."
        )
    p = _mark_paid(db, p.id, data.payment_id, via="app")
    return {
        "payment": _payment_dict(p),
        "wallet_balance": wallet_summary(db, me.id)["balance"],
        "message": f"₹{p.amount} added to your wallet",
    }


@mediator_router.post(
    "/{id}/fake-pay",
    response_model=TopupResult,
    summary="DEVELOPMENT ONLY: pretend the Razorpay payment succeeded (fake provider)",
)
def fake_pay(id: int, me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)):
    if settings.PAYMENT_PROVIDER != "fake":
        raise not_found("Not available")
    p = db.scalar(select(Payment).where(Payment.id == id, Payment.mediator_id == me.id))
    if p is None:
        raise not_found("Top-up not found")
    payment_id = "pay_fake_" + secrets.token_hex(7)
    return verify_topup(
        VerifyIn(
            order_id=p.razorpay_order_id,
            payment_id=payment_id,
            signature=gateway.fake_signature(p.razorpay_order_id, payment_id),
        ),
        me,
        db,
    )


@mediator_router.get("", response_model=PaymentList, summary="My top-ups, newest first")
def my_topups(
    page: Page = Depends(pagination), me: CurrentUser = Depends(mediator_only), db: Session = Depends(get_db)
):
    query = select(Payment).where(Payment.mediator_id == me.id)
    rows = db.scalars(query.order_by(Payment.id.desc()).limit(page.limit).offset(page.offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {"data": [_payment_dict(p) for p in rows], "page": page.page, "limit": page.limit, "total": total}


webhook_router = APIRouter(prefix="/payments", tags=["Payments: Razorpay webhook"])


@webhook_router.post(
    "/razorpay/webhook", summary="Razorpay tells us about payments (set this URL in the Razorpay dashboard)"
)
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    if not gateway.webhook_ok(raw, request.headers.get("X-Razorpay-Signature", "")):
        log.warn("PAYMENTS", "A webhook call with a wrong signature was ignored (not from Razorpay)")
        raise bad_request("Invalid signature")
    event = json.loads(raw or b"{}")
    entity = (event.get("payload", {}).get("payment", {}) or {}).get("entity", {}) or {}
    order_id = entity.get("order_id")
    p = db.scalar(select(Payment).where(Payment.razorpay_order_id == order_id)) if order_id else None
    if p is None:
        log.info("PAYMENTS", f"Webhook {event.get('event')} for an order we don't know ({order_id}); ignored")
        return {"ok": True}
    if event.get("event") in ("payment.captured", "order.paid"):
        _mark_paid(db, p.id, entity.get("id", "unknown"), via="webhook")
    elif event.get("event") == "payment.failed" and p.status == "CREATED":
        core.mark_failed(db, p.id, str(entity.get("error_description") or "Payment failed"))
    return {"ok": True}


admin_router = APIRouter(prefix="/admin/payments", tags=["Admin: Wallets"])


@admin_router.get("", response_model=PaymentList, summary="All online top-ups, newest first")
def all_payments(
    status: Literal["CREATED", "PAID", "FAILED"] | None = Query(None),
    mediator_id: int | None = Query(None, alias="mediatorId"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(require_role("ADMIN")),
    db: Session = Depends(get_db),
):
    query = select(Payment, User.name).join(User, User.id == Payment.mediator_id)
    if status:
        query = query.where(Payment.status == status)
    if mediator_id:
        query = query.where(Payment.mediator_id == mediator_id)
    rows = db.execute(query.order_by(Payment.id.desc()).limit(page.limit).offset(page.offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {"data": [_payment_dict(p, n) for p, n in rows], "page": page.page, "limit": page.limit, "total": total}


class PaymentStatusOut(CamelModel):
    payment_id: int
    purpose: str
    status: str
    amount: Decimal
    order_ref: int | None
    razorpay_payment_id: str | None
    failure_reason: str | None
    paid_at: datetime | None


class FailIn(CamelModel):
    reason: str = Field("Payment was cancelled", max_length=255)


def _status(p: Payment) -> dict:
    return {
        "payment_id": p.id,
        "purpose": p.purpose,
        "status": p.status,
        "amount": p.amount,
        "order_ref": p.order_ref,
        "razorpay_payment_id": p.razorpay_payment_id,
        "failure_reason": p.failure_reason,
        "paid_at": p.paid_at,
    }


payer_router = APIRouter(prefix="/payments", tags=["Payments"])
payer_only = require_role("CUSTOMER", "MEDIATOR")


def _own_payment(db: Session, payment_id: int, user_id: int) -> Payment:
    p = db.scalar(select(Payment).where(Payment.id == payment_id, Payment.mediator_id == user_id))
    if p is None:
        raise not_found("Payment not found")
    return p


@payer_router.get("/{id}", response_model=PaymentStatusOut, summary="Where one of my payments stands")
def payment_status(id: int, me: CurrentUser = Depends(payer_only), db: Session = Depends(get_db)):
    return _status(_own_payment(db, id, me.id))


@payer_router.post(
    "/{id}/verify",
    response_model=PaymentStatusOut,
    summary="After paying: send Razorpay's order id, payment id and signature",
)
def verify_payment(id: int, data: VerifyIn, me: CurrentUser = Depends(payer_only), db: Session = Depends(get_db)):
    p = _own_payment(db, id, me.id)
    if data.order_id != p.razorpay_order_id or not gateway.signature_ok(data.order_id, data.payment_id, data.signature):
        log.warn("PAYMENTS", f"Payment #{p.id}: the signature doesn't match. Nothing was given.")
        raise bad_request(
            "This payment couldn't be confirmed. If money was taken, it will be confirmed automatically "
            "or refunded by Razorpay."
        )
    return _status(core.mark_paid(db, p.id, data.payment_id, via="app"))


@payer_router.post("/{id}/cancel", response_model=PaymentStatusOut, summary="The payment screen was closed or failed")
def cancel_payment(id: int, data: FailIn, me: CurrentUser = Depends(payer_only), db: Session = Depends(get_db)):
    p = _own_payment(db, id, me.id)
    return _status(core.mark_failed(db, p.id, data.reason))


@payer_router.post(
    "/{id}/fake-pay",
    response_model=PaymentStatusOut,
    summary="DEVELOPMENT ONLY: pretend the payment succeeded (or failed, with outcome=fail)",
)
def fake_payment(
    id: int,
    outcome: Literal["success", "fail"] = Query("success"),
    me: CurrentUser = Depends(payer_only),
    db: Session = Depends(get_db),
):
    if settings.PAYMENT_PROVIDER != "fake":
        raise not_found("Not available")
    p = _own_payment(db, id, me.id)
    if outcome == "fail":
        return _status(core.mark_failed(db, p.id, "Bank declined the payment (test)"))
    payment_id = "pay_fake_" + secrets.token_hex(7)
    return verify_payment(
        id,
        VerifyIn(
            order_id=p.razorpay_order_id,
            payment_id=payment_id,
            signature=gateway.fake_signature(p.razorpay_order_id, payment_id),
        ),
        me,
        db,
    )
