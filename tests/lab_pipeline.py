"""Laboratory specimen pipeline and critical-value call-back."""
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
Specimen = get_model('LabSpecimens')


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
    'first_name': 'Laboratory', 'last_name': 'Zzlab',
    'date_of_birth': '1975-06-06', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Zzlab').one().id

get('/q/clinical.lab_pipeline')
get('/q/clinical.lab_pipeline/critical')
print('OK lab pipeline and critical-value lists render')

post('/q/clinical.lab_pipeline/action/lab.specimen.create', {
    'patient_id': patient_id, 'barcode': 'lab-0001', 'specimen_type': 'blood',
    'priority': 'stat', 'critical_flag': '1', 'notes': 'ED sample',
})
with app.app_context():
    specimen = Specimen.query.filter_by(barcode='LAB-0001').one()
    assert specimen.status == 'collected' and specimen.collected_at is not None
    assert specimen.priority == 'stat' and specimen.critical_flag is True
    specimen_id = specimen.id
print('OK specimen registered from one form, barcode normalised')

post('/q/clinical.lab_pipeline/action/lab.specimen.receive', {'specimen_id': specimen_id})
post('/q/clinical.lab_pipeline/action/lab.specimen.result', {'specimen_id': specimen_id})
post('/q/clinical.lab_pipeline/action/lab.specimen.verify', {'specimen_id': specimen_id})
with app.app_context():
    specimen = db.session.get(Specimen, specimen_id)
    assert specimen.status == 'verified'
    assert specimen.received_at and specimen.resulted_at and specimen.verified_at
print('OK specimen moves collected → received → resulted → verified')

post('/q/clinical.lab_pipeline/action/lab.critical.ack', {'specimen_id': specimen_id})
with app.app_context():
    specimen = db.session.get(Specimen, specimen_id)
    assert specimen.critical_noted_at is not None
print('OK critical value call-back is acknowledged')

# A short barcode is refused by the Bend law before insert.
before = None
with app.app_context():
    before = Specimen.query.count()
post('/q/clinical.lab_pipeline/action/lab.specimen.create', {
    'patient_id': patient_id, 'barcode': 'AB', 'specimen_type': 'blood',
})
with app.app_context():
    assert Specimen.query.count() == before
assert qf_bend.check_law('specimen_ok', [('u32', 8), ('u32', 0)])
assert not qf_bend.check_law('specimen_ok', [('u32', 3), ('u32', 0)])
assert not qf_bend.check_law('specimen_ok', [('u32', 8), ('u32', 6)])
print('OK Bend specimen law refuses a short barcode and bad type')

# Rejected specimen keeps its reason.
post('/q/clinical.lab_pipeline/action/lab.specimen.create', {
    'patient_id': patient_id, 'barcode': 'LAB-0002', 'specimen_type': 'urine',
})
with app.app_context():
    second = Specimen.query.filter_by(barcode='LAB-0002').one().id
post('/q/clinical.lab_pipeline/action/lab.specimen.reject', {
    'specimen_id': second, 'rejection_reason': 'Insufficient volume',
})
with app.app_context():
    second_row = db.session.get(Specimen, second)
    assert second_row.status == 'rejected'
    assert second_row.rejection_reason == 'Insufficient volume'
print('OK rejection records the reason')

body = get('/q/clinical.lab_pipeline/pipeline?status=all')
assert 'LAB-0001' in body and 'LAB-0002' in body
print('LAB PIPELINE TEST PASSED')
