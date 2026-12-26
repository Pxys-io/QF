"""Prescription-to-pharmacy handoff helpers."""
from __future__ import annotations

from sqlalchemy import func

from hms.extensions import db
from hms.models import Medication, PharmacyDispense
from packs.healthcare.services.dictionaries import ensure_medications


def create_dispense_lines(record, medications, patient_id, encounter_id):
    """Create one pharmacy line per prescribed medication."""
    lines = []
    if not medications:
        return lines
    ensure_medications()
    for item in medications:
        name = (item.get('name') or '').strip()
        if not name:
            continue
        medication = Medication.query.filter(
            func.lower(Medication.name) == name.lower()).first()
        line = PharmacyDispense(
            patient_id=patient_id,
            encounter_id=encounter_id,
            medical_record_id=record.id if record else None,
            medication_id=medication.id if medication else None,
            medication_name=name,
            dosage=item.get('dosage'),
            route=item.get('route'),
            frequency=item.get('frequency'),
            duration=item.get('duration'),
            instructions=item.get('instructions'),
            quantity_ordered=max(int(item.get('quantity') or 1), 1),
            quantity_dispensed=0,
            status='pending',
        )
        db.session.add(line)
        lines.append(line)
    db.session.flush()
    return lines


def reset_pending_dispense_lines(record, medications, patient_id, encounter_id):
    """Replace still-pending lines after a prescription edit.

    Already dispensed or partially dispensed lines are never deleted.
    """
    (PharmacyDispense.query
     .filter_by(medical_record_id=record.id, status='pending')
     .delete(synchronize_session=False))
    return create_dispense_lines(record, medications, patient_id, encounter_id)
