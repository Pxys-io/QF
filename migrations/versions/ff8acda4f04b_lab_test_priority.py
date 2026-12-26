"""lab test priority

Revision ID: ff8acda4f04b
Revises: d24abb8f9417
Create Date: 2026-11-24 20:53:53.173277

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'ff8acda4f04b'
down_revision = 'd24abb8f9417'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('laboratory_tests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('priority', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('laboratory_tests', schema=None) as batch_op:
        batch_op.drop_column('priority')
