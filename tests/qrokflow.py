"""Qrokflow feature regressions for the FMOH WF-01–04 front-door features."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Billing, Patient

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

# --- Unauthenticated denial -------------------------------------------------
anon = app.test_client()
assert anon.get('/q/patient.list').status_code in (302, 303)
print('OK patient feature requires login')

# --- WF-01 Registration -----------------------------------------------------
response = client.get('/q/patient.list/register')
assert response.status_code == 200
assert 'Register patient' in response.get_data(as_text=True)
response = client.post('/q/patient.list/action/patient.create', data={
    'first_name': 'Qrokflow',
    'last_name': 'Patient',
    'date_of_birth': '1991-02-03',
    'gender': 'F',
    'phone': '0911000000',
    'emergency_name': 'Next Kin',
    'emergency_phone': '0911000001',
}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    patient = Patient.query.filter_by(first_name='Qrokflow').first()
    assert patient is not None
    patient_id = patient.id
print('OK WF-01 registration is a Qrokflow page form + action')

# --- WF-02 Search -----------------------------------------------------------
response = client.get('/q/patient.list?q=Qrokflow')
assert response.status_code == 200
assert 'Qrokflow' in response.get_data(as_text=True)
print('OK WF-02 search is the Qrokflow patient directory')

# --- WF-03 Payment ----------------------------------------------------------
response = client.post('/q/financial.billing/action/billing.invoice.create', data={
    'patient_id': patient_id,
    'invoice_date': '2026-11-26',
    'service_name[]': ['Consultation'],
    'service_amount[]': ['100'],
    'service_quantity[]': ['1'],
}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    bill = Billing.query.filter_by(patient_id=patient_id).first()
    assert bill is not None
    bill_id = bill.id
response = client.post('/q/financial.billing/action/billing.invoice.payment', data={
    'bill_id': bill_id,
    'payment_amount': '100',
    'payment_method': 'cash',
}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert bill.payment_status == 'paid'
print('OK WF-03 payment is the Qrokflow billing page + actions')

print('QROKFLOW FEATURE TESTS PASSED')
