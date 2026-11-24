"""The real work behind wallets.

The money model (agreed with Haldi Matrimony, 2026-11-19):

  Mediator wallet = a DEPOSIT. It should cover the value of every unclaimed coupon the
  mediator holds ("required deposit"). Coupons are handed over free; money moves only by:

    deposit      money IN to a mediator wallet (Admin records cash/UPI now; Razorpay later)
    claim        customer claims a coupon -> its value moves mediator wallet -> COMPANY wallet.
                 Never refused: if the deposit isn't enough the mediator goes below 0 (owes).
    withdrawal   mediator takes out SPARE money (above what their coupons need), or Admin
                 takes company earnings out to the bank.

  A mediator who owes (balance below 0) gets no new coupons until it's cleared.

Rules every movement follows:
  - The wallet row is locked first (SELECT ... FOR UPDATE), so movements on one wallet
    happen one after another, never at the same moment.
  - Every movement writes one wallet_transactions row with the balance after it.
  - The same reference ("claim:45", "withdrawal:7") can't move money twice.

Functions ending in _tx don't commit: the caller commits, so the money and the thing
that caused it are saved together or not at all.
"""

import secrets
from decimal import Decimal

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.errors import conflict, not_found
from app.logger import log
from app.models import Coupon, CouponBatch, User, Wallet, WalletTransaction, Withdrawal, utcnow
from app.modules.notifications.service import notify, notify_admins

ZERO = Decimal("0.00")
# Coupons a mediator is still responsible for (not yet claimed): their deposit must cover these.
HELD_STATUSES = ("ASSIGNED", "DISPATCHED", "DELIVERED")


# ===========================================================================
# Finding wallets
# ===========================================================================

def _mediator_wallet(db: Session, user_id: int, lock: bool = False) -> Wallet:
    query = select(Wallet).where(Wallet.user_id == user_id, Wallet.kind == "MEDIATOR")
    wallet = db.scalar(query.with_for_update() if lock else query)
    if wallet is None:
        raise not_found("Wallet not found")
    return wallet


def _company_wallet(db: Session, lock: bool = False) -> Wallet:
    query = select(Wallet).where(Wallet.kind == "COMPANY")
    wallet = db.scalar(query.with_for_update() if lock else query)
    if wallet is None:
        raise RuntimeError("The company wallet is missing: run the migrations (alembic upgrade head)")
    return wallet


def get_mediator(db: Session, mediator_id: int) -> User:
    user = db.get(User, mediator_id)
    if user is None or user.role != "MEDIATOR":
        raise not_found("Mediator not found")
    return user


def _who(wallet: Wallet) -> str:
    return "the company wallet" if wallet.kind == "COMPANY" else f"mediator #{wallet.user_id}'s wallet"


# ===========================================================================
# Moving money (the wallet must already be locked by the caller)
# ===========================================================================

def _move(db: Session, wallet: Wallet, kind: str, amount: Decimal, reference: str,
          note: str | None, allow_negative: bool = False) -> WalletTransaction:
    if amount <= 0:
        raise ValueError("amount must be more than 0")  # a bug in the caller, not user input

    # Already done? (the app retried, or a payment message arrived twice)
    earlier = db.scalar(select(WalletTransaction).where(
        WalletTransaction.wallet_id == wallet.id, WalletTransaction.reference == reference))
    if earlier is not None:
        if earlier.type == kind and earlier.amount == amount:
            log.info("WALLET", f"{reference} was already recorded for {_who(wallet)}. Not repeating it.")
            return earlier
        raise conflict(f"Reference {reference} was already used for a different wallet entry")

    new_balance = wallet.balance + amount if kind == "CREDIT" else wallet.balance - amount
    if new_balance < 0 and not allow_negative:
        log.warn("WALLET", f"Not enough balance in {_who(wallet)}: has ₹{wallet.balance}, needs ₹{amount} ({reference})")
        raise conflict(f"Not enough wallet balance: ₹{wallet.balance} available, ₹{amount} needed")

    wallet.balance = new_balance
    entry = WalletTransaction(wallet_id=wallet.id, type=kind, amount=amount,
                              balance_after=new_balance, reference=reference, note=note)
    db.add(entry)
    db.flush()  # sends the INSERT now, so entry.id is known

    verb = "added to" if kind == "CREDIT" else "taken from"
    owes = f"  (now owes ₹{-new_balance})" if new_balance < 0 else ""
    log.success("WALLET", f"₹{amount} {verb} {_who(wallet)} ({reference}). New balance ₹{new_balance}{owes}")
    return entry


def credit_tx(db: Session, user_id: int, amount: Decimal, reference: str,
              note: str | None = None) -> WalletTransaction:
    """Money IN to a mediator wallet. Doesn't commit."""
    return _move(db, _mediator_wallet(db, user_id, lock=True), "CREDIT", amount, reference, note)


def debit_tx(db: Session, user_id: int, amount: Decimal, reference: str,
             note: str | None = None) -> WalletTransaction:
    """Money OUT of a mediator wallet, never below 0 (409 if not enough). Doesn't commit."""
    return _move(db, _mediator_wallet(db, user_id, lock=True), "DEBIT", amount, reference, note)


def claim_transfer_tx(db: Session, mediator_id: int, amount: Decimal, coupon_id: int,
                      coupon_code: str) -> tuple[WalletTransaction, WalletTransaction]:
    """A customer claimed a coupon: its value moves from the mediator's wallet to the
    company wallet. Never refused for lack of money: the mediator may go below 0 (owes).
    Doesn't commit: the claim step commits it together with the coupon becoming CLAIMED."""
    reference, note = f"claim:{coupon_id}", f"Coupon {coupon_code} claimed"
    out = _move(db, _mediator_wallet(db, mediator_id, lock=True), "DEBIT", amount, reference, note,
                allow_negative=True)
    into = _move(db, _company_wallet(db, lock=True), "CREDIT", amount, reference,
                 f"{note} (from mediator #{mediator_id})")
    return out, into


def record_deposit(db: Session, admin_id: int, mediator_id: int, amount: Decimal, note: str) -> dict:
    """Admin records money a mediator paid outside the app (cash, UPI, bank transfer)."""
    mediator = get_mediator(db, mediator_id)
    reference = f"deposit:{secrets.token_hex(6)}"
    _move(db, _mediator_wallet(db, mediator_id, lock=True), "CREDIT", amount, reference,
          f"{note} (recorded by admin #{admin_id})")
    notify(db, mediator_id, "WALLET_DEPOSIT", "Deposit received", f"₹{amount} was added to your wallet ({note}).")
    db.commit()
    log.success("WALLET", f"Admin #{admin_id} recorded a ₹{amount} deposit from {mediator.name}")
    return wallet_summary(db, mediator_id)


# ===========================================================================
# Required deposit
# ===========================================================================

def _held_coupons(db: Session) -> Select:
    """Per mediator: how many unclaimed, unexpired coupons they hold, and their total value."""
    return (select(Coupon.mediator_id.label("mediator_id"),
                   func.count(Coupon.id).label("coupons_held"),
                   func.coalesce(func.sum(CouponBatch.value), 0).label("required"))
            .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
            .where(Coupon.status.in_(HELD_STATUSES), CouponBatch.expires_at > utcnow())
            .group_by(Coupon.mediator_id))


def _required(db: Session, mediator_id: int) -> tuple[int, Decimal]:
    row = db.execute(_held_coupons(db).where(Coupon.mediator_id == mediator_id)).mappings().first()
    return (row["coupons_held"], Decimal(row["required"])) if row else (0, ZERO)


def mediator_owes(db: Session, mediator_id: int) -> Decimal:
    """How much the mediator owes the company (0 if their balance isn't below 0)."""
    wallet = _mediator_wallet(db, mediator_id)
    return -wallet.balance if wallet.balance < 0 else ZERO


# ===========================================================================
# Reading wallets
# ===========================================================================

def _sum_of(kind: str):
    return func.coalesce(func.sum(case((WalletTransaction.type == kind, WalletTransaction.amount), else_=0)), 0)


def _totals(db: Session, wallet_id: int) -> dict:
    row = db.execute(
        select(_sum_of("CREDIT").label("total_credited"), _sum_of("DEBIT").label("total_debited"),
               func.count(WalletTransaction.id).label("transactions"),
               func.max(WalletTransaction.created_at).label("last_activity_at"))
        .where(WalletTransaction.wallet_id == wallet_id)
    ).mappings().one()
    return {"total_credited": Decimal(row["total_credited"]), "total_debited": Decimal(row["total_debited"]),
            "transactions": row["transactions"], "last_activity_at": row["last_activity_at"]}


def wallet_summary(db: Session, user_id: int) -> dict:
    """The mediator's wallet screen: balance, what their coupons need, and what to do."""
    wallet = _mediator_wallet(db, user_id)
    held, required = _required(db, user_id)
    balance = wallet.balance
    owes = -balance if balance < 0 else ZERO
    shortfall = max(required - balance, ZERO)
    spare = max(balance - required, ZERO)
    if owes > 0:
        message = f"You owe ₹{owes}. Add money to clear it; new coupons are paused until then."
    elif shortfall > 0:
        message = f"Add ₹{shortfall} so your deposit covers the {held} coupon{'' if held == 1 else 's'} you hold."
    else:
        message = "Your deposit covers all the coupons you hold."
    return {"balance": balance, "coupons_held": held, "required_deposit": required,
            "shortfall": shortfall, "spare": spare, "owes": owes,
            "can_receive_coupons": owes == 0, "message": message, **_totals(db, wallet.id)}


def company_summary(db: Session) -> dict:
    wallet = _company_wallet(db)
    return {"balance": wallet.balance, **_totals(db, wallet.id)}


def _list(db: Session, wallet_id: int, kind: str | None, limit: int, offset: int):
    query = select(WalletTransaction).where(WalletTransaction.wallet_id == wallet_id)
    if kind:
        query = query.where(WalletTransaction.type == kind)
    rows = db.scalars(query.order_by(WalletTransaction.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return list(rows), total


def list_transactions(db: Session, user_id: int, kind: str | None, limit: int, offset: int):
    """A mediator's statement, newest first."""
    return _list(db, _mediator_wallet(db, user_id).id, kind, limit, offset)


def list_company_transactions(db: Session, kind: str | None, limit: int, offset: int):
    return _list(db, _company_wallet(db).id, kind, limit, offset)


def admin_overview(db: Session) -> dict:
    """Everything together, for the Admin dashboard."""
    held = _held_coupons(db).subquery()
    m = db.execute(
        select(func.count(Wallet.id).label("wallets"),
               func.coalesce(func.sum(Wallet.balance), 0).label("deposits_held"),
               func.coalesce(func.sum(case((Wallet.balance < 0, -Wallet.balance), else_=0)), 0).label("owed_total"),
               func.coalesce(func.sum(case((Wallet.balance < 0, 1), else_=0)), 0).label("owing"),
               func.coalesce(func.sum(case((and_(Wallet.balance >= 0, Wallet.balance < held.c.required), 1), else_=0)), 0)
               .label("short"))
        .outerjoin(held, held.c.mediator_id == Wallet.user_id)
        .where(Wallet.kind == "MEDIATOR")
    ).mappings().one()
    pending = db.execute(select(func.count(Withdrawal.id), func.coalesce(func.sum(Withdrawal.amount), 0))
                         .where(Withdrawal.status == "PENDING")).one()
    return {"company_balance": _company_wallet(db).balance,
            "mediator_wallets": m["wallets"], "mediator_deposits_held": Decimal(m["deposits_held"]),
            "mediators_owing": int(m["owing"]), "total_owed": Decimal(m["owed_total"]),
            "mediators_short": int(m["short"]),
            "pending_withdrawals": pending[0], "pending_withdrawals_amount": Decimal(pending[1])}


def attention_list(db: Session, limit: int, offset: int) -> tuple[list[dict], int]:
    """Mediators who owe money or whose deposit doesn't cover their coupons, worst first."""
    held = _held_coupons(db).subquery()
    required = func.coalesce(held.c.required, 0)
    query = (select(User.id.label("mediator_id"), User.name, User.phone, Wallet.balance,
                    func.coalesce(held.c.coupons_held, 0).label("coupons_held"),
                    required.label("required_deposit"), (required - Wallet.balance).label("shortfall"))
             .join(Wallet, Wallet.user_id == User.id)
             .outerjoin(held, held.c.mediator_id == User.id)
             .where(Wallet.kind == "MEDIATOR", or_(Wallet.balance < 0, Wallet.balance < required)))
    rows = db.execute(query.order_by((required - Wallet.balance).desc()).limit(limit).offset(offset)).mappings().all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    data = [{**r, "owes": -r["balance"] if r["balance"] < 0 else ZERO} for r in rows]
    return data, total


# ===========================================================================
# Withdrawals
# ===========================================================================

def request_withdrawal(db: Session, mediator_id: int, amount: Decimal, pay_to: str) -> Withdrawal:
    """Mediator asks to take out spare money. The amount is held at once (so it can't be
    spent twice); Admin then pays it and marks it PAID, or rejects it and it comes back."""
    wallet = _mediator_wallet(db, mediator_id, lock=True)
    _, required = _required(db, mediator_id)
    spare = max(wallet.balance - required, ZERO)
    if amount > spare:
        raise conflict(f"You can withdraw up to ₹{spare}: your coupons need ₹{required} of your "
                       f"₹{wallet.balance} balance")
    w = Withdrawal(wallet_id=wallet.id, amount=amount, status="PENDING", pay_to=pay_to, requested_by_id=mediator_id)
    db.add(w)
    db.flush()
    _move(db, wallet, "DEBIT", amount, f"withdrawal:{w.id}", f"Withdrawal to {pay_to} (waiting for Admin)")
    notify_admins(db, "WITHDRAWAL_REQUESTED", "Withdrawal to approve",
                  f"Mediator #{mediator_id} asked to withdraw ₹{amount} to {pay_to}.")
    db.commit()
    log.success("WALLET", f"Mediator #{mediator_id} asked to withdraw ₹{amount} (withdrawal #{w.id}, waiting for Admin)")
    return w


def company_withdrawal(db: Session, admin_id: int, amount: Decimal, pay_to: str, note: str | None) -> Withdrawal:
    """Admin takes company earnings out to the bank. Recorded as paid straight away."""
    wallet = _company_wallet(db, lock=True)
    if amount > wallet.balance:
        raise conflict(f"The company wallet has ₹{wallet.balance}; can't withdraw ₹{amount}")
    w = Withdrawal(wallet_id=wallet.id, amount=amount, status="PAID", pay_to=pay_to, requested_by_id=admin_id,
                   decided_by_id=admin_id, decided_at=utcnow(), decision_note=note)
    db.add(w)
    db.flush()
    _move(db, wallet, "DEBIT", amount, f"withdrawal:{w.id}", f"Withdrawn to {pay_to} by admin #{admin_id}")
    db.commit()
    log.success("WALLET", f"Admin #{admin_id} withdrew ₹{amount} from the company wallet (withdrawal #{w.id})")
    return w


def decide_withdrawal(db: Session, admin_id: int, withdrawal_id: int, paid: bool, note: str) -> Withdrawal:
    """Admin marks a mediator's withdrawal as PAID (after paying them) or REJECTED (money goes back)."""
    w = db.scalar(select(Withdrawal).where(Withdrawal.id == withdrawal_id).with_for_update())
    if w is None:
        raise not_found("Withdrawal not found")
    if w.status != "PENDING":
        raise conflict(f"This withdrawal is already {w.status.lower()}")
    w.status = "PAID" if paid else "REJECTED"
    w.decided_by_id, w.decided_at, w.decision_note = admin_id, utcnow(), note
    if not paid:
        wallet = db.scalar(select(Wallet).where(Wallet.id == w.wallet_id).with_for_update())
        _move(db, wallet, "CREDIT", w.amount, f"withdrawal-returned:{w.id}", f"Withdrawal #{w.id} rejected: {note}")
    owner = db.scalar(select(Wallet.user_id).where(Wallet.id == w.wallet_id))
    if owner is not None:
        notify(db, owner, f"WITHDRAWAL_{w.status}",
               "Withdrawal paid" if paid else "Withdrawal rejected",
               f"₹{w.amount} was sent to {w.pay_to} ({note})." if paid
               else f"₹{w.amount} is back in your wallet. Reason: {note}")
    db.commit()
    log.success("WALLET", f"Admin #{admin_id} marked withdrawal #{w.id} (₹{w.amount}) as {w.status}")
    return w


def withdrawal_dict(db: Session, withdrawal_id: int) -> dict:
    data, _ = list_withdrawals(db, status=None, mediator_id=None, limit=1, offset=0, only_id=withdrawal_id)
    if not data:
        raise not_found("Withdrawal not found")
    return data[0]


def list_withdrawals(db: Session, *, status: str | None, mediator_id: int | None,
                     limit: int, offset: int, only_id: int | None = None) -> tuple[list[dict], int]:
    query = (select(Withdrawal, Wallet.kind, Wallet.user_id, User.name)
             .join(Wallet, Wallet.id == Withdrawal.wallet_id)
             .outerjoin(User, User.id == Wallet.user_id))
    if only_id:
        query = query.where(Withdrawal.id == only_id)
    if status:
        query = query.where(Withdrawal.status == status)
    if mediator_id:
        query = query.where(Wallet.user_id == mediator_id)
    rows = db.execute(query.order_by(Withdrawal.id.desc()).limit(limit).offset(offset)).all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    data = [{"id": w.id, "wallet": kind, "mediator_id": uid, "mediator_name": name, "amount": w.amount,
             "status": w.status, "pay_to": w.pay_to, "decision_note": w.decision_note,
             "decided_at": w.decided_at, "created_at": w.created_at} for w, kind, uid, name in rows]
    return data, total


def send_reminders(db: Session, admin_id: int) -> int:
    """Reminds every mediator who owes money or whose deposit doesn't cover their cards.
    (Admin presses a button now; later this can run by itself every morning.)"""
    rows, _ = attention_list(db, limit=10_000, offset=0)
    for r in rows:
        if r["owes"] > 0:
            title, body = "Please clear your balance", f"You owe ₹{r['owes']}. New cards are paused until it's cleared."
        else:
            title, body = "Top up your deposit", (f"Add ₹{r['shortfall']} so your deposit covers the "
                                                 f"{r['coupons_held']} card(s) you hold.")
        notify(db, r["mediator_id"], "LOW_DEPOSIT", title, body)
    db.commit()
    log.info("WALLET", f"Admin #{admin_id} sent deposit reminders to {len(rows)} mediator(s)")
    return len(rows)
