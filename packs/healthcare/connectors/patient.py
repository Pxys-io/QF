"""Patient capabilities used by Qrokflow definitions."""
from datetime import date, datetime

from flask import session

from hms.extensions import db
from hms.models import Patient
from packs.healthcare.services.billing import ensure_draft_bill
from packs.healthcare.services.encounters import open_or_reuse_encounter
from packs.healthcare.services.queue import enqueue
from hms.utils import generate_patient_number
from hms.capabilities.registry import command, WorkflowError
from hms.capabilities.registry import domain_command


def _date(value):
    if not value:
        raise WorkflowError('Date of birth is required.')
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise WorkflowError('Date of birth must use YYYY-MM-DD.') from exc


def _pick(data, *keys):
    for key in keys:
        value = data.get(key)
        if value not in (None, ''):
            return value
    return None


def _apply_identity(patient, data):
    """Identity-verification codeword used on the phone."""
    if 'codeword' in data:
        patient.codeword = (data.get('codeword') or '').strip() or None


def _apply_nested(patient, data):
    """Accept both Qrokflow field names and legacy form names."""
    address = {key: value for key, value in {
        'street': _pick(data, 'address_street', 'street_address'),
        'city': _pick(data, 'address_city', 'city'),
        'state': _pick(data, 'address_state', 'state'),
        'zip_code': _pick(data, 'address_zip_code', 'zip_code'),
        'country': _pick(data, 'address_country', 'country'),
    }.items() if value}
    emergency = {key: value for key, value in {
        'name': _pick(data, 'emergency_name'),
        'relationship': _pick(data, 'emergency_relationship'),
        'phone': _pick(data, 'emergency_phone'),
        'email': _pick(data, 'emergency_email'),
    }.items() if value}
    insurance = {key: value for key, value in {
        'provider': _pick(data, 'insurance_provider'),
        'policy_number': _pick(data, 'insurance_policy_number', 'insurance_policy'),
        'group_number': _pick(data, 'insurance_group_number', 'insurance_group'),
        'member_id': _pick(data, 'insurance_member_id'),
    }.items() if value}
    patient.address = address or None
    patient.emergency_contact = emergency or None
    patient.insurance_info = insurance or None


@domain_command('domain.clinical', 'patient.register')
def register(context: dict, data: dict) -> dict:
    first_name = (data.get('first_name') or '').strip()
    last_name = (data.get('last_name') or '').strip()
    if not first_name or not last_name:
        raise WorkflowError('First name and last name are required.')

    patient_number = generate_patient_number()
    patient = Patient(
        patient_number=patient_number,
        medical_record_number=f'MR{patient_number[3:]}',
        first_name=first_name,
        last_name=last_name,
        date_of_birth=_date(data.get('date_of_birth')),
        gender=data.get('gender'),
        phone=data.get('phone'),
        email=data.get('email'),
        created_by=getattr(context.get('actor'), 'id', None),
    )
    _apply_nested(patient, data)
    _apply_identity(patient, data)
    db.session.add(patient)
    db.session.flush()
    encounter = open_or_reuse_encounter(
        patient.id, 'outpatient', doctor_id=None,
        actor=context.get('actor'), reuse=False)
    queue_entry, _ = enqueue(patient.id, encounter.id, 'triage',
                             priority='routine')
    bill = ensure_draft_bill(patient, encounter.id,
                             getattr(context.get('actor'), 'id', None))
    from packs.healthcare.services.chat import ensure_patient_room
    room = ensure_patient_room(patient, encounter, context.get('actor'))
    return {'patient_id': patient.id, 'patient_number': patient.patient_number,
            'encounter_id': encounter.id,
            'encounter_number': encounter.encounter_number,
            'queue_id': queue_entry.id, 'bill_id': bill.id,
            'room_id': room.id}


@domain_command('domain.clinical', 'patient.update')
def update(context: dict, data: dict) -> dict:
    patient_id = data.get('patient_id')
    patient = db.session.get(Patient, int(patient_id)) if patient_id else None
    if patient is None:
        raise WorkflowError('Patient not found.')

    first_name = (data.get('first_name') or '').strip()
    last_name = (data.get('last_name') or '').strip()
    if not first_name or not last_name:
        raise WorkflowError('First name and last name are required.')

    patient.first_name = first_name
    patient.last_name = last_name
    patient.date_of_birth = _date(data.get('date_of_birth'))
    patient.gender = data.get('gender') or None
    patient.phone = data.get('phone') or None
    patient.email = data.get('email') or None
    _apply_nested(patient, data)
    _apply_identity(patient, data)
    patient.updated_at = datetime.utcnow()
    db.session.flush()
    return {'patient_id': patient.id, 'patient_number': patient.patient_number}
def deactivate(context: dict, data: dict) -> dict:
    patient_id = data.get('patient_id')
    patient = db.session.get(Patient, int(patient_id)) if patient_id else None
    if patient is None:
        raise WorkflowError('Patient not found.')
    patient.is_active = False
    patient.updated_at = datetime.utcnow()
    db.session.flush()
    return {'patient_id': patient.id, 'patient_number': patient.patient_number}


@domain_command('domain.clinical', 'patient.set_context')
def set_context(context: dict, data: dict) -> dict:
    try:
        patient_id = int(data.get('patient_id') or 0)
    except (TypeError, ValueError):
        raise WorkflowError('Invalid patient context.')
    patient = db.session.get(Patient, patient_id) if patient_id else None
    if patient is None:
        raise WorkflowError('Patient not found.')
    session['patient_context_id'] = patient.id
    return {'patient_id': patient.id, 'message':
            f'Patient context set to {patient.first_name} {patient.last_name}.'}


@domain_command('domain.clinical', 'patient.clear_context')
def clear_context(context: dict, data: dict) -> dict:
    session.pop('patient_context_id', None)
    return {'message': 'Patient context cleared.'}


@domain_command('domain.clinical', 'patient.view')
def record_view(context: dict, data: dict) -> dict:
    """Record a chart-view event in the patient audit trail."""
    from hms.utils import log_audit_event
    try:
        patient_id = int(data.get('patient_id') or 0)
    except (TypeError, ValueError):
        raise WorkflowError('Invalid patient context.')
    patient = db.session.get(Patient, patient_id) if patient_id else None
    if patient is None:
        raise WorkflowError('Patient not found.')
    log_audit_event('patients', patient.id, 'VIEW',
                    new_values={'chart_viewed': True},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'patient_id': patient.id}


@domain_command('domain.clinical', 'patient.merge.preview')
def merge_preview(context, data):
    target = db.session.get(Patient, int(data.get('patient_id') or 0))
    duplicate = db.session.get(Patient, int(data.get('duplicate_id') or 0))
    if target is None or duplicate is None:
        raise WorkflowError('Choose both the surviving and duplicate patient.')
    if target.id == duplicate.id:
        raise WorkflowError('Choose two different patients.')
    return {'patient_id': target.id, 'duplicate_id': duplicate.id,
            'message': 'Review the merge preview before confirming.'}


@domain_command('domain.clinical', 'patient.merge')
def merge(context: dict, data: dict) -> dict:
    from packs.healthcare.services.merge import merge_patients
    from hms.utils import log_audit_event
    target = db.session.get(Patient, int(data.get('patient_id') or 0))
    duplicate = db.session.get(Patient, int(data.get('duplicate_id') or 0))
    if target is None or duplicate is None:
        raise WorkflowError('Choose both the surviving and duplicate patient.')
    if (data.get('confirm') or '').lower() not in ('merge', 'yes', '1'):
        raise WorkflowError('Confirm the merge before continuing.')
    try:
        result = merge_patients(target, duplicate)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    log_audit_event('patients', target.id, 'UPDATE',
                    new_values={'merged_from': duplicate.id,
                                'moved': result['moved']},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'patient_id': target.id,
            'message': f'Merged {duplicate.first_name} {duplicate.last_name} '
                       f'into {target.first_name} {target.last_name}.'}
