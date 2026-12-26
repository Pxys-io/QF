"""clinical catalogs

Revision ID: b1c2d3e4f5a6
Revises: adbbb251520a
Create Date: 2026-11-28 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b1c2d3e4f5a6'
down_revision = 'adbbb251520a'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'catalogs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('key', sa.String(length=80), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('description', sa.String(length=500), nullable=True),
        sa.Column('scope', sa.String(length=40), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_catalogs_key', 'catalogs', ['key'], unique=True)
    op.create_index('ix_catalogs_scope', 'catalogs', ['scope'], unique=False)
    op.create_table(
        'catalog_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('catalog_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=80), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('extra', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['catalog_id'], ['catalogs.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('catalog_id', 'name', name='uq_catalog_item_name'),
    )
    op.create_index('ix_catalog_items_catalog_id', 'catalog_items',
                    ['catalog_id'], unique=False)


def downgrade():
    op.drop_index('ix_catalog_items_catalog_id', table_name='catalog_items')
    op.drop_table('catalog_items')
    op.drop_index('ix_catalogs_scope', table_name='catalogs')
    op.drop_index('ix_catalogs_key', table_name='catalogs')
    op.drop_table('catalogs')
