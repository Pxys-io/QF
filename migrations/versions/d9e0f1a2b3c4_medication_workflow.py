"""medication preparation and administration

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-11-28 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd9e0f1a2b3c4'
down_revision = 'c8d9e0f1a2b3'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('pharmacy_dispenses', sa.Column('route', sa.String(length=50), nullable=True))
    op.add_column('pharmacy_dispenses', sa.Column('instructions', sa.Text(), nullable=True))
    op.add_column('pharmacy_dispenses', sa.Column('prepared_by', sa.Integer(), nullable=True))
    op.add_column('pharmacy_dispenses', sa.Column('prepared_at', sa.TIMESTAMP(), nullable=True))
    op.create_table(
        'medication_administrations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('encounter_id', sa.Integer(), nullable=True),
        sa.Column('dispense_id', sa.Integer(), nullable=True),
        sa.Column('medication_name', sa.String(length=200), nullable=False),
        sa.Column('dose', sa.String(length=120), nullable=True),
        sa.Column('route', sa.String(length=50), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('administered_by', sa.Integer(), nullable=True),
        sa.Column('administered_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['administered_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['dispense_id'], ['pharmacy_dispenses.id'], ),
        sa.ForeignKeyConstraint(['encounter_id'], ['encounters.id'], ),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_medication_administrations_patient_id',
                    'medication_administrations', ['patient_id'])
    op.create_index('ix_medication_administrations_encounter_id',
                    'medication_administrations', ['encounter_id'])
    op.create_index('ix_medication_administrations_dispense_id',
                    'medication_administrations', ['dispense_id'])
    op.create_index('ix_medication_administrations_status',
                    'medication_administrations', ['status'])
    op.create_index('ix_medication_administrations_administered_at',
                    'medication_administrations', ['administered_at'])


def downgrade():
    op.drop_index('ix_medication_administrations_administered_at',
                  table_name='medication_administrations')
    op.drop_index('ix_medication_administrations_status',
                  table_name='medication_administrations')
    op.drop_index('ix_medication_administrations_dispense_id',
                  table_name='medication_administrations')
    op.drop_index('ix_medication_administrations_encounter_id',
                  table_name='medication_administrations')
    op.drop_index('ix_medication_administrations_patient_id',
                  table_name='medication_administrations')
    op.drop_table('medication_administrations')
    op.drop_column('pharmacy_dispenses', 'prepared_at')
    op.drop_column('pharmacy_dispenses', 'prepared_by')
    op.drop_column('pharmacy_dispenses', 'instructions')
    op.drop_column('pharmacy_dispenses', 'route')
