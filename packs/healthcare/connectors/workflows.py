"""Qrokflow workflow and widget-builder commands."""
from __future__ import annotations

import json

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.utils import has_permission
from hms.capabilities.registry import domain_command


@domain_command('domain.system', 'workflow.start')
def start(context, data):
    from packs.core_platform.services.workflow import published_definition, start_workflow
    key = data.get('key')
    definition = published_definition(key) if key else None
    if definition is None:
        raise WorkflowError('Workflow is not published.')
    patient_id = int(data['patient_id']) if data.get('patient_id') else None
    instance = start_workflow(key, context.get('actor'), patient_id=patient_id,
                              context={})
    return {'instance_id': instance.id,
            'message': f'Workflow {definition.name} started.'}


@domain_command('domain.system', 'workflow.task.complete')
def complete(context, data):
    from hms.models import WorkflowAttachment, WorkflowTask
    from hms.services.storage import get_file_category, store_upload
    from packs.core_platform.services.workflow import submit_task
    task = db.session.get(WorkflowTask, int(data.get('task_id') or 0))
    if task is None:
        raise WorkflowError('Workflow task not found.')
    if task.status != 'pending':
        raise WorkflowError('Workflow task is not pending.')
    step = (task.instance.definition.definition or {}).get('steps', {}).get(task.step_key, {})
    form = step.get('form') or {}
    files = context.get('files') or {}
    existing = task.data or {}
    payload = {}
    errors = []
    for field in form.get('fields', []):
        name = field.get('name')
        if not name:
            continue
        widget = field.get('widget') or field.get('type') or 'text'
        if widget == 'checkbox':
            payload[name] = bool(data.get(name))
            continue
        if widget in {'file_upload', 'image_upload', 'gallery', 'upload'} or \
                field.get('type') in {'file', 'image'}:
            uploads = files.getlist(name) if hasattr(files, 'getlist') else []
            uploads = [item for item in uploads if item and item.filename]
            if uploads:
                attachment_ids = []
                for upload in uploads:
                    info = store_upload(
                        upload,
                        folder=f'workflow/{task.instance_id}/{task.id}',
                        allowed_extensions=field.get('allowed_extensions'),
                        max_size_mb=field.get('max_size_mb', 20))
                    attachment = WorkflowAttachment(
                        instance_id=task.instance_id, task_id=task.id,
                        field_name=name,
                        original_filename=info['original_filename'],
                        stored_filename=info['filename'],
                        file_path=info['path'], file_size=info['size'],
                        mime_type=(info.get('metadata') or {}).get('mime_type'),
                        file_category=info.get('category', get_file_category(info['filename'])),
                        file_metadata=info.get('metadata'),
                        uploaded_by=getattr(context.get('actor'), 'id', None))
                    db.session.add(attachment)
                    db.session.flush()
                    attachment_ids.append(attachment.id)
                payload[name] = attachment_ids
            else:
                payload[name] = existing.get(name, [])
            if field.get('required') and not payload[name]:
                errors.append(f'{field.get("label", name)} is required.')
            continue
        value = data.get(name, '')
        if widget == 'annotation' and value:
            try:
                json.loads(value)
            except ValueError:
                errors.append(f'{field.get("label", name)} annotation is invalid.')
        payload[name] = value
        if field.get('required') and value in ('', None):
            errors.append(f'{field.get("label", name)} is required.')
    if errors:
        raise WorkflowError(' '.join(errors))
    instance = submit_task(task.id, context.get('actor'), payload)
    return {'instance_id': instance.id, 'message': 'Step completed.'}


@domain_command('domain.system', 'workflow.cancel')
def cancel(context, data):
    from packs.core_platform.services.workflow import cancel_instance
    instance_id = int(data.get('instance_id') or 0)
    cancel_instance(instance_id, context.get('actor'))
    return {'instance_id': instance_id, 'message': 'Workflow cancelled.'}


def _assets(raw):
    return [line.strip() for line in (raw or '').splitlines() if line.strip()]


@domain_command('domain.system', 'workflow.widget.save')
def save_widget(context, data):
    from hms.models import QrokflowWidget
    from packs.core_platform.widgets import validate_custom_widget
    actor = context.get('actor')
    if not actor or not has_permission(actor, 'manage_workflows'):
        raise WorkflowError('You do not have permission to change widgets.')
    widget = db.session.get(QrokflowWidget, int(data['widget_id'])) if data.get('widget_id') else None
    if widget is None:
        widget = QrokflowWidget()
        db.session.add(widget)
    widget.key = (data.get('key') or '').strip()
    widget.name = (data.get('name') or '').strip()
    widget.category = (data.get('category') or 'custom').strip()
    widget.description = data.get('description')
    widget.status = data.get('status') or 'draft'
    widget.html_template = data.get('html_template') or ''
    widget.css = data.get('css') or ''
    widget.js = data.get('js') or ''
    widget.csp = data.get('csp') or ''
    try:
        widget.height = int(data.get('height') or 320)
    except ValueError:
        widget.height = 320
    try:
        widget.preview_data = json.loads(data.get('preview_data') or '{}')
    except ValueError as exc:
        raise WorkflowError('Preview data must be valid JSON.') from exc
    widget.assets = _assets(data.get('assets'))
    widget.created_by = widget.created_by or getattr(actor, 'id', None)
    problems = validate_custom_widget(widget)
    if problems:
        raise WorkflowError(' '.join(problems))
    db.session.flush()
    return {'widget_id': widget.id, 'message': 'Widget saved.'}

