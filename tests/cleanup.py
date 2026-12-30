"""Remove what a test run created, so test accounts don't show up in the app afterwards.

    marker = cleanup.start()
    try:
        ... run the checks ...
    finally:
        cleanup.since(marker)

Suites log in as a throwaway admin from `test_admin()` rather than the real one, so they keep
working after the real admin changes their password (and in production, where the seed
password is no longer in .env).

Everything with an id above the marker is removed: customers, mediators, "Test Admin"
logins, profiles and photos, wallets, payments, cards, batches, leads and the rest. Real
admins and the sample profiles (phones 69999...) are never touched. Run the tests while nobody
else is signing up on the same database.
"""

import secrets

from sqlalchemy import text

from app.database import SessionLocal, engine
from app.integrations import storage
from app.modules.users.service import create_user

TEST_ADMIN_NAME = "Test Admin"  # since() removes every admin with this name (or deleted) added during the run


def test_admin() -> tuple[str, str]:
    """Creates a throwaway admin and returns its (phone, password)."""
    phone = "9" + "".join(secrets.choice("0123456789") for _ in range(9))
    password = secrets.token_urlsafe(12)
    with SessionLocal() as db:
        create_user(db, role="ADMIN", name=TEST_ADMIN_NAME, phone=phone, password=password)
    return phone, password


_TABLES = ("users", "customer_profiles", "coupon_batches", "leads")

_STEPS = [
    "DELETE FROM profile_views WHERE viewer_user_id = ANY(:u) OR profile_id = ANY(:p)",
    "DELETE FROM contact_views WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
    "DELETE FROM shortlists WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
    "DELETE FROM profile_blocks WHERE user_id = ANY(:u) OR profile_id = ANY(:p)",
    "DELETE FROM interests WHERE from_user_id = ANY(:u) OR to_profile_id = ANY(:p)",
    "DELETE FROM memberships WHERE user_id = ANY(:u)"
    " OR coupon_id IN (SELECT id FROM partner_coupons WHERE mediator_id = ANY(:u))",
    "DELETE FROM partner_ledger WHERE mediator_id = ANY(:u)",
    "DELETE FROM payouts WHERE mediator_id = ANY(:u)",
    "DELETE FROM partner_coupons WHERE mediator_id = ANY(:u)",
    "DELETE FROM coupon_print_batches WHERE mediator_id = ANY(:u)",
    "UPDATE partner_coupons SET redeemed_by_id = NULL WHERE redeemed_by_id = ANY(:u)",
    "DELETE FROM pack_orders WHERE mediator_id = ANY(:u)",
    "DELETE FROM partner_profiles WHERE user_id = ANY(:u)",
    "DELETE FROM payments WHERE mediator_id = ANY(:u) OR batch_id = ANY(:b)",
    "DELETE FROM withdrawals WHERE wallet_id IN (SELECT id FROM wallets WHERE user_id = ANY(:u))"
    " OR requested_by_id = ANY(:u) OR decided_by_id = ANY(:u)",
    "DELETE FROM wallet_transactions WHERE wallet_id IN (SELECT id FROM wallets WHERE user_id = ANY(:u))",
    "DELETE FROM coupons WHERE mediator_id = ANY(:u) OR customer_id = ANY(:u) OR batch_id = ANY(:b)",
    "DELETE FROM coupon_batches WHERE id = ANY(:b)",
    "DELETE FROM wallets WHERE user_id = ANY(:u)",
    "DELETE FROM profile_photos WHERE profile_id = ANY(:p)",
    "DELETE FROM customer_profiles WHERE id = ANY(:p)",
    "DELETE FROM notifications WHERE user_id = ANY(:u)",
    "DELETE FROM devices WHERE user_id = ANY(:u)",
    "DELETE FROM refresh_tokens WHERE user_id = ANY(:u)",
    "DELETE FROM leads WHERE id = ANY(:l)",
    "UPDATE users SET referred_by_id = NULL WHERE referred_by_id = ANY(:u)",
    "DELETE FROM users WHERE id = ANY(:u)",
]


def start() -> dict[str, int]:
    with engine.connect() as c:
        return {t: c.execute(text(f"SELECT coalesce(max(id), 0) FROM {t}")).scalar() for t in _TABLES}


def since(marker: dict[str, int]) -> None:
    with engine.begin() as c:
        users = list(
            c.execute(
                text(
                    "SELECT id FROM users WHERE id > :m AND phone NOT LIKE '69999%'"
                    " AND (role <> 'ADMIN' OR name IN (:admin, 'Deleted admin'))"
                ),
                {"m": marker["users"], "admin": TEST_ADMIN_NAME},
            ).scalars()
        )
        profiles = list(
            c.execute(
                text("SELECT id FROM customer_profiles WHERE source <> 'SAMPLE'" " AND (id > :m OR user_id = ANY(:u))"),
                {"m": marker["customer_profiles"], "u": users or [0]},
            ).scalars()
        )
        batches = list(
            c.execute(text("SELECT id FROM coupon_batches WHERE id > :m"), {"m": marker["coupon_batches"]}).scalars()
        )
        leads = list(c.execute(text("SELECT id FROM leads WHERE id > :m"), {"m": marker["leads"]}).scalars())
        args = {"u": users or [0], "p": profiles or [0], "b": batches or [0], "l": leads or [0]}
        keys = list(
            c.execute(text("SELECT storage_key FROM profile_photos WHERE profile_id = ANY(:p)"), args).scalars()
        )
        keys += list(
            c.execute(
                text("SELECT horoscope_key FROM customer_profiles WHERE id = ANY(:p) AND horoscope_key IS NOT NULL"),
                args,
            ).scalars()
        )
        for sql in _STEPS:
            c.execute(text(sql), args)
    for key in keys:
        storage.delete(key)
    print(f"\n  cleaned up {len(users)} test accounts, {len(profiles)} profiles, {len(batches)} card batches")
