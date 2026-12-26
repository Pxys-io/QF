"""Workflow regressions: dictionaries, YAML scheduling, patient context, ER."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Clinic, Encounter, LaboratoryTest, Patient, User,
                        ServiceCatalog)

app.config['WTF_CSRF_ENABLED'] = False
app.config['CLINICAL_CODES_ONLINE'] = False

client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

with app.app_context():
    patient = Patient.query.filter_by(patient_number='PT-WORKFLOW').first()
    if not patient:
        patient = Patient(patient_number='PT-WORKFLOW', first_name='Work',
                          last_name='Flow', date_of_birth=date(1992, 3, 3),
                          gender='M')
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
    doctor = User.query.first()
    doctor_id = doctor.id
    clinic = Clinic.query.first()
    clinic_id = clinic.id

# --- Table-driven dictionaries -------------------------------------------
for path, minimum in [('/q/api/query/clinical.medications?q=a', 1),
                      ('/q/api/query/clinical.lab_types', 5),
                      ('/q/api/query/financial.services', 5)]:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    assert len(response.get_json()) >= minimum, (path, response.get_json())
print('OK dictionary APIs are table-driven')

for path in ('/q/clinical.records/new', '/q/clinical.medications',
             '/q/clinical.labs/order', '/q/clinical.labs/bulk',
             '/q/financial.billing/new'):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print('OK dictionary-backed forms render')

# --- YAML clinic scheduling -----------------------------------------------
yaml_text = '''slot_minutes: 30
weekly:
  monday: ["09:00-10:00"]
  tuesday: ["14:00-15:00"]
exceptions:
  "2026-12-25": []
'''
response = client.post(f'/q/clinical.clinics/action/clinic.schedule_save',
                       data={'clinic_id': clinic_id, 'schedule_yaml': yaml_text}, follow_redirects=True)
assert response.status_code == 200
assert 'saved' in response.get_data(as_text=True).lower()

monday = client.get(f'/q/api/query/clinical.appointment_times?doctor_id={doctor_id}'
                    f'&clinic_id={clinic_id}&date=2026-11-30')
assert monday.status_code == 200
assert monday.get_json()[:2] == ['09:00', '09:30'], monday.get_json()

holiday = client.get(f'/q/api/query/clinical.appointment_times?doctor_id={doctor_id}'
                     f'&clinic_id={clinic_id}&date=2026-12-25')
assert holiday.get_json() == [], holiday.get_json()

bad = client.post(f'/q/clinical.clinics/action/clinic.schedule_save',
                  data={'clinic_id': clinic_id, 'schedule_yaml': 'weekly: {monday: ["10:00-09:00"]}'},
                  follow_redirects=True)
assert 'not saved' in bad.get_data(as_text=True).lower()

with app.app_context():
    db.session.get(Clinic, clinic_id).schedule_yaml = None
    db.session.commit()
print('OK YAML scheduling + validation')

# --- Patient context ------------------------------------------------------
client.get(f'/q/patient.workspace?patient_id={patient_id}')
page = client.get('/q/clinical.labs').get_data(as_text=True)
assert 'Patient context' in page and 'Work Flow' in page
page = client.get('/q/financial.billing').get_data(as_text=True)
assert 'Patient context' in page
response = client.post('/q/patient.workspace/action/patient.clear_context', follow_redirects=True)
assert response.status_code == 200
print('OK patient context')

# --- Emergency + encounters + admission -----------------------------------
response = client.post('/q/emergency.board/action/emergency.visit.create', data={
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'chief_complaint': 'Shortness of breath', 'triage_level': '2',
    'zone': 'resuscitation', 'blood_pressure': '140/90',
    'heart_rate': '118', 'oxygen_saturation': '92',
}, follow_redirects=False)
assert response.status_code in (302, 303), response.status_code
with app.app_context():
    visit = (Encounter.query.filter_by(patient_id=patient_id, encounter_type='er')
             .order_by(Encounter.id.desc()).first())
    assert visit and visit.zone == 'resuscitation' and visit.triage_level == 2
    visit_id = visit.id
print('OK ER visit creation + triage')

assert client.get(f'/q/emergency.board/visit?encounter_id={visit_id}').status_code == 200
assert client.post('/q/emergency.board/action/emergency.zone',
                   data={'encounter_id': visit_id, 'zone': 'suturing'}).status_code == 302
with app.app_context():
    assert db.session.get(Encounter, visit_id).zone == 'suturing'
assert client.post('/q/emergency.board/action/emergency.triage',
                   data={'encounter_id': visit_id, 'triage_level': '3', 'heart_rate': '99'}).status_code == 302
with app.app_context():
    visit = db.session.get(Encounter, visit_id)
    assert visit.triage_level == 3 and visit.vital_signs['heart_rate'] == '99'
print('OK ER zone movement + triage update')

before = None
with app.app_context():
    before = LaboratoryTest.query.filter_by(patient_id=patient_id).count()
assert client.post('/q/emergency.board/action/emergency.order',
                   data={'encounter_id': visit_id, 'service_code': 'LAB-CBC'}).status_code == 302
with app.app_context():
    assert LaboratoryTest.query.filter_by(patient_id=patient_id).count() == before + 1
print('OK ER lab ordering')

assert client.post('/q/emergency.board/action/emergency.admit',
                   data={'encounter_id': visit_id, 'ward': 'ICU', 'bed': 'B1'}).status_code == 302
with app.app_context():
    admission = (Encounter.query.filter_by(patient_id=patient_id,
                                           encounter_type='inpatient')
                 .order_by(Encounter.id.desc()).first())
    assert admission and admission.ward == 'ICU'
    admission_id = admission.id
    assert db.session.get(Encounter, visit_id).status == 'admitted'
assert client.get('/q/emergency.admissions').status_code == 200
assert client.post('/q/emergency.admissions/action/emergency.admission.discharge',
                   data={'encounter_id': admission_id, 'disposition': 'discharged'}).status_code == 302
print('OK ER admission + discharge')

assert client.post('/q/emergency.encounters/action/emergency.encounter.create', data={
    'patient_id': patient_id, 'encounter_type': 'home_consultation',
    'doctor_id': doctor_id, 'chief_complaint': 'Home follow-up',
}).status_code == 302
assert client.get('/q/emergency.encounters?type=home_consultation').status_code == 200
print('OK outpatient/home encounters')

for path in ('/q/emergency.board', '/q/emergency.board/new', '/q/emergency.encounters', '/q/emergency.admissions'):
    assert client.get(path).status_code == 200, path
print('OK ER pages')

print('WORKFLOW TESTS PASSED')
