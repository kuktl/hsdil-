from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_auth, require_role
from app.modules.common import CamelModel
from app.modules.membership import invoice, service

PlanCode = Literal["SILVER", "GOLD", "PLATINUM"]
Method = Literal["UPI", "CARD", "NETBANKING"]


class PlanOut(CamelModel):
    code: str
    name: str
    months: int = Field(description="0 = never expires")
    lifetime: bool
    price: Decimal
    per_month: Decimal
    interest_limit: int | None = Field(description="null = unlimited")
    contact_limit: int | None = Field(description="null = unlimited")
    horoscope_limit: int | None = Field(description="null = unlimited")
    features: str
    popular: bool
    coupon_discount: Decimal = Field(description="What a mediator coupon of this tier takes off")


class PlanList(CamelModel):
    data: list[PlanOut]
    gst_percent: int


class QuoteIn(CamelModel):
    plan_code: PlanCode
    coupon_code: str | None = Field(None, max_length=20)


class CheckoutIn(QuoteIn):
    method: Method | None = None


class CouponApplied(CamelModel):
    code: str
    discount: Decimal
    tier: str
    mediator_name: str | None
    valid_till: datetime


class QuoteOut(CamelModel):
    plan: PlanOut
    coupon: CouponApplied | None
    price: Decimal
    discount: Decimal
    gst: Decimal
    total: Decimal


class OrderOut(CamelModel):
    payment_id: int
    order_id: str
    amount: Decimal
    amount_paise: int
    currency: str
    key_id: str
    provider: str


class CheckoutOut(CamelModel):
    membership_id: int
    bill: QuoteOut
    order: OrderOut


class RetryIn(CamelModel):
    method: Method | None = None


class MembershipOrderOut(CamelModel):
    membership_id: int
    status: str
    plan: PlanOut
    price: Decimal
    discount: Decimal
    gst: Decimal
    total: Decimal
    coupon_code: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    payment_id: int | None
    payment_status: str | None
    method: str | None
    transaction_id: str | None
    failure_reason: str | None


class ActiveMembership(CamelModel):
    membership_id: int
    plan: PlanOut
    starts_at: datetime
    ends_at: datetime
    days_left: int
    lifetime: bool
    interests_used: int
    contacts_used: int


class UsedCoupon(CamelModel):
    code: str
    tier: str
    redeemed_at: datetime | None
    saved: Decimal


class ExpiredMembership(CamelModel):
    plan: PlanOut
    ended_at: datetime


class MyMembershipOut(CamelModel):
    name: str
    active: ActiveMembership | None
    expired: ExpiredMembership | None = Field(None, description="The last plan, when none is active (renew screen)")
    coupons: list[UsedCoupon]


class InvoiceOut(CamelModel):
    membership_id: int
    invoice_number: str
    plan_name: str
    total: Decimal
    gst: Decimal
    discount: Decimal
    paid_at: datetime | None
    method: str | None
    transaction_id: str | None


class InvoiceList(CamelModel):
    data: list[InvoiceOut]


router = APIRouter(tags=["Customer: Membership"])
customer_only = require_role("CUSTOMER")


@router.get("/membership/plans", response_model=PlanList, summary="Membership plans and prices")
def list_plans(_: CurrentUser = Depends(require_auth), db: Session = Depends(get_db)):
    return {"data": [service.plan_dict(p) for p in service.plans(db)], "gst_percent": 18}


@router.post(
    "/me/membership/quote",
    response_model=QuoteOut,
    summary="The bill for a plan, with a mediator's coupon applied (400 explains a bad coupon)",
)
def quote(data: QuoteIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.quote(db, me.id, data.plan_code, data.coupon_code)


@router.post(
    "/me/membership/checkout",
    status_code=201,
    response_model=CheckoutOut,
    summary="Start paying for a plan: returns the order for Razorpay's payment screen",
)
def checkout(data: CheckoutIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.checkout(db, me.id, data.plan_code, data.coupon_code, data.method)


@router.get("/me/membership/orders/{id}", response_model=MembershipOrderOut, summary="One membership order")
def get_order(id: int, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.order(db, me.id, id)


@router.post(
    "/me/membership/orders/{id}/retry",
    response_model=OrderOut,
    summary="Try paying again for an order whose payment failed",
)
def retry(id: int, data: RetryIn, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.retry(db, me.id, id, data.method)


@router.get("/me/membership", response_model=MyMembershipOut, summary="My membership, usage and coupons used")
def mine(me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return service.my_membership(db, me.id)


@router.get("/me/membership/invoices", response_model=InvoiceList, summary="My paid membership orders")
def invoices(me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)):
    return {"data": service.history(db, me.id)}


class InvoiceLink(CamelModel):
    url: str


def _invoice_url(request: Request, membership_id: int, user_id: int | None) -> dict:
    base = str(request.base_url).rstrip("/")
    token = invoice.sign(membership_id, user_id)
    return {"url": f"{base}/api/v1/invoices/{membership_id}?t={token}"}


@router.post(
    "/me/membership/invoices/{membership_id}/link",
    response_model=InvoiceLink,
    summary="A 5-minute link to my invoice page (opens in the browser; Save as PDF there)",
)
def my_invoice_link(
    membership_id: int, request: Request, me: CurrentUser = Depends(customer_only), db: Session = Depends(get_db)
):
    invoice.check(db, membership_id, me.id)
    return _invoice_url(request, membership_id, me.id)


@router.post(
    "/admin/memberships/{membership_id}/invoice/link",
    response_model=InvoiceLink,
    tags=["Admin: Memberships"],
    summary="A 5-minute link to a customer's invoice page",
)
def admin_invoice_link(
    membership_id: int,
    request: Request,
    _: CurrentUser = Depends(require_role("ADMIN")),
    db: Session = Depends(get_db),
):
    invoice.check(db, membership_id, None)
    return _invoice_url(request, membership_id, None)


@router.get("/invoices/{membership_id}", response_class=HTMLResponse, include_in_schema=False)
def invoice_page(membership_id: int, t: str = Query(..., max_length=1000), db: Session = Depends(get_db)):
    user_id = invoice.read_token(t, membership_id)
    return HTMLResponse(
        invoice.render(db, membership_id, user_id),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"},
    )
