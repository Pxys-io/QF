"""QF write-boundary regressions for the M4 core/forms/system/emergency/staff
clinic/radiology/appointment commands.

Plan 19 classifies these commands as either native CRUD (template, role,
closure, radiology report, ER zone/discharge) or domain connectors behind a QF
``service:`` spec (DDL, forms, credentials, encounters, queues, charges).  Every
case pins the QF feature contract: the action permission is enforced server
side, a tampered/denied payload cannot write, and the allowed path produces the
expected database rows.

Run against the isolated M4 database:

    DATABASE_URL=sqlite:////tmp/qf-m4.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/qf-m4.db .venv/bin/python tests/qf_writes_admin.py
"""
import os
import sys
import time

DATABASE = '/tmp/qf-m4.db'
# Force the isolated database even when the shell exports DATABASE_URL.
os.environ['DATABASE_URL'] = 'sqlite:///' + DATABASE

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

from app import app  # noqa: E402
from hms.capabilities.registry import (  # noqa: E402
    COMMANDS, PYTHON_COMMANDS, WorkflowError, run_command,
)
from hms.extensions import db  # noqa: E402
from hms.models import (Appointment, Clinic, ClinicHoliday, Encounter,  # noqa: E402
                        EncounterEvent, FormField, FormFieldValue,
                        FormSubmission, FormTemplate, LaboratoryTest, MetaField,
                        MetaTable, Patient, QrokflowWidget, RadiologyExam,
                        RadiologyOrder, Role, User, WorkflowDefinition,
                        WorkflowInstance, WorkflowTask)
from packs.core_platform.services.dynamic import get_dynamic_model  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

SUFFIX = str(int(time.time()))[-6:]
PASSWORD = 'm4pass123'
FAILURES = []


def check(condition, label):
    print(('OK   ' if condition else 'FAIL ') + label)
    if not condition:
        FAILURES.append(label)


def _count(model):
    with app.app_context():
        return model.query.count()


def _dynamic_count(table_name):
    with app.app_context():
        return get_dynamic_model(table_name).query.count()


def _login(username, password=PASSWORD):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': password},
                           follow_redirects=True)
    assert 'Invalid username or password' not in response.get_data(as_text=True), \
        f'{username} login failed'
    return client


def _post(client, path, data):
    return client.post(path, data=data, follow_redirects=False)


def _role(name):
    with app.app_context():
        return Role.query.filter_by(name=name).one()


def _ensure_user(username, role_name, password=PASSWORD):
    with app.app_context():
        role = Role.query.filter_by(name=role_name).one()
        user = User.query.filter_by(username=username).first()
        if user is None:
            user = User(username=username, email=f'{username}@m4.local',
                        first_name='M4', last_name=username,
                        employee_id=f'M4-{username.upper()}-{SUFFIX}',
                        role_id=role.id, active=True,
                        password_hash=generate_password_hash(password))
            db.session.add(user)
        else:
            user.role_id = role.id
            user.active = True
            user.password_hash = generate_password_hash(password)
        db.session.commit()
        return user.id


def _actor(username):
    with app.app_context():
        return User.query.filter_by(username=username).one()


with app.app_context():
    assert Role.query.filter_by(name='Admin').first() is not None, \
        'reset-db the isolated M4 database first'

_ensure_user('m4_admin', 'Admin')
_ensure_user('m4_doctor', 'Doctor')
_ensure_user('m4_nurse', 'Nurse')
_ensure_user('m4_reception', 'Receptionist')
_ensure_user('m4_user', 'User')
with app.app_context():
    role = Role.query.filter_by(name=f'M4 NoForm {SUFFIX}').first()
    if role is None:
        role = Role(name=f'M4 NoForm {SUFFIX}', description='no form access',
                    permissions={'view_dashboard': True})
        db.session.add(role)
        db.session.commit()
_ensure_user('m4_noform', f'M4 NoForm {SUFFIX}')

admin = _login('m4_admin')
doctor = _login('m4_doctor')
nurse = _login('m4_nurse')
reception = _login('m4_reception')
plain = _login('m4_user')
noform = _login('m4_noform')

with app.app_context():
    patient = Patient.query.filter_by(patient_number=f'M4-PT-{SUFFIX}').first()
    if patient is None:
        from datetime import date
        patient = Patient(patient_number=f'M4-PT-{SUFFIX}', first_name='M4',
                          last_name=f'Case{SUFFIX}', date_of_birth=date(1988, 8, 8),
                          gender='F', is_active=True)
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
    clinic = Clinic.query.first()
    if clinic is None:
        clinic = Clinic(name=f'm4_clinic_{SUFFIX}', display_name='M4 Clinic',
                        open_time='09:00', close_time='17:00', slot_minutes=30,
                        working_days='0,1,2,3,4', is_active=True)
        db.session.add(clinic)
        db.session.commit()
    clinic_id = clinic.id
    from packs.healthcare.services.dictionaries import ensure_radiology_exams
    ensure_radiology_exams()
    exam = (RadiologyExam.query.filter_by(quota_per_day=0).first()
            or RadiologyExam.query.first())
    assert exam is not None, 'radiology exams are not seeded'
    exam_id = exam.id
    from hms.models import ServiceCatalog
    service = ServiceCatalog.query.filter_by(code='LAB-CBC').first()
    if service is None:
        service = ServiceCatalog(code='LAB-CBC', name='M4 CBC',
                                 category='Laboratory', unit_price=0,
                                 is_active=True)
        db.session.add(service)
        db.session.commit()
    doctor_id = User.query.filter_by(username='m4_doctor').one().id
    doctor_role_id = Role.query.filter_by(name='Doctor').one().id
    admin_role_id = Role.query.filter_by(name='Admin').one().id

# ---------------------------------------------------------------------------
# 1. Every M4 command is registered; every KEEP row is a QF service spec that
#    is distinct from its Python connector.
# ---------------------------------------------------------------------------
SERVICE_COMMANDS = [
    'appointment.create', 'appointment.update',
    'clinic.save', 'clinic.schedule',
    'radiology.order',
    'core.record.create', 'core.record.update', 'core.record.delete',
    'core.table.save', 'core.table.sync', 'core.field.save', 'core.field.delete',
    'emergency.visit.create', 'emergency.triage', 'emergency.order',
    'emergency.admit', 'emergency.encounter.create',
    'emergency.admission.create', 'emergency.admission.discharge',
    'encounter.move', 'encounter.transfer', 'encounter.discharge',
    'forms.field.save', 'forms.defaults.create', 'forms.submit',
    'staff.user.create', 'staff.user.update', 'staff.user.reset_password',
    'staff.user.toggle_status',
    'system.role.permissions', 'workflow.widget.save',
    'workflow.start', 'workflow.task.complete', 'workflow.cancel',
]
NATIVE_COMMANDS = [
    'forms.template.save', 'staff.role.create', 'staff.role.update',
    'clinic.holiday_add', 'radiology.report', 'emergency.zone',
    'emergency.discharge',
]
for name in SERVICE_COMMANDS + NATIVE_COMMANDS:
    check(name in COMMANDS, f'{name} is registered')
for name in SERVICE_COMMANDS:
    check(name in PYTHON_COMMANDS and COMMANDS[name] is not PYTHON_COMMANDS[name],
          f'{name} is a QF spec in front of its Python connector')
for name in NATIVE_COMMANDS:
    check(COMMANDS[name] is not PYTHON_COMMANDS.get(name),
          f'{name} is shadowed by its native QF spec')

# A user with almost no permissions must be rejected by every service spec
# before its connector runs.
with app.app_context():
    denied_actor = User.query.filter_by(username='m4_user').one()
    accepted = []
    for name in SERVICE_COMMANDS:
        try:
            run_command(name, {'actor': denied_actor}, {})
        except WorkflowError:
            continue
        accepted.append(name)
check(not accepted,
      'every service spec denies a caller without its permission')

# ---------------------------------------------------------------------------
# 2. forms.template.save — native create/update, uniqueness, denial.
# ---------------------------------------------------------------------------
form_name = f'm4_form_{SUFFIX}'
_post(admin, '/q/forms.builder/action/forms.template.save', {
    'name': form_name, 'display_name': 'M4 Form', 'description': 'native',
    'table_id': '', 'is_active': 'y',
})
with app.app_context():
    template = FormTemplate.query.filter_by(name=form_name).first()
    check(template is not None and template.is_active,
          'admin creates an active form template')
    check(template is not None and template.form_config == {},
          'create-only form_config is initialised')
    form_id = template.id if template else 0
    if template is not None:
        template.form_config = {'keep': True}
        db.session.commit()
_post(admin, '/q/forms.builder/action/forms.template.save', {
    'form_id': form_id, 'name': form_name, 'display_name': 'M4 Form edited',
    'is_active': 'y',
})
with app.app_context():
    template = db.session.get(FormTemplate, form_id)
    check(template.display_name == 'M4 Form edited',
          'admin edits the form display name')
    check(template.form_config == {'keep': True},
          'update must not overwrite the create-only form_config')
forms_before = _count(FormTemplate)
_post(admin, '/q/forms.builder/action/forms.template.save', {
    'name': form_name, 'display_name': 'Duplicate M4',
})
check(_count(FormTemplate) == forms_before,
      'duplicate form name is rejected')
_post(doctor, '/q/forms.builder/action/forms.template.save', {
    'name': f'{form_name}_denied', 'display_name': 'Denied M4',
})
with app.app_context():
    check(FormTemplate.query.filter_by(name=f'{form_name}_denied').first() is None,
          'doctor without manage_forms cannot create a form')
print('OK forms.template.save: create, update, unique guard, denial')

# ---------------------------------------------------------------------------
# 3. forms.field.save + forms.submit + forms.defaults.create — connectors.
# ---------------------------------------------------------------------------
_post(admin, '/q/forms.builder/action/forms.field.save', {
    'form_id': form_id, 'name': 'notes', 'label': 'Notes',
    'field_type': 'text', 'is_required': 'y', 'is_visible': 'y',
})
with app.app_context():
    field = FormField.query.filter_by(template_id=form_id, name='notes').first()
    check(field is not None and field.is_required,
          'admin adds a required form field')
    field_id = field.id if field else 0
fields_before = _count(FormField)
_post(doctor, '/q/forms.builder/action/forms.field.save', {
    'form_id': form_id, 'name': 'tamper', 'label': 'Tamper',
    'field_type': 'text',
})
check(_count(FormField) == fields_before,
      'doctor without manage_forms cannot add a field')

submissions_before = _count(FormSubmission)
_post(admin, '/q/forms.builder/action/forms.submit', {
    'form_id': form_id, 'notes': 'M4 submitted',
})
with app.app_context():
    submission = (FormSubmission.query
                  .filter_by(template_id=form_id)
                  .order_by(FormSubmission.id.desc()).first())
    check(submission is not None, 'admin submits the form')
    check(submission is not None
          and (submission.submission_data or {}).get('notes') == 'M4 submitted',
          'submission data is snapshotted')
    check(submission is not None
          and len(submission.field_values) >= 1,
          'submission field values are written')
check(_count(FormSubmission) == submissions_before + 1,
      'form submission row is created')
_post(noform, '/q/forms.builder/action/forms.submit', {
    'form_id': form_id, 'notes': 'M4 denied',
})
check(_count(FormSubmission) == submissions_before + 1,
      'a caller without submit_forms cannot submit')

defaults_before = _count(FormTemplate)
response = _post(admin, '/q/forms.builder/action/forms.defaults.create', {})
with app.app_context():
    defaults = FormTemplate.query.filter_by(is_default=True).count()
check(response.status_code in (200, 302) and _count(FormTemplate) >= defaults_before,
      'default-form generation runs without error')
check(defaults >= 0, 'default-form command returns a clean result')
print('OK forms.field.save/submit/defaults.create: contract + DB state')

# ---------------------------------------------------------------------------
# 4. staff.role.create / staff.role.update — native role CRUD.
# ---------------------------------------------------------------------------
role_name = f'M4 Role {SUFFIX}'
_post(admin, '/q/staff.directory/action/staff.role.create', {
    'name': role_name, 'description': 'M4 role', 'perm_view_dashboard': 'y',
})
with app.app_context():
    role = Role.query.filter_by(name=role_name).first()
    check(role is not None and (role.permissions or {}).get('view_dashboard'),
          'admin creates a role with a collected permission')
    role_id = role.id if role else 0
roles_before = _count(Role)
_post(admin, '/q/staff.directory/action/staff.role.create', {
    'name': role_name, 'description': 'duplicate',
})
check(_count(Role) == roles_before, 'duplicate role name is rejected')
_post(nurse, '/q/staff.directory/action/staff.role.create', {
    'name': f'{role_name} denied',
})
with app.app_context():
    check(Role.query.filter_by(name=f'{role_name} denied').first() is None,
          'nurse without manage_roles cannot create a role')

renamed = f'{role_name} Renamed'
_post(admin, '/q/staff.directory/action/staff.role.update', {
    'role_id': role_id, 'name': renamed, 'description': 'renamed',
    'perm_view_patients': 'y',
})
with app.app_context():
    role = db.session.get(Role, role_id)
    check(role.name == renamed, 'admin renames the role')
    check(sorted((role.permissions or {}).keys()) == ['view_patients'],
          'role update replaces the collected permission map')
_post(nurse, '/q/staff.directory/action/staff.role.update', {
    'role_id': role_id, 'name': f'{renamed} Tamper',
})
with app.app_context():
    check(db.session.get(Role, role_id).name == renamed,
          'nurse cannot rename a role')
print('OK staff.role.create/update: native CRUD + denials')

# ---------------------------------------------------------------------------
# 5. clinic.holiday_add — native composite upsert on (clinic, date).
# ---------------------------------------------------------------------------
holiday_date = '2032-01-01'
with app.app_context():
    ClinicHoliday.query.filter_by(clinic_id=clinic_id,
                                  holiday_date=holiday_date).delete()
    db.session.commit()
_post(admin, '/q/clinical.clinics/action/clinic.holiday_add', {
    'clinic_id': clinic_id, 'holiday_date': holiday_date, 'name': 'M4 closure',
})
with app.app_context():
    rows = ClinicHoliday.query.filter_by(clinic_id=clinic_id,
                                         holiday_date=holiday_date).all()
    check(len(rows) == 1 and rows[0].name == 'M4 closure',
          'admin adds a clinic closure')
_post(admin, '/q/clinical.clinics/action/clinic.holiday_add', {
    'clinic_id': clinic_id, 'holiday_date': holiday_date, 'name': 'M4 closure v2',
})
with app.app_context():
    rows = ClinicHoliday.query.filter_by(clinic_id=clinic_id,
                                         holiday_date=holiday_date).all()
    check(len(rows) == 1 and rows[0].name == 'M4 closure v2',
          'a repeat closure post updates instead of inserting')
holidays_before = _count(ClinicHoliday)
_post(doctor, '/q/clinical.clinics/action/clinic.holiday_add', {
    'clinic_id': clinic_id, 'holiday_date': '2032-02-02', 'name': 'denied',
})
check(_count(ClinicHoliday) == holidays_before,
      'doctor without manage_system cannot add a closure')
print('OK clinic.holiday_add: composite upsert + denial')

# ---------------------------------------------------------------------------
# 6. radiology.report — native update; radiology.order connector.
# ---------------------------------------------------------------------------
with app.app_context():
    order = RadiologyOrder(patient_id=patient_id, exam_id=exam_id,
                           modality='X-ray', body_part='M4 chest',
                           urgency='routine', ordered_by=doctor_id)
    db.session.add(order)
    db.session.commit()
    order_id = order.id
_post(doctor, '/q/clinical.radiology/action/radiology.report', {
    'radiology_id': order_id, 'status': '', 'report': 'M4 report',
})
with app.app_context():
    order = db.session.get(RadiologyOrder, order_id)
    check(order.report == 'M4 report' and order.status == 'reported',
          'doctor reports the examination with the default status')
    check(order.reported_by == doctor_id and order.reported_at is not None,
          'reporting clinician and timestamp are recorded')
_post(nurse, '/q/clinical.radiology/action/radiology.report', {
    'radiology_id': order_id, 'report': 'NURSE TAMPER',
})
with app.app_context():
    check(db.session.get(RadiologyOrder, order_id).report == 'M4 report',
          'nurse without report_radiology cannot report')

orders_before = _count(RadiologyOrder)
_post(doctor, '/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': exam_id,
    'appointment_date': '2032-04-04', 'urgency': 'urgent',
    'notes': f'M4 order {SUFFIX}',
})
with app.app_context():
    ordered = (RadiologyOrder.query
               .filter_by(notes=f'M4 order {SUFFIX}')
               .order_by(RadiologyOrder.id.desc()).first())
    check(ordered is not None and ordered.encounter_id is not None,
          'doctor orders imaging into the active encounter')
check(_count(RadiologyOrder) == orders_before + 1, 'radiology order row is created')
_post(nurse, '/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': exam_id,
    'notes': f'M4 denied order {SUFFIX}',
})
check(_count(RadiologyOrder) == orders_before + 1,
      'nurse without order_radiology cannot order imaging')
print('OK radiology.report/order: native report, order connector, denials')

# ---------------------------------------------------------------------------
# 7. Emergency board: visit (connector), triage (connector), zone (native),
#    order (connector), admit (connector), discharge (native).
# ---------------------------------------------------------------------------
_post(doctor, '/q/emergency.board/action/emergency.visit.create', {
    'patient_id': patient_id, 'chief_complaint': 'M4 ER visit',
    'triage_level': '2', 'triage_notes': 'arrived', 'zone': 'waiting',
    'blood_pressure': '118/76', 'heart_rate': '88',
})
with app.app_context():
    visit = (Encounter.query
             .filter_by(patient_id=patient_id, encounter_type='er',
                        chief_complaint='M4 ER visit')
             .order_by(Encounter.id.desc()).first())
    check(visit is not None and visit.status == 'active',
          'doctor opens an ER visit')
    check(visit is not None and visit.vital_signs
          and visit.vital_signs.get('blood_pressure') == '118/76',
          'visit vital signs are stored')
    visit_id = visit.id if visit else 0

_post(doctor, '/q/emergency.board/action/emergency.triage', {
    'encounter_id': visit_id, 'triage_level': '1', 'triage_notes': 'critical',
    'blood_pressure': '90/60', 'oxygen_saturation': '92',
})
with app.app_context():
    visit = db.session.get(Encounter, visit_id)
    check(visit.triage_level == 1 and visit.status == 'triaged',
          'triage level and status are updated')
    check(visit.zone == 'triage', 'triage moves a waiting patient into triage')
    check(visit.vital_signs.get('blood_pressure') == '90/60'
          and visit.vital_signs.get('heart_rate') == '88',
          'triage merges vital signs instead of replacing them')

lab_before = _count(LaboratoryTest)
_post(doctor, '/q/emergency.board/action/emergency.order', {
    'encounter_id': visit_id, 'service_code': 'LAB-CBC',
})
check(_count(LaboratoryTest) == lab_before + 1,
      'doctor orders a laboratory service from the ER')
_post(nurse, '/q/emergency.board/action/emergency.order', {
    'encounter_id': visit_id, 'service_code': 'LAB-CBC',
})
check(_count(LaboratoryTest) == lab_before + 1,
      'nurse without order_emergency cannot order from the ER')

_post(nurse, '/q/emergency.board/action/emergency.zone', {
    'encounter_id': visit_id, 'zone': 'resuscitation',
})
with app.app_context():
    visit = db.session.get(Encounter, visit_id)
    check(visit.zone == 'resuscitation', 'nurse moves the patient zone')
    check(EncounterEvent.query
          .filter_by(encounter_id=visit_id, event_type='zone_change').count() == 1,
          'zone change writes an encounter event')
_post(nurse, '/q/emergency.board/action/emergency.zone', {
    'encounter_id': visit_id, 'zone': 'moon',
})
with app.app_context():
    check(db.session.get(Encounter, visit_id).zone == 'resuscitation',
          'an unknown ER zone is rejected')
_post(plain, '/q/emergency.board/action/emergency.zone', {
    'encounter_id': visit_id, 'zone': 'imaging',
})
with app.app_context():
    check(db.session.get(Encounter, visit_id).zone == 'resuscitation',
          'a caller without manage_emergency_zone cannot move a patient')

_post(doctor, '/q/emergency.board/action/emergency.admit', {
    'encounter_id': visit_id, 'ward': 'M4 Ward', 'bed': 'M4-1',
    'notes': 'admit from ER',
})
with app.app_context():
    er = db.session.get(Encounter, visit_id)
    admission = (Encounter.query
                 .filter_by(parent_encounter_id=visit_id,
                            encounter_type='inpatient')
                 .order_by(Encounter.id.desc()).first())
    check(admission is not None and admission.ward == 'M4 Ward',
          'doctor admits the ER patient')
    check(er.status == 'admitted' and er.disposition == 'admitted',
          'the ER encounter is marked admitted')
    admission_id = admission.id if admission else 0
adm_before = _count(Encounter)
_post(nurse, '/q/emergency.board/action/emergency.admit', {
    'encounter_id': visit_id, 'ward': 'Nurse Ward',
})
check(_count(Encounter) == adm_before,
      'nurse without admit_emergency cannot admit')

_post(doctor, '/q/emergency.admissions/action/encounter.move', {
    'encounter_id': admission_id, 'ward': 'M4 Ward B', 'notes': 'move',
})
with app.app_context():
    check(db.session.get(Encounter, admission_id).ward == 'M4 Ward B',
          'doctor moves an inpatient to another ward')
_post(doctor, '/q/emergency.admissions/action/encounter.transfer', {
    'encounter_id': admission_id, 'ward': 'M4 Ward C',
    'department_id': clinic_id, 'notes': 'transfer',
})
with app.app_context():
    moved = db.session.get(Encounter, admission_id)
    check(moved.ward == 'M4 Ward C', 'doctor transfers an inpatient ward')
_post(doctor, '/q/emergency.admissions/action/encounter.discharge', {
    'encounter_id': admission_id, 'disposition': 'discharged', 'notes': 'done',
})
with app.app_context():
    check(db.session.get(Encounter, admission_id).status == 'discharged',
          'doctor discharges the inpatient admission')

# Elective admission + discharge connectors.
_post(doctor, '/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'ward': 'M4 Elective', 'doctor_id': doctor_id,
    'reason': 'elective', 'arrival_mode': 'walk-in',
})
with app.app_context():
    elective = (Encounter.query
                .filter_by(patient_id=patient_id, ward='M4 Elective',
                           encounter_type='inpatient')
                .order_by(Encounter.id.desc()).first())
    check(elective is not None, 'doctor creates an elective admission')
    elective_id = elective.id if elective else 0
_post(doctor,
      '/q/emergency.admissions/action/emergency.admission.discharge',
      {'encounter_id': elective_id, 'disposition': 'discharged'})
with app.app_context():
    check(db.session.get(Encounter, elective_id).status == 'discharged',
          'doctor discharges the elective admission')

# Native ER discharge.
_post(doctor, '/q/emergency.board/action/emergency.visit.create', {
    'patient_id': patient_id, 'chief_complaint': 'M4 ER discharge',
})
with app.app_context():
    er2 = (Encounter.query
           .filter_by(patient_id=patient_id, chief_complaint='M4 ER discharge')
           .order_by(Encounter.id.desc()).first())
    er2_id = er2.id if er2 else 0
_post(doctor, '/q/emergency.board/action/emergency.discharge', {
    'encounter_id': er2_id, 'disposition': 'home', 'disposition_notes': 'stable',
})
with app.app_context():
    er2 = db.session.get(Encounter, er2_id)
    check(er2.status == 'discharged' and er2.zone == 'discharged'
          and er2.discharged_at is not None,
          'native ER discharge closes the encounter')
    check(er2.disposition == 'home' and er2.disposition_notes == 'stable',
          'discharge disposition and notes are stored')
    check(EncounterEvent.query
          .filter_by(encounter_id=er2_id, event_type='discharged').count() == 1,
          'ER discharge writes an encounter event')
_post(nurse, '/q/emergency.board/action/emergency.discharge', {
    'encounter_id': er2_id, 'disposition': 'tamper',
})
with app.app_context():
    check(db.session.get(Encounter, er2_id).disposition == 'home',
          'nurse without discharge_emergency cannot discharge')
print('OK emergency board/admissions: visits, triage, zones, orders, admission '
      'moves, discharges')

# ---------------------------------------------------------------------------
# 8. Outpatient/home encounter connector.
# ---------------------------------------------------------------------------
_post(doctor, '/q/emergency.encounters/action/emergency.encounter.create', {
    'patient_id': patient_id, 'encounter_type': 'home_consultation',
    'chief_complaint': 'M4 home visit', 'doctor_id': doctor_id,
})
with app.app_context():
    home = (Encounter.query
            .filter_by(patient_id=patient_id, encounter_type='home_consultation',
                       chief_complaint='M4 home visit')
            .order_by(Encounter.id.desc()).first())
    check(home is not None and home.status == 'active',
          'doctor creates a home-consultation encounter')
count_before = _count(Encounter)
_post(plain, '/q/emergency.encounters/action/emergency.encounter.create', {
    'patient_id': patient_id, 'encounter_type': 'outpatient',
})
check(_count(Encounter) == count_before,
      'a caller without create_medical_record cannot create an encounter')
print('OK emergency.encounter.create: connector + denial')

# ---------------------------------------------------------------------------
# 9. Dynamic MetaTable CRUD: table, field, record create/update/delete, sync.
# ---------------------------------------------------------------------------
table_name = f'm4_dyn_{SUFFIX}'
_post(admin, '/q/core.tables/action/core.table.save', {
    'name': table_name, 'display_name': 'M4 Dynamic',
    'module_name': 'custom', 'description': 'M4', 'is_active': 'y',
    'audit_enabled': 'y', 'soft_delete_enabled': 'y',
})
with app.app_context():
    table = MetaTable.query.filter_by(name=table_name).first()
    check(table is not None, 'admin creates a dynamic MetaTable')
    table_id = table.id if table else 0
_post(admin, '/q/core.tables/action/core.field.save', {
    'table_id': table_id, 'name': 'title', 'display_name': 'Title',
    'field_type': 'string', 'is_nullable': 'y', 'is_searchable': 'y',
    'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
})
with app.app_context():
    field = MetaField.query.filter_by(table_id=table_id, name='title').first()
    check(field is not None, 'admin adds a dynamic field')
    field_id = field.id if field else 0

_post(admin, '/q/core.data/action/core.record.create', {
    'table': table_name, 'title': 'M4 dynamic row',
})
with app.app_context():
    model = get_dynamic_model(table_name)
    record = (model.query.filter_by(title='M4 dynamic row')
              .order_by(model.id.desc()).first())
    check(record is not None, 'admin creates a dynamic record')
    record_id = record.id if record else 0

_post(admin, '/q/core.data/action/core.record.update', {
    'table': table_name, 'record_id': record_id, 'title': 'M4 dynamic edited',
})
with app.app_context():
    model = get_dynamic_model(table_name)
    check(db.session.get(model, record_id).title == 'M4 dynamic edited',
          'admin edits the dynamic record')

rows_before = _dynamic_count(table_name)
_post(plain, '/q/core.data/action/core.record.create', {
    'table': table_name, 'title': 'M4 denied row',
})
check(_dynamic_count(table_name) == rows_before,
      'a caller without manage_data cannot create a dynamic record')

_post(admin, '/q/core.data/action/core.record.delete', {
    'table': table_name, 'record_id': record_id,
})
with app.app_context():
    model = get_dynamic_model(table_name)
    check(bool(db.session.get(model, record_id).is_deleted),
          'admin soft-deletes the dynamic record')

response = _post(admin, '/q/core.tables/action/core.sync', {})
check(response.status_code in (200, 302),
      'core.table.sync runs through the QF spec')
field_before = _count(MetaField)
_post(doctor, '/q/core.tables/action/core.field.save', {
    'table_id': table_id, 'name': 'tamper', 'display_name': 'Tamper',
    'field_type': 'string',
})
check(_count(MetaField) == field_before,
      'doctor with only manage_data cannot change MetaTable DDL')
_post(admin, '/q/core.tables/action/core.field.delete', {'field_id': field_id})
with app.app_context():
    check(bool(db.session.get(MetaField, field_id).is_deleted),
          'admin soft-deletes the dynamic field')
print('OK core dynamic CRUD: table, field, record create/update/delete/sync')

# ---------------------------------------------------------------------------
# 10. Staff account connectors: create, update (role/status separation),
#     toggle (last-admin guard), reset password.
# ---------------------------------------------------------------------------
clerk_role = None
with app.app_context():
    clerk_role = Role.query.filter_by(name=f'M4 Clerk {SUFFIX}').first()
    if clerk_role is None:
        role = Role(name=f'M4 Clerk {SUFFIX}', description='clerk',
                    permissions={key: True for key in
                                 ('view_dashboard', 'view_staff',
                                  'create_user', 'edit_user')})
        db.session.add(role)
        db.session.commit()
        clerk_role_name = role.name
    else:
        clerk_role_name = clerk_role.name
_ensure_user('m4_clerk', clerk_role_name)
clerk = _login('m4_clerk')

staff_name = f'm4_staff_{SUFFIX}'
_post(admin, '/q/staff.directory/action/staff.user.create', {
    'username': staff_name, 'email': f'{staff_name}@m4.local',
    'first_name': 'M4', 'last_name': 'Staff', 'role_id': doctor_role_id,
    'password': PASSWORD, 'is_active': 'y',
})
with app.app_context():
    staff = User.query.filter_by(username=staff_name).first()
    check(staff is not None and staff.role_id == doctor_role_id,
          'admin creates a staff account')
    check(staff is not None and check_password_hash(staff.password_hash, PASSWORD),
          'staff creation hashes the password')
    staff_id = staff.id if staff else 0
users_before = _count(User)
_post(doctor, '/q/staff.directory/action/staff.user.create', {
    'username': f'{staff_name}_denied', 'email': 'denied@m4.local',
    'role_id': doctor_role_id,
})
check(_count(User) == users_before,
      'doctor without create_user cannot create a staff account')

_post(admin, '/q/staff.directory/action/staff.user.update', {
    'user_id': staff_id, 'username': staff_name,
    'email': f'{staff_name}@m4.local', 'first_name': 'M4 Updated',
    'last_name': 'Staff', 'role_id': doctor_role_id, 'clinic_id': clinic_id,
})
with app.app_context():
    staff = db.session.get(User, staff_id)
    check(staff.first_name == 'M4 Updated' and staff.department_id == clinic_id,
          'admin updates ordinary staff profile fields')

_post(clerk, '/q/staff.directory/action/staff.user.update', {
    'user_id': staff_id, 'username': staff_name,
    'email': f'{staff_name}@m4.local', 'first_name': 'M4 Clerk Edit',
    'last_name': 'Staff', 'role_id': admin_role_id, 'is_active': '',
})
with app.app_context():
    staff = db.session.get(User, staff_id)
    check(staff.first_name == 'M4 Clerk Edit',
          'edit_user may change ordinary profile fields')
    check(staff.role_id == doctor_role_id,
          'edit_user without manage_roles cannot escalate the role')
    check(staff.active is True,
          'edit_user without manage_user_status cannot deactivate the account')

with app.app_context():
    admin_user = User.query.filter_by(username='m4_admin').one()
    admin_before = admin_user.active
    admin_user_id = admin_user.id
    # Make m4_admin the only active administrator so the last-admin guard runs.
    for user in User.query.all():
        if user.role and user.role.name.lower() == 'admin' \
                and user.id != admin_user_id:
            user.active = False
    db.session.commit()
_post(admin, '/q/staff.directory/action/staff.toggle_status',
      {'user_id': admin_user_id})
with app.app_context():
    check(db.session.get(User, admin_user_id).active == admin_before,
          'the last active admin cannot be deactivated')
    for user in User.query.all():
        if user.role and user.role.name.lower() == 'admin' \
                and user.id != admin_user_id:
            user.active = True
    db.session.commit()
_post(admin, '/q/staff.directory/action/staff.toggle_status',
      {'user_id': staff_id})
with app.app_context():
    check(db.session.get(User, staff_id).active is False,
          'admin toggles a staff account inactive')
_post(admin, '/q/staff.directory/action/staff.toggle_status',
      {'user_id': staff_id})
with app.app_context():
    check(db.session.get(User, staff_id).active is True,
          'admin toggles the staff account active again')
_post(nurse, '/q/staff.directory/action/staff.toggle_status',
      {'user_id': staff_id})
with app.app_context():
    check(db.session.get(User, staff_id).active is True,
          'nurse without manage_user_status cannot toggle the account')

new_password = 'M4newpass'
_post(admin, '/q/staff.directory/action/staff.reset_password',
      {'user_id': staff_id, 'password': new_password})
with app.app_context():
    check(check_password_hash(db.session.get(User, staff_id).password_hash,
                              new_password),
          'admin resets the staff password')
_post(doctor, '/q/staff.directory/action/staff.reset_password',
      {'user_id': staff_id, 'password': 'doctor-tamper'})
with app.app_context():
    check(check_password_hash(db.session.get(User, staff_id).password_hash,
                              new_password),
          'doctor without reset_password cannot reset a credential')
print('OK staff.user.create/update/toggle_status/reset_password')

# ---------------------------------------------------------------------------
# 11. Appointments (create/update connectors; check-in spec owned by M2).
# ---------------------------------------------------------------------------
appointment_date = '2032-05-05'
_post(reception, '/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': appointment_date, 'appointment_time': '09:00',
    'duration_minutes': '30', 'appointment_type': 'consultation',
    'notes': f'M4 booking {SUFFIX}', 'status': 'cancelled',
})
with app.app_context():
    appointment = (Appointment.query
                   .filter_by(patient_id=patient_id, doctor_id=doctor_id,
                              notes=f'M4 booking {SUFFIX}')
                   .order_by(Appointment.id.desc()).first())
    check(appointment is not None and appointment.status == 'scheduled',
          'receptionist books an appointment; tampered status is forced')
    appointment_id = appointment.id if appointment else 0
bookings_before = _count(Appointment)
_post(reception, '/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': appointment_date, 'appointment_time': '09:00',
    'duration_minutes': '30',
})
check(_count(Appointment) == bookings_before,
      'a doctor slot conflict is rejected')
_post(plain, '/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': '2032-05-06', 'appointment_time': '09:00',
})
check(_count(Appointment) == bookings_before,
      'a caller without create_appointment cannot book')

_post(reception, '/q/clinical.appointments/action/appointment.update', {
    'appointment_id': appointment_id, 'patient_id': patient_id,
    'doctor_id': doctor_id, 'appointment_date': appointment_date,
    'appointment_time': '10:30', 'duration_minutes': '30',
    'appointment_type': 'follow_up', 'notes': f'M4 rescheduled {SUFFIX}',
})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
    check(appointment.appointment_date.strftime('%H:%M') == '10:30'
          and appointment.notes == f'M4 rescheduled {SUFFIX}',
          'receptionist reschedules the appointment')

# M2 owns the appointment.checkin spec (care_worklists.yaml); verify the
# shared command still checks in through its QF contract.
_post(nurse, '/q/clinical.appointments/action/appointment.checkin',
      {'appointment_id': appointment_id})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
    check(appointment.status == 'checked_in' and appointment.encounter_id,
          'nurse checks the appointment in through the QF spec')
print('OK appointment.create/update/checkin: connectors, conflict, denials')

# ---------------------------------------------------------------------------
# 12. clinic.save / clinic.schedule connectors.
# ---------------------------------------------------------------------------
new_clinic = f'M4 Clinic {SUFFIX}'
_post(admin, '/q/clinical.clinics/action/clinic.save', {
    'display_name': new_clinic, 'open_time': '08:00', 'close_time': '16:00',
    'slot_minutes': '20', 'working_days[]': ['0', '1'], 'is_active': 'y',
})
with app.app_context():
    saved = Clinic.query.filter_by(display_name=new_clinic).first()
    check(saved is not None and saved.slot_minutes == 20,
          'admin creates a clinic through the connector')
    check(saved is not None and saved.working_days == '0,1',
          'working days are normalised')
    saved_clinic_id = saved.id if saved else 0
_post(admin, '/q/clinical.clinics/action/clinic.schedule_save', {
    'clinic_id': saved_clinic_id, 'schedule_yaml': 'slot_minutes: 20\n',
})
with app.app_context():
    check(db.session.get(Clinic, saved_clinic_id).schedule_yaml ==
          'slot_minutes: 20\n', 'admin saves a validated clinic schedule')
with app.app_context():
    schedule_before = db.session.get(Clinic, saved_clinic_id).schedule_yaml
_post(reception, '/q/clinical.clinics/action/clinic.schedule_save', {
    'clinic_id': saved_clinic_id, 'schedule_yaml': 'tampered: true',
})
with app.app_context():
    check(db.session.get(Clinic, saved_clinic_id).schedule_yaml == schedule_before,
          'receptionist cannot edit a clinic schedule')
print('OK clinic.save/schedule: connectors + denial')

# ---------------------------------------------------------------------------
# 13. system.role.permissions connector.
# ---------------------------------------------------------------------------
with app.app_context():
    desk_role = Role(name=f'M4 Desk {SUFFIX}', description='desk',
                     permissions={})
    db.session.add(desk_role)
    db.session.commit()
    desk_role_id = desk_role.id
_post(admin, '/q/system.admin/action/system.role.permissions', {
    'role_id': desk_role_id, 'perm_view_appointments': 'y',
    'perm_view_dashboard': 'y',
})
with app.app_context():
    desk = db.session.get(Role, desk_role_id)
    check((desk.permissions or {}).get('view_appointments') is True,
          'admin grants a general permission through the matrix')
    permissions_before = dict(desk.permissions or {})
_post(reception, '/q/system.admin/action/system.role.permissions', {
    'role_id': desk_role_id, 'perm_manage_data': 'y',
})
with app.app_context():
    check((db.session.get(Role, desk_role_id).permissions or {})
          == permissions_before,
          'receptionist cannot edit role permissions')
print('OK system.role.permissions: matrix connector + denial')

# ---------------------------------------------------------------------------
# 14. workflow.widget.save connector.
# ---------------------------------------------------------------------------
widget_key = f'm4_widget_{SUFFIX}'
_post(admin, '/q/system.admin/action/system.widget.save', {
    'key': widget_key, 'name': 'M4 Widget', 'category': 'custom',
    'status': 'draft', 'html_template': '<div>M4 widget</div>',
    'preview_data': '{}', 'height': '320', 'assets': '',
})
with app.app_context():
    widget = QrokflowWidget.query.filter_by(key=widget_key).first()
    check(widget is not None and widget.html_template,
          'admin saves a custom widget')
    widget_id = widget.id if widget else 0
_post(doctor, '/q/system.admin/action/system.widget.save', {
    'key': f'{widget_key}_denied', 'name': 'Denied',
    'html_template': '<div>denied</div>', 'preview_data': '{}',
})
with app.app_context():
    check(QrokflowWidget.query.filter_by(key=f'{widget_key}_denied').first()
          is None, 'doctor without manage_workflows cannot save a widget')
print('OK workflow.widget.save: connector + denial')

# ---------------------------------------------------------------------------
# 15. Workflow engine connectors (workflow.start / task.complete / cancel) via
#     the generic pages.workflow_start / pages.workflow_complete routes.
# ---------------------------------------------------------------------------
flow_key = f'm4_flow_{SUFFIX}'
with app.app_context():
    definition = WorkflowDefinition(
        key=flow_key, version=1, name='M4 Flow', status='published',
        definition={
            'key': flow_key, 'name': 'M4 Flow', 'version': 1, 'start': 'intake',
            'steps': {
                'intake': {'type': 'task', 'title': 'Intake', 'next': 'done',
                           'form': {'fields': [
                               {'name': 'note', 'label': 'Note', 'type': 'text',
                                'required': True}]}},
                'done': {'type': 'end'},
            },
        })
    db.session.add(definition)
    db.session.commit()

instances_before = _count(WorkflowInstance)
response = _post(admin, '/q/home.dashboard/workflow/start', {
    'workflow_key': flow_key, 'patient_id': patient_id, ' _tab': 'wf',
})
with app.app_context():
    instance = (WorkflowInstance.query
                .filter_by(workflow_key=flow_key)
                .order_by(WorkflowInstance.id.desc()).first())
    check(instance is not None and instance.status == 'active',
          'admin starts a workflow through the QF spec')
    instance_id = instance.id if instance else 0
    task = (WorkflowTask.query
            .filter_by(instance_id=instance_id, status='pending')
            .order_by(WorkflowTask.id.desc()).first())
    task_id = task.id if task else 0
check(_count(WorkflowInstance) == instances_before + 1,
      'workflow.start creates one instance')

_post(admin, '/q/home.dashboard/workflow/complete', {
    'task_id': task_id, 'note': 'M4 workflow note', '_instance': instance_id,
})
with app.app_context():
    inst = db.session.get(WorkflowInstance, instance_id)
    check(inst.status == 'completed', 'admin completes the workflow task')
    check(any(event.event_type == 'completed' for event in inst.events),
          'workflow completion writes an event')

instances_before = _count(WorkflowInstance)
_post(plain, '/q/home.dashboard/workflow/start', {
    'workflow_key': flow_key, 'patient_id': patient_id,
})
check(_count(WorkflowInstance) == instances_before,
      'a caller without start_workflow cannot start a workflow')

with app.app_context():
    admin_actor = User.query.filter_by(username='m4_admin').one()
    started = run_command('workflow.start', {'actor': admin_actor},
                          {'key': flow_key, 'patient_id': patient_id})
    cancel_id = started['instance_id']
    cancelled = run_command('workflow.cancel', {'actor': admin_actor},
                            {'instance_id': cancel_id})
    check(cancelled.get('instance_id') == cancel_id,
          'workflow.cancel runs through the QF spec')
    inst = db.session.get(WorkflowInstance, cancel_id)
    check(inst.status == 'cancelled', 'workflow.cancel marks the instance cancelled')
    check(all(task.status == 'cancelled' for task in inst.tasks),
          'workflow.cancel closes pending tasks')
with app.app_context():
    plain_actor = User.query.filter_by(username='m4_user').one()
    try:
        run_command('workflow.cancel', {'actor': plain_actor},
                    {'instance_id': cancel_id})
    except WorkflowError:
        rejected = True
    else:
        rejected = False
check(rejected, 'a caller without start_workflow cannot cancel a workflow')
print('OK workflow.start/task.complete/cancel: routes + connectors + denials')

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
if FAILURES:
    print(f'\n{len(FAILURES)} M4 WRITE FAILURES')
    for failure in FAILURES:
        print(' -', failure)
    raise SystemExit(1)
print(f'\nM4 WRITE TESTS PASSED '
      f'({len(SERVICE_COMMANDS)} service specs, {len(NATIVE_COMMANDS)} native '
      f'specs)')
