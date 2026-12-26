"""Emergency, outpatient and admission Qrokflow commands."""
from __future__ import annotations

from datetime import date, datetime

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import Bed, Encounter, EncounterEvent, LaboratoryTest, ServiceCatalog
from packs.healthcare.services.encounters import next_encounter_number
from packs.healthcare.services.queue import enqueue
from hms.utils import has_permission, log_audit_event

ZONES = {
    'waiting': 'Waiting room', 'triage': 'Triage', 'resuscitation': 'Resuscitation',
    'short_stay': 'Short stay', 'er_icu': 'ER ICU', 'suturing': 'Suturing room',
    'imaging': 'Imaging', 'labs': 'Labs / tests',
}


def _next_number(prefix):
    kind = {'OPD': 'outpatient', 'HOME': 'home_consultation',
            'ER': 'er', 'ADM': 'inpatient'}.get(prefix, 'outpatient')
    return next_encounter_number(kind)


def _require(actor, permission):
    """Re-check a command capability on submit, never trusting the form."""
    if not has_permission(actor, permission):
        raise WorkflowError('You do not have permission to perform this action.')


def _event(encounter, event_type, message, actor):
    db.session.add(EncounterEvent(encounter_id=encounter.id, event_type=event_type,
                                  message=message,
                                  user_id=getattr(actor, 'id', None)))


def _charge(encounter, service_code, actor):
    try:
        from packs.healthcare.services.rcm import capture_charge
        service = ServiceCatalog.query.filter_by(code=service_code).first()
        if service:
            capture_charge(encounter.patient, f'service:{service.code}', service.name,
                           user_id=getattr(actor, 'id', None))
    except Exception:
        db.session.rollback()


def _vitals(data):
    values = {}
    for field in ('blood_pressure', 'heart_rate', 'temperature', 'respiratory_rate',
                  'oxygen_saturation', 'gcs', 'weight'):
        value = (data.get(field) or '').strip() if isinstance(data.get(field), str) else data.get(field)
        if value not in (None, ''):
            values[field] = value
    return values or None


def _encounter(data):
    encounter = db.session.get(Encounter, int(data.get('encounter_id') or 0))
    if encounter is None:
        raise WorkflowError('Encounter not found.')
    return encounter


@domain_command('domain.clinical', 'emergency.visit.create')
def create_visit(context, data):
    actor = context.get('actor')
    _require(actor, 'create_medical_record')
    if not data.get('patient_id'):
        raise WorkflowError('Patient is required.')
    encounter = Encounter(
        encounter_number=_next_number('ER'),
        patient_id=int(data['patient_id']),
        encounter_type='er', status='active',
        doctor_id=int(data['doctor_id']) if data.get('doctor_id') else None,
        chief_complaint=data.get('chief_complaint'),
        notes=data.get('notes'),
        triage_level=int(data.get('triage_level') or 3),
        triage_notes=data.get('triage_notes'),
        zone=data.get('zone') or 'waiting',
        vital_signs=_vitals(data),
        created_by=getattr(actor, 'id', None))
    db.session.add(encounter)
    db.session.flush()
    _event(encounter, 'arrival', f'Arrived in {ZONES.get(encounter.zone, encounter.zone)} '
                                 f'with triage level {encounter.triage_level}.', actor)
    priority = ('emergency' if (encounter.triage_level or 9) <= 2
                else 'urgent' if (encounter.triage_level or 9) == 3 else 'routine')
    enqueue(encounter.patient_id, encounter.id, 'er', priority=priority)
    _charge(encounter, 'ER-TRIAGE', actor)
    return {'encounter_id': encounter.id,
            'message': f'ER visit {encounter.encounter_number} created.'}


@domain_command('domain.clinical', 'emergency.triage')
def triage(context, data):
    encounter = _encounter(data)
    actor = context.get('actor')
    _require(actor, 'triage_emergency')
    encounter.triage_level = int(data.get('triage_level') or encounter.triage_level or 3)
    encounter.triage_notes = data.get('triage_notes', encounter.triage_notes)
    vitals = _vitals(data)
    if vitals:
        encounter.vital_signs = {**(encounter.vital_signs or {}), **vitals}
    if encounter.zone in ('waiting', 'triage'):
        encounter.zone = 'triage'
    if encounter.status == 'active':
        encounter.status = 'triaged'
    _event(encounter, 'triage', f'Triage recorded: level {encounter.triage_level}.', actor)
    return {'encounter_id': encounter.id, 'message': 'Triage updated.'}


@domain_command('domain.clinical', 'emergency.order')
def order_service(context, data):
    encounter = _encounter(data)
    actor = context.get('actor')
    _require(actor, 'order_emergency')
    service = ServiceCatalog.query.filter_by(code=data.get('service_code')).first()
    if service is None:
        raise WorkflowError('Unknown service.')
    if service.category == 'Laboratory':
        test = LaboratoryTest(
            patient_id=encounter.patient_id, encounter_id=encounter.id,
            ordered_by=getattr(actor, 'id', None),
            test_type=service.name,
            priority='stat' if (encounter.triage_level or 9) <= 2 else 'urgent',
            status='pending', notes=f'Ordered from ER {encounter.encounter_number}')
        db.session.add(test)
        _event(encounter, 'lab_order', f'Laboratory ordered: {service.name}.', actor)
    else:
        _event(encounter, 'imaging_order', f'Imaging ordered: {service.name}.', actor)
    _charge(encounter, service.code, actor)
    return {'encounter_id': encounter.id, 'message': f'{service.name} ordered.'}


@domain_command('domain.clinical', 'emergency.admit')
def admit(context, data):
    encounter = _encounter(data)
    actor = context.get('actor')
    _require(actor, 'admit_emergency')
    admission = Encounter(
        encounter_number=_next_number('ADM'),
        patient_id=encounter.patient_id, encounter_type='inpatient',
        status='admitted', doctor_id=encounter.doctor_id or getattr(actor, 'id', None),
        department_id=encounter.department_id,
        chief_complaint=encounter.chief_complaint,
        ward=data.get('ward') or 'General ward', bed=data.get('bed'),
        admitted_at=datetime.now(), parent_encounter_id=encounter.id,
        notes=data.get('notes'), created_by=getattr(actor, 'id', None))
    db.session.add(admission)
    encounter.status = 'admitted'
    encounter.zone = 'admitted'
    encounter.disposition = 'admitted'
    _event(encounter, 'admitted',
           f'Admitted to {admission.ward}'
           f'{" bed " + admission.bed if admission.bed else ""}.', actor)
    _charge(admission, 'ADM-GEN', actor)
    return {'encounter_id': encounter.id, 'admission_id': admission.id,
            'message': f'Patient admitted as {admission.encounter_number}.'}


@domain_command('domain.clinical', 'emergency.encounter.create')
def create_encounter(context, data):
    actor = context.get('actor')
    _require(actor, 'create_medical_record')
    if not data.get('patient_id'):
        raise WorkflowError('Patient is required.')
    encounter_type = data.get('encounter_type') or 'outpatient'
    if encounter_type not in ('outpatient', 'home_consultation'):
        raise WorkflowError('Unsupported encounter type.')
    encounter = Encounter(
        encounter_number=_next_number(
            'OPD' if encounter_type == 'outpatient' else 'HOME'),
        patient_id=int(data['patient_id']), encounter_type=encounter_type,
        status='active',
        doctor_id=int(data['doctor_id']) if data.get('doctor_id') else None,
        chief_complaint=data.get('chief_complaint'), notes=data.get('notes'),
        vital_signs=_vitals(data), created_by=getattr(actor, 'id', None))
    db.session.add(encounter)
    db.session.flush()
    _event(encounter, 'started',
           f'{encounter_type.replace("_", " ").title()} encounter started.', actor)
    enqueue(encounter.patient_id, encounter.id, 'opd',
            service_area_id=encounter.department_id)
    _charge(encounter, 'CONS-OPD' if encounter_type == 'outpatient' else 'CONS-HOME', actor)
    return {'encounter_id': encounter.id, 'encounter_type': encounter_type,
            'message': 'Encounter created.'}


@domain_command('domain.clinical', 'emergency.admission.create')
def create_admission(context, data):
    actor = context.get('actor')
    _require(actor, 'admit_emergency')
    if not data.get('patient_id'):
        raise WorkflowError('Patient is required.')
    bed_value = (data.get('bed') or '').strip() if isinstance(data.get('bed'), str) else data.get('bed')
    bed_row = None
    if bed_value not in (None, ''):
        try:
            bed_row = db.session.get(Bed, int(bed_value))
        except (TypeError, ValueError):
            bed_row = None
        if bed_row is not None and bed_row.status != 'available':
            raise WorkflowError('That bed is no longer available.')
    ward = data.get('ward') or (bed_row.ward if bed_row else 'General ward')
    bed_number = bed_row.bed_number if bed_row else (str(bed_value) if bed_value not in (None, '') else None)
    admission = Encounter(
        encounter_number=_next_number('ADM'),
        patient_id=int(data['patient_id']), encounter_type='inpatient',
        status='admitted',
        doctor_id=int(data['doctor_id']) if data.get('doctor_id') else None,
        chief_complaint=data.get('reason'),
        ward=ward, bed=bed_number,
        arrival_mode=data.get('arrival_mode'),
        mobility=data.get('mobility'),
        consciousness=data.get('consciousness'),
        admitted_at=datetime.now(), created_by=getattr(actor, 'id', None))
    db.session.add(admission)
    db.session.flush()
    if bed_row is not None:
        bed_row.status = 'occupied'
        bed_row.patient_id = admission.patient_id
        bed_row.encounter_id = admission.id
    _event(admission, 'admitted', f'Elective admission to {admission.ward}.', actor)
    _charge(admission, 'ADM-GEN', actor)
    return {'encounter_id': admission.id, 'message': 'Admission created.'}


@domain_command('domain.clinical', 'emergency.admission.discharge')
def discharge_admission(context, data):
    admission = _encounter(data)
    actor = context.get('actor')
    _require(actor, 'discharge_emergency')
    if admission.encounter_type != 'inpatient':
        raise WorkflowError('Not an inpatient admission.')
    admission.status = 'discharged'
    admission.discharged_at = datetime.now()
    admission.disposition = data.get('disposition') or 'discharged'
    _event(admission, 'discharged', f'Discharged from {admission.ward}.', actor)
    return {'encounter_id': admission.id, 'message': 'Patient discharged from admission.'}


@domain_command('domain.clinical', 'encounter.move')
def move_patient(context, data):
    """Move an inpatient to another ward/bed, releasing the old bed."""
    actor = context.get('actor')
    _require(actor, 'admit_emergency')
    encounter = _encounter(data)
    if encounter.encounter_type != 'inpatient':
        raise WorkflowError('Only inpatient admissions can be moved.')
    raw_bed = data.get('bed_id') or data.get('bed')
    bed = db.session.get(Bed, int(raw_bed)) if raw_bed else None
    if bed is not None and bed.encounter_id not in (None, encounter.id) \
            and bed.status != 'available':
        raise WorkflowError('That bed is no longer available.')
    old_bed = Bed.query.filter_by(encounter_id=encounter.id).first()
    if old_bed is not None and (bed is None or old_bed.id != bed.id):
        old_bed.status = 'available'
        old_bed.patient_id = None
        old_bed.encounter_id = None
    if bed is not None:
        bed.status = 'occupied'
        bed.patient_id = encounter.patient_id
        bed.encounter_id = encounter.id
        encounter.ward = bed.ward
        encounter.bed = bed.bed_number
    elif data.get('ward'):
        encounter.ward = data['ward']
        encounter.bed = None
    _event(encounter, 'moved',
           f'Moved to {encounter.ward} / {encounter.bed or "unassigned"}.', actor)
    return {'encounter_id': encounter.id,
            'message': f'Patient moved to {encounter.ward}.'}


@domain_command('domain.clinical', 'encounter.transfer')
def transfer_patient(context, data):
    """Transfer an inpatient to another department/ward."""
    actor = context.get('actor')
    _require(actor, 'admit_emergency')
    encounter = _encounter(data)
    if encounter.encounter_type != 'inpatient':
        raise WorkflowError('Only inpatient admissions can be transferred.')
    if data.get('department_id'):
        encounter.department_id = int(data['department_id'])
    if data.get('ward'):
        encounter.ward = data['ward'].strip()
        encounter.bed = None
        bed = Bed.query.filter_by(encounter_id=encounter.id).first()
        if bed is not None:
            bed.status = 'available'
            bed.patient_id = None
            bed.encounter_id = None
    _event(encounter, 'transferred',
           f'Transferred to {encounter.ward or "another department"}'
           + (f': {data.get("reason")}' if data.get('reason') else ''), actor)
    return {'encounter_id': encounter.id,
            'message': 'Patient transferred.'}


@domain_command('domain.clinical', 'encounter.discharge')
def discharge_patient(context, data):
    """Discharge any open encounter and release its bed."""
    actor = context.get('actor')
    _require(actor, 'discharge_emergency')
    encounter = _encounter(data)
    if encounter.status in ('discharged', 'closed', 'cancelled'):
        raise WorkflowError('This encounter is already closed.')
    encounter.status = 'discharged'
    encounter.discharged_at = datetime.now()
    encounter.disposition = data.get('disposition') or 'discharged'
    if data.get('notes'):
        encounter.disposition_notes = data['notes']
    bed = Bed.query.filter_by(encounter_id=encounter.id).first()
    if bed is not None:
        bed.status = 'available'
        bed.patient_id = None
        bed.encounter_id = None
    _event(encounter, 'discharged',
           f'Discharged ({encounter.disposition}).', actor)
    return {'encounter_id': encounter.id,
            'message': 'Patient discharged.'}
