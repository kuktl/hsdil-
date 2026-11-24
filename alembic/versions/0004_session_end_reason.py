"""session end reason

Revision ID: 0004
Revises: 0003
Created: 2026-11-18

Records WHY a login session ended (refresh_tokens.revoked_reason):
ROTATED, LOGOUT, PASSWORD_CHANGED, BLOCKED or REUSE_DETECTED.

Only a ROTATED token that comes back is treated as possible theft (log out everywhere).
A token ended by a password change or logout just gets "please log in again", so an
old phone can't accidentally log out the phone that changed the password.
Sessions that ended before this column existed have no reason and are treated as ROTATED.
"""
import sqlalchemy as sa
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('refresh_tokens', sa.Column('revoked_reason', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('refresh_tokens', 'revoked_reason')
