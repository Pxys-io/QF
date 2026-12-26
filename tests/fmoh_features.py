"""WF-01–20 implemented as Qrokflow feature pages, tabs, forms and actions."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Appointment, Bed, Billing, BloodRequest, Clinic,
                        ClinicalCertificate, Encounter, LaboratoryTest,
                        MedicalRecord, Patient, PharmacyDispense,
                        RadiologyOrder, Referral, ResultView, ServiceQueue,
                        User)

app.config['WTF_CSRF_ENABLED'] = False
from hms.models import RadiologyExam
from packs.healthcare.services.dictionaries import ensure_radiology_exams
with app.app_context():
    ensure_radiology_exams()
    radiology_exam_id = RadiologyExam.query.first().id
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

with app.app_context():
    patient = Patient.query.first()
    if patient is None:
        patient = Patient(patient_number='PT-FMOH', first_name='Feature',
                          last_name='Patient', date_of_birth=date(1990, 1, 1),
                          gender='F')
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id
    doctor_id = User.query.first().id
    clinic_id = Clinic.query.first().id

def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response

# Every feature surface renders.
pages = [
    '/q/patient.list', '/q/patient.list/register', '/q/patient.workspace',
    '/q/clinical.appointments', '/q/clinical.records', '/q/clinical.records/vitals',
    '/q/clinical.labs', '/q/clinical.medications', '/q/clinical.referrals',
    '/q/clinical.queue', '/q/clinical.radiology', '/q/clinical.bloodbank',
    '/q/clinical.results', '/q/clinical.beds', '/q/clinical.pharmacy',
    '/q/financial.billing',
    '/q/financial.billing/quote', '/q/reports.overview',
    '/q/reports.overview/certificates', '/q/emergency.board',
    '/q/emergency.admissions',
]
for path in pages:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print(f'OK {len(pages)} WF feature pages render')

# WF-01 registration
post('/q/patient.list/action/patient.create', {
    'first_name': 'FMOH', 'last_name': 'Registered',
    'date_of_birth': '1992-04-05', 'gender': 'F',
})
with app.app_context():
    assert Patient.query.filter_by(last_name='Registered').first() is not None
print('OK WF-01 registration feature')

# WF-03 payment + WF-04 quotation
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-11-26',
    'service_name[]': ['Consultation'], 'service_amount[]': ['100'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill_id = (Billing.query.filter_by(patient_id=patient_id)
               .order_by(Billing.id.desc()).first().id)
post('/q/financial.billing/action/billing.invoice.payment', {
    'bill_id': bill_id, 'payment_amount': '100', 'payment_method': 'cash',
})
with app.app_context():
    assert db.session.get(Billing, bill_id).payment_status == 'paid'
print('OK WF-03 payment and WF-04 quotation features')

# WF-05/06/07 referrals and feedback
post('/q/clinical.referrals/action/referral.create', {
    'direction': 'in', 'patient_name': 'Referral In', 'facility': 'Clinic A',
    'referral_date': '2026-11-26', 'findings': 'Fever', 'diagnosis': 'Malaria',
})
post('/q/clinical.referrals/action/referral.create', {
    'direction': 'out', 'patient_id': patient_id, 'facility': 'Hospital B',
    'referral_date': '2026-11-26', 'reason': 'Specialist review',
})
post('/q/clinical.referrals/action/referral.create', {
    'direction': 'feedback', 'patient_id': patient_id, 'findings': 'Improved',
    'diagnosis': 'Malaria', 'treatment': 'ACT', 'followed_by': 'Dr A',
})
with app.app_context():
    assert Referral.query.filter_by(direction='in', facility='Clinic A').count() == 1
    assert Referral.query.filter_by(direction='out', patient_id=patient_id,
                                     facility='Hospital B').count() == 1
    assert Referral.query.filter_by(direction='feedback',
                                     patient_id=patient_id).count() == 1
print('OK WF-05/06/07 referral features')

# WF-08 queue is automatic, not a manual add form
with app.app_context():
    registered = Patient.query.filter_by(last_name='Registered').first()
    assert registered is not None
    entry = ServiceQueue.query.filter_by(patient_id=registered.id,
                                         queue_type='triage').first()
    assert entry is not None, 'registration must enqueue the patient'
    queue_id = entry.id
queue_page = client.get('/q/clinical.queue').get_data(as_text=True)
assert 'Add to queue' not in queue_page
assert 'Triage' in queue_page
post('/q/clinical.queue/action/queue.call', {'queue_id': queue_id})
post('/q/clinical.queue/action/queue.complete', {'queue_id': queue_id})
with app.app_context():
    assert db.session.get(ServiceQueue, queue_id).status == 'completed'
print('OK WF-08 automatic service queue feature')

# WF-09 vitals
post('/q/clinical.records/action/vitals.record', {
    'patient_id': patient_id, 'chief_complaint': 'Vitals',
    'systolic': '120', 'diastolic': '80', 'pulse': '72', 'respiratory_rate': '16',
    'temperature': '36.5', 'pain_score': '2', 'spo2': '98',
})
with app.app_context():
    assert any(int((record.vital_signs or {}).get('spo2') or 0) == 98
               for record in MedicalRecord.query.all())
print('OK WF-09 separate vital-sign feature')

# WF-10 clinical chart
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Cough',
    'primary_diagnosis': 'Upper respiratory infection',
    'treatment_plan': 'Rest and fluids',
})
print('OK WF-10 clinical chart feature')

# Clinical code and medication autocomplete parity (WF-10/WF-16)
response = client.get('/q/clinical.records/new')
chart = response.get_data(as_text=True)
assert 'data-autocomplete-query="clinical.codes"' in chart
assert 'data-autocomplete-fill=' in chart
assert 'data-row-autocomplete="procedures__description"' in chart
assert 'data-row-autocomplete="treatment_codes__description"' in chart
assert 'data-row-autocomplete="medications__name"' in chart
med_page = client.get('/q/clinical.medications').get_data(as_text=True)
assert 'data-row-autocomplete="medications__name"' in med_page
codes = client.get('/q/api/query/clinical.codes?system=ichi&q=dialysis').get_json()
assert codes and any(item.get('code') for item in codes)
meds = client.get('/q/api/query/clinical.medications?q=para').get_json()
assert meds and any(item.get('name') == 'Paracetamol' for item in meds)
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Coded chart',
    'primary_diagnosis': 'Unspecified malaria', 'primary_diagnosis_code': 'B54',
    'secondary_diagnosis': 'Mild anaemia', 'secondary_diagnosis_code': 'D64.9',
    'procedure_description[]': ['Dialysis'], 'procedure_code[]': ['JC'],
    'procedure_system[]': ['ichi'], 'procedure_notes[]': ['Session'],
    'treatment_code_description[]': ['Dialysis'], 'treatment_code[]': ['JC'],
    'treatment_code_notes[]': ['Continue'],
    'medication_name[]': ['Paracetamol'], 'medication_dosage[]': ['500 mg'],
    'medication_frequency[]': ['TID'], 'medication_duration[]': ['3 days'],
})
with app.app_context():
    record = MedicalRecord.query.filter_by(chief_complaint='Coded chart').first()
    assert record is not None
    assert record.diagnosis[0]['code'] == 'B54'
    assert record.diagnosis[1]['code'] == 'D64.9'
    assert record.procedures[0]['code'] == 'JC'
    assert record.treatment_codes[0]['code'] == 'JC'
    assert record.medications[0]['name'] == 'Paracetamol'
print('OK ICD-10/ICHI/medication autocomplete and field-fill')

# WF-11 chart review surface is the patient workspace.
response = client.get(f'/q/patient.workspace?patient_id={patient_id}')
assert 'Clinical' in response.get_data(as_text=True)
print('OK WF-11 chart review feature')

# WF-12 appointment (patient autocomplete)
response = client.get('/q/clinical.appointments/new')
assert 'data-autocomplete' in response.get_data(as_text=True)
post('/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id, 'clinic_id': clinic_id,
    'appointment_date': '2026-12-15', 'appointment_time': '10:00',
    'duration_minutes': '30', 'appointment_type': 'consultation',
})
with app.app_context():
    assert Appointment.query.count() >= 1
print('OK WF-12 appointment feature')

# WF-13/14 bed management and admission
post('/q/clinical.beds/action/bed.save', {
    'ward': 'ICU', 'bed_number': 'B1', 'status': 'available',
})
with app.app_context():
    bed_id = Bed.query.first().id
post('/q/clinical.beds/action/bed.assign', {
    'bed_id': bed_id, 'patient_id': patient_id,
})
post('/q/clinical.beds/action/bed.release', {'bed_id': bed_id})
post('/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'ward': 'General', 'bed': 'B2', 'reason': 'Observation',
})
with app.app_context():
    assert Bed.query.filter_by(ward='ICU', bed_number='B1').count() == 1
    assert Encounter.query.filter_by(encounter_type='inpatient').count() >= 1
print('OK WF-13 bed availability and WF-14 admission features')

# WF-15 laboratory (default bulk checklist with per-test urgency and notes)
response = client.get('/q/clinical.labs')
assert 'Bulk order' in response.get_data(as_text=True)
assert 'tests__selected' in response.get_data(as_text=True)
post('/q/clinical.labs/action/lab.bulk_create', {
    'patient_id': patient_id, 'group_urgency': 'urgent', 'group_notes': 'Bulk note',
    'tests__selected[]': ['0', '1'],
    'tests__value_0': 'CBC', 'tests__urgency_0': 'stat',
    'tests__notes_0': 'Specific A',
    'tests__value_1': 'LFT', 'tests__urgency_1': '',
    'tests__notes_1': 'Specific B',
})
with app.app_context():
    assert LaboratoryTest.query.count() >= 2
    cbc = (LaboratoryTest.query.filter_by(patient_id=patient_id, test_type='CBC')
           .order_by(LaboratoryTest.id.desc()).first())
    lft = (LaboratoryTest.query.filter_by(patient_id=patient_id, test_type='LFT')
           .order_by(LaboratoryTest.id.desc()).first())
    assert cbc.priority == 'stat' and cbc.notes == 'Specific A | Bulk note'
    assert lft.priority == 'urgent' and lft.notes == 'Specific B | Bulk note'
print('OK WF-15 bulk laboratory feature with per-test urgency and notes')

# WF-16 prescribing
post('/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id, 'medication_name[]': ['Paracetamol'],
    'medication_dosage[]': ['500mg'], 'medication_frequency[]': ['TID'],
    'medication_duration[]': ['3 days'], 'medication_quantity[]': ['10'],
})
with app.app_context():
    assert PharmacyDispense.query.filter_by(
        patient_id=patient_id, medication_name='Paracetamol',
        status='pending').count() >= 1
print('OK WF-16 prescribing + pharmacy dispense line feature')

# WF-17 radiology
post('/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': radiology_exam_id,
    'modality': 'CT', 'body_part': 'Chest', 'urgency': 'urgent',
})
with app.app_context():
    radiology_id = RadiologyOrder.query.first().id
post('/q/clinical.radiology/action/radiology.report', {
    'radiology_id': radiology_id, 'report': 'No acute findings',
    'status': 'reported',
})
print('OK WF-17 radiology feature')

# WF-18 blood bank
post('/q/clinical.bloodbank/action/blood.request', {
    'patient_id': patient_id, 'blood_type': 'O+', 'units': '2',
    'urgency': 'urgent',
})
with app.app_context():
    blood_id = BloodRequest.query.first().id
post('/q/clinical.bloodbank/action/blood.status', {
    'blood_request_id': blood_id, 'availability': 'available',
    'status': 'reserved',
})
print('OK WF-18 blood-bank feature')

# WF-19 results
post('/q/clinical.results/action/result.record', {
    'patient_id': patient_id, 'result_type': 'laboratory',
    'result_reference': 'LAB-1', 'notification_sent': 'y',
})
with app.app_context():
    assert ResultView.query.filter_by(patient_id=patient_id,
                                      result_type='laboratory').count() >= 1
print('OK WF-19 result notification/access feature')

# WF-20 reporting and certificates
post('/q/reports.overview/action/certificate.issue', {
    'patient_id': patient_id, 'certificate_type': 'Medical certificate',
    'signer': 'Dr Test', 'content': 'Fit for work',
})
with app.app_context():
    assert ClinicalCertificate.query.filter_by(patient_id=patient_id).count() == 1
for export in ('patients', 'appointments', 'billing'):
    assert client.get(f'/q/reports.overview/export/{export}').status_code == 200
print('OK WF-20 reporting, certificate and export features')

print('FMOH FEATURE TESTS PASSED')
