"""notification settings and "Get alerts" for categories

Revision ID: 0015
Revises: 0014
Created: 2026-12-09

- alert_settings: per person, which alerts go to their phone (interests, profile views, new
  matches, plan & payment) and which home-screen categories they follow with "Get alerts".
  No row = everything on and no categories followed.
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'alert_settings',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('interests', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('profile_views', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('new_matches', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('account', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('categories', sa.String(300), nullable=False, server_default=''),
        sa.Column('updated_at', app.models.UTCDateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table('alert_settings')
