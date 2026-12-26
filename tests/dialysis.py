"""Hemodialysis: machines, sessions, dry weight and completion."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.services import qf_bend
from hms.services.qf_models import get_model

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

Patient = get_model('Patient')
DialysisMachine = get_model('DialysisMachines')
DialysisSession = get_model('DialysisSessions')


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


post('/q/patient.list/action/patient.create', {
    'first_name': 'Dialysis', 'last_name': 'Zzdialysis',
    'date_of_birth': '1965-05-05', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.order_by(Patient.id.desc()).first().id

get('/q/clinical.dialysis')
get('/q/clinical.dialysis/sessions')
print('OK dialysis board and session list render')

# Machine upsert is idempotent by name.
post('/q/clinical.dialysis/action/dialysis.machine.save', {
    'name': 'HD-01', 'location': 'Dialysis unit', 'status': 'available',
})
post('/q/clinical.dialysis/action/dialysis.machine.save', {
    'name': 'HD-01', 'location': 'Dialysis unit A', 'status': 'available',
})
with app.app_context():
    machines = DialysisMachine.query.filter_by(name='HD-01').all()
    assert len(machines) == 1, len(machines)
    machine_id = machines[0].id
    assert machines[0].location == 'Dialysis unit A'
print('OK machine saved once and updated in place')

post('/q/clinical.dialysis/action/dialysis.session.create', {
    'patient_id': patient_id, 'machine_id': machine_id,
    'shift': 'morning', 'scheduled_date': '2026-12-05',
    'scheduled_time': '08:00', 'duration_minutes': '240',
    'access_type': 'avf', 'dry_weight_kg': '68.5',
    'pre_weight_kg': '70.2', 'dialyzer_reuse': '2',
})
with app.app_context():
    session = DialysisSession.query.order_by(DialysisSession.id.desc()).first()
    assert session is not None and session.status == 'scheduled'
    assert session.scheduled_start.strftime('%H:%M') == '08:00'
    session_id = session.id
print('OK session scheduled with dry weight and access type')

before = None
with app.app_context():
    before = DialysisSession.query.count()
post('/q/clinical.dialysis/action/dialysis.session.create', {
    'patient_id': patient_id, 'machine_id': machine_id,
    'scheduled_date': '2026-12-05', 'scheduled_time': '13:00',
    'duration_minutes': '10', 'dry_weight_kg': '68.5',
})
with app.app_context():
    assert DialysisSession.query.count() == before
assert qf_bend.check_law('dialysis_ok', [('u32', patient_id), ('u32', 240), ('u32', 685)])
assert not qf_bend.check_law('dialysis_ok', [('u32', patient_id), ('u32', 10), ('u32', 685)])
assert not qf_bend.check_law('dialysis_ok', [('u32', patient_id), ('u32', 240), ('u32', 5000)])
print('OK Bend dialysis law refuses short sessions and impossible dry weight')

post('/q/clinical.dialysis/action/dialysis.start', {'session_id': session_id})
with app.app_context():
    assert DialysisSession.query.get(session_id).status == 'in_progress'
post('/q/clinical.dialysis/action/dialysis.session.complete', {
    'session_id': session_id, 'post_weight_kg': '67.9', 'notes': 'Tolerated well',
})
with app.app_context():
    session = DialysisSession.query.get(session_id)
    assert session.status == 'completed'
    assert float(session.post_weight_kg) == 67.9
print('OK session started and completed with post weight')

body = get(f'/q/clinical.dialysis/session?session_id={session_id}')
assert 'Dialysis' in body
body = get('/q/clinical.dialysis/machines')
assert 'HD-01' in body
print('OK session page and machine list show the unit state')

print('DIALYSIS TEST PASSED')
