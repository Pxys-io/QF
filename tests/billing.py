"""Automatic patient bills, editable invoice lines and bill-to-claim transfer."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Billing, Claim, Patient, User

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
    patient = Patient.query.filter_by(last_name='Billcase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Bill', 'last_name': 'Billcase',
    'date_of_birth': '1986-06-06', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Billcase').one().id
    bill = (Billing.query.filter_by(patient_id=patient_id)
            .order_by(Billing.id.desc()).first())
    assert bill is not None
    assert bill.payment_status == 'draft'
    assert float(bill.total_amount) == 0
    bill_id = bill.id
print('OK registration creates a draft bill for the patient')

# An appointment charge flows into the draft bill automatically.
with app.app_context():
    doctor_id = User.query.first().id
post('/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': '2026-11-29', 'appointment_time': '09:30',
    'duration_minutes': '30', 'appointment_type': 'consultation',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert bill.services, 'appointment charge did not reach the bill'
    assert float(bill.total_amount) > 0
    assert bill.payment_status == 'draft'
print('OK clinical charge is added to the patient bill automatically')

# Every line is editable: code, description, quantity and price.
post('/q/financial.billing/action/billing.invoice.update', {
    'bill_id': bill_id, 'invoice_date': '2026-11-29',
    'service_name[]': ['Consultation', 'Dressing'],
    'service_code[]': ['CONS-OPD', 'DR-1'],
    'service_quantity[]': ['2', '3'],
    'service_amount[]': ['75', '10'],
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.total_amount) == 180.0
    assert bill.services[0]['code'] == 'CONS-OPD'
    assert bill.services[0]['quantity'] == 2
    assert bill.services[0]['amount'] == 75.0
    assert bill.services[1]['code'] == 'DR-1'
    assert bill.services[1]['quantity'] == 3
print('OK invoice lines persist code, quantity and price edits')

body = get(f'/q/financial.billing/edit?bill_id={bill_id}')
assert 'CONS-OPD' in body and 'DR-1' in body
assert 'value="75"' in body or 'value="75.0"' in body
print('OK edited invoice lines reload from storage')

# Transfer the bill to the revenue-cycle claim.
response = client.post('/q/financial.billing/action/rcm.claim.from_bill',
                       data={'bill_id': bill_id, 'notes': 'Transfer from bill'},
                       follow_redirects=False)
assert response.status_code == 302
assert f'/q/rcm.overview/claim?claim_id=' in response.headers['Location']
with app.app_context():
    claim = Claim.query.filter_by(billing_id=bill_id).one()
    assert claim.status == 'draft'
    assert float(claim.total_amount) == 180.0
    assert len(claim.lines) == 2
    assert claim.lines[0].service_code == 'CONS-OPD'
    claim_id = claim.id
print('OK bill transfers to a linked claim with matching lines')

# Transferring again reuses the same claim.
client.post('/q/financial.billing/action/rcm.claim.from_bill',
            data={'bill_id': bill_id}, follow_redirects=True)
with app.app_context():
    assert Claim.query.filter_by(patient_id=patient_id).count() == 1
    assert db.session.get(Claim, claim_id).billing_id == bill_id
print('OK repeated transfer does not duplicate the claim')

# Payment still works on the edited bill.
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '100', 'payment_method': 'cash',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert bill.payment_status == 'partial'
    assert float(bill.paid_amount) == 100.0
print('OK payment applies to the edited bill')

for path in ('/q/financial.billing', f'/q/financial.billing/view?bill_id={bill_id}',
             f'/q/financial.billing/edit?bill_id={bill_id}',
             f'/q/rcm.overview/claim?claim_id={claim_id}'):
    get(path)
body = get('/q/financial.billing')
assert 'Outstanding' in body and 'Invoice lines' in body and 'Payments' in body
assert 'Consultation' in body and 'Dressing' in body
with app.app_context():
    from hms.models import Payment
    receipt = (Payment.query.filter_by(bill_id=bill_id)
               .order_by(Payment.id.desc()).first().receipt_number)
assert receipt in body
print('OK invoice expansion shows lines, payments and outstanding')

print('BILLING TESTS PASSED')
