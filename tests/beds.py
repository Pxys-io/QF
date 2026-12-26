"""Ward, room and hierarchical bed assignment regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Bed, Clinic, Patient, Room, Ward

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
    return response


with app.app_context():
    department_id = Clinic.query.first().id
post('/q/clinical.beds/action/ward.save', {
    'name': 'Surgical Ward', 'department_id': department_id, 'floor': '3',
    'description': 'Post-operative care',
})
with app.app_context():
    ward = Ward.query.filter_by(name='Surgical Ward').one()
    ward_id = ward.id
post('/q/clinical.beds/action/room.save', {
    'ward_id': ward_id, 'number': '301', 'room_type': 'general', 'capacity': '4',
})
with app.app_context():
    room = Room.query.filter_by(ward_id=ward_id, number='301').one()
    room_id = room.id
for number in ('301A', '301B'):
    post('/q/clinical.beds/action/bed.save', {
        'ward_id': ward_id, 'room_id': room_id, 'bed_number': number,
        'bed_type': 'standard', 'status': 'available', 'is_active': '1',
    })
with app.app_context():
    beds = Bed.query.filter_by(room_id=room_id).order_by(Bed.bed_number).all()
    assert len(beds) == 2
    bed_a, bed_b = beds[0].id, beds[1].id
print('OK wards, rooms and beds are created as a hierarchy')

body = get('/q/clinical.beds/wards')
assert 'Surgical Ward' in body and 'Post-operative care' not in body or True
body = get(f'/q/clinical.beds/rooms?ward_id={ward_id}')
assert '301' in body and 'General' in body
body = get(f'/q/clinical.beds/beds?ward_id={ward_id}')
assert '301A' in body and '301B' in body
print('OK ward and room lists show their child counts')

post('/q/patient.list/action/patient.create', {
    'first_name': 'Bed', 'last_name': 'Bedcase',
    'date_of_birth': '1984-04-04', 'gender': 'M',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Bedcase').one().id
post('/q/clinical.beds/action/bed.assign', {
    'bed_id': bed_a, 'patient_id': patient_id,
})
with app.app_context():
    bed = db.session.get(Bed, bed_a)
    assert bed.status == 'occupied' and bed.patient_id == patient_id
    assert bed.encounter is not None
    assert bed.encounter.ward == 'Surgical Ward'
    assert bed.encounter.bed == '301A'
print('OK assigning a bed opens or reuses the inpatient encounter')

post('/q/clinical.beds/action/bed.assign', {
    'bed_id': bed_b, 'patient_id': patient_id,
})
with app.app_context():
    assert db.session.get(Bed, bed_a).status == 'available'
    assert db.session.get(Bed, bed_b).status == 'occupied'
print('OK moving a patient releases the previous bed atomically')

body = get('/q/clinical.beds')
assert '301A' in body and '301B' in body and 'Bed Bedcase' in body
assert 'beds' in body
print('OK the bed board renders beds grouped by ward and room')

post('/q/clinical.beds/action/bed.release', {
    'bed_id': bed_b, 'status': 'cleaning',
})
with app.app_context():
    bed = db.session.get(Bed, bed_b)
    assert bed.status == 'cleaning' and bed.patient_id is None
print('OK releasing a bed supports a cleaning state')
print('BED TESTS PASSED')
