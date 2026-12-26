"""QF write-boundary regressions for the M1 clinical/pharmacy action commands.

Plan 19 declares these nine commands as QF ``service:`` specs while the Python
capability stays the domain connector (encounter creation, service-queue
enqueueing, dispense-line/stock ledgers and RCM charges).  This suite pins both
halves of that boundary: the QF spec keeps the action permission and required
fields, a tampered payload still cannot write, the allowed path still produces
the expected database rows, and a direct command call is now permission-checked
by the spec before it reaches the connector.

Run against the isolated M1 database:

    DATABASE_URL=sqlite:////tmp/qf-m1.db .venv/bin/python tests/qf_writes_clinical.py
"""
import os
import sys
from datetime import date

DATABASE = '/tmp/qf-m1.db'
# Force the isolated database even when the suite exports DATABASE_URL.
os.environ['DATABASE_URL'] = 'sqlite:///' + DATABASE

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app  # noqa: E402
from hms.capabilities.registry import COMMANDS, WorkflowError, run_command  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (LaboratoryTest, MedicalRecord, Medication,  # noqa: E402
                        Patient, PharmacyDispense, PharmacyStock,
                        PharmacyStockMovement, Role, User, VitalObservation)
from hms.services.pages import register_page_runtime  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

PASSWORD = 'm1pass123'
OWNED = [
    'medical_record.create',
    'medical_record.update',
    'vitals.record',
    'lab.create',
    'lab.bulk_create',
    'medication.bulk',
    'pharmacy.stock.receive',
    'pharmacy.stock.adjust',
    'pharmacy.dispense',
]
USERS = {
    'm1_doctor': 'Doctor',
    'm1_nurse': 'Nurse',
    'm1_pharm': 'Pharmacist',
    'm1_recep': 'Receptionist',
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
                            last_name='M1',
                            employee_id=f'M1-{username.upper()}',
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
        patient = Patient.query.filter_by(last_name='M1case').first()
        if patient is None:
            patient = Patient(patient_number='M1-0001',
                              first_name='M1', last_name='M1case',
                              date_of_birth=date(1990, 1, 1), gender='F',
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


def _post(client, path, data):
    return client.post(path, data=data, follow_redirects=False)


def _count(model):
    with app.app_context():
        return model.query.count()


def _medication_id():
    with app.app_context():
        from packs.healthcare.services.dictionaries import ensure_medications
        ensure_medications()
        medication = (Medication.query
                      .filter(Medication.name.ilike('Paracetamol'))
                      .first())
        assert medication is not None, 'Paracetamol missing from formulary'
        return medication.id


_seed_users()
patient_id = _patient()
medication_id = _medication_id()
doctor = _login('m1_doctor')
nurse = _login('m1_nurse')
pharmacist = _login('m1_pharm')
receptionist = _login('m1_recep')

# Every owned command is QF-declared and its spec mirrors the page action.
document_specs = {}
document_actions = {}
for _document in register_page_runtime():
    document_specs.update(_document.get('commands') or {})
    for _action_key, _action in (_document.get('actions') or {}).items():
        document_actions.setdefault(_action.get('command'), []).append(_action)

for name in OWNED:
    assert name in COMMANDS, f'{name} is not registered'
    spec = document_specs.get(name)
    assert spec is not None, f'{name} has no QF command spec'
    assert spec.get('service_name') == name and str(
        spec.get('service', '')).startswith('domain.'), \
        f'{name} must call its domain service with the connector name'
    assert spec.get('permission'), f'{name} spec must declare a permission'
    assert spec.get('required') is not None, \
        f'{name} spec must declare required fields'
    peers = document_actions.get(name) or []
    assert peers, f'{name} must be referenced by a page action'
    for action in peers:
        assert action.get('permission') == spec.get('permission'), name
        assert (action.get('required') or []) == (spec.get('required') or []), name
print('OK QF service specs mirror the 9 action contracts')

# ---------------------------------------------------------------------------
# medical_record.create — doctor writes; nurse may open a record but the
# tampered prescribing payload is stripped; receptionist is denied.
# ---------------------------------------------------------------------------
records_before = _count(MedicalRecord)
lines_before = _count(PharmacyDispense)
response = _post(doctor, '/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id,
    'chief_complaint': 'M1 allowed record',
    'primary_diagnosis': 'Malaria',
    'primary_diagnosis_code': 'B54',
    'medication_name[]': ['Paracetamol'],
    'medication_dosage[]': ['500 mg'],
    'medication_quantity[]': ['2'],
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = (MedicalRecord.query
              .filter_by(patient_id=patient_id,
                         chief_complaint='M1 allowed record')
              .order_by(MedicalRecord.id.desc()).first())
    assert record is not None, 'doctor record was not created'
    assert record.diagnosis[0]['description'] == 'Malaria'
    assert record.medications[0]['name'] == 'Paracetamol'
    record_id = record.id
assert _count(MedicalRecord) == records_before + 1
assert _count(PharmacyDispense) == lines_before + 1, \
    'doctor prescription must create a dispense line'

response = _post(nurse, '/q/clinical.records/action/medical_record.create', {
    'patient_id': patient_id,
    'chief_complaint': 'M1 nurse record',
    'medication_name[]': ['Tampered M1 Med'],
    'medication_dosage[]': ['1 g'],
    'medication_quantity[]': ['3'],
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    nurse_record = (MedicalRecord.query
                    .filter_by(patient_id=patient_id,
                               chief_complaint='M1 nurse record')
                    .order_by(MedicalRecord.id.desc()).first())
    assert nurse_record is not None, 'nurse may create a medical record'
    assert not nurse_record.medications, 'tampered medications were ignored'
assert _count(PharmacyDispense) == lines_before + 1, \
    'nurse tamper must not create a dispense line'

response = _post(receptionist,
                 '/q/clinical.records/action/medical_record.create', {
                     'patient_id': patient_id,
                     'chief_complaint': 'M1 denied record',
                 })
assert response.status_code in (200, 302), response.status_code
assert _count(MedicalRecord) == records_before + 2, \
    'receptionist must not create a medical record'
print('OK medical_record.create: allowed write, permission-aware tamper, denial')

# ---------------------------------------------------------------------------
# medical_record.update — doctor edits; nurse and receptionist are denied.
# ---------------------------------------------------------------------------
response = _post(doctor, '/q/clinical.records/action/medical_record.update', {
    'record_id': record_id,
    'patient_id': patient_id,
    'chief_complaint': 'M1 updated complaint',
    'treatment_plan': 'M1 plan',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = db.session.get(MedicalRecord, record_id)
    assert record.chief_complaint == 'M1 updated complaint'
    assert record.treatment_plan == 'M1 plan'

response = _post(nurse, '/q/clinical.records/action/medical_record.update', {
    'record_id': record_id,
    'patient_id': patient_id,
    'chief_complaint': 'M1 nurse tamper',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = db.session.get(MedicalRecord, record_id)
    assert record.chief_complaint == 'M1 updated complaint', \
        'nurse tamper must not edit a medical record'

response = _post(receptionist,
                 '/q/clinical.records/action/medical_record.update', {
                     'record_id': record_id,
                     'patient_id': patient_id,
                     'chief_complaint': 'M1 reception tamper',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    record = db.session.get(MedicalRecord, record_id)
    assert record.chief_complaint == 'M1 updated complaint', \
        'receptionist tamper must not edit a medical record'
print('OK medical_record.update: allowed edit and both denials')

# ---------------------------------------------------------------------------
# vitals.record — nurse records observations and the chart entry; a tampered
# out-of-range measurement is rejected; receptionist is denied.
# ---------------------------------------------------------------------------
vitals_before = _count(VitalObservation)
response = _post(nurse, '/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '126', 'diastolic': '82',
    'pulse': '78', 'respiratory_rate': '17', 'temperature': '37.1',
    'spo2': '97', 'pain_score': '2', 'gcs': '15', 'weight': '64',
    'height': '168', 'notes': 'M1 observation',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    observation = (VitalObservation.query
                   .filter_by(patient_id=patient_id)
                   .order_by(VitalObservation.id.desc()).first())
    assert observation.systolic == 126 and observation.diastolic == 82
    assert observation.spo2 == 97 and observation.notes == 'M1 observation'
    chart = (MedicalRecord.query
             .filter_by(patient_id=patient_id, chief_complaint='Vital signs')
             .order_by(MedicalRecord.id.desc()).first())
    assert chart is not None and chart.vital_signs['blood_pressure'] == '126/82'
assert _count(VitalObservation) == vitals_before + 1

response = _post(nurse, '/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '400', 'diastolic': '82',
    'pulse': '78',
})
assert response.status_code in (200, 302), response.status_code
assert _count(VitalObservation) == vitals_before + 1, \
    'out-of-range vitals must be rejected'

response = _post(receptionist, '/q/clinical.vitals/action/vitals.record', {
    'patient_id': patient_id, 'systolic': '121', 'diastolic': '81',
    'pulse': '73',
})
assert response.status_code in (200, 302), response.status_code
assert _count(VitalObservation) == vitals_before + 1, \
    'receptionist must not record vitals'
print('OK vitals.record: allowed observation, range validation, denial')

# ---------------------------------------------------------------------------
# lab.create — doctor orders one test (queue + audit side effects stay in the
# connector); nurse is denied because ordering needs create_lab_test.
# ---------------------------------------------------------------------------
labs_before = _count(LaboratoryTest)
response = _post(doctor, '/q/clinical.labs/action/lab.create', {
    'patient_id': patient_id, 'test_type': 'M1 CBC', 'priority': 'urgent',
    'notes': 'M1 single order',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    lab = (LaboratoryTest.query.filter_by(patient_id=patient_id,
                                          test_type='M1 CBC')
           .order_by(LaboratoryTest.id.desc()).first())
    assert lab is not None and lab.priority == 'urgent'
    assert lab.status == 'pending' and lab.notes == 'M1 single order'
assert _count(LaboratoryTest) == labs_before + 1

response = _post(nurse, '/q/clinical.labs/action/lab.create', {
    'patient_id': patient_id, 'test_type': 'M1 tampered lab',
})
assert response.status_code in (200, 302), response.status_code
assert _count(LaboratoryTest) == labs_before + 1, \
    'nurse tamper must not order a laboratory test'
print('OK lab.create: allowed order and denial')

# ---------------------------------------------------------------------------
# lab.bulk_create — indexed selection_rows still fan out into one row per
# selected test; nurse is denied.
# ---------------------------------------------------------------------------
response = _post(doctor, '/q/clinical.labs/action/lab.bulk_create', {
    'patient_id': patient_id, 'group_urgency': 'urgent',
    'tests__selected[]': ['0', '1'],
    'tests__value_0': 'M1 bulk CBC', 'tests__urgency_0': 'stat',
    'tests__notes_0': 'M1 first',
    'tests__value_1': 'M1 bulk LFT', 'tests__urgency_1': '',
    'tests__notes_1': '',
    'group_notes': 'M1 group note',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    bulk = (LaboratoryTest.query
            .filter(LaboratoryTest.patient_id == patient_id,
                    LaboratoryTest.test_type.in_(['M1 bulk CBC',
                                                  'M1 bulk LFT']))
            .order_by(LaboratoryTest.id).all())
    assert len(bulk) == 2, 'both selected tests must create a row'
    assert bulk[0].priority == 'stat' and bulk[1].priority == 'urgent'
    assert bulk[0].notes == 'M1 first | M1 group note'
assert _count(LaboratoryTest) == labs_before + 3

response = _post(nurse, '/q/clinical.labs/action/lab.bulk_create', {
    'patient_id': patient_id,
    'tests__selected[]': ['0'], 'tests__value_0': 'M1 tampered bulk',
})
assert response.status_code in (200, 302), response.status_code
assert _count(LaboratoryTest) == labs_before + 3, \
    'nurse tamper must not bulk order laboratory tests'
print('OK lab.bulk_create: indexed selections, fan-out, denial')

# ---------------------------------------------------------------------------
# medication.bulk — doctor writes the order plus one pharmacy line per drug;
# nurse is denied because prescribing needs prescribe_medication.
# ---------------------------------------------------------------------------
dispenses_before = _count(PharmacyDispense)
response = _post(doctor, '/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id,
    'medication_name[]': ['Paracetamol'],
    'medication_dosage[]': ['500 mg'],
    'medication_route[]': ['oral'],
    'medication_frequency[]': ['TID'],
    'medication_duration[]': ['3 days'],
    'medication_quantity[]': ['2'],
    'medication_instructions[]': ['After food'],
    'notes': 'M1 bulk order',
})
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    order = (MedicalRecord.query
             .filter_by(patient_id=patient_id,
                        chief_complaint='Medication order')
             .order_by(MedicalRecord.id.desc()).first())
    assert order is not None and order.notes == 'M1 bulk order'
    dispense = (PharmacyDispense.query
                .filter_by(medical_record_id=order.id)
                .order_by(PharmacyDispense.id.desc()).first())
    assert dispense is not None
    assert dispense.medication_name == 'Paracetamol'
    assert dispense.quantity_ordered == 2 and dispense.route == 'oral'
    dispense_id = dispense.id
assert _count(PharmacyDispense) == dispenses_before + 1

response = _post(nurse, '/q/clinical.medications/action/medication.bulk', {
    'patient_id': patient_id,
    'medication_name[]': ['Tampered M1 Med'],
})
assert response.status_code in (200, 302), response.status_code
assert _count(PharmacyDispense) == dispenses_before + 1, \
    'nurse tamper must not create a prescription'
print('OK medication.bulk: allowed order, dispense line, denial')

# ---------------------------------------------------------------------------
# pharmacy.stock.receive — pharmacist creates a batch and a ledger movement;
# doctor is denied manage_pharmacy_stock and a zero quantity is rejected.
# ---------------------------------------------------------------------------
stock_before = _count(PharmacyStock)
movements_before = _count(PharmacyStockMovement)
response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.stock.receive', {
                     'medication_id': medication_id, 'quantity': '10',
                     'dispensary': 'Main pharmacy', 'batch': 'M1-B1',
                     'expiry_date': '2029-01-31', 'reorder_level': '5',
                     'notes': 'M1 received',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    stock = (PharmacyStock.query
             .filter_by(medication_id=medication_id, batch='M1-B1')
             .order_by(PharmacyStock.id.desc()).first())
    assert stock is not None and stock.quantity == 10
    assert stock.reorder_level == 5
    stock_id = stock.id
    received = (PharmacyStockMovement.query
                .filter_by(stock_id=stock_id, movement_type='receive')
                .order_by(PharmacyStockMovement.id.desc()).first())
    assert received is not None and received.quantity == 10
assert _count(PharmacyStock) == stock_before + 1
assert _count(PharmacyStockMovement) == movements_before + 1

response = _post(doctor,
                 '/q/clinical.pharmacy/action/pharmacy.stock.receive', {
                     'medication_id': medication_id, 'quantity': '99',
                     'batch': 'M1-DENIED',
                 })
assert response.status_code in (200, 302), response.status_code
assert _count(PharmacyStock) == stock_before + 1, \
    'doctor tamper must not receive stock'

response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.stock.receive', {
                     'medication_id': medication_id, 'quantity': '0',
                     'batch': 'M1-ZERO',
                 })
assert response.status_code in (200, 302), response.status_code
assert _count(PharmacyStock) == stock_before + 1, \
    'zero quantity must be rejected'
print('OK pharmacy.stock.receive: batch + ledger, denial, zero guard')

# ---------------------------------------------------------------------------
# pharmacy.stock.adjust — pharmacist moves the ledger down; a negative result
# is rejected and doctor is denied.
# ---------------------------------------------------------------------------
response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.stock.adjust', {
                     'stock_id': stock_id, 'delta': '-3',
                     'reason': 'M1 breakage',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    stock = db.session.get(PharmacyStock, stock_id)
    assert stock.quantity == 7
    adjustment = (PharmacyStockMovement.query
                  .filter_by(stock_id=stock_id, movement_type='adjust')
                  .order_by(PharmacyStockMovement.id.desc()).first())
    assert adjustment is not None and adjustment.quantity == -3
    assert adjustment.notes == 'M1 breakage'

response = _post(doctor,
                 '/q/clinical.pharmacy/action/pharmacy.stock.adjust', {
                     'stock_id': stock_id, 'delta': '-99',
                     'reason': 'M1 denied adjustment',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    assert db.session.get(PharmacyStock, stock_id).quantity == 7, \
        'doctor tamper must not adjust stock'

response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.stock.adjust', {
                     'stock_id': stock_id, 'delta': '-1000',
                     'reason': 'M1 overdraw',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    assert db.session.get(PharmacyStock, stock_id).quantity == 7, \
        'an adjustment cannot drive stock negative'
print('OK pharmacy.stock.adjust: ledger update, denial, negative guard')

# ---------------------------------------------------------------------------
# pharmacy.dispense — pharmacist allocates from stock and closes the line;
# a quantity above the remaining amount is rejected and receptionist denied.
# ---------------------------------------------------------------------------
response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.dispense', {
                     'dispense_id': dispense_id, 'quantity': '1',
                     'notes': 'M1 dispensed',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    line = db.session.get(PharmacyDispense, dispense_id)
    assert line.quantity_dispensed == 1
    assert line.status == 'partial', 'one of two ordered units is partial'
    assert line.notes == 'M1 dispensed'
    assert db.session.get(PharmacyStock, stock_id).quantity == 6, \
        'dispense must take one unit from the batch'
    movement = (PharmacyStockMovement.query
                .filter_by(stock_id=stock_id, movement_type='dispense')
                .order_by(PharmacyStockMovement.id.desc()).first())
    assert movement is not None and movement.quantity == -1

response = _post(receptionist,
                 '/q/clinical.pharmacy/action/pharmacy.dispense', {
                     'dispense_id': dispense_id, 'quantity': '1',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    assert db.session.get(PharmacyDispense, dispense_id).quantity_dispensed == 1, \
        'receptionist tamper must not dispense'

response = _post(pharmacist,
                 '/q/clinical.pharmacy/action/pharmacy.dispense', {
                     'dispense_id': dispense_id, 'quantity': '99',
                 })
assert response.status_code in (200, 302), response.status_code
with app.app_context():
    assert db.session.get(PharmacyDispense, dispense_id).quantity_dispensed == 1, \
        'a dispense above the remaining quantity must be rejected'
print('OK pharmacy.dispense: allocation + ledger, denial, remaining guard')

# ---------------------------------------------------------------------------
# The QF spec (not just the page action) denies an unauthorised direct call,
# and the wrapper reaches the connector snapshot without recursing.
# ---------------------------------------------------------------------------
DENIED_ACTOR = {
    'medical_record.create': 'm1_recep',
    'medical_record.update': 'm1_nurse',
    'vitals.record': 'm1_recep',
    'lab.create': 'm1_nurse',
    'lab.bulk_create': 'm1_nurse',
    'medication.bulk': 'm1_nurse',
    'pharmacy.stock.receive': 'm1_doctor',
    'pharmacy.stock.adjust': 'm1_doctor',
    'pharmacy.dispense': 'm1_recep',
}
with app.app_context():
    for name, username in DENIED_ACTOR.items():
        actor = User.query.filter_by(username=username).one()
        try:
            run_command(name, {'actor': actor}, {})
        except WorkflowError:
            continue
        raise AssertionError(
            f'{name} must deny a direct call by {username} at the QF spec')
print('OK every QF service spec denies an unauthorised direct command call')

with app.app_context():
    nurse_user = User.query.filter_by(username='m1_nurse').one()
    before = VitalObservation.query.count()
    result = run_command('vitals.record', {'actor': nurse_user}, {
        'patient_id': patient_id, 'systolic': '118', 'diastolic': '76',
        'pulse': '70',
    })
    assert result.get('message') == 'Vital signs recorded.'
    assert VitalObservation.query.count() == before + 1, \
        'the service wrapper must still reach the Python connector'
print('OK the QF service wrapper reaches the connector without recursion')

print('OK QF write boundary for 9 M1 clinical/pharmacy commands')
