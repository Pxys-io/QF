"""patient codeword and admission context

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-11-28 13:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd3e4f5a6b7c8'
down_revision = 'c2d3e4f5a6b7'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('patients', sa.Column('codeword', sa.String(length=80),
                                        nullable=True))
    op.add_column('encounters', sa.Column('arrival_mode', sa.String(length=80),
                                          nullable=True))
    op.add_column('encounters', sa.Column('mobility', sa.String(length=80),
                                          nullable=True))
    op.add_column('encounters', sa.Column('consciousness', sa.String(length=80),
                                          nullable=True))


def downgrade():
    op.drop_column('encounters', 'consciousness')
    op.drop_column('encounters', 'mobility')
    op.drop_column('encounters', 'arrival_mode')
    op.drop_column('patients', 'codeword')
