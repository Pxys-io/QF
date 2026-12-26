"""Regression tests for the QF 1.1 primitives added during parallel migration."""
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import app
from hms.extensions import db
from hms.models import (Appointment, Billing, Encounter, MetaTable, Patient,
                        SystemSetting, User, VitalObservation)
from hms.services.qf_language import (QFLanguageError, run_command_spec,
                                      run_query_spec, safe_eval)

app.config['WTF_CSRF_ENABLED'] = False
app.app_context().push()
with app.app_context():
    db.session.expire_on_commit = False
    admin = User.query.first()
    admin_id = admin.id
    patient = Patient.query.filter_by(last_name='QFAdvanced').first()
    if patient is None:
        patient = Patient(patient_number='PT-QFADV', first_name='Advanced',
                          last_name='QFAdvanced', date_of_birth=date(1980, 1, 1),
                          gender='F')
        db.session.add(patient)
        db.session.flush()
    er = Encounter(patient_id=patient.id, encounter_number='QF-ER-1',
                   encounter_type='er', status='active', zone='waiting',
                   triage_level=2, arrival_time=datetime.now())
    inpatient = Encounter(patient_id=patient.id, encounter_number='QF-IP-1',
                          encounter_type='inpatient', status='admitted',
                          zone='waiting', triage_level=4,
                          admitted_at=datetime.now())
    appointment = Appointment(patient_id=patient.id, doctor_id=admin.id,
                              appointment_date=datetime.now(),
                              appointment_type='consultation',
                              status='scheduled')
    bill = Billing(patient_id=patient.id, invoice_number='QF-BILL-1',
                   total_amount=100, paid_amount=40, payment_status='partial')
    db.session.add_all([er, inpatient, appointment, bill])
    db.session.flush()
    appointment_id = appointment.id
    bill_id = bill.id
    vital = VitalObservation(patient_id=patient.id, encounter_id=er.id,
                             measured_at=datetime.now(), pulse=72,
                             systolic=120, diastolic=80)
    db.session.add(vital)
    db.session.commit()
    patient_id = patient.id
    er_id = er.id
    table = MetaTable.query.first()
    if table is None:
        table = MetaTable(name='qf_adv_table', display_name='QF Advanced',
                          module_name='core', is_active=True)
        db.session.add(table)
        db.session.commit()
    table_id = table.id

ctx = {'actor': SimpleNamespace(id=admin_id), 'session': {}}

# --- board query -----------------------------------------------------------
board = run_query_spec({
    'board': {
        'model': 'Encounter',
        'group_by': 'zone',
        'filters': [{'field': 'encounter_type', 'op': 'eq', 'value': 'er'}],
        'lanes': [{'value': 'waiting', 'label': 'Waiting'},
                  {'value': 'resus', 'label': 'Resuscitation'}],
        'item': {'title': {'expr': "record.encounter_number"},
                 'badge': {'expr': "'T' + str(record.triage_level)"}},
        'stats': {'active': {'model': 'Encounter',
                             'filters': [{'field': 'encounter_type', 'op': 'eq',
                                          'value': 'er'}]}},
    }
}, ctx, {})
assert board['stats']['active'] >= 1
assert any(lane['key'] == 'waiting' and lane['items'] for lane in board['lanes'])
print('OK board grouping and stats')

# --- union query -----------------------------------------------------------
union = run_query_spec({
    'union': {
        'sources': [
            {'kind': 'patient', 'model': 'Patient',
             'filters': [{'field': 'id', 'op': 'eq', 'value': patient_id}],
             'rows': {'id': 'id', 'when': 'created_at'},
             'paginate': False},
            {'kind': 'appointment', 'model': 'Appointment',
             'filters': [{'field': 'patient_id', 'op': 'eq', 'value': patient_id}],
             'rows': {'id': 'id', 'when': 'appointment_date'},
             'paginate': False},
        ],
        'order': [{'field': 'when', 'dir': 'desc'}],
    }
}, ctx, {})
assert {row['kind'] for row in union} == {'patient', 'appointment'}
print('OK union query')

# --- expand query ----------------------------------------------------------
expanded = run_query_spec({
    'expand': {
        'model': 'MetaTable',
        'filters': [{'field': 'id', 'op': 'eq', 'value': table_id}],
        'fields': {'name': 'name'},
        'each': ['read', 'write'],
        'value': '{id}_{perm}',
        'label': '{name} · {perm}',
    }
}, ctx, {})
assert len(expanded) == 2
assert expanded[0]['value'].endswith('_read')
print('OK option expansion')

# --- distinct + lookups ----------------------------------------------------
rows = run_query_spec({
    'model': 'Encounter',
    'filters': [{'field': 'patient_id', 'op': 'eq', 'value': patient_id}],
    'distinct': {'by': 'patient_id', 'prefer': {'encounter_type': 'inpatient'}},
    'rows': {'id': 'id', 'type': 'encounter_type'},
    'lookups': {
        'latest_vital': {
            'model': 'VitalObservation',
            'match': {'patient_id': 'patient_id'},
            'order': [{'field': 'measured_at', 'dir': 'desc'}],
            'fields': {'pulse': 'pulse', 'measured': 'measured_at'},
        }
    },
    'paginate': False,
}, ctx, {})
assert len(rows) == 1 and rows[0]['type'] == 'inpatient'
assert rows[0]['latest_vital']['pulse'] == 72
print('OK distinct rows and latest lookups')

# --- default_expr filter ---------------------------------------------------
appointments = run_query_spec({
    'model': 'Appointment',
    'filters': [{'param': 'start', 'field': 'appointment_date', 'op': 'gte',
                 'default_expr': 'today()'}],
    'rows': {'id': 'id'},
    'paginate': False,
}, ctx, {})
assert any(row['id'] == appointment_id for row in appointments)
print('OK default_expr filter')

# --- post_filters + extra_rows --------------------------------------------
filtered = run_query_spec({
    'model': 'Billing',
    'filters': [{'field': 'id', 'op': 'eq', 'value': bill_id}],
    'rows': {'id': 'id', 'status': 'payment_status'},
    'extra_rows': [{'id': 0, 'status': 'static'}],
    'post_filters': [{'param': 'view', 'default': 'only_partial',
                      'skip': ['all'],
                      'expr': "params.get('view') == 'all' or status == 'partial'"}],
    'paginate': False,
}, ctx, {})
assert [row['status'] for row in filtered] == ['partial']
all_rows = run_query_spec({
    'model': 'Billing',
    'filters': [{'field': 'id', 'op': 'eq', 'value': bill_id}],
    'rows': {'id': 'id', 'status': 'payment_status'},
    'extra_rows': [{'id': 0, 'status': 'static'}],
    'post_filters': [{'param': 'view', 'default': 'all', 'skip': [],
                      'expr': "params.get('view') == 'all' or status == 'partial'"}],
    'paginate': False,
}, ctx, {'view': 'all'})
assert {row['status'] for row in all_rows} == {'partial', 'static'}
print('OK post filters and static extra rows')

# --- settings command ------------------------------------------------------
result = run_command_spec({
    'operation': 'settings',
    'settings': [{'key': 'qf_advanced_number', 'integer': True}],
    'audit': {'table': 'system_settings'},
}, ctx, {'qf_advanced_number': '12'})
assert result['saved'] == 1
assert SystemSetting.query.filter_by(key='qf_advanced_number').one().value == '12'
try:
    run_command_spec({
        'operation': 'settings',
        'settings': [{'key': 'qf_advanced_number', 'integer': True}],
    }, ctx, {'qf_advanced_number': 'not-a-number'})
except QFLanguageError:
    pass
else:
    raise AssertionError('invalid integer settings must fail')
print('OK declarative settings command')

# --- helpers ---------------------------------------------------------------
flat = safe_eval("flatten_dict(permissions, 'perm_')",
                 {'permissions': {'read': True, 'write': {'own': True}}})
assert flat == {'perm_read': True, 'perm_write_own': True}
assert safe_eval("number_series('QF', 'Billing', 'invoice_number')", {}).startswith('QF')
print('OK flatten_dict and number_series helpers')

print('QF ADVANCED LANGUAGE TESTS PASSED')
