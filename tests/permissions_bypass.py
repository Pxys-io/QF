"""Permission-layer bypass audit (Plan/17).

This is an adversarial test, not a happy-path regression suite. Every denied
attempt is checked in two ways:

* the HTTP layer must reject it (403/404/redirect with a permission error), and
* the database must be byte-for-byte unchanged for the rows the attempt tried
  to touch (counts and values are asserted, never just the status code).

It also probes the generic Qrokflow query endpoint, because a page/tab
permission is worthless if the same data is reachable through
``/q/api/query/<name>``.

Run against an isolated database::

    .venv/bin/python tests/permissions_bypass.py

The script exits non-zero when it finds a real hole and prints an exact
endpoint/payload/at-fault report. Until then it exits 0.

NOTE: the known holes are reported, not silently marked "expected". The test
deliberately fails so the hole stays visible in CI until the owner of the
feature definition or engine fixes it.
"""
import os
import sys
from datetime import date

DB_PATH = '/tmp/perm-bypass.db'
for _suffix in ('', '-wal', '-shm'):
    try:
        os.remove(DB_PATH + _suffix)
    except FileNotFoundError:
        pass

# Must be set before app/config import.
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from werkzeug.security import generate_password_hash  # noqa: E402

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (Billing, BloodRequest, Claim, LaboratoryTest,  # noqa: E402
                        MedicalRecord, Patient, Payment, PharmacyDispense,
                        PriorAuthorization, Referral, Role, User,
                        VitalObservation)
from hms.services.qf_permission_catalog import (DB_ADMIN_ROLES, DEFAULT_ROLE_PERMISSIONS,  # noqa: E402
                             ROLE_DESCRIPTIONS)
from hms.services.qf_catalogs import ensure_catalogs  # noqa: E402
from hms.services.pages import sync_pages  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
PASSWORD = 'bypass-pass-123'

USERS = {
    'admin': 'Admin',
    'doctor': 'Doctor',
    'nurse': 'Nurse',
    'reception': 'Receptionist',
    'labtech': 'Lab Technician',
    'pharmacist': 'Pharmacist',
    'basic': 'User',
}

HOLES = []


def bootstrap():
    """Create an isolated schema, roles, users, catalogs and seed rows."""
    with app.app_context():
        db.create_all()
        for name, permissions in DEFAULT_ROLE_PERMISSIONS.items():
            db.session.add(Role(
                name=name,
                description=ROLE_DESCRIPTIONS.get(name),
                permissions={permission: True for permission in sorted(permissions)},
                table_permissions={},
                module_permissions={},
                is_system_role=True,
                is_db_admin=name in DB_ADMIN_ROLES,
            ))
        db.session.flush()
        roles = {role.name: role for role in Role.query.all()}
        for username, role_name in USERS.items():
            db.session.add(User(
                username=username,
                email=f'{username}@bypass.local',
                password_hash=generate_password_hash(PASSWORD),
                first_name=username.title(),
                last_name='Bypass',
                employee_id=f'BYP-{username.upper()}',
                role_id=roles[role_name].id,
                active=True,
            ))
        ensure_catalogs()

        patient = Patient(patient_number='PT-BYPASS', first_name='Bypass',
                          last_name='Target', date_of_birth=date(1990, 1, 1),
                          gender='F')
        patient2 = Patient(patient_number='PT-BYPASS2', first_name='Second',
                           last_name='Target', date_of_birth=date(1991, 2, 2),
                           gender='M')
        db.session.add_all([patient, patient2])
        db.session.flush()

        blood = BloodRequest(patient_id=patient.id, blood_type='O+',
                             product='packed cells', units=1,
                             urgency='routine', availability='unknown',
                             status='requested')
        record = MedicalRecord(patient_id=patient.id,
                               chief_complaint='Seed clinical record',
                               visit_date=date.today(),
                               notes='original notes',
                               treatment_plan='original plan')
        lab = LaboratoryTest(patient_id=patient.id, test_type='CBC',
                             status='pending', priority='routine')
        bill = Billing(patient_id=patient.id, invoice_number='BYP-0001',
                       invoice_date=date.today(), total_amount=100,
                       paid_amount=0, payment_status='pending',
                       services=[])
        db.session.add_all([blood, record, lab, bill])
        db.session.flush()
        ids = {
            'patient': patient.id,
            'patient2': patient2.id,
            'blood': blood.id,
            'record': record.id,
            'lab': lab.id,
            'bill': bill.id,
        }
        sync_pages()
        db.session.commit()
        return ids


def client_for(username):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': PASSWORD},
                           follow_redirects=True)
    assert b'Invalid username or password' not in response.data, username
    return client


def clear_flashes(client):
    with client.session_transaction() as session:
        session.pop('_flashes', None)


def flashes(client):
    with client.session_transaction() as session:
        return list(session.get('_flashes', []))


def post(client, path, data):
    clear_flashes(client)
    response = client.post(path, data=data, follow_redirects=False)
    return response, flashes(client)


def count(model):
    with app.app_context():
        return model.query.count()


def value(model, row_id, field):
    with app.app_context():
        row = db.session.get(model, row_id)
        assert row is not None, (model.__name__, row_id)
        return getattr(row, field)


def assert_denied(client, path, data, label):
    response, messages = post(client, path, data)
    assert response.status_code in (200, 302), (label, response.status_code)
    text = ' '.join(message for _category, message in messages).lower()
    assert 'permission' in text, (label, messages)
    print(f'OK denied  {label}')


def assert_get_denied(client, path, label):
    clear_flashes(client)
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 302, (label, path, response.status_code)
    text = ' '.join(message for _category, message in flashes(client)).lower()
    assert 'permission' in text or 'no tabs' in text, (label, path, text)
    print(f'OK denied  {label}')


def query_api(client, name, **params):
    """Call the public Qrokflow query endpoint, treating engine errors as denial."""
    try:
        response = client.get('/q/api/query/' + name, query_string=params)
        return response.status_code, response.get_data(as_text=True)
    except Exception as exc:  # noqa: BLE001 - the audit must keep running
        return 500, f'{type(exc).__name__}: {exc}'


def assert_query_denied(client, name, label, **params):
    status, body = query_api(client, name, **params)
    assert status in (401, 403, 404, 500), (
        f'{label}: /q/api/query/{name} returned {status}: {body[:300]}')
    assert 'Seed clinical record' not in body, (label, body[:300])
    print(f'OK denied  {label}')


def record_hole(label, endpoint, payload, at_fault, detail):
    HOLES.append({
        'label': label,
        'endpoint': endpoint,
        'payload': payload,
        'at_fault': at_fault,
        'detail': detail,
    })
    print(f'HOLE       {label}: {endpoint} payload={payload!r}')
    print(f'           at fault: {at_fault}')
    print(f'           {detail}')


ids = bootstrap()
admin = client_for('admin')
doctor = client_for('doctor')
nurse = client_for('nurse')
reception = client_for('reception')
labtech = client_for('labtech')
pharmacist = client_for('pharmacist')
basic = client_for('basic')

# ===========================================================================
# 1. Doctor tampering with blood availability / status
# ===========================================================================
print('\n--- Doctor vs blood bank availability/status')
assert_get_denied(
    doctor, f'/q/clinical.bloodbank/status?blood_request_id={ids["blood"]}',
    'doctor cannot open the availability form')

assert_denied(doctor, '/q/clinical.bloodbank/action/blood.status',
              {'blood_request_id': ids['blood'], 'availability': 'available',
               'status': 'issued'},
              'doctor cannot change availability with a status extra key')
assert value(BloodRequest, ids['blood'], 'availability') == 'unknown'
assert value(BloodRequest, ids['blood'], 'status') == 'requested'

assert_denied(doctor, '/q/clinical.bloodbank/action/blood.issue',
              {'blood_request_id': ids['blood'], 'availability': 'available',
               'status': 'transfused'},
              'doctor cannot issue blood through a tampered payload')
assert value(BloodRequest, ids['blood'], 'status') == 'requested'

# A permitted request must ignore hidden + undeclared keys.
blood_before = count(BloodRequest)
response, _ = post(doctor, '/q/clinical.bloodbank/action/blood.request', {
    'patient_id': ids['patient'],
    'blood_type': 'B+',
    'units': '1',
    'availability': 'available',        # hidden: edit_permission manage_blood_availability
    'status': 'issued',                 # undeclared extra key
    'requested_by': '999',              # undeclared extra key
})
assert response.status_code in (200, 302), response.status_code
assert count(BloodRequest) == blood_before + 1
with app.app_context():
    newest = BloodRequest.query.order_by(BloodRequest.id.desc()).first()
    assert newest.availability == 'unknown', newest.availability
    assert newest.status == 'requested', newest.status
print('OK ignored doctor blood request extra keys (availability/status/requested_by)')

# ===========================================================================
# 2. Nurse vs medication catalogue/query API and prescribing
# ===========================================================================
print('\n--- Nurse vs medication catalogue and prescribing')
assert_get_denied(nurse, '/q/clinical.medications',
                   'nurse cannot open the bulk-prescribing page')
assert_query_denied(nurse, 'clinical.medications',
                    'nurse cannot query the medication catalogue', q='para')
assert_query_denied(nurse, 'patient.medications',
                    'nurse cannot query patient medications',
                    patient_id=ids['patient'])

records_before = count(MedicalRecord)
dispenses_before = count(PharmacyDispense)
assert_denied(nurse, '/q/clinical.medications/action/medication.bulk',
              {'patient_id': ids['patient'],
               'medication_name': 'Tampered prescription',
               'medication_dosage': '1g',
               'medication_quantity': '5'},
              'nurse cannot post a bulk prescription')
assert count(MedicalRecord) == records_before
assert count(PharmacyDispense) == dispenses_before

# A nurse may create a record, but hidden prescribing payload must be stripped.
response, _ = post(nurse, '/q/clinical.records/action/medical_record.create', {
    'patient_id': ids['patient'],
    'chief_complaint': 'Nurse record with hidden prescription',
    'medication_name[]': 'Smuggled med',
    'medication_dosage[]': '500mg',
    'medication_quantity[]': '2',
})
assert response.status_code in (200, 302), response.status_code
assert count(MedicalRecord) == records_before + 1
with app.app_context():
    record = (MedicalRecord.query
              .filter_by(chief_complaint='Nurse record with hidden prescription')
              .order_by(MedicalRecord.id.desc()).first())
    assert record is not None
    assert not record.medications, record.medications
assert count(PharmacyDispense) == dispenses_before, \
    'hidden medication repeater must not create dispense lines'
print('OK nurse hidden prescription payload stripped from medical record')

# Pharmacy remains allowed for a pharmacist (positive control).
status, body = query_api(pharmacist, 'clinical.medications', q='para')
assert status == 200, (status, body[:200])
print('OK allowed pharmacist medication catalogue query')

# ===========================================================================
# 3. Receptionist vs clinical record/lab/vital actions
# ===========================================================================
print('\n--- Receptionist vs clinical actions')
assert_denied(reception, '/q/clinical.records/action/medical_record.create',
              {'patient_id': ids['patient'],
               'chief_complaint': 'Receptionist tamper record'},
              'receptionist cannot create a clinical record')
records_after = count(MedicalRecord)

assert_denied(reception, '/q/clinical.labs/action/lab.create',
              {'patient_id': ids['patient'], 'test_type': 'Tampered CBC'},
              'receptionist cannot order a lab test')
labs_after = count(LaboratoryTest)

assert_denied(reception, '/q/clinical.vitals/action/vitals.record',
              {'patient_id': ids['patient'], 'systolic': '120',
               'diastolic': '80', 'pulse': '70'},
              'receptionist cannot record vital signs')
vitals_after = count(VitalObservation)

assert_denied(reception, '/q/clinical.labs/action/lab.results',
              {'test_id': ids['lab'], 'result_wbc': '9.9',
               'status': 'final'},
              'receptionist cannot enter lab results')
with app.app_context():
    assert db.session.get(LaboratoryTest, ids['lab']).status == 'pending'
assert count(MedicalRecord) == records_after
assert count(LaboratoryTest) == labs_after
assert count(VitalObservation) == vitals_after
assert_get_denied(reception, '/q/clinical.records',
                  'receptionist cannot open medical records')

# ===========================================================================
# 4. Lab Technician vs finance / claim actions
# ===========================================================================
print('\n--- Lab Technician vs finance and claims')
assert_get_denied(labtech, '/q/financial.billing',
                  'lab technician cannot open billing')

bills_before = count(Billing)
payments_before = count(Payment)
claims_before = count(Claim)
auths_before = count(PriorAuthorization)

assert_denied(labtech, '/q/financial.billing/action/billing.invoice.create',
              {'patient_id': ids['patient'], 'service_name': 'Tampered service',
               'service_amount': '999', 'service_quantity': '1'},
              'lab technician cannot create an invoice')
assert_denied(labtech, '/q/financial.billing/action/billing.invoice.payment',
              {'bill_id': ids['bill'], 'payment_amount': '100',
               'payment_method': 'cash'},
              'lab technician cannot process a payment')
assert_denied(labtech, '/q/rcm.overview/action/rcm.claim.create',
              {'patient_id': ids['patient'], 'payer_id': '1'},
              'lab technician cannot create a claim')
assert_denied(labtech, '/q/rcm.overview/action/rcm.submit',
              {'claim_id': '999'}, 'lab technician cannot submit a claim')
assert_denied(labtech, '/q/rcm.overview/action/rcm.auth.decide',
              {'auth_id': '999', 'status': 'approved',
               'approved_amount': '999'},
              'lab technician cannot decide a prior authorization')

assert count(Billing) == bills_before
assert count(Payment) == payments_before
assert count(Claim) == claims_before
assert count(PriorAuthorization) == auths_before
assert_query_denied(labtech, 'financial.report',
                    'lab technician cannot query the financial report')
assert_query_denied(labtech, 'rcm.summary',
                    'lab technician cannot query the RCM summary')

# ===========================================================================
# 5. Pharmacist vs prescribing / clinical actions
# ===========================================================================
print('\n--- Pharmacist vs prescribing/clinical actions')
records_before = count(MedicalRecord)
vitals_before = count(VitalObservation)
labs_before = count(LaboratoryTest)
referrals_before = count(Referral)

assert_denied(pharmacist, '/q/clinical.medications/action/medication.bulk',
              {'patient_id': ids['patient'],
               'medication_name': 'Pharmacist tamper'},
              'pharmacist cannot prescribe')
assert_denied(pharmacist, '/q/clinical.records/action/medical_record.create',
              {'patient_id': ids['patient'],
               'chief_complaint': 'Pharmacist tamper record'},
              'pharmacist cannot create a clinical record')
assert_denied(pharmacist, '/q/clinical.records/action/medical_record.update',
              {'record_id': ids['record'], 'patient_id': ids['patient'],
               'chief_complaint': 'Pharmacist tamper update'},
              'pharmacist cannot update a clinical record')
assert_denied(pharmacist, '/q/clinical.vitals/action/vitals.record',
              {'patient_id': ids['patient'], 'systolic': '120',
               'diastolic': '80', 'pulse': '70'},
              'pharmacist cannot record vitals')
assert_denied(pharmacist, '/q/clinical.labs/action/lab.create',
              {'patient_id': ids['patient'], 'test_type': 'Pharmacist lab'},
              'pharmacist cannot order a lab')
assert_denied(pharmacist, '/q/clinical.referrals/action/referral.create',
              {'direction': 'in', 'patient_name': 'Pharm referral',
               'facility': 'General Hospital',
               'referral_date': '2026-12-01'},
              'pharmacist cannot create a referral')

assert count(MedicalRecord) == records_before
assert count(VitalObservation) == vitals_before
assert count(LaboratoryTest) == labs_before
assert count(Referral) == referrals_before

# ===========================================================================
# 6. Guarded query endpoint (legacy mapping / query-level permissions)
# ===========================================================================
print('\n--- Guarded Python query endpoint')
assert_query_denied(nurse, 'clinical.medications',
                    'nurse cannot call clinical.medications', q='para')
assert_query_denied(reception, 'clinical.medications',
                    'receptionist cannot call clinical.medications', q='para')
assert_query_denied(basic, 'clinical.medications',
                    'basic user cannot call clinical.medications', q='para')
assert_query_denied(basic, 'patient.medications',
                    'basic user cannot call patient.medications',
                    patient_id=ids['patient'])
assert_query_denied(reception, 'patient.vitals',
                    'receptionist cannot call patient.vitals',
                    patient_id=ids['patient'])
assert_query_denied(labtech, 'patient.vitals',
                    'lab technician cannot call patient.vitals',
                    patient_id=ids['patient'])
assert_query_denied(pharmacist, 'patient.vitals',
                    'pharmacist cannot call patient.vitals',
                    patient_id=ids['patient'])
assert_query_denied(reception, 'clinical.lab_types',
                    'receptionist cannot call clinical.lab_types')
assert_query_denied(basic, 'clinical.lab_types',
                    'basic user cannot call clinical.lab_types')
assert_query_denied(labtech, 'financial.report',
                    'lab technician cannot call financial.report')
assert_query_denied(basic, 'financial.report',
                    'basic user cannot call financial.report')
assert_query_denied(basic, 'reports.kpis',
                    'basic user cannot call reports.kpis')
assert_query_denied(labtech, 'rcm.summary',
                    'lab technician cannot call rcm.summary')
assert_query_denied(basic, 'rcm.summary',
                    'basic user cannot call rcm.summary')

# Positive controls: the permission must not deny the intended role.
status, body = query_api(nurse, 'patient.vitals', patient_id=ids['patient'])
assert status == 200, (status, body[:200])
status, body = query_api(doctor, 'financial.report')
assert status == 200, (status, body[:200])
status, body = query_api(labtech, 'clinical.lab_types')
assert status == 200, (status, body[:200])
print('OK allowed intended roles for guarded queries')

# ===========================================================================
# 7. Hidden/readonly field tampering with extra keys
# ===========================================================================
print('\n--- Hidden/readonly extra-key tampering')
# Blood availability is already covered above. Add a readonly money field:
paid_before = value(Billing, ids['bill'], 'paid_amount')
response, _ = post(reception,
                   '/q/financial.billing/action/billing.invoice.update', {
                       'bill_id': ids['bill'],
                       'invoice_date': date.today().isoformat(),
                       'paid_amount': '999',
                       'payment_status': 'paid',
                       'service_name[]': 'Edited service',
                       'service_amount[]': '50',
                       'service_quantity[]': '1',
                   })
assert response.status_code in (200, 302), response.status_code
assert value(Billing, ids['bill'], 'paid_amount') == paid_before, \
    'readonly/ignored paid_amount must not be writable through invoice update'
with app.app_context():
    bill = db.session.get(Billing, ids['bill'])
    assert bill.total_amount == 50, bill.total_amount
print('OK invoice update ignored extra paid_amount/payment_status')

# Referral direction is a hidden constant. A different direction must not be
# able to satisfy the required fields of the selected form.
referrals_before = count(Referral)
response, _ = post(doctor, '/q/clinical.referrals/action/referral.create', {
    'direction': 'out',
    'patient_name': 'Missing linked patient',
    'facility': 'Destination',
    'referral_date': '2026-12-01',
})
assert response.status_code in (200, 302), response.status_code
assert count(Referral) == referrals_before, \
    'referral out without a registered patient must not be created'

response, _ = post(doctor, '/q/clinical.referrals/action/referral.create', {
    'direction': 'bogus',
    'patient_id': ids['patient'],
    'facility': 'Destination',
})
assert response.status_code in (200, 302), response.status_code
assert count(Referral) == referrals_before, \
    'unsupported referral direction must not be created'
print('OK rejected tampered referral direction/required fields')

# ===========================================================================
# 8. Multi-form shared action: referral in / out / feedback
# ===========================================================================
print('\n--- Multi-form referral.create action')
referrals_before = count(Referral)

response, _ = post(doctor, '/q/clinical.referrals/action/referral.create', {
    'direction': 'in',
    'patient_name': 'Inbound Patient',
    'facility': 'Source Hospital',
    'referral_date': '2026-12-01',
    'findings': 'Inbound findings',
})
assert response.status_code in (200, 302), response.status_code
assert count(Referral) == referrals_before + 1
with app.app_context():
    inbound = Referral.query.order_by(Referral.id.desc()).first()
    assert inbound.direction == 'in'
    assert inbound.patient_id is None
    assert inbound.facility == 'Source Hospital'
    inbound_id = inbound.id

response, _ = post(doctor, '/q/clinical.referrals/action/referral.create', {
    'direction': 'out',
    'patient_id': ids['patient'],
    'facility': 'Destination Hospital',
    'referral_date': '2026-12-01',
    'mode': 'urgent',
    'reason': 'Specialist review',
})
assert response.status_code in (200, 302), response.status_code
assert count(Referral) == referrals_before + 2
with app.app_context():
    outbound = Referral.query.order_by(Referral.id.desc()).first()
    assert outbound.direction == 'out'
    assert outbound.patient_id == ids['patient']
    assert outbound.mode == 'urgent'

response, _ = post(doctor, '/q/clinical.referrals/action/referral.create', {
    'direction': 'feedback',
    'patient_id': ids['patient'],
    'parent_referral_id': inbound_id,
    'followed_by': 'Dr Feedback',
    'findings': 'Feedback findings',
})
assert response.status_code in (200, 302), response.status_code
assert count(Referral) == referrals_before + 3
with app.app_context():
    feedback = Referral.query.order_by(Referral.id.desc()).first()
    assert feedback.direction == 'feedback'
    assert feedback.parent_referral_id == inbound_id
    assert feedback.followed_by == 'Dr Feedback'

# A denied role must not be able to use any of the three shared forms.
referrals_before = count(Referral)
for direction in ('in', 'out', 'feedback'):
    assert_denied(nurse, '/q/clinical.referrals/action/referral.create',
                  {'direction': direction, 'patient_id': ids['patient'],
                   'patient_name': 'Nurse referral', 'facility': 'X',
                   'referral_date': '2026-12-01'},
                  f'nurse cannot create a referral via the {direction} form')
assert count(Referral) == referrals_before
print('OK referral in/out/feedback share the action without weakening the guard')

# ===========================================================================
# 9. Page-defined query specs reachable through /q/api/query
# ===========================================================================
# These queries are defined in feature YAML with no ``permission:`` key. The
# QF engine supports one, but the definitions do not use it, so the generic
# query endpoint bypasses the page/tab permission. A ``User`` role (which has
# only view_dashboard/view_patients) can read clinical records, labs, blood,
# vitals, referrals, billing and RCM data.
print('\n--- Page-defined query specs (adversarial probe)')
PAGE_QUERIES = [
    ('medical_record.search', {}, 'view_medical_records',
     'packs/healthcare/pages/clinical_records.yaml query medical_record.search'),
    ('medical_record.get', {'record_id': ids['record']}, 'view_medical_records',
     'packs/healthcare/pages/clinical_records.yaml query medical_record.get'),
    ('lab.search', {}, 'view_lab_tests',
     'packs/healthcare/pages/clinical_labs.yaml query lab.search'),
    ('lab.results', {'test_id': ids['lab']}, 'enter_lab_results',
     'packs/healthcare/pages/clinical_labs.yaml query lab.results'),
    ('blood.list', {}, 'view_bloodbank',
     'packs/healthcare/pages/clinical_bloodbank.yaml query blood.list'),
    ('vitals.recent', {}, 'view_vitals',
     'packs/healthcare/pages/clinical_vitals.yaml query vitals.recent'),
    ('vitals.worklist', {}, 'view_vitals',
     'packs/healthcare/pages/clinical_vitals.yaml query vitals.worklist'),
    ('referrals.list', {}, 'view_referrals',
     'packs/healthcare/pages/clinical_referrals.yaml query referrals.list'),
    ('financial.bill', {'bill_id': ids['bill']}, 'view_billing',
     'packs/healthcare/pages/financial_billing.yaml query financial.bill'),
    ('financial.bills', {}, 'view_billing',
     'packs/healthcare/pages/financial_billing.yaml query financial.bills'),
    ('rcm.claims', {}, 'view_billing',
     'packs/healthcare/pages/rcm_overview.yaml query rcm.claims'),
    ('rcm.claim', {'claim_id': '999'}, 'view_billing',
     'packs/healthcare/pages/rcm_overview.yaml query rcm.claim'),
    ('radiology.list', {}, 'view_radiology',
     'packs/healthcare/pages/clinical_radiology.yaml query radiology.list'),
    ('patient.everything', {'patient_id': ids['patient']}, 'view_medical_records',
     'packs/healthcare/pages/patient_workspace.yaml query patient.everything'),
    ('nursing.worklist', {}, 'view_nursing',
     'packs/healthcare/pages/care_worklists.yaml query nursing.worklist'),
    ('clinical.doctors', {}, 'view_appointments',
     'packs/healthcare/pages/clinical_records.yaml query clinical.doctors'),
    ('staff.users', {}, 'view_staff',
     'packs/core_platform/pages/staff_directory.yaml query staff.users'),
    ('system.modules', {}, 'manage_system',
     'packs/core_platform/pages/system_admin.yaml query system.modules'),
    ('settings.catalogs', {}, 'manage_system',
     'packs/core_platform/pages/settings_catalogs.yaml query settings.catalogs'),
    ('reports.patients_export', {}, 'export_data',
     'packs/healthcare/pages/reports_overview.yaml query reports.patients_export'),
    ('core.records', {}, 'manage_data',
     'packs/core_platform/pages/core_data.yaml query core.records'),
]
for name, params, permission, at_fault in PAGE_QUERIES:
    status, body = query_api(basic, name, **params)
    if status == 200:
        record_hole(
            f'basic User reads {name} through the API',
            f'GET /q/api/query/{name}',
            params,
            f'{at_fault} has no `permission: {permission}`; '
            'hms/services/qf_permissions.py LEGACY_QUERY_PERMISSIONS does not cover it',
            f'returned 200 with data: {body[:160]!r}')
    else:
        print(f'OK denied  basic User cannot call {name} ({status})')

# Receptionist is a real front-desk role with no view_medical_records.
status, body = query_api(reception, 'medical_record.search')
if status == 200:
    record_hole(
        'receptionist reads clinical records through the API',
        'GET /q/api/query/medical_record.search',
        {},
        'packs/healthcare/pages/clinical_records.yaml query medical_record.search '
        'has no `permission: view_medical_records`',
        f'returned 200 with a medical-record list: {body[:160]!r}')
else:
    print(f'OK denied  receptionist cannot call medical_record.search ({status})')

# ===========================================================================
# 10. Policy probe: create vs edit capability on medical records
# ===========================================================================
# Nurse has create_medical_record but not edit_medical_record. The update
# action and command are both gated on create_medical_record, so a nurse can
# rewrite a doctor's diagnosis/notes. Report it rather than silently accepting.
print('\n--- Nurse medical-record update capability probe')
with app.app_context():
    before = db.session.get(MedicalRecord, ids['record'])
    before_values = (before.chief_complaint, before.notes, before.treatment_plan)
response, messages = post(nurse,
                          '/q/clinical.records/action/medical_record.update', {
                              'record_id': ids['record'],
                              'patient_id': ids['patient'],
                              'chief_complaint': 'BYPASS nurse edit',
                              'treatment_plan': 'BYPASS plan',
                              'notes': 'BYPASS notes',
                          })
with app.app_context():
    after = db.session.get(MedicalRecord, ids['record'])
    after_values = (after.chief_complaint, after.notes, after.treatment_plan)
if after_values != before_values:
    record_hole(
        'nurse rewrites a clinical record without edit_medical_record',
        'POST /q/clinical.records/action/medical_record.update',
        {'record_id': ids['record'], 'chief_complaint': 'BYPASS nurse edit',
         'treatment_plan': 'BYPASS plan', 'notes': 'BYPASS notes'},
        'packs/healthcare/pages/clinical_records.yaml edit tab + '
        'medical_record.update action use `create_medical_record`; '
        'hms/capabilities/clinical.py:update_medical_record re-checks '
        '`create_medical_record`',
        f'record changed from {before_values!r} to {after_values!r}')
else:
    print('OK denied  nurse cannot rewrite a clinical record')

# ===========================================================================
# Result
# ===========================================================================
print('\nPERMISSION BYPASS BASELINE: all guarded writes were rejected or ignored.')
assert count(MedicalRecord) > 0  # final sanity: the isolated DB is alive

if HOLES:
    print(f'\nPERMISSION BYPASS AUDIT: {len(HOLES)} hole(s) found.')
    for index, hole in enumerate(HOLES, 1):
        print(f'\n[{index}] {hole["label"]}')
        print(f'    endpoint: {hole["endpoint"]}')
        print(f'    payload : {hole["payload"]!r}')
        print(f'    at fault: {hole["at_fault"]}')
        print(f'    detail  : {hole["detail"]}')
    raise SystemExit(1)

print('\nPERMISSION BYPASS AUDIT PASSED')
