"""new plan prices, Platinum for 1 year, profiles go live without review

Revision ID: 0017
Revises: 0016
Created: 2026-12-22

- Plans: Gold ₹999 / 3 months, Silver ₹2,999 / 6 months, Platinum ₹3,999 / 12 months
  (Platinum no longer "never expires"). Mediator coupons take 20% off; the mediator earns 10%.
- Active "never expires" memberships now end 12 months after they started.
- Profiles no longer wait for Admin: any profile still waiting for review goes live now.
- Every plan lasts at least one month (months > 0).
"""
from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None

FEATURES = 'All profiles & photos · Phone numbers · WhatsApp'
PLANS = [
    # code, months, price, coupon discount (20%), mediator bonus (10%), features
    ('GOLD', 3, 999, 200, 100, FEATURES),
    ('SILVER', 6, 2999, 600, 300, FEATURES),
    ('PLATINUM', 12, 3999, 800, 400, FEATURES + ' · Featured profile'),
]


def upgrade() -> None:
    for code, months, price, discount, bonus, features in PLANS:
        op.execute(
            f"UPDATE membership_plans SET months = {months}, price = {price}, coupon_discount = {discount}, "
            f"redeem_bonus = {bonus}, features = '{features}' WHERE code = '{code}'"
        )
    op.execute(
        "UPDATE memberships SET ends_at = starts_at + interval '12 months' "
        "WHERE starts_at IS NOT NULL AND ends_at > starts_at + interval '50 years'"
    )
    op.execute(
        "UPDATE customer_profiles SET status = 'APPROVED', approved_at = coalesce(submitted_at, now()) "
        "WHERE status = 'SUBMITTED'"
    )
    op.create_check_constraint('membership_plans_months_positive', 'membership_plans', 'months > 0')


def downgrade() -> None:
    op.drop_constraint('membership_plans_months_positive', 'membership_plans', type_='check')
    for code, months, price, discount, bonus, features in [
        ('GOLD', 3, 2999, 1500, 900, FEATURES),
        ('SILVER', 6, 6999, 1000, 500, FEATURES),
        ('PLATINUM', 0, 11000, 2500, 1500, 'Never expires · All profiles · Phone numbers'),
    ]:
        op.execute(
            f"UPDATE membership_plans SET months = {months}, price = {price}, coupon_discount = {discount}, "
            f"redeem_bonus = {bonus}, features = '{features}' WHERE code = '{code}'"
        )
