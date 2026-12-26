"""QF write migration regressions for finance, RCM, beds, leave and settings.

Owner: M3 (Plan 19). Runs against an isolated SQLite database:

    DATABASE_URL=sqlite:////tmp/qf-m3.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/qf-m3.db .venv/bin/python tests/qf_writes_finance.py

Every command in the M3 inventory is exercised through the QF page action (or
the registered QF command spec for the non-routed ``billing.create`` connector)
on an allowed path and a denied/tampered path, asserting database state rather
than only the response code.
"""
import os
import sys
from datetime import date, timedelta

os.environ['DATABASE_URL'] = 'sqlite:////tmp/qf-m3.db'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from werkzeug.security import generate_password_hash

from app import app
from hms.capabilities.registry import COMMANDS, PYTHON_COMMANDS
from hms.capabilities.registry import WorkflowError
from hms.extensions import db
from hms.models import (Appointment, Bed, Billing, Claim, Patient, Payer,
                        Payment, PriorAuthorization, Room, SystemSetting, User,
                        Ward)

app.config['WTF_CSRF_ENABLED'] = False
app.config['CLINICAL_CODES_ONLINE'] = False


def make_user(username, role_name, password):
    from hms.models import Role
    with app.app_context():
        user = User.query.filter_by(username=username).first()
        role = Role.query.filter_by(name=role_name).one()
        if user is None:
            user = User(username=username,
                        email=f'{username}@hms.local',
                        first_name=username.title(), last_name='QF',
                        employee_id=f'EMP-QF-{username.upper()}',
                        password_hash=generate_password_hash(password),
                        role_id=role.id, active=True)
            db.session.add(user)
        else:
            user.role_id = role.id
            user.active = True
            user.password_hash = generate_password_hash(password)
        db.session.commit()


make_user('qfdenied', 'User', 'denied123')
make_user('qfreception', 'Receptionist', 'reception123')


def client_for(username, password):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': password},
                           follow_redirects=True)
    assert b'Invalid username or password' not in response.data, username
    return client


admin = client_for('admin', 'admin123')
denied = client_for('qfdenied', 'denied123')
reception = client_for('qfreception', 'reception123')
doctor = client_for('doctor', 'doctor123')


def post(client, path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return response


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
with app.app_context():
    from packs.healthcare.services.rcm import ensure_rcm_seed
    ensure_rcm_seed()
    patient = Patient.query.filter_by(patient_number='PT-QF-M3').first()
    if patient is None:
        patient = Patient(patient_number='PT-QF-M3', first_name='Qf',
                          last_name='Finance', date_of_birth=date(1988, 3, 3),
                          gender='F', insurance_info={'payer': 'Self-pay'})
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
    payer = Payer.query.filter_by(code='SELF').one()
    payer_id = payer.id
    doctor_id = User.query.filter_by(username='doctor').one().id

print('fixtures ready', patient_id, payer_id, doctor_id)

# ---------------------------------------------------------------------------
# Billing ledger: QF service specs still enforce permission + DB state
# ---------------------------------------------------------------------------
post(admin, '/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Consultation'], 'service_amount[]': ['100'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill = (Billing.query.filter_by(patient_id=patient_id)
            .order_by(Billing.id.desc()).first())
    assert bill is not None and float(bill.total_amount) == 100.0
    assert bill.services[0]['name'] == 'Consultation'
    bill_id = bill.id
    bill_count = Billing.query.filter_by(patient_id=patient_id).count()
post(denied, '/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Tampered'], 'service_amount[]': ['999'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    assert Billing.query.filter_by(patient_id=patient_id).count() == bill_count
print('OK billing.invoice.create allowed vs denied')

post(admin, '/q/financial.billing/action/billing.invoice.update', {
    'bill_id': bill_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Consultation', 'Dressing'],
    'service_code[]': ['CONS', 'DRESS'],
    'service_quantity[]': ['1', '2'], 'service_amount[]': ['100', '25'],
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.total_amount) == 150.0, bill.total_amount
    assert len(bill.services) == 2, bill.services
post(denied, '/q/financial.billing/action/billing.invoice.update', {
    'bill_id': bill_id, 'invoice_date': '2099-01-01',
    'service_name[]': ['Tampered'], 'service_code[]': ['HACK'],
    'service_quantity[]': ['5'], 'service_amount[]': ['9999'],
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.total_amount) == 150.0
    assert bill.invoice_date != date(2099, 1, 1)
    assert bill.services[0]['name'] == 'Consultation'
print('OK billing.invoice.update allowed vs denied')

post(admin, '/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '50', 'payment_method': 'cash',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.paid_amount) == 50.0 and bill.payment_status == 'partial'
    payment_count = Payment.query.filter_by(bill_id=bill_id).count()
    assert payment_count == 1
post(denied, '/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '500', 'payment_method': 'cash',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.paid_amount) == 50.0
    assert Payment.query.filter_by(bill_id=bill_id).count() == payment_count
print('OK billing.invoice.payment allowed vs denied')

post(admin, '/q/financial.billing/action/billing.deposit.receive', {
    'patient_id': patient_id, 'amount': '200', 'method': 'cash',
})
with app.app_context():
    deposits = Payment.query.filter_by(patient_id=patient_id,
                                       direction='deposit').all()
    assert len(deposits) == 1 and float(deposits[0].amount) == 200.0
    deposit_count = len(deposits)
post(denied, '/q/financial.billing/action/billing.deposit.receive', {
    'patient_id': patient_id, 'amount': '500', 'method': 'cash',
})
with app.app_context():
    assert Payment.query.filter_by(patient_id=patient_id,
                                   direction='deposit').count() == deposit_count
print('OK billing.deposit.receive allowed vs denied')

post(admin, '/q/financial.billing/action/billing.deposit.refund', {
    'patient_id': patient_id, 'amount': '50', 'method': 'cash',
})
with app.app_context():
    refunds = Payment.query.filter_by(patient_id=patient_id,
                                      direction='refund').all()
    assert len(refunds) == 1 and float(refunds[0].amount) == 50.0
    refund_count = len(refunds)
post(denied, '/q/financial.billing/action/billing.deposit.refund', {
    'patient_id': patient_id, 'amount': '50', 'method': 'cash',
})
with app.app_context():
    assert Payment.query.filter_by(patient_id=patient_id,
                                   direction='refund').count() == refund_count
print('OK billing.deposit.refund allowed vs denied')

# A second invoice isolates the transfer test from the first claim.
post(admin, '/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Procedure'], 'service_amount[]': ['75'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    transfer_bill = (Billing.query.filter_by(patient_id=patient_id)
                     .order_by(Billing.id.desc()).first())
    transfer_bill_id = transfer_bill.id
post(admin, '/q/financial.billing/action/rcm.claim.from_bill',
     {'bill_id': transfer_bill_id})
with app.app_context():
    claim = Claim.query.filter_by(billing_id=transfer_bill_id).one()
    assert claim.lines and float(claim.total_amount) == 75.0
# A denied transfer on a third invoice writes no claim.
post(admin, '/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': date.today().isoformat(),
    'service_name[]': ['Lab'], 'service_amount[]': ['20'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    third_bill = (Billing.query.filter_by(patient_id=patient_id)
                  .order_by(Billing.id.desc()).first())
    third_bill_id = third_bill.id
    claim_count = Claim.query.count()
post(denied, '/q/financial.billing/action/rcm.claim.from_bill',
     {'bill_id': third_bill_id})
with app.app_context():
    assert Claim.query.count() == claim_count
    assert Claim.query.filter_by(billing_id=third_bill_id).first() is None
print('OK rcm.claim.from_bill allowed vs denied')

# ---------------------------------------------------------------------------
# RCM claim lifecycle: QF service specs + native authorization decision
# ---------------------------------------------------------------------------
post(admin, '/q/rcm.overview/action/rcm.claim.create', {
    'patient_id': patient_id, 'payer_id': payer_id, 'notes': 'qf test',
})
with app.app_context():
    claim = (Claim.query.filter_by(patient_id=patient_id, billing_id=None)
             .order_by(Claim.id.desc()).first())
    assert claim is not None and claim.status == 'draft'
    claim_id = claim.id
    claim_count = Claim.query.filter_by(patient_id=patient_id,
                                        billing_id=None).count()
post(denied, '/q/rcm.overview/action/rcm.claim.create', {
    'patient_id': patient_id, 'payer_id': payer_id,
})
with app.app_context():
    assert Claim.query.filter_by(patient_id=patient_id,
                                 billing_id=None).count() == claim_count
print('OK rcm.claim.create allowed vs denied')

post(admin, '/q/rcm.overview/action/rcm.charge', {
    'claim_id': claim_id, 'service_code': 'CONS-OPD', 'quantity': '1',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.lines and float(claim.total_amount) > 0
    line_count = len(claim.lines)
post(denied, '/q/rcm.overview/action/rcm.charge', {
    'claim_id': claim_id, 'service_code': 'CONS-OPD', 'quantity': '1',
})
with app.app_context():
    assert len(db.session.get(Claim, claim_id).lines) == line_count
print('OK rcm.claim.charge allowed vs denied')

post(admin, '/q/rcm.overview/action/rcm.scrub', {'claim_id': claim_id})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status in ('ready', 'hold'), claim.status
    status_after_scrub = claim.status
post(denied, '/q/rcm.overview/action/rcm.scrub', {'claim_id': claim_id})
with app.app_context():
    assert db.session.get(Claim, claim_id).status == status_after_scrub
print('OK rcm.claim.scrub allowed vs denied')

post(admin, '/q/rcm.overview/action/rcm.submit', {'claim_id': claim_id})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'submitted', claim.status
    assert claim.billing_id is not None
    submitted_status = claim.status
post(denied, '/q/rcm.overview/action/rcm.submit', {'claim_id': claim_id})
with app.app_context():
    assert db.session.get(Claim, claim_id).status == submitted_status
print('OK rcm.claim.submit allowed vs denied')

post(admin, '/q/rcm.overview/action/rcm.response', {
    'claim_id': claim_id, 'status': 'approved', 'approved_amount': '40',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'approved' and float(claim.approved_amount) == 40.0
post(denied, '/q/rcm.overview/action/rcm.response', {
    'claim_id': claim_id, 'status': 'denied', 'approved_amount': '0',
    'denial_reason': 'tampered',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'approved' and float(claim.approved_amount) == 40.0
print('OK rcm.claim.response allowed vs denied')

with app.app_context():
    claim = db.session.get(Claim, claim_id)
    claim.status = 'denied'
    claim.denial_reason = 'Payer denied'
    db.session.commit()
post(admin, '/q/rcm.overview/action/rcm.resubmit', {
    'claim_id': claim_id, 'reason': 'Corrected coding',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'resubmitted' and claim.resubmission_count == 1
post(denied, '/q/rcm.overview/action/rcm.resubmit', {
    'claim_id': claim_id, 'reason': 'tampered',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'resubmitted' and claim.resubmission_count == 1
print('OK rcm.claim.resubmit allowed vs denied')

# A fresh claim without an invoice exercises claim-to-invoice generation.
post(admin, '/q/rcm.overview/action/rcm.claim.create', {
    'patient_id': patient_id, 'payer_id': payer_id, 'notes': 'invoice qf',
})
with app.app_context():
    invoice_claim = (Claim.query.filter_by(patient_id=patient_id,
                                           billing_id=None)
                     .order_by(Claim.id.desc()).first())
    invoice_claim_id = invoice_claim.id
post(admin, '/q/rcm.overview/action/rcm.charge', {
    'claim_id': invoice_claim_id, 'service_code': 'CONS-OPD', 'quantity': '1',
})
post(admin, '/q/rcm.overview/action/rcm.invoice',
     {'claim_id': invoice_claim_id})
with app.app_context():
    invoice_claim = db.session.get(Claim, invoice_claim_id)
    assert invoice_claim.billing_id is not None
    generated_bill_id = invoice_claim.billing_id
    bill_count = Billing.query.count()
post(denied, '/q/rcm.overview/action/rcm.invoice',
     {'claim_id': invoice_claim_id})
with app.app_context():
    assert Billing.query.count() == bill_count
    assert db.session.get(Claim, invoice_claim_id).billing_id == generated_bill_id
print('OK rcm.claim.invoice allowed vs denied')

post(admin, '/q/rcm.overview/action/rcm.auth.request', {
    'patient_id': patient_id, 'service_code': 'CONS-OPD', 'amount': '90',
})
with app.app_context():
    auth = (PriorAuthorization.query.filter_by(patient_id=patient_id)
            .order_by(PriorAuthorization.id.desc()).first())
    assert auth is not None and auth.status == 'pending'
    auth_id = auth.id
    auth_count = PriorAuthorization.query.filter_by(patient_id=patient_id).count()
post(denied, '/q/rcm.overview/action/rcm.auth.request', {
    'patient_id': patient_id, 'service_code': 'CONS-OPD',
})
with app.app_context():
    assert (PriorAuthorization.query.filter_by(patient_id=patient_id).count()
            == auth_count)
print('OK rcm.auth.request allowed vs denied')

# Native QF authorization decision: valid transition, invalid status, denied.
post(admin, '/q/rcm.overview/action/rcm.auth.decide', {
    'auth_id': auth_id, 'status': 'approved', 'auth_number': 'AUTH-QF-1',
    'valid_until': (date.today() + timedelta(days=30)).isoformat(),
})
with app.app_context():
    auth = db.session.get(PriorAuthorization, auth_id)
    assert auth.status == 'approved'
    assert auth.auth_number == 'AUTH-QF-1'
    assert auth.decided_at is not None
post(admin, '/q/rcm.overview/action/rcm.auth.decide', {
    'auth_id': auth_id, 'status': 'not-a-status',
})
with app.app_context():
    assert db.session.get(PriorAuthorization, auth_id).status == 'approved'
post(denied, '/q/rcm.overview/action/rcm.auth.decide', {
    'auth_id': auth_id, 'status': 'denied', 'auth_number': 'TAMPER',
})
with app.app_context():
    auth = db.session.get(PriorAuthorization, auth_id)
    assert auth.status == 'approved' and auth.auth_number == 'AUTH-QF-1'
print('OK rcm.auth.decide allowed / invalid / denied')

# ---------------------------------------------------------------------------
# Bed hierarchy: QF service specs still enforce manage_wards/manage_beds
# ---------------------------------------------------------------------------
post(admin, '/q/clinical.beds/action/ward.save', {
    'name': 'QF Ward M3', 'floor': '9', 'description': 'migration test',
})
with app.app_context():
    ward = Ward.query.filter_by(name='QF Ward M3').one()
    ward_id = ward.id
    ward_count = Ward.query.count()
post(denied, '/q/clinical.beds/action/ward.save', {'name': 'Tampered Ward'})
with app.app_context():
    assert Ward.query.count() == ward_count
    assert Ward.query.filter_by(name='Tampered Ward').first() is None
print('OK ward.save allowed vs denied')

post(admin, '/q/clinical.beds/action/room.save', {
    'ward_id': ward_id, 'number': 'M301', 'room_type': 'general',
    'capacity': '2',
})
with app.app_context():
    room = Room.query.filter_by(ward_id=ward_id, number='M301').one()
    room_id = room.id
    room_count = Room.query.count()
post(denied, '/q/clinical.beds/action/room.save', {
    'ward_id': ward_id, 'number': 'M999',
})
with app.app_context():
    assert Room.query.count() == room_count
print('OK room.save allowed vs denied')

post(admin, '/q/clinical.beds/action/bed.save', {
    'ward_id': ward_id, 'room_id': room_id, 'bed_number': 'M301A',
    'bed_type': 'standard', 'status': 'available', 'is_active': '1',
})
post(admin, '/q/clinical.beds/action/bed.save', {
    'ward_id': ward_id, 'room_id': room_id, 'bed_number': 'M301B',
    'bed_type': 'standard', 'status': 'available', 'is_active': '1',
})
with app.app_context():
    bed = Bed.query.filter_by(room_id=room_id, bed_number='M301A').one()
    bed_a = bed.id
    bed_b = Bed.query.filter_by(room_id=room_id, bed_number='M301B').one().id
    bed_count = Bed.query.count()
post(denied, '/q/clinical.beds/action/bed.save', {
    'ward_id': ward_id, 'room_id': room_id, 'bed_number': 'M999Z',
})
with app.app_context():
    assert Bed.query.count() == bed_count
print('OK bed.save allowed vs denied')

post(admin, '/q/clinical.beds/action/bed.assign', {
    'bed_id': bed_a, 'patient_id': patient_id,
})
with app.app_context():
    bed = db.session.get(Bed, bed_a)
    assert bed.status == 'occupied' and bed.patient_id == patient_id
    assert bed.encounter is not None
post(denied, '/q/clinical.beds/action/bed.assign', {
    'bed_id': bed_b, 'patient_id': patient_id,
})
with app.app_context():
    assert db.session.get(Bed, bed_b).status == 'available'
    assert db.session.get(Bed, bed_b).patient_id is None
print('OK bed.assign allowed vs denied')

post(admin, '/q/clinical.beds/action/bed.release', {
    'bed_id': bed_a, 'status': 'cleaning',
})
with app.app_context():
    bed = db.session.get(Bed, bed_a)
    assert bed.status == 'cleaning' and bed.patient_id is None
post(denied, '/q/clinical.beds/action/bed.release', {
    'bed_id': bed_b, 'status': 'blocked',
})
with app.app_context():
    assert db.session.get(Bed, bed_b).status == 'available'
print('OK bed.release allowed vs denied')

# ---------------------------------------------------------------------------
# Leave: native QF command (compound datetime helper)
# ---------------------------------------------------------------------------
post(doctor, '/q/clinical.leave/action/leave.create', {
    'doctor_id': doctor_id, 'date': '2026-12-15', 'start_time': '10:00',
    'duration_minutes': '45', 'reason': 'Conference',
})
with app.app_context():
    block = (Appointment.query.filter_by(doctor_id=doctor_id, status='blocked',
                                         appointment_type='leave')
             .order_by(Appointment.id.desc()).first())
    assert block is not None
    assert block.appointment_date.strftime('%Y-%m-%d %H:%M') == '2026-12-15 10:00'
    assert block.duration_minutes == 45
    assert block.department_id == db.session.get(User, doctor_id).department_id
    blocked_count = Appointment.query.filter_by(status='blocked').count()
# Receptionist has edit_appointment but not view_medical_records: all_permissions fails.
post(reception, '/q/clinical.leave/action/leave.create', {
    'doctor_id': doctor_id, 'date': '2026-12-16', 'start_time': '11:00',
    'reason': 'tampered',
})
with app.app_context():
    assert Appointment.query.filter_by(status='blocked').count() == blocked_count
# Malformed time is a friendly validation error, not a row.
post(doctor, '/q/clinical.leave/action/leave.create', {
    'doctor_id': doctor_id, 'date': '2026-12-17', 'start_time': '99:99',
})
with app.app_context():
    assert Appointment.query.filter_by(status='blocked').count() == blocked_count
print('OK leave.create allowed / denied / malformed')

# ---------------------------------------------------------------------------
# Operations + organisation settings: native operation: settings
# ---------------------------------------------------------------------------
post(admin, '/q/settings.operations/action/settings.operations.save', {
    'waiting_alarm_minutes': '45', 'timezone': 'Africa/Addis_Ababa',
    'hospital_name': 'QF Hospital',
})
with app.app_context():
    assert SystemSetting.query.filter_by(key='waiting_alarm_minutes').one().value == '45'
    assert SystemSetting.query.filter_by(key='timezone').one().value == 'Africa/Addis_Ababa'
    assert SystemSetting.query.filter_by(key='hospital_name').one().value == 'QF Hospital'
post(denied, '/q/settings.operations/action/settings.operations.save', {
    'waiting_alarm_minutes': '99', 'hospital_name': 'Tampered',
})
with app.app_context():
    assert SystemSetting.query.filter_by(key='waiting_alarm_minutes').one().value == '45'
    assert SystemSetting.query.filter_by(key='hospital_name').one().value == 'QF Hospital'
print('OK settings.operations.save allowed vs denied')

# ---------------------------------------------------------------------------
# billing.create: non-routed compatibility connector wrapped by QF
# ---------------------------------------------------------------------------
assert COMMANDS['billing.create'] is not PYTHON_COMMANDS['billing.create']
with app.app_context():
    admin_user = User.query.filter_by(username='admin').one()
    denied_user = User.query.filter_by(username='qfdenied').one()
    patient_obj = db.session.get(Patient, patient_id)
    before = Billing.query.filter_by(patient_id=patient_id).count()
    command = COMMANDS['billing.create']
    result = command(
        {'actor': admin_user, 'patient': patient_obj},
        {'service_name': 'Direct service', 'service_amount': '25',
         'service_quantity': '1', 'payment_amount': '0'})
    db.session.commit()
    assert result, result
    assert Billing.query.filter_by(patient_id=patient_id).count() == before + 1
    # The QF permission check blocks the denied actor before the connector runs.
    denied_before = Billing.query.count()
    try:
        command({'actor': denied_user, 'patient': patient_obj},
                {'service_name': 'Tampered', 'service_amount': '999'})
        raise AssertionError('denied billing.create was allowed')
    except WorkflowError:
        db.session.rollback()
    assert Billing.query.count() == denied_before
print('OK billing.create QF service allowed vs denied')

print('\nQF M3 WRITE MIGRATION TESTS PASSED')
