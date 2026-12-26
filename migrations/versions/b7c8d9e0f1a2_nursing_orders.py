"""nursing orders

Revision ID: b7c8d9e0f1a2
Revises: a6b7c8d9e0f1
Create Date: 2026-11-28 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b7c8d9e0f1a2'
down_revision = 'a6b7c8d9e0f1'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'nursing_orders',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.Integer(), nullable=False),
        sa.Column('encounter_id', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('instructions', sa.Text(), nullable=True),
        sa.Column('frequency', sa.String(length=120), nullable=True),
        sa.Column('start_date', sa.Date(), nullable=True),
        sa.Column('end_date', sa.Date(), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=True),
        sa.Column('ordered_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['encounter_id'], ['encounters.id'], ),
        sa.ForeignKeyConstraint(['ordered_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['patient_id'], ['patients.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_nursing_orders_patient_id', 'nursing_orders',
                    ['patient_id'])
    op.create_index('ix_nursing_orders_encounter_id', 'nursing_orders',
                    ['encounter_id'])
    op.create_index('ix_nursing_orders_status', 'nursing_orders', ['status'])
    op.create_table(
        'nursing_order_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(length=30), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('logged_by', sa.Integer(), nullable=True),
        sa.Column('logged_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['logged_by'], ['users.id'], ),
        sa.ForeignKeyConstraint(['order_id'], ['nursing_orders.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_nursing_order_logs_order_id', 'nursing_order_logs',
                    ['order_id'])
    op.create_index('ix_nursing_order_logs_logged_at', 'nursing_order_logs',
                    ['logged_at'])


def downgrade():
    op.drop_index('ix_nursing_order_logs_logged_at', table_name='nursing_order_logs')
    op.drop_index('ix_nursing_order_logs_order_id', table_name='nursing_order_logs')
    op.drop_table('nursing_order_logs')
    op.drop_index('ix_nursing_orders_status', table_name='nursing_orders')
    op.drop_index('ix_nursing_orders_encounter_id', table_name='nursing_orders')
    op.drop_index('ix_nursing_orders_patient_id', table_name='nursing_orders')
    op.drop_table('nursing_orders')
