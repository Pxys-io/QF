"""patient clinical profile

Revision ID: f5a6b7c8d9e0
Revises: e4f5a6b7c8d9
Create Date: 2026-11-28 14:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f5a6b7c8d9e0'
down_revision = 'e4f5a6b7c8d9'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'patient_profile_entries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=80), nullable=True),
        sa.Column('severity', sa.String(length=30), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=True),
        sa.Column('onset_date', sa.Date(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('recorded_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ),
        sa.ForeignKeyConstraint(['recorded_by'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_patient_profile_entries_patient_id',
                    'patient_profile_entries', ['patient_id'])
    op.create_index('ix_patient_profile_entries_category',
                    'patient_profile_entries', ['category'])
    op.create_index('ix_patient_profile_entries_status',
                    'patient_profile_entries', ['status'])


def downgrade():
    op.drop_index('ix_patient_profile_entries_status',
                  table_name='patient_profile_entries')
    op.drop_index('ix_patient_profile_entries_category',
                  table_name='patient_profile_entries')
    op.drop_index('ix_patient_profile_entries_patient_id',
                  table_name='patient_profile_entries')
    op.drop_table('patient_profile_entries')
