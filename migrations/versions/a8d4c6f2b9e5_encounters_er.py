"""encounters, emergency workflow, admissions

Revision ID: a8d4c6f2b9e5
Revises: f7c3b5e1a8d4
Create Date: 2026-11-25

"""
from alembic import op
import sqlalchemy as sa


revision = 'a8d4c6f2b9e5'
down_revision = 'f7c3b5e1a8d4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'encounters',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('encounter_number', sa.String(length=50), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('encounter_type', sa.String(length=30), nullable=False),
        sa.Column('status', sa.String(length=30), nullable=True),
        sa.Column('doctor_id', sa.Integer(), nullable=True),
        sa.Column('department_id', sa.Integer(), nullable=True),
        sa.Column('chief_complaint', sa.Text(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('arrival_time', sa.TIMESTAMP(), nullable=True),
        sa.Column('triage_level', sa.Integer(), nullable=True),
        sa.Column('triage_notes', sa.Text(), nullable=True),
        sa.Column('zone', sa.String(length=30), nullable=True),
        sa.Column('vital_signs', sa.JSON(), nullable=True),
        sa.Column('ward', sa.String(length=100), nullable=True),
        sa.Column('bed', sa.String(length=50), nullable=True),
        sa.Column('admitted_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('discharged_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('parent_encounter_id', sa.Integer(), nullable=True),
        sa.Column('disposition', sa.String(length=50), nullable=True),
        sa.Column('disposition_notes', sa.Text(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id']),
        sa.ForeignKeyConstraint(['doctor_id'], ['users.id']),
        sa.ForeignKeyConstraint(['department_id'], ['clinics.id']),
        sa.ForeignKeyConstraint(['parent_encounter_id'], ['encounters.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('encounter_number'),
    )
    op.create_index('ix_encounters_patient_id', 'encounters', ['patient_id'])
    op.create_index('ix_encounters_encounter_type', 'encounters', ['encounter_type'])
    op.create_index('ix_encounters_status', 'encounters', ['status'])
    op.create_table(
        'encounter_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('encounter_id', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(length=40), nullable=False),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['encounter_id'], ['encounters.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_encounter_events_encounter_id', 'encounter_events', ['encounter_id'])


def downgrade():
    op.drop_table('encounter_events')
    op.drop_table('encounters')
