"""memberships, mediator coupon packs, matching

Revision ID: 0011
Revises: 0010
Created: 2026-12-01

The app now follows the mobile design's model:
- customers buy a membership plan (Silver / Gold / Platinum) and can apply a mediator's
  coupon code at checkout
- mediators (after ID verification) buy coupon packs, sell the codes to families, earn a
  bonus when a family redeems one, and withdraw that bonus to their bank
- customers browse matches, send interests, shortlist and unlock contact numbers

Also adds the profile fields the design asks for (mother tongue, diet, family type,
structured partner preference, privacy switches) and when each user was last active.
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

NEW_TABLES = (
    'membership_plans', 'partner_profiles', 'coupon_packs', 'pack_orders', 'partner_coupons', 'memberships',
    'partner_ledger', 'payouts', 'interests', 'shortlists', 'contact_views', 'profile_blocks',
)

PROFILE_COLUMNS = [
    ('profile_for', sa.String(10)), ('mother_tongue', sa.String(50)), ('diet', sa.String(20)),
    ('about', sa.String(1000)), ('family_type', sa.String(10)), ('family_values', sa.String(12)),
    ('contact_person', sa.String(100)), ('education_field', sa.String(20)), ('college', sa.String(150)),
    ('dosham', sa.String(20)), ('pref_age_min', sa.Integer()), ('pref_age_max', sa.Integer()),
    ('pref_height_min_cm', sa.Integer()), ('pref_height_max_cm', sa.Integer()),
    ('pref_communities', sa.String(300)), ('pref_locations', sa.String(300)), ('pref_education', sa.String(200)),
    ('pref_marital_status', sa.String(100)),
]
PROFILE_SWITCHES = ('hide_income', 'horoscope_private', 'blur_photos')


def _ts(name, nullable=True, now=False):
    return sa.Column(
        name, app.models.UTCDateTime(), nullable=nullable, server_default=sa.text('now()') if now else None
    )


def upgrade() -> None:
    op.add_column('users', sa.Column('referred_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=True))
    op.add_column('users', _ts('last_active_at'))
    for name, type_ in PROFILE_COLUMNS:
        op.add_column('customer_profiles', sa.Column(name, type_, nullable=True))
    for name in PROFILE_SWITCHES:
        op.add_column('customer_profiles', sa.Column(name, sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('payments', sa.Column('order_ref', sa.Integer(), nullable=True))
    op.add_column('payments', sa.Column('method', sa.String(12), nullable=True))

    plans = op.create_table(
        'membership_plans',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('code', sa.String(12), nullable=False, unique=True),
        sa.Column('name', sa.String(30), nullable=False),
        sa.Column('months', sa.Integer(), nullable=False),
        sa.Column('price', sa.Numeric(12, 2), nullable=False),
        sa.Column('interest_limit', sa.Integer()),
        sa.Column('contact_limit', sa.Integer()),
        sa.Column('horoscope_limit', sa.Integer()),
        sa.Column('features', sa.String(200), nullable=False),
        sa.Column('popular', sa.Boolean(), nullable=False),
        sa.Column('rank', sa.Integer(), nullable=False),
        sa.Column('coupon_discount', sa.Numeric(12, 2), nullable=False),
        sa.Column('redeem_bonus', sa.Numeric(12, 2), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
    )
    op.create_table(
        'partner_profiles',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('business_name', sa.String(150)),
        sa.Column('city', sa.String(100)),
        sa.Column('kyc_status', sa.String(14), nullable=False),
        sa.Column('kyc_note', sa.String(255)),
        sa.Column('id_proof_key', sa.String(200)),
        sa.Column('id_proof_type', sa.String(30)),
        _ts('kyc_submitted_at'),
        _ts('kyc_decided_at'),
        sa.Column('bank_holder', sa.String(100)),
        sa.Column('bank_name', sa.String(60)),
        sa.Column('bank_ifsc', sa.String(11)),
        sa.Column('bank_account', sa.String(20)),
        sa.Column('referral_code', sa.String(12), nullable=False, unique=True),
        _ts('created_at', False, True),
        _ts('updated_at', False, True),
    )
    packs = op.create_table(
        'coupon_packs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('membership_plans.id'), nullable=False),
        sa.Column('name', sa.String(30), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False),
        sa.Column('unit_price', sa.Numeric(12, 2), nullable=False),
        sa.Column('badge', sa.String(20)),
        sa.Column('active', sa.Boolean(), nullable=False),
    )
    op.create_table(
        'pack_orders',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('mediator_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('pack_id', sa.Integer(), sa.ForeignKey('coupon_packs.id'), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('coupon_count', sa.Integer(), nullable=False),
        sa.Column('subtotal', sa.Numeric(12, 2), nullable=False),
        sa.Column('gst', sa.Numeric(12, 2), nullable=False),
        sa.Column('total', sa.Numeric(12, 2), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        _ts('paid_at'),
        _ts('created_at', False, True),
    )
    op.create_table(
        'partner_coupons',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('code', sa.String(20), nullable=False, unique=True),
        sa.Column('mediator_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('membership_plans.id'), nullable=False),
        sa.Column('order_id', sa.Integer(), sa.ForeignKey('pack_orders.id'), nullable=False),
        sa.Column('unit_cost', sa.Numeric(12, 2), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        _ts('expires_at', False),
        sa.Column('sold_to_name', sa.String(100)),
        sa.Column('sold_to_phone', sa.String(15)),
        sa.Column('sold_price', sa.Numeric(12, 2)),
        sa.Column('shared_via', sa.String(10)),
        _ts('sold_at'),
        sa.Column('redeemed_by_id', sa.Integer(), sa.ForeignKey('users.id')),
        _ts('redeemed_at'),
        _ts('created_at', False, True),
    )
    op.create_index('partner_coupons_mediator_status_idx', 'partner_coupons', ['mediator_id', 'status'])
    op.create_table(
        'memberships',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('membership_plans.id'), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('price', sa.Numeric(12, 2), nullable=False),
        sa.Column('discount', sa.Numeric(12, 2), nullable=False),
        sa.Column('gst', sa.Numeric(12, 2), nullable=False),
        sa.Column('total', sa.Numeric(12, 2), nullable=False),
        sa.Column('coupon_id', sa.Integer(), sa.ForeignKey('partner_coupons.id')),
        _ts('starts_at'),
        _ts('ends_at'),
        _ts('created_at', False, True),
    )
    op.create_table(
        'partner_ledger',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('mediator_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('amount', sa.Numeric(12, 2), nullable=False),
        sa.Column('reference', sa.String(60), nullable=False, unique=True),
        sa.Column('title', sa.String(120), nullable=False),
        sa.Column('detail', sa.String(120)),
        _ts('created_at', False, True),
    )
    op.create_index('partner_ledger_mediator_created_idx', 'partner_ledger', ['mediator_id', 'created_at'])
    op.create_table(
        'payouts',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('mediator_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False, index=True),
        sa.Column('amount', sa.Numeric(12, 2), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('bank_label', sa.String(80), nullable=False),
        sa.Column('expected_on', sa.Date(), nullable=False),
        sa.Column('utr', sa.String(40)),
        sa.Column('failure_reason', sa.String(255)),
        _ts('decided_at'),
        _ts('created_at', False, True),
    )
    op.create_table(
        'interests',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('from_user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False,
                  index=True),
        sa.Column('to_profile_id', sa.Integer(), sa.ForeignKey('customer_profiles.id', ondelete='CASCADE'),
                  nullable=False, index=True),
        sa.Column('status', sa.String(10), nullable=False),
        _ts('responded_at'),
        _ts('created_at', False, True),
        sa.UniqueConstraint('from_user_id', 'to_profile_id', name='interest_once'),
    )
    for table, extra in (
        ('shortlists', []),
        ('contact_views', [sa.Column('membership_id', sa.Integer(), sa.ForeignKey('memberships.id'))]),
        ('profile_blocks', [
            sa.Column('reason', sa.String(300)),
            sa.Column('reported', sa.Boolean(), nullable=False, server_default='false'),
        ]),
    ):
        op.create_table(
            table,
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('profile_id', sa.Integer(), sa.ForeignKey('customer_profiles.id', ondelete='CASCADE'),
                      primary_key=True),
            *extra,
            _ts('created_at', False, True),
        )

    for table in NEW_TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')

    # Starting prices from the mobile design. Admin can change them later.
    op.bulk_insert(plans, [
        dict(id=1, code='SILVER', name='Silver', months=3, price=4999, interest_limit=50, contact_limit=20,
             horoscope_limit=0, features='All profiles & photos · 50 interests', popular=False, rank=1,
             coupon_discount=1000, redeem_bonus=500, active=True),
        dict(id=2, code='GOLD', name='Gold', months=6, price=7999, interest_limit=None, contact_limit=60,
             horoscope_limit=10, features='Unlimited interests · 60 contacts · Horoscope', popular=True, rank=2,
             coupon_discount=1500, redeem_bonus=900, active=True),
        dict(id=3, code='PLATINUM', name='Platinum', months=12, price=14999, interest_limit=None, contact_limit=None,
             horoscope_limit=None, features='Personal matchmaker · Unlimited contacts', popular=False, rank=3,
             coupon_discount=2500, redeem_bonus=1500, active=True),
    ])
    rows = []
    for plan_id, prices in ((1, (450, 400, 325)), (2, (700, 600, 500)), (3, (1200, 1000, 850))):
        for (name, size, badge), price in zip(
            (('Starter', 10, None), ('Bureau', 25, 'Best value'), ('Pro', 50, None)), prices, strict=True
        ):
            rows.append(dict(plan_id=plan_id, name=name, size=size, unit_price=price, badge=badge, active=True))
    op.bulk_insert(packs, rows)
    op.execute("SELECT setval('membership_plans_id_seq', 3)")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
    op.drop_column('payments', 'method')
    op.drop_column('payments', 'order_ref')
    for name in PROFILE_SWITCHES:
        op.drop_column('customer_profiles', name)
    for name, _ in PROFILE_COLUMNS:
        op.drop_column('customer_profiles', name)
    op.drop_column('users', 'last_active_at')
    op.drop_column('users', 'referred_by_id')
