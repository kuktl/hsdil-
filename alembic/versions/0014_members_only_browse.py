"""members-only app: browse categories, profile views, lifetime plan

Revision ID: 0014
Revises: 0013
Created: 2026-12-08

The reworked app (Figma "Complete App Flow") is members-only, with an OLX-style home that
browses profiles by category (NRI, Software, Government, Business, Divorcee...).

- customer_profiles.country: where the person lives; anything other than India is NRI
- customer_profiles.job_sector: Software, Government, Business, Self-employed, Agriculture...
- customer_profiles.horoscope_key / horoscope_type: an uploaded horoscope (photo or PDF)
- profile_views: who opened whose profile, for "Who viewed my profile" and "Most viewed"
- plans: Gold 3 months ₹2,999, Silver 6 months ₹6,999, Platinum ₹11,000 for life
  (months = 0 means it never expires). Every plan shows all profiles and phone numbers.
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('customer_profiles', sa.Column('country', sa.String(60), nullable=True))
    op.add_column('customer_profiles', sa.Column('job_sector', sa.String(20), nullable=True))
    op.add_column('customer_profiles', sa.Column('horoscope_key', sa.String(200), nullable=True))
    op.add_column('customer_profiles', sa.Column('horoscope_type', sa.String(30), nullable=True))
    op.create_index('ix_customer_profiles_country', 'customer_profiles', ['country'])
    op.create_index('ix_customer_profiles_job_sector', 'customer_profiles', ['job_sector'])

    op.create_table(
        'profile_views',
        sa.Column('viewer_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column(
            'profile_id', sa.Integer(), sa.ForeignKey('customer_profiles.id', ondelete='CASCADE'), primary_key=True
        ),
        sa.Column('times', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('first_viewed_at', app.models.UTCDateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('last_viewed_at', app.models.UTCDateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_profile_views_profile_id', 'profile_views', ['profile_id', 'last_viewed_at'])
    op.execute('ALTER TABLE "profile_views" ENABLE ROW LEVEL SECURITY')

    plans = (
        ('GOLD', 'Gold', 3, 2999, True, 1, 'All profiles & photos · Phone numbers · WhatsApp'),
        ('SILVER', 'Silver', 6, 6999, False, 2, 'All profiles & photos · Phone numbers · WhatsApp'),
        ('PLATINUM', 'Platinum', 0, 11000, False, 3, 'Never expires · All profiles · Phone numbers'),
    )
    for code, name, months, price, popular, rank, features in plans:
        op.execute(
            sa.text(
                "UPDATE membership_plans SET name=:name, months=:months, price=:price, popular=:popular, rank=:rank,"
                " features=:features, interest_limit=NULL, contact_limit=NULL, horoscope_limit=NULL WHERE code=:code"
            ).bindparams(
                code=code, name=name, months=months, price=price, popular=popular, rank=rank, features=features
            )
        )


def downgrade() -> None:
    op.drop_table('profile_views')
    op.drop_index('ix_customer_profiles_job_sector', 'customer_profiles')
    op.drop_index('ix_customer_profiles_country', 'customer_profiles')
    for col in ('horoscope_type', 'horoscope_key', 'job_sector', 'country'):
        op.drop_column('customer_profiles', col)
