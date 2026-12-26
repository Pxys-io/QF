"""Clinical catalogs, worklists and MRN-rule regressions."""
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import (Catalog, CatalogItem, Encounter, Patient,
                        ServiceQueue, SystemSetting, User)
from hms.utils import _has_repeated_digits, generate_patient_number

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def get(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def post(path, data):
    response = client.post(path, data=data, follow_redirects=True)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


# --- Clinical catalogs -----------------------------------------------------
body = get('/q/settings.catalogs')
for name in ('Allergies', 'Symptoms', 'Risk flags', 'Nursing order library',
             'Vitals definitions', 'Codewords'):
    assert name in body, name
assert 'Clinical catalogs' in body
print('OK clinical catalogs page lists the seeded vocabularies')

with app.app_context():
    catalog = Catalog.query.filter_by(key='allergies').one()
    catalog_id = catalog.id
    assert len(catalog.items) >= 10

body = get(f'/q/settings.catalogs/items?catalog_id={catalog_id}')
assert 'Penicillin' in body and 'Latex' in body
assert 'Add item' in body and 'Export items' in body
print('OK catalog items render with add and export actions')

post('/q/settings.catalogs/action/settings.catalog_item.save', {
    'catalog_id': catalog_id, 'name': 'Chlorhexidine', 'code': 'ALG-CHX',
    'order': '99', 'is_active': '1',
})
with app.app_context():
    item = CatalogItem.query.filter_by(catalog_id=catalog_id,
                                       name='Chlorhexidine').one()
    item_id = item.id
    assert item.code == 'ALG-CHX' and item.is_active
print('OK a catalog item is added and persisted')

post('/q/settings.catalogs/action/settings.catalog_item.save', {
    'item_id': item_id, 'catalog_id': catalog_id,
    'name': 'Chlorhexidine gluconate', 'code': 'ALG-CHX2',
    'order': '5', 'is_active': '1',
})
with app.app_context():
    item = db.session.get(CatalogItem, item_id)
    assert item.name == 'Chlorhexidine gluconate' and item.code == 'ALG-CHX2'
print('OK catalog item edits persist')

body = get(f'/q/settings.catalogs/item-edit?item_id={item_id}&catalog_id={catalog_id}')
assert 'Chlorhexidine gluconate' in body and 'name="catalog_id"' in body
post('/q/settings.catalogs/action/settings.catalog_item.delete', {
    'item_id': item_id,
})
with app.app_context():
    assert db.session.get(CatalogItem, item_id).is_active is False
print('OK disabling an item keeps the record and hides it from active use')

post('/q/settings.catalogs/action/settings.catalog.save', {
    'name': 'Ward routines', 'scope': 'administrative', 'is_active': '1',
    'description': 'Local nursing tasks',
})
with app.app_context():
    ward = Catalog.query.filter_by(name='Ward routines').one()
    ward_id = ward.id
    assert ward.key == 'ward_routines' and ward.is_active
print('OK a tenant catalog can be created')

response = client.get(f'/q/settings.catalogs/export/items?catalog_id={catalog_id}')
assert response.status_code == 200 and response.mimetype == 'text/csv'
assert b'Item,Code' in response.data
print('OK catalog items export to CSV')

body = get('/q/reports.overview/certificate-new')
assert 'Medical certificate' in body and 'Discharge summary' in body
print('OK the certificate form reads its document types from a catalog')

# --- Worklists -------------------------------------------------------------
for tab in ('waiting', 'medications', 'procedures', 'appointments',
            'results', 'referrals', 'billing', 'inpatients'):
    body = get(f'/q/care.worklists/{tab}')
    assert 'Worklists' in body, tab
print('OK all eight operational worklists render')

post('/q/patient.list/action/patient.create', {
    'first_name': 'Worklist', 'last_name': 'Case',
    'date_of_birth': '1983-03-03', 'gender': 'F', 'codeword': 'Lantern',
})
with app.app_context():
    patient = Patient.query.filter_by(last_name='Case').one()
    patient_id = patient.id
    assert patient.codeword == 'Lantern'
    doctor_id = User.query.first().id
    queue = ServiceQueue.query.filter_by(patient_id=patient_id,
                                         status='waiting').first()
    assert queue is not None
    queue_id = queue.id
body = get('/q/care.worklists/waiting')
assert 'Worklist Case' in body and 'Call' in body
post('/q/care.worklists/action/queue.call', {'queue_id': queue_id})
with app.app_context():
    assert db.session.get(ServiceQueue, queue_id).status == 'called'
print('OK the waiting room calls a patient from the queue row')

body = get(f'/q/patient.workspace?patient_id={patient_id}')
assert 'Lantern' in body
body = get('/q/emergency.admissions/new')
assert 'Walking independently' in body and 'Alert' in body
post('/q/emergency.admissions/action/emergency.admission.create', {
    'patient_id': patient_id, 'doctor_id': doctor_id, 'ward': 'General ward',
    'arrival_mode': 'Ambulance', 'mobility': 'Stretcher',
    'consciousness': 'Drowsy', 'reason': 'Collapse',
})
with app.app_context():
    admission = (Encounter.query.filter_by(patient_id=patient_id,
                                           encounter_type='inpatient')
                 .order_by(Encounter.id.desc()).first())
    assert admission.arrival_mode == 'Ambulance'
    assert admission.mobility == 'Stretcher'
    assert admission.consciousness == 'Drowsy'
print('OK admission context is chosen from catalogs and persisted')

# --- MRN rule --------------------------------------------------------------
assert _has_repeated_digits('80011100') is True
assert _has_repeated_digits('80011234') is False
with app.app_context():
    first = generate_patient_number()
    assert first.startswith('PT') and not _has_repeated_digits(first[2:])
    db.session.add(Patient(patient_number=first, first_name='Sequence',
                           last_name='One', date_of_birth=date(1990, 1, 1)))
    db.session.commit()
    second = generate_patient_number()
    assert second != first
    assert int(second[2:]) > int(first[2:])
    assert not _has_repeated_digits(second[2:])
print('OK MRNs are sequential, unique and skip repeated-digit numbers')

# --- Operational thresholds and organisation settings ----------------------
body = get('/q/settings.operations')
assert 'Waiting-room alarm' in body
post('/q/settings.operations/action/settings.operations.save', {
    'waiting_alarm_minutes': '15', 'task_before_minutes': '20',
    'task_after_minutes': '40', 'procedure_warning_minutes': '90',
    'timezone': 'Africa/Addis_Ababa',
})
with app.app_context():
    values = {row.key: row.value for row in SystemSetting.query.all()}
    assert values['waiting_alarm_minutes'] == '15'
    queue = (ServiceQueue.query.filter_by(patient_id=patient_id,
                                          status='waiting').first())
    if queue is None:
        queue = (ServiceQueue.query.filter_by(patient_id=patient_id)
                 .order_by(ServiceQueue.id.desc()).first())
    queue.status = 'waiting'
    queue.arrival_time = datetime.now() - timedelta(minutes=45)
    db.session.commit()
    queue_id = queue.id
rows = client.get('/q/api/query/queue.list?status=waiting').get_json()
row = next(item for item in rows if item['id'] == queue_id)
assert 'overdue' in row['waiting'] and row['_row_class'] == 'table-warning'
body = get('/q/care.worklists/waiting')
assert 'overdue' in body and 'table-warning' in body
print('OK the waiting-room alarm marks overdue patients')

body = get('/q/settings.organisation')
assert 'Hospital name' in body and 'First MRN number' in body
post('/q/settings.organisation/action/settings.operations.save', {
    'hospital_name': 'General Hospital', 'country': 'Ethiopia',
    'phone': '+251-11-000', 'address': 'Addis Ababa', 'bed_count': '120',
    'mrn_first_number': '70000001', 'mrn_digits': '8',
})
with app.app_context():
    values = {row.key: row.value for row in SystemSetting.query.all()}
    assert values['hospital_name'] == 'General Hospital'
    assert values['mrn_first_number'] == '70000001'
    number = generate_patient_number()
    assert number.startswith('PT') and len(number[2:]) == 8
    assert not _has_repeated_digits(number[2:])
    assert int(number[2:]) >= 70000001
    save = post('/q/settings.organisation/action/settings.operations.save', {
        'mrn_first_number': '80000000', 'mrn_digits': '8',
    })
print('OK organisation identity and MRN rules are configurable')

body = get('/q/reports.overview/kpis')
assert 'Print / PDF' in body
print('OK reports expose browser print/PDF')
print('CATALOG TESTS PASSED')
