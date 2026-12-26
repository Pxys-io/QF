"""Clinical code dictionary + coded medical record regression tests."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import ClinicalCode, MedicalRecord, Patient

app.config['WTF_CSRF_ENABLED'] = False
app.config['CLINICAL_CODES_ONLINE'] = False

client = app.test_client()
response = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=True)
assert response.status_code == 200

# ICD-10-CM search returns the curated fallback even with the network disabled.
response = client.get('/q/api/query/clinical.codes?system=icd10cm&q=diabetes')
assert response.status_code == 200, response.status_code
results = response.get_json()
assert any(item['code'] == 'E11.9' for item in results), results
print('OK ICD-10 search', len(results))

# Exact code lookup fills code + description.
response = client.get('/q/api/query/clinical.codes?system=icd10cm&code=E11.9')
record = response.get_json()[0]
assert record['code'] == 'E11.9'
assert 'Type 2 diabetes' in record['description']
print('OK exact code lookup')

# WHO ICHI is bundled locally and searchable.
with app.app_context():
    ClinicalCode.query.filter_by(system='ichi').delete()
    db.session.commit()
response = client.get('/q/api/query/clinical.codes?system=ichi&q=biopsy&limit=5')
results = response.get_json()
assert results and any(item['system'] == 'ichi' for item in results), results
assert any('Biopsy' in item['description'] for item in results), results
print('OK ICHI import + search', len(results))

with app.app_context():
    patient = Patient.query.first()
    if not patient:
        from datetime import date
        patient = Patient(patient_number='PT-CODE-1', first_name='Code',
                          last_name='Tester', date_of_birth=date(1990, 1, 1),
                          gender='O', is_active=True)
        db.session.add(patient)
        db.session.commit()
    patient_id = patient.id

payload = {
    'patient_id': str(patient_id),
    'chief_complaint': 'Coded documentation test',
    'primary_diagnosis': 'Type 2 diabetes mellitus without complications',
    'primary_diagnosis_code': 'E11.9',
    'procedure_system[]': 'ichi',
    'procedure_description[]': 'Biopsy of brain',
    'procedure_code[]': 'AAA.AD.AA',
    'procedure_notes[]': 'sample taken',
    'treatment_code_description[]': 'Biopsy of brain',
    'treatment_code[]': 'AAA.AD.AA',
    'treatment_code_notes[]': 'histology',
}
response = client.post('/q/clinical.records/action/medical_record.create', data=payload,
                       follow_redirects=False)
assert response.status_code in (302, 303), response.status_code

with app.app_context():
    saved = MedicalRecord.query.order_by(MedicalRecord.id.desc()).first()
    assert saved and saved.diagnosis, saved
    assert saved.diagnosis[0]['code'] == 'E11.9', saved.diagnosis
    assert saved.diagnosis[0]['system'] == 'ICD-10-CM'
    assert saved.procedures and saved.procedures[0]['code'] == 'AAA.AD.AA', saved.procedures
    assert saved.treatment_codes and saved.treatment_codes[0]['code'] == 'AAA.AD.AA', saved.treatment_codes
print('OK coded medical record persistence')

# The code API must be behind authentication.
anonymous = app.test_client()
response = anonymous.get('/q/api/query/clinical.codes?system=icd10cm&q=diabetes')
assert response.status_code in (302, 401), response.status_code
print('OK code API requires login')

print('CLINICAL CODES TESTS PASSED')
