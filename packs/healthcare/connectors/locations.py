"""Ward, room and bed hierarchy commands."""
from __future__ import annotations

from datetime import datetime

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import Bed, Encounter, Patient, Room, Ward
from packs.healthcare.services.encounters import open_or_reuse_encounter, record_event
from hms.utils import has_permission, log_audit_event
from hms.capabilities.registry import domain_command


def _require(actor, name):
    if not actor or not has_permission(actor, name):
        raise WorkflowError('You do not have permission to change bed management.')


def _active(data, default=True) -> bool:
    if 'is_active' not in data:
        return default
    return str(data.get('is_active')).lower() in ('1', 'true', 'on', 'yes', 'y')


@domain_command('domain.clinical', 'ward.save')
def save_ward(context, data):
    _require(context.get('actor'), 'manage_wards')
    name = (data.get('name') or '').strip()
    if not name:
        raise WorkflowError('Ward name is required.')
    ward = db.session.get(Ward, int(data.get('ward_id') or 0)) if data.get('ward_id') else None
    is_new = ward is None
    existing = Ward.query.filter(Ward.name.ilike(name)).first()
    if existing is not None and (ward is None or existing.id != ward.id):
        raise WorkflowError(f'A ward named {name} already exists.')
    if ward is None:
        ward = Ward(name=name)
        db.session.add(ward)
    ward.name = name
    ward.department_id = (int(data['department_id'])
                          if data.get('department_id') else None)
    ward.floor = (data.get('floor') or '').strip() or None
    ward.description = (data.get('description') or '').strip() or None
    ward.is_active = _active(data, default=True)
    db.session.flush()
    log_audit_event('wards', ward.id, 'CREATE' if is_new else 'UPDATE',
                    new_values={'name': ward.name,
                                'department_id': ward.department_id},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'ward_id': ward.id, 'message': f'Ward {ward.name} saved.'}


@domain_command('domain.clinical', 'room.save')
def save_room(context, data):
    _require(context.get('actor'), 'manage_wards')
    ward = db.session.get(Ward, int(data.get('ward_id') or 0))
    if ward is None:
        raise WorkflowError('Choose a ward first.')
    number = (data.get('number') or '').strip()
    if not number:
        raise WorkflowError('Room number is required.')
    room = db.session.get(Room, int(data.get('room_id') or 0)) if data.get('room_id') else None
    is_new = room is None
    existing = Room.query.filter(Room.ward_id == ward.id,
                                 Room.number.ilike(number)).first()
    if existing is not None and (room is None or existing.id != room.id):
        raise WorkflowError(f'Room {number} already exists in {ward.name}.')
    try:
        capacity = int(data.get('capacity') or 1)
    except (TypeError, ValueError):
        capacity = 1
    if room is None:
        room = Room(ward_id=ward.id, number=number)
        db.session.add(room)
    room.ward_id = ward.id
    room.number = number
    room.room_type = data.get('room_type') or 'general'
    room.capacity = max(capacity, 1)
    room.is_active = _active(data, default=True)
    db.session.flush()
    log_audit_event('rooms', room.id, 'CREATE' if is_new else 'UPDATE',
                    new_values={'ward_id': ward.id, 'number': room.number},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'room_id': room.id, 'ward_id': ward.id,
            'message': f'Room {room.number} saved in {ward.name}.'}


@domain_command('domain.clinical', 'bed.save')
def save_bed(context, data):
    _require(context.get('actor'), 'manage_wards')
    ward = db.session.get(Ward, int(data.get('ward_id') or 0)) if data.get('ward_id') else None
    room = db.session.get(Room, int(data.get('room_id') or 0)) if data.get('room_id') else None
    if ward is None and (data.get('ward') or '').strip():
        # Backwards-compatible path for imports and older clients.
        name = data['ward'].strip()
        ward = Ward.query.filter(Ward.name.ilike(name)).first()
        if ward is None:
            ward = Ward(name=name, is_active=True)
            db.session.add(ward)
            db.session.flush()
        if room is None:
            room = Room.query.filter_by(ward_id=ward.id, number='Main').first()
            if room is None:
                room = Room(ward_id=ward.id, number='Main',
                            room_type='general', capacity=1, is_active=True)
                db.session.add(room)
                db.session.flush()
    if ward is None:
        raise WorkflowError('Choose a ward for the bed.')
    if room is not None and room.ward_id != ward.id:
        raise WorkflowError('The room does not belong to the chosen ward.')
    number = (data.get('bed_number') or '').strip()
    if not number:
        raise WorkflowError('Bed number is required.')
    bed = db.session.get(Bed, int(data.get('bed_id') or 0)) if data.get('bed_id') else None
    is_new = bed is None
    existing = Bed.query.filter(Bed.ward_id == ward.id,
                                Bed.bed_number.ilike(number)).first()
    if existing is not None and (bed is None or existing.id != bed.id):
        raise WorkflowError(f'Bed {number} already exists in {ward.name}.')
    if bed is None:
        bed = Bed(ward_id=ward.id, ward=ward.name, bed_number=number)
        db.session.add(bed)
    bed.ward_id = ward.id
    bed.ward = ward.name
    bed.room_id = room.id if room is not None else None
    bed.bed_number = number
    bed.bed_type = data.get('bed_type') or 'standard'
    if bed.status != 'occupied':
        bed.status = data.get('status') or 'available'
    bed.is_active = _active(data, default=True)
    db.session.flush()
    log_audit_event('beds', bed.id, 'CREATE' if is_new else 'UPDATE',
                    new_values={'ward': ward.name, 'bed': bed.bed_number,
                                'room_id': bed.room_id, 'status': bed.status},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'bed_id': bed.id, 'message': f'Bed {bed.bed_number} saved.'}


@domain_command('domain.clinical', 'bed.assign')
def assign_bed(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_beds')
    bed = db.session.get(Bed, int(data.get('bed_id') or 0))
    if bed is None:
        raise WorkflowError('Bed not found.')
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient not found.')
    if bed.status == 'blocked':
        raise WorkflowError('This bed is blocked.')
    if bed.patient_id and bed.patient_id != patient.id:
        raise WorkflowError('This bed is already occupied by another patient.')
    encounter = (db.session.get(Encounter, int(data['encounter_id']))
                 if data.get('encounter_id') else None)
    if encounter is not None and encounter.patient_id != patient.id:
        raise WorkflowError('The encounter does not belong to this patient.')
    if encounter is None:
        encounter = open_or_reuse_encounter(patient.id, 'inpatient',
                                            actor=actor)
    # Release any previous bed occupied by the same patient.
    previous = (Bed.query.filter(Bed.patient_id == patient.id,
                                 Bed.id != bed.id).first())
    if previous is not None:
        previous.status = 'available'
        previous.patient_id = None
        previous.encounter_id = None
    encounter.encounter_type = 'inpatient'
    encounter.status = 'admitted'
    encounter.admitted_at = encounter.admitted_at or datetime.now()
    encounter.ward = bed.ward
    encounter.bed = bed.bed_number
    if bed.ward_ref is not None and bed.ward_ref.department_id:
        encounter.department_id = bed.ward_ref.department_id
    bed.status = 'occupied'
    bed.patient_id = patient.id
    bed.encounter_id = encounter.id
    record_event(encounter, 'bed_assigned',
                 f'Assigned to {bed.ward} / {bed.bed_number}.', actor)
    db.session.flush()
    log_audit_event('beds', bed.id, 'UPDATE',
                    new_values={'patient_id': patient.id,
                                'encounter_id': encounter.id},
                    user_id=getattr(actor, 'id', None))
    return {'bed_id': bed.id, 'encounter_id': encounter.id,
            'patient_id': patient.id,
            'message': f'{patient.first_name} {patient.last_name} assigned to '
                       f'{bed.ward} / {bed.bed_number}.'}


@domain_command('domain.clinical', 'bed.release')
def release_bed(context, data):
    actor = context.get('actor')
    _require(actor, 'manage_beds')
    bed = db.session.get(Bed, int(data.get('bed_id') or 0))
    if bed is None:
        raise WorkflowError('Bed not found.')
    encounter = bed.encounter
    bed.status = data.get('status') or 'available'
    bed.patient_id = None
    bed.encounter_id = None
    if encounter is not None:
        encounter.bed = None
        record_event(encounter, 'bed_released',
                     f'Released {bed.ward} / {bed.bed_number}.', actor)
    db.session.flush()
    log_audit_event('beds', bed.id, 'UPDATE',
                    new_values={'status': bed.status}, user_id=getattr(actor, 'id', None))
    return {'bed_id': bed.id, 'message': 'Bed released.'}
