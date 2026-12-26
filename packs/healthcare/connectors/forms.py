"""Dynamic form template, field, section and submission commands."""
from __future__ import annotations

import json
import re

from flask import has_request_context, request

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import (FormField, FormFieldValue, FormSection, FormSubmission,
                        FormTemplate, MetaTable)
from packs.core_platform.services.dynamic import create_table_record
from hms.services.storage import store_upload
from hms.utils import has_permission, log_audit_event

FIELD_TYPES = {
    'text', 'email', 'number', 'date', 'datetime', 'textarea', 'dropdown',
    'checkbox', 'radio', 'file', 'image', 'video', 'drawing_annotation',
    'json_subform', 'list_values',
}


def _truthy(value):
    return str(value).lower() in ('y', 'yes', 'true', '1', 'on')


def _require(actor, name):
    if not actor or not has_permission(actor, name):
        raise WorkflowError('You do not have permission to change form definitions.')


def _template(data):
    template = (db.session.get(FormTemplate, int(data['form_id']))
                if data.get('form_id') else None)
    if template is None:
        raise WorkflowError('Form template not found.')
    return template


def _config(data):
    config = {}
    if data.get('default_value'):
        config['default_value'] = data['default_value']
    if data.get('file_types'):
        config['file_types'] = [item.strip() for item in data['file_types'].split(',')
                                if item.strip()]
    if data.get('max_file_size'):
        config['max_file_size'] = int(data['max_file_size'])
    if data.get('allow_multiple'):
        config['allow_multiple'] = True
    field_type = data.get('field_type')
    if field_type in ('dropdown', 'radio', 'list_values'):
        source = data.get('dropdown_source_table')
        if source:
            config['dropdown_type'] = 'dynamic'
            config['source_table_id'] = int(source)
            config['display_field'] = data.get('dropdown_display_field')
            config['value_field'] = data.get('dropdown_value_field') or 'id'
        else:
            config['dropdown_type'] = 'manual'
            config['options'] = [line.strip() for line in
                                 (data.get('dropdown_options') or '').splitlines()
                                 if line.strip()]
    if field_type == 'json_subform':
        raw = (data.get('json_fields') or '').strip()
        config['json_fields'] = json.loads(raw) if raw else []
    if field_type == 'drawing_annotation':
        config['base_image_url'] = data.get('base_image_url') or ''
        config['drawing_tools'] = [item.strip() for item in
                                   (data.get('drawing_tools') or
                                    'pen,highlighter,text,line,square,circle,eraser').split(',')
                                   if item.strip()]
        config['canvas_width'] = int(data.get('canvas_width') or 800)
        config['canvas_height'] = int(data.get('canvas_height') or 600)
        config['stroke_colors'] = [item.strip() for item in
                                   (data.get('stroke_colors') or '#000000').split(',')
                                   if item.strip()]
    return config or None


def _validation(data):
    rules = {}
    for key in ('min_length', 'max_length'):
        if data.get(key):
            try:
                rules[key] = int(data[key])
            except ValueError as exc:
                raise WorkflowError(f'{key} must be a number.') from exc
    for key in ('min_value', 'max_value'):
        if data.get(key):
            try:
                rules[key] = float(data[key])
            except ValueError as exc:
                raise WorkflowError(f'{key} must be a number.') from exc
    if data.get('regex_pattern'):
        rules['regex'] = data['regex_pattern']
    return rules or None


@domain_command('domain.system', 'forms.field.save')
def save_field(context, data):
    _require(context.get('actor'), 'manage_forms')
    template = _template(data)
    field = db.session.get(FormField, int(data['field_id'])) if data.get('field_id') else None
    name = (data.get('name') or '').strip()
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,62}', name or ''):
        raise WorkflowError('Field name must start with a letter and contain only '
                            'letters, numbers and underscores.')
    duplicate = FormField.query.filter_by(template_id=template.id, name=name)
    if field is not None:
        duplicate = duplicate.filter(FormField.id != field.id)
    if duplicate.first():
        raise WorkflowError('A field with this name already exists in this form.')
    field_type = data.get('field_type') or 'text'
    if field_type not in FIELD_TYPES:
        raise WorkflowError('Unsupported field type.')
    if field is None:
        field = FormField(template_id=template.id, name=name)
        db.session.add(field)
    if not (data.get('label') or '').strip():
        raise WorkflowError('Field label is required.')
    field.name = name
    field.label = data['label']
    field.field_type = field_type
    field.placeholder = data.get('placeholder')
    field.help_text = data.get('help_text')
    field.is_required = _truthy(data.get('is_required'))
    field.display_order = int(data.get('display_order') or 0)
    field.is_visible = _truthy(data.get('is_visible', 'y'))
    field.table_field_mapping = data.get('table_field_mapping') or None
    field.validation_rules = _validation(data)
    field.field_config = _config(data)
    section_id = data.get('section_id')
    if section_id not in (None, '', '0'):
        section = db.session.get(FormSection, int(section_id))
        if section and section.template_id == template.id:
            field.section_id = section.id
    elif data.get('section_name'):
        section = FormSection(template_id=template.id, name=data['section_name'],
                              display_order=FormSection.query.filter_by(
                                  template_id=template.id).count())
        db.session.add(section)
        db.session.flush()
        field.section_id = section.id
    db.session.flush()
    return {'form_id': template.id, 'field_id': field.id, 'message': 'Field saved.'}
def delete_field(context, data):
    _require(context.get('actor'), 'manage_forms')
    field = db.session.get(FormField, int(data.get('field_id') or 0))
    if field is None:
        raise WorkflowError('Field not found.')
    form_id = field.template_id
    db.session.delete(field)
    return {'form_id': form_id, 'message': 'Field deleted.'}
def create_section(context, data):
    _require(context.get('actor'), 'manage_forms')
    template = _template(data)
    name = (data.get('name') or '').strip()
    if not name:
        raise WorkflowError('Section name is required.')
    if FormSection.query.filter_by(template_id=template.id, name=name).first():
        raise WorkflowError('A section with this name already exists.')
    section = FormSection(template_id=template.id, name=name,
                          description=data.get('description'),
                          display_order=int(data.get('display_order') or
                                            FormSection.query.filter_by(
                                                template_id=template.id).count()),
                          is_collapsible=_truthy(data.get('is_collapsible')),
                          is_collapsed_by_default=_truthy(
                              data.get('is_collapsed_by_default')))
    db.session.add(section)
    db.session.flush()
    return {'form_id': template.id, 'section_id': section.id,
            'message': 'Section created.'}
def delete_section(context, data):
    _require(context.get('actor'), 'manage_forms')
    section = db.session.get(FormSection, int(data.get('section_id') or 0))
    if section is None:
        raise WorkflowError('Section not found.')
    form_id = section.template_id
    db.session.delete(section)
    return {'form_id': form_id, 'message': 'Section deleted.'}


def _validate_submission(template, data):
    errors = []
    for field in template.fields:
        if not field.is_visible:
            continue
        value = data.get(field.name)
        if field.is_required and (value in (None, '') or
                                  (field.field_type in ('file', 'image', 'video')
                                   and not (context_files().get(field.name) or value))):
            errors.append(f'{field.label} is required.')
            continue
        if value in (None, ''):
            continue
        rules = field.validation_rules or {}
        if rules.get('min_length') and len(str(value)) < rules['min_length']:
            errors.append(f'{field.label} is too short.')
        if rules.get('max_length') and len(str(value)) > rules['max_length']:
            errors.append(f'{field.label} is too long.')
        if rules.get('regex') and not re.search(rules['regex'], str(value)):
            errors.append(f'{field.label} is invalid.')
        if field.field_type == 'email' and '@' not in str(value):
            errors.append(f'{field.label} must be an email address.')
        if field.field_type == 'number':
            try:
                float(value)
            except (TypeError, ValueError):
                errors.append(f'{field.label} must be a number.')
    return errors


def context_files():
    return request.files if has_request_context() else {}


@domain_command('domain.system', 'forms.submit')
def submit_form(context, data):
    template = _template(data)
    errors = _validate_submission(template, data)
    if errors:
        raise WorkflowError(' '.join(errors))
    actor = context.get('actor')
    files = context.get('files') or {}
    submission_data = {}
    field_values = {}
    for field in template.fields:
        if not field.is_visible:
            continue
        value = data.get(field.name)
        upload = files.get(field.name)
        if field.field_type in ('file', 'image', 'video') and upload and upload.filename:
            config = field.field_config or {}
            info = store_upload(upload,
                                folder=config.get('storage_folder', 'form_uploads'),
                                naming_convention='timestamp_uuid',
                                allowed_extensions=config.get('file_types'),
                                max_size_mb=config.get('max_file_size', 10))
            value = info['path']
            field_values[field.id] = {'value': value, 'file_data': info}
        elif field.field_type in ('json_subform', 'drawing_annotation') and value:
            try:
                field_values[field.id] = {'value': value, 'drawing_data': json.loads(value)}
            except ValueError:
                field_values[field.id] = {'value': value}
        elif field.field_type == 'checkbox':
            submission_data[field.name] = _truthy(value)
            field_values[field.id] = {'value': str(_truthy(value))}
        else:
            submission_data[field.name] = value
            field_values[field.id] = {'value': value}
        if field.field_type in ('json_subform', 'drawing_annotation') and value:
            try:
                submission_data[field.name] = json.loads(value)
            except ValueError:
                submission_data[field.name] = value
        elif field.field_type in ('file', 'image', 'video'):
            submission_data[field.name] = value
    submission = FormSubmission(
        template_id=template.id,
        submission_data=submission_data,
        submitted_by=getattr(actor, 'id', None),
        status='submitted',
        ip_address=request.remote_addr if has_request_context() else None,
        user_agent=request.headers.get('User-Agent') if has_request_context() else None,
    )
    db.session.add(submission)
    db.session.flush()
    table_record_id = None
    if template.table_id:
        table = db.session.get(MetaTable, template.table_id)
        if table:
            table_data = {}
            for field in template.fields:
                if field.table_field_mapping and field.name in submission_data:
                    table_data[field.table_field_mapping] = submission_data[field.name]
            if table_data:
                if actor:
                    table_data['created_by'] = getattr(actor, 'id', None)
                    table_data['updated_by'] = getattr(actor, 'id', None)
                record = create_table_record(table.name, table_data)
                table_record_id = record.id
                submission.related_record_id = record.id
    for field_id, values in field_values.items():
        db.session.add(FormFieldValue(submission_id=submission.id, field_id=field_id,
                                      value=values.get('value'),
                                      file_data=values.get('file_data'),
                                      drawing_data=values.get('drawing_data')))
    log_audit_event('form_submissions', submission.id, 'CREATE',
                    new_values={'template_id': template.id},
                    user_id=getattr(actor, 'id', None))
    return {'submission_id': submission.id, 'form_id': template.id,
            'record_id': table_record_id,
            'table': db.session.get(MetaTable, template.table_id).name
            if template.table_id and db.session.get(MetaTable, template.table_id) else None,
            'message': 'Form submitted successfully.'}
def update_status(context, data):
    _require(context.get('actor'), 'approve_submissions')
    submission = db.session.get(FormSubmission, int(data.get('submission_id') or 0))
    if submission is None:
        raise WorkflowError('Submission not found.')
    status = data.get('status') or 'processed'
    if status not in ('submitted', 'processed', 'archived'):
        raise WorkflowError('Unsupported submission status.')
    submission.status = status
    return {'submission_id': submission.id, 'message': f'Submission marked {status}.'}


@domain_command('domain.system', 'forms.defaults.create')
def create_defaults(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_forms')
    mapping = {
        'string': 'text', 'text': 'textarea', 'integer': 'number',
        'float': 'number', 'decimal': 'number', 'boolean': 'checkbox',
        'date': 'date', 'datetime': 'datetime', 'json': 'json_subform',
        'file': 'file',
    }
    created = []
    for table in MetaTable.query.filter_by(is_active=True,
                                           is_system_table=True).all():
        if FormTemplate.query.filter_by(table_id=table.id, is_default=True).first():
            continue
        template = FormTemplate(
            name=f'{table.name}_default',
            display_name=f'Default {table.display_name} Form',
            description=f'Auto-generated default form for {table.display_name}',
            table_id=table.id, is_default=True, form_config={},
            created_by=getattr(actor, 'id', None),
            updated_by=getattr(actor, 'id', None))
        db.session.add(template)
        db.session.flush()
        for field in sorted(table.fields, key=lambda item: item.display_order):
            if field.is_deleted or field.name in (
                    'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
                    'is_deleted', 'deleted_at', 'deleted_by'):
                continue
            db.session.add(FormField(
                template_id=template.id,
                field_type=mapping.get(field.field_type, 'text'),
                name=field.name, label=field.display_name,
                help_text=field.help_text, is_required=not field.is_nullable,
                display_order=field.display_order,
                table_field_mapping=field.name))
        created.append(template.name)
    return {'created': len(created),
            'message': f'Created {len(created)} default forms.'}
