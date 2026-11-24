"""wallet safety rules

Revision ID: 0003
Revises: 0002
Created: 2026-11-18

Adds three rules that the database itself enforces, so even a bug in our code
can't break them:
  1. A wallet balance can never go below 0.
  2. A wallet transaction amount is always more than 0 (the "type" column says
     whether it's money in or out).
  3. The same reference ("payment:12", "claim:45") can be used only once per
     wallet, so a payment or claim can never move money twice.
"""
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint("wallet_balance_not_negative", "wallets", "balance >= 0")
    op.create_check_constraint("wallet_tx_amount_positive", "wallet_transactions", "amount > 0")
    op.create_unique_constraint("wallet_tx_reference_once", "wallet_transactions", ["wallet_id", "reference"])


def downgrade() -> None:
    op.drop_constraint("wallet_tx_reference_once", "wallet_transactions", type_="unique")
    op.drop_constraint("wallet_tx_amount_positive", "wallet_transactions", type_="check")
    op.drop_constraint("wallet_balance_not_negative", "wallets", type_="check")
