"""add clinics and doctor level

Revision ID: d24abb8f9417
Revises: 57740ce79b34
Create Date: 2026-11-24 20:38:39.489568

"""
from alembic import op
import sqlalchemy as sa

revision = 'd24abb8f9417'
down_revision = '57740ce79b34'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'clinics',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('display_name', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('open_time', sa.String(length=5), nullable=True),
        sa.Column('close_time', sa.String(length=5), nullable=True),
        sa.Column('slot_minutes', sa.Integer(), nullable=True),
        sa.Column('working_days', sa.String(length=30), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    # Runtime-managed audit/soft-delete columns are intentionally not touched.
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('doctor_level', sa.String(length=30), nullable=True))


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('doctor_level')
    op.drop_table('clinics')
