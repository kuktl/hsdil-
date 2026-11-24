"""SQLAlchemy models. Schema changes go through Alembic migrations (alembic/versions)."""

from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Time,
    TypeDecorator,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(TypeDecorator):
    """Stored as naive UTC, returned as timezone-aware UTC."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect):
        return value.replace(tzinfo=UTC) if value is not None else None


def utcnow() -> datetime:
    return datetime.now(UTC)


def created_at():
    return mapped_column(UTCDateTime, nullable=False, server_default=func.now())


def updated_at():
    return mapped_column(UTCDateTime, nullable=False, server_default=func.now(), onupdate=utcnow)


class Base(DeclarativeBase):
    pass


ROLES = ("ADMIN", "MEDIATOR", "CUSTOMER")
# Order matches the PostgreSQL enum. SHARED is obsolete (replaced by DISPATCHED) but enum
# values can't be dropped.
COUPON_STATUSES = ("CREATED", "ASSIGNED", "SHARED", "CLAIMED", "EXPIRED", "DISPATCHED", "DELIVERED")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(Enum(*ROLES, name="role"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str] = mapped_column(String(15), nullable=False, unique=True)
    email: Mapped[str | None] = mapped_column(String(150), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(100))  # admins only; others use OTP
    status: Mapped[str] = mapped_column(Enum("ACTIVE", "BLOCKED", name="status"), nullable=False, default="ACTIVE")
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # ROTATED, LOGOUT, PASSWORD_CHANGED, BLOCKED or REUSE_DETECTED
    revoked_reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = created_at()


class OtpCode(Base):
    __tablename__ = "otp_codes"
    __table_args__ = (Index("otp_codes_phone_created_idx", "phone", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    phone: Mapped[str] = mapped_column(String(15), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # VERIFIED, REPLACED, EXPIRED or TOO_MANY_TRIES
    closed_reason: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = created_at()


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    fcm_token: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    platform: Mapped[str] = mapped_column(Enum("android", "ios", name="platform"), nullable=False)
    created_at: Mapped[datetime] = created_at()


class CustomerProfile(Base):
    """Matrimony profile.

    source: APP (created at customer sign-up) or ADMIN (direct upload; user_id stays empty
    until someone signs up with contact_phone). status: DRAFT -> SUBMITTED -> APPROVED or
    REJECTED; HIDDEN is set by an admin.
    """

    __tablename__ = "customer_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    profile_code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="DRAFT", index=True)
    status_note: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="APP")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    surname: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(10))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    time_of_birth: Mapped[time | None] = mapped_column(Time)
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

    employed_at: Mapped[str | None] = mapped_column(String(150))
    qualification: Mapped[str | None] = mapped_column(String(150))
    annual_income: Mapped[str | None] = mapped_column(String(50))
    profession: Mapped[str | None] = mapped_column(String(150))
    current_address: Mapped[str | None] = mapped_column(String(300))

    father_name: Mapped[str | None] = mapped_column(String(150))
    father_occupation: Mapped[str | None] = mapped_column(String(150))
    mother_name: Mapped[str | None] = mapped_column(String(150))
    mother_occupation: Mapped[str | None] = mapped_column(String(150))
    siblings_count: Mapped[int | None] = mapped_column(Integer)
    siblings_details: Mapped[str | None] = mapped_column(String(500))
    native_place: Mapped[str | None] = mapped_column(String(150))
    family_address: Mapped[str | None] = mapped_column(String(300))
    contact_phone: Mapped[str | None] = mapped_column(String(15), index=True)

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
    __tablename__ = "profile_photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(30), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = main photo
    created_at: Mapped[datetime] = created_at()


class CouponBatch(Base):
    __tablename__ = "coupon_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # moved to the company on claim
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_pct: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = created_at()
    export_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_exported_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_exported_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    printed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Coupon(Base):
    """A physical scratch card.

    card_no is printed on the front; code is hidden under the scratch layer and is never
    exposed to mediators. Lifecycle: CREATED -> ASSIGNED -> DISPATCHED -> DELIVERED -> CLAIMED.
    """

    __tablename__ = "coupons"
    __table_args__ = (Index("coupons_batch_status_idx", "batch_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("coupon_batches.id"), nullable=False)
    card_no: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        Enum(*COUPON_STATUSES, name="coupon_status"), nullable=False, default="CREATED", index=True
    )
    mediator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    assigned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    delivery_name: Mapped[str | None] = mapped_column(String(100))
    delivery_phone: Mapped[str | None] = mapped_column(String(15), index=True)
    delivery_address: Mapped[str | None] = mapped_column(String(300))
    dispatched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class Wallet(Base):
    """MEDIATOR wallets hold a deposit that may go negative on a claim (the mediator owes);
    the single COMPANY wallet receives claim value and can't go negative."""

    __tablename__ = "wallets"
    __table_args__ = (
        CheckConstraint("kind = 'MEDIATOR' OR balance >= 0", name="company_wallet_not_negative"),
        CheckConstraint("(kind = 'MEDIATOR') = (user_id IS NOT NULL)", name="wallet_owner_matches_kind"),
        Index("one_company_wallet", "kind", unique=True, postgresql_where=text("kind = 'COMPANY'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="MEDIATOR", server_default="MEDIATOR")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    updated_at: Mapped[datetime] = updated_at()


class WalletTransaction(Base):
    """Append-only ledger. `reference` (e.g. "claim:45", "payment:12") is unique per wallet,
    which makes every movement idempotent."""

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
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()


class Withdrawal(Base):
    """Mediator withdrawals are held at request time and settled as PAID or REJECTED;
    company withdrawals are recorded as PAID immediately."""

    __tablename__ = "withdrawals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # PENDING, PAID, REJECTED
    pay_to: Mapped[str] = mapped_column(String(150), nullable=False)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()


class Payment(Base):
    """Razorpay payment. Currently used for mediator wallet top-ups."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(
        String(20), nullable=False, default="WALLET_TOPUP", server_default="WALLET_TOPUP"
    )
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("coupon_batches.id"))
    coupon_count: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    razorpay_order_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(
        Enum("CREATED", "PAID", "FAILED", name="payment_status"), nullable=False, default="CREATED"
    )
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("notifications_user_created_idx", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class Lead(Base):
    """Landing website submission: app_notify, callback or verified_signup."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    phone: Mapped[str] = mapped_column(String(15), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(100))
    looking_for: Mapped[str | None] = mapped_column(String(30))
    best_time: Mapped[str | None] = mapped_column(String(50))
    intent: Mapped[str | None] = mapped_column(String(50))
    page: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="NEW", index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
