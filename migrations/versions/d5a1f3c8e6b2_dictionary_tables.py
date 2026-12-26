"""medication/lab/service dictionaries

Revision ID: d5a1f3c8e6b2
Revises: c4f9e2a7b5d1
Create Date: 2026-11-24

"""
from alembic import op
import sqlalchemy as sa


revision = 'd5a1f3c8e6b2'
down_revision = 'c4f9e2a7b5d1'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'medications',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('generic_name', sa.String(length=200), nullable=True),
        sa.Column('form', sa.String(length=50), nullable=True),
        sa.Column('strength', sa.String(length=50), nullable=True),
        sa.Column('atc_code', sa.String(length=20), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'lab_test_types',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=30), nullable=True),
        sa.Column('category', sa.String(length=100), nullable=True),
        sa.Column('specimen', sa.String(length=100), nullable=True),
        sa.Column('fasting_required', sa.Boolean(), nullable=True),
        sa.Column('instructions', sa.Text(), nullable=True),
        sa.Column('result_fields', sa.JSON(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_table(
        'service_catalog',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=30), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=True),
        sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
    )


def downgrade():
    op.drop_table('service_catalog')
    op.drop_table('lab_test_types')
    op.drop_table('medications')
