"""leads, payments, notifications

Revision ID: 0010
Revises: 0009
Created: 2026-11-24

- leads: numbers left on the landing website (notify me, call back, verified sign-up)
- payments: ready for wallet top-ups (purpose, paid_at, failure_reason; batch and
  coupon count are no longer required, since mediators don't buy cards per batch)
- notifications: in-app messages (and later push) for each person
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'leads',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('type', sa.String(length=30), nullable=False),
        sa.Column('phone', sa.String(length=15), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=True),
        sa.Column('looking_for', sa.String(length=30), nullable=True),
        sa.Column('best_time', sa.String(length=50), nullable=True),
        sa.Column('intent', sa.String(length=50), nullable=True),
        sa.Column('page', sa.String(length=300), nullable=True),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    for col in ('type', 'phone', 'status'):
        op.create_index(op.f(f'ix_leads_{col}'), 'leads', [col], unique=False)

    op.add_column('payments', sa.Column('purpose', sa.String(length=20), server_default='WALLET_TOPUP', nullable=False))
    op.add_column('payments', sa.Column('paid_at', app.models.UTCDateTime(), nullable=True))
    op.add_column('payments', sa.Column('failure_reason', sa.String(length=255), nullable=True))
    op.alter_column('payments', 'batch_id', existing_type=sa.Integer(), nullable=True)
    op.alter_column('payments', 'coupon_count', existing_type=sa.Integer(), nullable=True)

    op.create_table(
        'notifications',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=40), nullable=False),
        sa.Column('title', sa.String(length=120), nullable=False),
        sa.Column('body', sa.String(length=500), nullable=False),
        sa.Column('read_at', app.models.UTCDateTime(), nullable=True),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('notifications_user_created_idx', 'notifications', ['user_id', 'created_at'], unique=False)
    for table in ('leads', 'notifications'):
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    op.drop_index('notifications_user_created_idx', table_name='notifications')
    op.drop_table('notifications')
    op.alter_column('payments', 'coupon_count', existing_type=sa.Integer(), nullable=False)
    op.alter_column('payments', 'batch_id', existing_type=sa.Integer(), nullable=False)
    op.drop_column('payments', 'failure_reason')
    op.drop_column('payments', 'paid_at')
    op.drop_column('payments', 'purpose')
    for col in ('status', 'phone', 'type'):
        op.drop_index(op.f(f'ix_leads_{col}'), table_name='leads')
    op.drop_table('leads')
