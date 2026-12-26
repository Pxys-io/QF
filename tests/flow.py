"""Patient flow regressions: move, transfer, discharge and duplicate merge."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Appointment, Bed, Billing, Encounter, MedicalRecord,
                        Patient, User)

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


post('/q/patient.list/action/patient.create', {
    'first_name': 'Flow', 'last_name': 'Flowcase',
    'date_of_birth': '1972-02-02', 'gender': 'M',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Flowcase').one()
    patient_id = patient.id
    doctor_id = User.query.first().id

post('/q/clinical.beds/action/bed.save', {
    'ward': 'Ward A', 'bed_number': 'A1', 'status': 'available'})
post('/q/clinical.beds/action/bed.save', {
    'ward': 'Ward B', 'bed_number': 'B1', 'status': 'available'})
with app.app_context():
    bed_a = Bed.query.filter_by(ward='Ward A', bed_number='A1').one()
    bed_b = Bed.query.filter_by(ward='Ward B', bed_number='B1').one()
    bed_a_id, bed_b_id = bed_a.id, bed_b.id

post('/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id, 'ward': 'Ward A',
    'bed': bed_a_id, 'reason': 'Observation',
})
with app.app_context():
    encounter = (Encounter.query.filter_by(patient_id=patient_id,
                                           encounter_type='inpatient')
                 .order_by(Encounter.id.desc()).one())
    encounter_id = encounter.id
    assert encounter.ward == 'Ward A' and encounter.bed == 'A1'
    assert db.session.get(Bed, bed_a_id).status == 'occupied'
body = get('/q/emergency.admissions')
assert 'Move' in body and 'Transfer' in body and 'Discharge' in body
print('OK admission occupies a bed and exposes move/transfer/discharge')

post('/q/emergency.admissions/action/encounter.move', {
    'encounter_id': encounter_id, 'ward': 'Ward B', 'bed': bed_b_id,
})
with app.app_context():
    encounter = db.session.get(Encounter, encounter_id)
    assert encounter.ward == 'Ward B' and encounter.bed == 'B1'
    assert db.session.get(Bed, bed_a_id).status == 'available'
    assert db.session.get(Bed, bed_b_id).status == 'occupied'
print('OK moving a patient releases the old bed and occupies the new one')

post('/q/emergency.admissions/action/encounter.transfer', {
    'encounter_id': encounter_id, 'ward': 'ICU', 'notes': 'Deteriorating',
})
with app.app_context():
    encounter = db.session.get(Encounter, encounter_id)
    assert encounter.ward == 'ICU' and encounter.bed is None
    assert db.session.get(Bed, bed_b_id).status == 'available'
print('OK transfer changes ward and releases the bed')

post('/q/emergency.admissions/action/encounter.discharge', {
    'encounter_id': encounter_id, 'disposition': 'discharged',
    'notes': 'Stable for home',
})
with app.app_context():
    encounter = db.session.get(Encounter, encounter_id)
    assert encounter.status == 'discharged'
    assert encounter.disposition == 'discharged'
    assert encounter.disposition_notes == 'Stable for home'
print('OK discharge closes the encounter with a disposition and notes')

# --- Duplicate merge -------------------------------------------------------
for first in ('MergeTarget', 'MergeDuplicate'):
    post('/q/patient.list/action/patient.create', {
        'first_name': first, 'last_name': 'Mergecase',
        'date_of_birth': '1985-05-05', 'gender': 'F',
    })
with app.app_context():
    target = Patient.query.filter_by(first_name='MergeTarget').one()
    duplicate = Patient.query.filter_by(first_name='MergeDuplicate').one()
    target_id, duplicate_id = target.id, duplicate.id
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': duplicate_id, 'chief_complaint': 'Duplicate visit',
})
post('/q/clinical.appointments/action/appointment.create', {
    'patient_id': duplicate_id, 'doctor_id': doctor_id,
    'appointment_date': '2026-12-02', 'appointment_time': '11:00',
    'duration_minutes': '30', 'appointment_type': 'consultation',
})
body = get(f'/q/patient.workspace/merge?patient_id={target_id}')
assert 'Duplicate patient' in body and 'never deleted' in body
body = post('/q/patient.workspace/action/patient.merge.preview', {
    'patient_id': target_id, 'duplicate_id': duplicate_id,
})
assert 'Medical records' in body and 'Merge records' in body
with app.app_context():
    assert MedicalRecord.query.filter_by(patient_id=duplicate_id).count() == 1
post('/q/patient.workspace/action/patient.merge', {
    'patient_id': target_id, 'duplicate_id': duplicate_id, 'confirm': 'merge',
})
with app.app_context():
    duplicate = db.session.get(Patient, duplicate_id)
    assert duplicate.is_active is False
    assert MedicalRecord.query.filter_by(patient_id=duplicate_id).count() == 0
    assert MedicalRecord.query.filter_by(patient_id=target_id).count() >= 1
    assert Encounter.query.filter_by(patient_id=target_id).count() >= 1
    assert Appointment.query.filter_by(patient_id=target_id).count() >= 1
    assert Billing.query.filter_by(patient_id=target_id,
                                   payment_status='draft').count() == 1
print('OK duplicate merge moves records, keeps one draft and deactivates source')
print('FLOW TESTS PASSED')
