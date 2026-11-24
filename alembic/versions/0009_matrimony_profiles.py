"""matrimony profiles

Revision ID: 0009
Revises: 0008
Created: 2026-11-24

Grows customer_profiles into the full matrimony profile from the design
("Direct Upload" form): personal details, horoscope details, qualifications,
family, preferences, status (DRAFT/SUBMITTED/APPROVED/REJECTED/HIDDEN), and
photos (new table profile_photos).

- full_name becomes name (+ a separate surname)
- date_of_birth becomes a plain date (no time or timezone)
- user_id may be empty: Admin can create a profile before the person has a login
- every existing profile gets a profile code like HP000012 and stays DRAFT
"""
import sqlalchemy as sa
from alembic import op

import app.models

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

TEXT_COLUMNS = [
    ("surname", 100), ("birthplace", 100), ("nakshatram", 50), ("rasi", 50), ("sign", 50),
    ("complexion", 50), ("fairness", 50), ("marital_status", 20), ("religion", 20), ("caste", 100),
    ("sub_caste", 100), ("gothram", 100), ("employed_at", 150), ("qualification", 150),
    ("annual_income", 50), ("profession", 150), ("current_address", 300), ("father_name", 150),
    ("father_occupation", 150), ("mother_name", 150), ("mother_occupation", 150),
    ("siblings_details", 500), ("native_place", 150), ("family_address", 300), ("contact_phone", 15),
    ("preference_1", 1000), ("preference_2", 1000), ("terms_version", 20), ("status_note", 255),
]


def upgrade() -> None:
    t = 'customer_profiles'
    op.alter_column(t, 'full_name', new_column_name='name')
    op.alter_column(t, 'user_id', existing_type=sa.Integer(), nullable=True)
    op.alter_column(t, 'date_of_birth', type_=sa.Date(), existing_type=app.models.UTCDateTime(),
                    postgresql_using='date_of_birth::date')

    op.add_column(t, sa.Column('profile_code', sa.String(length=12), nullable=True))
    op.add_column(t, sa.Column('status', sa.String(length=12), server_default='DRAFT', nullable=False))
    op.add_column(t, sa.Column('source', sa.String(length=10), server_default='APP', nullable=False))
    op.add_column(t, sa.Column('created_by_id', sa.Integer(), nullable=True))
    op.add_column(t, sa.Column('time_of_birth', sa.Time(), nullable=True))
    op.add_column(t, sa.Column('height_cm', sa.Integer(), nullable=True))
    op.add_column(t, sa.Column('siblings_count', sa.Integer(), nullable=True))
    for name, length in TEXT_COLUMNS:
        op.add_column(t, sa.Column(name, sa.String(length=length), nullable=True))
    for name in ('submitted_at', 'approved_at'):
        op.add_column(t, sa.Column(name, app.models.UTCDateTime(), nullable=True))
    op.add_column(t, sa.Column('approved_by_id', sa.Integer(), nullable=True))

    op.execute("UPDATE customer_profiles SET profile_code = 'HP' || lpad(id::text, 6, '0')")
    op.alter_column(t, 'profile_code', existing_type=sa.String(length=12), nullable=False)
    op.create_unique_constraint('customer_profiles_profile_code_key', t, ['profile_code'])
    op.create_foreign_key('customer_profiles_created_by_id_fkey', t, 'users', ['created_by_id'], ['id'])
    op.create_foreign_key('customer_profiles_approved_by_id_fkey', t, 'users', ['approved_by_id'], ['id'])
    op.create_index(op.f('ix_customer_profiles_status'), t, ['status'], unique=False)
    op.create_index(op.f('ix_customer_profiles_contact_phone'), t, ['contact_phone'], unique=False)

    op.create_table(
        'profile_photos',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('profile_id', sa.Integer(), nullable=False),
        sa.Column('storage_key', sa.String(length=200), nullable=False),
        sa.Column('content_type', sa.String(length=30), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('created_at', app.models.UTCDateTime(), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['profile_id'], ['customer_profiles.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('storage_key'),
    )
    op.create_index(op.f('ix_profile_photos_profile_id'), 'profile_photos', ['profile_id'], unique=False)
    op.execute('ALTER TABLE "profile_photos" ENABLE ROW LEVEL SECURITY')


def downgrade() -> None:
    t = 'customer_profiles'
    op.drop_index(op.f('ix_profile_photos_profile_id'), table_name='profile_photos')
    op.drop_table('profile_photos')
    op.drop_index(op.f('ix_customer_profiles_contact_phone'), table_name=t)
    op.drop_index(op.f('ix_customer_profiles_status'), table_name=t)
    op.drop_constraint('customer_profiles_approved_by_id_fkey', t, type_='foreignkey')
    op.drop_constraint('customer_profiles_created_by_id_fkey', t, type_='foreignkey')
    op.drop_constraint('customer_profiles_profile_code_key', t, type_='unique')
    for name in ('approved_by_id', 'approved_at', 'submitted_at', 'siblings_count', 'height_cm',
                 'time_of_birth', 'created_by_id', 'source', 'status', 'profile_code'):
        op.drop_column(t, name)
    for name, _ in TEXT_COLUMNS:
        op.drop_column(t, name)
    op.alter_column(t, 'date_of_birth', type_=app.models.UTCDateTime(), existing_type=sa.Date())
    op.alter_column(t, 'user_id', existing_type=sa.Integer(), nullable=False)
    op.alter_column(t, 'name', new_column_name='full_name')
