"""Qrokflow commands for the editable patient clinical profile."""
from __future__ import annotations

from datetime import date

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import Patient, PatientProfileEntry
from hms.utils import log_audit_event
from hms.capabilities.registry import domain_command

CATEGORIES = {
    'allergy': 'Allergy',
    'symptom': 'Symptom',
    'infection': 'Infection',
    'lifestyle': 'Lifestyle',
    'risk_flag': 'Risk flag',
    'diagnosis': 'Diagnosis',
    'note': 'Clinical note',
}
SEVERITIES = {'mild', 'moderate', 'severe', 'critical'}
STATUSES = {'active', 'resolved'}


def _actor_id(context) -> int | None:
    return getattr(context.get('actor'), 'id', None)


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise WorkflowError('Onset date must use YYYY-MM-DD.') from exc


@domain_command('domain.clinical', 'patient.profile.save')
def save_entry(context, data):
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient not found.')
    category = (data.get('category') or '').strip()
    if category not in CATEGORIES:
        raise WorkflowError('Choose a valid clinical category.')
    name = (data.get('name') or '').strip()
    if not name:
        raise WorkflowError('Name is required.')
    entry_id = data.get('entry_id')
    entry = db.session.get(PatientProfileEntry, int(entry_id)) if entry_id else None
    is_new = entry is None
    if entry is None:
        entry = PatientProfileEntry(patient_id=patient.id, category=category,
                                    name=name)
        db.session.add(entry)
    entry.patient_id = patient.id
    entry.category = category
    entry.name = name
    entry.code = (data.get('code') or '').strip() or None
    severity = (data.get('severity') or '').strip().lower()
    entry.severity = severity if severity in SEVERITIES else None
    status = (data.get('status') or 'active').strip().lower()
    entry.status = status if status in STATUSES else 'active'
    entry.onset_date = _date(data.get('onset_date'))
    entry.notes = (data.get('notes') or '').strip() or None
    entry.recorded_by = _actor_id(context)
    db.session.flush()
    log_audit_event('patient_profile_entries', entry.id,
                    'CREATE' if is_new else 'UPDATE',
                    new_values={'patient_id': patient.id,
                                'category': entry.category,
                                'name': entry.name,
                                'status': entry.status},
                    user_id=_actor_id(context))
    return {'entry_id': entry.id, 'patient_id': patient.id,
            'message': f'{CATEGORIES[entry.category]} saved.'}
