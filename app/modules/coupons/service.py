"""The real work behind coupons: batches, cards, printing, assigning, dispatch, delivery, claims."""

import csv
import io
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import Select, and_, case, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import AppError, bad_request, conflict, not_found
from app.logger import log, mask_phone
from app.models import Coupon, CouponBatch, User, utcnow
from app.modules.coupons.schemas import CreateBatchIn
from app.modules.notifications.service import notify
from app.modules.wallet.service import claim_transfer_tx, mediator_owes, wallet_summary
from app.utils import generate_coupon_code, is_duplicate_error

IST = timezone(timedelta(hours=5, minutes=30))


def _is_expired(expires_at: datetime) -> bool:
    return expires_at <= utcnow()


def _count_if(condition):
    """SQL: how many rows match this condition (0 if none)."""
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


# How many coupons are in each status. Used by the admin batch screens.
_STATUS_COUNTS = [
    func.count(Coupon.id).label("total"),
    _count_if(Coupon.status == "CREATED").label("created"),
    _count_if(Coupon.status == "ASSIGNED").label("assigned"),
    _count_if(Coupon.status == "DISPATCHED").label("dispatched"),
    _count_if(Coupon.status == "DELIVERED").label("delivered"),
    _count_if(Coupon.status == "CLAIMED").label("claimed"),
]


def _counts(row) -> dict:
    return {k: int(row[k]) for k in ("total", "created", "assigned", "dispatched", "delivered", "claimed")}


def _batch_dict(batch: CouponBatch, counts: dict) -> dict:
    return {
        "id": batch.id, "name": batch.name, "value": batch.value, "price": batch.price,
        "discount_pct": batch.discount_pct, "expires_at": batch.expires_at,
        "created_by_id": batch.created_by_id, "created_at": batch.created_at,
        "expired": _is_expired(batch.expires_at), "counts": counts,
        "card_numbers": f"{card_no(batch.id, 1)} to {card_no(batch.id, counts['total'])}" if counts["total"] else None,
        "export_count": batch.export_count, "last_exported_at": batch.last_exported_at, "printed_at": batch.printed_at,
    }


# ===========================================================================
# Card numbers: printed on the front of each card, e.g. B12-00047 = batch 12, card 47
# ===========================================================================

def card_no(batch_id: int, n: int) -> str:
    return f"B{batch_id}-{n:05d}"


def parse_card_no(value: str) -> tuple[int, int]:
    """'b12-47', 'B12-00047' -> (12, 47). Raises 400 if it isn't a card number."""
    m = re.fullmatch(r"B(\d{1,6})-?(\d{1,5})", value.strip().upper().replace(" ", ""))
    if not m or int(m.group(2)) == 0:
        raise bad_request(f"{value!r} isn't a card number. Card numbers look like B12-00047.")
    return int(m.group(1)), int(m.group(2))


def normalise_card_no(value: str) -> str:
    return card_no(*parse_card_no(value))


# ===========================================================================
# Batches (Admin)
# ===========================================================================

def create_batch(db: Session, data: CreateBatchIn, admin_id: int) -> dict:
    batch = CouponBatch(name=data.name, value=data.value, price=data.price,
                        discount_pct=data.discount_pct, expires_at=data.expires_at, created_by_id=admin_id)
    db.add(batch)
    db.commit()
    log.success("COUPONS", f'Batch #{batch.id} "{data.name}" created by admin #{admin_id}: value ₹{data.value}, '
                           f"price ₹{data.price}, {data.discount_pct}% off, expires {data.expires_at:%Y-%m-%d}")
    return get_batch(db, batch.id)


def get_batch(db: Session, batch_id: int) -> dict:
    batch = db.get(CouponBatch, batch_id, populate_existing=True)
    if batch is None:
        raise not_found("Batch not found")
    row = db.execute(select(*_STATUS_COUNTS).where(Coupon.batch_id == batch_id)).mappings().one()
    return _batch_dict(batch, _counts(row))


def list_batches(db: Session, limit: int, offset: int) -> tuple[list[dict], int]:
    rows = db.execute(
        select(CouponBatch, *_STATUS_COUNTS)
        .outerjoin(Coupon, Coupon.batch_id == CouponBatch.id)
        .group_by(CouponBatch.id)
        .order_by(CouponBatch.created_at.desc(), CouponBatch.id.desc())
        .limit(limit).offset(offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(CouponBatch)) or 0
    return [_batch_dict(r[0], _counts(r._mapping)) for r in rows], total


def generate_coupons(db: Session, batch_id: int, count: int) -> dict:
    """Creates "count" new cards in a batch: each gets the next card number (printed on
    the front) and a random secret code (under the scratch layer). All or nothing: if
    anything fails, no cards are saved."""
    if get_batch(db, batch_id)["expired"]:
        raise bad_request("This batch has expired. Create a new batch instead.")

    CHUNK = 500  # insert in groups so one SQL statement doesn't get huge
    try:
        # Lock the batch so two "generate" requests can't hand out the same card numbers.
        db.execute(select(CouponBatch.id).where(CouponBatch.id == batch_id).with_for_update())
        next_n = (db.scalar(select(func.count()).select_from(Coupon).where(Coupon.batch_id == batch_id)) or 0) + 1
        if next_n + count - 1 > 99_999:
            raise bad_request("A batch can hold at most 99,999 cards. Create a new batch.")
        done = 0
        while done < count:
            size = min(CHUNK, count - done)
            numbers = [card_no(batch_id, next_n + done + i) for i in range(size)]
            # A clash with an existing code is astronomically unlikely, but if the
            # unique index ever rejects one, we simply make fresh codes and retry.
            for attempt in range(1, 6):
                codes: set[str] = set()
                while len(codes) < size:
                    codes.add(generate_coupon_code())
                try:
                    with db.begin_nested():  # a "savepoint": a retry undoes only this chunk
                        db.execute(insert(Coupon), [{"batch_id": batch_id, "card_no": no, "code": code}
                                                    for no, code in zip(numbers, codes)])
                    break
                except IntegrityError as e:
                    if not is_duplicate_error(e) or attempt == 5:
                        raise
                    log.warn("COUPONS", f"Random code clashed with an existing one (very rare). Retrying, attempt {attempt + 1}")
            done += size
        db.commit()
    except Exception:
        db.rollback()
        raise

    result = get_batch(db, batch_id)
    c = result["counts"]
    log.success("COUPONS", f"Generated {count} new cards in batch #{batch_id} "
                           f"({card_no(batch_id, next_n)} to {card_no(batch_id, next_n + count - 1)}). "
                           f"Batch now has {c['total']} cards ({c['created']} unassigned)")
    return result


# ===========================================================================
# Printing (Admin)
# ===========================================================================

def print_file(db: Session, admin_id: int, batch_id: int) -> tuple[str, str]:
    """The file for the printing company: one row per card with its card number (front)
    and secret code (under the scratch layer). Every download is counted and logged,
    because this file holds every secret code of the batch."""
    batch = db.get(CouponBatch, batch_id)
    if batch is None:
        raise not_found("Batch not found")
    rows = db.execute(select(Coupon.card_no, Coupon.code).where(Coupon.batch_id == batch_id)
                      .order_by(Coupon.card_no)).all()
    if not rows:
        raise bad_request("This batch has no cards yet. Generate them first.")

    valid_until = batch.expires_at.astimezone(IST).strftime("%d %b %Y")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["card_no", "secret_code", "discount", "valid_until", "batch"])
    for no, code in rows:
        writer.writerow([no, code, f"{batch.discount_pct}% OFF", valid_until, batch.name])

    batch.export_count += 1
    batch.last_exported_at, batch.last_exported_by_id = utcnow(), admin_id
    db.commit()
    log.warn("COUPONS", f"Admin #{admin_id} downloaded the print file of batch #{batch_id} ({len(rows)} cards, "
                        f"with secret codes). Download #{batch.export_count} of this batch")
    return f"haldi-batch-{batch_id}-print-file.csv", out.getvalue()


def mark_printed(db: Session, admin_id: int, batch_id: int) -> dict:
    batch = db.get(CouponBatch, batch_id)
    if batch is None:
        raise not_found("Batch not found")
    if batch.export_count == 0:
        raise conflict("Download the print file first: the printer needs it to print the cards.")
    if batch.printed_at is None:
        batch.printed_at = utcnow()
        db.commit()
        log.success("COUPONS", f"Admin #{admin_id} confirmed the printed cards of batch #{batch_id} arrived")
    return get_batch(db, batch_id)


# ===========================================================================
# Assigning coupons to a Mediator
# ===========================================================================

def _range_numbers(batch_id: int, from_card: str, to_card: str) -> list[str]:
    (b1, n1), (b2, n2) = parse_card_no(from_card), parse_card_no(to_card)
    if b1 != batch_id or b2 != batch_id:
        raise bad_request(f"Both card numbers must belong to this batch (they start with B{batch_id}-)")
    if n2 < n1:
        raise bad_request("The last card number must come after the first")
    if n2 - n1 + 1 > 5000:
        raise bad_request("At most 5000 cards at a time")
    return [card_no(batch_id, n) for n in range(n1, n2 + 1)]


def assign_coupons_tx(db: Session, batch_id: int, mediator_id: int, count: int | None = None,
                      from_card: str | None = None, to_card: str | None = None) -> list[str]:
    """Gives cards of a batch to a mediator, either the exact physical pack
    (from_card..to_card, e.g. B12-00001 to B12-00050) or simply the next "count"
    unassigned cards. Returns the card numbers. Does NOT commit: the caller commits.

    The rows are locked (SELECT ... FOR UPDATE), so two assignments running at the
    same moment can never hand the same card to two mediators.
    """
    if from_card is not None:
        wanted = _range_numbers(batch_id, from_card, to_card)
        rows = db.execute(select(Coupon.id, Coupon.card_no, Coupon.status)
                          .where(Coupon.batch_id == batch_id, Coupon.card_no.in_(wanted))
                          .order_by(Coupon.card_no).with_for_update()).all()
        found = {r.card_no for r in rows}
        missing = [n for n in wanted if n not in found]
        if missing:
            raise conflict(f"{len(missing)} of these cards don't exist yet (first: {missing[0]}). Generate more first.")
        taken = [r.card_no for r in rows if r.status != "CREATED"]
        if taken:
            raise conflict(f"{len(taken)} of these cards were already given out (first: {taken[0]}). "
                           "Check the pack's card numbers.")
        ids, numbers = [r.id for r in rows], [r.card_no for r in rows]
    else:
        rows = db.execute(select(Coupon.id, Coupon.card_no)
                          .where(Coupon.batch_id == batch_id, Coupon.status == "CREATED")
                          .order_by(Coupon.card_no).limit(count).with_for_update()).all()
        if len(rows) < count:
            raise conflict(f"Only {len(rows)} unassigned cards left in this batch. Generate more first.")
        ids, numbers = [r.id for r in rows], [r.card_no for r in rows]

    db.execute(
        update(Coupon).where(Coupon.id.in_(ids))
        .values(status="ASSIGNED", mediator_id=mediator_id, assigned_at=utcnow())
    )
    return numbers


def assign_to_mediator(db: Session, batch_id: int, mediator_id: int, count: int | None = None,
                       from_card: str | None = None, to_card: str | None = None) -> dict:
    """Admin hands a pack of printed cards to a mediator and records exactly which ones."""
    if get_batch(db, batch_id)["expired"]:
        raise bad_request("This batch has expired")

    mediator = db.get(User, mediator_id)
    if mediator is None or mediator.role != "MEDIATOR":
        raise not_found("Mediator not found")
    if mediator.status != "ACTIVE":
        raise bad_request("This mediator is blocked")
    owes = mediator_owes(db, mediator_id)
    if owes > 0:
        log.warn("COUPONS", f"Not assigning coupons to {mediator.name}: they owe ₹{owes}")
        raise conflict(f"{mediator.name} owes ₹{owes}. New coupons are paused until it's cleared.")

    try:
        numbers = assign_coupons_tx(db, batch_id, mediator_id, count, from_card, to_card)
        db.commit()
    except AppError as e:
        db.rollback()
        log.warn("COUPONS", f"Could not give cards of batch #{batch_id} to {mediator.name}: {e.message}")
        raise

    after = get_batch(db, batch_id)
    log.success("COUPONS", f"Gave {len(numbers)} cards ({numbers[0]} to {numbers[-1]}) to mediator {mediator.name} "
                           f"(user #{mediator_id}). {after['counts']['created']} left unassigned in batch #{batch_id}")
    return {"assigned": len(numbers), "first_card": numbers[0], "last_card": numbers[-1], "batch": after}


# ===========================================================================
# Listing coupons
# ===========================================================================

# Columns shown in every coupon list, with the batch details the app needs.
_COUPON_COLUMNS = [
    Coupon.id, Coupon.card_no, Coupon.code, Coupon.status, Coupon.batch_id,
    CouponBatch.name.label("batch_name"), CouponBatch.value, CouponBatch.discount_pct, CouponBatch.expires_at,
    Coupon.mediator_id, Coupon.customer_id,
    Coupon.delivery_name, Coupon.delivery_phone, Coupon.delivery_address,
    Coupon.assigned_at, Coupon.dispatched_at, Coupon.delivered_at, Coupon.claimed_at, Coupon.created_at,
]


def _with_expired(row, hide_code: bool = False) -> dict:
    """Adds "expired" (a claimed card is never shown as expired). hide_code removes the
    secret code: mediators must never see it, only the card number."""
    c = dict(row)
    c["expired"] = c["status"] != "CLAIMED" and _is_expired(c["expires_at"])
    if hide_code:
        c["code"] = None
    return c


def _page(db: Session, query: Select, limit: int, offset: int,
          hide_code: bool = False) -> tuple[list[dict], int]:
    rows = db.execute(query.order_by(Coupon.id.desc()).limit(limit).offset(offset)).mappings().all()
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    return [_with_expired(r, hide_code) for r in rows], total


def list_coupons(db: Session, *, status: str | None, batch_id: int | None, mediator_id: int | None,
                 code: str | None, limit: int, offset: int, card: str | None = None) -> tuple[list[dict], int]:
    """Admin search over all cards (Admins see the secret codes)."""
    conditions = []
    if card:
        conditions.append(Coupon.card_no == normalise_card_no(card))
    if status:
        conditions.append(Coupon.status == status)
    if batch_id:
        conditions.append(Coupon.batch_id == batch_id)
    if mediator_id:
        conditions.append(Coupon.mediator_id == mediator_id)
    if code:
        conditions.append(Coupon.code.contains(code, autoescape=True))

    query = (
        select(*_COUPON_COLUMNS, User.name.label("mediator_name"))
        .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
        .outerjoin(User, User.id == Coupon.mediator_id)
        .where(*conditions)
    )
    return _page(db, query, limit, offset)


# ===========================================================================
# Mediator: their coupons, dispatch, delivery
# ===========================================================================

def list_mediator_coupons(db: Session, mediator_id: int, status: str | None,
                          limit: int, offset: int, card: str | None = None) -> tuple[list[dict], int]:
    """The mediator's own cards (secret codes hidden). "AVAILABLE" = in hand and not
    expired: what the "dispatch" screen offers. card = look up one card number."""
    conditions = [Coupon.mediator_id == mediator_id]
    if card:
        conditions.append(Coupon.card_no == normalise_card_no(card))
    if status == "AVAILABLE":
        conditions += [Coupon.status == "ASSIGNED", CouponBatch.expires_at > utcnow()]
    elif status:
        conditions.append(Coupon.status == status)

    query = select(*_COUPON_COLUMNS).join(CouponBatch, CouponBatch.id == Coupon.batch_id).where(*conditions)
    return _page(db, query, limit, offset, hide_code=True)


def mediator_summary(db: Session, mediator_id: int) -> dict:
    """Numbers for the mediator's home screen."""
    not_expired = CouponBatch.expires_at > utcnow()
    row = db.execute(
        select(
            _count_if(and_(Coupon.status == "ASSIGNED", not_expired)).label("available"),
            _count_if(and_(Coupon.status == "DISPATCHED", not_expired)).label("dispatched"),
            _count_if(and_(Coupon.status == "DELIVERED", not_expired)).label("delivered"),
            _count_if(Coupon.status == "CLAIMED").label("claimed"),
            _count_if(and_(Coupon.status.in_(["ASSIGNED", "DISPATCHED", "DELIVERED"]), ~not_expired)).label("expired"),
        )
        .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
        .where(Coupon.mediator_id == mediator_id)
    ).mappings().one()
    return {k: int(v) for k, v in row.items()}


def _lock_mediator_coupon(db: Session, mediator_id: int, card: str) -> dict:
    row = db.execute(
        select(*_COUPON_COLUMNS)
        .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
        .where(Coupon.card_no == normalise_card_no(card), Coupon.mediator_id == mediator_id)
        .with_for_update(of=Coupon)  # lock this coupon until we're done
    ).mappings().first()
    # Same message whether the coupon doesn't exist or belongs to someone else,
    # so mediators can't probe other mediators' coupons.
    if row is None:
        raise not_found("Card not found among your cards. Check the card number.")
    return dict(row)


def dispatch_coupon(db: Session, mediator_id: int, card: str,
                    name: str, phone: str, address: str) -> dict:
    """The mediator sends a physical scratch card to a customer: ASSIGNED -> DISPATCHED.

    Safe to repeat (the app may retry when the network drops): the same coupon to the
    same phone again just returns the earlier result.
    """
    try:
        coupon = _lock_mediator_coupon(db, mediator_id, card)
        if coupon["status"] in ("DISPATCHED", "DELIVERED", "CLAIMED"):
            if coupon["delivery_phone"] != phone:
                raise conflict("This card was already sent to another customer")
            log.info("COUPONS", f"Card {coupon['card_no']} dispatch repeated (same phone), returning the earlier result")
        else:
            if coupon["status"] != "ASSIGNED":
                raise conflict("This coupon can't be dispatched")
            if _is_expired(coupon["expires_at"]):
                raise bad_request("This coupon has expired")
            now = utcnow()
            values = dict(status="DISPATCHED", delivery_name=name, delivery_phone=phone,
                          delivery_address=address, dispatched_at=now)
            db.execute(update(Coupon).where(Coupon.id == coupon["id"]).values(**values))
            coupon.update(values)
            log.success("COUPONS", f"Mediator #{mediator_id} dispatched card {coupon['card_no']} "
                                   f"to {name} ({mask_phone(phone)})")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"coupon": _with_expired(coupon, hide_code=True), "customer_message": _customer_message(coupon)}


def mark_delivered(db: Session, mediator_id: int, card: str) -> dict:
    """The customer confirmed they received the card: DISPATCHED -> DELIVERED.
    Only now can the customer claim it. Safe to repeat."""
    try:
        coupon = _lock_mediator_coupon(db, mediator_id, card)
        if coupon["status"] in ("DELIVERED", "CLAIMED"):
            log.info("COUPONS", f"Card {coupon['card_no']} already marked delivered")
        elif coupon["status"] != "DISPATCHED":
            raise conflict("Only a dispatched card can be marked delivered. Dispatch it first.")
        else:
            now = utcnow()
            db.execute(update(Coupon).where(Coupon.id == coupon["id"]).values(status="DELIVERED", delivered_at=now))
            coupon.update(status="DELIVERED", delivered_at=now)
            log.success("COUPONS", f"Mediator #{mediator_id} confirmed card {coupon['card_no']} "
                                   f"was delivered to {coupon['delivery_name']}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"coupon": _with_expired(coupon, hide_code=True)}


def _customer_message(c: dict) -> str:
    """Ready-made text the mediator can send by WhatsApp/SMS with the physical card."""
    d = c["expires_at"].astimezone(IST)
    until = f"{d.day} {d:%b %Y}"
    return (f"Your Haldi Matrimony scratch card ({c['discount_pct']}% off) is on its way! "
            f"When it arrives, scratch it, open the Haldi Matrimony app and enter the code to claim your "
            f"discount. Valid until {until}.")


def mediator_customers(db: Session, mediator_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    """Everyone this mediator has sent cards to, one row per phone number."""
    where = and_(Coupon.mediator_id == mediator_id, Coupon.status.in_(["DISPATCHED", "DELIVERED", "CLAIMED"]))
    rows = db.execute(
        select(
            Coupon.delivery_phone.label("phone"),
            func.max(Coupon.delivery_name).label("name"),
            func.count().label("coupons_sent"),
            _count_if(Coupon.status.in_(["DELIVERED", "CLAIMED"])).label("coupons_delivered"),
            _count_if(Coupon.status == "CLAIMED").label("coupons_claimed"),
            func.max(Coupon.dispatched_at).label("last_dispatched_at"),
        )
        .where(where)
        .group_by(Coupon.delivery_phone)
        .order_by(func.max(Coupon.dispatched_at).desc())
        .limit(limit).offset(offset)
    ).mappings().all()
    total = db.scalar(select(func.count(func.distinct(Coupon.delivery_phone))).where(where)) or 0
    data = [{**r, **{k: int(r[k]) for k in ("coupons_sent", "coupons_delivered", "coupons_claimed")}} for r in rows]
    return data, total


# ===========================================================================
# Customer: claiming a scratched card
# ===========================================================================

def claim_coupon(db: Session, customer_id: int, code: str) -> dict:
    """The customer scratched the card and entered the code.

    Only a DELIVERED coupon can be claimed. Claiming moves the coupon's value from the
    mediator's wallet to the company wallet, in the same transaction as the coupon
    becoming CLAIMED: both happen or neither. Never refused for lack of mediator money
    (the mediator may go below 0 and owe the company).
    """
    try:
        row = db.execute(
            select(Coupon, CouponBatch.value, CouponBatch.name, CouponBatch.discount_pct, CouponBatch.expires_at)
            .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
            .where(Coupon.code == code)
            .with_for_update(of=Coupon)
        ).first()
        if row is None:
            log.warn("COUPONS", f"Customer #{customer_id} entered a code that doesn't exist")
            raise not_found("This code isn't valid. Check the letters on your scratch card.")
        coupon, value, batch_name, discount_pct, expires_at = row

        if coupon.status == "CLAIMED":
            if coupon.customer_id != customer_id:
                raise conflict("This scratch card has already been used")
            log.info("COUPONS", f"Card {coupon.card_no} claim repeated by the same customer, returning the earlier result")
        else:
            if coupon.status != "DELIVERED":
                log.warn("COUPONS", f"Customer #{customer_id} tried to claim card {coupon.card_no}, which is {coupon.status}")
                raise conflict("This scratch card isn't active yet. Ask your mediator to confirm it was delivered.")
            if _is_expired(expires_at):
                raise bad_request("This scratch card has expired")
            coupon.status, coupon.customer_id, coupon.claimed_at = "CLAIMED", customer_id, utcnow()
            claim_transfer_tx(db, coupon.mediator_id, value, coupon.id, coupon.code)
            w = wallet_summary(db, coupon.mediator_id)
            extra = f" {w['message']}" if w["owes"] > 0 or w["shortfall"] > 0 else ""
            notify(db, coupon.mediator_id, "CARD_CLAIMED", f"Card {coupon.card_no} claimed",
                   f"A customer claimed card {coupon.card_no}. ₹{value} moved from your wallet "
                   f"(balance now ₹{w['balance']}).{extra}")
            log.success("COUPONS", f"Customer #{customer_id} claimed card {coupon.card_no} ({discount_pct}% off). "
                                   f"₹{value} moved from mediator #{coupon.mediator_id} to the company wallet")
        db.commit()
    except Exception:
        db.rollback()
        raise
    claimed = {"id": coupon.id, "card_no": coupon.card_no, "code": coupon.code, "batch_name": batch_name,
               "discount_pct": discount_pct, "claimed_at": coupon.claimed_at}
    return {"coupon": claimed,
            "message": f"Congratulations! You've unlocked {discount_pct}% off with Haldi Matrimony."}


def customer_coupons(db: Session, customer_id: int, limit: int, offset: int) -> tuple[list[dict], int]:
    """The coupons this customer has claimed, newest first."""
    query = (select(Coupon.id, Coupon.card_no, Coupon.code, CouponBatch.name.label("batch_name"),
                    CouponBatch.discount_pct, Coupon.claimed_at)
             .join(CouponBatch, CouponBatch.id == Coupon.batch_id)
             .where(Coupon.customer_id == customer_id, Coupon.status == "CLAIMED"))
    rows = db.execute(query.order_by(Coupon.claimed_at.desc()).limit(limit).offset(offset)).mappings().all()
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return [dict(r) for r in rows], total
