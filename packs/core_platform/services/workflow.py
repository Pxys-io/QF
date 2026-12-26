"""Qrokflow workflow engine.

The engine is deliberately small. It owns state, tasks, events and command
dispatch. Domain data stays in the owning module. Definitions are YAML files
loaded into ``workflow_definitions`` and pinned to instances by version.
"""
from __future__ import annotations

import os
from datetime import datetime

import yaml

from hms.capabilities import COMMANDS, WorkflowError, run_command as run_capability
from hms.extensions import db

def _Model(name):
    from hms.services.qf_models import get_model
    model = get_model(name)
    if model is None:
        raise RuntimeError(f'ORM model {name!r} is not loaded.')
    return model

DEFINITION_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'workflows',
    'definitions',
)

STEP_TYPES = {'task', 'action', 'end'}
MAX_STEPS = 50


def load_definition_file(path: str) -> dict:
    with open(path, encoding='utf-8') as handle:
        data = yaml.safe_load(handle) or {}
    validate_definition(data)
    return data


def definition_files() -> list[str]:
    if not os.path.isdir(DEFINITION_DIR):
        return []
    return sorted(
        os.path.join(DEFINITION_DIR, name)
        for name in os.listdir(DEFINITION_DIR)
        if name.endswith(('.yaml', '.yml'))
    )


def validate_definition(data: dict) -> None:
    required = ('key', 'name', 'version', 'start', 'steps')
    for field in required:
        if field not in data:
            raise WorkflowError(f'Definition is missing {field!r}.')
    if not isinstance(data['steps'], dict) or not data['steps']:
        raise WorkflowError('Definition must contain a non-empty steps map.')
    if data['start'] not in data['steps']:
        raise WorkflowError('Definition start step does not exist.')
    start_with_patient = data.get('start_with_patient')
    if start_with_patient and start_with_patient not in data['steps']:
        raise WorkflowError('start_with_patient does not exist.')

    for key, step in data['steps'].items():
        if not isinstance(step, dict):
            raise WorkflowError(f'Step {key!r} must be an object.')
        step_type = step.get('type', 'task')
        if step_type not in STEP_TYPES:
            raise WorkflowError(f'Step {key!r} has invalid type {step_type!r}.')
        if step_type == 'task' and not step.get('title'):
            raise WorkflowError(f'Task step {key!r} needs a title.')
        if step_type == 'action' and not step.get('command'):
            raise WorkflowError(f'Action step {key!r} needs a command.')
        if step.get('command') and step['command'] not in COMMANDS:
            raise WorkflowError(f'Step {key!r} references unknown capability {step["command"]!r}.')
        form = step.get('form')
        if form is not None:
            if not isinstance(form, dict) or not isinstance(form.get('fields'), list):
                raise WorkflowError(f'Task step {key!r} form must contain a fields list.')
            for field in form['fields']:
                if not field.get('name') or not field.get('label'):
                    raise WorkflowError(f'Task step {key!r} has a field without name or label.')
                field_type = field.get('type', 'text')
                if field_type not in {'text', 'textarea', 'date', 'datetime-local',
                                      'number', 'decimal', 'select', 'checkbox',
                                      'hidden', 'file', 'image', 'annotation',
                                      'external_viewer', 'custom'}:
                    raise WorkflowError(f'Task step {key!r} has unsupported field type {field_type!r}.')
        next_step = step.get('next')
        if next_step and next_step not in data['steps']:
            raise WorkflowError(f'Step {key!r} points to unknown next step {next_step!r}.')


def sync_definitions(actor_id: int | None = None) -> list[_Model('WorkflowDefinition')]:
    """Load YAML definitions and upsert their declared key/version."""
    definitions = []
    for path in definition_files():
        data = load_definition_file(path)
        definition = _Model('WorkflowDefinition').query.filter_by(
            key=data['key'], version=int(data['version'])).first()
        if definition is None:
            definition = _Model('WorkflowDefinition')(
                key=data['key'],
                version=int(data['version']),
                created_by=actor_id,
            )
            db.session.add(definition)
        definition.name = data['name']
        definition.description = data.get('description')
        definition.status = data.get('status', 'published')
        definition.definition = data
        definitions.append(definition)
    db.session.flush()
    return definitions


def published_definition(key: str) -> _Model('WorkflowDefinition') | None:
    return (_Model('WorkflowDefinition').query
            .filter_by(key=key, status='published')
            .order_by(_Model('WorkflowDefinition').version.desc())
            .first())


def latest_definition(key: str) -> _Model('WorkflowDefinition') | None:
    return (_Model('WorkflowDefinition').query
            .filter_by(key=key)
            .order_by(_Model('WorkflowDefinition').version.desc())
            .first())


def start_workflow(key: str, actor, patient_id: int | None = None,
                   encounter_id: int | None = None,
                   context: dict | None = None) -> _Model('WorkflowInstance'):
    definition = published_definition(key) or latest_definition(key)
    if definition is None:
        raise WorkflowError(f'Workflow {key!r} is not defined.')

    data = definition.definition or {}
    start_step = data.get('start_with_patient') if patient_id else data['start']
    start_step = start_step or data['start']

    instance = _Model('WorkflowInstance')(
        definition_id=definition.id,
        workflow_key=definition.key,
        workflow_version=definition.version,
        patient_id=patient_id,
        encounter_id=encounter_id,
        subject_type='patient' if patient_id else 'unlinked',
        subject_id=patient_id,
        status='active',
        current_step=start_step,
        context=context or {},
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(instance)
    db.session.flush()
    _event(instance, 'started', None, start_step, actor,
           {'patient_id': patient_id, 'encounter_id': encounter_id})
    _enter_step(instance, start_step, actor)
    db.session.flush()
    return instance


def _enter_step(instance: _Model('WorkflowInstance'), step_key: str, actor,
                payload: dict | None = None) -> None:
    definition = instance.definition.definition or {}
    steps = definition.get('steps', {})
    visited = 0

    while step_key:
        visited += 1
        if visited > MAX_STEPS:
            raise WorkflowError('Workflow exceeded the step limit.')
        step = steps.get(step_key)
        if step is None:
            raise WorkflowError(f'Unknown workflow step {step_key!r}.')

        instance.current_step = step_key
        step_type = step.get('type', 'task')

        if step_type == 'task':
            _ensure_task(instance, step_key, step)
            return

        if step_type == 'action':
            command_name = step['command']
            result = run_command(command_name, instance, actor, payload or {})
            if result:
                instance.context = {**(instance.context or {}), **result}
            _event(instance, 'action', step_key, step.get('next'), actor,
                   {'command': command_name, 'result': result or {}})
            step_key = step.get('next')
            if not step_key:
                _finish(instance, actor)
                return
            continue

        _finish(instance, actor)
        return

    _finish(instance, actor)


def _ensure_task(instance: _Model('WorkflowInstance'), step_key: str, step: dict) -> _Model('WorkflowTask'):
    existing = (_Model('WorkflowTask').query
                .filter_by(instance_id=instance.id, step_key=step_key,
                           status='pending')
                .first())
    if existing:
        return existing
    task = _Model('WorkflowTask')(
        instance_id=instance.id,
        step_key=step_key,
        title=step.get('title') or step_key.replace('_', ' ').title(),
        role=step.get('role'),
        status='pending',
        url=step.get('url'),
        instructions=step.get('instructions'),
    )
    db.session.add(task)
    db.session.flush()
    _event(instance, 'task_created', step_key, None, None,
           {'task_id': task.id, 'title': task.title, 'role': task.role})
    return task


def _finish(instance: _Model('WorkflowInstance'), actor) -> None:
    instance.status = 'completed'
    _event(instance, 'completed', instance.current_step, None, actor, {})


def current_task(instance: _Model('WorkflowInstance')) -> _Model('WorkflowTask') | None:
    return (_Model('WorkflowTask').query
            .filter_by(instance_id=instance.id, status='pending')
            .order_by(_Model('WorkflowTask').id.desc())
            .first())


def task_url(task: _Model('WorkflowTask')) -> str | None:
    if not task.url:
        return None
    instance = task.instance
    values = {
        'task_id': task.id,
        'instance_id': instance.id,
        'patient_id': instance.patient_id or '',
        'encounter_id': instance.encounter_id or '',
        'workflow_key': instance.workflow_key,
    }
    url = task.url
    for key, value in values.items():
        url = url.replace('{' + key + '}', str(value))
    return url


def submit_task(task_id: int, actor, data: dict | None = None) -> _Model('WorkflowInstance'):
    """Run a task's declared capability, then advance the workflow."""
    task = db.session.get(_Model('WorkflowTask'), task_id)
    if task is None:
        raise WorkflowError('Workflow task not found.')
    if task.status != 'pending':
        raise WorkflowError('Workflow task is not pending.')

    expected_role = (task.role or '').strip()
    actor_role = getattr(getattr(actor, 'role', None), 'name', '')
    if expected_role and actor_role not in {'Admin', expected_role}:
        raise WorkflowError(f'This task is assigned to {expected_role}.')

    instance = task.instance
    step = (instance.definition.definition or {}).get('steps', {}).get(task.step_key, {})
    payload = {**(step.get('command_params') or {}), **(data or {})}
    command_name = step.get('command')
    result = {}
    if command_name:
        result = run_command(command_name, instance, actor, payload)
        instance.context = {**(instance.context or {}), **result}
        if result.get('patient_id'):
            instance.patient_id = result['patient_id']
            instance.subject_id = result['patient_id']
            instance.subject_type = 'patient'
        if result.get('encounter_id'):
            instance.encounter_id = result['encounter_id']

    task.status = 'completed'
    task.completed_by = getattr(actor, 'id', None)
    task.completed_at = datetime.utcnow()
    task.data = payload
    _event(instance, 'task_completed', task.step_key, None, actor,
           {'task_id': task.id, 'data': payload, 'capability': command_name,
            'result': result})

    next_step = step.get('next')
    if next_step:
        _enter_step(instance, next_step, actor, payload)
    else:
        _finish(instance, actor)
    db.session.flush()
    return instance


def complete_task(task_id: int, actor, data: dict | None = None,
                  patient_id: int | None = None,
                  encounter_id: int | None = None) -> _Model('WorkflowInstance'):
    task = db.session.get(_Model('WorkflowTask'), task_id)
    if task is None:
        raise WorkflowError('Workflow task not found.')
    if task.status != 'pending':
        raise WorkflowError('Workflow task is not pending.')

    expected_role = (task.role or '').strip()
    actor_role = getattr(getattr(actor, 'role', None), 'name', '')
    if expected_role and actor_role not in {'Admin', expected_role}:
        raise WorkflowError(f'This task is assigned to {expected_role}.')

    instance = task.instance
    task.status = 'completed'
    task.completed_by = getattr(actor, 'id', None)
    task.completed_at = datetime.utcnow()
    task.data = data or task.data

    if patient_id:
        instance.patient_id = patient_id
        instance.subject_id = patient_id
        instance.subject_type = 'patient'
    if encounter_id:
        instance.encounter_id = encounter_id

    _event(instance, 'task_completed', task.step_key, None, actor,
           {'task_id': task.id, 'data': data or {}})

    definition = instance.definition.definition or {}
    step = definition.get('steps', {}).get(task.step_key, {})
    next_step = step.get('next')
    if next_step:
        _enter_step(instance, next_step, actor, data)
    else:
        _finish(instance, actor)
    db.session.flush()
    return instance


def cancel_instance(instance_id: int, actor, reason: str | None = None) -> _Model('WorkflowInstance'):
    instance = db.session.get(_Model('WorkflowInstance'), instance_id)
    if instance is None:
        raise WorkflowError('Workflow instance not found.')
    if instance.status != 'active':
        raise WorkflowError('Only active workflows can be cancelled.')
    for task in instance.tasks:
        if task.status == 'pending':
            task.status = 'cancelled'
    instance.status = 'cancelled'
    _event(instance, 'cancelled', instance.current_step, None, actor,
           {'reason': reason or ''})
    db.session.flush()
    return instance


def record_event(instance_id: int, event_type: str, actor,
                 payload: dict | None = None) -> _Model('WorkflowEvent') | None:
    instance = db.session.get(_Model('WorkflowInstance'), instance_id)
    if instance is None:
        return None
    return _event(instance, event_type, instance.current_step, None, actor, payload or {})


def _event(instance: _Model('WorkflowInstance'), event_type: str, from_step: str | None,
           to_step: str | None, actor, payload: dict) -> _Model('WorkflowEvent'):
    event = _Model('WorkflowEvent')(
        instance_id=instance.id,
        event_type=event_type,
        from_step=from_step,
        to_step=to_step,
        actor_id=getattr(actor, 'id', None) if actor else None,
        payload=payload or {},
    )
    db.session.add(event)
    return event


def run_command(name: str, instance: _Model('WorkflowInstance'), actor, payload: dict) -> dict:
    if name not in COMMANDS:
        raise WorkflowError(f'Qrokflow capability {name!r} is not registered.')
    context = {
        'instance': instance,
        'actor': actor,
        'patient': instance.patient,
        'encounter': instance.encounter,
        'db': db,
    }
    return run_capability(name, context, payload or {})
