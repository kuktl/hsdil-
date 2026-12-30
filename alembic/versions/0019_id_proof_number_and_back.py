"""mediator ID proof: the ID number and the back side of the card

Revision ID: 0019
Revises: 0018
Created: 2026-12-30

Mediators now choose Aadhaar, PAN, Voter ID or driving licence, type the ID number, and upload
the front and (except PAN) the back. Only the last 4 digits of an Aadhaar number are stored.
"""
import sqlalchemy as sa
from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('partner_profiles', sa.Column('id_proof_number', sa.String(30), nullable=True))
    op.add_column('partner_profiles', sa.Column('id_proof_back_key', sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column('partner_profiles', 'id_proof_back_key')
    op.drop_column('partner_profiles', 'id_proof_number')
