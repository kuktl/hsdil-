import csv
import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import and_, case, func, literal_column, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import CurrentUser, require_role
from app.logger import log
from app.models import (
    Coupon,
    CouponBatch,
    CustomerProfile,
    Lead,
    Payment,
    User,
    Wallet,
    WalletTransaction,
)
from app.utils import Page, pagination

router = APIRouter(prefix="/admin", tags=["Admin: Reports"])
admin_only = require_role("ADMIN")
IST_SHIFT = literal_column("interval '5 hours 30 minutes'")


def _rupees(v) -> str:
    return f"{Decimal(v or 0):.2f}"


def _count_if(cond):
    return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)


def _sum_if(cond, value):
    return func.coalesce(func.sum(case((cond, value), else_=0)), 0)


def _month(col):
    # Literal format string so SELECT and GROUP BY compile to the same expression.
    return func.to_char(col + IST_SHIFT, literal_column("'YYYY-MM'"))


def _counts_by(col):
    """Scalar subquery returning {value: count} as JSON."""
    grouped = select(col.label("k"), func.count().label("n")).group_by(col).subquery()
    return select(func.json_object_agg(grouped.c.k, grouped.c.n)).scalar_subquery()


def _wallets(aggregate):
    return select(aggregate).select_from(Wallet).scalar_subquery()


_CLAIM_CREDIT = and_(
    Wallet.kind == "COMPANY", WalletTransaction.type == "CREDIT", WalletTransaction.reference.like("claim:%")
)


@router.get("/reports/overview", summary="Dashboard home: people, profiles, cards, money, leads")
def overview(_: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    claims = (
        select(WalletTransaction.amount).join(Wallet, Wallet.id == WalletTransaction.wallet_id).where(_CLAIM_CREDIT)
    )
    paid = select(Payment.amount).where(Payment.status == "PAID")
    owing = and_(Wallet.kind == "MEDIATOR", Wallet.balance < 0)
    row = db.execute(  # one round trip for the whole dashboard
        select(
            _counts_by(User.role).label("users"),
            _counts_by(CustomerProfile.status).label("profiles"),
            _counts_by(Coupon.status).label("cards"),
            _counts_by(Lead.status).label("leads"),
            select(func.count()).select_from(claims.subquery()).scalar_subquery().label("claims_count"),
            select(func.coalesce(func.sum(claims.subquery().c.amount), 0)).scalar_subquery().label("claims_sum"),
            _wallets(_sum_if(Wallet.kind == "COMPANY", Wallet.balance)).label("company"),
            _wallets(_sum_if(Wallet.kind == "MEDIATOR", Wallet.balance)).label("deposits"),
            _wallets(_sum_if(owing, -Wallet.balance)).label("owed"),
            _wallets(_count_if(owing)).label("owing"),
            select(func.count()).select_from(paid.subquery()).scalar_subquery().label("topups_count"),
            select(func.coalesce(func.sum(paid.subquery().c.amount), 0)).scalar_subquery().label("topups_sum"),
        )
    ).one()
    users, profiles, cards, leads = (row.users or {}, row.profiles or {}, row.cards or {}, row.leads or {})
    return {
        "users": {
            "customers": users.get("CUSTOMER", 0),
            "mediators": users.get("MEDIATOR", 0),
            "admins": users.get("ADMIN", 0),
        },
        "profiles": {s: profiles.get(s, 0) for s in ("DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "HIDDEN")}
        | {"total": sum(profiles.values())},
        "cards": {s.lower(): cards.get(s, 0) for s in ("CREATED", "ASSIGNED", "DISPATCHED", "DELIVERED", "CLAIMED")}
        | {"total": sum(cards.values())},
        "money": {
            "revenueFromClaims": _rupees(row.claims_sum),
            "claimsCount": row.claims_count,
            "companyWallet": _rupees(row.company),
            "mediatorDepositsHeld": _rupees(row.deposits),
            "owedByMediators": _rupees(row.owed),
            "mediatorsOwing": int(row.owing),
            "onlineTopupsCount": row.topups_count,
            "onlineTopupsAmount": _rupees(row.topups_sum),
        },
        "leads": {s: leads.get(s, 0) for s in ("NEW", "CONTACTED", "CLOSED")} | {"total": sum(leads.values())},
    }


@router.get("/reports/monthly", summary="Month by month (India time): claims, revenue, top-ups, new people")
def monthly(months: int = Query(6, ge=1, le=24), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    today = date.today().replace(day=1)
    keys = []
    for i in range(months - 1, -1, -1):
        y, mo = divmod(today.year * 12 + today.month - 1 - i, 12)
        keys.append(f"{y:04d}-{mo + 1:02d}")
    since = datetime(int(keys[0][:4]), int(keys[0][5:]), 1, tzinfo=UTC) - timedelta(days=1)

    def by_month(when, value, *conditions, join=None):
        month = _month(when)
        query = select(
            month, func.count(), func.coalesce(func.sum(value), 0) if value is not None else literal_column("0")
        )
        if join is not None:
            query = query.join(*join)
        query = query.where(when >= since, *conditions).group_by(month)
        return {k: (n, v) for k, n, v in db.execute(query).all()}

    claims = by_month(
        WalletTransaction.created_at,
        WalletTransaction.amount,
        _CLAIM_CREDIT,
        join=(Wallet, Wallet.id == WalletTransaction.wallet_id),
    )
    topups = by_month(Payment.paid_at, Payment.amount, Payment.status == "PAID")
    customers = by_month(User.created_at, None, User.role == "CUSTOMER")
    approved = by_month(CustomerProfile.approved_at, None)
    return {
        "months": [
            {
                "month": k,
                "claims": claims.get(k, (0, 0))[0],
                "revenueFromClaims": _rupees(claims.get(k, (0, 0))[1]),
                "onlineTopups": topups.get(k, (0, 0))[0],
                "onlineTopupsAmount": _rupees(topups.get(k, (0, 0))[1]),
                "newCustomers": customers.get(k, (0, 0))[0],
                "profilesApproved": approved.get(k, (0, 0))[0],
            }
            for k in keys
        ]
    }


def _mediator_rows(db: Session, limit: int | None, offset: int):
    s = Coupon.status
    per_card = (
        select(
            Coupon.mediator_id.label("mid"),
            _count_if(s.in_(["ASSIGNED", "DISPATCHED", "DELIVERED"])).label("cards_in_hand"),
            _count_if(s == "DISPATCHED").label("dispatched"),
            _count_if(s == "DELIVERED").label("delivered"),
            _count_if(s == "CLAIMED").label("claimed"),
            _sum_if(s == "CLAIMED", CouponBatch.value).label("claimed_value"),
            func.count(func.distinct(Coupon.delivery_phone)).label("customers"),
        )
        .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
        .where(Coupon.mediator_id.is_not(None))
        .group_by(Coupon.mediator_id)
        .subquery()
    )
    query = (
        select(
            User.id,
            User.name,
            User.phone,
            User.status,
            Wallet.balance,
            func.coalesce(per_card.c.cards_in_hand, 0),
            func.coalesce(per_card.c.dispatched, 0),
            func.coalesce(per_card.c.delivered, 0),
            func.coalesce(per_card.c.claimed, 0),
            func.coalesce(per_card.c.claimed_value, 0),
            func.coalesce(per_card.c.customers, 0),
        )
        .join(Wallet, Wallet.user_id == User.id)
        .outerjoin(per_card, per_card.c.mid == User.id)
        .where(User.role == "MEDIATOR")
        .order_by(func.coalesce(per_card.c.claimed_value, 0).desc(), User.id)
    )
    if limit is not None:
        query = query.limit(limit).offset(offset)
    keys = [
        "mediatorId",
        "name",
        "phone",
        "status",
        "walletBalance",
        "cardsInHand",
        "dispatched",
        "delivered",
        "claimed",
        "claimedValue",
        "customers",
    ]
    rows = [dict(zip(keys, r, strict=False)) for r in db.execute(query).all()]
    for r in rows:
        r["walletBalance"], r["claimedValue"] = _rupees(r["walletBalance"]), _rupees(r["claimedValue"])
    return rows


@router.get("/reports/mediators", summary="Each mediator: cards, claims, value brought in, wallet (best first)")
def mediators(page: Page = Depends(pagination), _: CurrentUser = Depends(admin_only), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(User).where(User.role == "MEDIATOR")) or 0
    return {"data": _mediator_rows(db, page.limit, page.offset), "page": page.page, "limit": page.limit, "total": total}


def _csv(headers: list[str], rows) -> str:
    out = io.StringIO()
    out.write("﻿")  # BOM so Excel reads UTF-8
    w = csv.writer(out)
    w.writerow(headers)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return out.getvalue()


@router.get(
    "/exports/{what}",
    response_class=Response,
    summary="Download a CSV file for Excel (secret card codes are never included)",
    responses={200: {"content": {"text/csv": {}}}},
)
def export(
    what: Literal["profiles", "mediators", "coupons", "wallet-transactions", "payments", "leads"],
    admin: CurrentUser = Depends(admin_only),
    db: Session = Depends(get_db),
):
    if what == "profiles":
        cols = [
            "profile_code",
            "status",
            "source",
            "surname",
            "name",
            "gender",
            "date_of_birth",
            "height_cm",
            "religion",
            "caste",
            "sub_caste",
            "marital_status",
            "qualification",
            "profession",
            "annual_income",
            "current_address",
            "native_place",
            "contact_phone",
            "created_at",
            "approved_at",
        ]
        rows = db.execute(select(*[getattr(CustomerProfile, c) for c in cols]).order_by(CustomerProfile.id)).all()
        content = _csv(cols, rows)
    elif what == "mediators":
        data = _mediator_rows(db, None, 0)
        content = _csv(list(data[0].keys()) if data else ["mediatorId"], [list(d.values()) for d in data])
    elif what == "coupons":
        cols = [
            "card_no",
            "status",
            "batch",
            "discount_pct",
            "value",
            "mediator",
            "delivery_name",
            "delivery_phone",
            "dispatched_at",
            "delivered_at",
            "claimed_at",
        ]
        rows = db.execute(
            select(
                Coupon.card_no,
                Coupon.status,
                CouponBatch.name,
                CouponBatch.discount_pct,
                CouponBatch.value,
                User.name,
                Coupon.delivery_name,
                Coupon.delivery_phone,
                Coupon.dispatched_at,
                Coupon.delivered_at,
                Coupon.claimed_at,
            )
            .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
            .outerjoin(User, User.id == Coupon.mediator_id)
            .order_by(Coupon.id)
        ).all()
        content = _csv(cols, rows)
    elif what == "wallet-transactions":
        cols = ["id", "wallet", "mediator", "type", "amount", "balance_after", "reference", "note", "created_at"]
        rows = db.execute(
            select(
                WalletTransaction.id,
                Wallet.kind,
                User.name,
                WalletTransaction.type,
                WalletTransaction.amount,
                WalletTransaction.balance_after,
                WalletTransaction.reference,
                WalletTransaction.note,
                WalletTransaction.created_at,
            )
            .join(Wallet, Wallet.id == WalletTransaction.wallet_id)
            .outerjoin(User, User.id == Wallet.user_id)
            .order_by(WalletTransaction.id)
        ).all()
        content = _csv(cols, rows)
    elif what == "payments":
        cols = [
            "id",
            "mediator",
            "purpose",
            "amount",
            "status",
            "razorpay_order_id",
            "razorpay_payment_id",
            "paid_at",
            "failure_reason",
            "created_at",
        ]
        rows = db.execute(
            select(
                Payment.id,
                User.name,
                Payment.purpose,
                Payment.amount,
                Payment.status,
                Payment.razorpay_order_id,
                Payment.razorpay_payment_id,
                Payment.paid_at,
                Payment.failure_reason,
                Payment.created_at,
            )
            .join(User, User.id == Payment.mediator_id)
            .order_by(Payment.id)
        ).all()
        content = _csv(cols, rows)
    else:
        cols = ["id", "type", "status", "name", "phone", "looking_for", "best_time", "note", "created_at"]
        rows = db.execute(select(*[getattr(Lead, c) for c in cols]).order_by(Lead.id)).all()
        content = _csv(cols, rows)
    log.info("REPORTS", f"Admin #{admin.id} downloaded the {what} export")
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="haldi-{what}.csv"'},
    )
