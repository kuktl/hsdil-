"""printed coupon batches

Revision ID: 0012
Revises: 0011
Created: 2026-12-08

Mediators no longer buy coupon packs in the app. Admin generates a batch of coupons for a
mediator, prints them as cards and hands them over; the mediator gives a card to a family,
who enters the code at checkout for the plan discount. The mediator pays nothing and still
earns the bonus when a code is redeemed.

- coupon_print_batches: one row per batch Admin generated (who for, which plan, how many,
  when printed and handed over)
- partner_coupons: batch_id and a printed card number; order_id is now optional because
  printed coupons don't come from a pack order
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'coupon_print_batches',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('mediator_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('membership_plans.id'), nullable=False),
        sa.Column('count', sa.Integer(), nullable=False),
        sa.Column('expires_at', app.models.UTCDateTime(), nullable=False),
        sa.Column('note', sa.String(length=200), nullable=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('printed_at', app.models.UTCDateTime(), nullable=True),
        sa.Column('print_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('handed_over_at', app.models.UTCDateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_coupon_print_batches_mediator_id', 'coupon_print_batches', ['mediator_id'])
    op.execute('ALTER TABLE "coupon_print_batches" ENABLE ROW LEVEL SECURITY')

    op.add_column('partner_coupons', sa.Column('batch_id', sa.Integer(), sa.ForeignKey('coupon_print_batches.id'), nullable=True))
    op.add_column('partner_coupons', sa.Column('card_no', sa.String(length=20), nullable=True))
    op.create_index('ix_partner_coupons_batch_id', 'partner_coupons', ['batch_id'])
    op.create_unique_constraint('partner_coupons_card_no_key', 'partner_coupons', ['card_no'])
    op.alter_column('partner_coupons', 'order_id', existing_type=sa.Integer(), nullable=True)
    # Pack buying is gone; switch the packs off so nothing offers them.
    op.execute('UPDATE coupon_packs SET active = false')


def downgrade() -> None:
    op.execute('UPDATE coupon_packs SET active = true')
    op.execute('DELETE FROM partner_coupons WHERE order_id IS NULL')
    op.alter_column('partner_coupons', 'order_id', existing_type=sa.Integer(), nullable=False)
    op.drop_constraint('partner_coupons_card_no_key', 'partner_coupons', type_='unique')
    op.drop_index('ix_partner_coupons_batch_id', 'partner_coupons')
    op.drop_column('partner_coupons', 'card_no')
    op.drop_column('partner_coupons', 'batch_id')
    op.drop_index('ix_coupon_print_batches_mediator_id', 'coupon_print_batches')
    op.drop_table('coupon_print_batches')
