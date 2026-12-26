"""Targeted Plan-19 M2 write migrations: patient/worklist/chat/queue writes.

Runs against the isolated SQLite database at /tmp/qf-m2.db. Reset it first::

    DATABASE_URL=sqlite:////tmp/qf-m2.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/qf-m2.db .venv/bin/python tests/qf_writes_patient.py

Every migrated command is exercised twice through its Qrokflow page action:
an allowed role must change the declared database state, and a denied role's
tampered POST must leave it untouched. Native specs additionally assert their
validation/whitelisting rules.
"""
import os
import sys
import time
from datetime import date, datetime

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = '/tmp/qf-m2.db'
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
sys.path.insert(0, PROJECT_ROOT)

from werkzeug.security import generate_password_hash

from app import app
from hms.extensions import db
from hms.models import (Appointment, AuditLog, Billing, BloodRequest,
                        ChatMessage, ChatRoom, Encounter, EncounterEvent,
                        NursingOrder, Patient, PatientProfileEntry,
                        PharmacyDispense, Referral, ResultView, Role,
                        ServiceQueue, User)
from hms.services.qf_permission_catalog import (DB_ADMIN_ROLES, DEFAULT_ROLE_PERMISSIONS,
                             ROLE_DESCRIPTIONS)
from hms.services.qf_catalogs import ensure_catalogs
from hms.services.pages import sync_pages

app.config['WTF_CSRF_ENABLED'] = False
PASSWORD = 'qf-m2-pass-123'
COUNTER = [0]


def uniq():
    COUNTER[0] += 1
    return f'{int(time.time())}{os.getpid() % 1000:03d}{COUNTER[0]:02d}'


def ensure_roles():
    for name, permissions in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=name).first()
        if role is None:
            role = Role(
                name=name,
                description=ROLE_DESCRIPTIONS.get(name),
                permissions={p: True for p in sorted(permissions)},
                table_permissions={},
                module_permissions={},
                is_system_role=True,
                is_db_admin=name in DB_ADMIN_ROLES,
            )
            db.session.add(role)
    restricted = Role.query.filter_by(name='Restricted').first()
    if restricted is None:
        db.session.add(Role(
            name='Restricted', description='No clinical permissions',
            permissions={'view_dashboard': True},
            table_permissions={}, module_permissions={},
            is_system_role=True,
        ))
    db.session.flush()
    return {role.name: role for role in Role.query.all()}


USERS = {
    'admin': 'Admin',
    'doctor': 'Doctor',
    'nurse': 'Nurse',
    'reception': 'Receptionist',
    'labtech': 'Lab Technician',
    'restricted': 'Restricted',
}


def bootstrap():
    with app.app_context():
        db.create_all()
        roles = ensure_roles()
        for username, role_name in USERS.items():
            user = User.query.filter_by(username=f'qfm2_{username}').first()
            if user is None:
                user = User(
                    username=f'qfm2_{username}',
                    email=f'qfm2_{username}@qf.local',
                    password_hash=generate_password_hash(PASSWORD),
                    first_name=username.title(),
                    last_name='M2',
                    employee_id=f'QFM2-{username.upper()}',
                    role_id=roles[role_name].id,
                    active=True,
                )
                db.session.add(user)
            else:
                user.password_hash = generate_password_hash(PASSWORD)
                user.role_id = roles[role_name].id
        ensure_catalogs()
        sync_pages()
        db.session.commit()
        return {user.username: user.id for user in
                User.query.filter(User.username.like('qfm2_%')).all()}


def login(username):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': PASSWORD},
                           follow_redirects=True)
    body = response.get_data(as_text=True)
    assert 'Invalid username or password' not in body, f'{username} login failed'
    return client


def flashes(client):
    with client.session_transaction() as session:
        return [text for _category, text in session.get('_flashes', [])]


def clear_flashes(client):
    with client.session_transaction() as session:
        session.pop('_flashes', None)


def post(client, page, action, data):
    clear_flashes(client)
    return client.post(f'/q/{page}/action/{action}', data=data,
                       follow_redirects=False)


def assert_allowed(client, page, action, data, label):
    response = post(client, page, action, data)
    assert response.status_code in (200, 302), (label, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, label
    messages = ' '.join(flashes(client)).lower()
    assert 'permission' not in messages, (label, messages)
    print(f'OK allowed  {label}')
    return body


def assert_denied(client, page, action, data, label):
    response = post(client, page, action, data)
    assert response.status_code in (200, 302), (label, response.status_code)
    messages = ' '.join(flashes(client)).lower()
    assert 'permission' in messages, (label, messages)
    print(f'OK denied   {label}')


def new_patient(label='Case', **values):
    with app.app_context():
        seq = uniq()
        patient = Patient(
            patient_number=f'QFM2-{seq}',
            first_name=label,
            last_name=f'M2{seq}',
            date_of_birth=values.get('date_of_birth', date(1990, 1, 1)),
            gender=values.get('gender', 'F'),
        )
        db.session.add(patient)
        db.session.commit()
        return patient.id


def row(model, row_id):
    with app.app_context():
        db.session.expire_all()
        found = db.session.get(model, row_id)
        assert found is not None, (model.__name__, row_id)
        return found


def count(model, **filters):
    with app.app_context():
        db.session.expire_all()
        return model.query.filter_by(**filters).count()


def first(model, **filters):
    with app.app_context():
        db.session.expire_all()
        return model.query.filter_by(**filters).order_by(model.id.desc()).first()


ids = bootstrap()
admin = login('qfm2_admin')
doctor = login('qfm2_doctor')
nurse = login('qfm2_nurse')
reception = login('qfm2_reception')
labtech = login('qfm2_labtech')
restricted = login('qfm2_restricted')

# --- patient.register (service connector behind a QF spec) ------------------
before = count(Patient)
last = f'Registered{uniq()}'
assert_allowed(doctor, 'patient.list', 'patient.create', {
    'first_name': 'Reg', 'last_name': last, 'date_of_birth': '1990-01-01',
    'gender': 'F', 'phone': '555-0100',
}, 'patient.register creates a patient through the QF service spec')
with app.app_context():
    created = Patient.query.filter_by(last_name=last).one()
    assert count(Patient) == before + 1
    assert Encounter.query.filter_by(patient_id=created.id).count() == 1
    assert ServiceQueue.query.filter_by(patient_id=created.id,
                                        queue_type='triage').count() == 1
    assert Billing.query.filter_by(patient_id=created.id,
                                   payment_status='draft').count() == 1
    assert ChatRoom.query.filter_by(patient_id=created.id).count() == 1
print('OK patient.register bootstraps visit, queue, draft bill and chat room')
before = count(Patient)
assert_denied(labtech, 'patient.list', 'patient.create', {
    'first_name': 'No', 'last_name': f'Denied{uniq()}',
    'date_of_birth': '1990-01-01',
}, 'patient.register requires create_patient')
assert count(Patient) == before

# --- patient.update (native) ------------------------------------------------
patient_id = new_patient('Edit')
assert_allowed(admin, 'patient.list', 'patient.update', {
    'patient_id': patient_id, 'first_name': 'Edited', 'last_name': 'M2Edit',
    'date_of_birth': '1985-04-03', 'gender': 'M', 'phone': '555-0111',
    'email': 'edited@qf.local', 'codeword': 'bluebird',
    'street_address': '2 Legacy St', 'city': 'Legacyville', 'state': 'TS',
    'zip_code': '12345', 'country': 'USA',
    'emergency_name': 'Kin', 'emergency_phone': '555-0112',
    'insurance_provider': 'Acme', 'insurance_policy': 'POL-9',
}, 'patient.update writes identity and nested blocks')
stored = row(Patient, patient_id)
assert stored.first_name == 'Edited'
assert stored.address['city'] == 'Legacyville', stored.address
assert stored.emergency_contact['name'] == 'Kin', stored.emergency_contact
assert stored.insurance_info['provider'] == 'Acme', stored.insurance_info
assert stored.codeword == 'bluebird'
body = assert_allowed(doctor, 'patient.list', 'patient.update', {
    'patient_id': patient_id, 'first_name': 'Bad', 'last_name': 'Bad',
    'date_of_birth': 'not-a-date',
}, 'patient.update rejects a malformed date of birth')
assert 'Date of birth must use YYYY-MM-DD.' in body
assert row(Patient, patient_id).first_name == 'Edited'
assert_denied(labtech, 'patient.list', 'patient.update', {
    'patient_id': patient_id, 'first_name': 'Hacked', 'last_name': 'Hacked',
    'date_of_birth': '1985-04-03',
}, 'patient.update requires edit_patient')
assert row(Patient, patient_id).first_name == 'Edited'

# --- patient.profile.save (native upsert + whitelisting) ---------------------
patient_id = new_patient('Profile')
before = count(PatientProfileEntry, patient_id=patient_id)
assert_allowed(doctor, 'patient.workspace', 'patient.profile.save', {
    'patient_id': patient_id, 'category': 'allergy', 'name': 'Penicillin',
    'severity': 'SEVERE', 'status': 'bogus', 'onset_date': '2020-01-01',
    'notes': ' Rash ',
}, 'patient.profile.save creates a profile entry')
with app.app_context():
    entries = PatientProfileEntry.query.filter_by(patient_id=patient_id).all()
    assert len(entries) == before + 1
    entry = entries[-1]
    entry_id = entry.id
    # The Python connector lowercases before whitelisting; the native spec must
    # keep the same fallbacks.
    assert entry.severity == 'severe', entry.severity
    assert entry.status == 'active', entry.status
    assert entry.notes == 'Rash'
    assert entry.onset_date == date(2020, 1, 1)
assert_allowed(doctor, 'patient.workspace', 'patient.profile.save', {
    'patient_id': patient_id, 'entry_id': entry_id, 'category': 'allergy',
    'name': 'Penicillin V', 'severity': 'mild', 'status': 'resolved',
}, 'patient.profile.save updates the same entry by entry_id')
with app.app_context():
    entries = PatientProfileEntry.query.filter_by(patient_id=patient_id).all()
    assert len(entries) == before + 1, [e.id for e in entries]
    updated = db.session.get(PatientProfileEntry, entry_id)
    assert updated.name == 'Penicillin V'
    assert updated.severity == 'mild' and updated.status == 'resolved'
body = assert_allowed(doctor, 'patient.workspace', 'patient.profile.save', {
    'patient_id': patient_id, 'category': 'bogus', 'name': 'Nope',
}, 'patient.profile.save rejects an unknown category')
assert 'valid clinical category' in body
assert count(PatientProfileEntry, patient_id=patient_id) == before + 1
before = count(PatientProfileEntry, patient_id=patient_id)
assert_denied(reception, 'patient.workspace', 'patient.profile.save', {
    'patient_id': patient_id, 'category': 'allergy', 'name': 'Sneaky',
}, 'patient.profile.save requires create_medical_record')
assert count(PatientProfileEntry, patient_id=patient_id) == before

# --- patient.set_context / patient.clear_context ----------------------------
patient_id = new_patient('Context')
assert_allowed(admin, 'patient.workspace', 'patient.set_context',
               {'patient_id': patient_id}, 'patient.set_context sets the session')
with admin.session_transaction() as session:
    assert session.get('patient_context_id') == patient_id
assert_denied(restricted, 'patient.workspace', 'patient.set_context',
              {'patient_id': patient_id},
              'patient.set_context requires view_patients')
assert_allowed(admin, 'patient.workspace', 'patient.clear_context', {},
               'patient.clear_context clears the session')
with admin.session_transaction() as session:
    assert session.get('patient_context_id') is None
assert_allowed(admin, 'patient.workspace', 'patient.set_context',
               {'patient_id': patient_id}, 'patient.set_context re-set for clear test')
assert_denied(restricted, 'patient.workspace', 'patient.clear_context', {},
              'patient.clear_context requires view_patients')
with admin.session_transaction() as session:
    assert session.get('patient_context_id') == patient_id
assert_allowed(admin, 'patient.workspace', 'patient.clear_context', {},
               'patient.clear_context clears the re-set context')

# --- patient.view (service connector; audit-only side effect) ----------------
patient_id = new_patient('View')
before = count(AuditLog, table_name='patients', record_id=patient_id)
assert_allowed(doctor, 'patient.workspace', 'patient.view',
               {'patient_id': patient_id}, 'patient.view records the chart view')
with app.app_context():
    db.session.expire_all()
    audit = (AuditLog.query.filter_by(table_name='patients',
                                      record_id=patient_id, action='VIEW')
             .order_by(AuditLog.id.desc()).first())
    assert audit is not None
    assert audit.new_values == {'chart_viewed': True}, audit.new_values
assert count(AuditLog, table_name='patients', record_id=patient_id) == before + 1
assert_denied(restricted, 'patient.workspace', 'patient.view',
              {'patient_id': patient_id}, 'patient.view requires view_patients')
assert count(AuditLog, table_name='patients', record_id=patient_id) == before + 1

# --- patient.merge.preview (service spec) ------------------------------------
target = new_patient('Target')
duplicate = new_patient('Duplicate')
assert_allowed(admin, 'patient.workspace', 'patient.merge.preview',
               {'patient_id': target, 'duplicate_id': duplicate},
               'patient.merge.preview validates two patients')
body = assert_allowed(admin, 'patient.workspace', 'patient.merge.preview',
                      {'patient_id': target, 'duplicate_id': target},
                      'patient.merge.preview rejects the same patient')
assert 'two different patients' in body
assert row(Patient, target).is_active is True
assert_denied(labtech, 'patient.workspace', 'patient.merge.preview',
              {'patient_id': target, 'duplicate_id': duplicate},
              'patient.merge.preview requires edit_patient')

# --- patient.merge (service connector) --------------------------------------
target = new_patient('Survivor')
duplicate = new_patient('Merged')
assert_denied(labtech, 'patient.workspace', 'patient.merge', {
    'patient_id': target, 'duplicate_id': duplicate, 'confirm': 'merge',
}, 'patient.merge requires edit_patient')
assert row(Patient, duplicate).is_active is True
assert_allowed(admin, 'patient.workspace', 'patient.merge', {
    'patient_id': target, 'duplicate_id': duplicate, 'confirm': 'merge',
}, 'patient.merge re-points and deactivates the duplicate')
assert row(Patient, duplicate).is_active is False
assert row(Patient, target).is_active is True

# --- chat.patient.start / chat.message.send ---------------------------------
patient_id = new_patient('Chat')
assert_denied(labtech, 'care.chat', 'chat.patient.start',
              {'patient_id': patient_id},
              'chat.patient.start requires create_medical_record')
assert count(ChatRoom, patient_id=patient_id) == 0
assert_allowed(doctor, 'care.chat', 'chat.patient.start',
               {'patient_id': patient_id},
               'chat.patient.start creates the visit room and system message')
with app.app_context():
    db.session.expire_all()
    room = ChatRoom.query.filter_by(patient_id=patient_id).one()
    room_id = room.id
    assert ChatMessage.query.filter_by(
        room_id=room_id, message_type='system').count() == 1
assert_denied(labtech, 'care.chat', 'chat.message.send',
              {'room_id': room_id, 'body': 'Nope'},
              'chat.message.send requires create_medical_record')
before = count(ChatMessage, room_id=room_id)
assert_allowed(doctor, 'care.chat', 'chat.message.send',
               {'room_id': room_id, 'body': ' Patient is stable. '},
               'chat.message.send posts a message and updates room activity')
with app.app_context():
    db.session.expire_all()
    message = (ChatMessage.query.filter_by(room_id=room_id,
                                           message_type='text')
               .order_by(ChatMessage.id.desc()).first())
    assert message.body == 'Patient is stable.', message.body
    assert db.session.get(ChatRoom, room_id).last_message_at is not None
body = assert_allowed(doctor, 'care.chat', 'chat.message.send',
                      {'room_id': room_id, 'body': '   '},
                      'chat.message.send rejects an empty body')
assert 'Type a message' in body
assert count(ChatMessage, room_id=room_id) == before + 1

# --- appointment.checkin -----------------------------------------------------
patient_id = new_patient('Checkin')
with app.app_context():
    appointment = Appointment(
        patient_id=patient_id, appointment_date=datetime.now(),
        appointment_type='follow_up', status='scheduled')
    db.session.add(appointment)
    db.session.commit()
    appointment_id = appointment.id
assert_denied(labtech, 'care.worklists', 'appointment.checkin',
              {'appointment_id': appointment_id},
              'appointment.checkin requires create_appointment')
assert row(Appointment, appointment_id).status == 'scheduled'
assert_allowed(reception, 'care.worklists', 'appointment.checkin',
               {'appointment_id': appointment_id},
               'appointment.checkin moves the appointment into a visit')
checked = row(Appointment, appointment_id)
assert checked.status == 'checked_in'
assert checked.encounter_id is not None
assert count(ServiceQueue, patient_id=patient_id, queue_type='opd') == 1
with app.app_context():
    db.session.expire_all()
    event = (EncounterEvent.query
             .filter_by(encounter_id=checked.encounter_id,
                        event_type='appointment_checkin').first())
    assert event is not None

# --- pharmacy.mark_unavailable ----------------------------------------------
patient_id = new_patient('Pharmacy')
with app.app_context():
    line = PharmacyDispense(patient_id=patient_id, medication_name='Amoxicillin',
                            dosage='500 mg', status='pending')
    db.session.add(line)
    db.session.commit()
    dispense_id = line.id
assert_denied(labtech, 'care.worklists', 'pharmacy.mark_unavailable',
              {'dispense_id': dispense_id},
              'pharmacy.mark_unavailable requires dispense_medication')
assert row(PharmacyDispense, dispense_id).status == 'pending'
assert_allowed(nurse, 'care.worklists', 'pharmacy.mark_unavailable',
               {'dispense_id': dispense_id, 'notes': 'Out of stock'},
               'pharmacy.mark_unavailable completes the line')
stored = row(PharmacyDispense, dispense_id)
assert stored.status == 'unavailable'
assert stored.notes == 'Out of stock'

# --- blood.request -----------------------------------------------------------
patient_id = new_patient('Blood')
before = count(BloodRequest)
assert_denied(reception, 'clinical.bloodbank', 'blood.request', {
    'patient_id': patient_id, 'blood_type': 'O+', 'units': '1',
}, 'blood.request requires request_blood')
assert count(BloodRequest) == before
assert_allowed(doctor, 'clinical.bloodbank', 'blood.request', {
    'patient_id': patient_id, 'blood_type': 'O+', 'units': '2',
    'product': 'packed cells', 'availability': 'available',
}, 'blood.request records the request and enqueues the blood bank')
with app.app_context():
    db.session.expire_all()
    request = (BloodRequest.query.filter_by(patient_id=patient_id)
               .order_by(BloodRequest.id.desc()).first())
    assert request.units == 2
    # The form policy strips a doctor's tampered availability field.
    assert request.availability == 'unknown', request.availability
    assert request.encounter_id is not None
assert count(ServiceQueue, patient_id=patient_id,
             queue_type='bloodbank') == 1

# --- queue.add ---------------------------------------------------------------
patient_id = new_patient('Queue')
before = count(ServiceQueue, patient_id=patient_id)
assert_denied(nurse, 'clinical.queue', 'queue.add',
              {'patient_id': patient_id, 'queue_type': 'opd'},
              'queue.add requires add_queue')
assert count(ServiceQueue, patient_id=patient_id) == before
assert_allowed(reception, 'clinical.queue', 'queue.add',
               {'patient_id': patient_id, 'queue_type': 'opd'},
               'queue.add enqueues the patient')
assert count(ServiceQueue, patient_id=patient_id, queue_type='opd') == 1
assert_allowed(reception, 'clinical.queue', 'queue.add',
               {'patient_id': patient_id, 'queue_type': 'opd'},
               'queue.add de-duplicates the active entry')
assert count(ServiceQueue, patient_id=patient_id, queue_type='opd') == 1

# --- referral.create ---------------------------------------------------------
patient_id = new_patient('Referral')
before = count(Referral)
assert_denied(nurse, 'clinical.referrals', 'referral.create', {
    'direction': 'out', 'patient_id': patient_id, 'facility': 'General',
}, 'referral.create requires create_referral')
assert count(Referral) == before
assert_allowed(doctor, 'clinical.referrals', 'referral.create', {
    'direction': 'out', 'patient_id': patient_id, 'facility': 'General',
    'reason': 'Specialist review',
}, 'referral.create records the referral and opens the visit')
with app.app_context():
    db.session.expire_all()
    referral = (Referral.query.filter_by(patient_id=patient_id)
                .order_by(Referral.id.desc()).first())
    assert referral.direction == 'out'
    assert referral.facility == 'General'
    assert referral.encounter_id is not None

# --- nursing.order.create ----------------------------------------------------
patient_id = new_patient('Nursing')
before = count(NursingOrder, patient_id=patient_id)
assert_denied(doctor, 'patient.workspace', 'nursing.order.create', {
    'patient_id': patient_id, 'title': 'Turn hourly',
}, 'nursing.order.create requires order_nursing')
assert count(NursingOrder, patient_id=patient_id) == before
assert_allowed(nurse, 'patient.workspace', 'nursing.order.create', {
    'patient_id': patient_id, 'title': 'Turn hourly', 'frequency': '1x shift',
}, 'nursing.order.create creates the order and opens the visit')
with app.app_context():
    db.session.expire_all()
    order = (NursingOrder.query.filter_by(patient_id=patient_id)
             .order_by(NursingOrder.id.desc()).first())
    assert order.title == 'Turn hourly'
    assert order.status == 'active'
    assert order.encounter_id is not None

# --- result.record -----------------------------------------------------------
patient_id = new_patient('Result')
before = count(ResultView)
assert_denied(reception, 'clinical.results', 'result.record', {
    'patient_id': patient_id, 'result_type': 'laboratory',
    'result_reference': 'LAB-1',
}, 'result.record requires record_result')
assert count(ResultView) == before
assert_allowed(doctor, 'clinical.results', 'result.record', {
    'patient_id': patient_id, 'result_type': 'laboratory',
    'result_reference': 'LAB-1', 'provenance': 'Lab system',
}, 'result.record records the audited result view')
with app.app_context():
    db.session.expire_all()
    view = (ResultView.query.filter_by(patient_id=patient_id)
            .order_by(ResultView.id.desc()).first())
    assert view.viewed is True
    assert view.result_reference == 'LAB-1'
    assert view.encounter_id is not None

# --- encounter.open (unreachable connector, now QF-owned) --------------------
from hms.capabilities.registry import COMMANDS, PYTHON_COMMANDS
assert 'encounter.open' in COMMANDS
assert 'encounter.open' in PYTHON_COMMANDS
spec = None
with app.app_context():
    from hms.services.pages import published_page
    workspace = published_page('patient.workspace')
    spec = (workspace.definition.get('commands') or {}).get('encounter.open')
assert spec and spec.get('service_name') == 'encounter.open' and str(
    spec.get('service', '')).startswith('domain.')
assert spec.get('permission') == 'create_medical_record'
print('OK encounter.open is a QF service spec over the Python connector')

print('\nQF-M2 WRITE MIGRATION TESTS PASSED')
