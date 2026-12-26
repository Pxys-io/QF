"""encounter spine links

Revision ID: e57c7212db59
Revises: c0b497078381
Create Date: 2026-11-27 22:53:31.203425

Adds the canonical encounter link to appointments, medical records,
laboratory orders and invoices. The columns are nullable so existing rows
stay readable; historical records without a reliable visit remain unlinked.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e57c7212db59'
down_revision = 'c0b497078381'
branch_labels = None
depends_on = None


TABLES = ('appointments', 'billing', 'laboratory_tests', 'medical_records')


def upgrade():
    # SQLite cannot add a foreign-key constraint without rebuilding the table.
    # Legacy deployments have dependent rows, so add the nullable link and its
    # index directly; SQLAlchemy relationships enforce the logical link.
    for table in TABLES:
        op.add_column(table, sa.Column('encounter_id', sa.Integer(), nullable=True))
        op.create_index(f'ix_{table}_encounter_id', table, ['encounter_id'], unique=False)


def downgrade():
    for table in reversed(TABLES):
        op.drop_index(f'ix_{table}_encounter_id', table_name=table)
        op.drop_column(table, 'encounter_id')
