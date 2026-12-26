"""Automatic service queues.

Queues are operational worklists created by domain events. Staff never add a
patient to a queue by hand: registration, appointment check-in, laboratory,
radiology, pharmacy and emergency events enqueue the patient themselves.
"""
from __future__ import annotations

from hms.extensions import db
from hms.models import ServiceQueue

ACTIVE_STATUSES = ('waiting', 'called')


def enqueue(patient_id: int, encounter_id: int | None, queue_type: str,
            service_area_id: int | None = None, priority: str = 'routine',
            notes: str | None = None) -> tuple[ServiceQueue, bool]:
    """Create one active queue entry per patient/visit/queue type.

    Returns ``(entry, created)``. A repeated event reuses the waiting/called
    entry instead of creating duplicates.
    """
    existing = (ServiceQueue.query
                .filter(ServiceQueue.patient_id == int(patient_id),
                        ServiceQueue.encounter_id == encounter_id,
                        ServiceQueue.queue_type == queue_type,
                        ServiceQueue.status.in_(ACTIVE_STATUSES))
                .order_by(ServiceQueue.arrival_time.desc())
                .first())
    if existing is not None:
        if priority in ('urgent', 'stat', 'emergency') and \
                existing.priority not in ('urgent', 'stat', 'emergency'):
            existing.priority = priority
        return existing, False
    entry = ServiceQueue(
        patient_id=int(patient_id),
        encounter_id=encounter_id,
        queue_type=queue_type,
        service_area_id=service_area_id,
        priority=priority or 'routine',
        status='waiting',
        notes=notes,
    )
    db.session.add(entry)
    db.session.flush()
    return entry, True
