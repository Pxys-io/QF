"""Radiology catalogue, quota, template and report regressions (WF-17)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Patient, RadiologyExam, RadiologyOrder

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response.get_data(as_text=True)


exams = client.get('/q/api/query/radiology.exams').get_json()
assert exams and len(exams) >= 5
assert any(item['name'] == 'Chest X-ray PA' for item in exams)
assert any(item['report_template'] for item in exams)
print('OK radiology exam catalogue is seeded')

with app.app_context():
    patient = Patient.query.filter_by(last_name='Radcase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Rad', 'last_name': 'Radcase',
    'date_of_birth': '1991-02-03', 'gender': 'M',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Radcase').one().id

# Configure a one-slot examination to prove quota enforcement.
post('/q/clinical.radiology/action/radiology.exam.save', {
    'name': 'Quota CT', 'modality': 'CT', 'body_part': 'Chest',
    'quota_per_day': '1', 'report_template': 'Findings:\n- Lungs: \n\nImpression:\n',
    'prep_instructions': 'No preparation.', 'is_active': 'y',
})
with app.app_context():
    exam = RadiologyExam.query.filter_by(name='Quota CT').one()
    exam_id = exam.id
assert 'Quota CT' in get('/q/clinical.radiology/catalog')

post('/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': exam_id,
    'appointment_date': '2026-12-10', 'urgency': 'urgent',
})
with app.app_context():
    first = RadiologyOrder.query.filter_by(exam_id=exam_id).one()
    first_id = first.id
    assert first.modality == 'CT' and first.body_part == 'Chest'
    assert first.urgency == 'urgent'
print('OK examination drives modality and body part')

response = post('/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': exam_id,
    'appointment_date': '2026-12-10', 'urgency': 'routine',
})
assert 'Daily quota' in response.get_data(as_text=True)
with app.app_context():
    assert RadiologyOrder.query.filter_by(exam_id=exam_id).count() == 1
print('OK daily radiology quota is enforced')

body = get(f'/q/clinical.radiology/report?radiology_id={first_id}')
assert 'Findings:' in body and 'Lungs:' in body
post('/q/clinical.radiology/action/radiology.report', {
    'radiology_id': first_id, 'status': 'reported',
    'report': 'Findings:\n- Lungs: clear\n\nImpression: normal',
})
with app.app_context():
    order = db.session.get(RadiologyOrder, first_id)
    assert order.status == 'reported'
    assert 'Impression: normal' in (order.report or '')
print('OK report template prefills and the report is saved')

for path in ('/q/clinical.radiology', '/q/clinical.radiology/order',
             '/q/clinical.radiology/catalog', '/q/clinical.radiology/exam-new'):
    get(path)
print('OK radiology pages render')

print('RADIOLOGY TESTS PASSED')
