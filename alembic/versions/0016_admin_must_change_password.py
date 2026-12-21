"""admins choose their own password

Revision ID: 0016
Revises: 0015
Created: 2026-12-21

- users.must_change_password: set when another admin adds this admin or resets their password.
  Until they choose their own, the dashboard shows only the "Choose your password" screen and
  every admin endpoint answers 403 PASSWORD_CHANGE_REQUIRED.
"""
import sqlalchemy as sa
from alembic import op

revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'users', sa.Column('must_change_password', sa.Boolean(), nullable=False, server_default=sa.false())
    )


def downgrade() -> None:
    op.drop_column('users', 'must_change_password')
