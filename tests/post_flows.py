import os, sys, json
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (User, Role, Patient, Appointment, MedicalRecord, LaboratoryTest,
                    Billing, MetaTable, MetaField, FormTemplate, FormSubmission,
                    Module, MenuItem, QuickAction, AuditLog)

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()

def post(path, data, label):
    r = c.post(path, data=data, follow_redirects=True)
    body = r.get_data(as_text=True)
    err = 'Error ' in body or 'error' in body.lower() and ('Traceback' in body or 'Internal Server Error' in body)
    print(f"{'OK ' if r.status_code < 400 else 'FAIL'} {r.status_code} {label} <- {path}")
    if r.status_code >= 400:
        print(body[:1500])
        raise SystemExit(1)
    return r, body

r = c.post('/auth/login', data={'username':'admin','password':'admin123'}, follow_redirects=True)
assert b'Invalid username' not in r.data
print('OK login')

# 1. Patient
r, body = post('/q/patient.list/action/patient.create', {
    'first_name':'Jane','last_name':'Doe','date_of_birth':'1990-05-12','gender':'F',
    'phone':'+1-555-0100','email':'jane.doe@example.com','street_address':'1 Main St',
    'city':'Testville','state':'TS','zip_code':'12345','country':'USA',
    'emergency_name':'John Doe','emergency_relationship':'Spouse','emergency_phone':'+1-555-0101',
    'insurance_provider':'Acme Health','insurance_policy':'POL-1','insurance_group':'G1','insurance_member_id':'M1',
}, 'create patient')
with app.app_context():
    p = Patient.query.filter_by(first_name='Jane').first()
    assert p, 'patient not persisted'
    pid = p.id
    print('   patient id', pid, p.patient_number)

# 2. Appointment
post('/q/clinical.appointments/action/appointment.create', {
    'patient_id':pid,'doctor_id':1,'appointment_date':'2026-11-25','appointment_time':'10:30',
    'duration_minutes':'30','appointment_type':'consultation','notes':'First visit',
}, 'create appointment')

# 3. Medical record
post('/q/clinical.records/action/medical_record.create', {
    'patient_id':pid,'chief_complaint':'Headache','blood_pressure':'120/80','heart_rate':'72',
    'temperature':'36.7','weight':'65','height':'170','primary_diagnosis':'Tension headache',
    'primary_diagnosis_code':'G44.2','treatment_plan':'Rest and hydration',
    'medication_name':'Paracetamol','medication_dosage':'500mg','medication_frequency':'TID',
    'medication_duration':'3 days','notes':'Follow up in a week',
}, 'create medical record')

# 4. Lab test
post('/q/clinical.labs/action/lab.create', {'patient_id':pid,'test_type':'Complete Blood Count (CBC)','notes':'Routine'}, 'create lab test')

# 5. Billing
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id':pid,'invoice_date':'2026-11-24',
    'service_name[]':['Consultation'],'service_amount[]':['150'],
    'service_quantity[]':['1'],
}, 'create bill')
with app.app_context():
    b = Billing.query.first(); bid=b.id
    print('   bill', b.invoice_number, b.total_amount)

# 6. Payment
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id':bid,'payment_amount':'100','payment_method':'cash','payment_notes':'partial',
}, 'record payment')

# 7. Staff user
post('/q/staff.directory/action/staff.user.create', {
    'username':'drhouse','email':'house@example.com','first_name':'Gregory','last_name':'House',
    'employee_id':'EMP-100','role_id':'2','is_active':'y','password':'password123',
}, 'create staff')

# 8. Role
post('/q/staff.directory/action/staff.role.create', {
    'name':'Lab Tech','description':'Laboratory technician','is_active':'y',
}, 'create role')

# 9. Module
post('/q/system.admin/action/system.module.save', {
    'name':'laboratory','display_name':'Laboratory','description':'Lab module',
    'icon':'fas fa-flask','color':'#6610f2','sort_order':'9','is_active':'y',
}, 'create module')

# 10. Dynamic table
post('/q/core.tables/action/core.table.save', {
    'name':'vitals','display_name':'Vitals','module_name':'clinical_operations',
    'description':'Vital signs','is_active':'y','audit_enabled':'y','soft_delete_enabled':'y',
}, 'create dynamic table')
with app.app_context():
    mt = MetaTable.query.filter_by(name='vitals').first(); mtid=mt.id
    patients_mtid = MetaTable.query.filter_by(name='patients').first().id
    print('   meta table id', mtid)

# 11. Meta field
post(f'/q/core.tables/action/core.field.save', {
    'table_id': mtid, 'name':'patient_id','display_name':'Patient','field_type':'foreign_key',
    'related_table_id':str(patients_mtid),
    'display_field':'first_name,last_name','relationship_type':'many_to_one',
    'max_length':'','display_order':'0','is_nullable':'y','is_visible_in_list':'y','is_visible_in_form':'y',
}, 'add FK field')
post(f'/q/core.tables/action/core.field.save', {
    'table_id': mtid, 'name':'temperature','display_name':'Temperature','field_type':'float','max_length':'',
    'display_order':'1','is_nullable':'y','is_visible_in_list':'y','is_visible_in_form':'y',
}, 'add float field')
post(f'/q/core.tables/action/core.field.save', {
    'table_id': mtid, 'name':'notes','display_name':'Notes','field_type':'text','max_length':'',
    'display_order':'2','is_nullable':'y','is_visible_in_list':'y','is_visible_in_form':'y',
}, 'add text field')

# 12. Dynamic record
post('/q/core.data/action/core.record.create', {
    'table':'vitals', 'patient_id':str(pid),'temperature':'37.1','notes':'Normal',
}, 'create dynamic record')

# 13. Form template + fields + submission
post('/q/forms.builder/action/forms.template.save', {
    'name':'vitals_form','display_name':'Vitals Form','description':'Capture vitals',
    'table_id':str(mtid),'is_active':'y',
}, 'create form')
with app.app_context():
    ft = FormTemplate.query.filter_by(name='vitals_form').first(); fid=ft.id
    print('   form id', fid)
post('/q/forms.builder/action/forms.field.save', {
    'form_id': fid, 'field_type':'number','name':'temperature','label':'Temperature','display_order':'0',
    'is_visible':'y','table_field_mapping':'temperature','max_file_size':'10',
    'drawing_tools':'pen','canvas_width':'800','canvas_height':'600',
    'stroke_colors':'#000000',
}, 'add form field')
r, body = post('/q/forms.builder/action/forms.submit', {'form_id': fid, 'temperature':'36.9'}, 'submit form')
with app.app_context():
    print('   submissions:', FormSubmission.query.count(), 'vitals rows:', db.session.execute(db.text('select count(*) from vitals')).scalar())

# 14. System extras
post('/q/system.admin/action/system.menu.save', {
    'name':'lab_menu','display_name':'Laboratory','icon':'fas fa-flask','color':'primary',
    'menu_type':'link','action_type':'path','action_target':'/q/system.admin','sort_order':'8',
}, 'create menu item')
post('/q/system.admin/action/system.quick.save', {
    'name':'lab_quick','display_name':'Lab','icon':'fas fa-flask','color':'info',
    'action_type':'path','action_target':'/q/system.admin','is_active':'y','sort_order':'5',
}, 'create quick action')

# 15. Report export
for rt in ['patients','appointments','billing']:
    r = c.get(f'/q/reports.overview/export/{rt}')
    print(f"{'OK ' if r.status_code==200 else 'FAIL'} {r.status_code} export {rt} ({len(r.data)} bytes)")

with app.app_context():
    print('\nCOUNTS: patients=%d appointments=%d records=%d labs=%d bills=%d users=%d roles=%d modules=%d meta_tables=%d meta_fields=%d forms=%d submissions=%d audit=%d' % (
        Patient.query.count(), Appointment.query.count(), MedicalRecord.query.count(),
        LaboratoryTest.query.count(), Billing.query.count(), User.query.count(), Role.query.count(),
        Module.query.count(), MetaTable.query.count(), MetaField.query.count(),
        FormTemplate.query.count(), FormSubmission.query.count(), AuditLog.query.count()))
    b = Billing.query.first()
    print('BILL:', b.total_amount, b.paid_amount, b.payment_status)
print('\nALL POST FLOWS PASSED')
