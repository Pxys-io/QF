"""Nursing order and task-log regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import NursingOrder, Patient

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
    old = Patient.query.filter_by(last_name='Nursecase').first()
    if old:
        old.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Nurse', 'last_name': 'Nursecase',
    'date_of_birth': '1981-01-01', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Nursecase',
                                        is_active=True).one().id

post('/q/patient.workspace/action/nursing.order.create', {
    'patient_id': patient_id, 'title': 'Vital signs', 'frequency': '4x daily',
    'start_date': '2026-11-28', 'instructions': 'Record the full set',
})
with app.app_context():
    order = NursingOrder.query.filter_by(patient_id=patient_id).one()
    order_id = order.id
    assert order.status == 'active' and order.encounter_id is not None
print('OK nursing orders attach to the encounter and start active')

body = get(f'/q/patient.workspace/nursing?patient_id={patient_id}')
assert 'Vital signs' in body and '4x daily' in body and 'Performed' in body
body = get('/q/care.worklists/nursing')
assert 'Vital signs' in body and 'Last performed' in body
print('OK the chart and worklist expose nursing orders')

post('/q/patient.workspace/action/nursing.order.log', {
    'order_id': order_id, 'outcome': 'performed', 'notes': 'Completed',
})
post('/q/patient.workspace/action/nursing.order.log', {
    'order_id': order_id, 'outcome': 'not_performed', 'notes': 'Patient asleep',
})
with app.app_context():
    order = db.session.get(NursingOrder, order_id)
    actions = [log.action for log in order.logs]
    assert actions == ['performed', 'not_performed']
    assert order.logs[-1].notes == 'Patient asleep'
body = get(f'/q/patient.workspace/nursing?patient_id={patient_id}')
assert 'performed' in body.lower() and 'not performed' in body.lower()
assert 'Patient asleep' in body
assert 'data-details-toggle' in body
assert 'name="outcome" value="not_performed"' in body
log_form = get(f'/q/patient.workspace/nursing-log?order_id={order_id}&patient_id={patient_id}')
assert 'name="title"' not in log_form, 'logging must not allow editing the order'
assert 'name="frequency"' not in log_form
print('OK history is expandable and the log form only records the outcome')
print('OK performed and not-performed events are logged with notes')

post('/q/patient.workspace/action/nursing.order.log', {
    'order_id': order_id, 'outcome': 'performed',
})
post('/q/patient.workspace/action/nursing.order.stop', {
    'order_id': order_id, 'notes': 'Course complete',
})
with app.app_context():
    order = db.session.get(NursingOrder, order_id)
    assert order.status == 'stopped'
    assert order.logs[-1].action == 'stopped'
body = get(f'/q/patient.workspace/nursing?patient_id={patient_id}&status=all')
assert 'Stopped' in body
print('OK stopping an order keeps its full log')
print('NURSING TESTS PASSED')
