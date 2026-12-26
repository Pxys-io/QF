"""Deposits, deposit application, payer ledger and refunds (WF-03)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Billing, Patient, Payment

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


with app.app_context():
    patient = Patient.query.filter_by(last_name='Paycase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Pay', 'last_name': 'Paycase',
    'date_of_birth': '1987-07-07', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Paycase').one().id

# --- Deposit ----------------------------------------------------------------
post('/q/financial.billing/action/billing.deposit.receive', {
    'patient_id': patient_id, 'amount': '200', 'method': 'cash',
    'payer_name': 'Patient', 'reference': 'DEP-1',
})
balance = client.get(
    f'/q/api/query/financial.deposit_balance?patient_id={patient_id}').get_json()
assert balance['balance'] == 200.0
with app.app_context():
    deposit = Payment.query.filter_by(patient_id=patient_id,
                                      direction='deposit').one()
    assert deposit.receipt_number.startswith('RCP')
print('OK deposit receipt and balance')

# --- Invoice paid from deposit ---------------------------------------------
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-11-28',
    'service_name[]': ['Consultation'], 'service_amount[]': ['150'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill = (Billing.query.filter_by(patient_id=patient_id)
            .order_by(Billing.id.desc()).first())
    bill_id = bill.id
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '150', 'payment_method': 'deposit',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert bill.payment_status == 'paid'
    assert float(bill.paid_amount) == 150.0
    balance = client.get(
        f'/q/api/query/financial.deposit_balance?patient_id={patient_id}').get_json()
    assert balance['balance'] == 50.0
    assert Payment.query.filter_by(bill_id=bill_id, method='deposit').count() == 1
print('OK invoice paid from deposit and balance reduced')

# --- Overdraw is rejected ---------------------------------------------------
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-11-28',
    'service_name[]': ['Drugs'], 'service_amount[]': ['100'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    second = (Billing.query.filter_by(patient_id=patient_id)
              .order_by(Billing.id.desc()).first())
    second_id = second.id
response = post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': second_id, 'payment_amount': '100', 'payment_method': 'deposit',
})
assert 'Deposit balance is' in response.get_data(as_text=True)
with app.app_context():
    assert db.session.get(Billing, second_id).payment_status == 'pending'
print('OK deposit overdraw is rejected without changing the bill')

# --- Payer payment on the remainder ----------------------------------------
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': second_id, 'payment_amount': '40', 'payment_method': 'insurance',
    'payer_name': 'CBHI', 'payer_reference': 'POL-1',
})
with app.app_context():
    second = db.session.get(Billing, second_id)
    assert second.payment_status == 'partial'
    payment = Payment.query.filter_by(bill_id=second_id, method='insurance').one()
    assert payment.payer_name == 'CBHI'
    assert payment.payer_reference == 'POL-1'
print('OK insurance/CBHI payment stores the payer reference')

# --- Refund -----------------------------------------------------------------
post('/q/financial.billing/action/billing.deposit.refund', {
    'patient_id': patient_id, 'amount': '20', 'method': 'cash',
})
balance = client.get(
    f'/q/api/query/financial.deposit_balance?patient_id={patient_id}').get_json()
assert balance['balance'] == 30.0
print('OK deposit refund reduces the balance')

for path in ('/q/financial.billing/deposits',
             '/q/financial.billing/deposit-new',
             '/q/financial.billing/payments',
             f'/q/financial.billing/view?bill_id={bill_id}'):
    body = get(path)
    assert 'Internal Server Error' not in body
print('OK deposit and payment ledger pages render')

print('DEPOSIT TESTS PASSED')
