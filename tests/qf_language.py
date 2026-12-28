"""Qrokflow 1.1 language regressions: reusable definitions, catalogs,
declarative details and native queries/commands."""
import os
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.services.qf_queries import QUERIES, run_query
from hms.capabilities.registry import COMMANDS, WorkflowError, run_command
from hms.extensions import db
from hms.models import (Appointment, Billing, Catalog, CatalogItem, Encounter,
                        LaboratoryTest, NursingOrder, NursingOrderLog, Patient,
                        PharmacyDispense, PharmacyStock, ResultView,
                        SystemSetting, User, VitalObservation)
from packs.healthcare.services.dictionaries import ensure_lab_test_types
from packs.healthcare.services.encounters import ACTIVE_STATUSES
from hms.services.pages import load_page_file
from hms.services.qf_language import (build_details, run_command_spec,
                                      run_query_spec, safe_eval)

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


# --- Safe expressions -------------------------------------------------------
assert safe_eval('1 + 2 * 3') == 7
assert safe_eval("status == 'active'", {'status': 'active'}) is True
assert safe_eval("value is None", {'value': None}) is True
assert safe_eval("value is not None", {'value': 4}) is True
assert safe_eval("to_json({'a': 1}, 2)") == '{\n  "a": 1\n}'
assert safe_eval("decimal('12.50')") == Decimal('12.50')
assert safe_eval("datetime('2026-01-02', '09:30')") == datetime(2026, 1, 2, 9, 30)
assert safe_eval("len(collect(data, 'result_'))",
                 {'data': {'result_a': '1', 'range_a': 'x'}}) == 1
assert safe_eval("flatten_dict({'a': {'b': 1}}, 't_')") == {'t_a_b': 1}
assert str(safe_eval("number_series('TST')")).startswith('TST-')
for bad in ("decimal('nope')", "datetime('2026-01-02', '99:99')",
            "float('abc')", "int('abc')"):
    try:
        safe_eval(bad)
    except WorkflowError:
        pass
    else:
        raise AssertionError(f'{bad} must raise a workflow error')
assert safe_eval("money(total - paid)", {'total': 120, 'paid': 20}) == '100.00'
assert safe_eval("days_between('2026-01-01', '2026-01-11')") == 10
assert safe_eval("age('2000-01-01')") >= 26
assert safe_eval("join_with(', ', ['a', '', 'b'])") == 'a, b'
assert safe_eval("elapsed(now())") == '0 min'
assert safe_eval("audit_detail({'chart_viewed': True})") == 'chart viewed: True'
assert safe_eval(
    "chips([{'name': 'Penicillin', 'category': 'allergy'}], 'name',"
    " {'allergy': 'danger'}, 'category')") == [
        {'label': 'Penicillin', 'variant': 'danger'}]
with app.test_request_context('/q/patient.workspace'):
    assert safe_eval(
        "page_url('patient.workspace', {'patient_id': 1})").startswith(
            '/q/patient.workspace')
try:
    safe_eval('__import__("os").system("true")')
except Exception:
    pass
else:
    raise AssertionError('arbitrary Python must not be executable')
print('OK QF expressions are safe and useful')

# --- Reusable definitions ---------------------------------------------------
definition = load_page_file('hms/pages/definitions/clinical_appointments.yaml')
fields = definition['views']['appointment.new']['fields']
keys = [field.get('key') for field in fields]
assert {'patient_id', 'clinic_id', 'doctor_id', 'appointment_type',
        'notes'} <= set(keys)
patient_field = next(field for field in fields if field['key'] == 'patient_id')
assert patient_field['options_query'] == 'clinical.patients'
print('OK reusable definitions expand into real fields')

# --- Native catalog choices -------------------------------------------------
body = get('/q/clinical.appointments/new')
assert '>Consultation<' in body and '>Telemedicine<' in body
assert '>Female<' not in body  # outside this form, proves the right catalog
body = get('/q/patient.list/register')
assert '>Female<' in body and '>Male<' in body
print('OK choices come from catalogs without Python option queries')

# --- Declarative row details ------------------------------------------------
with app.app_context():
    patient = Patient.query.filter_by(last_name='QFDetail').first()
    if patient is None:
        patient = Patient(patient_number='PT-QFDETAIL', first_name='Qf',
                          last_name='QFDetail', date_of_birth=date(1980, 1, 1),
                          gender='F')
        db.session.add(patient)
        db.session.commit()
    doctor = User.query.first()
    appointment = Appointment(patient_id=patient.id, doctor_id=doctor.id,
                              appointment_date=datetime.now(),
                              appointment_type='follow_up',
                              status='scheduled', notes='Bring previous films')
    db.session.add(appointment)
    db.session.commit()
    patient_id = patient.id

body = get('/q/clinical.appointments?date=all')
assert 'Bring previous films' in body
assert 'Booked' in body and 'Follow Up' in body
print('OK declarative details expand the appointment record')

# --- Native query and command specifications --------------------------------
assert 'settings.catalogs' in QUERIES
assert 'settings.catalog.save' in COMMANDS
with app.app_context():
    catalogs = run_query('settings.catalogs', {'actor': None, 'session': {}}, {})
    assert isinstance(catalogs, list) and catalogs
    assert any(row['name'] == 'Allergies' for row in catalogs)
    summary = run_query('settings.catalog_summary', {'actor': None, 'session': {}}, {})
    assert summary['catalogs'] >= 10 and summary['items'] >= 10
print('OK YAML-native queries execute without Python query functions')

response = client.post('/q/settings.catalogs/action/settings.catalog.save', data={
    'name': 'QF language test', 'scope': 'administrative', 'is_active': '1',
    'description': 'Created through a native command',
}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    catalog = Catalog.query.filter_by(key='qf_language_test').one()
    assert catalog.scope == 'administrative'
    catalog_id = catalog.id
response = client.post('/q/settings.catalogs/action/settings.catalog_item.save', data={
    'catalog_id': catalog_id, 'name': 'Native item', 'code': 'QF1',
    'order': '1', 'is_active': '1',
}, follow_redirects=True)
assert response.status_code == 200
with app.app_context():
    item = CatalogItem.query.filter_by(catalog_id=catalog_id,
                                       name='Native item').one()
    assert item.code == 'QF1'
print('OK YAML-native commands create and update records')

# --- YAML-native summaries (date and column-comparison filters) ------------
from sqlalchemy import func

assert QUERIES['vitals.summary'].__module__ == 'hms.services.pages'
assert QUERIES['pharmacy.summary'].__module__ == 'hms.services.pages'
with app.app_context():
    context = {'actor': None, 'session': {}}
    vitals = run_query('vitals.summary', context, {})
    assert set(vitals) == {'recorded_today', 'active_patients', 'observations'}
    assert vitals['observations'] == VitalObservation.query.count()
    assert vitals['active_patients'] == Encounter.query.filter(
        Encounter.status.in_(ACTIVE_STATUSES)).count()
    assert vitals['recorded_today'] == (VitalObservation.query
                                        .filter(func.date(
                                            VitalObservation.measured_at) ==
                                            date.today()).count())
    pharmacy = run_query('pharmacy.summary', context, {})
    assert set(pharmacy) == {'pending', 'prepared', 'partial',
                             'dispensed_today', 'low_stock'}
    assert pharmacy['pending'] == PharmacyDispense.query.filter_by(
        status='pending').count()
    assert pharmacy['dispensed_today'] == (PharmacyDispense.query
                                           .filter(PharmacyDispense.status ==
                                                   'dispensed')
                                           .filter(func.date(
                                               PharmacyDispense.dispensed_at) ==
                                               date.today()).count())
    assert pharmacy['low_stock'] == (PharmacyStock.query
                                     .filter(PharmacyStock.quantity <=
                                             PharmacyStock.reorder_level)
                                     .count())
print('OK YAML-native summaries count by date and column comparison')

# --- Composite patient queries and relation primitives ---------------------
from hms.models import PatientProfileEntry, VitalObservation as VitalModel

with app.app_context():
    composite = Patient.query.filter_by(last_name='QFComposite').first()
    if composite is None:
        composite = Patient(patient_number='PT-QFCOMP', first_name='Composite',
                            last_name='QFComposite', date_of_birth=date(1985, 5, 5),
                            gender='F')
        db.session.add(composite)
        db.session.flush()
    composite_id = composite.id
    recent = VitalModel(patient_id=composite_id, measured_at=datetime.now(),
                        pulse=71, systolic=118, diastolic=76)
    old = VitalModel(patient_id=composite_id,
                     measured_at=datetime.now() - timedelta(days=30),
                     pulse=90, systolic=150, diastolic=95)
    outpatient = Encounter(patient_id=composite_id, encounter_number='QF-COMP-OP',
                           encounter_type='outpatient', status='active')
    inpatient = Encounter(patient_id=composite_id, encounter_number='QF-COMP-IP',
                          encounter_type='inpatient', status='admitted',
                          ward='Ward A', bed='B1', admitted_at=datetime.now())
    entries = [PatientProfileEntry(patient_id=composite_id, category='allergy',
                                   name=f'Allergy {index}', status='active')
               for index in range(4)]
    bill_a = Billing(patient_id=composite_id, invoice_number='QF-COMP-1',
                     total_amount=100, paid_amount=25, payment_status='partial')
    bill_b = Billing(patient_id=composite_id, invoice_number='QF-COMP-2',
                     total_amount=50, paid_amount=0, payment_status='pending')
    db.session.add_all([recent, old, outpatient, inpatient, bill_a, bill_b,
                        *entries])
    db.session.commit()

app.app_context().push()
for name in ('patient.census', 'patient.get', 'patient.vitals',
             'patient.vitals_summary', 'patient.everything', 'patient.timeline'):
    assert QUERIES[name].__module__ == 'hms.services.pages', name

ctx = {'actor': None, 'session': {}}
census = run_query('patient.census', ctx, {'q': 'QFComposite'})
assert census['rows'] and census['rows'][0]['name'] == 'Composite QFComposite'
assert census['rows'][0]['status'] == 'Inpatient'
assert any(chip['label'].startswith('Allergy') for chip in census['rows'][0]['chips'])
assert run_query('patient.get', ctx, {'patient_id': composite_id})['active_visit'].startswith('QF-COMP-IP')
assert run_query('patient.vitals', ctx, {'patient_id': composite_id,
                                         'period': '7d'})['sample_count'] == 1
assert run_query('patient.vitals_summary', ctx,
                 {'patient_id': composite_id})['latest'].startswith('BP 118/76')
assert run_query('patient.everything', ctx,
                 {'patient_id': composite_id})['allergies']
assert any(row['kind'] == 'encounter' for row in
           run_query('patient.timeline', ctx, {'patient_id': composite_id}))

within = run_query_spec({
    'model': 'VitalObservation',
    'rows': {'id': 'id'},
    'filters': [{ 'context': 'patient_id', 'field': 'patient_id', 'op': 'eq'},
                {'param': 'period', 'field': 'measured_at', 'op': 'within',
                 'default': '7d', 'skip': ['all']}],
    'paginate': False,
}, ctx, {'patient_id': composite_id, 'period': '7d'})
assert len(within) == 1, within

looked = run_query_spec({
    'model': 'Patient',
    'rows': {'id': 'id'},
    'filters': [{'field': 'id', 'op': 'eq', 'value': composite_id}],
    'lookups': {'visit': {
        'model': 'Encounter',
        'match': {'patient_id': 'id'},
        'where': [{'field': 'status', 'op': 'in',
                   'value': ['active', 'admitted']}],
        'prefer': {'field': 'encounter_type',
                   'order': ['inpatient', 'outpatient']},
        'fields': {'type': 'encounter_type'},
    }},
    'paginate': False,
}, ctx, {})
assert looked[0]['visit']['type'] == 'inpatient', looked

related = run_query_spec({
    'model': 'Patient',
    'rows': {'id': 'id'},
    'filters': [{'field': 'id', 'op': 'eq', 'value': composite_id}],
    'relations': {'flags': {
        'relation': 'profile_entries',
        'where': [{'field': 'status', 'op': 'eq', 'value': 'active'}],
        'order': [{'field': 'name', 'dir': 'asc'}],
        'limit': 2,
        'fields': {'name': 'name'},
    }},
    'paginate': False,
}, ctx, {})
assert [row['name'] for row in related[0]['flags']] == ['Allergy 0', 'Allergy 1']

balance = run_query_spec({
    'model': 'Patient',
    'rows': {'id': 'id'},
    'filters': [{'field': 'id', 'op': 'eq', 'value': composite_id}],
    'relation_aggregates': {'balance': {
        'relation': 'bills', 'aggregate': 'sum',
        'where': [{'field': 'payment_status', 'op': 'in',
                   'value': ['pending', 'partial']}],
        'expr': 'float(record.total_amount or 0) - float(record.paid_amount or 0)',
    }},
    'paginate': False,
}, ctx, {})
assert balance[0]['balance'] == 125.0, balance

in_query = run_query_spec({
    'model': 'Billing',
    'rows': {'id': 'id'},
    'filters': [{'field': 'patient_id', 'op': 'in_query',
                 'query': {'model': 'Patient',
                           'filters': [{'field': 'id', 'op': 'eq',
                                        'value': composite_id}]}}],
    'paginate': False,
}, ctx, {})
assert len(in_query) == 2, in_query

assert safe_eval("days_ago(5).isoformat()") == (
    date.today() - timedelta(days=5)).isoformat()
assert safe_eval("enabled_keys({'a': True, 'b': False})") == ['a']
flattened = run_query_spec({
    'flatten_compose': True,
    'compose': {'a': {'constant': {'x': 1}},
                'b': {'constant': {'y': 2}}},
}, ctx, {})
assert flattened == {'x': 1, 'y': 2}, flattened
switched = run_query_spec({
    'switch': {'param': 'mode', 'default': 'on',
               'cases': {'on': {'constant': {'value': 1}},
                         'off': {'constant': {'value': 0}}}},
}, ctx, {'mode': 'off'})
assert switched == {'value': 0}, switched
expr_sum = run_query_spec({
    'summary': {'total': {
        'model': 'Billing',
        'expr': 'float(record.total_amount or 0)',
        'filters': [{'field': 'patient_id', 'op': 'eq',
                     'value': composite_id}],
    }},
}, ctx, {})
assert expr_sum['total'] == 150.0, expr_sum
dated = run_query_spec({
    'aggregate': {'model': 'VitalObservation', 'group_by': 'measured_at',
                  'group_date': True,
                  'filters': [{'field': 'patient_id', 'op': 'eq',
                               'value': composite_id}],
                  'rows': {'date': {'expr': 'str(group)'}, 'count': 'count'},
                  'order': [{'field': 'date', 'dir': 'asc'}]},
}, ctx, {})
assert len(dated) == 2 and all(isinstance(row['date'], str) for row in dated)

from hms.models import MetaField, MetaTable
from packs.core_platform.services.dynamic import ensure_meta_tables_exist
ensure_meta_tables_exist()
assert MetaTable.query.filter_by(name='patients').first() is not None
dynamic_rows = run_query_spec({
    'model': {'dynamic': True},
    'fields_from': {'param': 'table'},
    'search_from': {'param': 'table'},
    'paginate': {'size': 20},
}, ctx, {'table': 'patients', 'q': 'QFComposite'})
assert dynamic_rows['rows'], dynamic_rows
assert 'patient_number' in dynamic_rows['rows'][0]
dynamic_record = run_query_spec({
    'single': {'model': {'dynamic': True},
               'lookup': {'param': 'record_id', 'field': 'id'},
               'defaults': {}},
    'record_fields': {'param': 'table'},
}, ctx, {'table': 'patients', 'record_id': composite_id})
assert dynamic_record.get('id') == composite_id
assert len(dynamic_record) > 1
prepended = run_query_spec({
    'model': 'MetaField', 'rows': {'key': 'name'}, 'paginate': False,
    'prepend_rows': [{'key': 'id', 'label': 'ID'}],
}, ctx, {})
assert prepended[0]['key'] == 'id'
print('OK composite patient screens and relation primitives run from YAML')

# --- YAML-native command with validation, expressions, event and audit ------
assert COMMANDS['pharmacy.prepare'].__module__ == 'hms.services.pages'
with app.app_context():
    actor = User.query.first()
    patient = Patient.query.first()
    line = PharmacyDispense(patient_id=patient.id,
                            medication_name='QF prepare regression',
                            quantity_ordered=2, status='pending')
    db.session.add(line)
    db.session.flush()
    line_id = line.id
    result = run_command('pharmacy.prepare',
                         {'actor': actor, 'session': {}},
                         {'dispense_id': line_id})
    prepared = db.session.get(PharmacyDispense, line_id)
    assert prepared.status == 'prepared'
    assert prepared.prepared_by == actor.id and prepared.prepared_at is not None
    assert result['dispense_id'] == line_id and result['status'] == 'prepared'
    closed = PharmacyDispense(patient_id=patient.id,
                              medication_name='QF closed regression',
                              quantity_ordered=1, status='dispensed')
    db.session.add(closed)
    db.session.flush()
    try:
        run_command('pharmacy.prepare', {'actor': actor, 'session': {}},
                    {'dispense_id': closed.id})
    except WorkflowError as error:
        assert 'already closed' in str(error).lower()
    else:
        raise AssertionError('a closed line must not be prepared again')
    db.session.rollback()
print('OK YAML-native commands validate and set expressions')

# --- Dynamic form fields from a record's list source ------------------------
assert QUERIES['lab.results'].__module__ == 'hms.services.pages'
assert QUERIES['lab.result_fields'].__module__ == 'hms.services.pages'
with app.app_context():
    ensure_lab_test_types()
    patient = Patient.query.first()
    lab = LaboratoryTest(patient_id=patient.id,
                         test_type='Complete Blood Count (CBC)',
                         status='pending', priority='routine')
    db.session.add(lab)
    db.session.flush()
    lab_id = lab.id
    context = {'actor': None, 'session': {}}
    fields = run_query('lab.result_fields', context, {'test_id': lab_id})
    keys = {field['key'] for field in fields}
    assert {'result_wbc', 'result_hemoglobin', 'range_wbc', 'status',
            'notes'} <= keys, keys
    wbc = next(field for field in fields if field['key'] == 'result_wbc')
    assert 'White Blood Cells' in wbc['label']
    assert 'Normal range' in wbc['help']
    lab.results = {'wbc': '5.2'}
    db.session.flush()
    payload = run_query('lab.results', context, {'test_id': lab_id})
    assert payload['test_id'] == lab_id
    assert payload['result_wbc'] == '5.2'
    assert payload['range_wbc'] == '4.5-11.0'
    empty = run_query('lab.results', context, {'test_id': 'not-a-number'})
    assert empty['fields'] == []
    db.session.rollback()
print('OK dynamic form fields build from a JSON list source')

# --- Worklist distinct, latest lookup and post filter ----------------------
assert QUERIES['vitals.worklist'].__module__ == 'hms.services.pages'
with app.app_context():
    patient = Patient(patient_number='PT-QFWL', first_name='Qf',
                      last_name='Worklistcase', date_of_birth=date(1980, 1, 1),
                      gender='F')
    db.session.add(patient)
    db.session.flush()
    db.session.add_all([
        Encounter(patient_id=patient.id, encounter_number='QF-WL-1',
                  encounter_type='outpatient', status='active'),
        Encounter(patient_id=patient.id, encounter_number='QF-WL-2',
                  encounter_type='inpatient', status='active',
                  ward='ICU', bed='B1'),
    ])
    db.session.flush()
    context = {'actor': None, 'session': {}}
    rows = run_query('vitals.worklist', context,
                     {'view': 'all', 'q': 'Worklistcase'})
    assert len(rows['rows']) == 1, rows['rows']
    row = rows['rows'][0]
    assert row['visit'] == 'QF-WL-2'
    assert row['status'] == 'Due' and row['last_measured'] == 'Never'
    assert row['location'] == 'ICU / B1'
    assert len(run_query('vitals.worklist', context,
                         {'q': 'Worklistcase'})['rows']) == 1
    db.session.add(VitalObservation(patient_id=patient.id,
                                    measured_at=datetime.now(),
                                    systolic=120, diastolic=80, pulse=70))
    db.session.flush()
    assert run_query('vitals.worklist', context,
                     {'q': 'Worklistcase'})['rows'] == []
    all_rows = run_query('vitals.worklist', context,
                         {'view': 'all', 'q': 'Worklistcase'})['rows']
    assert all_rows[0]['status'] == 'Recent'
    assert all_rows[0]['due'] is False
    db.session.rollback()
print('OK worklists dedupe patients, prefer inpatient and filter due rows')

# --- Command child records (conditional related create) --------------------
assert COMMANDS['nursing.order.stop'].__module__ == 'hms.services.pages'
with app.app_context():
    actor = User.query.first()
    patient = Patient.query.first()
    order = NursingOrder(patient_id=patient.id, title='QF stop regression',
                         status='active', start_date=date.today())
    db.session.add(order)
    db.session.flush()
    run_command('nursing.order.stop', {'actor': actor, 'session': {}},
                {'order_id': order.id, 'notes': 'Course complete'})
    stopped = db.session.get(NursingOrder, order.id)
    log = NursingOrderLog.query.filter_by(order_id=order.id).one()
    assert stopped.status == 'stopped'
    assert log.action == 'stopped' and log.notes == 'Course complete'
    assert log.logged_by == actor.id
    db.session.rollback()
print('OK commands create conditional child records')

# --- Requested primitives: any, single counts, resolve, context, upsert ----
with app.app_context():
    context = {'actor': None, 'session': {}}
    patient = Patient.query.first()
    any_spec = {
        'model': 'Patient',
        'rows': {'id': 'id', 'last': 'last_name', 'first': 'first_name'},
        'filters': [{'any': [
            {'param': 'q', 'field': 'last_name', 'op': 'like'},
            {'param': 'q', 'field': 'first_name', 'op': 'like'},
        ]}],
        'paginate': False,
        'limit': 5,
    }
    rows = run_query_spec(any_spec, context, {'q': 'QFDetail'})
    assert rows and any(row['last'] == 'QFDetail' for row in rows), rows

    counts_spec = {
        'single': {'model': 'Patient',
                   'lookup': {'param': 'patient_id', 'field': 'id'}},
        'rows': {'patient_id': 'id'},
        'counts': {'visits': {'relation': 'encounters'}},
        'computed': {'visits_label': {'expr': "str(visits) + ' visits'"}},
    }
    counted = run_query_spec(counts_spec, context, {'patient_id': patient.id})
    assert counted['visits'] == len(patient.encounters)
    assert counted['visits_label'] == f'{len(patient.encounters)} visits'

    aggregates = run_query_spec({
        'single': {'model': 'Patient',
                   'lookup': {'param': 'patient_id', 'field': 'id'}},
        'rows': {'patient_id': 'id'},
        'relation_aggregates': {
            'visit_count': {'relation': 'encounters', 'aggregate': 'count'},
            'visit_id_sum': {'relation': 'encounters', 'aggregate': 'sum',
                             'field': 'id'},
        },
    }, context, {'patient_id': patient.id})
    assert aggregates['visit_count'] == len(patient.encounters)
    assert aggregates['visit_id_sum'] == sum(
        encounter.id for encounter in patient.encounters)

    db.session.add(Encounter(patient_id=patient.id,
                             encounter_number='QF-LATEST',
                             encounter_type='outpatient', status='active'))
    db.session.flush()
    looked = run_query_spec({
        'single': {'model': 'Patient',
                   'lookup': {'param': 'patient_id', 'field': 'id'}},
        'rows': {'patient_id': 'id'},
        'lookups': {'latest_visit': {
            'model': 'Encounter',
            'match': {'patient_id': 'id'},
            'order': [{'field': 'created_at', 'dir': 'desc'}],
            'fields': {'number': 'encounter_number'},
        }},
    }, context, {'patient_id': patient.id})
    assert looked['latest_visit']['number'] == 'QF-LATEST'

    resolved = run_query_spec({
        'single': {'model': 'Catalog',
                   'lookup': {'param': 'catalog_id', 'field': 'id'},
                   'resolve': [{'param': 'key', 'field': 'key'}]},
        'rows': {'id': 'id'},
    }, context, {'key': 'qf_language_test'})
    assert resolved['id'] == Catalog.query.filter_by(
        key='qf_language_test').one().id

    context_spec = {'context': {
        'model': 'Patient',
        'lookup': {'param': 'patient_id', 'field': 'id'},
        'label': 'Patient',
        'value': {'expr': "record.first_name + ' ' + record.last_name"},
        'meta': [{'label': 'MRN', 'field': 'patient_number'}],
    }}
    selected = run_query_spec(context_spec, context,
                              {'patient_id': patient.id})
    assert selected['label'] == 'Patient'
    assert selected['value'] == f'{patient.first_name} {patient.last_name}'
    assert selected['meta'] == [{'label': 'MRN',
                                 'value': patient.patient_number}]

    catalog_id = Catalog.query.filter_by(key='qf_language_test').one().id
    upsert = {
        'model': 'CatalogItem', 'operation': 'create', 'upsert': True,
        'upsert_key': ['catalog_id', 'name'],
        'lookup': {'param': 'catalog_id', 'field': 'catalog_id'},
        'required': ['catalog_id', 'name'],
        'fields': {
            'catalog_id': {'field': 'catalog_id'},
            'name': {'field': 'name'},
            'code': {'field': 'code', 'create_only': True},
        },
    }
    first = run_command_spec(upsert, context, {
        'catalog_id': catalog_id, 'name': 'Upsert QF', 'code': 'A'})
    second = run_command_spec(upsert, context, {
        'catalog_id': catalog_id, 'name': 'Upsert QF', 'code': 'B'})
    assert first['id'] == second['id']
    assert db.session.get(CatalogItem, first['id']).code == 'A'

    choice_spec = {
        'model': 'CatalogItem', 'operation': 'create',
        'required': ['catalog_id', 'name'],
        'fields': {
            'catalog_id': {'field': 'catalog_id'},
            'name': {'field': 'name'},
            'code': {'field': 'code', 'transform': 'choices',
                     'allowed': ['A', 'B'], 'fallback': 'A'},
        },
    }
    choice = run_command_spec(choice_spec, context, {
        'catalog_id': catalog_id, 'name': 'Choice QF', 'code': 'Z'})
    assert db.session.get(CatalogItem, choice['id']).code == 'A'

    from flask import session as flask_session
    with app.test_request_context('/'):
        update_spec = {
            'model': 'Catalog', 'operation': 'update',
            'lookup': {'param': 'catalog_id', 'field': 'id'},
            'set': {'name': {'expr': 'record.name'}},
            'session': {'set': {'qf_patient': {'value': '42'}}},
        }
        run_command_spec(update_spec, context, {'catalog_id': catalog_id})
        assert flask_session.get('qf_patient') == '42'
        update_spec['session'] = {'clear': ['qf_patient']}
        run_command_spec(update_spec, context, {'catalog_id': catalog_id})
        assert 'qf_patient' not in flask_session

    assert run_query_spec({'ensure': 'rcm', 'constant': {'ok': 1}},
                          context, {}) == {'ok': 1}

    composed = run_query_spec({'compose': {
        'one': {'constant': {'x': 1}},
        'patients': {'model': 'Patient',
                     'summary': {'all': {'model': 'Patient'}}},
    }}, context, {})
    assert composed['one'] == {'x': 1}
    assert composed['patients']['all'] >= 1

    series_patient = Patient(patient_number='PT-QFSERIES',
                             first_name='Qf', last_name='Seriescase',
                             date_of_birth=date(1980, 1, 1), gender='F')
    db.session.add(series_patient)
    db.session.flush()
    db.session.add_all([
        VitalObservation(patient_id=series_patient.id,
                         measured_at=datetime(2026, 1, 1, 9),
                         pulse=70, systolic=120),
        VitalObservation(patient_id=series_patient.id,
                         measured_at=datetime(2026, 1, 1, 10),
                         pulse=75, systolic=125),
    ])
    db.session.flush()
    chart = run_query_spec({'series': {
        'model': 'VitalObservation',
        'filters': [{'field': 'patient_id', 'op': 'eq',
                     'value': series_patient.id}],
        'order': [{'field': 'measured_at', 'dir': 'asc'}],
        'x': 'measured_at',
        'metrics': [{'key': 'heart_rate', 'label': 'Heart rate',
                     'fields': ['pulse', 'heart_rate'], 'unit': 'bpm'}],
    }}, context, {})
    assert chart['sample_count'] == 2
    assert chart['series'][0]['points'][1]['y'] == 75
    assert chart['series'][0]['latest_value'] == 75

    aggregated = run_query_spec({'aggregate': {
        'model': 'Encounter',
        'group_by': 'status',
        'count': 'id',
        'order': [{'field': 'count', 'dir': 'desc'}],
        'rows': {'status': 'group', 'visits': 'count'},
    }}, context, {})
    assert isinstance(aggregated, list) and aggregated
    assert 'status' in aggregated[0] and 'visits' in aggregated[0]
    assert sum(row['visits'] for row in aggregated) == Encounter.query.count()

    merged = run_query_spec({'union': {
        'sources': [
            {'model': 'Patient', 'kind': 'patient',
             'rows': {'label': 'last_name', 'when': 'created_at'},
             'filters': [{'param': 'patient_id', 'field': 'id', 'op': 'eq'}],
             'paginate': False},
            {'model': 'Encounter', 'kind': 'visit',
             'rows': {'label': 'encounter_number', 'when': 'created_at'},
             'filters': [{'param': 'patient_id', 'field': 'patient_id',
                          'op': 'eq'}],
             'paginate': False},
        ],
        'order': [{'field': 'when', 'dir': 'desc'}],
        'limit': 20,
    }}, context, {'patient_id': patient.id})
    assert 'patient' in {row['kind'] for row in merged}
    assert all('when' in row and 'kind' in row for row in merged)

    defaulted = run_query_spec({
        'model': 'Encounter', 'rows': {'id': 'id'}, 'paginate': False,
        'filters': [{'param': 'floor', 'field': 'id', 'op': 'gte',
                     'default_expr': '1'}],
    }, context, {})
    assert len(defaulted) == Encounter.query.filter(
        Encounter.id >= 1).count()

    expanded = run_query_spec({'expand': {
        'model': 'Catalog',
        'each': ['read', 'write'],
        'value': 'c_{id}_{perm}',
        'label': '{name} · {perm}',
    }}, context, {})
    assert expanded and any(row['value'].endswith('_write')
                            for row in expanded)
    labelled = run_query_spec({'expand': {
        'model': 'Catalog',
        'each': [{'value': 'read', 'label': 'Read'}],
        'fields': {'name': 'name'},
        'value': 'c_{id}_{perm}',
        'label': '{name} · {perm_label}',
    }}, context, {})
    assert labelled and labelled[0]['label'].endswith('· Read')

    extra = run_query_spec({
        'model': 'Patient', 'rows': {'id': 'id'}, 'paginate': False,
        'filters': [{'field': 'id', 'op': 'eq', 'value': -1}],
        'extra_rows': [{'id': 'builtin', 'label': 'Built-in'}],
    }, context, {})
    assert extra == [{'id': 'builtin', 'label': 'Built-in'}]

    exists = run_query_spec({
        'model': 'Patient', 'rows': {'id': 'id'}, 'paginate': False,
        'filters': [{'field': 'encounters', 'mode': 'exists',
                     'where': [{'field': 'status', 'op': 'in',
                                'value': ['active']}]}],
    }, context, {})
    assert isinstance(exists, list)
    empty = run_query_spec({
        'model': 'Patient', 'rows': {'id': 'id'}, 'paginate': False,
        'filters': [{'field': 'encounters', 'mode': 'empty',
                     'where': [{'field': 'status', 'op': 'eq',
                                'value': 'no-such-status'}]}],
    }, context, {})
    assert len(empty) == Patient.query.count()

    board = run_query_spec({'board': {
        'model': 'Encounter',
        'group_by': 'zone',
        'filters': [{'field': 'status', 'op': 'in',
                     'value': ['active', 'triaged', 'in_consultation',
                               'admitted']}],
        'lanes': [{'value': 'triage', 'label': 'Triage', 'color': 'warning'}],
        'item': {'title': {'expr': 'record.encounter_number'},
                 'subtitle': {'expr': "record.zone or ''"}},
        'stats': {'active': {'model': 'Encounter',
                             'filters': [{'field': 'status', 'op': 'in',
                                          'value': ['active', 'triaged',
                                                    'in_consultation',
                                                    'admitted']}]}},
    }}, context, {})
    assert isinstance(board['lanes'], list) and 'active' in board['stats']

    settings = run_command_spec({
        'operation': 'settings',
        'settings': [{'key': 'qf_test_int', 'integer': True},
                     {'key': 'qf_test_text'}],
    }, context, {'qf_test_int': '5', 'qf_test_text': 'hello'})
    assert settings['saved'] == 2
    assert SystemSetting.query.filter_by(key='qf_test_int').one().value == '5'
    try:
        run_command_spec({'operation': 'settings',
                          'settings': [{'key': 'qf_test_int',
                                        'integer': True}]},
                         context, {'qf_test_int': 'abc'})
    except WorkflowError:
        pass
    else:
        raise AssertionError('settings integers must reject malformed input')
    db.session.rollback()

    related = run_query_spec({
        'model': 'User', 'rows': {'id': 'id'},
        'filters': [{'field': 'role.name', 'op': 'like', 'value': 'doctor'}],
        'paginate': False,
    }, context, {})
    assert related, 'relation filters must match role names'

    fallback = run_query_spec({
        'model': 'User', 'rows': {'id': 'id'}, 'paginate': False,
        'filters': [{'field': 'last_name', 'op': 'eq', 'value': 'No Such User'},
                    {'field': 'role.name', 'op': 'like', 'value': 'doctor'}],
        'fallback': {'model': 'User', 'rows': {'id': 'id'},
                     'paginate': False},
        'fallback_when': {'expr': "not params.get('clinic_id')"},
    }, context, {})
    assert fallback, 'fallback specs must run when the primary rows are empty'
    db.session.rollback()

assert QUERIES['clinical.doctors'].__module__ == 'hms.services.pages'
with app.app_context():
    doctors = run_query('clinical.doctors', {'actor': None, 'session': {}}, {})
    assert doctors and {'id', 'name'} <= set(doctors[0])
    form = run_query('nursing.order_form',
                     {'actor': None, 'session': {'patient_context_id': 3}}, {})
    assert form['patient_id'] == 3
    assert form['start_date'] == date.today().isoformat()
print('OK any-filter, single counts, resolve, context and composite upsert')

# --- Native lab results command: collect, validate, unique child -----------
assert COMMANDS['lab.results'].__module__ == 'hms.services.pages'
with app.app_context():
    patient = Patient.query.first()
    lab = LaboratoryTest(patient_id=patient.id, test_type='CBC',
                         status='pending', priority='routine')
    db.session.add(lab)
    db.session.flush()
    context = {'actor': User.query.first(), 'session': {}}
    run_command('lab.results', context, {
        'test_id': lab.id, 'status': 'preliminary',
        'result_wbc': '5.0', 'range_wbc': '4-11',
    })
    saved = db.session.get(LaboratoryTest, lab.id)
    assert saved.results == {'wbc': '5.0'}
    assert saved.reference_ranges == {'wbc': '4-11'}
    assert saved.status == 'preliminary'
    assert ResultView.query.filter_by(result_reference='CBC',
                                      patient_id=patient.id).count() == 0
    run_command('lab.results', context, {
        'test_id': lab.id, 'status': 'final', 'result_wbc': '6.0'})
    assert ResultView.query.filter_by(result_reference='CBC',
                                      patient_id=patient.id).count() == 1
    run_command('lab.results', context, {
        'test_id': lab.id, 'status': 'final', 'result_wbc': '6.1'})
    assert ResultView.query.filter_by(result_reference='CBC',
                                      patient_id=patient.id).count() == 1
    try:
        run_command('lab.results', context, {'test_id': lab.id,
                                             'status': 'preliminary'})
    except WorkflowError as error:
        assert 'at least one result' in str(error).lower()
    else:
        raise AssertionError('a result value is required')
    db.session.rollback()
print('OK native lab results command collects, validates and notifies once')

# --- Declarative detail unit check -----------------------------------------
details = build_details({
    'summary': [{'label': 'Total', 'expr': 'total - paid', 'format': 'money'},
                {'label': 'Patient', 'field': 'patient', 'format': 'title'}],
    'text': [{'label': 'Notes', 'field': 'notes'}],
}, {'total': 100, 'paid': 40, 'patient': 'a patient',
    'notes': 'Follow up'}, {'actor': None}, {})
assert details['summary'][0]['value'] == '60.00'
assert details['text'] == 'Notes: Follow up'
# --- QF service bridge: QF owns the contract, Python stays a connector -----
class _DeniedRole:
    is_db_admin = False
    permissions = {}
    table_permissions = {}
    module_permissions = {}


class _DeniedActor:
    role = _DeniedRole()
    id = None


with app.app_context():
    allowed = {'actor': User.query.filter(User.role.has(is_db_admin=False)).first()
               or User.query.first(), 'session': {}}
    allowed['actor'] = User.query.first()
    systems = run_query_spec({'service': 'clinical.code_systems',
                              'permission': 'view_medical_records'}, allowed, {})
    assert isinstance(systems, list) and systems, 'query service must run'
    try:
        run_query_spec({'service': 'clinical.code_systems',
                        'permission': 'view_medical_records'},
                       {'actor': _DeniedActor(), 'session': {}}, {})
    except WorkflowError:
        pass
    else:
        raise AssertionError('a QF service query must enforce its permission')
    try:
        run_query_spec({'service': 'no.such.query'}, {'actor': None}, {})
    except WorkflowError as error:
        assert 'service' in str(error).lower()
    else:
        raise AssertionError('an unknown query service must fail')

    with app.test_request_context('/q/patient.workspace'):
        patient = Patient.query.first()
        result = run_command_spec({
            'service': 'patient.set_context', 'permission': 'view_patients',
            'required': ['patient_id'],
        }, allowed, {'patient_id': patient.id})
        assert result['patient_id'] == patient.id
        try:
            run_command_spec({
                'service': 'patient.set_context', 'permission': 'view_patients',
                'required': ['patient_id'],
            }, allowed, {'patient_id': ''})
        except WorkflowError as error:
            assert 'required' in str(error).lower()
        else:
            raise AssertionError('a QF service command must enforce required')
        try:
            run_command_spec({'service': 'patient.set_context',
                              'permission': 'view_patients'},
                             {'actor': _DeniedActor(), 'session': {}},
                             {'patient_id': patient.id})
        except WorkflowError:
            pass
        else:
            raise AssertionError('a QF service command must enforce permission')
print('OK QF service bridge enforces its own contract before the connector')

# --- Command step composition -----------------------------------------------
from hms.capabilities.registry import COMMANDS  # noqa: E402


def _step_echo(context, payload):
    return {'seen': payload.get('value'),
            'double': int(payload.get('value') or 0) * 2,
            'keys': sorted(payload.keys())}


COMMANDS['test.step.echo'] = _step_echo
try:
    with app.app_context():
        composed = run_command_spec({
            'steps': [
                {'command': {
                    'name': 'test.step.echo',
                    'params': {'value': {'expr': "int(data.get('n') or 0) * 3"}},
                }, 'as': 'echo'},
                {'return': {'echo_value': '@echo.seen', 'double': '@echo.double'}},
            ],
        }, {'actor': None, 'session': {}}, {'n': '4'})
        assert composed == {'echo_value': 12, 'double': 24}, composed
        isolated = run_command_spec({
            'steps': [
                {'command': {
                    'name': 'test.step.echo',
                    'params': {'value': '7'},
                }, 'as': 'echo'},
                {'return': {'keys': '@echo.keys'}},
            ],
        }, {'actor': None, 'session': {}}, {'n': '4', 'outer_only': 'leak'})
        assert isolated == {'keys': ['value']}, isolated
        defaulted = run_command_spec({
            'defaults': {'n': {'value': '5'}},
            'required': ['n'],
            'validate': [{'expr': "int(data.get('n') or 0) >= 5",
                          'message': 'Number too small.'}],
            'steps': [{'return': {'n': '$n'}}],
        }, {'actor': None, 'session': {}}, {})
        assert defaulted == {'n': '5'}, defaulted
        related_spec = {
            'related': {'patient': {'model': 'Patient',
                                    'param': 'patient_id'}},
            'validate': [{'expr': "patient is not None",
                          'message': 'Patient not found.'}],
            'steps': [{'return': {'ok': True}}],
        }
        try:
            run_command_spec(related_spec, {'actor': None, 'session': {}},
                             {'patient_id': 'abc'})
        except WorkflowError as error:
            assert 'patient not found' in str(error).lower(), str(error)
        else:
            raise AssertionError('malformed related id must not bypass validate')
        for spec, needle in (
            ({'steps': [{'return': {'ok': True}}], 'required': ['n']}, 'required'),
            ({'steps': [{'return': {'ok': True}}],
              'validate': [{'expr': "int(data.get('n') or 0) > 10",
                            'message': 'Number too small.'}]}, 'small'),
            ({'steps': [{'command': {
                'name': 'test.step.echo', 'params': [1]}}]}, 'mapping'),
        ):
            try:
                run_command_spec(spec, {'actor': None, 'session': {}},
                                 {'n': ''} if needle == 'required' else {'n': '4'})
            except WorkflowError as error:
                assert needle in str(error).lower(), str(error)
            else:
                raise AssertionError(f'step command must enforce {needle}')
finally:
    COMMANDS.pop('test.step.echo', None)
print('OK command step composes registered QF commands and enforces its contract')

# Command steps isolate payloads and refuse recursion cycles.
def _step_cycle(context, payload):
    return run_command_spec({
        'steps': [{'command': {'name': 'test.step.cycle'}}],
    }, context, payload)


COMMANDS['test.step.cycle'] = _step_cycle
try:
    with app.app_context():
        try:
            run_command_spec({
                'steps': [{'command': {'name': 'test.step.cycle'}}],
            }, {'actor': None, 'session': {}}, {})
        except WorkflowError as error:
            message = str(error).lower()
            assert 'cycle' in message or 'depth' in message, message
        else:
            raise AssertionError('command step cycle must be refused')
finally:
    COMMANDS.pop('test.step.cycle', None)
print('OK command step refuses recursion cycles')

# with_lock refreshes read snapshots without discarding flushed writes.
from hms.services.qf_steps import run_steps  # noqa: E402


with app.app_context():
    run_steps({'steps': [
        {'create': {'model': 'SystemSetting', 'fields': {
            'key': {'expr': "data.get('key')"}, 'value': 'before'}, 'as': 'setting'}},
        {'with_lock': {'key': 'qf-step-lock-test', 'steps': [
            {'update': {'model': 'SystemSetting', 'lookup': {'id': '@setting.id'},
                        'fields': {'value': 'after'}}}]}},
    ]}, {'actor': None, 'session': {}}, {'key': 'qf_step_lock_preserve'})
    row = SystemSetting.query.filter_by(key='qf_step_lock_preserve').one()
    assert row.value == 'after', row.value
    db.session.delete(row)
    db.session.commit()
print('OK with_lock preserves writes flushed by earlier steps')

print('QF LANGUAGE TESTS PASSED')
