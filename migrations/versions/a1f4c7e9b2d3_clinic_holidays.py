"""clinic holidays

Revision ID: a1f4c7e9b2d3
Revises: ff8acda4f04b
Create Date: 2026-11-24

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1f4c7e9b2d3'
down_revision = 'ff8acda4f04b'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'clinic_holidays',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('clinic_id', sa.Integer(), nullable=False),
        sa.Column('holiday_date', sa.Date(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['clinic_id'], ['clinics.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('clinic_holidays', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_clinic_holidays_clinic_id'), ['clinic_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_clinic_holidays_holiday_date'), ['holiday_date'], unique=False)


def downgrade():
    with op.batch_alter_table('clinic_holidays', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_clinic_holidays_holiday_date'))
        batch_op.drop_index(batch_op.f('ix_clinic_holidays_clinic_id'))
    op.drop_table('clinic_holidays')
