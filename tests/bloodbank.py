"""Blood bank inventory: unit, crossmatch, issue and return."""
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
BloodRequest = get_model('BloodRequest')
BloodUnit = get_model('BloodUnits')
Crossmatch = get_model('BloodCrossmatches')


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
    'first_name': 'Blood', 'last_name': 'Zzblood',
    'date_of_birth': '1980-10-10', 'gender': 'F',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Zzblood').one()
    request = BloodRequest(patient_id=patient.id, blood_type='O+',
                           product='packed cells', units=1,
                           urgency='urgent', status='requested',
                           availability='unknown')
    db.session.add(request)
    db.session.commit()
    request_id = request.id
print('OK blood request prepared')

get('/q/clinical.bloodbank_inventory')
get('/q/clinical.bloodbank_inventory/requests')
get('/q/clinical.bloodbank_inventory/crossmatches')
print('OK inventory, request and crossmatch lists render')

post('/q/clinical.bloodbank_inventory/action/blood.unit.save', {
    'donation_number': 'bb-0001', 'blood_type': 'O+',
    'component': 'packed_cells', 'volume_ml': '450',
    'collected_on': '2026-12-01', 'expires_on': '2027-01-20',
    'location': 'Fridge 1', 'donor_reference': 'D-9001',
})
with app.app_context():
    unit = BloodUnit.query.filter_by(donation_number='BB-0001').one()
    assert unit.status == 'available' and unit.blood_type == 'O+'
    unit_id = unit.id
print('OK unit added and donation number normalised')

post('/q/clinical.bloodbank_inventory/action/blood.crossmatch.record', {
    'request_id': request_id, 'blood_unit_id': unit_id,
    'compatibility': 'compatible', 'notes': 'Immediate spin compatible',
})
with app.app_context():
    match = Crossmatch.query.filter_by(blood_request_id=request_id).one()
    assert match.status == 'crossmatched' and match.compatibility == 'compatible'
    match_id = match.id
print('OK crossmatch recorded against the request')

post('/q/clinical.bloodbank_inventory/action/blood.crossmatch.issue', {
    'crossmatch_id': match_id,
})
with app.app_context():
    match = db.session.get(Crossmatch, match_id)
    unit = db.session.get(BloodUnit, unit_id)
    request = db.session.get(BloodRequest, request_id)
    assert match.status == 'issued' and match.issued_at is not None
    assert unit.status == 'issued'
    assert request.status == 'issued'
print('OK issue updates crossmatch, unit and request together')

post('/q/clinical.bloodbank_inventory/action/blood.crossmatch.return', {
    'crossmatch_id': match_id,
})
with app.app_context():
    match = db.session.get(Crossmatch, match_id)
    unit = db.session.get(BloodUnit, unit_id)
    assert match.status == 'returned' and match.returned_at is not None
    assert unit.status == 'available'
print('OK return puts the unit back into inventory')

before = None
with app.app_context():
    before = BloodUnit.query.count()
post('/q/clinical.bloodbank_inventory/action/blood.unit.save', {
    'donation_number': 'BB-BAD', 'blood_type': 'O+', 'volume_ml': '50',
})
with app.app_context():
    assert BloodUnit.query.count() == before
assert qf_bend.check_law('blood_unit_ok', [('u32', 450), ('u32', 0)])
assert not qf_bend.check_law('blood_unit_ok', [('u32', 50), ('u32', 0)])
assert not qf_bend.check_law('blood_unit_ok', [('u32', 450), ('u32', 8)])
assert not qf_bend.check_law('crossmatch_ok', [('u32', 0), ('u32', unit_id)])
print('OK Bend blood laws refuse bad volume, group and request')

body = get('/q/clinical.bloodbank_inventory/inventory?status=all')
assert 'BB-0001' in body
print('BLOOD BANK TEST PASSED')
