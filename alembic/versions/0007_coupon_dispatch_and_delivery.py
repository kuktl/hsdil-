"""coupon dispatch and delivery

Revision ID: 0007
Revises: 0006
Created: 2026-11-19

Scratch cards are physical and delivered to customers (agreed with Haldi, 2026-11-19):
  ASSIGNED -> DISPATCHED (mediator sends it: customer name, phone, address)
           -> DELIVERED  (mediator confirms the customer received it)
           -> CLAIMED    (customer enters the code; only DELIVERED coupons can be claimed)

Changes:
  coupon_status type   + DISPATCHED, DELIVERED (SHARED stays in the type but is unused)
  coupons columns      shared_to_name/phone -> delivery_name/phone, shared_at -> dispatched_at,
                       + delivery_address, + delivered_at
  existing SHARED coupons become DISPATCHED
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # PostgreSQL only lets a new type value be used after it's committed, so these two
    # run on their own, outside this migration's transaction.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE coupon_status ADD VALUE IF NOT EXISTS 'DISPATCHED'")
        op.execute("ALTER TYPE coupon_status ADD VALUE IF NOT EXISTS 'DELIVERED'")

    op.alter_column('coupons', 'shared_to_name', new_column_name='delivery_name')
    op.alter_column('coupons', 'shared_to_phone', new_column_name='delivery_phone')
    op.alter_column('coupons', 'shared_at', new_column_name='dispatched_at')
    op.execute('ALTER INDEX ix_coupons_shared_to_phone RENAME TO ix_coupons_delivery_phone')
    op.add_column('coupons', sa.Column('delivery_address', sa.String(length=300), nullable=True))
    op.add_column('coupons', sa.Column('delivered_at', app.models.UTCDateTime(), nullable=True))
    op.execute("UPDATE coupons SET status = 'DISPATCHED' WHERE status = 'SHARED'")


def downgrade() -> None:
    op.execute("UPDATE coupons SET status = 'SHARED' WHERE status IN ('DISPATCHED', 'DELIVERED')")
    op.drop_column('coupons', 'delivered_at')
    op.drop_column('coupons', 'delivery_address')
    op.execute('ALTER INDEX ix_coupons_delivery_phone RENAME TO ix_coupons_shared_to_phone')
    op.alter_column('coupons', 'dispatched_at', new_column_name='shared_at')
    op.alter_column('coupons', 'delivery_phone', new_column_name='shared_to_phone')
    op.alter_column('coupons', 'delivery_name', new_column_name='shared_to_name')
    # The DISPATCHED/DELIVERED type values stay (PostgreSQL can't remove them); they're unused.
