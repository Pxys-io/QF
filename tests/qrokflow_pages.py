"""Qrokflow page, tab, subtab, form and action regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Patient, QrokflowPage

from datetime import date

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

with app.app_context():
    for key in ('home.dashboard', 'patient.workspace', 'patient.list'):
        assert QrokflowPage.query.filter_by(key=key, status='published').first() is not None, key
    patient = Patient.query.filter_by(patient_number='PT-QPAGE').first()
    if patient is None:
        patient = Patient(patient_number='PT-QPAGE', first_name='Page',
                          last_name='Patient', date_of_birth=date(1990, 1, 1),
                          gender='F')
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
print('OK dashboard and patient definitions are seeded')

for path in ('/dashboard', '/q/home.dashboard', '/q/home.dashboard/overview'):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Overview' in body and 'Activity' in body
    assert 'Patients' in body
print('OK dashboard page shell, tabs and metric view render')

response = client.get('/q/home.dashboard/activity/patients')
assert response.status_code == 200
body = response.get_data(as_text=True)
assert 'Recent patients' in body and 'Recent appointments' in body
assert 'First name' in body
response = client.get('/q/home.dashboard/activity/appointments')
assert response.status_code == 200
assert 'Appointment' in response.get_data(as_text=True)
print('OK subtab views render from the page definition')

for path in (f'/q/patient.workspace?patient_id={patient_id}',
             f'/q/patient.workspace/clinical?patient_id={patient_id}',
             f'/q/patient.workspace/clinical/labs?patient_id={patient_id}',
             f'/q/patient.workspace/appointments?patient_id={patient_id}',
             f'/q/patient.workspace/related?patient_id={patient_id}'):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Clinical' in body and 'Appointments' in body
print('OK patient workspace tabs and subtabs render from definitions')

response = client.get('/q/patient.list')
assert response.status_code == 200
body = response.get_data(as_text=True)
assert 'Directory' in body and 'Register patient' in body and 'Page Patient' in body
response = client.get('/q/patient.list?q=Page')
assert response.status_code == 200 and 'Page Patient' in response.get_data(as_text=True)
print('OK patient directory, search and pagination render')

response = client.get('/q/patient.list/register')
assert response.status_code == 200
body = response.get_data(as_text=True)
assert 'Basic information' in body and 'Emergency contact' in body
response = client.get(f'/q/patient.list/edit?patient_id={patient_id}')
assert response.status_code == 200
assert 'Save changes' in response.get_data(as_text=True)
print('OK patient create and edit forms render from field definitions')

# QF-native census summary and dashboard recents must keep their shape.
summary = client.get('/q/api/query/patient.census_summary').get_json()
for key in ('inpatients', 'outpatients', 'emergency', 'waiting', 'open_visits'):
    assert key in summary and isinstance(summary[key], int), key
recent = client.get('/q/api/query/dashboard.recent_patients').get_json()
assert isinstance(recent, list) and recent
assert {'id', 'first_name', 'last_name', 'patient_number', 'created_at'} <= set(recent[0])
assert [row['created_at'] for row in recent] == sorted(
    (row['created_at'] for row in recent), reverse=True)
recent_appointments = client.get('/q/api/query/dashboard.recent_appointments').get_json()
assert isinstance(recent_appointments, list)
for row in recent_appointments:
    assert {'id', 'appointment_date', 'status', 'patient_name'} <= set(row)
print('OK census summary and dashboard recents are native QF queries')

response = client.post('/q/patient.list/action/patient.create', data={
    'first_name': 'Created', 'last_name': 'ThroughQrokflow',
    'date_of_birth': '2001-02-03', 'gender': 'M',
    'phone': '555-0100', 'email': 'created@example.com',
    'address_street': '1 Qrokflow Way', 'address_city': 'Flowville',
}, follow_redirects=True)
assert response.status_code == 200
body = response.get_data(as_text=True)
assert 'Created ThroughQrokflow' in body and 'Set active patient' in body
with app.app_context():
    created = Patient.query.filter_by(last_name='ThroughQrokflow').first()
    assert created is not None and created.address['city'] == 'Flowville'
    created_id = created.id
edit_body = client.get(f'/q/patient.list/edit?patient_id={created_id}').get_data(as_text=True)
assert 'value="1 Qrokflow Way"' in edit_body and 'value="Flowville"' in edit_body
print('OK patient registration runs through the Qrokflow action contract')

response = client.post('/q/patient.list/action/patient.update', data={
    'patient_id': created_id, 'first_name': 'Updated', 'last_name': 'ThroughQrokflow',
    'date_of_birth': '2001-02-03', 'gender': 'M', 'phone': '555-0199',
}, follow_redirects=True)
assert response.status_code == 200
assert 'Updated ThroughQrokflow' in response.get_data(as_text=True)
print('OK patient edit runs through the Qrokflow action contract')

response = client.post('/q/patient.workspace/action/patient.deactivate', data={
    'patient_id': created_id}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    assert db.session.get(Patient, created_id).is_active is False
print('OK patient deactivation runs through the Qrokflow action contract')

response = client.get('/q/does.not.exist', follow_redirects=False)
assert response.status_code in (302, 303)
print('OK unknown Qrokflow page is rejected')

print('QROKFLOW PAGE TESTS PASSED')
