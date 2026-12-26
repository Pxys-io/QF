"""Encounter spine: every visit-linked record shares one canonical encounter."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Appointment, Billing, BloodRequest, ClinicalCertificate,
                        Encounter, LaboratoryTest, MedicalRecord, Patient,
                        RadiologyOrder, Referral, ResultView, ServiceQueue, User)

app.config['WTF_CSRF_ENABLED'] = False
from hms.models import RadiologyExam
from packs.healthcare.services.dictionaries import ensure_radiology_exams
with app.app_context():
    ensure_radiology_exams()
    radiology_exam_id = RadiologyExam.query.first().id
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    assert 'Traceback' not in response.get_data(as_text=True), path
    return response.get_data(as_text=True)


with app.app_context():
    doctor_id = User.query.first().id
    existing = Patient.query.filter_by(last_name='Spinecase').first()
    if existing:
        db.session.delete(existing)
        db.session.commit()

# --- Registration opens the first visit -------------------------------------
post('/q/patient.list/action/patient.create', {
    'first_name': 'Spine', 'last_name': 'Spinecase',
    'date_of_birth': '1988-06-07', 'gender': 'F',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Spinecase').first()
    assert patient is not None
    patient_id = patient.id
    encounter = Encounter.query.filter_by(patient_id=patient_id).one()
    encounter_id = encounter.id
    assert encounter.encounter_type == 'outpatient'
    assert encounter.status == 'active'
print('OK registration opens a canonical outpatient encounter')

# --- Appointment check-in joins the same visit ------------------------------
post('/q/clinical.appointments/action/appointment.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'appointment_date': '2026-12-20', 'appointment_time': '09:30',
    'duration_minutes': '30', 'appointment_type': 'consultation',
})
with app.app_context():
    appointment_id = Appointment.query.filter_by(patient_id=patient_id).one().id
post('/q/clinical.appointments/action/appointment.checkin',
     {'appointment_id': appointment_id})
with app.app_context():
    appointment = db.session.get(Appointment, appointment_id)
    assert appointment.status == 'checked_in'
    assert appointment.encounter_id == encounter_id
print('OK appointment check-in links to the active encounter')

# --- Clinical, diagnostic, financial and coordination records ---------------
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Fever',
    'primary_diagnosis': 'Malaria', 'primary_diagnosis_code': 'B54',
})
post('/q/clinical.records/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '120', 'diastolic': '80', 'pulse': '76',
    'respiratory_rate': '16', 'temperature': '37.2', 'pain_score': '1',
    'spo2': '99',
})
post('/q/clinical.labs/action/lab.bulk_create', {
    'patient_id': patient_id, 'group_urgency': 'urgent',
    'tests__selected[]': ['0'], 'tests__value_0': 'CBC',
    'tests__urgency_0': '', 'tests__notes_0': '',
})
with app.app_context():
    lab_id = (LaboratoryTest.query.filter_by(patient_id=patient_id,
                                             test_type='CBC')
              .order_by(LaboratoryTest.id.desc()).first().id)
post('/q/clinical.labs/action/lab.results', {
    'test_id': lab_id, 'status': 'preliminary', 'result_result': 'Positive',
})
with app.app_context():
    lab = db.session.get(LaboratoryTest, lab_id)
    assert lab.status == 'preliminary'
    assert ResultView.query.filter_by(patient_id=patient_id,
                                      result_type='laboratory',
                                      result_reference='CBC').count() == 0
post('/q/clinical.labs/action/lab.results', {
    'test_id': lab_id, 'status': 'final', 'result_result': 'Positive',
})
with app.app_context():
    lab = db.session.get(LaboratoryTest, lab_id)
    assert lab.status == 'final'
    assert ResultView.query.filter_by(patient_id=patient_id,
                                      result_type='laboratory',
                                      result_reference='CBC',
                                      notification_sent=True).count() == 1
print('OK lab preliminary result is saved without notification; final notifies the clinician')
post('/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id, 'medication_name[]': ['Paracetamol'],
    'medication_dosage[]': ['500 mg'], 'medication_frequency[]': ['TID'],
    'medication_duration[]': ['3 days'],
})
post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-12-20',
    'service_name[]': ['Consultation'], 'service_amount[]': ['150'],
    'service_quantity[]': ['1'],
})
post('/q/clinical.referrals/action/referral.create', {
    'direction': 'out', 'patient_id': patient_id, 'facility': 'Referral Hospital',
    'referral_date': '2026-12-20', 'reason': 'Specialist review',
})
post('/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': radiology_exam_id,
    'modality': 'X-ray', 'body_part': 'Chest', 'urgency': 'routine',
})
post('/q/clinical.bloodbank/action/blood.request', {
    'patient_id': patient_id, 'blood_type': 'O+', 'units': '1',
})
post('/q/clinical.results/action/result.record', {
    'patient_id': patient_id, 'result_type': 'laboratory',
    'result_reference': 'CBC-1', 'notification_sent': 'y',
})
# Queues are created by the domain events, never by a manual add form.
with app.app_context():
    queue_types = {row.queue_type for row in
                   ServiceQueue.query.filter_by(patient_id=patient_id).all()}
    assert {'triage', 'opd', 'laboratory', 'radiology', 'pharmacy',
            'bloodbank'} <= queue_types, queue_types
print('OK registration, check-in, lab, radiology, pharmacy and blood auto-queue')
with app.app_context():
    checks = {
        'medical records': MedicalRecord.query.filter_by(patient_id=patient_id).all(),
        'laboratory': LaboratoryTest.query.filter_by(patient_id=patient_id).all(),
        'billing': Billing.query.filter_by(patient_id=patient_id).all(),
        'referrals': Referral.query.filter_by(patient_id=patient_id).all(),
        'queue': ServiceQueue.query.filter_by(patient_id=patient_id).all(),
        'radiology': RadiologyOrder.query.filter_by(patient_id=patient_id).all(),
        'blood': BloodRequest.query.filter_by(patient_id=patient_id).all(),
        'results': ResultView.query.filter_by(patient_id=patient_id).all(),
    }
    for label, rows in checks.items():
        assert rows, label
        assert all(row.encounter_id == encounter_id for row in rows), label
print('OK clinical, lab, prescription, billing, referral, queue, radiology, blood '
      'and result records all share the encounter')

# --- Lists expose the visit -------------------------------------------------
for path in ('/q/clinical.records', '/q/clinical.labs/worklist', '/q/financial.billing',
             '/q/clinical.referrals', '/q/clinical.queue',
             '/q/clinical.radiology', '/q/clinical.bloodbank',
             '/q/clinical.results', '/q/clinical.appointments'):
    body = get(path)
    assert 'Visit' in body, path

# --- Longitudinal timeline --------------------------------------------------
body = get(f'/q/patient.workspace/timeline?patient_id={patient_id}')
for marker in ('Visit OPD-', 'Clinical record', 'Laboratory: CBC',
               'Invoice', 'Referral out', 'Queue entry', 'Radiology: X-ray',
               'Blood: O+', 'Result viewed'):
    assert marker in body, marker
events = client.get(f'/q/api/query/patient.timeline?patient_id={patient_id}').get_json()
assert isinstance(events, list) and len(events) >= 8
assert all('created_at' in event for event in events)
print('OK patient timeline merges every visit-linked event')

# --- Encounter detail and timeline are previewable -------------------------
body = get(f'/q/emergency.encounters/view?encounter_id={encounter_id}')
assert 'OPD-' in body and 'Spine' in body
body = get(f'/q/emergency.encounters/timeline?encounter_id={encounter_id}')
assert 'Clinical record' in body and 'Open' in body
body = get(f'/q/patient.workspace/timeline?patient_id={patient_id}')
assert f'/q/emergency.encounters/view?encounter_id={encounter_id}' in body
print('OK encounter detail and scoped timeline are previewable')

# --- Closing a visit starts a new one --------------------------------------
with app.app_context():
    encounter = db.session.get(Encounter, encounter_id)
    encounter.status = 'closed'
    db.session.commit()
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Follow-up',
})
with app.app_context():
    encounters = (Encounter.query.filter_by(patient_id=patient_id)
                  .order_by(Encounter.id).all())
    assert len(encounters) == 2
    assert encounters[0].status == 'closed'
    assert encounters[1].status == 'active'
    follow_up = (MedicalRecord.query.filter_by(patient_id=patient_id,
                                               chief_complaint='Follow-up').one())
    assert follow_up.encounter_id == encounters[1].id
print('OK a closed visit is not reused; follow-up opens a new encounter')

# --- Admission creates an inpatient encounter -------------------------------
post('/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id,
    'ward': 'General', 'bed': 'B-09', 'reason': 'Observation',
})
with app.app_context():
    admission = (Encounter.query.filter_by(patient_id=patient_id,
                                           encounter_type='inpatient').one())
    assert admission.status == 'admitted'
    assert admission.ward == 'General'
print('OK admission creates a separate inpatient encounter')

print('ENCOUNTER SPINE TESTS PASSED')
