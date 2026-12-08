"""A printable invoice for a paid membership.

The app (or the Admin dashboard) asks for a 5-minute signed link and opens it in the browser;
the page has a "Save as PDF" button (the browser's print-to-PDF), so no PDF library is needed.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from html import escape

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import not_found, unauthorized
from app.models import CustomerProfile, Membership, MembershipPlan, Payment, User

LINK_MINUTES = 5
SELLER = "Haldi Matrimony"


def number(m: Membership, paid_at: datetime | None) -> str:
    """Invoice number, e.g. HM-2026-000042 (the year it was paid, then the order number)."""
    year = (paid_at or m.created_at).year
    return f"HM-{year}-{m.id:06d}"


def _load(db: Session, membership_id: int, user_id: int | None) -> tuple:
    query = (
        select(Membership, MembershipPlan, Payment, User, CustomerProfile.profile_code)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .join(Payment, (Payment.order_ref == Membership.id) & (Payment.purpose == "MEMBERSHIP"))
        .join(User, User.id == Membership.user_id)
        .outerjoin(CustomerProfile, CustomerProfile.user_id == User.id)
        .where(Membership.id == membership_id, Payment.status == "PAID")
    )
    if user_id is not None:  # customers only see their own; admins see any
        query = query.where(Membership.user_id == user_id)
    row = db.execute(query).first()
    if row is None:
        raise not_found("Invoice not found")
    return tuple(row)


def check(db: Session, membership_id: int, user_id: int | None) -> None:
    _load(db, membership_id, user_id)


def sign(membership_id: int, user_id: int | None) -> str:
    exp = datetime.now(UTC) + timedelta(minutes=LINK_MINUTES)
    claims = {"typ": "invoice", "mid": membership_id, "sub": str(user_id) if user_id else "admin", "exp": exp}
    return jwt.encode(claims, settings.JWT_ACCESS_SECRET, algorithm="HS256")


def read_token(token: str, membership_id: int) -> int | None:
    """The customer the link was made for (None = an admin's link). Raises 401 if invalid."""
    try:
        claims = jwt.decode(token, settings.JWT_ACCESS_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise unauthorized("This link has expired. Open the invoice again from the app.") from None
    if claims.get("typ") != "invoice" or claims.get("mid") != membership_id:
        raise unauthorized("This link isn't valid")
    return None if claims["sub"] == "admin" else int(claims["sub"])


def _inr(v: Decimal) -> str:
    whole, _, paise = f"{v:.2f}".partition(".")
    # Indian grouping: 1,23,456.00
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join([*groups, tail]) + "." + paise


def render(db: Session, membership_id: int, user_id: int | None) -> str:
    m, plan, pay, user, code = _load(db, membership_id, user_id)
    paid = pay.paid_at or m.created_at
    taxable = m.price - m.discount
    period = (
        "Lifetime (never expires)"
        if plan.months == 0
        else f"{plan.months} months · {m.starts_at:%d %b %Y} to {m.ends_at:%d %b %Y}"
        if m.starts_at and m.ends_at
        else f"{plan.months} months"
    )
    rows = [("Membership price", _inr(m.price))]
    if m.discount:
        rows.append(("Coupon discount", "− " + _inr(m.discount)))
    rows += [("Taxable amount", _inr(taxable)), ("GST (18%)", _inr(m.gst))]
    lines = "".join(f"<tr><td>{escape(a)}</td><td class='r'>{escape(b)}</td></tr>" for a, b in rows)
    e = escape
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Invoice {e(number(m, pay.paid_at))} · {SELLER}</title>
<style>
  body {{ font-family: -apple-system, Segoe UI, Roboto, sans-serif; color: #1F1B16; background: #F6F3EE; margin: 0; }}
  .page {{ max-width: 640px; margin: 24px auto; background: #fff; border-radius: 16px; padding: 28px; }}
  .top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; }}
  .brand {{ font-size: 22px; font-weight: 700; }} .brand span {{ color: #C99400; }}
  .muted {{ color: #6B6760; font-size: 13px; line-height: 1.5; }}
  h1 {{ font-size: 15px; letter-spacing: .08em; text-transform: uppercase; margin: 0 0 4px; text-align: right; }}
  .boxes {{ display: flex; gap: 16px; margin: 24px 0; flex-wrap: wrap; }}
  .box {{ flex: 1; min-width: 200px; background: #FBF8F3; border-radius: 12px; padding: 14px; }}
  .label {{ font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: #6B6760; margin-bottom: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  td {{ padding: 10px 0; border-bottom: 1px solid #EEE8DF; }} .r {{ text-align: right; }}
  .total td {{ border: 0; font-weight: 700; font-size: 17px; padding-top: 14px; }}
  .paid {{ display: inline-block; background: #E7F6EC; color: #1E7B3C; border-radius: 99px; padding: 4px 10px;
           font-size: 12px; font-weight: 600; }}
  button {{ display: block; width: 100%; margin-top: 24px; padding: 14px; border: 0; border-radius: 12px;
            background: #F2B705; font-size: 15px; font-weight: 600; cursor: pointer; }}
  @media print {{ body {{ background: #fff; }} .page {{ margin: 0; padding: 0; }} button {{ display: none; }} }}
</style></head>
<body><div class="page">
  <div class="top">
    <div><div class="brand">Haldi <span>Matrimony</span></div>
      <div class="muted">{e(settings.SUPPORT_EMAIL)}</div></div>
    <div><h1>Tax invoice</h1>
      <div class="muted" style="text-align:right">No. {e(number(m, pay.paid_at))}<br>{paid:%d %b %Y}</div></div>
  </div>
  <div class="boxes">
    <div class="box"><div class="label">Billed to</div>
      <div><b>{e(user.name)}</b></div>
      <div class="muted">{e(user.phone or "")}{" · Profile " + e(code) if code else ""}</div></div>
    <div class="box"><div class="label">Plan</div>
      <div><b>{e(plan.name)}</b></div><div class="muted">{e(period)}</div></div>
  </div>
  <table>{lines}
    <tr class="total"><td>Total paid</td><td class="r">{_inr(m.total)}</td></tr>
  </table>
  <p class="muted" style="margin-top:18px">
    <span class="paid">PAID</span>&nbsp; {e((pay.method or "Online").upper())}
    {" · Transaction " + e(pay.razorpay_payment_id) if pay.razorpay_payment_id else ""}
  </p>
  <button onclick="window.print()">Save as PDF / Print</button>
</div></body></html>"""
