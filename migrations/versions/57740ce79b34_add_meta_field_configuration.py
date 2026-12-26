"""add meta field configuration

Revision ID: 57740ce79b34
Revises: a541b67ac72a
Create Date: 2026-11-24 19:43:18.950283

"""
from alembic import op
import sqlalchemy as sa

revision = '57740ce79b34'
down_revision = 'a541b67ac72a'
branch_labels = None
depends_on = None


def upgrade():
    # Only the new column; audit/soft-delete columns on dynamic tables are
    # managed at runtime by the metadata engine and must not be dropped here.
    with op.batch_alter_table('meta_fields', schema=None) as batch_op:
        batch_op.add_column(sa.Column('field_config', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('meta_fields', schema=None) as batch_op:
        batch_op.drop_column('field_config')
