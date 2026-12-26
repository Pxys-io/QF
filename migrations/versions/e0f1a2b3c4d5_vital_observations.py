"""vital observations

Revision ID: e0f1a2b3c4d5
Revises: d9e0f1a2b3c4
Create Date: 2026-11-28 19:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e0f1a2b3c4d5'
down_revision = 'd9e0f1a2b3c4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'vital_observations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('encounter_id', sa.Integer(), nullable=True),
        sa.Column('measured_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('temperature', sa.Float(), nullable=True),
        sa.Column('pulse', sa.Integer(), nullable=True),
        sa.Column('respiratory_rate', sa.Integer(), nullable=True),
        sa.Column('systolic', sa.Integer(), nullable=True),
        sa.Column('diastolic', sa.Integer(), nullable=True),
        sa.Column('spo2', sa.Integer(), nullable=True),
        sa.Column('weight', sa.Float(), nullable=True),
        sa.Column('height', sa.Float(), nullable=True),
        sa.Column('pain_score', sa.Integer(), nullable=True),
        sa.Column('gcs', sa.Integer(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('recorded_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['encounter_id'], ['encounters.id'], ),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ),
        sa.ForeignKeyConstraint(['recorded_by'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_vital_observations_patient_id', 'vital_observations',
                    ['patient_id'])
    op.create_index('ix_vital_observations_encounter_id', 'vital_observations',
                    ['encounter_id'])
    op.create_index('ix_vital_observations_measured_at', 'vital_observations',
                    ['measured_at'])
    # Backfill legacy JSON vitals into the new observation table.
    connection = op.get_bind()
    rows = connection.execute(sa.text(
        "SELECT patient_id, encounter_id, visit_date, vital_signs "
        "FROM medical_records WHERE vital_signs IS NOT NULL")).fetchall()
    import json
    for patient_id, encounter_id, visit_date, payload in rows:
        try:
            data = json.loads(payload) if isinstance(payload, str) else payload
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        bp = str(data.get('blood_pressure') or '').split('/')
        systolic = diastolic = None
        try:
            systolic = int(bp[0]) if len(bp) > 1 else None
            diastolic = int(bp[1]) if len(bp) > 1 else None
        except (TypeError, ValueError):
            pass

        def number(key, cast):
            try:
                return cast(data.get(key)) if data.get(key) not in (None, '') else None
            except (TypeError, ValueError):
                return None

        connection.execute(sa.text(
            "INSERT INTO vital_observations "
            "(patient_id, encounter_id, measured_at, temperature, pulse, "
            "respiratory_rate, systolic, diastolic, spo2, weight, height, "
            "pain_score, gcs, notes, created_at) "
            "VALUES (:patient_id, :encounter_id, :measured_at, :temperature, "
            ":pulse, :respiratory_rate, :systolic, :diastolic, :spo2, :weight, "
            ":height, :pain_score, :gcs, :notes, CURRENT_TIMESTAMP)"
        ), {
            'patient_id': patient_id, 'encounter_id': encounter_id,
            'measured_at': visit_date,
            'temperature': number('temperature', float),
            'pulse': number('pulse', int) or number('heart_rate', int),
            'respiratory_rate': number('respiratory_rate', int),
            'systolic': systolic, 'diastolic': diastolic,
            'spo2': number('spo2', int), 'weight': number('weight', float),
            'height': number('height', float),
            'pain_score': number('pain_score', int),
            'gcs': number('gcs', int), 'notes': data.get('notes'),
        })


def downgrade():
    op.drop_index('ix_vital_observations_measured_at',
                  table_name='vital_observations')
    op.drop_index('ix_vital_observations_encounter_id',
                  table_name='vital_observations')
    op.drop_index('ix_vital_observations_patient_id',
                  table_name='vital_observations')
    op.drop_table('vital_observations')
