"""medical record procedures and treatment codes

Revision ID: c4f9e2a7b5d1
Revises: b3e8d1f6a4c2
Create Date: 2026-11-24

"""
from alembic import op
import sqlalchemy as sa


revision = 'c4f9e2a7b5d1'
down_revision = 'b3e8d1f6a4c2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('medical_records', schema=None) as batch_op:
        batch_op.add_column(sa.Column('procedures', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('treatment_codes', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('medical_records', schema=None) as batch_op:
        batch_op.drop_column('treatment_codes')
        batch_op.drop_column('procedures')
