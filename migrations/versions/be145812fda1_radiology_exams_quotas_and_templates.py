"""radiology exams quotas and templates

Revision ID: be145812fda1
Revises: 708406e4223f
Create Date: 2026-11-28 01:39:15.922059

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'be145812fda1'
down_revision = '708406e4223f'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'radiology_exams',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('modality', sa.String(length=80), nullable=False),
        sa.Column('body_part', sa.String(length=120), nullable=False),
        sa.Column('quota_per_day', sa.Integer(), nullable=True),
        sa.Column('report_template', sa.Text(), nullable=True),
        sa.Column('prep_instructions', sa.Text(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name', name='uq_radiology_exam_name'),
    )
    with op.batch_alter_table('radiology_orders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('exam_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_radiology_orders_exam_id'),
                              ['exam_id'], unique=False)
        batch_op.create_foreign_key('fk_radiology_orders_exam_id',
                                    'radiology_exams', ['exam_id'], ['id'])


def downgrade():
    with op.batch_alter_table('radiology_orders', schema=None) as batch_op:
        batch_op.drop_constraint('fk_radiology_orders_exam_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_radiology_orders_exam_id'))
        batch_op.drop_column('exam_id')
    op.drop_table('radiology_exams')
