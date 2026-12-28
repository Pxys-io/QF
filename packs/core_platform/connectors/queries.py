"""Generic read-only Qrokflow queries owned by the core_platform pack.

These cover dynamic tables, forms, staff, system administration and workflows
without depending on any vertical connector pack.
"""
from __future__ import annotations

import json
from datetime import date, datetime

from flask import url_for

from hms.extensions import db
from hms.services.qf_queries import domain_query
from hms.utils import patient_display_name


def _value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


@domain_query('domain.system', 'staff.permissions')
def staff_permissions(context, params):
    from hms.services.qf_permission_catalog import PERMISSION_GROUPS
    return [{'value': permission,
             'label': permission.replace('_', ' ').title() + f' · {group}'}
            for group, permissions in PERMISSION_GROUPS.items()
            for permission in permissions]


@domain_query('domain.system', 'staff.search')
def staff_search(context, params):
    from hms.models import Role, User
    query_text = params.get('q', '')
    if len(query_text) < 2:
        return []
    query = User.query.filter(
        (User.first_name.ilike(f'%{query_text}%')) |
        (User.last_name.ilike(f'%{query_text}%')) |
        (User.username.ilike(f'%{query_text}%'))).filter_by(active=True)
    if params.get('role'):
        query = query.join(Role).filter(Role.name == params['role'])
    return [{'id': user.id, 'name': f'{user.first_name} {user.last_name}',
             'username': user.username,
             'role': user.role.name if user.role else None,
             'employee_id': user.employee_id}
            for user in query.limit(10).all()]


@domain_query('domain.system', 'core.field_form')
def core_field_form(context, params):
    from hms.models import MetaField
    field = db.session.get(MetaField, int(params.get('field_id'))) if params.get('field_id') else None
    if field is None:
        return {'is_nullable': 'y', 'is_searchable': 'y',
                'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
                'display_order': 0}
    config = field.field_config or {}
    return {
        'table_id': field.table_id,
        'field_id': field.id,
        'name': field.name,
        'display_name': field.display_name,
        'field_type': field.field_type,
        'max_length': field.max_length,
        'is_nullable': 'y' if field.is_nullable else '',
        'is_unique': 'y' if field.is_unique else '',
        'default_value': field.default_value,
        'display_order': field.display_order,
        'is_searchable': 'y' if field.is_searchable else '',
        'is_visible_in_list': 'y' if field.is_visible_in_list else '',
        'is_visible_in_form': 'y' if field.is_visible_in_form else '',
        'help_text': field.help_text,
        'related_table_id': field.related_table_id,
        'display_field': field.display_field,
        'relationship_type': field.relationship_type,
        'storage_folder': config.get('storage_folder', 'uploads'),
        'naming_convention': config.get('naming_convention', 'timestamp_uuid'),
        'filename_prefix': config.get('filename_prefix', ''),
        'allowed_extensions': ','.join(config.get('allowed_extensions') or []),
        'max_file_size': config.get('max_file_size', 10),
        'canvas_width': config.get('canvas_width', 800),
        'canvas_height': config.get('canvas_height', 600),
        'drawing_tools': config.get('drawing_tools', ''),
        'base_image_url': config.get('base_image_url', ''),
        'json_fields': (json.dumps(config.get('schema'), indent=2)
                        if config.get('schema') else ''),
    }


@domain_query('domain.system', 'core.foreign_options')
def core_foreign_options(context, params):
    from hms.models import MetaField, MetaTable
    from packs.core_platform.services.dynamic import get_dynamic_model
    table_name = params.get('table_name') or params.get('table')
    display_field = params.get('display_field')
    if not table_name and params.get('field_name'):
        field = MetaField.query.filter_by(name=params['field_name']).first()
        if field and field.related_table:
            table_name = field.related_table.name
            display_field = field.display_field
    if not table_name:
        return []
    table = MetaTable.query.filter_by(name=table_name).first()
    model = get_dynamic_model(table_name)
    if table is None or model is None:
        return []
    fields = [name.strip() for name in (display_field or '').split(',') if name.strip()]
    if not fields:
        fields = [field.name for field in table.fields
                  if field.is_visible_in_list and not field.is_deleted][:2]
    limit = int(params.get('limit') or 500)
    options = []
    for record in model.query.limit(limit).all():
        label = ' · '.join(str(getattr(record, name, '')) for name in fields
                           if getattr(record, name, '') not in (None, ''))
        options.append({'id': record.id, 'label': label or f'#{record.id}'})
    return options


@domain_query('domain.system', 'forms.field_form')
def forms_field_form(context, params):
    from hms.models import FormField, MetaTable
    row = db.session.get(FormField, int(params.get('field_id'))) if params.get('field_id') else None
    if row is None:
        return {'form_id': params.get('form_id'), 'is_visible': 'y',
                'display_order': 0}
    config = row.field_config or {}
    validation = row.validation_rules or {}
    source = config.get('source_table_id')
    source_table = db.session.get(MetaTable, int(source)) if source else None
    return {
        'form_id': row.template_id,
        'table_id': row.template.table_id if row.template else None,
        'field_id': row.id,
        'name': row.name,
        'label': row.label,
        'field_type': row.field_type,
        'placeholder': row.placeholder,
        'help_text': row.help_text,
        'is_required': 'y' if row.is_required else '',
        'display_order': row.display_order,
        'is_visible': 'y' if row.is_visible else '',
        'table_field_mapping': row.table_field_mapping,
        'section_id': row.section_id,
        'min_length': validation.get('min_length'),
        'max_length': validation.get('max_length'),
        'min_value': validation.get('min_value'),
        'max_value': validation.get('max_value'),
        'regex_pattern': validation.get('regex'),
        'default_value': config.get('default_value'),
        'allow_multiple': 'y' if config.get('allow_multiple') else '',
        'file_types': ','.join(config.get('file_types') or []),
        'max_file_size': config.get('max_file_size', 10),
        'dropdown_source_table': source_table.id if source_table else '',
        'dropdown_display_field': config.get('display_field'),
        'dropdown_value_field': config.get('value_field'),
        'dropdown_options': '\n'.join(config.get('options') or []),
        'json_fields': (json.dumps(config.get('json_fields'), indent=2)
                        if config.get('json_fields') else ''),
        'base_image_url': config.get('base_image_url', ''),
        'drawing_tools': ','.join(config.get('drawing_tools') or []),
        'canvas_width': config.get('canvas_width', 800),
        'canvas_height': config.get('canvas_height', 600),
        'stroke_colors': ','.join(config.get('stroke_colors') or []),
    }


@domain_query('domain.system', 'forms.render_fields')
def forms_render_fields(context, params):
    from hms.models import FormTemplate, MetaTable
    form_id = params.get('form_id')
    template = db.session.get(FormTemplate, int(form_id)) if form_id else None
    if template is None:
        return []
    mapping = {
        'text': 'text', 'email': 'email', 'number': 'number', 'date': 'date',
        'datetime': 'datetime-local', 'textarea': 'textarea', 'checkbox': 'checkbox',
        'radio': 'select', 'dropdown': 'select', 'list_values': 'multiselect',
        'file': 'file', 'image': 'file', 'video': 'file',
        'drawing_annotation': 'textarea', 'json_subform': 'textarea',
    }
    fields = []
    for field in sorted(template.fields, key=lambda item: item.display_order):
        if not field.is_visible:
            continue
        config = field.field_config or {}
        item = {
            'key': field.name,
            'label': field.label,
            'type': mapping.get(field.field_type, 'text'),
            'required': field.is_required,
            'placeholder': field.placeholder,
            'help': field.help_text,
            'value': config.get('default_value'),
            'section': field.section.name if field.section else template.display_name,
            'icon': 'fas fa-file-lines',
        }
        if field.field_type in ('dropdown', 'radio', 'list_values'):
            if config.get('dropdown_type') == 'dynamic' and config.get('source_table_id'):
                source = db.session.get(MetaTable, int(config['source_table_id']))
                if source:
                    item['options_query'] = 'core.foreign_options'
                    item['options_value'] = 'id'
                    item['options_label'] = 'label'
                    item['options_params'] = {
                        'table_name': f'={source.name}',
                        'display_field': f'={config.get("display_field") or ""}',
                    }
            else:
                item['options'] = [{'value': option, 'label': option}
                                   for option in config.get('options') or []]
        fields.append(item)
    return fields


def _resolve_action(action_type, target):
    if not target:
        return '#'
    if action_type == 'route':
        try:
            return url_for(target)
        except Exception:
            return '#'
    if action_type == 'relative':
        return target if target.startswith('/') else '/' + target
    return target


def _menu_rows():
    from hms.models import MenuItem
    return MenuItem.query.order_by(MenuItem.sort_order, MenuItem.name).all()


def _menu_tree(rows, parent_id=None, depth=0):
    items = []
    for row in rows:
        if row.parent_id != parent_id:
            continue
        items.append({
            'id': row.id,
            'name': row.name,
            'display_name': row.display_name,
            'icon': row.icon,
            'menu_type': row.menu_type,
            'action_type': row.action_type,
            'action_target': row.action_target,
            'permissions': row.permissions,
            'active': row.is_active,
            'url': _resolve_action(row.action_type, row.action_target),
            'children': _menu_tree(rows, row.id, depth + 1),
        })
    return items


@domain_query('domain.system', 'system.menu_items')
def system_menu_items(context, params):
    return {'menu_items': _menu_tree(_menu_rows())}


def _workflow_task_fields(task, definition):
    step = (definition or {}).get('steps', {}).get(task.step_key, {})
    existing = task.data or {}
    mapping = {
        'text': 'text', 'textarea': 'textarea', 'number': 'number', 'date': 'date',
        'datetime': 'datetime-local', 'select': 'select', 'checkbox': 'checkbox',
        'file': 'file', 'image': 'file', 'upload': 'file',
        'gallery': 'file', 'annotation': 'textarea', 'viewer': 'text',
        'custom': 'text', 'email': 'email', 'tel': 'tel', 'phone': 'tel',
    }
    fields = []
    widget_mapping = {
        'file_upload': 'file', 'image_upload': 'file', 'gallery': 'file',
        'upload': 'file', 'annotation': 'textarea', 'external_viewer': 'text',
        'custom': 'text', 'checkbox': 'checkbox',
    }
    for index, field in enumerate((step.get('form') or {}).get('fields', [])):
        name = field.get('name') or f'field_{index}'
        widget = field.get('widget')
        field_type = (widget_mapping.get(widget) if widget else None) or \
            mapping.get(field.get('type', 'text'), 'text')
        item = {
            'key': name,
            'label': field.get('label', name.replace('_', ' ').title()),
            'type': field_type,
            'required': field.get('required', False),
            'value': existing.get(name, field.get('default', '')),
            'help': field.get('help'),
            'section': step.get('name') or 'Task',
            'icon': 'fas fa-diagram-project',
        }
        if field.get('options') or field.get('options_source'):
            item['options'] = _workflow_options(field)
            item['type'] = 'select' if item['type'] != 'multiselect' else 'multiselect'
        fields.append(item)
    return fields


def _workflow_options(field):
    if field.get('options'):
        return field['options']
    source = field.get('options_source')
    from hms.services.qf_models import get_model
    if source == 'patients':
        Patient = get_model('Patient')
        if Patient is None:
            return []
        return [{'value': item.id,
                 'label': f'{item.first_name} {item.last_name} ({item.patient_number})'}
                for item in Patient.query.filter_by(is_active=True)
                .order_by(Patient.last_name).all()]
    if source == 'clinics':
        Clinic = get_model('Clinic')
        if Clinic is None:
            return []
        return [{'value': item.id, 'label': item.display_name}
                for item in Clinic.query.filter_by(is_active=True)
                .order_by(Clinic.display_name).all()]
    if source == 'doctors':
        User = get_model('User')
        if User is None:
            return []
        return [{'value': item.id, 'label': f'Dr {item.first_name} {item.last_name}'}
                for item in User.query.filter_by(active=True)
                .order_by(User.last_name).all()]
    if source == 'services':
        ServiceCatalog = get_model('ServiceCatalog')
        if ServiceCatalog is None:
            return []
        return [{'value': item.name, 'label': f'{item.name} — {item.unit_price}'}
                for item in ServiceCatalog.query.filter_by(is_active=True)
                .order_by(ServiceCatalog.name).all()]
    return []

@domain_query('domain.system', 'workflow.instance')
def workflow_instance(context, params):
    from hms.models import WorkflowInstance, WorkflowTask
    instance = (db.session.get(WorkflowInstance, int(params.get('instance_id')))
                if params.get('instance_id') else None)
    if instance is None:
        return {}
    task = (WorkflowTask.query.filter_by(instance_id=instance.id, status='pending')
            .order_by(WorkflowTask.id.desc()).first())
    definition = instance.definition.definition or {}
    step = definition.get('steps', {}).get(task.step_key, {}) if task else {}
    return {
        'workflow': instance.definition.name if instance.definition else instance.workflow_key,
        'version': instance.workflow_version,
        'patient': (patient_display_name(instance.patient, context.get('actor'))
                    if instance.patient else '—'),
        'encounter': (instance.encounter.encounter_number
                      if instance.encounter else '—'),
        'current_step': instance.current_step,
        'status': instance.status,
        'task_id': task.id if task else None,
        'task': task.step_key if task else '—',
        'task_name': step.get('name') if task else '—',
        'task_status': task.status if task else '—',
        'context': instance.context,
        'events': [{'when': _value(event.created_at), 'event': event.event_type,
                    'from_step': event.from_step, 'to_step': event.to_step,
                    'payload': event.payload}
                   for event in instance.events],
    }


@domain_query('domain.system', 'workflow.task_fields')
def workflow_task_fields(context, params):
    from hms.models import WorkflowTask
    task = (db.session.get(WorkflowTask, int(params.get('task_id')))
            if params.get('task_id') else None)
    if task is None:
        return []
    definition = task.instance.definition.definition or {}
    return _workflow_task_fields(task, definition)


@domain_query('domain.system', 'workflow.task')
def workflow_task(context, params):
    from hms.models import WorkflowTask
    task = (db.session.get(WorkflowTask, int(params.get('task_id')))
            if params.get('task_id') else None)
    if task is None:
        return {}
    definition = task.instance.definition.definition or {}
    step = definition.get('steps', {}).get(task.step_key, {})
    return {
        'task_id': task.id,
        'instance': task.instance_id,
        'workflow': task.instance.definition.name if task.instance.definition else '—',
        'step': task.step_key,
        'name': step.get('name', task.step_key),
        'role': task.role,
        'instructions': step.get('instructions'),
        'status': task.status,
        'data': task.data,
    }


@domain_query('domain.system', 'workflow.widgets')
def workflow_widgets(context, params):
    from hms.models import QrokflowWidget
    from packs.core_platform.widgets import BUILTIN_WIDGETS
    custom = QrokflowWidget.query.order_by(QrokflowWidget.name).all()
    rows = [{'key': item['key'], 'name': item['name'], 'category': item['category'],
             'description': item.get('description'), 'status': 'builtin'}
            for item in BUILTIN_WIDGETS]
    rows += [{'id': item.id, 'key': item.key, 'name': item.name,
              'category': item.category, 'description': item.description,
              'status': item.status}
             for item in custom]
    return rows
