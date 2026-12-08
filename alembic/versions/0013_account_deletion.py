"""account deletion

Revision ID: 0013
Revises: 0012
Created: 2026-12-08

Apple and Google require that people can delete their account from inside the app. A deleted
account is anonymised rather than removed: personal details, photos, ID proof and bank details
are erased, while memberships, payments and earnings stay for tax records.

- users.deleted_at: when the person deleted their account
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('deleted_at', app.models.UTCDateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'deleted_at')
