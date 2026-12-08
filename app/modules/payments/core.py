"""One Razorpay flow for everything people pay for: wallet top-ups and memberships.

Each purpose registers what happens once its payment is confirmed (and, optionally, when it
fails). Confirmation can come from the app (signature check) or Razorpay's webhook; either
way the handler runs exactly once.
"""

import secrets
from collections.abc import Callable
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.integrations import razorpay as gateway
from app.logger import log
from app.models import Payment, utcnow

PaidHandler = Callable[[Session, Payment], None]
FailedHandler = Callable[[Session, Payment], None]

_on_paid: dict[str, PaidHandler] = {}
_on_failed: dict[str, FailedHandler] = {}


def register(purpose: str, on_paid: PaidHandler, on_failed: FailedHandler | None = None) -> None:
    _on_paid[purpose] = on_paid
    if on_failed is not None:
        _on_failed[purpose] = on_failed


def start(db: Session, payer_id: int, purpose: str, amount: Decimal, order_ref: int | None, method: str | None) -> dict:
    paise = int(amount * 100)
    order_id = gateway.create_order(paise, receipt=f"{purpose.lower()}-{payer_id}-{secrets.token_hex(4)}")
    p = Payment(
        mediator_id=payer_id,
        purpose=purpose,
        amount=amount,
        order_ref=order_ref,
        method=method,
        razorpay_order_id=order_id,
        status="CREATED",
    )
    db.add(p)
    db.flush()
    log.info("PAYMENTS", f"User #{payer_id} started a ₹{amount} payment for {purpose} (#{p.id}, order {order_id})")
    return order_out(p)


def order_out(p: Payment) -> dict:
    return {
        "payment_id": p.id,
        "order_id": p.razorpay_order_id,
        "amount": p.amount,
        "amount_paise": int(p.amount * 100),
        "currency": "INR",
        "key_id": gateway.key_id(),
        "provider": settings.PAYMENT_PROVIDER,
    }


def mark_paid(db: Session, payment_id: int, razorpay_payment_id: str, via: str) -> Payment:
    p = db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if p.status == "PAID":
        log.info("PAYMENTS", f"Payment #{p.id} was already confirmed (again via {via}). Nothing to do.")
        return p
    p.status, p.paid_at, p.razorpay_payment_id, p.failure_reason = "PAID", utcnow(), razorpay_payment_id, None
    handler = _on_paid.get(p.purpose)
    if handler is None:  # e.g. an old coupon-pack payment; packs are no longer sold
        log.warn("PAYMENTS", f"Payment #{p.id} is for {p.purpose}, which nothing handles any more")
    else:
        handler(db, p)
    db.commit()
    log.success("PAYMENTS", f"Payment #{p.id} ({p.purpose}): ₹{p.amount} paid by user #{p.mediator_id} (via {via})")
    return p


def mark_failed(db: Session, payment_id: int, reason: str) -> Payment:
    p = db.scalar(select(Payment).where(Payment.id == payment_id).with_for_update())
    if p.status != "CREATED":
        return p
    p.status, p.failure_reason = "FAILED", reason[:255]
    handler = _on_failed.get(p.purpose)
    if handler is not None:
        handler(db, p)
    db.commit()
    log.warn("PAYMENTS", f"Payment #{p.id} ({p.purpose}) failed: {p.failure_reason}")
    return p
