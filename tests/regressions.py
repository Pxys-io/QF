"""Regression guards for the reported 500s and scheduling/staff bugs."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hms.extensions import db
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'test.db'))
from app import app
from hms.models import Appointment, Clinic, Patient, User

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)

for path in ['/', '/q/patient.list', '/q/clinical.appointments', '/q/clinical.records',
             '/q/clinical.records/new', '/q/clinical.appointments/new',
             '/q/staff.directory', '/q/staff.directory/new', '/q/clinical.labs/order',
             '/q/financial.billing/new']:
    r = c.get(path)
    assert r.status_code == 200, (path, r.status_code)
print('OK core pages 200')

# Staff list must render the seeded admin and newly created users.
r = c.get('/q/staff.directory')
html = r.get_data(as_text=True)
assert 'admin' in html and 'No Staff Members Found' not in html, 'staff list did not render users'
c.post('/q/staff.directory/action/staff.user.create', data={
    'username': 'drregression', 'email': 'drregression@example.com',
    'first_name': 'Reg', 'last_name': 'Doctor', 'employee_id': 'EMP-REG',
    'role_id': '2', 'clinic_id': '1', 'doctor_level': 'consultant',
    'is_active': 'y', 'password': 'password123',
}, follow_redirects=True)
r = c.get('/q/staff.directory')
assert 'drregression' in r.get_data(as_text=True), 'new staff not listed'
print('OK staff list + creation')

# Clinics / doctor level / availability APIs.
with app.app_context():
    clinics = Clinic.query.filter_by(is_active=True).all()
    assert len(clinics) >= 5, len(clinics)
    doctor = User.query.filter(User.doctor_level.isnot(None)).first()
    if not doctor:
        from werkzeug.security import generate_password_hash
        from hms.models import Role
        role = Role.query.filter_by(name='Doctor').first()
        doctor = User(username='regdoctor', email='regdoctor@example.com',
                      password_hash=generate_password_hash('password123'),
                      first_name='Reg', last_name='Doctor', role_id=role.id,
                      department_id=clinics[0].id, doctor_level='consultant', active=True)
        db.session.add(doctor); db.session.commit()
    if not doctor.department_id:
        doctor.department_id = clinics[0].id; db.session.commit()
    doctor_id, clinic_id = doctor.id, doctor.department_id
r = c.get(f'/q/api/query/clinical.doctors?clinic_id={clinic_id}&level=consultant')
rows = r.get_json()
assert rows, rows
r = c.get(f'/q/api/query/clinical.appointment_times?doctor_id={doctor_id}&date=2026-11-25&clinic_id={clinic_id}')
slots = r.get_json()
assert slots, 'no clinic slots returned'
print(f'OK doctor/clinic APIs ({len(rows)} doctors, {len(slots)} slots)')

# Patient-context form preselect + booking with clinic.
c.post('/q/patient.list/action/patient.create', data={
    'first_name': 'Context', 'last_name': 'Patient', 'date_of_birth': '1990-01-01',
    'gender': 'F', 'email': 'context@example.com',
}, follow_redirects=True)
with app.app_context():
    patient = Patient.query.filter_by(first_name='Context').first()
    patient_id = patient.id
for path in [f'/q/clinical.appointments/new?patient_id={patient_id}',
             f'/q/clinical.records/new?patient_id={patient_id}',
             f'/q/clinical.labs/order?patient_id={patient_id}',
             f'/q/financial.billing/new?patient_id={patient_id}']:
    r = c.get(path)
    assert r.status_code == 200, path
    assert f'value="{patient_id}"' in r.get_data(as_text=True), path
print('OK patient-context preselection')

c.post('/q/clinical.appointments/action/appointment.create', data={
    'patient_id': patient_id, 'doctor_id': doctor_id, 'clinic_id': clinic_id,
    'appointment_date': '2026-11-25', 'appointment_time': slots[0],
    'duration_minutes': '30', 'appointment_type': 'consultation',
    'return_patient_id': patient_id,
}, follow_redirects=True)
with app.app_context():
    appt = Appointment.query.filter_by(patient_id=patient_id).first()
    assert appt and appt.department_id == clinic_id, (appt, clinic_id)
print('OK appointment stores clinic and patient context')

print('REGRESSIONS PASSED')
