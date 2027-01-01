from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    Boolean,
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
    password_hash: Mapped[str | None] = mapped_column(String(100))
    # An admin given a password by someone else (added, or reset) must choose their own first.
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    status: Mapped[str] = mapped_column(Enum("ACTIVE", "BLOCKED", name="status"), nullable=False, default="ACTIVE")
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    referred_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    last_active_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Set when the person deleted their account; the row stays, anonymised, for tax records.
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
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
    state: Mapped[str | None] = mapped_column(String(100))
    # Where the person lives; anything other than India counts as NRI.
    country: Mapped[str | None] = mapped_column(String(60), index=True)

    employed_at: Mapped[str | None] = mapped_column(String(150))
    qualification: Mapped[str | None] = mapped_column(String(150))
    annual_income: Mapped[str | None] = mapped_column(String(50))
    profession: Mapped[str | None] = mapped_column(String(150))
    job_sector: Mapped[str | None] = mapped_column(String(20), index=True)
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

    profile_for: Mapped[str | None] = mapped_column(String(10))
    mother_tongue: Mapped[str | None] = mapped_column(String(50))
    diet: Mapped[str | None] = mapped_column(String(20))
    about: Mapped[str | None] = mapped_column(String(1000))
    family_type: Mapped[str | None] = mapped_column(String(10))
    family_values: Mapped[str | None] = mapped_column(String(12))
    contact_person: Mapped[str | None] = mapped_column(String(100))
    education_field: Mapped[str | None] = mapped_column(String(20))
    college: Mapped[str | None] = mapped_column(String(150))
    dosham: Mapped[str | None] = mapped_column(String(20))
    horoscope_key: Mapped[str | None] = mapped_column(String(200))
    horoscope_type: Mapped[str | None] = mapped_column(String(30))
    horoscope_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    pref_age_min: Mapped[int | None] = mapped_column(Integer)
    pref_age_max: Mapped[int | None] = mapped_column(Integer)
    pref_height_min_cm: Mapped[int | None] = mapped_column(Integer)
    pref_height_max_cm: Mapped[int | None] = mapped_column(Integer)
    pref_communities: Mapped[str | None] = mapped_column(String(300))
    pref_religions: Mapped[str | None] = mapped_column(String(200))
    pref_mother_tongues: Mapped[str | None] = mapped_column(String(300))
    pref_locations: Mapped[str | None] = mapped_column(String(300))
    pref_education: Mapped[str | None] = mapped_column(String(200))
    pref_marital_status: Mapped[str | None] = mapped_column(String(100))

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
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = created_at()


class CouponBatch(Base):
    __tablename__ = "coupon_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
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
    __tablename__ = "withdrawals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    pay_to: Mapped[str] = mapped_column(String(150), nullable=False)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created_at()


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # The payer: a mediator for top-ups and coupon packs, a customer for memberships.
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    order_ref: Mapped[int | None] = mapped_column(Integer)
    method: Mapped[str | None] = mapped_column(String(12))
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


class MembershipPlan(Base):
    __tablename__ = "membership_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(30), nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    interest_limit: Mapped[int | None] = mapped_column(Integer)
    contact_limit: Mapped[int | None] = mapped_column(Integer)
    horoscope_limit: Mapped[int | None] = mapped_column(Integer)
    features: Mapped[str] = mapped_column(String(200), nullable=False)
    popular: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    # What a mediator coupon of this tier takes off, and the bonus the mediator earns when it's used.
    coupon_discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    redeem_bonus: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class PartnerProfile(Base):
    __tablename__ = "partner_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    business_name: Mapped[str | None] = mapped_column(String(150))
    city: Mapped[str | None] = mapped_column(String(100))
    kyc_status: Mapped[str] = mapped_column(String(14), nullable=False, default="NOT_SUBMITTED")
    kyc_note: Mapped[str | None] = mapped_column(String(255))
    id_proof_key: Mapped[str | None] = mapped_column(String(200))
    id_proof_type: Mapped[str | None] = mapped_column(String(30))
    id_proof_number: Mapped[str | None] = mapped_column(String(30))  # Aadhaar: only "XXXX XXXX 1234"
    id_proof_back_key: Mapped[str | None] = mapped_column(String(200))
    kyc_submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    kyc_decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    bank_holder: Mapped[str | None] = mapped_column(String(100))
    bank_name: Mapped[str | None] = mapped_column(String(60))
    bank_ifsc: Mapped[str | None] = mapped_column(String(11))
    bank_account: Mapped[str | None] = mapped_column(String(20))
    referral_code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class CouponPack(Base):
    __tablename__ = "coupon_packs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("membership_plans.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(30), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    badge: Mapped[str | None] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class PackOrder(Base):
    __tablename__ = "pack_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    pack_id: Mapped[int] = mapped_column(ForeignKey("coupon_packs.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    coupon_count: Mapped[int] = mapped_column(Integer, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="CREATED")
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class CouponPrintBatch(Base):
    """Coupons Admin generated for one mediator, printed as cards and handed over in person."""

    __tablename__ = "coupon_print_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("membership_plans.id"), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = created_at()
    printed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    print_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    handed_over_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class PartnerCoupon(Base):
    __tablename__ = "partner_coupons"
    __table_args__ = (Index("partner_coupons_mediator_status_idx", "mediator_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    plan_id: Mapped[int] = mapped_column(ForeignKey("membership_plans.id"), nullable=False)
    # Old coupons came from a pack the mediator bought; new ones from a printed batch.
    order_id: Mapped[int | None] = mapped_column(ForeignKey("pack_orders.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("coupon_print_batches.id"), index=True)
    card_no: Mapped[str | None] = mapped_column(String(20), unique=True)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="AVAILABLE")
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    sold_to_name: Mapped[str | None] = mapped_column(String(100))
    sold_to_phone: Mapped[str | None] = mapped_column(String(15))
    sold_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    shared_via: Mapped[str | None] = mapped_column(String(10))
    sold_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    redeemed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    redeemed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class Membership(Base):
    __tablename__ = "memberships"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("membership_plans.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    gst: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    coupon_id: Mapped[int | None] = mapped_column(ForeignKey("partner_coupons.id"))
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class PartnerLedger(Base):
    __tablename__ = "partner_ledger"
    __table_args__ = (Index("partner_ledger_mediator_created_idx", "mediator_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # SALE / SALE_UNDONE (money the family paid the mediator), BONUS (Haldi pays, withdrawable),
    # PACK (coupon pack bought), PAYOUT / PAYOUT_FAILED (bonus money sent to the bank).
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reference: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_at()


class Payout(Base):
    __tablename__ = "payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mediator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="REQUESTED")
    bank_label: Mapped[str] = mapped_column(String(80), nullable=False)
    expected_on: Mapped[date] = mapped_column(Date, nullable=False)
    utr: Mapped[str | None] = mapped_column(String(40))
    failure_reason: Mapped[str | None] = mapped_column(String(255))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class Interest(Base):
    __tablename__ = "interests"
    __table_args__ = (UniqueConstraint("from_user_id", "to_profile_id", name="interest_once"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    to_profile_id: Mapped[int] = mapped_column(
        ForeignKey("customer_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = created_at()


class Shortlist(Base):
    __tablename__ = "shortlists"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("customer_profiles.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = created_at()


class ContactView(Base):
    __tablename__ = "contact_views"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("customer_profiles.id", ondelete="CASCADE"), primary_key=True)
    membership_id: Mapped[int | None] = mapped_column(ForeignKey("memberships.id"))
    created_at: Mapped[datetime] = created_at()


class AlertSettings(Base):
    """Which alerts someone wants (a row only exists once they change something; defaults = all on).

    The in-app notification list always keeps everything; these decide what is pushed to the
    phone, plus the "Get alerts" categories for new matching profiles.
    """

    __tablename__ = "alert_settings"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    interests: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    profile_views: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    new_matches: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    account: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # "Get alerts" categories, comma-separated (NRI,SOFTWARE,...); empty = none followed
    categories: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    updated_at: Mapped[datetime] = updated_at()


class ProfileView(Base):
    """Someone opened a profile: for "Who viewed my profile" and "Most viewed"."""

    __tablename__ = "profile_views"
    __table_args__ = (Index("ix_profile_views_profile_id", "profile_id", "last_viewed_at"),)

    viewer_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("customer_profiles.id", ondelete="CASCADE"), primary_key=True)
    times: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_viewed_at: Mapped[datetime] = created_at()
    last_viewed_at: Mapped[datetime] = created_at()


class ProfileBlock(Base):
    __tablename__ = "profile_blocks"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("customer_profiles.id", ondelete="CASCADE"), primary_key=True)
    reason: Mapped[str | None] = mapped_column(String(300))
    reported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = created_at()
