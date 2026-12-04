"""Admin views for the membership / coupon-pack model: dashboard figures, plans and pack
prices, memberships, every mediator coupon, mediator performance and CSV exports."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from sqlalchemy import Numeric, case, cast, func, literal, literal_column, or_, select, union_all
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.errors import not_found
from app.logger import log
from app.models import (
    CouponPack,
    CustomerProfile,
    Interest,
    Lead,
    Membership,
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
from app.modules.common import CamelModel
from app.modules.membership.service import plan_dict
from app.utils import Page, pagination

router = APIRouter(prefix="/admin", tags=["Admin: Business"])
admin_only = require_role("ADMIN")
IST_SHIFT = literal_column("interval '5 hours 30 minutes'")


def _money(v) -> str:
    return f"{Decimal(v or 0):.2f}"


def _month(col):
    return func.to_char(col + IST_SHIFT, literal_column("'YYYY-MM'"))


def _scalar(query):
    return query.scalar_subquery()


# ---------- dashboard ----------


@router.get("/business/overview", summary="Dashboard home for the membership model")
def overview(_: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    now = utcnow()
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(
        hours=5, minutes=30
    )
    paid_m = select(Membership).where(Membership.status.in_(("ACTIVE", "REPLACED"))).subquery()
    row = db.execute(
        select(
            _scalar(select(func.count()).where(User.role == "CUSTOMER")).label("customers"),
            _scalar(select(func.count()).where(User.role == "MEDIATOR")).label("mediators"),
            _scalar(select(func.count()).where(CustomerProfile.status == "APPROVED")).label("live_profiles"),
            _scalar(select(func.count()).where(CustomerProfile.status == "SUBMITTED")).label("profiles_waiting"),
            _scalar(select(func.count()).where(Membership.status == "ACTIVE", Membership.ends_at > now)).label(
                "active_members"
            ),
            _scalar(select(func.count()).select_from(paid_m)).label("memberships_sold"),
            _scalar(select(func.coalesce(func.sum(paid_m.c.total), 0))).label("membership_revenue"),
            _scalar(select(func.coalesce(func.sum(paid_m.c.discount), 0))).label("discounts"),
            _scalar(select(func.coalesce(func.sum(paid_m.c.total), 0)).where(paid_m.c.starts_at >= month_start)).label(
                "membership_revenue_month"
            ),
            _scalar(select(func.coalesce(func.sum(PackOrder.total), 0)).where(PackOrder.status == "PAID")).label(
                "pack_revenue"
            ),
            _scalar(select(func.count()).select_from(PartnerCoupon)).label("codes_bought"),
            _scalar(select(func.count()).where(PartnerCoupon.status.in_(("SOLD", "REDEEMED")))).label("codes_sold"),
            _scalar(select(func.count()).where(PartnerCoupon.status == "REDEEMED")).label("codes_redeemed"),
            _scalar(
                select(func.coalesce(func.sum(PartnerLedger.amount), 0)).where(PartnerLedger.kind == "BONUS")
            ).label("bonuses"),
            _scalar(
                select(func.coalesce(func.sum(PartnerLedger.amount), 0)).where(
                    PartnerLedger.kind.in_(("BONUS", "PAYOUT", "PAYOUT_FAILED"))
                )
            ).label("bonus_owed"),
            _scalar(select(func.coalesce(func.sum(Payout.amount), 0)).where(Payout.status == "REQUESTED")).label(
                "payouts_due"
            ),
            _scalar(select(func.count()).where(Payout.status == "REQUESTED")).label("payouts_due_count"),
            _scalar(select(func.coalesce(func.sum(Payout.amount), 0)).where(Payout.status == "PAID")).label(
                "payouts_paid"
            ),
            _scalar(select(func.count()).where(PartnerProfile.kyc_status == "PENDING")).label("kyc_waiting"),
            _scalar(select(func.count()).select_from(Interest)).label("interests"),
            _scalar(select(func.count()).where(Interest.status == "ACCEPTED")).label("connections"),
            _scalar(select(func.count()).where(Lead.status == "NEW")).label("new_leads"),
        )
    ).one()
    by_plan = dict(
        db.execute(
            select(MembershipPlan.name, func.count())
            .join(Membership, Membership.plan_id == MembershipPlan.id)
            .where(Membership.status == "ACTIVE", Membership.ends_at > now)
            .group_by(MembershipPlan.name)
        ).all()
    )
    return {
        "people": {
            "customers": row.customers,
            "mediators": row.mediators,
            "liveProfiles": row.live_profiles,
            "profilesWaiting": row.profiles_waiting,
            "kycWaiting": row.kyc_waiting,
            "newLeads": row.new_leads,
        },
        "memberships": {
            "active": row.active_members,
            "activeByPlan": by_plan,
            "sold": row.memberships_sold,
            "revenue": _money(row.membership_revenue),
            "revenueThisMonth": _money(row.membership_revenue_month),
            "couponDiscounts": _money(row.discounts),
        },
        "coupons": {
            "packRevenue": _money(row.pack_revenue),
            "bought": row.codes_bought,
            "sold": row.codes_sold,
            "redeemed": row.codes_redeemed,
        },
        "payouts": {
            "bonusesEarned": _money(row.bonuses),
            "owedToMediators": _money(row.bonus_owed),
            "requested": _money(row.payouts_due),
            "requestedCount": row.payouts_due_count,
            "paid": _money(row.payouts_paid),
        },
        "matching": {"interests": row.interests, "connections": row.connections},
    }


@router.get("/business/monthly", summary="Month by month (India time)")
def monthly(months: int = Query(6, ge=1, le=24), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    today = date.today().replace(day=1)
    keys = []
    for i in range(months - 1, -1, -1):
        y, mo = divmod(today.year * 12 + today.month - 1 - i, 12)
        keys.append(f"{y:04d}-{mo + 1:02d}")
    since = datetime(int(keys[0][:4]), int(keys[0][5:]), 1, tzinfo=UTC) - timedelta(days=1)

    zero = literal(0, Numeric)

    def grouped(kind, when, *values, where=()):
        m = _month(when)
        cols = [cast(v, Numeric) for v in values] + [zero] * (3 - len(values))
        return select(literal(kind).label("kind"), m.label("month"), *cols).where(when >= since, *where).group_by(m)

    # One round trip for every figure (each grouped query used to be its own trip).
    parts = union_all(
        grouped(
            "sold",
            Membership.starts_at,
            func.count(),
            func.coalesce(func.sum(Membership.total), 0),
            func.coalesce(func.sum(Membership.discount), 0),
            where=(Membership.status.in_(("ACTIVE", "REPLACED")),),
        ),
        grouped(
            "packs",
            PackOrder.paid_at,
            func.coalesce(func.sum(PackOrder.total), 0),
            func.coalesce(func.sum(PackOrder.coupon_count), 0),
            where=(PackOrder.status == "PAID",),
        ),
        grouped("redeemed", PartnerCoupon.redeemed_at, func.count(), where=(PartnerCoupon.status == "REDEEMED",)),
        grouped(
            "bonus",
            PartnerLedger.created_at,
            func.coalesce(func.sum(PartnerLedger.amount), 0),
            where=(PartnerLedger.kind == "BONUS",),
        ),
        grouped("paid", Payout.decided_at, func.coalesce(func.sum(Payout.amount), 0), where=(Payout.status == "PAID",)),
        grouped(
            "people",
            User.created_at,
            func.sum(case((User.role == "CUSTOMER", 1), else_=0)),
            func.sum(case((User.role == "MEDIATOR", 1), else_=0)),
        ),
    )
    figures: dict[str, dict] = {}
    for kind, month, a, b, c in db.execute(parts).all():
        figures.setdefault(kind, {})[month] = (a or 0, b or 0, c or 0)
    sold, packs, redeemed = figures.get("sold", {}), figures.get("packs", {}), figures.get("redeemed", {})
    bonus, paid, people = figures.get("bonus", {}), figures.get("paid", {}), figures.get("people", {})
    out = []
    for k in keys:
        s, p = sold.get(k, (0, 0, 0)), packs.get(k, (0, 0))
        out.append(
            {
                "month": k,
                "membershipsSold": int(s[0]),
                "membershipRevenue": _money(s[1]),
                "couponDiscounts": _money(s[2]),
                "packRevenue": _money(p[0]),
                "codesBought": int(p[1]),
                "codesRedeemed": int(redeemed.get(k, (0,))[0]),
                "bonusesEarned": _money(bonus.get(k, (0,))[0]),
                "payoutsPaid": _money(paid.get(k, (0,))[0]),
                "newCustomers": int(people.get(k, (0, 0))[0] or 0),
                "newMediators": int(people.get(k, (0, 0))[1] or 0),
            }
        )
    return {"data": out}


def _mediator_rows(db: Session, limit: int | None, offset: int, q: str | None = None, user_id: int | None = None):
    now = utcnow()
    codes = (
        select(
            PartnerCoupon.mediator_id.label("mid"),
            func.count().label("bought"),
            func.sum(
                case(((PartnerCoupon.status == "AVAILABLE") & (PartnerCoupon.expires_at > now), 1), else_=0)
            ).label("stock"),
            func.sum(case((PartnerCoupon.status.in_(("SOLD", "REDEEMED")), 1), else_=0)).label("sold"),
            func.sum(case((PartnerCoupon.status == "REDEEMED", 1), else_=0)).label("redeemed"),
        )
        .group_by(PartnerCoupon.mediator_id)
        .subquery()
    )
    ledger = (
        select(
            PartnerLedger.mediator_id.label("mid"),
            func.sum(case((PartnerLedger.kind == "BONUS", PartnerLedger.amount), else_=0)).label("bonus"),
            func.sum(case((PartnerLedger.kind == "PACK", -PartnerLedger.amount), else_=0)).label("spent"),
            func.sum(
                case((PartnerLedger.kind.in_(("BONUS", "PAYOUT", "PAYOUT_FAILED")), PartnerLedger.amount), else_=0)
            ).label("withdrawable"),
        )
        .group_by(PartnerLedger.mediator_id)
        .subquery()
    )
    paid = (
        select(Payout.mediator_id.label("mid"), func.sum(Payout.amount).label("paid"))
        .where(Payout.status == "PAID")
        .group_by(Payout.mediator_id)
        .subquery()
    )
    query = (
        select(
            User.id,
            User.name,
            User.phone,
            User.status,
            PartnerProfile.kyc_status,
            PartnerProfile.business_name,
            PartnerProfile.city,
            func.coalesce(codes.c.bought, 0),
            func.coalesce(codes.c.stock, 0),
            func.coalesce(codes.c.sold, 0),
            func.coalesce(codes.c.redeemed, 0),
            func.coalesce(ledger.c.spent, 0),
            func.coalesce(ledger.c.bonus, 0),
            func.coalesce(paid.c.paid, 0),
            func.coalesce(ledger.c.withdrawable, 0),
        )
        .outerjoin(PartnerProfile, PartnerProfile.user_id == User.id)
        .outerjoin(codes, codes.c.mid == User.id)
        .outerjoin(ledger, ledger.c.mid == User.id)
        .outerjoin(paid, paid.c.mid == User.id)
        .where(User.role == "MEDIATOR")
    )
    if user_id is not None:
        query = query.where(User.id == user_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(User.name.ilike(like), User.phone.ilike(like), PartnerProfile.business_name.ilike(like))
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    query = query.order_by(func.coalesce(codes.c.sold, 0).desc(), User.id)
    if limit is not None:
        query = query.limit(limit).offset(offset)
    rows = [
        {
            "id": r[0],
            "name": r[1],
            "phone": r[2],
            "status": r[3],
            "kycStatus": r[4] or "NOT_SUBMITTED",
            "businessName": r[5],
            "city": r[6],
            "codesBought": int(r[7]),
            "inStock": int(r[8]),
            "sold": int(r[9]),
            "redeemed": int(r[10]),
            "spentOnPacks": _money(r[11]),
            "bonusEarned": _money(r[12]),
            "paidOut": _money(r[13]),
            "withdrawable": _money(r[14]),
        }
        for r in db.execute(query).all()
    ]
    return rows, total


@router.get("/business/mediators", summary="Each mediator: codes bought, sold, redeemed, bonus, payouts")
def mediators(
    q: str | None = Query(None, max_length=60),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    rows, total = _mediator_rows(db, page.limit, page.offset, q)
    return {"data": rows, "page": page.page, "limit": page.limit, "total": total}


@router.get("/business/mediators/{id}", summary="One mediator's figures")
def one_mediator(id: int, _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    rows, _total = _mediator_rows(db, 1, 0, user_id=id)
    if not rows:
        raise not_found("Mediator not found")
    pp = db.get(PartnerProfile, id)
    return {
        **rows[0],
        "partnerCode": f"MED-{id:04d}",
        "kycNote": pp.kyc_note if pp else None,
        "idProofType": pp.id_proof_type if pp else None,
        "bankLabel": f"{pp.bank_name or 'Bank'} ••••{pp.bank_account[-4:]}" if pp and pp.bank_account else None,
        "referralCode": pp.referral_code if pp else None,
    }


# ---------- plans and packs ----------


class PackOut(CamelModel):
    id: int
    name: str
    size: int
    unit_price: Decimal
    badge: str | None
    active: bool


class AdminPlanOut(CamelModel):
    code: str
    name: str
    months: int
    price: Decimal
    per_month: Decimal
    interest_limit: int | None
    contact_limit: int | None
    horoscope_limit: int | None
    features: str
    popular: bool
    coupon_discount: Decimal
    redeem_bonus: Decimal
    active: bool
    packs: list[PackOut]


class AdminPlanList(CamelModel):
    data: list[AdminPlanOut]


class PlanPatch(CamelModel):
    name: str | None = Field(None, min_length=2, max_length=30)
    months: int | None = Field(None, ge=1, le=36)
    price: Decimal | None = Field(None, ge=0, le=1_000_000, decimal_places=2)
    interest_limit: int | None = Field(None, ge=0, le=100_000, description="Send null for unlimited")
    contact_limit: int | None = Field(None, ge=0, le=100_000, description="Send null for unlimited")
    features: str | None = Field(None, min_length=2, max_length=200)
    popular: bool | None = None
    coupon_discount: Decimal | None = Field(None, ge=0, le=1_000_000, decimal_places=2)
    redeem_bonus: Decimal | None = Field(None, ge=0, le=1_000_000, decimal_places=2)
    active: bool | None = None


class PackIn(CamelModel):
    plan_code: Literal["SILVER", "GOLD", "PLATINUM"]
    name: str = Field(min_length=2, max_length=30)
    size: int = Field(ge=1, le=1000)
    unit_price: Decimal = Field(ge=0, le=1_000_000, decimal_places=2)
    badge: str | None = Field(None, max_length=20)


class PackPatch(CamelModel):
    name: str | None = Field(None, min_length=2, max_length=30)
    size: int | None = Field(None, ge=1, le=1000)
    unit_price: Decimal | None = Field(None, ge=0, le=1_000_000, decimal_places=2)
    badge: str | None = Field(None, max_length=20)
    active: bool | None = None


def _plans(db: Session) -> list[dict]:
    plans = db.scalars(select(MembershipPlan).order_by(MembershipPlan.rank)).all()
    packs = db.scalars(select(CouponPack).order_by(CouponPack.size)).all()
    return [
        {
            **plan_dict(p),
            "redeem_bonus": p.redeem_bonus,
            "active": p.active,
            "packs": [k for k in packs if k.plan_id == p.id],
        }
        for p in plans
    ]


@router.get("/plans", response_model=AdminPlanList, summary="Membership plans with their coupon packs")
def list_plans(_: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    return {"data": _plans(db)}


@router.patch("/plans/{code}", response_model=AdminPlanList, summary="Change a plan's price, limits, coupon value")
def update_plan(code: str, data: PlanPatch, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    plan = db.scalar(select(MembershipPlan).where(MembershipPlan.code == code))
    if plan is None:
        raise not_found("Plan not found")
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(plan, k, v)
    if changes.get("popular"):
        for other in db.scalars(select(MembershipPlan).where(MembershipPlan.id != plan.id)):
            other.popular = False
    db.commit()
    log.success("BUSINESS", f"Admin #{admin.id} changed plan {plan.code}: {', '.join(changes) or 'nothing'}")
    return {"data": _plans(db)}


@router.post("/packs", status_code=201, response_model=AdminPlanList, summary="Add a coupon pack")
def add_pack(data: PackIn, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    plan = db.scalar(select(MembershipPlan).where(MembershipPlan.code == data.plan_code))
    db.add(CouponPack(plan_id=plan.id, name=data.name, size=data.size, unit_price=data.unit_price, badge=data.badge))
    db.commit()
    log.success("BUSINESS", f"Admin #{admin.id} added a {data.size}-coupon {plan.name} pack")
    return {"data": _plans(db)}


@router.patch("/packs/{id}", response_model=AdminPlanList, summary="Change or switch off a coupon pack")
def update_pack(id: int, data: PackPatch, admin: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    pack = db.get(CouponPack, id)
    if pack is None:
        raise not_found("Pack not found")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(pack, k, v)
    db.commit()
    log.success("BUSINESS", f"Admin #{admin.id} changed pack #{pack.id}")
    return {"data": _plans(db)}


# ---------- memberships and coupons ----------


@router.get("/memberships", summary="Membership orders (paid, failed, waiting)")
def memberships(
    status: Literal["ACTIVE", "EXPIRED", "PENDING", "FAILED", "REPLACED"] | None = Query(None),
    q: str | None = Query(None, max_length=60, description="Name or phone"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    now = utcnow()
    query = (
        select(Membership, MembershipPlan.name, User.name, User.phone, PartnerCoupon.code, Payment)
        .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
        .join(User, User.id == Membership.user_id)
        .outerjoin(PartnerCoupon, PartnerCoupon.id == Membership.coupon_id)
        .outerjoin(
            Payment,
            (Payment.order_ref == Membership.id) & (Payment.purpose == "MEMBERSHIP") & (Payment.status == "PAID"),
        )
    )
    if status == "EXPIRED":
        query = query.where(Membership.status == "ACTIVE", Membership.ends_at <= now)
    elif status == "ACTIVE":
        query = query.where(Membership.status == "ACTIVE", Membership.ends_at > now)
    elif status:
        query = query.where(Membership.status == status)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(User.name.ilike(like), User.phone.ilike(like)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(Membership.id.desc()).limit(page.limit).offset(page.offset)).all()
    data = [
        {
            "id": m.id,
            "plan": plan,
            "customerId": m.user_id,
            "customerName": name,
            "customerPhone": phone,
            "status": "EXPIRED" if m.status == "ACTIVE" and m.ends_at and m.ends_at <= now else m.status,
            "price": _money(m.price),
            "discount": _money(m.discount),
            "gst": _money(m.gst),
            "total": _money(m.total),
            "couponCode": code,
            "startsAt": m.starts_at,
            "endsAt": m.ends_at,
            "transactionId": pay.razorpay_payment_id if pay else None,
            "createdAt": m.created_at,
        }
        for m, plan, name, phone, code, pay in rows
    ]
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


@router.get("/partner-coupons", summary="Every mediator coupon code")
def partner_coupons(
    status: Literal["AVAILABLE", "SOLD", "REDEEMED", "EXPIRED"] | None = Query(None),
    mediator_id: int | None = Query(None, alias="mediatorId"),
    q: str | None = Query(None, max_length=60, description="Code or family name / phone"),
    page: Page = Depends(pagination),
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    now = utcnow()
    buyer = User.__table__.alias("buyer")
    query = (
        select(PartnerCoupon, MembershipPlan.name, User.name, buyer.c.name)
        .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
        .join(User, User.id == PartnerCoupon.mediator_id)
        .outerjoin(buyer, buyer.c.id == PartnerCoupon.redeemed_by_id)
    )
    if status == "EXPIRED":
        query = query.where(PartnerCoupon.status.in_(("AVAILABLE", "SOLD")), PartnerCoupon.expires_at <= now)
    elif status in ("AVAILABLE", "SOLD"):
        query = query.where(PartnerCoupon.status == status, PartnerCoupon.expires_at > now)
    elif status:
        query = query.where(PartnerCoupon.status == status)
    if mediator_id:
        query = query.where(PartnerCoupon.mediator_id == mediator_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(
            or_(
                PartnerCoupon.code.ilike(like),
                PartnerCoupon.sold_to_name.ilike(like),
                PartnerCoupon.sold_to_phone.ilike(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(PartnerCoupon.id.desc()).limit(page.limit).offset(page.offset)).all()
    data = [
        {
            "id": c.id,
            "code": c.code,
            "tier": tier,
            "mediatorId": c.mediator_id,
            "mediatorName": mediator,
            "status": "EXPIRED" if c.status in ("AVAILABLE", "SOLD") and c.expires_at <= now else c.status,
            "unitCost": _money(c.unit_cost),
            "soldToName": c.sold_to_name,
            "soldToPhone": c.sold_to_phone,
            "soldPrice": _money(c.sold_price) if c.sold_price is not None else None,
            "soldAt": c.sold_at,
            "redeemedByName": redeemer,
            "redeemedAt": c.redeemed_at,
            "expiresAt": c.expires_at,
        }
        for c, tier, mediator, redeemer in rows
    ]
    return {"data": data, "page": page.page, "limit": page.limit, "total": total}


# ---------- CSV exports ----------


def _csv(headers: list[str], rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows(rows)
    return "﻿" + buf.getvalue()


@router.get(
    "/business/export/{kind}.csv",
    response_class=Response,
    summary="Download memberships, coupons, payouts or mediators as a spreadsheet",
    responses={200: {"content": {"text/csv": {}}}},
)
def export(
    kind: Literal["memberships", "coupons", "payouts", "mediators"],
    _: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    if kind == "memberships":
        rows = db.execute(
            select(
                Membership.id,
                User.name,
                User.phone,
                MembershipPlan.name,
                Membership.status,
                Membership.price,
                Membership.discount,
                Membership.gst,
                Membership.total,
                PartnerCoupon.code,
                Membership.starts_at,
                Membership.ends_at,
            )  # fmt: skip
            .join(User, User.id == Membership.user_id)
            .join(MembershipPlan, MembershipPlan.id == Membership.plan_id)
            .outerjoin(PartnerCoupon, PartnerCoupon.id == Membership.coupon_id)
            .order_by(Membership.id)
        ).all()
        body = _csv(
            [
                "id",
                "customer",
                "phone",
                "plan",
                "status",
                "price",
                "discount",
                "gst",
                "total",
                "coupon",
                "starts",
                "ends",
            ],
            rows,
        )
    elif kind == "coupons":
        rows = db.execute(
            select(
                PartnerCoupon.code,
                MembershipPlan.name,
                User.name,
                PartnerCoupon.status,
                PartnerCoupon.unit_cost,
                PartnerCoupon.sold_to_name,
                PartnerCoupon.sold_price,
                PartnerCoupon.sold_at,
                PartnerCoupon.redeemed_at,
                PartnerCoupon.expires_at,
            )  # fmt: skip
            .join(MembershipPlan, MembershipPlan.id == PartnerCoupon.plan_id)
            .join(User, User.id == PartnerCoupon.mediator_id)
            .order_by(PartnerCoupon.id)
        ).all()
        body = _csv(
            [
                "code",
                "tier",
                "mediator",
                "status",
                "cost",
                "sold_to",
                "sold_price",
                "sold_at",
                "redeemed_at",
                "expires",
            ],
            rows,
        )
    elif kind == "payouts":
        rows = db.execute(
            select(
                Payout.id,
                User.name,
                Payout.amount,
                Payout.status,
                Payout.bank_label,
                Payout.expected_on,
                Payout.utr,
                Payout.failure_reason,
                Payout.created_at,
            )  # fmt: skip
            .join(User, User.id == Payout.mediator_id)
            .order_by(Payout.id)
        ).all()
        body = _csv(["id", "mediator", "amount", "status", "bank", "expected", "utr", "failure", "requested"], rows)
    else:
        data, _total = _mediator_rows(db, None, 0)
        body = _csv(list(data[0].keys()) if data else ["id"], [list(r.values()) for r in data])
    return Response(
        content=body,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="haldi-{kind}-{date.today():%Y-%m-%d}.csv"'},
    )
