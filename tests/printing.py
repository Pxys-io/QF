"""Print/detail rendering regressions: no raw JSON, money and dates formatted."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Billing, MedicalRecord, Patient

app.config['WTF_CSRF_ENABLED'] = False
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
    patient = Patient.query.filter_by(last_name='Printcase').first()
    if patient:
        patient.is_active = False
        db.session.commit()
post('/q/patient.list/action/patient.create', {
    'first_name': 'Print', 'last_name': 'Printcase',
    'date_of_birth': '1992-02-02', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Printcase').one().id

post('/q/financial.billing/action/billing.invoice.create', {
    'patient_id': patient_id, 'invoice_date': '2026-11-28',
    'service_name[]': ['Consultation'], 'service_amount[]': ['1000'],
    'service_quantity[]': ['1'],
})
with app.app_context():
    bill_id = (Billing.query.filter_by(patient_id=patient_id)
               .order_by(Billing.id.desc()).first().id)

for path in (f'/q/financial.billing/print?bill_id={bill_id}',
             f'/q/financial.billing/view?bill_id={bill_id}'):
    body = get(path)
    assert "{'name'" not in body
    assert 'Consultation' in body
    assert '1,000.00' in body
print('OK invoice print/detail render service tables and money, not raw JSON')

post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Print check',
    'primary_diagnosis': 'Malaria', 'primary_diagnosis_code': 'B54',
    'procedure_description[]': ['Biopsy'], 'procedure_code[]': ['AAA.AD.AA'],
    'procedure_system[]': ['ichi'], 'procedure_notes[]': ['sample'],
    'medication_name[]': ['Paracetamol'], 'medication_dosage[]': ['500 mg'],
    'medication_quantity[]': ['5'],
})
with app.app_context():
    record_id = (MedicalRecord.query.filter_by(patient_id=patient_id)
                 .order_by(MedicalRecord.id.desc()).first().id)
body = get(f'/q/clinical.records/print?record_id={record_id}')
assert "{'" not in body
for marker in ('Malaria', 'Biopsy', 'Paracetamol', '500 mg'):
    assert marker in body, marker
for path in (f'/q/patient.workspace/clinical/records?patient_id={patient_id}',
             '/q/clinical.records'):
    body = get(path)
    assert "{'type'" not in body
    assert 'Malaria' in body
print('OK list views summarise clinical JSON instead of dumping dictionaries')

print('OK medical record print renders diagnoses, procedures and medications')

print('PRINT TESTS PASSED')
