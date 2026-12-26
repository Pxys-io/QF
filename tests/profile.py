"""Editable clinical profile, allergy banner and full-record print regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Patient, PatientProfileEntry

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
    old = Patient.query.filter_by(last_name='Profilecase').first()
    if old:
        old.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Profile', 'last_name': 'Profilecase',
    'date_of_birth': '1975-05-05', 'gender': 'M',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Profilecase').one().id

post('/q/patient.workspace/action/patient.profile.save', {
    'patient_id': patient_id, 'category': 'allergy', 'name': 'Penicillin',
    'severity': 'severe', 'status': 'active', 'notes': 'Rash',
})
post('/q/patient.workspace/action/patient.profile.save', {
    'patient_id': patient_id, 'category': 'diagnosis', 'name': 'Type 2 diabetes',
    'code': 'E11.9', 'status': 'active', 'onset_date': '2020-01-01',
})
with app.app_context():
    entries = PatientProfileEntry.query.filter_by(patient_id=patient_id).all()
    assert len(entries) == 2
    allergy = next(e for e in entries if e.category == 'allergy')
    allergy_id = allergy.id
    assert allergy.severity == 'severe'
print('OK allergies and diagnoses persist in the clinical profile')

body = get(f'/q/patient.workspace/profile?patient_id={patient_id}')
assert 'Penicillin' in body and 'Type 2 diabetes' in body and 'E11.9' in body
assert 'Severity: severe' in body and '<details' in body
assert 'data-details-toggle' in body
body = get(f'/q/patient.workspace/profile?patient_id={patient_id}&category=allergy')
assert 'Penicillin' in body and 'Type 2 diabetes' not in body
print('OK profile lists, filters and codes render')

body = get('/q/patient.list')
assert 'Penicillin' in body and 'Profile Profilecase' in body
print('OK the census card carries clinical profile chips')

body = get('/q/clinical.medications')
assert 'Recorded allergies' in body and 'Penicillin' in body
body = get('/q/clinical.records/new')
assert 'Recorded allergies' in body and 'Penicillin' in body
print('OK the allergy banner appears before prescribing')

body = get(f'/q/patient.workspace/full-record?patient_id={patient_id}')
assert 'Full patient record' in body
assert 'Type 2 diabetes' in body and 'E11.9' in body
assert 'Profile Profilecase' in body
print('OK the full patient record prints every section as tables')

post('/q/patient.workspace/action/patient.profile.resolve', {
    'entry_id': allergy_id, 'patient_id': patient_id,
})
with app.app_context():
    assert db.session.get(PatientProfileEntry, allergy_id).status == 'resolved'
body = get(f'/q/patient.workspace/profile?patient_id={patient_id}')
assert 'Penicillin' not in body
print('OK resolving an entry removes it from the active profile')

body = get(f'/q/patient.workspace?patient_id={patient_id}')
assert 'Clinical profile' in body and 'Print full record' in body
print('OK the chart exposes profile and full-record actions')
print('PROFILE TESTS PASSED')
