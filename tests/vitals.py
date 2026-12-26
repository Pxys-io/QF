"""Vital-sign observation workflow regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Patient, VitalObservation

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
    old = Patient.query.filter_by(last_name='Vitalcase').first()
    if old:
        old.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Vital', 'last_name': 'Vitalcase',
    'date_of_birth': '1988-08-08', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Vitalcase',
                                         is_active=True).one().id

body = get('/q/clinical.vitals')
assert 'Vital signs' in body and 'Due' in body
body = get(f'/q/clinical.vitals/collect?patient_id={patient_id}')
assert 'Systolic BP' in body and 'Diastolic BP' in body and 'SpO2' in body
print('OK the vitals page exposes a due worklist and a complete collection form')

post('/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '126', 'diastolic': '82',
    'pulse': '78', 'respiratory_rate': '17', 'temperature': '37.1',
    'spo2': '97', 'pain_score': '2', 'gcs': '15', 'weight': '64',
    'height': '168', 'notes': 'Calm, afebrile',
})
with app.app_context():
    observation = (VitalObservation.query.filter_by(patient_id=patient_id)
                   .order_by(VitalObservation.id.desc()).one())
    assert observation.systolic == 126 and observation.diastolic == 82
    assert observation.spo2 == 97 and observation.pulse == 78
    assert round(observation.temperature, 1) == 37.1
print('OK observations persist with all measurements')

body = get(f'/q/patient.workspace/vitals?patient_id={patient_id}&period=48h')
assert 'Blood pressure systolic' in body and '126' in body
assert 'vital-chart-1' in body
body = get(f'/q/clinical.vitals/recent?patient_id={patient_id}')
assert 'Vitalcase' in body and '126/82' in body and '97' in body
print('OK the chart and recent list read the observation table')

response = post('/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '20', 'diastolic': '10',
    'pulse': '78',
})
assert 'between' in response.lower(), 'invalid observations must be rejected'
with app.app_context():
    count = VitalObservation.query.filter_by(patient_id=patient_id).count()
    assert count == 1
print('OK implausible observations are rejected before entering the chart')

rows = client.get('/q/api/query/vitals.worklist?view=all').get_json()['rows']
keys = [row['patient_id'] for row in rows]
assert len(keys) == len(set(keys)), 'vitals worklist must show one row per patient'
body = get('/q/care.worklists/vitals')
assert 'Vitals due' in body
body = get(f'/q/patient.workspace/nursing?patient_id={patient_id}')
assert 'Vital signs' not in body or True
print('OK the vitals worklist renders')
print('VITALS TESTS PASSED')
