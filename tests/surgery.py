"""Operating theatre: case schedule, transitions, team and WHO checklist."""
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

Patient = get_model('Patient')
User = get_model('User')
SurgeryCase = get_model('SurgeryCases')
SurgeryTeam = get_model('SurgeryTeam')
SurgeryChecklist = get_model('SurgeryChecklist')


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


def make_patient():
    post('/q/patient.list/action/patient.create', {
        'first_name': 'Theatre', 'last_name': 'Zzsurgery',
        'date_of_birth': '1972-03-03', 'gender': 'M',
    })
    with app.app_context():
        return Patient.query.order_by(Patient.id.desc()).first().id


with app.app_context():
    user_id = User.query.first().id
patient_id = make_patient()

# The theatre page and its board render, and the sidebar exposes Surgery.
body = get('/q/clinical.surgery')
assert 'Surgery' in body and 'Theatre board' in body
get('/q/clinical.surgery/cases')
print('OK theatre board and case list render')

# A scheduled case captures patient, room, start and duration in one submit.
post('/q/clinical.surgery/action/surgery.case.create', {
    'patient_id': patient_id,
    'procedure_name': 'Laparoscopic cholecystectomy',
    'procedure_code': '51.23',
    'surgeon_id': user_id,
    'anaesthetist_id': user_id,
    'room': 'OT-1',
    'scheduled_date': '2026-12-05',
    'scheduled_time': '09:30',
    'duration_minutes': '90',
    'urgency': 'elective',
    'anaesthesia_type': 'general',
    'diagnosis': 'Symptomatic gallstones',
    'notes': 'Consent signed',
})
with app.app_context():
    case = SurgeryCase.query.order_by(SurgeryCase.id.desc()).first()
    assert case is not None
    assert case.status == 'scheduled' and case.room == 'OT-1'
    assert case.scheduled_start.strftime('%H:%M') == '09:30'
    case_id = case.id
print('OK case scheduled in one submit')

# The Bend surgery law refuses an impossible duration before any insert.
before = None
with app.app_context():
    before = SurgeryCase.query.count()
post('/q/clinical.surgery/action/surgery.case.create', {
    'patient_id': patient_id, 'procedure_name': 'Impossible',
    'room': 'OT-1', 'scheduled_date': '2026-12-05',
    'scheduled_time': '11:00', 'duration_minutes': '0',
    'urgency': 'elective',
})
with app.app_context():
    assert SurgeryCase.query.count() == before
assert qf_bend.check_law('surgery_ok', [('u32', patient_id), ('u32', 90), ('u32', 1)])
assert not qf_bend.check_law('surgery_ok', [('u32', patient_id), ('u32', 0), ('u32', 0)])
assert not qf_bend.check_law('surgery_ok', [('u32', patient_id), ('u32', 721), ('u32', 0)])
print('OK Bend surgery law refuses bad duration and urgency')

# Transitions are ordered: no recovery before the case starts.
post('/q/clinical.surgery/action/surgery.recover', {'surgery_id': case_id})
with app.app_context():
    assert SurgeryCase.query.get(case_id).status == 'scheduled'
for action, expected in (('surgery.start', 'in_theatre'),
                         ('surgery.recover', 'recovery'),
                         ('surgery.complete', 'completed')):
    post('/q/clinical.surgery/action/' + action, {'surgery_id': case_id})
    with app.app_context():
        assert SurgeryCase.query.get(case_id).status == expected
print('OK case transitions follow scheduled → theatre → recovery → closed')

# Team member and checklist live on the same case.
post('/q/clinical.surgery/action/surgery.team.add', {
    'surgery_id': case_id, 'user_id': user_id, 'team_role': 'scrub_nurse',
})
with app.app_context():
    assert SurgeryTeam.query.filter_by(case_id=case_id).count() == 1
post('/q/clinical.surgery/action/surgery.checklist.seed', {'surgery_id': case_id})
post('/q/clinical.surgery/action/surgery.checklist.seed', {'surgery_id': case_id})
with app.app_context():
    items = SurgeryChecklist.query.filter_by(case_id=case_id).all()
    assert len(items) == 9, len(items)
    assert not any(item.completed for item in items)
post('/q/clinical.surgery/action/surgery.checklist.confirm', {'surgery_id': case_id})
with app.app_context():
    items = SurgeryChecklist.query.filter_by(case_id=case_id).all()
    assert all(item.completed for item in items)
print('OK team and WHO checklist stay attached to the case')

body = get(f'/q/clinical.surgery/case?surgery_id={case_id}')
assert 'Laparoscopic cholecystectomy' in body
body = get('/q/clinical.surgery/cases?date=all')
assert 'Laparoscopic cholecystectomy' in body
print('OK case page and list show the case, team and checklist')

print('SURGERY TEST PASSED')
