"""Encounter-centric chat rooms and messages."""
from __future__ import annotations

from datetime import datetime

from hms.extensions import db
from hms.models import (ChatMessage, ChatParticipant, ChatRoom, Encounter,
                        Patient, User)


def _display_name(patient: Patient | None, encounter: Encounter | None) -> str:
    if patient is None:
        return 'Conversation'
    name = f'{patient.first_name} {patient.last_name}'
    return f'{name} · {encounter.encounter_number}' if encounter else name


def ensure_patient_room(patient: Patient, encounter: Encounter | None = None,
                        actor=None) -> ChatRoom:
    """Return the visit's room, creating it (and a system message) if needed."""
    if encounter is None:
        from packs.healthcare.services.encounters import find_open_encounter
        encounter = find_open_encounter(patient.id)
    room = None
    if encounter is not None:
        room = ChatRoom.query.filter_by(encounter_id=encounter.id).first()
    if room is None and encounter is None:
        room = (ChatRoom.query
                .filter_by(patient_id=patient.id, is_archived=False)
                .order_by(ChatRoom.id.desc()).first())
    if room is not None:
        _join(room, actor)
        return room
    room = ChatRoom(
        name=_display_name(patient, encounter),
        room_type='patient',
        patient_id=patient.id,
        encounter_id=encounter.id if encounter else None,
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(room)
    db.session.flush()
    db.session.add(ChatMessage(
        room_id=room.id, user_id=None, message_type='system',
        body=(f'Room created for visit {encounter.encounter_number}.'
              if encounter else 'Room created.')))
    room.last_message_at = datetime.utcnow()
    _join(room, actor)
    db.session.flush()
    return room


def _join(room: ChatRoom, actor) -> None:
    user_id = getattr(actor, 'id', None)
    if not user_id:
        return
    exists = ChatParticipant.query.filter_by(room_id=room.id,
                                             user_id=user_id).first()
    if exists is None:
        db.session.add(ChatParticipant(room_id=room.id, user_id=user_id,
                                       last_read_at=datetime.utcnow()))


def post_message(room: ChatRoom, actor, body: str) -> ChatMessage:
    text = (body or '').strip()
    if not text:
        raise ValueError('Type a message before sending.')
    message = ChatMessage(room_id=room.id,
                          user_id=getattr(actor, 'id', None),
                          body=text, message_type='text')
    db.session.add(message)
    room.last_message_at = datetime.utcnow()
    _join(room, actor)
    db.session.flush()
    return message


def room_members(room: ChatRoom) -> list[dict]:
    rows = (db.session.query(User, ChatParticipant)
            .join(ChatParticipant, ChatParticipant.user_id == User.id)
            .filter(ChatParticipant.room_id == room.id)
            .order_by(User.first_name, User.last_name).all())
    return [{'id': user.id,
             'name': f'{user.first_name} {user.last_name}',
             'last_read_at': (participant.last_read_at.isoformat()
                              if participant.last_read_at else None)}
            for user, participant in rows]
