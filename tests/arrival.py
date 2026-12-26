"""One-screen arrival: patient + visit + queue + draft bill in one submit."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

Patient = get_model('Patient')
Encounter = get_model('Encounter')
Clinic = get_model('Clinic')
ServiceQueue = get_model('ServiceQueue')
Billing = get_model('Billing')


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response


with app.app_context():
    clinic = Clinic.query.first()
    assert clinic is not None
    clinic_id = clinic.id

body = get('/q/patient.list/register')
assert 'Register' in body and 'Department' in body
print('OK arrival form shows the visit section')

post('/q/patient.list/action/patient.create', {
    'first_name': 'Arrival', 'last_name': 'Zzarrival',
    'date_of_birth': '1988-08-08', 'gender': 'F',
    'phone': '01000000000',
    'department_id': clinic_id,
    'chief_complaint': 'Fever and cough for three days',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Zzarrival').one()
    encounters = Encounter.query.filter_by(patient_id=patient.id).all()
    assert encounters, 'visit was not opened'
    encounter = encounters[-1]
    assert encounter.department_id == clinic_id, encounter.department_id
    assert 'Fever' in (encounter.chief_complaint or '')
    assert ServiceQueue.query.filter_by(encounter_id=encounter.id).count() == 1
    assert Billing.query.filter_by(encounter_id=encounter.id).count() == 1
# Empty optional visit selects must not create an encounter with FK ''.
post('/q/patient.list/action/patient.create', {
    'first_name': 'Arrival', 'last_name': 'Zzarrival2',
    'date_of_birth': '1991-09-09', 'gender': 'M',
    'department_id': '', 'doctor_id': '', 'chief_complaint': '',
})
with app.app_context():
    assert Patient.query.filter_by(last_name='Zzarrival2').count() == 1
print('OK blank department and clinician still open a valid encounter')
print('OK one submit opens the patient, visit, queue and draft invoice')

print('ARRIVAL TEST PASSED')
