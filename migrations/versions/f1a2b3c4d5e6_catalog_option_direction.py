"""normalise catalog display name and value for option catalogs

Revision ID: f1a2b3c4d5e6
Revises: e0f1a2b3c4d5
Create Date: 2026-11-28 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'f1a2b3c4d5e6'
down_revision = 'e0f1a2b3c4d5'
branch_labels = None
depends_on = None


KEYS = ('medication_routes', 'room_types', 'bed_types', 'chart_time_frames')


def upgrade():
    connection = op.get_bind()
    rows = connection.execute(
        sa.text('SELECT id FROM catalogs WHERE key IN :keys')
        .bindparams(sa.bindparam('keys', expanding=True)),
        {'keys': KEYS}).fetchall()
    for (catalog_id,) in rows:
        connection.execute(sa.text(
            "UPDATE catalog_items SET name = code, code = name "
            "WHERE catalog_id = :catalog_id AND code IS NOT NULL AND code != ''"
        ), {'catalog_id': catalog_id})


def downgrade():
    connection = op.get_bind()
    rows = connection.execute(
        sa.text('SELECT id FROM catalogs WHERE key IN :keys')
        .bindparams(sa.bindparam('keys', expanding=True)),
        {'keys': KEYS}).fetchall()
    for (catalog_id,) in rows:
        connection.execute(sa.text(
            "UPDATE catalog_items SET name = code, code = name "
            "WHERE catalog_id = :catalog_id AND code IS NOT NULL AND code != ''"
        ), {'catalog_id': catalog_id})
