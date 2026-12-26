"""UX and form primitive regressions (context, combobox, clinic hours, beds)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Bed, Clinic, Encounter, Patient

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
    patient = Patient.query.filter_by(last_name='Uxcase').first()
    if patient:
        patient.is_active = False
        db.session.commit()

post('/q/patient.list/action/patient.create', {
    'first_name': 'Ux', 'last_name': 'Uxcase',
    'date_of_birth': '1994-03-02', 'gender': 'F',
})
with app.app_context():
    patient_id = Patient.query.filter_by(last_name='Uxcase').one().id
    encounter_id = Encounter.query.filter_by(patient_id=patient_id).one().id

# --- Patient context prefills every patient selector ------------------------
post('/q/patient.workspace/action/patient.set_context', {'patient_id': patient_id})
for path in ('/q/clinical.labs/bulk', '/q/clinical.records/new',
             '/q/clinical.appointments/new', '/q/clinical.medications'):
    body = get(path)
    assert f'name="patient_id"' in body, path
    assert f'value="{patient_id}"' in body, path
    assert 'patient-context-bar' in body, path
print('OK patient context prefills every patient field')

# --- Autocomplete is a visible combobox, not native suggestions -------------
body = get('/q/clinical.records/new')
assert 'data-options-list="field-patient_id-options"' in body
assert 'role="combobox"' in body
assert ' list="field-patient_id-options"' not in body
assert 'data-autocomplete-query="clinical.codes"' in body
procedure_datalist = body.split('id="repeater-procedures-description-options"', 1)[1]
procedure_datalist = procedure_datalist.split('</datalist>', 1)[0]
assert 'value="AA — Assessment"' in procedure_datalist
assert 'data-fill-code="AA"' in procedure_datalist
print('OK combobox dropdown contains real code options and fill data')

# --- Bulk lab selector has a search bar and clickable rows -------------------
body = get('/q/clinical.labs/bulk')
assert 'data-selection-filter="tests"' in body
assert 'Search laboratory tests' in body
assert 'class="selection-row"' in body
assert 'aria-label="Select ' in body
print('OK bulk labs have a search bar and full-row selection')

# --- Clinic hours use time pickers and day checkboxes -----------------------
body = get('/q/clinical.clinics/new')
assert 'id="field-open_time" type="time"' in body or 'type="time"' in body
assert 'name="working_days[]"' in body
for day in ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
            'Saturday', 'Sunday'):
    assert day in body
post('/q/clinical.clinics/action/clinic.save', {
    'display_name': 'UX Clinic', 'name': 'ux_clinic',
    'open_time': '08:30', 'close_time': '16:30', 'slot_minutes': '20',
    'working_days[]': ['1', '2', '3'], 'is_active': 'y',
})
with app.app_context():
    clinic = Clinic.query.filter_by(name='ux_clinic').one()
    clinic_id = clinic.id
    assert clinic.working_days == '1,2,3'
    assert clinic.open_time == '08:30'
assert 'Internal Server Error' not in get(f'/q/clinical.clinics/schedule?clinic_id={clinic_id}')
print('OK clinic hours are pickers and the schedule page renders')

# --- Bed is filtered by ward and admission assigns it ----------------------
post('/q/clinical.beds/action/ward.save', {
    'name': 'UX Ward', 'is_active': 'y',
})
with app.app_context():
    from hms.models import Ward
    ward_id = Ward.query.filter_by(name='UX Ward').one().id
post('/q/clinical.beds/action/bed.save', {
    'ward_id': ward_id, 'bed_number': 'UX-01', 'status': 'available',
    'bed_type': 'standard', 'is_active': 'y',
})
with app.app_context():
    bed = Bed.query.filter_by(ward='UX Ward', bed_number='UX-01').one()
    bed_id = bed.id
body = get('/q/emergency.admissions/new')
assert 'data-autocomplete-query="beds.options"' in body
assert '$ward' in body
post('/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'ward': 'UX Ward', 'bed': str(bed_id),
    'reason': 'Observation',
})
with app.app_context():
    bed = db.session.get(Bed, bed_id)
    assert bed.status == 'occupied'
    admission = (Encounter.query.filter_by(patient_id=patient_id,
                                           encounter_type='inpatient').one())
    assert admission.bed == 'UX-01'
    assert admission.ward == 'UX Ward'
    assert bed.encounter_id == admission.id
print('OK bed selection is ward-filtered and admission assigns the bed')

# --- Timeline rows link to the source record --------------------------------
post('/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id, 'chief_complaint': 'Timeline link',
})
post('/q/clinical.radiology/action/radiology.order', {
    'patient_id': patient_id, 'exam_id': radiology_exam_id,
    'modality': 'X-ray', 'body_part': 'Chest',
})
body = get(f'/q/patient.workspace/timeline?patient_id={patient_id}')
assert '/q/clinical.records/edit?record_id=' in body
assert '/q/clinical.radiology/view?radiology_id=' in body
assert '>Open<' in body
print('OK timeline rows open their clinical and radiology records')

print('UX FORM TESTS PASSED')
