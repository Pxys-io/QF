"""clinical code dictionary

Revision ID: b3e8d1f6a4c2
Revises: a1f4c7e9b2d3
Create Date: 2026-11-24

"""
from alembic import op
import sqlalchemy as sa


revision = 'b3e8d1f6a4c2'
down_revision = 'a1f4c7e9b2d3'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'clinical_codes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('system', sa.String(length=30), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=False),
        sa.Column('source', sa.String(length=100), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('system', 'code', name='uq_clinical_code_system_code'),
    )
    with op.batch_alter_table('clinical_codes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clinical_codes_system'), ['system'], unique=False)
        batch_op.create_index(batch_op.f('ix_clinical_codes_code'), ['code'], unique=False)


def downgrade():
    with op.batch_alter_table('clinical_codes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clinical_codes_code'))
        batch_op.drop_index(batch_op.f('ix_clinical_codes_system'))
    op.drop_table('clinical_codes')
