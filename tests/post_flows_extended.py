"""Extended write-path tests: edits, deletes, lab results, permissions, profile."""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (User, Role, Patient, Appointment, MedicalRecord, LaboratoryTest,
                    Billing, MetaTable, MetaField, FormTemplate, FormSubmission,
                    MenuItem, QuickAction, Module, AuditLog)

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
r = c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)
assert b'Invalid username' not in r.data
print('OK login')


def post(path, data, label, expect=200):
    r = c.post(path, data=data, follow_redirects=True)
    body = r.get_data(as_text=True)
    bad = r.status_code >= 400 or 'Traceback (most recent call last)' in body
    print(f"{'OK ' if not bad else 'FAIL'} {r.status_code} {label} <- {path}")
    if bad:
        print(body[:1200])
        raise SystemExit(1)
    return r, body


with app.app_context():
    patient = Patient.query.first()
    doctor = User.query.filter_by(username='drhouse').first() or User.query.first()
    appt = Appointment.query.first()
    record = MedicalRecord.query.first()
    lab = LaboratoryTest.query.first()
    bill = Billing.query.first()
    role = Role.query.filter_by(name='Doctor').first()
    user = User.query.filter_by(username='drhouse').first() or User.query.first()
    mt = MetaTable.query.filter_by(name='vitals').first()
    mf = MetaField.query.filter_by(table_id=mt.id).first() if mt else None
    form = FormTemplate.query.filter_by(name='vitals_form').first()
    menu = MenuItem.query.filter_by(name='lab_menu').first()
    quick = QuickAction.query.filter_by(name='lab_quick').first()
    ids = dict(patient=patient.id, doctor=doctor.id, appt=appt.id, record=record.id,
               lab=lab.id, bill=bill.id, role=role.id, user=user.id,
               mt=mt.id if mt else None, mf=mf.id if mf else None,
               form=form.id if form else None, menu=menu.id if menu else None,
               quick=quick.id if quick else None)
    print('ids:', ids)

# 1. Edit patient
post("/q/patient.list/action/patient.update", {
    'patient_id': ids['patient'], 'first_name': 'Janet', 'last_name': 'Doe', 'date_of_birth': '1990-05-12',
    'gender': 'F', 'phone': '+1-555-0199', 'email': 'janet.doe@example.com',
    'street_address': '2 Main St', 'city': 'Testville', 'state': 'TS',
    'zip_code': '12346', 'country': 'USA',
}, 'edit patient')
with app.app_context():
    assert Patient.query.get(ids['patient']).first_name == 'Janet'

# 2. Edit appointment
post("/q/clinical.appointments/action/appointment.update", {
    'appointment_id': ids['appt'], 'appointment_date': '2026-11-26', 'appointment_time': '11:00',
    'duration_minutes': '45', 'appointment_type': 'follow_up',
    'status': 'confirmed', 'notes': 'Rescheduled',
}, 'edit appointment')
with app.app_context():
    a = Appointment.query.get(ids['appt'])
    assert a.status == 'confirmed' and a.duration_minutes == 45

# 3. Enter lab results
post("/q/clinical.labs/action/lab.results", {
    'test_id': ids['lab'], 'result_Hemoglobin': '13.5 g/dL', 'range_Hemoglobin': '12-16 g/dL',
    'result_WBC': '6.2', 'range_WBC': '4-11',
    'notes': 'Normal range',
}, 'laboratory results')
with app.app_context():
    lt = db.session.get(LaboratoryTest, ids['lab'])
    assert lt.status == 'completed'
    assert lt.results.get('Hemoglobin') == '13.5 g/dL', lt.results
    print('   lab results saved:', lt.results)

# 4. Edit user
post("/q/staff.directory/action/staff.user.update", {
    'user_id': ids['user'], 'username': 'drhouse', 'email': 'house@example.com', 'first_name': 'Gregory',
    'last_name': 'House', 'employee_id': 'EMP-101', 'role_id': str(ids['role']),
    'is_active': 'y',
}, 'edit user')

# 5. Reset password / toggle status / restore
post("/q/staff.directory/action/staff.reset_password", {'user_id': ids['user']}, 'reset password')
post("/q/staff.directory/action/staff.toggle_status", {'user_id': ids['user']}, 'deactivate user')
post("/q/staff.directory/action/staff.toggle_status", {'user_id': ids['user']}, 'reactivate user')

# 6. Role permissions page (preserve manage rights for Doctor)
post("/q/system.admin/action/system.role.permissions", {
    'role_id': ids['role'],
    'perm_view_patients': 'y', 'perm_view_appointments': 'y',
    'perm_create_appointment': 'y', 'perm_view_reports': 'y',
}, 'update role permissions')
with app.app_context():
    r_ = Role.query.get(ids['role'])
    assert r_.permissions.get('view_patients') is True

# 7. Edit meta table + field
post("/q/core.tables/action/core.table.save", {
    'table_id': ids['mt'], 'display_name': 'Vital Signs', 'description': 'Vitals recorded per visit',
    'is_active': 'y', 'audit_enabled': 'y', 'soft_delete_enabled': 'y',
}, 'edit dynamic table')
post("/q/core.tables/action/core.field.save", {
    'table_id': ids['mt'], 'field_id': ids['mf'], 'name': 'patient_id', 'display_name': 'Patient Ref', 'field_type': 'foreign_key',
    'display_order': '0', 'is_nullable': 'y', 'is_visible_in_list': 'y',
    'is_visible_in_form': 'y', 'related_table_id': '', 'display_field': '',
}, 'edit dynamic field')

# 8. Dynamic record edit + create another then soft delete
post(f"/core/dynamic_table/vitals/{ids['patient']}/edit", {
    'temperature': '37.4', 'notes': 'Edited via test',
}, 'edit dynamic record (may 404 if id differs)') if False else None
# use a real vitals record id
with app.app_context():
    from packs.core_platform.services.dynamic import get_dynamic_model
    model = get_dynamic_model('vitals')
    vit = model.query.first()
    vit_id = vit.id if vit else None
if vit_id:
    post("/q/core.data/action/core.record.update", {
        'table': 'vitals', 'record_id': vit_id, 'temperature': '36.6', 'notes': 'Edited via test',
    }, 'edit dynamic record')
    post("/q/core.data/action/core.record.delete", {'table': 'vitals', 'record_id': vit_id}, 'soft delete dynamic record')

# 9. Edit menu + quick action
if ids['menu']:
    post('/q/system.admin/action/system.menu.save', {
        'menu_item_id': str(ids['menu']), 'name': 'lab_menu',
        'display_name': 'Laboratory', 'icon': 'fas fa-flask', 'color': 'primary',
        'menu_type': 'link', 'action_type': 'route',
        'action_target': 'system.list_modules', 'sort_order': '8',
    }, 'edit menu item')
if ids['quick']:
    post('/q/system.admin/action/system.quick.save', {
        'quick_action_id': str(ids['quick']), 'name': 'lab_quick',
        'display_name': 'Laboratory', 'icon': 'fas fa-flask', 'color': 'info',
        'action_type': 'path', 'action_target': '/q/system.admin',
        'is_active': 'y', 'sort_order': '5',
    }, 'edit quick action')

# 10. Profile password change and back
post('/auth/change_password', {
    'current_password': 'admin123', 'new_password': 'admin456',
    'confirm_password': 'admin456',
}, 'change password')
c2 = app.test_client()
r = c2.post('/auth/login', data={'username': 'admin', 'password': 'admin456'})
assert r.status_code in (302, 200), 'login with new password failed'
c2.post('/auth/change_password', data={
    'current_password': 'admin456', 'new_password': 'admin123',
    'confirm_password': 'admin123',
}, follow_redirects=True)
print('OK password change round-trip')

# 11. Default forms POST only
r = c.post('/q/forms.builder/action/forms.defaults.create', follow_redirects=True)
assert r.status_code == 200, r.status_code
print('OK default forms POST')

with app.app_context():
    print('\nCOUNTS: patients=%d appts=%d records=%d labs=%d bills=%d users=%d roles=%d meta_fields=%d forms=%d submissions=%d audit=%d' % (
        Patient.query.count(), Appointment.query.count(), MedicalRecord.query.count(),
        LaboratoryTest.query.count(), Billing.query.count(), User.query.count(),
        Role.query.count(), MetaField.query.count(), FormTemplate.query.count(),
        FormSubmission.query.count(), AuditLog.query.count()))
print('\nEXTENDED POST FLOWS PASSED')
