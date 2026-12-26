"""remove VIP catalogs

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
Create Date: 2026-11-28 13:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e4f5a6b7c8d9'
down_revision = 'd3e4f5a6b7c8'
branch_labels = None
depends_on = None


def upgrade():
    keys = ('vip_first_names', 'vip_last_names')
    connection = op.get_bind()
    catalog_ids = [row[0] for row in connection.execute(
        sa.text('SELECT id FROM catalogs WHERE key IN :keys')
        .bindparams(sa.bindparam('keys', expanding=True)),
        {'keys': keys}).fetchall()]
    for catalog_id in catalog_ids:
        connection.execute(sa.text('DELETE FROM catalog_items WHERE catalog_id = :id'),
                           {'id': catalog_id})
        connection.execute(sa.text('DELETE FROM catalogs WHERE id = :id'),
                           {'id': catalog_id})


def downgrade():
    pass
