"""Generic encounter-event writer used by the QF ``events`` command primitive."""
from __future__ import annotations

from hms.extensions import db


def record_event(encounter, event_type: str, message: str, actor=None):
    from hms.services.qf_models import get_model
    EncounterEvent = get_model('EncounterEvent')
    event = EncounterEvent(encounter_id=encounter.id, event_type=event_type,
                           message=message,
                           user_id=getattr(actor, 'id', None))
    db.session.add(event)
    return event
