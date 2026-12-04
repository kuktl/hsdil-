import secrets
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, extract, func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import bad_request, conflict, forbidden, not_found
from app.integrations import storage
from app.logger import log, mask_phone
from app.models import (
    CouponPack,
    MembershipPlan,
    PackOrder,
    PartnerCoupon,
    PartnerLedger,
    PartnerProfile,
    Payment,
    Payout,
    User,
    utcnow,
)
from app.modules.membership.service import GST_RATE, money_text, plan_dict, rupees, short_name
from app.modules.notifications.service import notify, notify_admins
from app.modules.payments import core

IST = ZoneInfo("Asia/Kolkata")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_VALID_DAYS = 365
MIN_PAYOUT = Decimal("500.00")
MAX_PACKS_PER_ORDER = 10
WITHDRAWABLE_KINDS = ("BONUS", "PAYOUT", "PAYOUT_FAILED")
EARNING_KINDS = ("SALE", "SALE_UNDONE", "BONUS")


def initials(name: str) -> str:
    letters = [w[0] for w in name.upper().split() if w[:1].isalpha()]
    return ("".join(letters[:1] + letters[-1:]) if len(letters) > 1 else (letters[0] * 2 if letters else "HM"))[:2]


def partner_code(user_id: int) -> str:
    return f"MED-{user_id:04d}"


def referral_link(code: str) -> str:
    return f"{settings.SITE_URL.rstrip('/')}/r/{code}"


def get_partner(db: Session, user: User, lock: bool = False) -> PartnerProfile:
    query = select(PartnerProfile).where(PartnerProfile.user_id == user.id)
    pp = db.scalar(query.with_for_update() if lock else query)
    if pp is None:
        # Mediators that Admin created were checked in person, so they start verified.
        pp = PartnerProfile(
            user_id=user.id,
            kyc_status="VERIFIED" if user.created_by_id else "NOT_SUBMITTED",
            referral_code=f"{initials(user.name)}{user.id}",
        )
        db.add(pp)
        db.flush()
    return pp


def _bank_label(pp: PartnerProfile) -> str | None:
    if not pp.bank_account:
        return None
    return f"{pp.bank_name or 'Bank'} ••••{pp.bank_account[-4:]}"


def _stats_many(db: Session, user_ids: list[int]) -> dict[int, dict]:
    now = utcnow()
    rows = db.execute(
        select(
            PartnerCoupon.mediator_id,
            func.count().filter(PartnerCoupon.status == "AVAILABLE", PartnerCoupon.expires_at > now),
            func.count().filter(PartnerCoupon.status.in_(("SOLD", "REDEEMED"))),
            func.count().filter(PartnerCoupon.status == "REDEEMED"),
        )
        .where(PartnerCoupon.mediator_id.in_(user_ids))
        .group_by(PartnerCoupon.mediator_id)
    ).all()
    found = {r[0]: {"in_stock": r[1], "coupons_sold": r[2], "families_joined": r[3]} for r in rows}
    empty = {"in_stock": 0, "coupons_sold": 0, "families_joined": 0}
    return {uid: found.get(uid, empty) for uid in user_ids}


def _stats(db: Session, user_id: int) -> dict:
    return _stats_many(db, [user_id])[user_id]


def partner_dict(db: Session, user: User, pp: PartnerProfile, stats: dict | None = None) -> dict:
    return {
        "user_id": user.id,
        "name": user.name,
        "phone": user.phone,
        "partner_code": partner_code(user.id),
        "business_name": pp.business_name,
        "city": pp.city,
        "kyc_status": pp.kyc_status,
        "kyc_note": pp.kyc_note,
        "id_proof_type": pp.id_proof_type,
        "kyc_submitted_at": pp.kyc_submitted_at,
        "bank": {
            "holder": pp.bank_holder,
            "bank_name": pp.bank_name,
            "ifsc": pp.bank_ifsc,
            "account_last4": pp.bank_account[-4:] if pp.bank_account else None,
            "label": _bank_label(pp),
        },
        "referral_code": pp.referral_code,
        "referral_link": referral_link(pp.referral_code),
        **(stats if stats is not None else _stats(db, user.id)),
    }


def me(db: Session, user_id: int) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    db.commit()
    return partner_dict(db, user, pp)


def _proof_type(data: bytes) -> tuple[str, str] | None:
    if data[:4] == b"%PDF":
        return "application/pdf", "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def register(
    db: Session, user_id: int, name: str, business_name: str, city: str, proof_type: str, data: bytes | None
) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user, lock=True)
    if pp.kyc_status == "VERIFIED":
        raise conflict("You're already verified")
    if data is None and pp.id_proof_key is None:
        raise bad_request("Some fields are invalid", [{"field": "file", "message": "Upload your Aadhaar or PAN"}])
    old_key = None
    if data is not None:
        if len(data) > 8 * 1024 * 1024:
            raise bad_request("The file must be smaller than 8 MB")
        kind = _proof_type(data)
        if kind is None:
            raise bad_request("Upload a photo (JPEG, PNG, WEBP) or a PDF")
        key = f"kyc/{user.id}/{secrets.token_hex(12)}.{kind[1]}"
        storage.save(key, data)
        old_key, pp.id_proof_key = pp.id_proof_key, key
    user.name = name
    pp.business_name, pp.city, pp.id_proof_type = business_name, city, proof_type
    pp.kyc_status, pp.kyc_note, pp.kyc_submitted_at = "PENDING", None, utcnow()
    notify_admins(db, "PARTNER_KYC", "Mediator waiting for verification", f"{name} ({business_name}, {city}).")
    db.commit()
    if old_key:
        storage.delete(old_key)
    log.success("PARTNERS", f"{name} (user #{user.id}) sent ID proof for verification")
    return partner_dict(db, user, pp)


def update_details(db: Session, user_id: int, changes: dict) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    if "name" in changes:
        user.name = changes.pop("name")
    for k, v in changes.items():
        setattr(pp, k, v)
    db.commit()
    return partner_dict(db, user, pp)


def set_bank(db: Session, user_id: int, holder: str, bank_name: str, ifsc: str, account: str) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    pp.bank_holder, pp.bank_name, pp.bank_ifsc, pp.bank_account = holder, bank_name, ifsc, account
    db.commit()
    log.info("PARTNERS", f"Mediator #{user.id} saved bank account ••••{account[-4:]}")
    return partner_dict(db, user, pp)


# ---------- coupon packs ----------


def catalog(db: Session, user_id: int) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    db.commit()
    plans = db.scalars(select(MembershipPlan).where(MembershipPlan.active).order_by(MembershipPlan.rank)).all()
    packs = db.scalars(select(CouponPack).where(CouponPack.active).order_by(CouponPack.size)).all()
    tiers = []
    for plan in plans:
        own = [p for p in packs if p.plan_id == plan.id]
        base = own[0].unit_price if own else None
        tiers.append(
            {
                "plan": plan_dict(plan),
                "bonus": plan.redeem_bonus,
                "packs": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "size": p.size,
                        "unit_price": p.unit_price,
                        "price": p.unit_price * p.size,
                        "badge": p.badge,
                        "save_percent": int(round((1 - p.unit_price / base) * 100))
                        if base and p.unit_price < base
                        else 0,
                    }
                    for p in own
                ],
            }
        )
    return {
        "tiers": tiers,
        "gst_percent": 18,
        "kyc_status": pp.kyc_status,
        "valid_till": (utcnow() + timedelta(days=CODE_VALID_DAYS)),
    }


def buy_pack(db: Session, user_id: int, pack_id: int, quantity: int, method: str | None) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    if pp.kyc_status != "VERIFIED":
        raise forbidden("You can buy coupons once your ID is verified")
    pack = db.scalar(select(CouponPack).where(CouponPack.id == pack_id, CouponPack.active))
    if pack is None:
        raise not_found("This pack isn't available")
    if not 1 <= quantity <= MAX_PACKS_PER_ORDER:
        raise bad_request(f"Buy between 1 and {MAX_PACKS_PER_ORDER} packs at a time")
    subtotal = pack.unit_price * pack.size * quantity
    gst = rupees(subtotal * GST_RATE)
    o = PackOrder(
        mediator_id=user.id,
        pack_id=pack.id,
        quantity=quantity,
        coupon_count=pack.size * quantity,
        subtotal=subtotal,
        gst=gst,
        total=subtotal + gst,
        status="CREATED",
    )
    db.add(o)
    db.flush()
    order = core.start(db, user.id, "COUPON_PACK", o.total, o.id, method)
    db.commit()
    return {"order": pack_order_dict(db, o), "payment": order}


def _new_code(db: Session, prefix: str, taken: set[str]) -> str:
    while True:
        code = f"HALDI-{prefix}-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))
        if code not in taken and db.scalar(select(PartnerCoupon.id).where(PartnerCoupon.code == code)) is None:
            taken.add(code)
            return code


def _pack_paid(db: Session, payment: Payment) -> None:
    o = db.scalar(select(PackOrder).where(PackOrder.id == payment.order_ref).with_for_update())
    if o.status == "PAID":
        return
    pack = db.get(CouponPack, o.pack_id)
    plan = db.get(MembershipPlan, pack.plan_id)
    user = db.get(User, o.mediator_id)
    o.status, o.paid_at = "PAID", utcnow()
    expires = utcnow() + timedelta(days=CODE_VALID_DAYS)
    prefix, taken = initials(user.name), set()
    for _ in range(o.coupon_count):
        db.add(
            PartnerCoupon(
                code=_new_code(db, prefix, taken),
                mediator_id=user.id,
                plan_id=plan.id,
                order_id=o.id,
                unit_cost=pack.unit_price,
                status="AVAILABLE",
                expires_at=expires,
            )
        )
    db.add(
        PartnerLedger(
            mediator_id=user.id,
            kind="PACK",
            amount=-o.total,
            reference=f"pack:{o.id}",
            title=f"Bought {pack.name} pack ({o.coupon_count})",
            detail="incl. GST",
        )
    )
    notify(
        db,
        user.id,
        "PACK_PURCHASED",
        f"{o.coupon_count} {plan.name} coupons added",
        f"{money_text(o.total)} paid (incl. GST). Codes are valid till {expires:%d %b %Y}.",
    )
    log.success("PARTNERS", f"Mediator #{user.id} bought {o.coupon_count} {plan.name} coupons (order #{o.id})")


def _pack_failed(db: Session, payment: Payment) -> None:
    o = db.get(PackOrder, payment.order_ref)
    if o is not None and o.status == "CREATED":
        o.status = "FAILED"


core.register("COUPON_PACK", _pack_paid, _pack_failed)


def pack_order_dict(db: Session, o: PackOrder) -> dict:
    pack = db.get(CouponPack, o.pack_id)
    plan = db.get(MembershipPlan, pack.plan_id)
    payment = db.scalar(
        select(Payment)
        .where(Payment.purpose == "COUPON_PACK", Payment.order_ref == o.id)
        .order_by(Payment.id.desc())
        .limit(1)
    )
    first_codes = db.scalars(
        select(PartnerCoupon.code).where(PartnerCoupon.order_id == o.id).order_by(PartnerCoupon.id).limit(3)
    ).all()
    expires = db.scalar(select(func.min(PartnerCoupon.expires_at)).where(PartnerCoupon.order_id == o.id))
    return {
        "id": o.id,
        "status": o.status,
        "tier": plan.name,
        "pack_name": pack.name,
        "quantity": o.quantity,
        "coupon_count": o.coupon_count,
        "subtotal": o.subtotal,
        "gst": o.gst,
        "total": o.total,
        "paid_at": o.paid_at,
        "valid_till": expires,
        "sample_codes": list(first_codes),
        "payment_id": payment.id if payment else None,
        "method": payment.method if payment else None,
        "transaction_id": payment.razorpay_payment_id if payment else None,
        "failure_reason": payment.failure_reason if payment else None,
    }


def get_pack_order(db: Session, user_id: int, order_id: int) -> dict:
    o = db.scalar(select(PackOrder).where(PackOrder.id == order_id, PackOrder.mediator_id == user_id))
    if o is None:
        raise not_found("Order not found")
    return pack_order_dict(db, o)


def retry_pack(db: Session, user_id: int, order_id: int, method: str | None) -> dict:
    o = db.scalar(select(PackOrder).where(PackOrder.id == order_id, PackOrder.mediator_id == user_id))
    if o is None:
        raise not_found("Order not found")
    if o.status == "PAID":
        raise conflict("This order is already paid")
    o.status = "CREATED"
    order = core.start(db, user_id, "COUPON_PACK", o.total, o.id, method)
    db.commit()
    return order


# ---------- coupons ----------


def _state(c: PartnerCoupon, now: datetime) -> str:
    if c.status in ("AVAILABLE", "SOLD") and c.expires_at <= now:
        return "EXPIRED"
    return c.status


def coupon_dict(c: PartnerCoupon, plan: MembershipPlan, now: datetime, redeemed_by: str | None = None) -> dict:
    profit = None
    if c.sold_price is not None:
        profit = c.sold_price - c.unit_cost
    return {
        "id": c.id,
        "code": c.code,
        "tier": plan.name,
        "tier_code": plan.code,
        "discount": plan.coupon_discount,
        "bonus": plan.redeem_bonus,
        "status": _state(c, now),
        "expires_at": c.expires_at,
        "unit_cost": c.unit_cost,
        "sold_to_name": c.sold_to_name,
        "sold_to_phone": c.sold_to_phone,
        "sold_price": c.sold_price,
        "profit": profit,
        "shared_via": c.shared_via,
        "sold_at": c.sold_at,
        "redeemed_by_name": redeemed_by,
        "redeemed_at": c.redeemed_at,
        "bought_at": c.created_at,
    }


def list_coupons(db: Session, user_id: int, status: str | None, q: str | None, limit: int, offset: int) -> dict:
    now = utcnow()
    live = PartnerCoupon.expires_at > now
    query = (
        select(PartnerCoupon, MembershipPlan, User.name)
        .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
        .outerjoin(User, User.id == PartnerCoupon.redeemed_by_id)
        .where(PartnerCoupon.mediator_id == user_id)
    )
    if status == "EXPIRED":
        query = query.where(PartnerCoupon.status.in_(("AVAILABLE", "SOLD")), ~live)
    elif status in ("AVAILABLE", "SOLD"):
        query = query.where(PartnerCoupon.status == status, live)
    elif status == "REDEEMED":
        query = query.where(PartnerCoupon.status == "REDEEMED")
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            PartnerCoupon.code.ilike(like)
            | PartnerCoupon.sold_to_name.ilike(like)
            | PartnerCoupon.sold_to_phone.ilike(like)
        )
    order = case((PartnerCoupon.status == "AVAILABLE", 0), (PartnerCoupon.status == "SOLD", 1), else_=2)
    rows = db.execute(
        query.order_by(order, PartnerCoupon.sold_at.desc().nullslast(), PartnerCoupon.id).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    counts = db.execute(
        select(
            func.count(),
            func.count().filter(PartnerCoupon.status == "AVAILABLE", live),
            func.count().filter(PartnerCoupon.status == "SOLD", live),
            func.count().filter(PartnerCoupon.status == "REDEEMED"),
            func.count().filter(PartnerCoupon.status.in_(("AVAILABLE", "SOLD")), ~live),
        ).where(PartnerCoupon.mediator_id == user_id)
    ).one()
    return {
        "data": [coupon_dict(c, plan, now, name) for c, plan, name in rows],
        "total": total,
        "counts": {
            "all": counts[0],
            "available": counts[1],
            "sold": counts[2],
            "redeemed": counts[3],
            "expired": counts[4],
        },
    }


def _own_coupon(db: Session, user_id: int, coupon_id: int, lock: bool = False) -> PartnerCoupon:
    query = select(PartnerCoupon).where(PartnerCoupon.id == coupon_id, PartnerCoupon.mediator_id == user_id)
    c = db.scalar(query.with_for_update() if lock else query)
    if c is None:
        raise not_found("Coupon not found")
    return c


def coupon_detail(db: Session, user_id: int, coupon_id: int) -> dict:
    c = _own_coupon(db, user_id, coupon_id)
    plan = db.get(MembershipPlan, c.plan_id)
    pack = db.scalar(
        select(CouponPack.name).join(PackOrder, PackOrder.pack_id == CouponPack.id).where(PackOrder.id == c.order_id)
    )
    redeemed_by = db.get(User, c.redeemed_by_id) if c.redeemed_by_id else None
    out = coupon_dict(c, plan, utcnow(), redeemed_by.name if redeemed_by else None)
    out["pack_name"] = pack
    return out


def first_available(db: Session, user_id: int, tier: str | None) -> dict | None:
    now = utcnow()
    query = (
        select(PartnerCoupon, MembershipPlan)
        .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
        .where(
            PartnerCoupon.mediator_id == user_id, PartnerCoupon.status == "AVAILABLE", PartnerCoupon.expires_at > now
        )
    )
    if tier:
        query = query.where(MembershipPlan.code == tier)
    row = db.execute(query.order_by(PartnerCoupon.expires_at, PartnerCoupon.id).limit(1)).first()
    return coupon_dict(row[0], row[1], now) if row else None


def sell(db: Session, user_id: int, coupon_id: int, name: str, phone: str, price: Decimal, via: str) -> dict:
    c = _own_coupon(db, user_id, coupon_id, lock=True)
    plan = db.get(MembershipPlan, c.plan_id)
    now = utcnow()
    if _state(c, now) != "AVAILABLE":
        raise conflict("This coupon isn't available to sell. Pick another one.")
    if price > plan.coupon_discount:
        raise bad_request(
            "Some fields are invalid",
            [{"field": "price", "message": f"At most {money_text(plan.coupon_discount)} (the coupon's value)"}],
        )
    c.status, c.sold_to_name, c.sold_to_phone, c.sold_price, c.shared_via, c.sold_at = (
        "SOLD", name, phone, price, via, now
    )  # fmt: skip
    if price > 0:
        db.add(
            PartnerLedger(
                mediator_id=user_id,
                kind="SALE",
                amount=price,
                reference=f"sale:{c.id}:{int(now.timestamp())}",
                title=f"Coupon sale · {short_name(name)}",
                detail=c.code,
            )
        )
    db.commit()
    log.success("PARTNERS", f"Mediator #{user_id} sold {c.code} to {short_name(name)} ({mask_phone(phone)})")
    return coupon_dict(c, plan, now)


def cancel_sale(db: Session, user_id: int, coupon_id: int) -> dict:
    c = _own_coupon(db, user_id, coupon_id, lock=True)
    plan = db.get(MembershipPlan, c.plan_id)
    if c.status != "SOLD":
        raise conflict("Only a sold coupon that hasn't been used can be cancelled")
    now = utcnow()
    if c.sold_price:
        db.add(
            PartnerLedger(
                mediator_id=user_id,
                kind="SALE_UNDONE",
                amount=-c.sold_price,
                reference=f"unsale:{c.id}:{int(now.timestamp())}",
                title=f"Sale cancelled · {short_name(c.sold_to_name or '')}",
                detail=c.code,
            )
        )
    log.info("PARTNERS", f"Mediator #{user_id} cancelled the sale of {c.code}; back in stock")
    c.status, c.sold_to_name, c.sold_to_phone, c.sold_price, c.shared_via, c.sold_at = (
        "AVAILABLE", None, None, None, None, None
    )  # fmt: skip
    db.commit()
    return coupon_dict(c, plan, now)


def families(db: Session, user_id: int, status: str | None, q: str | None, limit: int, offset: int) -> dict:
    now = utcnow()
    query = (
        select(PartnerCoupon, MembershipPlan)
        .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
        .where(PartnerCoupon.mediator_id == user_id, PartnerCoupon.status.in_(("SOLD", "REDEEMED")))
    )
    if status == "JOINED":
        query = query.where(PartnerCoupon.status == "REDEEMED")
    elif status == "PENDING":
        query = query.where(PartnerCoupon.status == "SOLD")
    if q:
        like = f"%{q.strip()}%"
        query = query.where(PartnerCoupon.sold_to_name.ilike(like) | PartnerCoupon.code.ilike(like))
    rows = db.execute(
        query.order_by(func.coalesce(PartnerCoupon.redeemed_at, PartnerCoupon.sold_at).desc())
        .limit(limit)
        .offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    counts = db.execute(
        select(
            func.count().filter(PartnerCoupon.status.in_(("SOLD", "REDEEMED"))),
            func.count().filter(PartnerCoupon.status == "REDEEMED"),
            func.count().filter(PartnerCoupon.status == "SOLD"),
        ).where(PartnerCoupon.mediator_id == user_id)
    ).one()
    return {
        "data": [coupon_dict(c, plan, now) for c, plan in rows],
        "total": total,
        "counts": {"all": counts[0], "joined": counts[1], "pending": counts[2]},
    }


# ---------- earnings and payouts ----------


def withdrawable(db: Session, user_id: int) -> Decimal:
    total = db.scalar(
        select(func.coalesce(func.sum(PartnerLedger.amount), 0)).where(
            PartnerLedger.mediator_id == user_id, PartnerLedger.kind.in_(WITHDRAWABLE_KINDS)
        )
    )
    return Decimal(total).quantize(Decimal("0.01"))


def next_payday(today: date | None = None) -> date:
    today = today or datetime.now(IST).date()
    days = (4 - today.weekday()) % 7 or 7  # the coming Friday
    return today + timedelta(days=days)


def _month_start(year: int, month: int) -> datetime:
    return datetime(year, month, 1, tzinfo=IST).astimezone(UTC)


def _earned_between(db: Session, user_id: int, start: datetime, end: datetime) -> Decimal:
    v = db.scalar(
        select(func.coalesce(func.sum(PartnerLedger.amount), 0)).where(
            PartnerLedger.mediator_id == user_id,
            PartnerLedger.kind.in_(EARNING_KINDS),
            PartnerLedger.created_at >= start,
            PartnerLedger.created_at < end,
        )
    )
    return Decimal(v).quantize(Decimal("0.01"))


def _ledger_dict(row: PartnerLedger) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "amount": row.amount,
        "title": row.title,
        "detail": row.detail,
        "created_at": row.created_at,
    }


def dashboard(db: Session, user_id: int) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    db.commit()
    now_ist = datetime.now(IST)
    this_start = _month_start(now_ist.year, now_ist.month)
    prev = (now_ist.replace(day=1) - timedelta(days=1)).date()
    prev_start = _month_start(prev.year, prev.month)
    this_month = _earned_between(db, user_id, this_start, utcnow() + timedelta(seconds=1))
    last_month = _earned_between(db, user_id, prev_start, this_start)
    change = int(round((this_month - last_month) / last_month * 100)) if last_month > 0 else None
    sold_this_month = (
        db.scalar(
            select(func.count())
            .select_from(PartnerCoupon)
            .where(PartnerCoupon.mediator_id == user_id, PartnerCoupon.sold_at >= this_start)
        )
        or 0
    )
    stats = _stats(db, user_id)
    recent = db.scalars(
        select(PartnerLedger).where(PartnerLedger.mediator_id == user_id).order_by(PartnerLedger.id.desc()).limit(5)
    ).all()
    return {
        "name": user.name,
        "partner_code": partner_code(user.id),
        "kyc_status": pp.kyc_status,
        "kyc_note": pp.kyc_note,
        "earned_this_month": this_month,
        "change_percent": change,
        "withdrawable": withdrawable(db, user_id),
        "next_payout_on": next_payday(),
        "in_stock": stats["in_stock"],
        "sold_this_month": sold_this_month,
        "redeemed": stats["families_joined"],
        "recent": [_ledger_dict(r) for r in recent],
    }


def earnings(db: Session, user_id: int, year: int | None) -> dict:
    user = db.get(User, user_id)
    pp = get_partner(db, user)
    db.commit()
    now_ist = datetime.now(IST)
    year = year or now_ist.year
    ist_month = extract("month", func.timezone("Asia/Kolkata", func.timezone("UTC", PartnerLedger.created_at)))
    ist_year = extract("year", func.timezone("Asia/Kolkata", func.timezone("UTC", PartnerLedger.created_at)))
    by_month = dict(
        db.execute(
            select(ist_month, func.sum(PartnerLedger.amount))
            .where(
                PartnerLedger.mediator_id == user_id,
                PartnerLedger.kind.in_(EARNING_KINDS),
                ist_year == year,
            )
            .group_by(text("1"))
        ).all()
    )
    last_month = now_ist.month if year == now_ist.year else 12
    months = [
        {"month": m, "amount": Decimal(by_month.get(m, 0) or 0).quantize(Decimal("0.01"))}
        for m in range(max(1, last_month - 5), last_month + 1)
    ]
    first_year = db.scalar(select(func.min(ist_year)).where(PartnerLedger.mediator_id == user_id))
    open_payout = db.scalar(select(Payout).where(Payout.mediator_id == user_id).order_by(Payout.id.desc()).limit(1))
    return {
        "year": year,
        "years": list(range(int(first_year or now_ist.year), now_ist.year + 1)),
        "total": sum((Decimal(v or 0) for v in by_month.values()), Decimal("0.00")),
        "months": months,
        "withdrawable": withdrawable(db, user_id),
        "min_payout": MIN_PAYOUT,
        "bank_label": _bank_label(pp),
        "next_payout_on": next_payday(),
        "last_payout": payout_dict(open_payout) if open_payout else None,
    }


def ledger(db: Session, user_id: int, limit: int, offset: int) -> dict:
    query = select(PartnerLedger).where(PartnerLedger.mediator_id == user_id)
    rows = db.scalars(query.order_by(PartnerLedger.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {"data": [_ledger_dict(r) for r in rows], "total": total}


def payout_dict(p: Payout) -> dict:
    return {
        "id": p.id,
        "amount": p.amount,
        "status": p.status,
        "bank_label": p.bank_label,
        "expected_on": p.expected_on,
        "utr": p.utr,
        "failure_reason": p.failure_reason,
        "created_at": p.created_at,
        "decided_at": p.decided_at,
    }


def request_payout(db: Session, user_id: int) -> dict:
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    pp = get_partner(db, user)
    if not pp.bank_account:
        raise bad_request("Add your bank account first (Profile → Bank account)")
    amount = withdrawable(db, user_id)
    if amount < MIN_PAYOUT:
        raise bad_request(f"You can withdraw once you have at least {money_text(MIN_PAYOUT)}")
    p = Payout(
        mediator_id=user_id,
        amount=amount,
        status="REQUESTED",
        bank_label=f"{_bank_label(pp)} · {short_name(pp.bank_holder or user.name)}",
        expected_on=next_payday(),
    )
    db.add(p)
    db.flush()
    db.add(
        PartnerLedger(
            mediator_id=user_id,
            kind="PAYOUT",
            amount=-amount,
            reference=f"payout:{p.id}",
            title="Payout to bank",
            detail=_bank_label(pp),
        )
    )
    notify_admins(
        db, "PAYOUT_REQUESTED", "Payout requested", f"{user.name}: {money_text(amount)} to {_bank_label(pp)}."
    )
    db.commit()
    log.success("PARTNERS", f"Mediator #{user_id} asked for a {money_text(amount)} payout (#{p.id})")
    return payout_dict(p)


def my_payouts(db: Session, user_id: int) -> list[dict]:
    rows = db.scalars(select(Payout).where(Payout.mediator_id == user_id).order_by(Payout.id.desc()).limit(50))
    return [payout_dict(p) for p in rows]


# ---------- Admin ----------


def kyc_queue(db: Session, status: str | None, limit: int, offset: int) -> dict:
    query = select(PartnerProfile, User).join(User, User.id == PartnerProfile.user_id)
    if status:
        query = query.where(PartnerProfile.kyc_status == status)
    rows = db.execute(
        query.order_by(PartnerProfile.kyc_submitted_at.desc().nullslast()).limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    stats = _stats_many(db, [u.id for _, u in rows]) if rows else {}
    return {"data": [partner_dict(db, u, pp, stats[u.id]) for pp, u in rows], "total": total}


def id_proof(db: Session, user_id: int) -> tuple[bytes, str]:
    pp = db.get(PartnerProfile, user_id)
    data = storage.read(pp.id_proof_key) if pp and pp.id_proof_key else None
    if data is None:
        raise not_found("No ID proof uploaded")
    kind = _proof_type(data)
    return data, kind[0] if kind else "application/octet-stream"


def decide_kyc(db: Session, admin_id: int, user_id: int, decision: str, note: str | None) -> dict:
    user = db.get(User, user_id)
    if user is None or user.role != "MEDIATOR":
        raise not_found("Mediator not found")
    pp = get_partner(db, user, lock=True)
    pp.kyc_status, pp.kyc_note, pp.kyc_decided_at = decision, note, utcnow()
    if decision == "VERIFIED":
        notify(db, user.id, "KYC_VERIFIED", "You're verified", "You can now buy coupon packs and start selling.")
    else:
        notify(db, user.id, "KYC_REJECTED", "Verification needs another look", note or "Please upload a clearer ID.")
    db.commit()
    log.success("PARTNERS", f"Admin #{admin_id} set mediator #{user.id} ID check to {decision}")
    return partner_dict(db, user, pp)


def payout_queue(db: Session, status: str | None, limit: int, offset: int, mediator_id: int | None = None) -> dict:
    query = select(Payout, User.name).join(User, User.id == Payout.mediator_id)
    if status:
        query = query.where(Payout.status == status)
    if mediator_id:
        query = query.where(Payout.mediator_id == mediator_id)
    rows = db.execute(query.order_by(Payout.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return {"data": [{**payout_dict(p), "mediator_name": n, "mediator_id": p.mediator_id} for p, n in rows],
            "total": total}  # fmt: skip


def decide_payout(db: Session, admin_id: int, payout_id: int, status: str, utr: str | None, reason: str | None):
    p = db.scalar(select(Payout).where(Payout.id == payout_id).with_for_update())
    if p is None:
        raise not_found("Payout not found")
    if p.status != "REQUESTED":
        raise conflict(f"This payout is already {p.status.lower()}")
    p.status, p.decided_at = status, utcnow()
    if status == "PAID":
        p.utr = utr
        notify(db, p.mediator_id, "PAYOUT_PAID", "Payout sent", f"{money_text(p.amount)} was sent to {p.bank_label}.")
    else:
        p.failure_reason = reason or "The bank rejected the transfer"
        db.add(
            PartnerLedger(
                mediator_id=p.mediator_id,
                kind="PAYOUT_FAILED",
                amount=p.amount,
                reference=f"payout-failed:{p.id}",
                title="Payout returned",
                detail=p.failure_reason[:120],
            )
        )
        notify(
            db,
            p.mediator_id,
            "PAYOUT_FAILED",
            "Payout failed",
            f"{money_text(p.amount)} is back in your withdrawable balance. {p.failure_reason}",
        )
    db.commit()
    log.success("PARTNERS", f"Admin #{admin_id} marked payout #{p.id} {status}")
    return payout_dict(p)


def link_referral(db: Session, user: User, code: str | None) -> None:
    if not code:
        return
    pp = db.scalar(select(PartnerProfile).where(PartnerProfile.referral_code == code.strip().upper()))
    if pp is not None and pp.user_id != user.id:
        user.referred_by_id = pp.user_id
