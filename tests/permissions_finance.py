"""Permission micromanagement regressions for finance, RCM, reports and leave.

Runs against an isolated SQLite database (``/tmp/perm-p3.db``). The suite
proves two things for every policy:

* the field/tab/action policy resolves correctly per role on render, and
* a tampered POST from a denied role does not change a bill, payment, claim,
  authorization or clinician availability block.

Run with::

    DATABASE_URL=sqlite:////tmp/perm-p3.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/perm-p3.db .venv/bin/python tests/permissions_finance.py
"""
import os
import sys
from datetime import date, timedelta

# Force the isolated database before app/config import so this test can never
# touch the shared instance database.
os.environ['DATABASE_URL'] = 'sqlite:////tmp/perm-p3.db'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from hms.extensions import db
from hms.models import (Appointment, Billing, Claim, Patient, Payment,
                        PriorAuthorization, Role, User)
from hms.services.pages import load_page_file
try:
    from hms.services.pages import resolve_page_file
except ImportError:  # backward compat
    from hms.services.pages import PAGE_DIR
    def resolve_page_file(filename):
        return os.path.join(PAGE_DIR, filename)
from hms.services.qf_permissions import field_access, item_permitted
from hms.utils import generate_invoice_number
from werkzeug.security import generate_password_hash

app.config['WTF_CSRF_ENABLED'] = False

PAGE_FILES = {
    'billing': 'financial_billing.yaml',
    'rcm': 'rcm_overview.yaml',
    'reports': 'reports_overview.yaml',
    'leave': 'clinical_leave.yaml',
}

PAGES = {name: load_page_file(resolve_page_file(filename))
         for name, filename in PAGE_FILES.items()}

USERS = {
    'reception': ('Receptionist', 'reception123'),
    'denied': ('User', 'denied123'),
}


def ensure_users():
    with app.app_context():
        for username, (role_name, password) in USERS.items():
            role = Role.query.filter_by(name=role_name).one()
            user = User.query.filter_by(username=username).first()
            if user is None:
                user = User(username=username,
                            email=f'{username}@hms.local',
                            first_name=username.title(),
                            last_name='Permission',
                            employee_id=f'EMP-PERM-{username.upper()}',
                            password_hash=generate_password_hash(password),
                            role_id=role.id, active=True)
                db.session.add(user)
            else:
                user.role_id = role.id
                user.active = True
                user.password_hash = generate_password_hash(password)
        db.session.commit()


def user_for(username):
    """Detached, fully-loaded actor for render-time policy assertions."""
    from types import SimpleNamespace
    with app.app_context():
        user = User.query.filter_by(username=username).one()
        role = user.role
        return SimpleNamespace(
            id=user.id,
            role=SimpleNamespace(
                name=role.name,
                permissions=dict(role.permissions or {}),
                table_permissions=dict(role.table_permissions or {}),
                module_permissions=dict(role.module_permissions or {}),
                is_db_admin=bool(role.is_db_admin),
            ),
        )


def client_for(username):
    password = {'admin': 'admin123', 'doctor': 'doctor123'}
    password.update({name: spec[1] for name, spec in USERS.items()})
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username,
                                 'password': password[username]},
                           follow_redirects=True)
    assert b'Invalid username or password' not in response.data, username
    return client


def fields_for(page, view_key):
    view = PAGES[page]['views'][view_key]
    return {field['key']: field for field in view['fields']}


def policy(field, actor):
    with app.app_context():
        return field_access(field, actor)


def assert_editable(label, field, actor, editable, required=None):
    result = policy(field, actor)
    assert result['visible'] is True, f'{label}: expected visible'
    assert result['editable'] is editable, (
        f'{label}: editable={result["editable"]} expected {editable}')
    if required is not None:
        assert result['required'] is required, (
            f'{label}: required={result["required"]} expected {required}')


def post(client, path, data):
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code in (200, 302), (path, response.status_code)
    return response


ensure_users()
admin = user_for('admin')
doctor = user_for('doctor')
reception = user_for('reception')
denied = user_for('denied')

# ---------------------------------------------------------------------------
# Render-time field policies
# ---------------------------------------------------------------------------
billing_new = fields_for('billing', 'billing.new')
billing_edit = fields_for('billing', 'billing.edit')
payment = fields_for('billing', 'billing.payment')
deposit = fields_for('billing', 'billing.deposit_new')

assert_editable('invoice.patient_id reception', billing_new['patient_id'],
                reception, True, required=True)
assert_editable('invoice.patient_id doctor', billing_new['patient_id'],
                doctor, False, required=False)
assert_editable('invoice.services reception', billing_new['services'],
                reception, True)
assert_editable('invoice.services doctor', billing_new['services'],
                doctor, False)

assert_editable('edit.invoice_date reception', billing_edit['invoice_date'],
                reception, True, required=True)
assert_editable('edit.invoice_date doctor', billing_edit['invoice_date'],
                doctor, False, required=False)
assert_editable('edit.services reception', billing_edit['services'],
                reception, True)
assert_editable('edit.services doctor', billing_edit['services'],
                doctor, False)
# Paid amount is readonly unless the actor may process payments.
assert_editable('edit.paid_amount reception', billing_edit['paid_amount'],
                reception, True)
assert_editable('edit.paid_amount doctor', billing_edit['paid_amount'],
                doctor, False)

assert_editable('payment.amount reception', payment['payment_amount'],
                reception, True, required=True)
assert_editable('payment.amount doctor', payment['payment_amount'],
                doctor, False, required=False)
assert_editable('payment.method doctor', payment['payment_method'],
                doctor, False, required=False)
assert_editable('payment.reference doctor', payment['payer_reference'],
                doctor, False)

assert_editable('deposit.amount reception', deposit['amount'],
                reception, True, required=True)
assert_editable('deposit.amount doctor', deposit['amount'],
                doctor, False, required=False)

rcm_claim = fields_for('rcm', 'rcm.claim_new')
rcm_charge = fields_for('rcm', 'rcm.charge')
rcm_response = fields_for('rcm', 'rcm.response')
rcm_resubmit = fields_for('rcm', 'rcm.resubmit')
rcm_auth = fields_for('rcm', 'rcm.auth_new')
rcm_decide = fields_for('rcm', 'rcm.auth_decide')
rcm_payer = fields_for('rcm', 'rcm.payer_new')

assert_editable('claim.patient reception', rcm_claim['patient_id'],
                reception, True, required=True)
assert_editable('claim.patient doctor', rcm_claim['patient_id'],
                doctor, False, required=False)
assert_editable('charge.service reception', rcm_charge['service_code'],
                reception, True, required=True)

# Claim status/approved/denial require manage_claims, not just create_bill.
assert_editable('response.status reception', rcm_response['status'],
                reception, False, required=False)
assert_editable('response.approved reception', rcm_response['approved_amount'],
                reception, False)
assert_editable('response.denial reception', rcm_response['denial_reason'],
                reception, False)
assert_editable('response.status admin', rcm_response['status'],
                admin, True, required=True)
assert policy(rcm_response['status'], reception)['options'] == []
assert policy(rcm_response['status'], admin)['options'] is not None
assert_editable('resubmit.reason reception', rcm_resubmit['reason'],
                reception, False)
assert_editable('resubmit.reason admin', rcm_resubmit['reason'],
                admin, True, required=True)

# Prior-authorization decisions require manage_authorizations.
assert_editable('auth.request reception', rcm_auth['patient_id'],
                reception, True)
assert_editable('auth.decide reception', rcm_decide['status'],
                reception, False, required=False)
assert_editable('auth.decide doctor', rcm_decide['status'],
                doctor, False, required=False)
assert_editable('auth.decide admin', rcm_decide['status'],
                admin, True, required=True)
assert policy(rcm_decide['status'], reception)['options'] == []
assert policy(rcm_decide['status'], admin)['options'] is not None
assert_editable('payer.name reception', rcm_payer['name'],
                reception, False, required=False)
assert_editable('payer.name admin', rcm_payer['name'],
                admin, True, required=True)

leave_new = fields_for('leave', 'leave.new')
assert_editable('leave.doctor reception', leave_new['doctor_id'],
                reception, False, required=False)
assert_editable('leave.date reception', leave_new['date'],
                reception, False, required=False)
assert_editable('leave.doctor doctor', leave_new['doctor_id'],
                doctor, True, required=True)
assert_editable('leave.doctor admin', leave_new['doctor_id'],
                admin, True, required=True)

# Denied role (User) never edits money or clinical leave fields.
for label, field in (('invoice.patient_id', billing_new['patient_id']),
                     ('payment.amount', payment['payment_amount']),
                     ('response.status', rcm_response['status']),
                     ('leave.doctor', leave_new['doctor_id'])):
    assert_editable(f'{label} denied role', field, denied, False)

# Tabs and page actions.
billing_page = PAGES['billing']['page']
reports_page = PAGES['reports']['page']
tabs = {tab['key']: tab for tab in billing_page['tabs']}
report_tabs = {tab['key']: tab for tab in reports_page['tabs']}
leave_tabs = {tab['key']: tab for tab in PAGES['leave']['page']['tabs']}

assert item_permitted(tabs['reports'], doctor) is True
assert item_permitted(tabs['reports'], reception) is False
assert item_permitted(tabs['reports'], denied) is False
assert item_permitted(report_tabs['financial'], doctor) is True
assert item_permitted(report_tabs['financial'], reception) is False
assert item_permitted(leave_tabs['new'], reception) is False
assert item_permitted(leave_tabs['new'], doctor) is True
assert item_permitted(leave_tabs['new'], admin) is True

billing_exports = PAGES['reports']['exports']
assert item_permitted(billing_exports['billing'], doctor) is True
assert item_permitted(billing_exports['billing'], reception) is False

# Action permissions.
billing_actions = PAGES['billing']['actions']
rcm_actions = PAGES['rcm']['actions']
assert item_permitted(billing_actions['billing.deposit.receive'],
                      reception) is True
assert item_permitted(billing_actions['billing.deposit.receive'],
                      doctor) is False
assert item_permitted(billing_actions['billing.deposit.refund'],
                      doctor) is False
assert item_permitted(billing_actions['billing.deposit.refund'],
                      reception) is True
assert item_permitted(billing_actions['billing.invoice.payment'],
                      doctor) is False
assert item_permitted(rcm_actions['rcm.response'], reception) is False
assert item_permitted(rcm_actions['rcm.response'], admin) is True
assert item_permitted(rcm_actions['rcm.scrub'], reception) is False
assert item_permitted(rcm_actions['rcm.submit'], reception) is False
assert item_permitted(rcm_actions['rcm.scrub'], admin) is True
assert item_permitted(rcm_actions['rcm.auth.decide'], reception) is False
assert item_permitted(rcm_actions['rcm.auth.decide'], admin) is True
print('OK render-time field, tab, export and action policies match each role')

# ---------------------------------------------------------------------------
# Fixtures for tampered POST checks
# ---------------------------------------------------------------------------
with app.app_context():
    # Unique fixture numbers make the test safe even if an interrupted run
    # left rows behind in the isolated database.
    from uuid import uuid4
    suffix = uuid4().hex[:8].upper()
    patient = Patient(patient_number=f'PT-PERM-P3-{suffix}', first_name='Perm',
                      last_name='Finance', date_of_birth=date(1988, 8, 8),
                      gender='F')
    bill = Billing(
        patient_id=patient.id,
        invoice_number=generate_invoice_number(),
        invoice_date=date.today(),
        due_date=date.today() + timedelta(days=30),
        total_amount=100,
        paid_amount=0,
        payment_status='pending',
        services=[{'code': 'CONS', 'name': 'Consultation',
                   'amount': 100.0, 'quantity': 1, 'total': 100.0}],
    )
    db.session.add_all([patient, bill])
    db.session.flush()
    claim = Claim(claim_number=f'CLM-PERM-P3-{suffix}', patient_id=patient.id,
                  billing_id=bill.id, status='submitted', total_amount=100,
                  approved_amount=0)
    auth = PriorAuthorization(patient_id=patient.id, service_name='MRI',
                              status='pending', amount=500)
    db.session.add_all([claim, auth])
    db.session.commit()
    patient_id, bill_id, claim_id, auth_id = (patient.id, bill.id,
                                              claim.id, auth.id)
    baseline_total = float(bill.total_amount)
    baseline_service = bill.services[0]['name']
    doctor_id = User.query.filter_by(username='doctor').one().id

reception_client = client_for('reception')
doctor_client = client_for('doctor')
admin_client = client_for('admin')
denied_client = client_for('denied')

# 1. A receptionist may create bills/process payment but may not record a
#    claim status, approved amount or denial reason.
post(reception_client, '/q/rcm.overview/action/rcm.response', {
    'claim_id': claim_id, 'status': 'approved',
    'approved_amount': '999', 'denial_reason': 'tampered',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'submitted', claim.status
    assert float(claim.approved_amount) == 0.0, claim.approved_amount
    assert not claim.denial_reason, claim.denial_reason
print('OK receptionist tampered claim response cannot change the claim')

# 2. A receptionist may not decide a prior authorization.
post(reception_client, '/q/rcm.overview/action/rcm.auth.decide', {
    'auth_id': auth_id, 'status': 'approved', 'auth_number': 'TAMPER',
})
with app.app_context():
    auth = db.session.get(PriorAuthorization, auth_id)
    assert auth.status == 'pending', auth.status
    assert not auth.auth_number, auth.auth_number
print('OK receptionist tampered authorization decision is rejected')

# 3. A doctor may view billing but may not edit invoice lines or totals.
post(doctor_client, '/q/financial.billing/action/billing.invoice.update', {
    'bill_id': bill_id, 'invoice_date': '2099-01-01',
    'service_name[]': ['Tampered'], 'service_code[]': ['HACK'],
    'service_quantity[]': ['5'], 'service_amount[]': ['9999'],
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.total_amount) == baseline_total, bill.total_amount
    assert bill.services[0]['name'] == baseline_service, bill.services
    assert bill.invoice_date != date(2099, 1, 1), bill.invoice_date
print('OK doctor tampered invoice edit cannot change lines or total')

# 4. A doctor may view an invoice but may not process a payment.
post(doctor_client, '/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '500', 'payment_method': 'cash',
})
with app.app_context():
    bill = db.session.get(Billing, bill_id)
    assert float(bill.paid_amount) == 0.0, bill.paid_amount
    assert bill.payment_status == 'pending', bill.payment_status
    assert Payment.query.filter_by(bill_id=bill_id).count() == 0
print('OK doctor tampered payment cannot change the bill or ledger')

# 5. A doctor may not receive a deposit (manage_deposits is separate).
post(doctor_client, '/q/financial.billing/action/billing.deposit.receive', {
    'patient_id': patient_id, 'amount': '500', 'method': 'cash',
})
with app.app_context():
    assert Payment.query.filter_by(patient_id=patient_id,
                                   direction='deposit').count() == 0
print('OK doctor tampered deposit receive is rejected')

# 6. A receptionist may not block clinician availability.
post(reception_client, '/q/clinical.leave/action/leave.create', {
    'doctor_id': doctor_id, 'date': '2026-12-10', 'start_time': '10:00',
    'duration_minutes': '60', 'reason': 'tampered',
})
with app.app_context():
    assert Appointment.query.filter_by(status='blocked').count() == 0
print('OK receptionist cannot create a clinician leave block')

# 7. The denied role (User) cannot create an invoice at all.
with app.app_context():
    before_bills = Billing.query.count()
post(denied_client, '/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-12-01',
    'service_name[]': ['Tampered'], 'service_quantity[]': ['1'],
    'service_amount[]': ['100'],
})
with app.app_context():
    assert Billing.query.count() == before_bills
print('OK denied role tampered invoice create writes nothing')

# ---------------------------------------------------------------------------
# Allowed paths still work
# ---------------------------------------------------------------------------
# Admin (all capabilities) can record the claim response.
post(admin_client, '/q/rcm.overview/action/rcm.response', {
    'claim_id': claim_id, 'status': 'approved', 'approved_amount': '50',
})
with app.app_context():
    claim = db.session.get(Claim, claim_id)
    assert claim.status == 'approved', claim.status
    assert float(claim.approved_amount) == 50.0, claim.approved_amount
print('OK admin with manage_claims records the payer response')

# Receptionist with manage_deposits can still receive a deposit.
post(reception_client, '/q/financial.billing/action/billing.deposit.receive', {
    'patient_id': patient_id, 'amount': '200', 'method': 'cash',
})
with app.app_context():
    deposits = Payment.query.filter_by(patient_id=patient_id,
                                       direction='deposit').all()
    assert len(deposits) == 1, deposits
    assert float(deposits[0].amount) == 200.0
print('OK receptionist with manage_deposits receives the deposit')

print('\nFINANCE PERMISSION TESTS PASSED')
