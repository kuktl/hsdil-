"""company wallet and withdrawals

Revision ID: 0006
Revises: 0005
Created: 2026-11-19

The money model agreed with Haldi Matrimony (2026-11-19):
- A mediator's wallet is a deposit covering the coupons they hold. When a customer
  claims a coupon, its value moves from the mediator's wallet to the COMPANY wallet.
- A claim never fails: if the deposit isn't enough the mediator's balance goes below 0
  (they owe the company). So "never below 0" now applies only to the company wallet.
- Admin and mediators can withdraw (table withdrawals).

Changes:
  wallets.kind         MEDIATOR (one per mediator) or COMPANY (exactly one, created here)
  wallets.user_id      empty for the COMPANY wallet
  check rules          company wallet never below 0; owner matches kind; only one COMPANY wallet
  withdrawals          new table
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('wallets', sa.Column('kind', sa.String(length=10), server_default='MEDIATOR', nullable=False))
    op.alter_column('wallets', 'user_id', existing_type=sa.Integer(), nullable=True)
    op.drop_constraint('wallet_balance_not_negative', 'wallets', type_='check')
    op.create_check_constraint('company_wallet_not_negative', 'wallets', "kind = 'MEDIATOR' OR balance >= 0")
    op.create_check_constraint('wallet_owner_matches_kind', 'wallets', "(kind = 'MEDIATOR') = (user_id IS NOT NULL)")
    op.create_index('one_company_wallet', 'wallets', ['kind'], unique=True,
                    postgresql_where=sa.text("kind = 'COMPANY'"))
    op.execute("INSERT INTO wallets (kind, user_id, balance, updated_at) VALUES ('COMPANY', NULL, 0, now())")

    op.create_table(
        'withdrawals',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('wallet_id', sa.Integer(), nullable=False),
        sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('pay_to', sa.String(length=150), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), nullable=False),
        sa.Column('decided_by_id', sa.Integer(), nullable=True),
        sa.Column('decided_at', app.models.UTCDateTime(), nullable=True),
        sa.Column('decision_note', sa.String(length=255), nullable=True),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['decided_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['requested_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['wallet_id'], ['wallets.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_withdrawals_wallet_id'), 'withdrawals', ['wallet_id'], unique=False)
    op.execute('ALTER TABLE "withdrawals" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_index(op.f('ix_withdrawals_wallet_id'), table_name='withdrawals')
    op.drop_table('withdrawals')
    op.execute("DELETE FROM wallet_transactions WHERE wallet_id IN (SELECT id FROM wallets WHERE kind = 'COMPANY')")
    op.execute("DELETE FROM wallets WHERE kind = 'COMPANY'")
    op.drop_index('one_company_wallet', table_name='wallets')
    op.drop_constraint('wallet_owner_matches_kind', 'wallets', type_='check')
    op.drop_constraint('company_wallet_not_negative', 'wallets', type_='check')
    op.create_check_constraint('wallet_balance_not_negative', 'wallets', 'balance >= 0')
    op.alter_column('wallets', 'user_id', existing_type=sa.Integer(), nullable=False)
    op.drop_column('wallets', 'kind')
