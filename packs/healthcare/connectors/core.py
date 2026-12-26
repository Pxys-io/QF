"""Dynamic table, field, relationship and record Qrokflow commands."""
from __future__ import annotations

import json
import re

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import MetaField, MetaRelationship, MetaTable, User
from packs.core_platform.services.dynamic import (create_physical_table, create_table_record,
                                  migrate_table_structure, soft_delete_field,
                                  soft_delete_record, update_table_record)
from hms.utils import has_permission, log_audit_event

RESERVED = {'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
            'is_deleted', 'deleted_at', 'deleted_by'}


def _truthy(value):
    return str(value).lower() in ('y', 'yes', 'true', '1', 'on')


def _require(actor, *names):
    """Metadata tables and records are never writable from page access alone."""
    if not actor or not all(has_permission(actor, name) for name in names):
        raise WorkflowError('You do not have permission to change metadata tables.')


def _table(data):
    table = (db.session.get(MetaTable, int(data['table_id']))
             if data.get('table_id') else
             MetaTable.query.filter_by(name=data.get('table')).first())
    if table is None:
        raise WorkflowError('Table not found.')
    return table


def _validate_name(name):
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', name or ''):
        raise WorkflowError('Names must start with a lowercase letter and contain '
                            'only lowercase letters, numbers and underscores.')
    if name in RESERVED or name in db.metadata.tables or name.startswith('sqlite_'):
        raise WorkflowError(f'"{name}" is reserved or conflicts with a system table.')


@domain_command('domain.system', 'core.table.save')
def save_table(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_system', 'manage_data')
    table = db.session.get(MetaTable, int(data['table_id'])) if data.get('table_id') else None
    if table is None:
        name = (data.get('name') or '').strip()
        _validate_name(name)
        if MetaTable.query.filter_by(name=name).first():
            raise WorkflowError('A table with this name already exists.')
        table = MetaTable(name=name, created_by=getattr(actor, 'id', None))
        db.session.add(table)
    if not (data.get('display_name') or '').strip():
        raise WorkflowError('Display name is required.')
    table.display_name = data['display_name']
    table.module_name = data.get('module_name') or table.module_name or 'custom'
    table.description = data.get('description')
    table.is_active = _truthy(data.get('is_active', 'y'))
    table.audit_enabled = _truthy(data.get('audit_enabled', 'y'))
    table.soft_delete_enabled = _truthy(data.get('soft_delete_enabled', 'y'))
    table.updated_by = getattr(actor, 'id', None)
    db.session.commit()
    if not data.get('table_id'):
        create_physical_table(table)
    log_audit_event('meta_tables', table.id, 'CREATE' if not data.get('table_id') else 'UPDATE',
                    new_values={'name': table.name, 'display_name': table.display_name},
                    user_id=getattr(actor, 'id', None))
    return {'table_id': table.id, 'table': table.name}
def delete_table(context, data):
    _require(context.get('actor'), 'manage_system', 'manage_data')
    table = _table(data)
    if table.is_system_table:
        raise WorkflowError('Cannot delete system tables.')
    MetaField.query.filter_by(table_id=table.id).delete()
    db.session.delete(table)
    return {'message': 'Table deleted successfully.'}


@domain_command('domain.system', 'core.table.sync')
def sync_tables(context, data):
    _require(context.get('actor'), 'manage_system', 'manage_data')
    tables = MetaTable.query.all()
    created = sum(1 for table in tables if create_physical_table(table))
    return {'message': f'{created} physical table(s) synced.'}


def _field_config(data, existing=None):
    field_type = data.get('field_type')
    config = dict(existing or {})
    if field_type in ('file', 'image', 'video'):
        config.update({
            'storage_folder': data.get('storage_folder') or 'uploads',
            'naming_convention': data.get('naming_convention') or 'timestamp_uuid',
            'filename_prefix': (data.get('filename_prefix') or '').strip(),
            'max_file_size': int(data.get('max_file_size') or 10),
        })
        raw = (data.get('allowed_extensions') or '').strip()
        if raw:
            config['allowed_extensions'] = [ext.strip().lower().lstrip('.')
                                            for ext in raw.split(',') if ext.strip()]
    elif field_type == 'drawing_annotation':
        config.update({
            'canvas_width': int(data.get('canvas_width') or 800),
            'canvas_height': int(data.get('canvas_height') or 600),
            'drawing_tools': data.get('drawing_tools') or
                             'pen,highlighter,text,line,square,circle,eraser',
            'base_image_url': (data.get('base_image_url') or '').strip(),
        })
    elif field_type == 'json':
        raw = (data.get('json_fields') or '').strip()
        if raw:
            try:
                config['schema'] = json.loads(raw)
            except ValueError as exc:
                raise WorkflowError('JSON sub-fields must be valid JSON.') from exc
    return config or None


@domain_command('domain.system', 'core.field.save')
def save_field(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_system', 'manage_data')
    table = _table(data)
    field = (db.session.get(MetaField, int(data['field_id']))
             if data.get('field_id') else None)
    name = (data.get('name') or '').strip()
    _validate_name(name)
    duplicate = MetaField.query.filter(MetaField.table_id == table.id,
                                       MetaField.name == name,
                                       MetaField.is_deleted.is_(False))
    if field is not None:
        duplicate = duplicate.filter(MetaField.id != field.id)
    if duplicate.first():
        raise WorkflowError('A field with this name already exists in this table.')
    if field is None:
        field = MetaField(table_id=table.id, name=name)
        db.session.add(field)
    if not (data.get('display_name') or '').strip():
        raise WorkflowError('Display name is required.')
    field.name = name
    field.display_name = data['display_name']
    field.field_type = data.get('field_type') or 'string'
    field.max_length = int(data['max_length']) if data.get('max_length') else None
    field.is_nullable = _truthy(data.get('is_nullable', 'y'))
    field.is_unique = _truthy(data.get('is_unique'))
    default = data.get('default_value')
    if field.field_type == 'boolean':
        default = 'true' if _truthy(default) else 'false'
    field.default_value = default
    field.display_order = int(data.get('display_order') or 0)
    field.is_searchable = _truthy(data.get('is_searchable', 'y'))
    field.is_visible_in_list = _truthy(data.get('is_visible_in_list', 'y'))
    field.is_visible_in_form = _truthy(data.get('is_visible_in_form', 'y'))
    field.help_text = data.get('help_text')
    is_fk = field.field_type == 'foreign_key'
    field.related_table_id = int(data['related_table_id']) if is_fk and data.get('related_table_id') else None
    field.display_field = data.get('display_field') if is_fk else None
    field.relationship_type = (data.get('relationship_type') or 'many_to_one') if is_fk else None
    field.field_config = _field_config(data, field.field_config or {})
    db.session.commit()
    migrate_table_structure(table)
    log_audit_event('meta_fields', field.id,
                    'UPDATE' if data.get('field_id') else 'CREATE',
                    new_values={'name': field.name, 'field_type': field.field_type},
                    user_id=getattr(actor, 'id', None))
    return {'table_id': table.id, 'field_id': field.id, 'table': table.name}


@domain_command('domain.system', 'core.field.delete')
def delete_field(context, data):
    _require(context.get('actor'), 'manage_system', 'manage_data')
    field = db.session.get(MetaField, int(data.get('field_id') or 0))
    if field is None:
        raise WorkflowError('Field not found.')
    table_id = field.table_id
    if not soft_delete_field(table_id, field.name):
        raise WorkflowError('Could not delete field.')
    return {'table_id': table_id, 'field_id': field.id,
            'message': f'Field "{field.display_name}" deleted.'}
def create_relationship(context, data):
    _require(context.get('actor'), 'manage_system', 'manage_data')
    relationship = MetaRelationship(
        name=data.get('name'),
        source_table_id=int(data.get('source_table_id') or 0),
        target_table_id=int(data.get('target_table_id') or 0),
        relationship_type=data.get('relationship_type') or 'one_to_many',
        source_field=data.get('source_field'),
        target_field=data.get('target_field'),
        cascade_delete=_truthy(data.get('cascade_delete')),
        is_required=_truthy(data.get('is_required')),
    )
    db.session.add(relationship)
    db.session.flush()
    return {'table_id': relationship.source_table_id,
            'relationship_id': relationship.id,
            'message': 'Relationship created successfully.'}
def delete_relationship(context, data):
    _require(context.get('actor'), 'manage_system', 'manage_data')
    relationship = db.session.get(MetaRelationship, int(data.get('relationship_id') or 0))
    if relationship is None:
        raise WorkflowError('Relationship not found.')
    table_id = relationship.source_table_id
    db.session.delete(relationship)
    return {'table_id': table_id, 'message': 'Relationship deleted.'}


def _record_data(context, table, data, record=None):
    from hms.services.storage import store_upload
    payload = {}
    for field in table.fields:
        if field.is_deleted:
            continue
        value = data.get(field.name)
        if field.field_type in ('file', 'image', 'video'):
            upload = (context.get('files') or {}).get(field.name)
            if upload and getattr(upload, 'filename', ''):
                config = field.field_config or {}
                info = store_upload(
                    upload,
                    folder=config.get('storage_folder', 'uploads'),
                    naming_convention=config.get('naming_convention', 'timestamp_uuid'),
                    prefix=config.get('filename_prefix', ''),
                    allowed_extensions=config.get('allowed_extensions'),
                    max_size_mb=config.get('max_file_size', 10))
                payload[field.name] = info['path']
            elif record is not None:
                payload[field.name] = getattr(record, field.name, None)
            else:
                payload[field.name] = None
        elif field.field_type in ('json', 'drawing_annotation'):
            if value in (None, ''):
                payload[field.name] = None
            elif isinstance(value, (dict, list)):
                payload[field.name] = value
            else:
                try:
                    payload[field.name] = json.loads(value)
                except ValueError:
                    payload[field.name] = value
        elif field.field_type == 'boolean':
            payload[field.name] = _truthy(value)
        elif field.field_type in ('integer', 'number'):
            payload[field.name] = int(value) if value not in (None, '') else None
        elif field.field_type in ('float', 'decimal'):
            payload[field.name] = float(value) if value not in (None, '') else None
        elif field.field_type == 'foreign_key':
            payload[field.name] = int(value) if value not in (None, '') else None
        elif value in ('',):
            payload[field.name] = None
        else:
            payload[field.name] = value
    return payload


@domain_command('domain.system', 'core.record.create')
def create_record(context, data):
    _require(context.get('actor'), 'manage_data')
    table = _table(data)
    payload = _record_data(context, table, data)
    actor_id = getattr(context.get('actor'), 'id', None)
    payload['created_by'] = actor_id
    payload['updated_by'] = actor_id
    record = create_table_record(table.name, payload)
    log_audit_event(table.name, record.id, 'CREATE', new_values=payload, user_id=actor_id)
    return {'table': table.name, 'table_id': table.id, 'record_id': record.id}


@domain_command('domain.system', 'core.record.update')
def update_record(context, data):
    _require(context.get('actor'), 'manage_data')
    table = _table(data)
    record_id = int(data.get('record_id') or 0)
    from packs.core_platform.services.dynamic import get_dynamic_model
    model = get_dynamic_model(table.name)
    record = model.query.get(record_id)
    if record is None:
        raise WorkflowError('Record not found.')
    payload = _record_data(context, table, data, record=record)
    payload['updated_by'] = getattr(context.get('actor'), 'id', None)
    update_table_record(table.name, record_id, payload)
    log_audit_event(table.name, record_id, 'UPDATE', new_values=payload,
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'table': table.name, 'table_id': table.id, 'record_id': record_id}


@domain_command('domain.system', 'core.record.delete')
def delete_record(context, data):
    _require(context.get('actor'), 'manage_data')
    table = _table(data)
    record_id = int(data.get('record_id') or 0)
    if not soft_delete_record(table.name, record_id,
                              getattr(context.get('actor'), 'id', None)):
        raise WorkflowError('Could not delete record.')
    return {'table': table.name, 'table_id': table.id, 'record_id': record_id,
            'message': 'Record deleted.'}
