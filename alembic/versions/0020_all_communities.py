"""all communities, worldwide: state, and religion / mother tongue preferences

Revision ID: 0020
Revises: 0019
Created: 2027-01-01

Haldi is now for every religion and community, in India and abroad. Profiles get a state
(or province) next to city and country, and partner preferences can name religions and
mother tongues. Religion values widen (MUSLIM, SIKH, JAIN, ...) but the column is already text.
"""
import sqlalchemy as sa
from alembic import op

revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('customer_profiles', sa.Column('state', sa.String(100), nullable=True))
    op.add_column('customer_profiles', sa.Column('pref_religions', sa.String(200), nullable=True))
    op.add_column('customer_profiles', sa.Column('pref_mother_tongues', sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column('customer_profiles', 'pref_mother_tongues')
    op.drop_column('customer_profiles', 'pref_religions')
    op.drop_column('customer_profiles', 'state')
