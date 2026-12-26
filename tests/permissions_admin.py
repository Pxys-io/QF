"""Permission micromanagement: core/forms/system/staff/clinic/appointment/radiology/beds.

Run against an isolated database only:

    DATABASE_URL=sqlite:////tmp/perm-p4.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/perm-p4.db .venv/bin/python tests/permissions_admin.py

Every case checks the server side, not the rendered HTML: a denied role either
gets redirected before the command runs or has the forbidden field stripped, and
the stored record must not change.
"""
import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Never inherit a live database from the shell.
os.environ['DATABASE_URL'] = os.environ.get(
    'PERM_TEST_DATABASE_URL', 'sqlite:////tmp/perm-p4.db')
sys.path.insert(0, PROJECT_ROOT)

from werkzeug.security import generate_password_hash  # noqa: E402

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (Appointment, Bed, Clinic, FormTemplate, MetaTable,  # noqa: E402
                        Patient, RadiologyOrder, Role, User, Ward)
from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
SUFFIX = str(int(time.time()))
PASSWORD = 'perm12345'


def ensure_seeded():
    """A fresh /tmp database may not have roles yet; seed it once."""
    with app.app_context():
        if Role.query.filter_by(name='Admin').first() and \
                User.query.filter_by(username='admin').first():
            return
    import manage
    manage.init_db(reset=False)


def role_for(name):
    role = Role.query.filter_by(name=name).first()
    if role is None:
        role = Role(name=name, is_system_role=True, description=name,
                    table_permissions={}, module_permissions={},
                    permissions={perm: True
                                 for perm in DEFAULT_ROLE_PERMISSIONS.get(name, ())})
        db.session.add(role)
        db.session.flush()
    return role


def custom_role(name, permissions):
    role = role_for(name)
    role.permissions = {permission: True for permission in permissions}
    db.session.flush()
    return role


def ensure_user(username, role, first_name='Perm'):
    user = User.query.filter_by(username=username).first()
    if user is None:
        user = User(username=username, email=f'{username}@perm.local',
                    employee_id=f'P-{username.upper()}',
                    first_name=first_name, last_name='Tester',
                    role_id=role.id, active=True,
                    password_hash=generate_password_hash(PASSWORD))
        db.session.add(user)
    else:
        user.role_id = role.id
        user.active = True
        user.email = f'{username}@perm.local'
        user.password_hash = generate_password_hash(PASSWORD)
    db.session.flush()
    return user


def ensure_patient():
    patient = Patient.query.filter_by(patient_number='PT-PERM4').first()
    if patient is None:
        from datetime import date
        patient = Patient(patient_number='PT-PERM4', first_name='Perm',
                          last_name='Patient', date_of_birth=date(1990, 1, 1),
                          gender='F')
        db.session.add(patient)
        db.session.flush()
    return patient


def ensure_exam():
    from hms.models import RadiologyExam
    from packs.healthcare.services.dictionaries import ensure_radiology_exams
    if RadiologyExam.query.count() == 0:
        ensure_radiology_exams()
    return RadiologyExam.query.first()


with app.app_context():
    ensure_seeded()
    roles = {name: role_for(name) for name in
             ('Admin', 'Doctor', 'Nurse', 'Receptionist', 'User')}
    clerk_role = custom_role('Perm HR Clerk', (
        'view_dashboard', 'view_staff', 'create_user', 'edit_user'))
    desk_role = custom_role('Perm Booking Desk', (
        'view_dashboard', 'view_patients', 'view_appointments',
        'create_appointment'))
    users = {
        'admin': ensure_user('perm_admin', roles['Admin']),
        'doctor': ensure_user('perm_doctor', roles['Doctor']),
        'nurse': ensure_user('perm_nurse', roles['Nurse']),
        'reception': ensure_user('perm_reception', roles['Receptionist']),
        'denied': ensure_user('perm_denied', roles['User']),
        'clerk': ensure_user('perm_clerk', clerk_role),
        'desk': ensure_user('perm_desk', desk_role),
    }
    patient = ensure_patient()
    clinic = Clinic.query.first()
    exam = ensure_exam()
    patient_id = patient.id
    clinic_id = clinic.id if clinic else None
    exam_id = exam.id if exam else None
    doctor_id = users['doctor'].id
    nurse_id = users['nurse'].id
    denied_id = users['denied'].id
    clerk_id = users['clerk'].id
    desk_role_id = desk_role.id
    clerk_role_id = clerk_role.id
    db.session.commit()


def login(username):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': PASSWORD},
                           follow_redirects=True)
    assert b'Invalid username or password' not in response.data, username
    return client


def get(client, path):
    return client.get(path, follow_redirects=False)


def post(client, path, data):
    return client.post(path, data=data, follow_redirects=False)


def redirected_to_dashboard(response):
    return response.status_code in (302, 403) and \
        '/q/' not in (response.headers.get('Location') or '')


FAILURES = []


def check(condition, label):
    print(('OK   ' if condition else 'FAIL ') + label)
    if not condition:
        FAILURES.append(label)


clients = {name: login(username)
           for name, username in (('admin', 'perm_admin'),
                                  ('doctor', 'perm_doctor'),
                                  ('nurse', 'perm_nurse'),
                                  ('reception', 'perm_reception'),
                                  ('denied', 'perm_denied'),
                                  ('clerk', 'perm_clerk'),
                                  ('desk', 'perm_desk'))}

# ---------------------------------------------------------------------------
# 1. Render-time tab permissions
# ---------------------------------------------------------------------------
check(get(clients['denied'], '/q/core.tables').status_code == 302,
      'denied role cannot open the core table builder')
check(get(clients['doctor'], '/q/core.tables').status_code == 302,
      'manage_data alone cannot open the core table builder')
check(get(clients['admin'], '/q/core.tables').status_code == 200,
      'admin opens the core table builder')

check(get(clients['doctor'], '/q/forms.builder/new').status_code == 302,
      'manage_data/manage_system do not grant the form builder')
check(get(clients['admin'], '/q/forms.builder/new').status_code == 200,
      'admin opens the form builder')

check(get(clients['reception'], '/q/staff.directory/new').status_code == 302,
      'receptionist cannot open staff creation')
check(get(clients['clerk'], '/q/staff.directory/roles').status_code == 302,
      'create_user/edit_user cannot open role management')
check(get(clients['admin'], '/q/staff.directory/new').status_code == 200,
      'admin opens staff creation')

check(get(clients['nurse'], '/q/clinical.radiology/order').status_code == 302,
      'view_radiology cannot order imaging')
check(get(clients['doctor'], '/q/clinical.radiology/order').status_code == 200,
      'order_radiology opens the radiology order form')

check(get(clients['nurse'], '/q/clinical.beds/ward-new').status_code == 302,
      'manage_beds cannot create wards')
check(get(clients['admin'], '/q/clinical.beds/ward-new').status_code == 200,
      'manage_wards opens ward creation')

check(get(clients['denied'], '/q/clinical.appointments/new').status_code == 302,
      'a role without create_appointment cannot book')
check(get(clients['reception'], '/q/clinical.appointments/new').status_code == 200,
      'receptionist opens the booking form')

check(get(clients['denied'], '/q/system.admin/roles').status_code == 302,
      'denied role cannot open role permissions')
check(get(clients['admin'], '/q/system.admin/roles').status_code == 200,
      'admin opens role permissions')

# ---------------------------------------------------------------------------
# 2. Core metadata builder: destructive + create require both permissions
# ---------------------------------------------------------------------------
table_name = f'perm4_tamper_{SUFFIX}'
tamper_table = {'name': table_name, 'display_name': 'Tamper',
                'module_name': 'custom', 'is_active': 'y'}
response = post(clients['doctor'], '/q/core.tables/action/core.table.save',
                tamper_table)
with app.app_context():
    created = MetaTable.query.filter_by(name=table_name).first()
check(created is None and redirected_to_dashboard(response),
      'doctor (manage_data only) cannot create a meta table')

response = post(clients['denied'], '/q/core.tables/action/core.table.save',
                tamper_table)
with app.app_context():
    created = MetaTable.query.filter_by(name=table_name).first()
check(created is None and redirected_to_dashboard(response),
      'denied role cannot create a meta table')

# ---------------------------------------------------------------------------
# 3. Form builder: manage_forms is required server-side
# ---------------------------------------------------------------------------
form_name = f'perm4_tamper_form_{SUFFIX}'
form_payload = {'name': form_name, 'display_name': 'Tamper Form'}
response = post(clients['doctor'], '/q/forms.builder/action/forms.template.save',
                form_payload)
with app.app_context():
    created = FormTemplate.query.filter_by(name=form_name).first()
check(created is None and redirected_to_dashboard(response),
      'doctor without manage_forms cannot create a form template')

# ---------------------------------------------------------------------------
# 4. Appointments: book vs edit vs check-in + field stripping
# ---------------------------------------------------------------------------
booking = {'patient_id': patient_id, 'doctor_id': doctor_id,
           'appointment_date': '2030-06-01', 'appointment_time': '09:00',
           'duration_minutes': 30, 'appointment_type': 'consultation',
           'notes': 'BOOKED-BY-RECEPTION', 'status': 'cancelled'}
post(clients['reception'], '/q/clinical.appointments/action/appointment.create',
     booking)
with app.app_context():
    appointment = (Appointment.query
                   .filter_by(patient_id=patient_id, doctor_id=doctor_id)
                   .order_by(Appointment.id.desc()).first())
check(appointment is not None and appointment.status == 'scheduled',
      'receptionist can book and a tampered status is forced to scheduled')
appointment_id = appointment.id if appointment else 0

update_payload = {'appointment_id': appointment_id, 'patient_id': patient_id,
                  'clinic_id': clinic_id or '', 'doctor_id': nurse_id,
                  'appointment_date': '2030-06-01',
                  'appointment_time': '10:00', 'duration_minutes': 30,
                  'appointment_type': 'follow_up',
                  'status': 'cancelled', 'notes': 'RESCHEDULED-DESK'}
post(clients['reception'], '/q/clinical.appointments/action/appointment.update',
     update_payload)
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
    check(appointment.doctor_id == doctor_id,
          'receptionist cannot reassign the clinician (field stripped)')
    check(appointment.status == 'scheduled',
          'receptionist cannot change the appointment status (field stripped)')
    check(appointment.notes == 'RESCHEDULED-DESK',
          'receptionist may still reschedule an editable field')

response = post(clients['reception'],
                '/q/clinical.appointments/action/appointment.checkin',
                {'appointment_id': appointment_id})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
check(redirected_to_dashboard(response) and appointment.status == 'scheduled',
      'receptionist cannot check in an appointment')

response = post(clients['desk'], '/q/clinical.appointments/action/appointment.update',
                update_payload)
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
check(redirected_to_dashboard(response) and appointment.status == 'scheduled',
      'create_appointment without edit_appointment cannot edit')

# A clinician may change status and check in.
post(clients['nurse'], '/q/clinical.appointments/action/appointment.update',
     {**update_payload, 'appointment_time': '11:00', 'status': 'confirmed'})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
check(appointment.status == 'confirmed',
      'nurse with edit_appointment can change the status')
post(clients['nurse'], '/q/clinical.appointments/action/appointment.checkin',
     {'appointment_id': appointment_id})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
check(appointment.status == 'checked_in',
      'nurse may check an appointment in')

# ---------------------------------------------------------------------------
# 5. Radiology: order/report/perform separation
# ---------------------------------------------------------------------------
order_payload = {'patient_id': patient_id, 'exam_id': exam_id or '',
                 'urgency': 'routine', 'notes': 'PERM4'}
response = post(clients['nurse'],
                '/q/clinical.radiology/action/radiology.order', order_payload)
count = 0
with app.app_context():
    count = RadiologyOrder.query.filter_by(notes='PERM4').count()
check(count == 0 and redirected_to_dashboard(response),
      'nurse without order_radiology cannot order imaging')

post(clients['doctor'], '/q/clinical.radiology/action/radiology.order',
     order_payload)
with app.app_context():
    order = RadiologyOrder.query.filter_by(notes='PERM4').first()
check(order is not None, 'doctor with order_radiology can order imaging')
radiology_id = order.id if order else 0

response = post(clients['nurse'],
                '/q/clinical.radiology/action/radiology.report',
                {'radiology_id': radiology_id, 'status': 'reported',
                 'report': 'NURSE TAMPER'})
with app.app_context():
    order = db.session.get(RadiologyOrder, radiology_id)
check(redirected_to_dashboard(response) and not order.report,
      'nurse without report_radiology cannot report')

post(clients['nurse'], '/q/clinical.radiology/action/radiology.perform',
     {'radiology_id': radiology_id, 'status': 'performed'})
with app.app_context():
    order = db.session.get(RadiologyOrder, radiology_id)
check(order.status == 'performed',
      'nurse with view_radiology may perform the examination')

post(clients['doctor'], '/q/clinical.radiology/action/radiology.report',
     {'radiology_id': radiology_id, 'status': 'reported',
      'report': 'Doctor report'})
with app.app_context():
    order = db.session.get(RadiologyOrder, radiology_id)
check(order.status == 'reported' and order.report == 'Doctor report',
      'doctor with report_radiology can report')

# ---------------------------------------------------------------------------
# 6. Beds: ward/room/bed creation vs assignment/release/status
# ---------------------------------------------------------------------------
ward_name = f'Perm Ward {SUFFIX}'
response = post(clients['nurse'], '/q/clinical.beds/action/ward.save',
                {'name': ward_name, 'department_id': clinic_id or ''})
with app.app_context():
    ward = Ward.query.filter_by(name=ward_name).first()
check(ward is None and redirected_to_dashboard(response),
      'manage_beds cannot create a ward')

post(clients['admin'], '/q/clinical.beds/action/ward.save',
     {'name': ward_name, 'department_id': clinic_id or ''})
with app.app_context():
    ward = Ward.query.filter_by(name=ward_name).first()
check(ward is not None, 'manage_wards can create a ward')
ward_id = ward.id if ward else 0

with app.app_context():
    bed = Bed(ward=ward_name, ward_id=ward_id,
              bed_number=f'P4-{SUFFIX}', status='available', is_active=True)
    db.session.add(bed)
    db.session.commit()
    bed_id = bed.id

post(clients['nurse'], '/q/clinical.beds/action/bed.status',
     {'bed_id': bed_id, 'status': 'cleaning'})
with app.app_context():
    bed = db.session.get(Bed, bed_id)
check(bed.status == 'cleaning', 'manage_beds may change a bed status')

post(clients['denied'], '/q/clinical.beds/action/bed.status',
     {'bed_id': bed_id, 'status': 'blocked'})
with app.app_context():
    bed = db.session.get(Bed, bed_id)
check(redirected_to_dashboard(response) and bed.status == 'cleaning',
      'denied role cannot change a bed status')

# ---------------------------------------------------------------------------
# 7. Staff administration: role/status/password separation
# ---------------------------------------------------------------------------
with app.app_context():
    before = db.session.get(User, denied_id)
    old_role_id, old_active, old_hash = (before.role_id, before.active,
                                         before.password_hash)

post(clients['clerk'], '/q/staff.directory/action/staff.user.update',
     {'user_id': denied_id, 'username': 'perm_denied',
      'email': 'perm_denied@perm.local', 'first_name': 'Tampered',
      'last_name': 'Tester', 'employee_id': f'P-PERM_DENIED',
      'role_id': doctor_id, 'is_active': '', 'doctor_level': 'specialist'})
with app.app_context():
    after = db.session.get(User, denied_id)
    check(after.role_id == old_role_id,
          'edit_user without manage_roles cannot assign a new role')
    check(after.active == old_active,
          'edit_user without manage_user_status cannot toggle status')
    check(after.first_name == 'Tampered',
          'edit_user may still change ordinary profile fields')

response = post(clients['clerk'], '/q/staff.directory/action/staff.user.create',
                {'username': f'perm4_new_{SUFFIX}',
                 'email': f'perm4_new_{SUFFIX}@perm.local',
                 'role_id': doctor_id, 'is_active': 'y'})
with app.app_context():
    created = User.query.filter_by(
        username=f'perm4_new_{SUFFIX}').first()
check(created is None, 'create_user without manage_roles cannot create a user')

post(clients['reception'], '/q/staff.directory/action/staff.toggle_status',
     {'user_id': denied_id})
with app.app_context():
    after = db.session.get(User, denied_id)
check(after.active == old_active,
      'receptionist cannot toggle a user status')

post(clients['reception'], '/q/staff.directory/action/staff.reset_password',
     {'user_id': denied_id})
with app.app_context():
    after = db.session.get(User, denied_id)
check(after.password_hash == old_hash,
      'receptionist cannot reset a password')

post(clients['clerk'], '/q/staff.directory/action/staff.role.update',
     {'role_id': desk_role_id, 'name': 'Perm Renamed Desk',
      'description': 'tampered'})
with app.app_context():
    role = db.session.get(Role, desk_role_id)
check(role.name == 'Perm Booking Desk',
      'edit_user without manage_roles cannot rename a role')

# ---------------------------------------------------------------------------
# 8. Clinic schedule/closure editing requires manage_system
# ---------------------------------------------------------------------------
with app.app_context():
    before_schedule = db.session.get(Clinic, clinic_id).schedule_yaml if clinic_id else None
response = post(clients['reception'],
                '/q/clinical.clinics/action/clinic.schedule_save',
                {'clinic_id': clinic_id or '', 'schedule_yaml': 'tampered: true'})
with app.app_context():
    after_schedule = db.session.get(Clinic, clinic_id).schedule_yaml if clinic_id else None
check(redirected_to_dashboard(response) and before_schedule == after_schedule,
      'receptionist cannot edit a clinic schedule')

# ---------------------------------------------------------------------------
# 9. System + role permission editing requires manage_roles
# ---------------------------------------------------------------------------
with app.app_context():
    desk_role = db.session.get(Role, desk_role_id)
    before_permissions = dict(desk_role.permissions or {})

response = post(clients['reception'],
                '/q/system.admin/action/system.role.permissions',
                {'role_id': desk_role_id, 'perm_manage_system': '1',
                 'perm_view_dashboard': '1'})
with app.app_context():
    desk_role = db.session.get(Role, desk_role_id)
    check((desk_role.permissions or {}) == before_permissions,
          'receptionist cannot edit role permissions')

post(clients['admin'], '/q/system.admin/action/system.role.permissions',
     {'role_id': desk_role_id, 'perm_view_dashboard': '1',
      'perm_view_appointments': '1'})
with app.app_context():
    desk_role = db.session.get(Role, desk_role_id)
    granted = (desk_role.permissions or {}).get('view_appointments')
check(granted is True, 'manage_roles can edit role permissions')

module_name = f'perm4_module_{SUFFIX}'
response = post(clients['denied'], '/q/system.admin/action/system.module.save',
                {'name': module_name, 'display_name': 'Tamper'})
with app.app_context():
    from hms.models import Module
    created = Module.query.filter_by(name=module_name).first()
check(created is None and redirected_to_dashboard(response),
      'denied role cannot create a system module')

if FAILURES:
    print('\nPERMISSION FAILURES:')
    for failure in FAILURES:
        print(' -', failure)
    sys.exit(1)
print('\nPERMISSIONS ADMIN PASSED')
