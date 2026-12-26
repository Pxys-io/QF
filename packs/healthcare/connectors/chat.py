"""Qrokflow commands for encounter chat."""
from __future__ import annotations

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import ChatRoom, Encounter, Patient
from packs.healthcare.services.chat import ensure_patient_room, post_message
from hms.utils import log_audit_event
from hms.capabilities.registry import domain_command


def _actor_id(context) -> int | None:
    return getattr(context.get('actor'), 'id', None)


@domain_command('domain.clinical', 'chat.patient.start')
def start_patient_chat(context, data):
    patient = db.session.get(Patient, int(data.get('patient_id') or 0))
    if patient is None:
        raise WorkflowError('Patient not found.')
    encounter = (db.session.get(Encounter, int(data['encounter_id']))
                 if data.get('encounter_id') else None)
    room = ensure_patient_room(patient, encounter, context.get('actor'))
    log_audit_event('chat_rooms', room.id, 'CREATE',
                    new_values={'patient_id': patient.id,
                                'encounter_id': room.encounter_id},
                    user_id=_actor_id(context))
    return {'room_id': room.id, 'patient_id': patient.id,
            'message': f'Chat opened for {patient.first_name} {patient.last_name}.'}


@domain_command('domain.clinical', 'chat.message.send')
def send_message(context, data):
    room = db.session.get(ChatRoom, int(data.get('room_id') or 0))
    if room is None:
        raise WorkflowError('Chat room not found.')
    try:
        message = post_message(room, context.get('actor'), data.get('body'))
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    return {'room_id': room.id, 'message_id': message.id,
            'patient_id': room.patient_id,
            'message': 'Message sent.'}
