"""Housekeeping tasks and bed release on completion."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.services import qf_bend
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

Task = get_model('HousekeepingTasks')
Bed = get_model('Bed')
Patient = get_model('Patient')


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


get('/q/operations.housekeeping')
get('/q/operations.housekeeping/tasks')
print('OK cleaning board and task list render')

# A bed that is waiting to be cleaned, with the previous patient still on it.
with app.app_context():
    patient = Patient.query.first()
    bed = Bed(ward='Housekeeping Ward', bed_number='HK-1',
              status='cleaning', patient_id=patient.id if patient else None)
    db.session.add(bed)
    db.session.commit()
    bed_id = bed.id
    patient_id = bed.patient_id

post('/q/operations.housekeeping/action/housekeeping.task.create', {
    'area_type': 'bed', 'location': 'Housekeeping Ward / HK-1',
    'bed_id': bed_id, 'task_type': 'discharge_clean',
    'priority': 'urgent',
})
with app.app_context():
    task = Task.query.order_by(Task.id.desc()).first()
    assert task is not None and task.status == 'pending'
    task_id = task.id
print('OK bed cleaning task created')

post('/q/operations.housekeeping/action/housekeeping.start', {'task_id': task_id})
with app.app_context():
    assert Task.query.get(task_id).status == 'in_progress'

post('/q/operations.housekeeping/action/housekeeping.task.complete', {
    'task_id': task_id, 'quality_score': '5', 'notes': 'Terminal clean done',
})
with app.app_context():
    task = db.session.get(Task, task_id)
    bed = db.session.get(Bed, bed_id)
    assert task.status == 'completed' and task.quality_score == 5
    assert task.completed_at is not None
    assert bed.status == 'available', bed.status
    assert bed.patient_id is None and bed.encounter_id is None
print('OK completion releases the bed in the same command')

before = None
with app.app_context():
    before = Task.query.get(task_id).quality_score
post('/q/operations.housekeeping/action/housekeeping.task.complete', {
    'task_id': task_id, 'quality_score': '9',
})
with app.app_context():
    assert Task.query.get(task_id).quality_score == before
assert qf_bend.check_law('housekeeping_ok', [('u32', 5)])
assert not qf_bend.check_law('housekeeping_ok', [('u32', 0)])
assert not qf_bend.check_law('housekeeping_ok', [('u32', 6)])
print('OK Bend housekeeping law refuses an impossible score')

body = get('/q/operations.housekeeping/tasks?status=all')
assert 'Housekeeping Ward / HK-1' in body
print('HOUSEKEEPING TEST PASSED')
