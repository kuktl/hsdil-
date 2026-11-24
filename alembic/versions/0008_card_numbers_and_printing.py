"""card numbers and printing

Revision ID: 0008
Revises: 0007
Created: 2026-11-20

Physical scratch cards get two numbers:
  card_no  printed on the front for everyone to see, e.g. B12-00047 (batch 12, card 47)
  code     the secret under the scratch layer (already existed)
Mediators work with card_no only and never see the secret code.

Batches record printing: how many times the print file (card numbers + secret codes)
was downloaded, when and by whom, and when the printed cards arrived.

Existing coupons get card numbers in the order they were created within their batch.
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('coupons', sa.Column('card_no', sa.String(length=20), nullable=True))
    op.execute("""
        UPDATE coupons c
        SET card_no = 'B' || c.batch_id || '-' || lpad(s.n::text, 5, '0')
        FROM (SELECT id, row_number() OVER (PARTITION BY batch_id ORDER BY id) AS n FROM coupons) s
        WHERE c.id = s.id
    """)
    op.alter_column('coupons', 'card_no', existing_type=sa.String(length=20), nullable=False)
    op.create_unique_constraint('coupons_card_no_key', 'coupons', ['card_no'])

    op.add_column('coupon_batches', sa.Column('export_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('coupon_batches', sa.Column('last_exported_at', app.models.UTCDateTime(), nullable=True))
    op.add_column('coupon_batches', sa.Column('last_exported_by_id', sa.Integer(), nullable=True))
    op.create_foreign_key('coupon_batches_last_exported_by_id_fkey', 'coupon_batches', 'users',
                          ['last_exported_by_id'], ['id'])
    op.add_column('coupon_batches', sa.Column('printed_at', app.models.UTCDateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('coupon_batches', 'printed_at')
    op.drop_constraint('coupon_batches_last_exported_by_id_fkey', 'coupon_batches', type_='foreignkey')
    op.drop_column('coupon_batches', 'last_exported_by_id')
    op.drop_column('coupon_batches', 'last_exported_at')
    op.drop_column('coupon_batches', 'export_count')
    op.drop_constraint('coupons_card_no_key', 'coupons', type_='unique')
    op.drop_column('coupons', 'card_no')
