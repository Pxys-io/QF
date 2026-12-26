"""Critical care: unit, admission, observations and discharge."""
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

Unit = get_model('CareUnits')
Episode = get_model('CareEpisodes')
Observation = get_model('CareObservations')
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


get('/q/clinical.criticalcare')
get('/q/clinical.criticalcare/episodes')
print('OK critical care board and episode list render')

post('/q/clinical.criticalcare/action/care.unit.save', {
    'code': 'ICU-1', 'name': 'Main ICU', 'unit_type': 'icu',
    'location': 'Floor 2', 'capacity': '8', 'is_active': '1',
})
post('/q/patient.list/action/patient.create', {
    'first_name': 'Critical', 'last_name': 'Zzcritical',
    'date_of_birth': '1959-01-01', 'gender': 'M',
})
with app.app_context():
    unit = Unit.query.filter_by(code='ICU-1').one()
    unit_id = unit.id
    patient = Patient.query.filter_by(last_name='Zzcritical').one()
    patient_id = patient.id
    bed = Bed(ward='ICU', bed_number='ICU-1-A', status='available')
    db.session.add(bed)
    db.session.commit()
    bed_id = bed.id
print('OK unit saved and bed prepared')

post('/q/clinical.criticalcare/action/care.admit', {
    'patient_id': patient_id, 'unit_id': unit_id, 'bed_id': bed_id,
    'diagnosis': 'Septic shock', 'ventilator': '1', 'isolation': '0',
})
with app.app_context():
    episode = Episode.query.order_by(Episode.id.desc()).first()
    assert episode is not None and episode.status == 'admitted'
    assert episode.ventilator is True and episode.isolation is False
    episode_id = episode.id
    bed = db.session.get(Bed, bed_id)
    assert bed.status == 'occupied' and bed.patient_id == patient_id
print('OK one admit form opens the episode and occupies the bed')

before = None
with app.app_context():
    before = Episode.query.count()
post('/q/clinical.criticalcare/action/care.admit', {
    'patient_id': 0, 'unit_id': unit_id,
})
with app.app_context():
    assert Episode.query.count() == before
assert qf_bend.check_law('care_admit_ok', [('u32', patient_id), ('u32', unit_id)])
assert not qf_bend.check_law('care_admit_ok', [('u32', 0), ('u32', unit_id)])
print('OK Bend care law refuses a missing patient')

post('/q/clinical.criticalcare/action/care.observation.record', {
    'episode_id': episode_id, 'gcs': '12', 'mean_arterial_pressure': '65',
    'spo2': '96', 'temperature_c': '37.2', 'urine_ml': '40',
    'vent_mode': 'simv', 'fio2': '40', 'peep': '6',
    'infusion': 'Noradrenaline', 'infusion_rate': '4.5',
})
with app.app_context():
    rows = Observation.query.filter_by(episode_id=episode_id).all()
    assert len(rows) == 1, len(rows)
    assert rows[0].spo2 == 96 and rows[0].vent_mode == 'simv'
before = None
with app.app_context():
    before = Observation.query.count()
post('/q/clinical.criticalcare/action/care.observation.record', {
    'episode_id': episode_id, 'spo2': '150', 'mean_arterial_pressure': '65',
})
with app.app_context():
    assert Observation.query.count() == before
assert qf_bend.check_law('observation_ok', [('u32', 96), ('u32', 65), ('u32', 372)])
assert not qf_bend.check_law('observation_ok', [('u32', 150), ('u32', 65), ('u32', 372)])
print('OK observation recorded and impossible values refused')

body = get(f'/q/clinical.criticalcare/episode?episode_id={episode_id}')
assert 'Septic shock' in body and 'Noradrenaline' in body
print('OK episode page shows the observation trend')

post('/q/clinical.criticalcare/action/care.discharge', {'episode_id': episode_id})
with app.app_context():
    episode = db.session.get(Episode, episode_id)
    bed = db.session.get(Bed, bed_id)
    assert episode.status == 'discharged' and episode.discharged_at is not None
    assert bed.status == 'available' and bed.patient_id is None
print('OK discharge closes the episode and releases the bed')

print('CRITICAL CARE TEST PASSED')
