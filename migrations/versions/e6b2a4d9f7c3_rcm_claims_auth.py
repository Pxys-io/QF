"""RCM: payers, claims, prior authorizations, charge rules

Revision ID: e6b2a4d9f7c3
Revises: d5a1f3c8e6b2
Create Date: 2026-11-24

"""
from alembic import op
import sqlalchemy as sa


revision = 'e6b2a4d9f7c3'
down_revision = 'd5a1f3c8e6b2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'payers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=30), nullable=True),
        sa.Column('contact', sa.String(length=200), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
        sa.UniqueConstraint('code'),
    )
    op.create_table(
        'prior_authorizations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('payer_id', sa.Integer(), nullable=True),
        sa.Column('service_code', sa.String(length=30), nullable=True),
        sa.Column('service_name', sa.String(length=200), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('auth_number', sa.String(length=60), nullable=True),
        sa.Column('requested_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('decided_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('valid_until', sa.Date(), nullable=True),
        sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id']),
        sa.ForeignKeyConstraint(['payer_id'], ['payers.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_prior_authorizations_patient_id', 'prior_authorizations', ['patient_id'])
    op.create_index('ix_prior_authorizations_status', 'prior_authorizations', ['status'])
    op.create_table(
        'claims',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('claim_number', sa.String(length=50), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('payer_id', sa.Integer(), nullable=True),
        sa.Column('billing_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('total_amount', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('approved_amount', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('denial_reason', sa.Text(), nullable=True),
        sa.Column('scrub_notes', sa.Text(), nullable=True),
        sa.Column('submitted_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('last_response_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('resubmission_count', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id']),
        sa.ForeignKeyConstraint(['payer_id'], ['payers.id']),
        sa.ForeignKeyConstraint(['billing_id'], ['billing.id']),
        sa.ForeignKeyConstraint(['created_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('claim_number'),
    )
    op.create_index('ix_claims_patient_id', 'claims', ['patient_id'])
    op.create_index('ix_claims_status', 'claims', ['status'])
    op.create_table(
        'claim_lines',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('claim_id', sa.Integer(), nullable=False),
        sa.Column('service_code', sa.String(length=30), nullable=True),
        sa.Column('description', sa.String(length=200), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=True),
        sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('trigger_source', sa.String(length=60), nullable=True),
        sa.ForeignKeyConstraint(['claim_id'], ['claims.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_claim_lines_claim_id', 'claim_lines', ['claim_id'])
    op.create_table(
        'claim_events',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('claim_id', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(length=40), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=True),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['claim_id'], ['claims.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_claim_events_claim_id', 'claim_events', ['claim_id'])
    op.create_table(
        'charge_rules',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('trigger_key', sa.String(length=120), nullable=False),
        sa.Column('service_code', sa.String(length=30), nullable=False),
        sa.Column('requires_auth', sa.Boolean(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('trigger_key'),
    )


def downgrade():
    op.drop_table('charge_rules')
    op.drop_table('claim_events')
    op.drop_table('claim_lines')
    op.drop_table('claims')
    op.drop_table('prior_authorizations')
    op.drop_table('payers')
