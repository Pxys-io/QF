"""RCM regression: automatic charges, scrub, submit, denial, resubmit, auth, invoice."""
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Appointment, Billing, Claim, ClaimLine, Patient, Payer,
                        PriorAuthorization, User, ServiceCatalog)

app.config['WTF_CSRF_ENABLED'] = False
app.config['CLINICAL_CODES_ONLINE'] = False

client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

with app.app_context():
    patient = Patient.query.filter_by(patient_number='PT-RCM-TEST').first()
    if not patient:
        patient = Patient(patient_number='PT-RCM-TEST', first_name='Rcm',
                          last_name='Patient', date_of_birth=date(1985, 5, 5),
                          gender='F', insurance_info={'payer': 'Self-pay'})
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
    doctor = (User.query.filter(User.doctor_level.isnot(None)).first()
              or User.query.first())
    doctor_id = doctor.id

# 1. Appointment creation automatically captures a consultation charge.
response = client.post('/q/clinical.appointments/action/appointment.create', data={
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': '2026-12-01', 'appointment_time': '09:00',
    'duration_minutes': '30', 'appointment_type': 'consultation',
}, follow_redirects=False)
assert response.status_code in (302, 303), response.status_code

with app.app_context():
    claim = (Claim.query.filter_by(patient_id=patient_id)
             .order_by(Claim.id.desc()).first())
    assert claim, 'appointment did not create a claim'
    assert claim.lines, 'claim has no lines'
    assert claim.lines[0].service_code == 'CONS-OPD', claim.lines[0].service_code
    claim_id = claim.id
print('OK automatic appointment charge', claim_id)

# 2. Pages render.
for path in ('/q/rcm.overview', '/q/rcm.overview/claims',
             f'/q/rcm.overview/claim?claim_id={claim_id}',
             '/q/rcm.overview/authorizations', '/q/rcm.overview/payers'):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print('OK RCM pages')

# 3. Scrub + submit.
assert client.post('/q/rcm.overview/action/rcm.scrub', data={'claim_id': claim_id}).status_code == 302
with app.app_context():
    assert db.session.get(Claim, claim_id).status == 'ready'
assert client.post('/q/rcm.overview/action/rcm.submit', data={'claim_id': claim_id}).status_code == 302
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'submitted', claim.status
print('OK scrub + submit')

# 4. Payer denies; claim is resubmitted.
client.post('/q/rcm.overview/action/rcm.response',
            data={'claim_id': claim_id, 'status': 'denied', 'approved_amount': '0',
                  'denial_reason': 'Missing documentation'})
with app.app_context():
    assert db.session.get(Claim, claim_id).status == 'denied'
client.post('/q/rcm.overview/action/rcm.resubmit',
            data={'claim_id': claim_id, 'reason': 'Documentation attached'})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'resubmitted'
    assert claim.resubmission_count == 1
print('OK denial + resubmission')

# 5. High-cost service requires prior authorization.
with app.app_context():
    mri = ServiceCatalog.query.filter_by(code='IMG-MRI').first()
    assert mri, 'IMG-MRI service missing'
assert client.post('/q/rcm.overview/action/rcm.charge',
                   data={'claim_id': claim_id, 'service_code': 'IMG-MRI', 'quantity': 1}).status_code == 302
with app.app_context():
    auth = (PriorAuthorization.query
            .filter_by(patient_id=patient_id, service_code='IMG-MRI', status='pending')
            .order_by(PriorAuthorization.id.desc()).first())
    assert auth, 'MRI charge did not request prior authorization'
    auth_id = auth.id
# Scrub must hold without an approved authorization.
client.post('/q/rcm.overview/action/rcm.scrub', data={'claim_id': claim_id})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'hold', claim.status
    assert 'Prior authorization' in (claim.scrub_notes or '')
print('OK prior-auth hold')

# 6. Approve authorization, scrub passes.
client.post('/q/rcm.overview/action/rcm.auth.decide',
            data={'auth_id': auth_id, 'status': 'approved', 'auth_number': 'AUTH-1',
                  'valid_until': (date.today() + timedelta(days=30)).isoformat()})
with app.app_context():
    assert db.session.get(PriorAuthorization, auth_id).status == 'approved'
client.post('/q/rcm.overview/action/rcm.scrub', data={'claim_id': claim_id})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'ready', (claim.status, claim.scrub_notes)
print('OK authorization clears scrub')

# 7. Invoice generation creates a billing record linked to the claim.
response = client.post('/q/rcm.overview/action/rcm.invoice', data={'claim_id': claim_id}, follow_redirects=False)
assert response.status_code == 302
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.billing_id, 'claim has no invoice'
    bill = db.session.get(Billing, claim.billing_id)
    assert bill.total_amount == claim.total_amount, (bill.total_amount, claim.total_amount)
print('OK invoice generation')

# 8. Manual claim creation from an invoice.
with app.app_context():
    manual = Patient.query.filter_by(patient_number='PT-RCM-MANUAL').first()
    if manual is None:
        manual = Patient(patient_number='PT-RCM-MANUAL', first_name='Manual',
                         last_name='Claim', date_of_birth=date(1990, 1, 1),
                         gender='F', insurance_info={'payer': 'Self-pay'})
        db.session.add(manual)
        db.session.commit()
    manual_id = manual.id
    payer_id = Payer.query.filter_by(code='SELF').first().id
client.post('/q/financial.billing/action/billing.invoice.create', data={
    'patient_id': manual_id, 'invoice_date': '2026-12-01',
    'service_name[]': ['Consultation'], 'service_amount[]': ['250'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill = (Billing.query.filter_by(patient_id=manual_id)
            .order_by(Billing.id.desc()).first())
    bill_id = bill.id
    bill_total = float(bill.total_amount)
client.post('/q/rcm.overview/action/rcm.claim.create', data={
    'patient_id': manual_id, 'payer_id': payer_id, 'billing_id': bill_id,
    'notes': 'Manual claim from invoice',
})
with app.app_context():
    manual_claim = (Claim.query.filter_by(patient_id=manual_id)
                    .order_by(Claim.id.desc()).first())
    assert manual_claim is not None
    assert manual_claim.status == 'draft'
    assert manual_claim.billing_id == bill_id
    assert manual_claim.lines, 'claim must copy invoice services'
    assert float(manual_claim.total_amount) == bill_total
    manual_claim_id = manual_claim.id
print('OK manual claim creation from an invoice')

response = client.post('/q/rcm.overview/action/rcm.claim.create', data={
    'patient_id': manual_id, 'payer_id': payer_id, 'billing_id': bill_id,
}, follow_redirects=True)
assert 'already has claim' in response.get_data(as_text=True)
print('OK duplicate claim for the same invoice is rejected')

for path in ('/q/rcm.overview/claim-new',
             f'/q/rcm.overview/claim?claim_id={manual_claim_id}'):
    assert client.get(path).status_code == 200, path
print('OK claim creation page and claim detail render')

body = client.get(f'/q/rcm.overview/claim?claim_id={manual_claim_id}').get_data(as_text=True)
with app.app_context():
    manual_claim = db.session.get(Claim, manual_claim_id)
    claim_number = manual_claim.claim_number
assert 'selection-context-bar' in body, 'claim context bar missing'
assert claim_number in body
assert '/q/rcm.overview/claims' in body
assert '/q/rcm.overview/claims?claim_id=' not in body, 'claim id leaked into the claims tab'
claims_body = client.get('/q/rcm.overview/claims').get_data(as_text=True)
assert 'Claim lines' in claims_body and 'Recent events' in claims_body
assert 'Total' in claims_body and 'Approved' in claims_body
body = client.get('/q/rcm.overview/claims').get_data(as_text=True)
assert 'action/rcm.submit' not in body, 'claim actions rendered without a claim'
print('OK claim actions show their claim and hide on the bare claims list')

print('RCM TESTS PASSED')
