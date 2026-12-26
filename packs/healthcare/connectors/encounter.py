"""Encounter capabilities used by Qrokflow definitions."""
from datetime import datetime

from hms.extensions import db
from hms.models import Clinic, Encounter, EncounterEvent, User
from hms.capabilities.registry import command, WorkflowError
from hms.capabilities.registry import domain_command


def _next_number(prefix: str) -> str:
    count = Encounter.query.count() + 1
    return f'{prefix}-{datetime.now():%Y%m%d}-{count:05d}'


@domain_command('domain.clinical', 'encounter.open')
def open_encounter(context: dict, data: dict) -> dict:
    patient = context.get('patient')
    if patient is None:
        raise WorkflowError('A patient is required before opening an encounter.')

    clinic_id = data.get('clinic_id') or data.get('department_id')
    doctor_id = data.get('doctor_id')
    encounter_type = data.get('encounter_type') or 'outpatient'
    if encounter_type not in {'outpatient', 'home_consultation'}:
        raise WorkflowError('Qrokflow can open outpatient or home-consultation encounters here.')

    clinic = db.session.get(Clinic, int(clinic_id)) if clinic_id else None
    doctor = db.session.get(User, int(doctor_id)) if doctor_id else None

    encounter = Encounter(
        encounter_number=_next_number('OPD' if encounter_type == 'outpatient' else 'HOME'),
        patient_id=patient.id,
        encounter_type=encounter_type,
        status='active',
        doctor_id=doctor.id if doctor else None,
        department_id=clinic.id if clinic else None,
        chief_complaint=data.get('chief_complaint'),
        notes=data.get('notes'),
        created_by=getattr(context.get('actor'), 'id', None),
    )
    db.session.add(encounter)
    db.session.flush()
    db.session.add(EncounterEvent(
        encounter_id=encounter.id,
        event_type='started',
        message=f'{encounter_type.replace("_", " ").title()} encounter started.',
        user_id=getattr(context.get('actor'), 'id', None),
    ))
    return {'encounter_id': encounter.id, 'encounter_number': encounter.encounter_number}
