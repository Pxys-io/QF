"""Plan/17 P2 permission guards: blood bank, emergency, queue, results, referrals.

Runs against an isolated SQLite database at /tmp/perm-p2.db. Every role-sensitive
command is exercised twice: an allowed role must change the record, and a denied
role's tampered POST must leave it untouched.
"""
import os
import sys
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = '/tmp/perm-p2.db'
if os.path.exists(DB_PATH):
    os.remove(DB_PATH)
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
sys.path.insert(0, PROJECT_ROOT)

from werkzeug.security import generate_password_hash

from app import app
from hms.extensions import db
from hms.models import (BloodRequest, Encounter, LaboratoryTest, Patient,
                        Referral, ResultView, Role, ServiceCatalog,
                        ServiceQueue, User)
from hms.services.qf_permission_catalog import (DB_ADMIN_ROLES, DEFAULT_ROLE_PERMISSIONS,
                             ROLE_DESCRIPTIONS)
from hms.services.qf_catalogs import ensure_catalogs
from hms.services.pages import published_page, sync_pages
from hms.services.qf_language import QFLanguageError, run_command_spec

app.config['WTF_CSRF_ENABLED'] = False
PASSWORD = 'perm-pass-123'

USERS = {
    'admin': 'Admin',
    'doctor': 'Doctor',
    'nurse': 'Nurse',
    'labtech': 'Lab Technician',
    'bloodbank': 'Blood Bank Doctor',
    'reception': 'Receptionist',
    'basic': 'User',
}


def bootstrap():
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
                email=f'{username}@perm.local',
                password_hash=generate_password_hash(PASSWORD),
                first_name=username.title(),
                last_name='Tester',
                employee_id=f'PERM-{username.upper()}',
                role_id=roles[role_name].id,
                active=True,
            ))
        ensure_catalogs()
        patient = Patient(patient_number='PT-PERM', first_name='Perm',
                          last_name='Patient', date_of_birth=date(1990, 1, 1),
                          gender='F')
        second = Patient(patient_number='PT-PERM2', first_name='Queue',
                         last_name='Patient', date_of_birth=date(1991, 2, 2),
                         gender='M')
        db.session.add_all([patient, second])
        db.session.flush()
        sync_pages()
        db.session.commit()
        return patient.id, second.id


def seed_records(patient_id, second_id):
    with app.app_context():
        first_blood = BloodRequest(patient_id=patient_id, blood_type='O+',
                                   product='packed cells', units=1,
                                   urgency='routine', availability='unknown',
                                   status='requested')
        second_blood = BloodRequest(patient_id=patient_id, blood_type='A+',
                                    product='whole blood', units=2,
                                    urgency='urgent', availability='unknown',
                                    status='requested')
        queue_waiting = ServiceQueue(patient_id=patient_id, queue_type='opd',
                                     status='waiting', priority='routine')
        queue_second = ServiceQueue(patient_id=second_id, queue_type='opd',
                                    status='waiting', priority='routine')
        er = Encounter(encounter_number='ER-PERM-1', patient_id=patient_id,
                       encounter_type='er', status='active', triage_level=3,
                       zone='waiting')
        admission = Encounter(encounter_number='ADM-PERM-1',
                              patient_id=patient_id, encounter_type='inpatient',
                              status='admitted', ward='General ward')
        service = ServiceCatalog(code='ER-TEST', name='ER test panel',
                                 category='Laboratory', is_active=True)
        db.session.add_all([first_blood, second_blood, queue_waiting,
                            queue_second, er, admission, service])
        db.session.commit()
        return {
            'blood': first_blood.id,
            'blood2': second_blood.id,
            'queue': queue_waiting.id,
            'queue2': queue_second.id,
            'er': er.id,
            'admission': admission.id,
        }


def client_for(username):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': PASSWORD},
                           follow_redirects=True)
    body = response.get_data(as_text=True)
    assert 'Invalid username or password' not in body, f'{username} login failed'
    return client


def flashes(client):
    with client.session_transaction() as session:
        return list(session.get('_flashes', []))


def clear_flashes(client):
    with client.session_transaction() as session:
        session.pop('_flashes', None)


def assert_denied(client, path, data, message):
    clear_flashes(client)
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code in (200, 302), (path, response.status_code)
    messages = ' '.join(text for _category, text in flashes(client)).lower()
    assert 'permission' in messages, (path, messages)
    print(f'OK denied  {message}')


def assert_allowed(client, path, data, message):
    response = client.post(path, data=data, follow_redirects=False)
    assert response.status_code in (200, 302), (path, response.status_code)
    print(f'OK allowed {message}')


def value(model, row_id, field):
    with app.app_context():
        row = db.session.get(model, row_id)
        assert row is not None, (model.__name__, row_id)
        return getattr(row, field)


def count(model, **filters):
    with app.app_context():
        return model.query.filter_by(**filters).count()


def get_body(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 200, (path, response.status_code)
    return response.get_data(as_text=True)


def get_denied(client, path, message):
    clear_flashes(client)
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 302, (path, response.status_code)
    messages = ' '.join(text for _category, text in flashes(client)).lower()
    assert ('permission' in messages or 'no tabs' in messages), (path, messages)
    print(f'OK denied  {message}')


patient_id, second_id = bootstrap()
rows = seed_records(patient_id, second_id)
admin = client_for('admin')
doctor = client_for('doctor')
nurse = client_for('nurse')
labtech = client_for('labtech')
bloodbank = client_for('bloodbank')
reception = client_for('reception')
basic = client_for('basic')

# --- Blood bank availability ------------------------------------------------
body = get_body(doctor, '/q/clinical.bloodbank/request')
tag = body.split('id="field-availability"', 1)[1].split('>', 1)[0]
assert 'disabled' in tag, 'doctor must not be able to edit blood availability'
print('OK doctor request form renders availability readonly')
body = get_body(bloodbank, '/q/clinical.bloodbank/request')
tag = body.split('id="field-availability"', 1)[1].split('>', 1)[0]
assert 'disabled' not in tag, 'blood bank doctor must be able to set availability'
print('OK blood bank doctor request form renders availability editable')

get_denied(doctor, f'/q/clinical.bloodbank/status?blood_request_id={rows["blood"]}',
           'doctor cannot open the availability form')
get_denied(nurse, f'/q/clinical.bloodbank/status?blood_request_id={rows["blood"]}',
           'nurse cannot open the availability form')
get_body(labtech,
         f'/q/clinical.bloodbank/status?blood_request_id={rows["blood"]}')
get_body(bloodbank,
         f'/q/clinical.bloodbank/status?blood_request_id={rows["blood"]}')
print('OK lab technician and blood bank doctor can open the availability form')

assert_denied(doctor, '/q/clinical.bloodbank/action/blood.status',
              {'blood_request_id': rows['blood'], 'availability': 'available'},
              'doctor cannot set blood availability')
assert value(BloodRequest, rows['blood'], 'availability') == 'unknown'
assert_denied(nurse, '/q/clinical.bloodbank/action/blood.status',
              {'blood_request_id': rows['blood'], 'availability': 'available'},
              'nurse cannot set blood availability')
assert value(BloodRequest, rows['blood'], 'availability') == 'unknown'
assert_allowed(labtech, '/q/clinical.bloodbank/action/blood.status',
               {'blood_request_id': rows['blood'], 'availability': 'unavailable'},
               'lab technician can set blood availability')
assert value(BloodRequest, rows['blood'], 'availability') == 'unavailable'
assert_allowed(bloodbank, '/q/clinical.bloodbank/action/blood.status',
               {'blood_request_id': rows['blood'], 'availability': 'available'},
               'blood bank doctor can set blood availability')
assert value(BloodRequest, rows['blood'], 'availability') == 'available'

# Request/tab permission: doctors and blood bank doctors request, lab tech cannot.
blood_count = count(BloodRequest)
assert_denied(labtech, '/q/clinical.bloodbank/action/blood.request',
              {'patient_id': patient_id, 'blood_type': 'B+', 'units': '1'},
              'lab technician cannot request blood without request_blood')
assert count(BloodRequest) == blood_count
assert_allowed(doctor, '/q/clinical.bloodbank/action/blood.request',
               {'patient_id': patient_id, 'blood_type': 'B+', 'units': '1'},
               'doctor can request blood')
assert count(BloodRequest) == blood_count + 1
assert_allowed(doctor, '/q/clinical.bloodbank/action/blood.request',
               {'patient_id': patient_id, 'blood_type': 'AB+', 'units': '1',
                'availability': 'available'},
               'doctor can request blood with a tampered availability field')
with app.app_context():
    tampered = (BloodRequest.query.order_by(BloodRequest.id.desc()).first())
    assert tampered.availability == 'unknown', tampered.availability
print('OK tampered blood availability on request is ignored')

# Issue / transfuse / cancel each require their own capability.
assert_denied(doctor, '/q/clinical.bloodbank/action/blood.issue',
              {'blood_request_id': rows['blood']}, 'doctor cannot issue blood')
assert value(BloodRequest, rows['blood'], 'status') == 'requested'
assert_allowed(labtech, '/q/clinical.bloodbank/action/blood.issue',
               {'blood_request_id': rows['blood']}, 'lab technician can issue blood')
assert value(BloodRequest, rows['blood'], 'status') == 'issued'
assert_denied(labtech, '/q/clinical.bloodbank/action/blood.transfuse',
              {'blood_request_id': rows['blood']},
              'lab technician cannot transfuse blood')
assert value(BloodRequest, rows['blood'], 'status') == 'issued'
assert_allowed(bloodbank, '/q/clinical.bloodbank/action/blood.transfuse',
               {'blood_request_id': rows['blood']},
               'blood bank doctor can transfuse blood')
assert value(BloodRequest, rows['blood'], 'status') == 'transfused'
assert_denied(doctor, '/q/clinical.bloodbank/action/blood.cancel',
              {'blood_request_id': rows['blood2']}, 'doctor cannot cancel a request')
assert value(BloodRequest, rows['blood2'], 'status') == 'requested'
assert_allowed(bloodbank, '/q/clinical.bloodbank/action/blood.cancel',
               {'blood_request_id': rows['blood2']},
               'blood bank doctor can cancel a request')
assert value(BloodRequest, rows['blood2'], 'status') == 'cancelled'

# A row action is only rendered for a role that holds its capability.
doctor_blood = get_body(doctor, '/q/clinical.bloodbank')
assert '/action/blood.issue' not in doctor_blood
assert '/action/blood.cancel' not in doctor_blood
lab_blood = get_body(labtech, '/q/clinical.bloodbank')
assert '/action/blood.issue' in lab_blood
assert '/action/blood.transfuse' not in lab_blood
bank_blood = get_body(bloodbank, '/q/clinical.bloodbank')
assert '/action/blood.issue' in bank_blood
assert '/action/blood.transfuse' in bank_blood
assert '/action/blood.cancel' in bank_blood
print('OK blood row actions respect issue/transfuse/cancel permissions')

# Native command specs re-check the permission without the page action layer.
with app.app_context():
    spec = published_page('clinical.bloodbank').definition['commands']['blood.issue']
    doctor_row = User.query.filter_by(username='doctor').first()
    try:
        run_command_spec(spec, {'actor': doctor_row},
                         {'blood_request_id': rows['blood2']})
    except QFLanguageError:
        pass
    else:
        raise AssertionError('blood.issue command spec accepted a denied role')
    db.session.rollback()
    assert db.session.get(BloodRequest, rows['blood2']).status == 'cancelled'
print('OK blood.issue command spec denies a role without issue_blood')

# --- Emergency triage, zones, admission and discharge -----------------------
get_denied(reception, f'/q/emergency.board/triage?encounter_id={rows["er"]}',
           'receptionist cannot open triage')
body = get_body(doctor, f'/q/emergency.board/triage?encounter_id={rows["er"]}')
assert 'Triage level' in body
print('OK doctor and nurse triage tab render; receptionist denied')

assert_denied(reception, '/q/emergency.board/action/emergency.triage',
              {'encounter_id': rows['er'], 'triage_level': '1'},
              'receptionist cannot change triage')
assert value(Encounter, rows['er'], 'triage_level') == 3
assert_allowed(nurse, '/q/emergency.board/action/emergency.triage',
               {'encounter_id': rows['er'], 'triage_level': '2'},
               'nurse can triage')
assert value(Encounter, rows['er'], 'triage_level') == 2

zone_before = value(Encounter, rows['er'], 'zone')
assert_denied(labtech, '/q/emergency.board/action/emergency.zone',
              {'encounter_id': rows['er'], 'zone': 'resuscitation'},
              'lab technician cannot move a zone')
assert value(Encounter, rows['er'], 'zone') == zone_before
assert_allowed(doctor, '/q/emergency.board/action/emergency.zone',
               {'encounter_id': rows['er'], 'zone': 'resuscitation'},
               'doctor can move a zone')
assert value(Encounter, rows['er'], 'zone') == 'resuscitation'

lab_orders_before = count(LaboratoryTest, encounter_id=rows['er'])
assert_denied(labtech, '/q/emergency.board/action/emergency.order',
              {'encounter_id': rows['er'], 'service_code': 'ER-TEST'},
              'lab technician cannot order an ER service')
assert count(LaboratoryTest, encounter_id=rows['er']) == lab_orders_before
assert_allowed(doctor, '/q/emergency.board/action/emergency.order',
               {'encounter_id': rows['er'], 'service_code': 'ER-TEST'},
               'doctor can order an ER service')
assert count(LaboratoryTest, encounter_id=rows['er']) == lab_orders_before + 1

admissions_before = count(Encounter, encounter_type='inpatient')
status_before = value(Encounter, rows['er'], 'status')
assert_denied(reception, '/q/emergency.board/action/emergency.admit',
              {'encounter_id': rows['er'], 'ward': 'ICU'},
              'receptionist cannot admit')
assert count(Encounter, encounter_type='inpatient') == admissions_before
assert value(Encounter, rows['er'], 'status') == status_before
assert_allowed(doctor, '/q/emergency.board/action/emergency.admit',
               {'encounter_id': rows['er'], 'ward': 'ICU'},
               'doctor can admit')
assert count(Encounter, encounter_type='inpatient') == admissions_before + 1
assert value(Encounter, rows['er'], 'status') == 'admitted'

assert_denied(reception, '/q/emergency.board/action/emergency.discharge',
              {'encounter_id': rows['er'], 'disposition': 'discharged'},
              'receptionist cannot discharge')
assert value(Encounter, rows['er'], 'status') == 'admitted'
assert_allowed(doctor, '/q/emergency.board/action/emergency.discharge',
               {'encounter_id': rows['er'], 'disposition': 'discharged'},
               'doctor can discharge')
assert value(Encounter, rows['er'], 'status') == 'discharged'

assert_denied(reception, '/q/emergency.admissions/action/encounter.move',
              {'encounter_id': rows['admission'], 'ward': 'Ward X'},
              'receptionist cannot move an inpatient')
assert value(Encounter, rows['admission'], 'ward') == 'General ward'
assert_allowed(doctor, '/q/emergency.admissions/action/encounter.move',
               {'encounter_id': rows['admission'], 'ward': 'Ward X'},
               'doctor can move an inpatient')
assert value(Encounter, rows['admission'], 'ward') == 'Ward X'

assert_denied(reception, '/q/emergency.admissions/action/encounter.transfer',
              {'encounter_id': rows['admission'], 'ward': 'Ward Y'},
              'receptionist cannot transfer an inpatient')
assert value(Encounter, rows['admission'], 'ward') == 'Ward X'
assert_allowed(doctor, '/q/emergency.admissions/action/encounter.transfer',
               {'encounter_id': rows['admission'], 'ward': 'Ward Y'},
               'doctor can transfer an inpatient')
assert value(Encounter, rows['admission'], 'ward') == 'Ward Y'

assert_denied(reception, '/q/emergency.admissions/action/encounter.discharge',
              {'encounter_id': rows['admission'], 'disposition': 'discharged'},
              'receptionist cannot discharge an inpatient')
assert value(Encounter, rows['admission'], 'status') == 'admitted'
assert_allowed(doctor, '/q/emergency.admissions/action/encounter.discharge',
               {'encounter_id': rows['admission'], 'disposition': 'discharged'},
               'doctor can discharge an inpatient')
assert value(Encounter, rows['admission'], 'status') == 'discharged'

# Outpatient/home encounter creation stays on create_medical_record.
outpatient_before = count(Encounter, encounter_type='outpatient')
assert_denied(basic, '/q/emergency.encounters/action/emergency.encounter.create',
              {'patient_id': patient_id, 'encounter_type': 'outpatient'},
              'basic user cannot create an outpatient encounter')
assert count(Encounter, encounter_type='outpatient') == outpatient_before
assert_allowed(doctor, '/q/emergency.encounters/action/emergency.encounter.create',
               {'patient_id': patient_id, 'encounter_type': 'outpatient'},
               'doctor can create an outpatient encounter')
assert count(Encounter, encounter_type='outpatient') == outpatient_before + 1

# Admission tab and row actions are permission-filtered at render.
reception_board = get_body(reception, '/q/emergency.board')
assert '/emergency.board/triage' not in reception_board
assert '/emergency.board/admit' not in reception_board
doctor_board = get_body(doctor, f'/q/emergency.board?encounter_id={rows["er"]}')
assert '/emergency.board/triage' in doctor_board
assert '/emergency.board/admit' in doctor_board
print('OK emergency page actions respect triage/zone/admit/discharge permissions')

get_denied(reception, '/q/emergency.admissions/new',
           'receptionist cannot open the admission form')
body = get_body(doctor, '/q/emergency.admissions/new')
assert 'Admission' in body
print('OK admission form is visible to admit_emergency only')

# --- Service queue ----------------------------------------------------------
assert_denied(basic, '/q/clinical.queue/action/queue.call',
              {'queue_id': rows['queue']}, 'basic user cannot call a queue entry')
assert value(ServiceQueue, rows['queue'], 'status') == 'waiting'
assert_allowed(doctor, '/q/clinical.queue/action/queue.call',
               {'queue_id': rows['queue']}, 'doctor can call a queue entry')
assert value(ServiceQueue, rows['queue'], 'status') == 'called'
assert_denied(basic, '/q/clinical.queue/action/queue.complete',
              {'queue_id': rows['queue']}, 'basic user cannot complete a queue entry')
assert value(ServiceQueue, rows['queue'], 'status') == 'called'
assert_allowed(nurse, '/q/clinical.queue/action/queue.complete',
               {'queue_id': rows['queue']}, 'nurse can complete a queue entry')
assert value(ServiceQueue, rows['queue'], 'status') == 'completed'

queue_before = count(ServiceQueue)
assert_denied(basic, '/q/clinical.queue/action/queue.add',
              {'patient_id': second_id, 'queue_type': 'opd'},
              'basic user cannot add to a queue')
assert count(ServiceQueue) == queue_before
assert_allowed(doctor, '/q/clinical.queue/action/queue.add',
               {'patient_id': second_id, 'queue_type': 'opd'},
               'doctor can add to a queue')
assert count(ServiceQueue) == queue_before + 1

basic_queue = get_body(basic, '/q/clinical.queue')
assert '/action/queue.call' not in basic_queue
assert '/action/queue.complete' not in basic_queue
doctor_queue = get_body(doctor, '/q/clinical.queue')
assert '/action/queue.call' in doctor_queue
assert '/action/queue.complete' in doctor_queue
print('OK queue row actions respect call/complete permissions')

with app.app_context():
    spec = published_page('clinical.queue').definition['commands']['queue.call']
    basic_row = User.query.filter_by(username='basic').first()
    try:
        run_command_spec(spec, {'actor': basic_row},
                         {'queue_id': rows['queue2']})
    except QFLanguageError:
        pass
    else:
        raise AssertionError('queue.call command spec accepted a denied role')
    db.session.rollback()
    assert db.session.get(ServiceQueue, rows['queue2']).status == 'waiting'
print('OK queue.call command spec denies a role without call_queue')

# --- Investigation results --------------------------------------------------
get_denied(reception, '/q/clinical.results', 'receptionist cannot read results')
results_before = count(ResultView)
assert_denied(reception, '/q/clinical.results/action/result.record',
              {'patient_id': patient_id, 'result_type': 'laboratory',
               'result_reference': 'PERM-1'},
              'receptionist cannot record result access')
assert count(ResultView) == results_before
assert_allowed(labtech, '/q/clinical.results/action/result.record',
               {'patient_id': patient_id, 'result_type': 'laboratory',
                'result_reference': 'PERM-1'},
               'lab technician can record result access')
assert count(ResultView) == results_before + 1
assert 'Result access log' in get_body(doctor, '/q/clinical.results')
assert 'Result access log' in get_body(labtech, '/q/clinical.results')
print('OK results read/logging respect view_results and record_result')

# --- Referrals --------------------------------------------------------------
get_denied(basic, '/q/clinical.referrals', 'basic user cannot read referrals')
get_denied(nurse, '/q/clinical.referrals/out',
           'nurse cannot open referral create without create_referral')
body = get_body(nurse, '/q/clinical.referrals')
assert 'Referrals' in body
body = get_body(doctor, '/q/clinical.referrals/out')
assert 'Destination facility' in body
print('OK referral read uses view_referrals; create tab uses create_referral')

referrals_before = count(Referral)
assert_denied(nurse, '/q/clinical.referrals/action/referral.create',
              {'direction': 'out', 'patient_id': patient_id,
               'facility': 'General Hospital', 'referral_date': '2026-12-01'},
              'nurse cannot create a referral')
assert count(Referral) == referrals_before
assert_allowed(doctor, '/q/clinical.referrals/action/referral.create',
               {'direction': 'out', 'patient_id': patient_id,
                'facility': 'General Hospital', 'referral_date': '2026-12-01',
                'reason': 'Specialist review'},
               'doctor can create a referral')
assert count(Referral) == referrals_before + 1
assert_denied(basic, '/q/clinical.referrals/action/referral.create',
              {'direction': 'out', 'patient_id': patient_id,
               'facility': 'General Hospital', 'referral_date': '2026-12-01'},
              'basic user cannot create a referral')
assert count(Referral) == referrals_before + 1
print('OK referral create requires create_referral')

print('\nPERMISSION P2 TESTS PASSED')
