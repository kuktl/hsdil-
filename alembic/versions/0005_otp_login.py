"""otp login

Revision ID: 0005
Revises: 0004
Created: 2026-11-19

- New table otp_codes: one row per login code sent (only a hash of the code is kept).
- users.password_hash may now be empty: Customers and Mediators log in with OTP and
  have no password. Admins keep logging in with a password.
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'otp_codes',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('phone', sa.String(length=15), nullable=False),
        sa.Column('code_hash', sa.String(length=64), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('expires_at', app.models.UTCDateTime(), nullable=False),
        sa.Column('closed_at', app.models.UTCDateTime(), nullable=True),
        sa.Column('closed_reason', sa.String(length=20), nullable=True),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('otp_codes_phone_created_idx', 'otp_codes', ['phone', 'created_at'], unique=False)
    # Same protection as every other table: not reachable through Supabase's public API.
    op.execute('ALTER TABLE "otp_codes" ENABLE ROW LEVEL SECURITY')
    op.alter_column('users', 'password_hash', existing_type=sa.String(length=100), nullable=True)


def downgrade() -> None:
    op.alter_column('users', 'password_hash', existing_type=sa.String(length=100), nullable=False)
    op.drop_index('otp_codes_phone_created_idx', table_name='otp_codes')
    op.drop_table('otp_codes')
