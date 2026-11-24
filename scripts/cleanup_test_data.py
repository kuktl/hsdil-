"""Delete all application data except admin accounts, before go-live.

Removes customers, mediators, profiles and photos, cards and batches, wallet history
(the company wallet is reset to 0), payments, withdrawals, leads, notifications, sessions
and OTP codes. Admin accounts named "Test Admin" (created by the test suites) are removed
too. Tables not defined in app/models.py are never touched.

    python -m scripts.cleanup_test_data         dry run: show row counts
    python -m scripts.cleanup_test_data --yes   delete (asks to type DELETE)

This cannot be undone; take a database backup first.
"""

import contextlib
import sys

from sqlalchemy import text

from app.config import settings
from app.database import engine
from app.integrations import storage

with contextlib.suppress(AttributeError):
    sys.stdout.reconfigure(encoding="utf-8")

# Children before parents (foreign keys).
STEPS = [
    ("notifications", "DELETE FROM notifications"),
    ("phones registered for push", "DELETE FROM devices"),
    ("login sessions", "DELETE FROM refresh_tokens WHERE user_id IN (SELECT id FROM users WHERE role <> 'ADMIN')"),
    ("OTP codes", "DELETE FROM otp_codes"),
    ("wallet statement lines", "DELETE FROM wallet_transactions"),
    ("withdrawals", "DELETE FROM withdrawals"),
    ("online payments", "DELETE FROM payments"),
    ("profile photos", "DELETE FROM profile_photos"),
    ("scratch cards", "DELETE FROM coupons"),
    ("card batches", "DELETE FROM coupon_batches"),
    ("matrimony profiles", "DELETE FROM customer_profiles"),
    ("mediator wallets", "DELETE FROM wallets WHERE kind = 'MEDIATOR'"),
    ("customers and mediators", "DELETE FROM users WHERE role <> 'ADMIN'"),
    (
        "throwaway 'Test Admin' accounts (made by the tests)",
        "DELETE FROM users WHERE role = 'ADMIN' AND name = 'Test Admin'",
    ),
    ("website leads", "DELETE FROM leads"),
]
COUNT = {sql: "SELECT count(*) FROM " + sql.split("FROM ", 1)[1] for _, sql in STEPS}


def main() -> int:
    really = "--yes" in sys.argv
    where = engine.url.render_as_string(hide_password=True)
    print(f"\nDatabase: {where}  (mode: {settings.ENVIRONMENT})\n")
    with engine.connect() as c:
        counts = [(label, c.execute(text(COUNT[sql])).scalar()) for label, sql in STEPS]
        photo_keys = list(c.execute(text("SELECT storage_key FROM profile_photos")).scalars())
        company = c.execute(text("SELECT balance FROM wallets WHERE kind = 'COMPANY'")).scalar()
    for label, n in counts:
        print(f"  {n:>7}  {label}")
    print(f"  company wallet ₹{company} -> ₹0.00 (its statement is removed above)")
    if not really:
        print("\nNothing was deleted. To really delete, add --yes (take a Supabase backup first).\n")
        return 0
    if input("\nType DELETE to remove all of this for good: ").strip() != "DELETE":
        print("Cancelled. Nothing was deleted.\n")
        return 1
    with engine.begin() as c:  # one transaction: all of it, or none of it
        for _, sql in STEPS:
            c.execute(text(sql))
        c.execute(text("UPDATE wallets SET balance = 0 WHERE kind = 'COMPANY'"))
    for key in photo_keys:
        storage.delete(key)
    print("\nDone. Test data removed; Admin accounts and tables kept.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
