"""Clinical field/command permission regressions (Plan 17, agent P1).

Covers render-time field visibility, page/tab access and server-side submit
enforcement for medical records, labs, vitals, medication orders, pharmacy and
nursing worklists.

Run against an isolated database:

    DATABASE_URL=sqlite:////tmp/perm-p1.db .venv/bin/python tests/permissions_clinical.py
"""
import os
import sys
from datetime import date

DATABASE = '/tmp/perm-p1.db'
# Force the isolated database even when the suite exports DATABASE_URL.
os.environ['DATABASE_URL'] = 'sqlite:///' + DATABASE

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app  # noqa: E402
from hms.capabilities.registry import WorkflowError, run_command  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (LaboratoryTest, MedicalRecord, NursingOrder,  # noqa: E402
                        Patient, PharmacyDispense, Role, User,
                        VitalObservation)
from werkzeug.security import generate_password_hash  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

PASSWORD = 'perm123'
USERS = {
    'perm_doc': 'Doctor',
    'perm_nurse': 'Nurse',
    'perm_pharm': 'Pharmacist',
    'perm_recep': 'Receptionist',
    'perm_lab': 'Lab Technician',
}


def _seed_users():
    with app.app_context():
        for username, role_name in USERS.items():
            role = Role.query.filter_by(name=role_name).one()
            user = User.query.filter_by(username=username).first()
            if user is None:
                user = User(username=username,
                            email=f'{username}@hms.local',
                            first_name=username.title(),
                            last_name='Perm',
                            employee_id=f'PERM-{username.upper()}',
                            password_hash=generate_password_hash(PASSWORD),
                            role_id=role.id, active=True)
                db.session.add(user)
            else:
                user.role_id = role.id
                user.active = True
                user.password_hash = generate_password_hash(PASSWORD)
        db.session.commit()


def _patient():
    with app.app_context():
        patient = Patient.query.filter_by(last_name='Permcase').first()
        if patient is None:
            patient = Patient(patient_number='PERM-0001',
                              first_name='Perm', last_name='Permcase',
                              date_of_birth=date(1984, 4, 4), gender='F',
                              is_active=True)
            db.session.add(patient)
            db.session.commit()
        return patient.id


def _login(username):
    client = app.test_client()
    response = client.post('/auth/login',
                           data={'username': username, 'password': PASSWORD},
                           follow_redirects=True)
    body = response.get_data(as_text=True)
    assert 'Invalid username or password' not in body, f'{username} login failed'
    return client


def _get(client, path):
    response = client.get(path)
    return response.status_code, response.get_data(as_text=True)


def _post(client, path, data):
    return client.post(path, data=data, follow_redirects=False)


def _count(model):
    with app.app_context():
        return model.query.count()


_seed_users()
patient_id = _patient()
doctor = _login('perm_doc')
nurse = _login('perm_nurse')
pharmacist = _login('perm_pharm')
receptionist = _login('perm_recep')
labtech = _login('perm_lab')

# ---------------------------------------------------------------------------
# Medical records: prescribing fields are hidden from nurses and a tampered
# create cannot smuggle medication lines past the command guard.
# ---------------------------------------------------------------------------
status, body = _get(doctor, '/q/clinical.records/new')
assert status == 200, status
assert 'medication_name' in body, 'doctor should see the prescribing repeater'

status, body = _get(nurse, '/q/clinical.records/new')
assert status == 200, status
assert 'medication_name' not in body, 'nurse must not see prescribing fields'
assert 'Prescriptions' not in body, 'nurse must not see the prescriptions section'

status, _ = _get(receptionist, '/q/clinical.records')
assert status == 302, 'Receptionist has no view_medical_records'

before = _count(PharmacyDispense)
response = _post(nurse, '/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id,
    'chief_complaint': 'Nurse tamper attempt',
    'medication_name[]': 'Tampered Med',
    'medication_dosage[]': '500mg',
    'medication_quantity[]': '3',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = (MedicalRecord.query
              .filter_by(patient_id=patient_id, chief_complaint='Nurse tamper attempt')
              .order_by(MedicalRecord.id.desc()).first())
    assert record is not None, 'nurse may create a medical record'
    assert not record.medications, 'tampered medication payload was ignored'
assert _count(PharmacyDispense) == before, 'no dispense line may be created'

response = _post(doctor, '/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id,
    'chief_complaint': 'Doctor prescription',
    'medication_name[]': 'Permitted Med',
    'medication_dosage[]': '250mg',
    'medication_quantity[]': '2',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = (MedicalRecord.query
              .filter_by(patient_id=patient_id, chief_complaint='Doctor prescription')
              .order_by(MedicalRecord.id.desc()).first())
    assert record is not None
    assert record.medications and record.medications[0]['name'] == 'Permitted Med'
assert _count(PharmacyDispense) == before + 1, 'doctor prescription creates a line'

# ---------------------------------------------------------------------------
# Vitals: collection needs record_vitals; read needs view_vitals.
# ---------------------------------------------------------------------------
nurse_vitals_before = _count(VitalObservation)
response = _post(nurse, '/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '120', 'diastolic': '80',
    'pulse': '72', 'temperature': '36.8',
})
assert response.status_code in (200, 302), response.status_code
assert _count(VitalObservation) == nurse_vitals_before + 1, 'nurse records vitals'

response = _post(receptionist, '/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '121', 'diastolic': '81',
    'pulse': '73',
})
assert response.status_code in (200, 302), response.status_code
assert _count(VitalObservation) == nurse_vitals_before + 1, \
    'Receptionist tamper must not record vitals'

status, _ = _get(labtech, '/q/clinical.vitals')
assert status == 302, 'Lab Technician has no view_vitals'
status, _ = _get(nurse, '/q/clinical.vitals')
assert status == 200, 'nurse has view_vitals'

# ---------------------------------------------------------------------------
# Laboratory: ordering needs create_lab_test, result entry enter_lab_results.
# ---------------------------------------------------------------------------
status, _ = _get(nurse, '/q/clinical.labs/order')
assert status == 302, 'nurse must not open lab ordering'
status, body = _get(doctor, '/q/clinical.labs/order')
assert status == 200 and 'test_type' in body, 'doctor can order labs'
status, _ = _get(receptionist, '/q/clinical.labs')
assert status == 302, 'Receptionist has no lab read access'

lab_before = _count(LaboratoryTest)
response = _post(nurse, '/q/clinical.labs/action/lab.create', {
    'patient_id': patient_id, 'test_type': 'Tampered CBC',
})
assert response.status_code in (200, 302), response.status_code
assert _count(LaboratoryTest) == lab_before, 'nurse tamper must not order a lab'

response = _post(doctor, '/q/clinical.labs/action/lab.create', {
    'patient_id': patient_id, 'test_type': 'Permitted CBC',
})
assert response.status_code in (200, 302), response.status_code
assert _count(LaboratoryTest) == lab_before + 1, 'doctor can order a lab'

with app.app_context():
    result_test = LaboratoryTest(patient_id=patient_id,
                                 test_type='Permitted Result',
                                 status='pending')
    db.session.add(result_test)
    db.session.commit()
    result_test_id = result_test.id

response = _post(labtech, '/q/clinical.labs/action/lab.results', {
    'test_id': result_test_id, 'result_wbc': '6.2', 'status': 'final',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    result_test = db.session.get(LaboratoryTest, result_test_id)
    assert result_test.status == 'final', 'Lab Technician enters results'

with app.app_context():
    denied_test = LaboratoryTest(patient_id=patient_id,
                                 test_type='Denied Result',
                                 status='pending')
    db.session.add(denied_test)
    db.session.commit()
    denied_test_id = denied_test.id
response = _post(receptionist, '/q/clinical.labs/action/lab.results', {
    'test_id': denied_test_id, 'result_wbc': '9.9', 'status': 'final',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    denied_test = db.session.get(LaboratoryTest, denied_test_id)
    assert denied_test.status == 'pending', 'Receptionist tamper must not save results'

# Native command spec permission is enforced even without the page action.
with app.app_context():
    receptor = User.query.filter_by(username='perm_recep').one()
    try:
        run_command('lab.results', {'actor': receptor},
                    {'test_id': denied_test_id, 'result_wbc': '9.9'})
    except WorkflowError:
        pass
    else:
        raise AssertionError('lab.results native command must check enter_lab_results')

# ---------------------------------------------------------------------------
# Pharmacy: view/dispense are gated; stock needs manage_pharmacy_stock.
# ---------------------------------------------------------------------------
status, _ = _get(pharmacist, '/q/clinical.pharmacy')
assert status == 200, 'Pharmacist has view_pharmacy'
status, _ = _get(receptionist, '/q/clinical.pharmacy')
assert status == 302, 'Receptionist has no view_pharmacy'
status, _ = _get(nurse, '/q/clinical.pharmacy/stock')
assert status == 200, 'nurse retains view_pharmacy read access'

status, _ = _get(doctor, '/q/clinical.pharmacy/receive')
assert status == 302, 'doctor has no manage_pharmacy_stock'

with app.app_context():
    line = PharmacyDispense(patient_id=patient_id, medication_name='Permitted Med',
                            quantity_ordered=4, quantity_dispensed=0,
                            status='pending')
    db.session.add(line)
    db.session.commit()
    line_id = line.id

response = _post(pharmacist, '/q/clinical.pharmacy/action/pharmacy.prepare', {
    'dispense_id': line_id,
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    line = db.session.get(PharmacyDispense, line_id)
    assert line.status == 'prepared', 'Pharmacist prepares a prescription'

with app.app_context():
    denied_line = PharmacyDispense(patient_id=patient_id,
                                   medication_name='Denied Med',
                                   quantity_ordered=2, quantity_dispensed=0,
                                   status='pending')
    db.session.add(denied_line)
    db.session.commit()
    denied_line_id = denied_line.id
response = _post(receptionist, '/q/clinical.pharmacy/action/pharmacy.prepare', {
    'dispense_id': denied_line_id,
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    denied_line = db.session.get(PharmacyDispense, denied_line_id)
    assert denied_line.status == 'pending', \
        'Receptionist tamper must not prepare medication'

# ---------------------------------------------------------------------------
# Nursing: create needs order_nursing, logging needs log_nursing.
# ---------------------------------------------------------------------------
order_before = _count(NursingOrder)
response = _post(nurse, '/q/patient.workspace/action/nursing.order.create', {
    'patient_id': patient_id, 'title': 'Permitted nursing order',
    'frequency': '4x daily',
})
assert response.status_code in (200, 302), response.status_code
assert _count(NursingOrder) == order_before + 1, 'nurse creates a nursing order'
with app.app_context():
    order = (NursingOrder.query.filter_by(patient_id=patient_id)
             .order_by(NursingOrder.id.desc()).first())
    order_id = order.id

response = _post(receptionist, '/q/patient.workspace/action/nursing.order.create', {
    'patient_id': patient_id, 'title': 'Tampered nursing order',
})
assert response.status_code in (200, 302), response.status_code
assert _count(NursingOrder) == order_before + 1, \
    'Receptionist tamper must not create a nursing order'

response = _post(nurse, '/q/care.worklists/action/nursing.order.log', {
    'order_id': order_id, 'outcome': 'performed', 'notes': 'Done',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    order = db.session.get(NursingOrder, order_id)
    assert [log.action for log in order.logs] == ['performed'], \
        'nurse logs a nursing task'

response = _post(receptionist, '/q/care.worklists/action/nursing.order.stop', {
    'order_id': order_id,
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    order = db.session.get(NursingOrder, order_id)
    assert order.status == 'active', 'Receptionist tamper must not stop an order'

print('OK clinical permission render + submit enforcement')
