"""drop the unused "blur photos" and "hide income" switches

Revision ID: 0018
Revises: 0017
Created: 2026-12-22

Only members with an active plan can see profiles, so hiding income or blurring photos "from
people without a membership" never applied. The app no longer offers either switch.
"""
import sqlalchemy as sa
from alembic import op

revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column('customer_profiles', 'blur_photos')
    op.drop_column('customer_profiles', 'hide_income')


def downgrade() -> None:
    for column in ('hide_income', 'blur_photos'):
        op.add_column(
            'customer_profiles', sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false())
        )
