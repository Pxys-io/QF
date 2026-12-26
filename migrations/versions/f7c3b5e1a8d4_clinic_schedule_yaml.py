"""clinic YAML scheduling rules

Revision ID: f7c3b5e1a8d4
Revises: e6b2a4d9f7c3
Create Date: 2026-11-25

"""
from alembic import op
import sqlalchemy as sa


revision = 'f7c3b5e1a8d4'
down_revision = 'e6b2a4d9f7c3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('clinics', schema=None) as batch_op:
        batch_op.add_column(sa.Column('schedule_yaml', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('clinics', schema=None) as batch_op:
        batch_op.drop_column('schedule_yaml')
