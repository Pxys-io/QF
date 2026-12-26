"""Canonical encounter (visit) service.

Every clinical, diagnostic and financial record must belong to one episode of
care. This module is the single place that opens, reuses and links encounters
so MRU registration, appointment check-in, clinical charting, laboratory,
radiology, blood bank and billing never create parallel visits.
"""
from __future__ import annotations

from datetime import datetime

from hms.extensions import db
from hms.models import Encounter, EncounterEvent

ACTIVE_STATUSES = ('active', 'triaged', 'in_consultation', 'admitted')

PREFIXES = {
    'outpatient': 'OPD',
    'home_consultation': 'HOME',
    'er': 'ER',
    'inpatient': 'ADM',
}

TERMINAL_STATUSES = ('discharged', 'closed', 'cancelled', 'completed', 'deceased')


def next_encounter_number(encounter_type: str = 'outpatient') -> str:
    prefix = PREFIXES.get(encounter_type, 'ENC')
    today = datetime.now().strftime('%Y%m%d')
    base = f'{prefix}-{today}-'
    last = (Encounter.query.filter(Encounter.encounter_number.like(base + '%'))
            .order_by(Encounter.id.desc()).first())
    sequence = 1
    if last:
        try:
            sequence = int(last.encounter_number.rsplit('-', 1)[-1]) + 1
        except (ValueError, IndexError):
            sequence = Encounter.query.count() + 1
    return f'{base}{sequence:04d}'


from hms.services.events import record_event  # noqa: E402,F401


def find_open_encounter(patient_id: int, encounter_type: str | None = None,
                        encounter_id: int | None = None) -> Encounter | None:
    """Return the patient's active encounter, optionally scoped to a type."""
    if encounter_id:
        encounter = db.session.get(Encounter, int(encounter_id))
        if encounter is not None and encounter.patient_id == int(patient_id):
            return encounter
    query = Encounter.query.filter(Encounter.patient_id == int(patient_id),
                                   Encounter.status.in_(ACTIVE_STATUSES))
    if encounter_type:
        query = query.filter(Encounter.encounter_type == encounter_type)
    return query.order_by(Encounter.created_at.desc(), Encounter.id.desc()).first()


def open_or_reuse_encounter(patient_id: int, encounter_type: str = 'outpatient',
                            encounter_id: int | None = None,
                            doctor_id: int | None = None,
                            department_id: int | None = None,
                            chief_complaint: str | None = None,
                            notes: str | None = None,
                            actor=None, reuse: bool = True) -> Encounter:
    """Open a visit, or reuse the patient's current active visit.

    Reuse keeps one visit per patient/type while it is active. Once the visit
    is discharged or closed the next action creates a fresh encounter.
    """
    patient_id = int(patient_id)
    if encounter_id:
        encounter = db.session.get(Encounter, int(encounter_id))
        if encounter is None:
            raise ValueError('Encounter not found.')
        if encounter.patient_id != patient_id:
            raise ValueError('Encounter belongs to another patient.')
        return encounter
    if reuse:
        existing = find_open_encounter(patient_id, encounter_type)
        if existing is not None:
            if doctor_id and not existing.doctor_id:
                existing.doctor_id = doctor_id
            if department_id and not existing.department_id:
                existing.department_id = department_id
            return existing
    encounter = Encounter(
        encounter_number=next_encounter_number(encounter_type),
        patient_id=patient_id,
        encounter_type=encounter_type,
        status='active',
        doctor_id=doctor_id,
        department_id=department_id,
        chief_complaint=chief_complaint,
        notes=notes,
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(encounter)
    db.session.flush()
    record_event(encounter, 'started',
                 f'{encounter_type.replace("_", " ").title()} encounter opened.',
                 actor)
    return encounter


def ensure_encounter(patient_id: int, encounter_type: str = 'outpatient',
                     data: dict | None = None, actor=None, **kwargs) -> Encounter:
    """Resolve an encounter from submitted data or open/reuse the active one."""
    data = data or {}
    encounter_id = data.get('encounter_id') or None
    return open_or_reuse_encounter(
        patient_id, encounter_type=encounter_type,
        encounter_id=int(encounter_id) if encounter_id else None,
        doctor_id=kwargs.pop('doctor_id', None),
        department_id=kwargs.pop('department_id', None),
        chief_complaint=kwargs.pop('chief_complaint', data.get('chief_complaint')),
        notes=kwargs.pop('notes', None), actor=actor,
        reuse=kwargs.pop('reuse', True))


def close_encounter(encounter: Encounter, status: str = 'closed',
                    disposition: str | None = None, actor=None) -> Encounter:
    encounter.status = status
    encounter.disposition = disposition or encounter.disposition
    if status in ('discharged', 'closed', 'deceased'):
        encounter.discharged_at = datetime.now()
    record_event(encounter, 'closed', f'Encounter {status}.', actor)
    return encounter
