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
    # Outbound webhooks: domain event trigger (best effort)
    try:
        from hms.services.qf_integrations import dispatch_event
        dispatch_event(
            f'event.{event_type}',
            {
                'encounter_id': getattr(encounter, 'id', None),
                'event_type': event_type,
                'message': message,
                'user_id': getattr(actor, 'id', None),
            },
            tenant_key='default',
            context={'actor': actor},
        )
    except Exception:
        pass
    return event
