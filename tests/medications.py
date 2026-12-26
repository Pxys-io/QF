"""Prescription, pharmacy preparation, dispensing and administration regressions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Medication, MedicationAdministration, Patient, PharmacyDispense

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
    return response


with app.app_context():
    old = Patient.query.filter_by(last_name='Medcase').first()
    if old:
        old.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Med', 'last_name': 'Medcase',
    'date_of_birth': '1982-02-02', 'gender': 'M',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Medcase',
                                         is_active=True).one().id

post('/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id,
    'medication_name[]': ['Paracetamol', 'Ceftriaxone'],
    'medication_dosage[]': ['500 mg', '1 g'],
    'medication_route[]': ['oral', 'iv'],
    'medication_frequency[]': ['TID', 'BD'],
    'medication_duration[]': ['3 days', '5 days'],
    'medication_quantity[]': ['9', '10'],
    'medication_instructions[]': ['After food', 'Slow IV over 30 minutes'],
})
with app.app_context():
    lines = (PharmacyDispense.query.filter_by(patient_id=patient_id)
             .order_by(PharmacyDispense.id).all())
    assert len(lines) == 2
    paracetamol = lines[0]
    line_id = paracetamol.id
    assert paracetamol.route == 'oral'
    assert paracetamol.frequency == 'TID'
    assert paracetamol.instructions == 'After food'
print('OK prescriptions capture dose, route, frequency, duration and instructions')

body = get('/q/clinical.pharmacy')
assert 'Paracetamol' in body and 'oral' in body and 'Prepare' in body
receive = get('/q/clinical.pharmacy/receive')
assert 'OPD pharmacy' in receive and 'Ward pharmacy' in receive
prescribe = get('/q/clinical.medications')
assert '>Oral<' in prescribe and 'value="oral"' in prescribe
print('OK dispensary and route dropdowns come from catalogs')
body = get(f'/q/clinical.pharmacy/dispense?dispense_id={line_id}')
assert 'After food' in body and 'Route' in body
print('OK the pharmacy queue shows the full prescription and can prepare it')

post('/q/clinical.pharmacy/action/pharmacy.prepare', {'dispense_id': line_id})
with app.app_context():
    assert db.session.get(PharmacyDispense, line_id).status == 'prepared'
with app.app_context():
    medication_id = Medication.query.filter(
        Medication.name.ilike('Paracetamol')).one().id
post('/q/clinical.pharmacy/action/pharmacy.stock.receive', {
    'medication_id': medication_id, 'quantity': '50', 'batch': 'BATCH-1',
    'dispensary': 'Main pharmacy',
})
post('/q/clinical.pharmacy/action/pharmacy.dispense', {
    'dispense_id': line_id, 'quantity': '9',
})
with app.app_context():
    line = db.session.get(PharmacyDispense, line_id)
    assert line.status == 'dispensed' and line.quantity_dispensed == 9
print('OK preparation, stock and dispensing move the line through its lifecycle')

body = get(f'/q/patient.workspace/medications?patient_id={patient_id}')
for token in ('Paracetamol', '500 mg', 'oral', 'TID', '3 days',
              'After food', 'Dispensed'):
    assert token in body, token
body = get(f'/q/patient.workspace/medication-admin?dispense_id={line_id}&patient_id={patient_id}')
assert 'After food' in body and 'Record dose' in body
assert 'name="medication"' not in body, 'administration must not allow editing the order'
assert 'name="dose"' not in body
print('OK the chart shows every medication detail compactly')

post('/q/patient.workspace/action/medication.administer', {
    'dispense_id': line_id, 'status': 'given', 'notes': 'Taken with water',
})
with app.app_context():
    record = MedicationAdministration.query.filter_by(dispense_id=line_id).one()
    assert record.status == 'given' and record.dose == '500 mg'
print('OK a dose can be recorded as given')

response = post('/q/patient.workspace/action/medication.administer', {
    'dispense_id': line_id, 'status': 'not_given',
})
assert 'reason is required' in response.get_data(as_text=True).lower()
post('/q/patient.workspace/action/medication.administer', {
    'dispense_id': line_id, 'status': 'refused',
    'reason': 'Patient declined', 'notes': 'Discussed with patient',
})
with app.app_context():
    statuses = [row.status for row in MedicationAdministration.query.filter_by(
        dispense_id=line_id).order_by(MedicationAdministration.id).all()]
    assert statuses == ['given', 'refused']
print('OK not-given doses require a reason and stay in the record')

body = get('/q/care.worklists/administration')
assert 'Paracetamol' in body and 'Record' in body
body = get(f'/q/patient.workspace/medication-view?dispense_id={line_id}&patient_id={patient_id}')
assert 'Paracetamol' in body and 'refused' in body.lower()
print('OK administration appears on the worklist and in the medication history')
print('MEDICATION TESTS PASSED')
