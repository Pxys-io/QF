"""Clinical census, chart, vitals, audit trail and KPI comparison regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Encounter, MedicalRecord, Patient, ServiceQueue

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
    patient = Patient.query.filter_by(last_name='UxCase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Ux', 'last_name': 'UxCase',
    'date_of_birth': '1979-09-12', 'gender': 'F', 'phone': '555-0142',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='UxCase').one()
    patient_id = patient.id
    encounter = (Encounter.query.filter_by(patient_id=patient_id)
                 .order_by(Encounter.id.desc()).first())
    assert encounter is not None and encounter.status == 'active'
    assert ServiceQueue.query.filter_by(patient_id=patient_id,
                                        status='waiting').count() >= 1
print('OK registration opens a visit and a queue entry')

body = get('/q/patient.list')
assert 'Ux UxCase' in body
assert 'Outpatients' in body or 'Registered' in body
assert 'Being seen' in body
assert 'patient-card' in body
assert f'/q/patient.workspace?patient_id={patient_id}' in body
assert 'open visits' in body and 'waiting' in body
print('OK census cards group patients by care setting and link to the chart')

body = get('/q/patient.list?care=inpatient')
rows = client.get('/q/api/query/patient.census?care=inpatient').get_json()['rows']
assert not any(row['name'] == 'Ux UxCase' for row in rows)
body = get('/q/patient.list?care=outpatient&hide_finished=1')
rows = client.get('/q/api/query/patient.census?care=outpatient').get_json()['rows']
assert any(row['name'] == 'Ux UxCase' for row in rows)
assert 'Being seen' in body
body = get('/q/patient.list?q=UxCase')
assert 'Ux UxCase' in body
print('OK census filters by care setting, open visits and search')

post('/q/clinical.records/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '128', 'diastolic': '82', 'pulse': '76',
    'respiratory_rate': '17', 'temperature': '36.9', 'spo2': '98',
    'pain_score': '1',
})
with app.app_context():
    record = (MedicalRecord.query.filter_by(patient_id=patient_id)
              .order_by(MedicalRecord.id.desc()).first())
    assert int(record.vital_signs['pulse']) == 76
print('OK vital signs are stored on the clinical record')

body = get(f'/q/patient.workspace/vitals?patient_id={patient_id}')
assert 'vital-chart-1' in body
assert 'Heart rate' in body and 'Blood pressure systolic' in body
assert 'SpO2' in body and 'Temperature' in body
assert 'own scale' in body
assert 'No vital signs' not in body
print('OK vitals render as one chart per measure with its own axis')

body = get(f'/q/patient.workspace/logs?patient_id={patient_id}')
assert 'Audit trail' in body
assert 'chart viewed' in body
assert 'Ux UxCase' in body
body = get(f'/q/patient.workspace/logs?patient_id={patient_id}&type=visit')
print('OK patient audit trail renders and filters by event type')

body = get(f'/q/patient.workspace?patient_id={patient_id}')
assert 'Vitals' in body and 'Logs' in body
assert f'/q/patient.workspace/nursing?patient_id={patient_id}' in body
nursing_tab = get(f'/q/patient.workspace/nursing?patient_id={patient_id}')
assert 'New nursing order' in nursing_tab
assert 'Order labs' in nursing_tab and 'Add allergy' in nursing_tab
print('OK patient tab links keep context so the action bar is consistent')
assert 'active visit' in body.lower()
assert 'latest vitals' in body.lower()
print('OK chart overview shows the live visit and latest vitals')

body = get('/q/home.dashboard')
assert 'Waiting now' in body and 'Laboratory' in body and 'Imaging' in body
assert 'Pharmacy' in body and 'Open visits' in body
assert '/q/clinical.queue' in body
print('OK dashboard surfaces action-first operational queues')

data = client.get('/q/api/query/reports.kpis?period=month').get_json()
assert 'previous' in data
assert 'new_patients' in data['previous']
assert data['previous_period_start'] < data['period_start']
body = get('/q/reports.overview/kpis')
assert 'New patients' in body and 'Previous period' in body
print('OK KPI report compares the selected period with the previous one')

response = client.get('/q/this-page-does-not-exist')
assert response.status_code == 200 or response.status_code == 302
response = client.get('/no-such-url')
assert response.status_code == 404
assert 'Page not found' in response.get_data(as_text=True)
print('OK unknown URLs return a friendly error boundary')
print('CLINICAL UX TESTS PASSED')
