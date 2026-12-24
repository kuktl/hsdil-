from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import bad_request, conflict, not_found
from app.logger import log
from app.models import (
    ContactView,
    Interest,
    Membership,
    MembershipPlan,
    PartnerCoupon,
    PartnerLedger,
    Payment,
    User,
    utcnow,
)
from app.modules.membership.invoice import number as invoice_number
from app.modules.notifications.service import notify
from app.modules.payments import core

GST_RATE = Decimal("0.18")


def rupees(v: Decimal) -> Decimal:
    return v.quantize(Decimal("1"), rounding=ROUND_HALF_UP).quantize(Decimal("0.01"))


def money_text(v: Decimal) -> str:
    whole = int(v)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"₹{s}"


def plans(db: Session) -> list[MembershipPlan]:
    return list(db.scalars(select(MembershipPlan).where(MembershipPlan.active).order_by(MembershipPlan.rank)))


def plan_by_code(db: Session, code: str) -> MembershipPlan:
    plan = db.scalar(select(MembershipPlan).where(MembershipPlan.code == code, MembershipPlan.active))
    if plan is None:
        raise not_found("This plan isn't available")
    return plan


def plan_dict(p: MembershipPlan) -> dict:
    return {
        "code": p.code,
        "name": p.name,
        "months": p.months,
        "price": p.price,
        "per_month": rupees(p.price / p.months),
        "interest_limit": p.interest_limit,
        "contact_limit": p.contact_limit,
        "horoscope_limit": p.horoscope_limit,
        "features": p.features,
        "popular": p.popular,
        "coupon_discount": p.coupon_discount,
    }


def active_membership(db: Session, user_id: int) -> tuple[Membership, MembershipPlan] | None:
    row = db.execute(
        select(Membership, MembershipPlan)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .where(Membership.user_id == user_id, Membership.status == "ACTIVE", Membership.ends_at > utcnow())
        .order_by(Membership.ends_at.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else None


def usage(db: Session, m: Membership) -> dict:
    """Interests sent and contacts unlocked on this membership (one query)."""
    interests = (
        select(func.count())
        .select_from(Interest)
        .where(Interest.from_user_id == m.user_id, Interest.created_at >= m.starts_at)
        .scalar_subquery()
    )
    contacts = select(func.count()).select_from(ContactView).where(ContactView.membership_id == m.id).scalar_subquery()
    used_interests, used_contacts = db.execute(select(interests, contacts)).one()
    return {"interests_used": used_interests or 0, "contacts_used": used_contacts or 0}


def find_coupon(db: Session, code: str, lock: bool = False) -> PartnerCoupon | None:
    query = select(PartnerCoupon).where(PartnerCoupon.code == code.strip().upper())
    return db.scalar(query.with_for_update() if lock else query)


def check_coupon(db: Session, code: str, plan: MembershipPlan, user_id: int) -> tuple[PartnerCoupon, MembershipPlan]:
    """The coupon if it can be used on this plan, else a 400 with a message the app shows as is."""
    c = find_coupon(db, code)
    if c is None:
        raise bad_request("This coupon code isn't valid. Check the code with your mediator.")
    if c.status == "REDEEMED":
        if c.redeemed_by_id == user_id:
            raise bad_request("You've already used this coupon.")
        raise bad_request("This coupon has already been used.")
    if c.expires_at <= utcnow():
        raise bad_request(f"This coupon expired on {c.expires_at:%d %b %Y}.")
    tier = db.get(MembershipPlan, c.plan_id)
    if plan.rank < tier.rank:
        raise bad_request(f"This is a {tier.name} coupon. It works on {tier.name} or higher plans.")
    return c, tier


def bill(plan: MembershipPlan, discount: Decimal) -> dict:
    discount = min(discount, plan.price)
    taxable = plan.price - discount
    gst = rupees(taxable * GST_RATE)
    return {"price": plan.price, "discount": discount, "gst": gst, "total": rupees(taxable + gst)}


def check_not_lower(db: Session, user_id: int, plan: MembershipPlan) -> None:
    """While a plan is active, only the same plan (renewal) or a higher one can be bought, so
    nobody loses benefits they paid for, such as Platinum's Featured profile."""
    current = active_membership(db, user_id)
    if current is None:
        return
    m, current_plan = current
    if plan.rank < current_plan.rank:
        raise bad_request(
            f"You have {current_plan.name} till {m.ends_at:%d %b %Y}. "
            f"You can renew {current_plan.name} or choose a higher plan."
        )


def quote(db: Session, user_id: int, plan_code: str, coupon_code: str | None) -> dict:
    plan = plan_by_code(db, plan_code)
    check_not_lower(db, user_id, plan)
    coupon_info = None
    discount = Decimal("0.00")
    if coupon_code:
        c, tier = check_coupon(db, coupon_code, plan, user_id)
        mediator = db.get(User, c.mediator_id)
        discount = tier.coupon_discount
        coupon_info = {
            "code": c.code,
            "discount": tier.coupon_discount,
            "tier": tier.name,
            "mediator_name": mediator.name if mediator else None,
            "valid_till": c.expires_at,
        }
    return {"plan": plan_dict(plan), "coupon": coupon_info, **bill(plan, discount)}


def checkout(db: Session, user_id: int, plan_code: str, coupon_code: str | None, method: str | None) -> dict:
    q = quote(db, user_id, plan_code, coupon_code)
    plan = plan_by_code(db, plan_code)
    coupon = find_coupon(db, coupon_code) if coupon_code else None
    m = Membership(
        user_id=user_id,
        plan_id=plan.id,
        status="PENDING",
        price=q["price"],
        discount=q["discount"],
        gst=q["gst"],
        total=q["total"],
        coupon_id=coupon.id if coupon else None,
    )
    db.add(m)
    db.flush()
    order = core.start(db, user_id, "MEMBERSHIP", m.total, m.id, method)
    db.commit()
    return {"membership_id": m.id, "bill": q, "order": order}


def _activate(db: Session, payment: Payment) -> None:
    m = db.scalar(select(Membership).where(Membership.id == payment.order_ref).with_for_update())
    plan = db.get(MembershipPlan, m.plan_id)
    now = utcnow()
    current = active_membership(db, m.user_id)
    carry = timedelta(0)
    if current is not None:
        old, old_plan = current
        if plan.rank < old_plan.rank:
            # A lower-plan order paid after a higher plan started (e.g. two checkouts open at
            # once). The money is already taken, so add its months to the higher plan instead
            # of downgrading.
            old.ends_at = _add_months(old.ends_at, plan.months)
            m.status, m.starts_at, m.ends_at = "REPLACED", now, _add_months(now, plan.months)
            notify(
                db,
                m.user_id,
                "MEMBERSHIP_ACTIVE",
                f"{plan.months} months added to {old_plan.name}",
                f"You kept {old_plan.name}. Valid till {old.ends_at:%d %b %Y}.",
            )
            log.warn("MEMBERSHIP", f"Order #{m.id} ({plan.code}) paid during {old_plan.code}; months added instead")
            if m.coupon_id:
                _redeem(db, m, db.get(User, m.user_id), plan)
            return
        carry = max(old.ends_at - now, timedelta(0))
        old.status = "REPLACED"
    m.status, m.starts_at = "ACTIVE", now
    m.ends_at = _add_months(now, plan.months) + carry
    user = db.get(User, m.user_id)
    notify(
        db,
        m.user_id,
        "MEMBERSHIP_ACTIVE",
        f"Welcome to {plan.name}",
        f"Valid till {m.ends_at:%d %b %Y}."
        + (f" {plan.contact_limit} contact numbers included." if plan.contact_limit else ""),
    )
    if m.coupon_id:
        _redeem(db, m, user, plan)


def _redeem(db: Session, m: Membership, user: User, plan: MembershipPlan) -> None:
    c = db.scalar(select(PartnerCoupon).where(PartnerCoupon.id == m.coupon_id).with_for_update())
    if c.status == "REDEEMED":
        log.warn("MEMBERSHIP", f"Coupon {c.code} was already used before payment #{m.id} finished; no second bonus")
        return
    tier = db.get(MembershipPlan, c.plan_id)
    c.status, c.redeemed_by_id, c.redeemed_at = "REDEEMED", user.id, utcnow()
    if not c.sold_to_name:
        c.sold_to_name, c.sold_to_phone = user.name, user.phone
    db.add(
        PartnerLedger(
            mediator_id=c.mediator_id,
            kind="BONUS",
            amount=tier.redeem_bonus,
            reference=f"bonus:{c.id}",
            title=f"Redemption bonus · {short_name(user.name)}",
            detail=c.code,
        )
    )
    notify(
        db,
        c.mediator_id,
        "COUPON_REDEEMED",
        f"{short_name(user.name)} redeemed {c.code}",
        f"You earned a {money_text(tier.redeem_bonus)} bonus.",
    )
    mediator = db.get(User, c.mediator_id)
    notify(
        db,
        user.id,
        "COUPON_SAVED",
        f"Coupon {c.code} saved you {money_text(m.discount)}",
        f"From mediator {short_name(mediator.name) if mediator else 'Haldi'}.",
    )
    log.success("MEMBERSHIP", f"Coupon {c.code} redeemed by user #{user.id}; mediator #{c.mediator_id} earns bonus")


def _failed(db: Session, payment: Payment) -> None:
    m = db.get(Membership, payment.order_ref)
    if m is not None and m.status == "PENDING":
        m.status = "FAILED"


core.register("MEMBERSHIP", _activate, _failed)


def _add_months(d: datetime, months: int) -> datetime:
    month = d.month - 1 + months
    year, month = d.year + month // 12, month % 12 + 1
    day = min(d.day, [31, 29 if year % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return d.replace(year=year, month=month, day=day)


def short_name(name: str) -> str:
    parts = name.split()
    return f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else name


def order(db: Session, user_id: int, membership_id: int) -> dict:
    row = db.execute(
        select(Membership, MembershipPlan)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .where(Membership.id == membership_id, Membership.user_id == user_id)
    ).first()
    if row is None:
        raise not_found("Order not found")
    m, plan = row
    payment = db.scalar(
        select(Payment)
        .where(Payment.purpose == "MEMBERSHIP", Payment.order_ref == m.id)
        .order_by(Payment.id.desc())
        .limit(1)
    )
    coupon = db.get(PartnerCoupon, m.coupon_id) if m.coupon_id else None
    return {
        "membership_id": m.id,
        "status": m.status,
        "plan": plan_dict(plan),
        "price": m.price,
        "discount": m.discount,
        "gst": m.gst,
        "total": m.total,
        "coupon_code": coupon.code if coupon else None,
        "starts_at": m.starts_at,
        "ends_at": m.ends_at,
        "payment_id": payment.id if payment else None,
        "payment_status": payment.status if payment else None,
        "method": payment.method if payment else None,
        "transaction_id": payment.razorpay_payment_id if payment else None,
        "failure_reason": payment.failure_reason if payment else None,
    }


def retry(db: Session, user_id: int, membership_id: int, method: str | None) -> dict:
    m = db.scalar(select(Membership).where(Membership.id == membership_id, Membership.user_id == user_id))
    if m is None:
        raise not_found("Order not found")
    if m.status in ("ACTIVE", "REPLACED"):
        raise conflict("This membership is already active")
    check_not_lower(db, user_id, db.get(MembershipPlan, m.plan_id))
    m.status = "PENDING"
    order_out = core.start(db, user_id, "MEMBERSHIP", m.total, m.id, method)
    db.commit()
    return order_out


def my_membership(db: Session, user_id: int) -> dict:
    current = active_membership(db, user_id)
    user = db.get(User, user_id)
    out: dict = {"name": user.name, "active": None, "coupons": []}
    if current is not None:
        m, plan = current
        out["active"] = {
            "membership_id": m.id,
            "plan": plan_dict(plan),
            "starts_at": m.starts_at,
            "ends_at": m.ends_at,
            "days_left": max((m.ends_at - utcnow()).days, 0),
            **usage(db, m),
        }
    else:
        last = db.execute(
            select(Membership, MembershipPlan)
            .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
            .where(Membership.user_id == user_id, Membership.starts_at.is_not(None), Membership.status != "FAILED")
            .order_by(Membership.ends_at.desc())
            .limit(1)
        ).first()
        if last is not None:
            out["expired"] = {"plan": plan_dict(last[1]), "ended_at": last[0].ends_at}
    rows = db.execute(
        select(PartnerCoupon, MembershipPlan.name, Membership.discount)
        .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
        .join(Membership, Membership.coupon_id == PartnerCoupon.id)
        .where(PartnerCoupon.redeemed_by_id == user_id, Membership.user_id == user_id, Membership.status != "FAILED")
        .order_by(PartnerCoupon.redeemed_at.desc())
    ).all()
    out["coupons"] = [
        {"code": c.code, "tier": tier, "redeemed_at": c.redeemed_at, "saved": saved} for c, tier, saved in rows
    ]
    return out


def history(db: Session, user_id: int) -> list[dict]:
    rows = db.execute(
        select(Membership, MembershipPlan.name, Payment)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .join(Payment, (Payment.order_ref == Membership.id) & (Payment.purpose == "MEMBERSHIP"))
        .where(Membership.user_id == user_id, Payment.status == "PAID")
        .order_by(Payment.paid_at.desc())
    ).all()
    return [
        {
            "membership_id": m.id,
            "invoice_number": invoice_number(m, p.paid_at),
            "plan_name": name,
            "total": m.total,
            "gst": m.gst,
            "discount": m.discount,
            "paid_at": p.paid_at,
            "method": p.method,
            "transaction_id": p.razorpay_payment_id,
        }
        for m, name, p in rows
    ]
