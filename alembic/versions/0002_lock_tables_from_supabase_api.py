"""lock tables from Supabase's public API

Revision ID: 0002
Revises: 0001
Created: 2026-11-18

Why this exists:
Supabase automatically publishes every table in the "public" schema through its own
web API (the "Data API"), reachable with the project's public "anon" key. Our app
does NOT use that API: only this backend talks to the database. So we switch on
Row Level Security (RLS) with no rules, which means "nobody gets in through the
Data API". This backend connects as the database owner, which RLS doesn't restrict,
so the app keeps working normally.

On a plain PostgreSQL (the local Docker one) RLS works the same way and is harmless.
"""
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

TABLES = ("users", "refresh_tokens", "wallets", "wallet_transactions", "coupon_batches",
          "coupons", "payments", "customer_profiles", "devices", "alembic_version")


def upgrade() -> None:
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
