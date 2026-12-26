"""Pharmacy stock, dispensing, partial dispense and stock-ledger regressions."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Medication, Patient, PharmacyDispense, PharmacyStock,
                        PharmacyStockMovement, ServiceQueue)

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


# Seed the formulary through the same query the UI uses.
medications = client.get('/q/api/query/clinical.medications?q=Paracetamol').get_json()
assert medications
medication_id = medications[0]['id']
medication_name = medications[0]['name']

with app.app_context():
    patient = Patient.query.filter_by(last_name='Pharmcase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Pharm', 'last_name': 'Pharmcase',
    'date_of_birth': '1985-09-10', 'gender': 'M',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Pharmcase').one().id

# --- Receive a stock batch --------------------------------------------------
post('/q/clinical.pharmacy/action/pharmacy.stock.receive', {
    'medication_id': medication_id, 'quantity': '100',
    'dispensary': 'Main pharmacy', 'batch': 'B-1',
    'expiry_date': '2028-01-31', 'reorder_level': '200',
})
with app.app_context():
    stock = PharmacyStock.query.filter_by(medication_id=medication_id,
                                          batch='B-1').one()
    stock_id = stock.id
    assert stock.quantity == 100
print('OK pharmacy stock receive')

# --- Prescribing creates a pending pharmacy line and pharmacy queue ---------
post('/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id, 'medication_name[]': [medication_name],
    'medication_dosage[]': ['500 mg'], 'medication_frequency[]': ['TID'],
    'medication_duration[]': ['5 days'], 'medication_quantity[]': ['10'],
})
with app.app_context():
    line = (PharmacyDispense.query.filter_by(patient_id=patient_id,
                                             status='pending')
            .order_by(PharmacyDispense.id.desc()).one())
    line_id = line.id
    assert line.quantity_ordered == 10
    assert line.medication_id == medication_id
    assert ServiceQueue.query.filter_by(encounter_id=line.encounter_id,
                                        queue_type='pharmacy',
                                        status='waiting').count() == 1
print('OK prescription creates a pending dispense line and pharmacy queue')

# --- Partial dispense -------------------------------------------------------
post('/q/clinical.pharmacy/action/pharmacy.dispense', {
    'dispense_id': line_id, 'quantity': '4',
})
with app.app_context():
    line = db.session.get(PharmacyDispense, line_id)
    assert line.status == 'partial'
    assert line.quantity_dispensed == 4
    assert db.session.get(PharmacyStock, stock_id).quantity == 96
print('OK partial dispense updates the line and stock')

# --- Final dispense completes the line and the pharmacy queue ---------------
post('/q/clinical.pharmacy/action/pharmacy.dispense', {
    'dispense_id': line_id, 'quantity': '6',
})
with app.app_context():
    line = db.session.get(PharmacyDispense, line_id)
    assert line.status == 'dispensed'
    assert line.quantity_dispensed == 10
    assert db.session.get(PharmacyStock, stock_id).quantity == 90
    assert ServiceQueue.query.filter_by(encounter_id=line.encounter_id,
                                        queue_type='pharmacy',
                                        status='completed').count() == 1
    movements = (PharmacyStockMovement.query
                 .filter_by(stock_id=stock_id)
                 .order_by(PharmacyStockMovement.id).all())
    assert [m.movement_type for m in movements] == ['receive', 'dispense',
                                                    'dispense']
    assert sum(m.quantity for m in movements) == 90
print('OK final dispense completes the line, queue and stock ledger')

# --- Insufficient stock is rejected without changing the line ---------------
post('/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id, 'medication_name[]': [medication_name],
    'medication_quantity[]': ['500'],
})
with app.app_context():
    second = (PharmacyDispense.query.filter_by(patient_id=patient_id,
                                               status='pending')
              .order_by(PharmacyDispense.id.desc()).one())
    second_id = second.id
response = post('/q/clinical.pharmacy/action/pharmacy.dispense', {
    'dispense_id': second_id, 'quantity': '500',
})
assert 'Insufficient stock' in response.get_data(as_text=True)
with app.app_context():
    line = db.session.get(PharmacyDispense, second_id)
    assert line.status == 'pending' and line.quantity_dispensed == 0
print('OK insufficient stock is rejected with an actionable message')

# --- Unavailable line and stock adjustment ---------------------------------
post('/q/clinical.pharmacy/action/pharmacy.mark_unavailable', {
    'dispense_id': second_id, 'notes': 'Supplier out of stock',
})
with app.app_context():
    assert db.session.get(PharmacyDispense, second_id).status == 'unavailable'
post('/q/clinical.pharmacy/action/pharmacy.stock.adjust', {
    'stock_id': stock_id, 'delta': '-5', 'reason': 'Damaged units',
})
with app.app_context():
    assert db.session.get(PharmacyStock, stock_id).quantity == 85
print('OK unavailable line and stock adjustment')

# --- Pages and low-stock summary -------------------------------------------
for path in ('/q/clinical.pharmacy', '/q/clinical.pharmacy/stock',
             '/q/clinical.pharmacy/receive', '/q/clinical.pharmacy/history',
             f'/q/clinical.pharmacy/dispense?dispense_id={line_id}'):
    get(path)
summary = client.get('/q/api/query/pharmacy.summary').get_json()
assert summary['dispensed_today'] >= 1
assert summary['low_stock'] >= 1
print('OK pharmacy pages and summary render')

print('PHARMACY TESTS PASSED')
