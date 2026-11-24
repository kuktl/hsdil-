"""Every database table, written as a Python class.

Each class = one table. Each attribute = one column.
After changing anything here, create a migration (see README):
    alembic revision --autogenerate -m "what changed"
    alembic upgrade head
"""

from datetime import date, datetime, time, timezone
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Integer, Numeric, String, Time, TypeDecorator,
    UniqueConstraint, func, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(TypeDecorator):
    """Stores dates in the database as UTC and always gives them back marked as UTC,
    so the API sends "2026-11-17T11:50:00Z" and phones show the right local time."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect):
        return value.replace(tzinfo=timezone.utc) if value is not None else None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


ROLES = ("ADMIN", "MEDIATOR", "CUSTOMER")
# Order matches the database type (PostgreSQL adds new values at the end).
# SHARED is no longer used (replaced by DISPATCHED); PostgreSQL can't remove a value from a type.
COUPON_STATUSES = ("CREATED", "ASSIGNED", "SHARED", "CLAIMED", "EXPIRED", "DISPATCHED", "DELIVERED")


def created_at():
    return mapped_column(UTCDateTime, nullable=False, server_default=func.now())


def updated_at():
    return mapped_column(UTCDateTime, nullable=False, server_default=func.now(), onupdate=utcnow)


class User(Base):
    """One table for all three logins. The "role" column decides what each person can do."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(Enum(*ROLES, name="role"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str] = mapped_column(String(15), nullable=False, unique=True)
    email: Mapped[str | None] = mapped_column(String(150), unique=True)
    # Only Admins have a password. Customers and Mediators log in with an OTP code.
    password_hash: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(Enum("ACTIVE", "BLOCKED", name="status"), nullable=False, default="ACTIVE")
    created_by_id: Mapped[int | None] = mapped_column(Integer)  # set when an Admin creates a Mediator
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RefreshToken(Base):
    """A login session. Lets people stay logged in for weeks, and lets us log them out.
    We store only a hash of the token, so a database leak doesn't leak sessions."""

    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Why it ended: ROTATED (swapped for new tokens), LOGOUT, PASSWORD_CHANGED, BLOCKED,
    # REUSE_DETECTED. Only a ROTATED token coming back is treated as possible theft.
    revoked_reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = created_at()


class OtpCode(Base):
    """A one-time login code sent by SMS/WhatsApp. Only a hash of the code is stored.

    A code is open until closed_at is set. closed_reason says why it closed:
    VERIFIED (used to log in), REPLACED (a newer code was sent), EXPIRED, TOO_MANY_TRIES."""

    __tablename__ = "otp_codes"
    __table_args__ = (Index("otp_codes_phone_created_idx", "phone", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(15), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # wrong tries so far
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    closed_reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = created_at()


class Wallet(Base):
    """Two kinds of wallet. The balance is never changed without also writing a row to
    wallet_transactions, so every rupee can be explained.

    MEDIATOR: one per mediator. A deposit that should cover the value of the coupons
              they hold. May go below 0 only when a customer claims a coupon and the
              deposit wasn't enough: then the mediator owes the company.
    COMPANY:  exactly one, Haldi's own. Claims add money here; Admin withdraws from it.
              Never below 0."""

    __tablename__ = "wallets"
    __table_args__ = (
        # Last line of defence, enforced by the database itself.
        CheckConstraint("kind = 'MEDIATOR' OR balance >= 0", name="company_wallet_not_negative"),
        CheckConstraint("(kind = 'MEDIATOR') = (user_id IS NOT NULL)", name="wallet_owner_matches_kind"),
        Index("one_company_wallet", "kind", unique=True, postgresql_where=text("kind = 'COMPANY'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="MEDIATOR", server_default="MEDIATOR")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)  # empty for COMPANY
    balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    updated_at: Mapped[datetime] = updated_at()


class Withdrawal(Base):
    """Money taken out of a wallet to a bank account or UPI.

    Mediator: asks for it -> the amount is held (taken from the wallet) at once ->
              Admin pays it outside the app and marks it PAID, or REJECTED (money returned).
    Company:  Admin takes earnings out -> recorded as PAID straight away."""

    __tablename__ = "withdrawals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # PENDING, PAID, REJECTED
    pay_to: Mapped[str] = mapped_column(String(150), nullable=False)  # UPI id or bank details, as given
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(String(255))  # payment reference, or why rejected
    created_at: Mapped[datetime] = created_at()


class WalletTransaction(Base):
    """One line in a wallet's statement. Never edited or deleted after it's written.

    "reference" says what caused it, e.g. "payment:12" (a Razorpay purchase) or
    "claim:45" (coupon 45 claimed). It's unique per wallet, so the same payment or
    claim can never move money twice, even if the request arrives twice."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        UniqueConstraint("wallet_id", "reference", name="wallet_tx_reference_once"),
        CheckConstraint("amount > 0", name="wallet_tx_amount_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(Enum("CREDIT", "DEBIT", name="type"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g. "payment:12", "coupon:45"
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()


class CouponBatch(Base):
    """A group of coupons created together with the same value and discount."""

    __tablename__ = "coupon_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # deducted from wallet on claim
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # what a Mediator pays per coupon
    discount_pct: Mapped[int] = mapped_column(Integer, nullable=False)       # 20 to 30
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = created_at()
    # Printing: the print file (card numbers + secret codes) goes to the printing company.
    # Every download is counted, because the file holds every secret code of the batch.
    export_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_exported_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_exported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    printed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # Admin confirmed the cards arrived


class Coupon(Base):
    """One physical scratch card.

    CREATED    Admin generated it
    ASSIGNED   a mediator holds it (their wallet deposit should cover its value)
    DISPATCHED the mediator sent it to a customer (name, phone, address recorded)
    DELIVERED  the mediator confirmed the customer received it
    CLAIMED    the customer scratched it and entered the code in the app: its value
               moved from the mediator's wallet to the company wallet
    Only DELIVERED coupons can be claimed.

    Two numbers per card:
      card_no  printed on the front, visible to everyone (e.g. B12-00047). Mediators and
               couriers use it.
      code     the SECRET under the scratch layer (e.g. HM-7KQ2XW9P). Only the customer
               who scratches the card should know it; mediators never see it."""

    __tablename__ = "coupons"
    __table_args__ = (
        Index("coupons_batch_status_idx", "batch_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("coupon_batches.id"), nullable=False)
    card_no: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(Enum(*COUPON_STATUSES, name="coupon_status"), nullable=False, default="CREATED", index=True)
    mediator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    assigned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Who the mediator sent the scratch card to (they may not have an account yet)
    delivery_name: Mapped[str | None] = mapped_column(String(100))
    delivery_phone: Mapped[str | None] = mapped_column(String(15), index=True)
    delivery_address: Mapped[str | None] = mapped_column(String(300))
    dispatched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # customer_id = who claimed it
    created_at: Mapped[datetime] = created_at()


class Payment(Base):
    """One online payment through Razorpay (UPI, card, netbanking).

    purpose WALLET_TOPUP: a mediator adds money to their wallet deposit.
    CREATED (order made, the app opens Razorpay) -> PAID (signature checked, wallet credited
    once, reference "payment:<id>") or FAILED. The Razorpay webhook can also mark it PAID,
    in case the app closed before telling us; the wallet is still credited only once."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False, default="WALLET_TOPUP", server_default="WALLET_TOPUP")
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("coupon_batches.id"))  # not used by top-ups
    coupon_count: Mapped[int | None] = mapped_column(Integer)                       # not used by top-ups
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    razorpay_order_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(Enum("CREATED", "PAID", "FAILED", name="payment_status"), nullable=False, default="CREATED")
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Lead(Base):
    """Someone who left their number on the landing website before the app launched:
    app_notify ("Notify me at launch"), callback ("Request a free call") or
    verified_signup (verified their number with OTP on the website)."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(15), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(100))
    looking_for: Mapped[str | None] = mapped_column(String(30))  # Myself, Son, Daughter…
    best_time: Mapped[str | None] = mapped_column(String(50))
    intent: Mapped[str | None] = mapped_column(String(50))       # which button opened the login
    page: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="NEW", index=True)  # NEW, CONTACTED, CLOSED
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Notification(Base):
    """A message for one person: shown in the app's notification list, and also sent as a
    push notification to their phones once Firebase is set up (see app/push.py)."""

    __tablename__ = "notifications"
    __table_args__ = (Index("notifications_user_created_idx", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # e.g. PROFILE_APPROVED, CARD_CLAIMED
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class CustomerProfile(Base):
    """A matrimony profile: the person looking for a match.

    Made in two ways:
      APP    the customer fills it in themselves (it starts as their sign-up)
      ADMIN  Haldi staff create it ("Direct Upload"); it has no login yet. When that person
             later signs up with OTP on contact_phone, the profile is linked to them.
    (IMPORT will be used for the ~16,000 WhatsApp profiles.)

    status: DRAFT (being filled) -> SUBMITTED (waiting for Admin) -> APPROVED | REJECTED;
            HIDDEN = Admin took it off the app. A customer editing an APPROVED profile sends
            it back to SUBMITTED for another check.
    Every detail field may be empty while filling in; submit_profile checks the required ones."""

    __tablename__ = "customer_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)  # empty until linked
    profile_code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)  # e.g. HP000123
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="DRAFT", index=True)
    status_note: Mapped[str | None] = mapped_column(String(255))  # e.g. why it was rejected
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="APP")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    # Profile details
    surname: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(10))            # MALE, FEMALE
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    time_of_birth: Mapped[time | None] = mapped_column(Time)         # optional, for horoscope matching
    birthplace: Mapped[str | None] = mapped_column(String(100))
    height_cm: Mapped[int | None] = mapped_column(Integer)
    nakshatram: Mapped[str | None] = mapped_column(String(50))
    rasi: Mapped[str | None] = mapped_column(String(50))
    sign: Mapped[str | None] = mapped_column(String(50))
    complexion: Mapped[str | None] = mapped_column(String(50))
    fairness: Mapped[str | None] = mapped_column(String(50))
    marital_status: Mapped[str | None] = mapped_column(String(20))
    religion: Mapped[str | None] = mapped_column(String(20))
    caste: Mapped[str | None] = mapped_column(String(100))
    sub_caste: Mapped[str | None] = mapped_column(String(100))
    gothram: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    # Qualifications
    employed_at: Mapped[str | None] = mapped_column(String(150))
    qualification: Mapped[str | None] = mapped_column(String(150))
    annual_income: Mapped[str | None] = mapped_column(String(50))
    profession: Mapped[str | None] = mapped_column(String(150))
    current_address: Mapped[str | None] = mapped_column(String(300))
    # Family
    father_name: Mapped[str | None] = mapped_column(String(150))
    father_occupation: Mapped[str | None] = mapped_column(String(150))
    mother_name: Mapped[str | None] = mapped_column(String(150))
    mother_occupation: Mapped[str | None] = mapped_column(String(150))
    siblings_count: Mapped[int | None] = mapped_column(Integer)
    siblings_details: Mapped[str | None] = mapped_column(String(500))  # names and marital status
    native_place: Mapped[str | None] = mapped_column(String(150))
    family_address: Mapped[str | None] = mapped_column(String(300))
    contact_phone: Mapped[str | None] = mapped_column(String(15), index=True)
    # Other details
    preference_1: Mapped[str | None] = mapped_column(String(1000))
    preference_2: Mapped[str | None] = mapped_column(String(1000))

    terms_accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    terms_version: Mapped[str | None] = mapped_column(String(20))
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ProfilePhoto(Base):
    """One photo of a profile (at most 5, each under 5 MB). The file itself is kept in
    storage (see app/storage.py); this row says where, and in which order to show it."""

    __tablename__ = "profile_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("customer_profiles.id", ondelete="CASCADE"),
                                            nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(30), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = main photo
    created_at: Mapped[datetime] = created_at()


class Device(Base):
    """Push-notification tokens the app sends after login (one per phone)."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    fcm_token: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    platform: Mapped[str] = mapped_column(Enum("android", "ios", name="platform"), nullable=False)
    created_at: Mapped[datetime] = created_at()
