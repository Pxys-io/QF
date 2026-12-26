"""wards rooms and hierarchical beds

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-11-28 17:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'c8d9e0f1a2b3'
down_revision = 'b7c8d9e0f1a2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'wards',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('department_id', sa.Integer(), nullable=True),
        sa.Column('floor', sa.String(length=40), nullable=True),
        sa.Column('description', sa.String(length=300), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['department_id'], ['clinics.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.create_index('ix_wards_department_id', 'wards', ['department_id'])
    op.create_table(
        'rooms',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('ward_id', sa.Integer(), nullable=False),
        sa.Column('number', sa.String(length=40), nullable=False),
        sa.Column('room_type', sa.String(length=30), nullable=True),
        sa.Column('capacity', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['ward_id'], ['wards.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('ward_id', 'number', name='uq_room_ward_number'),
    )
    op.create_index('ix_rooms_ward_id', 'rooms', ['ward_id'])
    op.add_column('beds', sa.Column('ward_id', sa.Integer(), nullable=True))
    op.add_column('beds', sa.Column('room_id', sa.Integer(), nullable=True))
    op.add_column('beds', sa.Column('bed_type', sa.String(length=30), nullable=True))
    op.add_column('beds', sa.Column('is_active', sa.Boolean(), nullable=True))
    op.create_index('ix_beds_ward_id', 'beds', ['ward_id'])
    op.create_index('ix_beds_room_id', 'beds', ['room_id'])
    # Backfill one ward and one main room per legacy ward string.
    connection = op.get_bind()
    rows = connection.execute(sa.text(
        'SELECT id, ward, bed_number FROM beds')).fetchall()
    ward_ids = {}
    for bed_id, ward_name, bed_number in rows:
        name = (ward_name or 'General ward').strip() or 'General ward'
        if name not in ward_ids:
            ward_id = connection.execute(sa.text(
                'INSERT INTO wards (name, is_active) VALUES (:name, 1)'
            ), {'name': name}).lastrowid
            room_id = connection.execute(sa.text(
                "INSERT INTO rooms (ward_id, number, room_type, capacity, is_active) "
                "VALUES (:ward_id, 'Main', 'general', 99, 1)"
            ), {'ward_id': ward_id}).lastrowid
            ward_ids[name] = (ward_id, room_id)
        ward_id, room_id = ward_ids[name]
        connection.execute(sa.text(
            "UPDATE beds SET ward_id = :ward_id, room_id = :room_id, "
            "bed_type = COALESCE(bed_type, 'standard'), "
            "is_active = COALESCE(is_active, 1) WHERE id = :id"
        ), {'ward_id': ward_id, 'room_id': room_id, 'id': bed_id})


def downgrade():
    op.drop_index('ix_beds_room_id', table_name='beds')
    op.drop_index('ix_beds_ward_id', table_name='beds')
    op.drop_column('beds', 'is_active')
    op.drop_column('beds', 'bed_type')
    op.drop_column('beds', 'room_id')
    op.drop_column('beds', 'ward_id')
    op.drop_index('ix_rooms_ward_id', table_name='rooms')
    op.drop_table('rooms')
    op.drop_index('ix_wards_department_id', table_name='wards')
    op.drop_table('wards')
