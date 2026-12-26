"""Encounter chat regressions: automatic room, messages, chart tab and start."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import ChatMessage, ChatRoom, Patient

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


with app.app_context():
    old = Patient.query.filter_by(last_name='Chatcase').first()
    if old:
        old.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Chat', 'last_name': 'Chatcase',
    'date_of_birth': '1991-07-07', 'gender': 'F',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Chatcase').one()
    patient_id = patient.id
    room = ChatRoom.query.filter_by(patient_id=patient_id).one()
    room_id = room.id
    assert room.patient_id == patient_id
    assert room.encounter_id is not None
    assert any(message.message_type == 'system' for message in room.messages)
print('OK registration opens an encounter chat room with a system message')

body = get('/q/care.chat')
assert 'Chat Chatcase' in body and 'Members' in body
body = get(f'/q/care.chat/room?room_id={room_id}')
assert 'Room created' in body and 'Type your message' in body
print('OK room list and conversation render')

post('/q/care.chat/action/chat.message.send', {
    'room_id': room_id, 'body': 'Please review the latest vitals.',
})
with app.app_context():
    room = db.session.get(ChatRoom, room_id)
    text = [message for message in room.messages
            if message.message_type == 'text']
    assert len(text) == 1
    assert text[0].body == 'Please review the latest vitals.'
    assert text[0].user_id is not None
    assert room.last_message_at is not None
print('OK messages persist with their author and move the room to the top')

body = get(f'/q/patient.workspace/chat?patient_id={patient_id}')
assert 'Please review the latest vitals.' in body
assert 'Send' in body
print('OK the patient chart exposes the same transcript')

post('/q/patient.workspace/action/chat.message.send', {
    'room_id': room_id, 'body': 'Noted, results are pending.',
})
with app.app_context():
    room = db.session.get(ChatRoom, room_id)
    assert len([m for m in room.messages if m.message_type == 'text']) == 2
print('OK posting from the chart appends to the same room')

# A visit with no room can start one from the chart.
with app.app_context():
    room = ChatRoom.query.filter_by(patient_id=patient_id).one()
    db.session.delete(room)
    db.session.commit()
body = get(f'/q/patient.workspace/chat?patient_id={patient_id}')
assert 'Start chat' in body
post('/q/patient.workspace/action/patient.chat.start', {'patient_id': patient_id})
with app.app_context():
    room = ChatRoom.query.filter_by(patient_id=patient_id).one()
    assert room.encounter_id is not None
print('OK a missing room can be started from the chart')

print('CHAT TESTS PASSED')
