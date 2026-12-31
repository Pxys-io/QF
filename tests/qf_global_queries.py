"""Global QF query registry regressions (Q1).

Every query in ``hms/pages/definitions/_global.yaml`` must be QF-owned at
runtime: either a declarative spec or a ``service:`` spec that wraps the
Python connector. This test proves the registered shape and the permission
contract on an isolated database (``/tmp/qf-q1.db``).

Run with::

    DATABASE_URL=sqlite:////tmp/qf-q1.db .venv/bin/python manage.py reset-db
    DATABASE_URL=sqlite:////tmp/qf-q1.db .venv/bin/python tests/qf_global_queries.py
"""
import os
import sys
from datetime import date, datetime

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.services.qf_queries import PYTHON_QUERIES, QUERIES, run_query
from hms.extensions import db
from hms.models import Billing, Claim, MetaTable, Patient, QrokflowWidget, User
from hms.services.qf_language import QFLanguageError, run_query_spec

app.config['WTF_CSRF_ENABLED'] = False
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
candidates = []
for base in [os.path.join(ROOT, 'packs', 'core_platform', 'pages'),
             os.path.join(ROOT, 'packs', 'healthcare', 'pages'),
             os.path.join(ROOT, 'hms', 'pages', 'definitions')]:
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            if name.startswith('_global') and name.endswith('.yaml'):
                candidates.append(os.path.join(base, name))
SPECS = {}
for p in candidates:
    with open(p, encoding='utf-8') as handle:
        SPECS.update(((yaml.safe_load(handle) or {}).get('queries') or {}))

assert len(SPECS) == 49, f'expected 49 global queries, got {len(SPECS)}'


class _DeniedRole:
    is_db_admin = False
    permissions = {}
    table_permissions = {}
    module_permissions = {}


class _DeniedActor:
    role = _DeniedRole()
    id = None


def _actor():
    return User.query.filter(User.username == 'admin').first() or User.query.first()


def _denied_query(name, params=None):
    try:
        run_query(name, {'actor': _DeniedActor(), 'session': {}}, params or {})
    except Exception:
        return True
    return False


with app.app_context():
    # Every global query is registered by the QF runtime, not by @query.
    for name in SPECS:
        assert name in QUERIES, name
        assert QUERIES[name].__module__ == 'hms.services.pages', name
    # Fully declarative specs no longer have a Python implementation.
    declarative = [name for name, spec in SPECS.items() if not spec.get('service')]
    services = [name for name, spec in SPECS.items() if spec.get('service')]
    assert len(declarative) == 17, len(declarative)
    assert len(services) == 32, len(services)
    for name in declarative:
        assert name not in PYTHON_QUERIES, f'{name} still has a Python @query'
    for name in services:
        assert name in PYTHON_QUERIES, f'{name} service connector is missing'

    actor = _actor()
    assert actor is not None, 'seed the database first (manage.py reset-db)'
    context = {'actor': actor, 'session': {}}
    patient = Patient.query.filter_by(is_active=True).first()
    if patient is None:
        patient = Patient(
            patient_number=f'QFQ1{int(datetime.now().timestamp())}',
            first_name='Global', last_name='QueryCase',
            date_of_birth=date(1990, 1, 1), gender='F',
            registration_date=datetime.now(), is_active=True)
        db.session.add(patient)
        db.session.flush()
    assert patient is not None, 'seed a patient first'

    # --- Global search (QF declarative search-index contract) --------------
    search = run_query('qf.search', context, {'q': patient.first_name})
    assert isinstance(search, dict), search
    assert {'q', 'results', 'groups', 'total'} <= set(search)
    suggestions = run_query('qf.search.suggest', context, {'q': patient.first_name})
    assert isinstance(suggestions, dict) and 'suggestions' in suggestions
    status = run_query('qf.search.status', context, {})
    assert isinstance(status, dict) and 'indexes' in status

    # --- Declarative projections -------------------------------------------
    lab_types = run_query('clinical.lab_types', context, {'q': 'CBC'})
    assert isinstance(lab_types, list) and lab_types
    assert {'id', 'name', 'result_fields'} <= set(lab_types[0])
    assert all(item['id'] == item['name'] for item in lab_types), \
        'the lab option value must stay the test name'
    assert all('CBC' in str(item['name']).upper() or
               'CBC' in str(item.get('code') or '').upper()
               for item in lab_types)

    meds = run_query('clinical.medications', context, {'q': 'para'})
    assert isinstance(meds, list) and meds
    assert {'id', 'name', 'label'} <= set(meds[0])
    assert meds[0]['label'].startswith(meds[0]['name'])

    services_list = run_query('financial.services', context, {'q': 'consult'})
    assert isinstance(services_list, list) and services_list
    assert {'id', 'code', 'name', 'unit_price'} <= set(services_list[0])
    assert isinstance(services_list[0]['unit_price'], float)

    all_bills = run_query('financial.patient_bills', context, {})
    assert all_bills == [], 'an absent patient must not list every bill'

    # --- Finance context + patient bills -----------------------------------
    invoice = f'QFQ1-{int(datetime.now().timestamp())}'
    bill = Billing(patient_id=patient.id, invoice_number=invoice,
                   invoice_date=date.today(), total_amount=250,
                   paid_amount=100, payment_status='partial')
    db.session.add(bill)
    db.session.flush()
    bills = run_query('financial.patient_bills', context,
                      {'patient_id': patient.id})
    row = next(item for item in bills if item['id'] == bill.id)
    assert row['outstanding'] == 150.0 and row['total_amount'] == 250.0
    bill_context = run_query('financial.bill_context', context,
                             {'bill_id': bill.id})
    assert bill_context['label'] == 'Invoice'
    assert bill_context['value'] == invoice
    assert len(bill_context['meta']) == 4
    assert bill_context['meta'][0]['value'].startswith(patient.first_name)
    assert bill_context['meta'][3]['value'] == '100.00'

    claim = Claim(claim_number=f'CLQ1-{bill.id}', patient_id=patient.id,
                  status='draft', total_amount=75)
    db.session.add(claim)
    db.session.flush()
    claim_context = run_query('rcm.claim_context', context,
                              {'claim_id': claim.id})
    assert claim_context['label'] == 'Claim'
    assert claim_context['value'] == claim.claim_number
    assert claim_context['meta'][1]['value'] == 'Self-pay'

    summary = run_query('patient.medications_summary', context,
                        {'patient_id': patient.id})
    assert set(summary) == {'prescribed', 'open', 'dispensed', 'given_today'}
    assert all(isinstance(value, int) for value in summary.values())

    tables = run_query('system.tables_api', context, {})
    assert set(tables) == {'tables'} and isinstance(tables['tables'], list)
    actions = run_query('system.quick_actions_api', context, {})
    assert set(actions) == {'actions'} and isinstance(actions['actions'], list)
    assert all(isinstance(item['url'], str)
               for item in actions['actions'])
    from hms.models import QuickAction
    quick = QuickAction(name=f'q1_{bill.id}', display_name='Q1 action',
                        action_type='relative',
                        action_target='/q/system.admin',
                        is_active=True, sort_order=999)
    db.session.add(quick)
    db.session.flush()
    with app.test_request_context('/q/system.admin'):
        actions = run_query('system.quick_actions_api', context, {})
    assert next(item for item in actions['actions']
                if item['id'] == quick.id)['url'] == '/q/system.admin'

    assert run_query('workflow.start_fields', context, {}) == []
    widget_form = run_query('workflow.widget_form', context, {})
    assert widget_form['status'] == 'draft'
    assert widget_form['preview_data'] == '{}'
    assert widget_form['assets'] == ''
    widget = QrokflowWidget(key=f'q1_widget_{bill.id}', name='Q1 widget',
                            status='draft', assets=['/a.js', '/b.css'])
    db.session.add(widget)
    db.session.flush()
    widget_form = run_query('workflow.widget_form', context,
                            {'widget_id': widget.id})
    assert widget_form['widget_id'] == widget.id
    assert widget_form['assets'] == '/a.js\n/b.css'

    table = MetaTable.query.filter_by(is_active=True).first()
    rel_rows = run_query('core.relationships', context, {})
    assert isinstance(rel_rows, list)
    if table is not None:
        assert isinstance(run_query('core.relationships', context,
                                    {'table_id': table.id}), list)

    # --- Service-wrapped connectors keep their shape ----------------------
    with app.test_request_context('/q/home.dashboard'):
        dashboard = run_query('dashboard.summary', context, {})
        assert {'stats', 'recent_patients', 'recent_appointments',
                'queues'} <= set(dashboard)
        assert {'total_patients', 'revenue_this_month',
                'outstanding_amount'} <= set(dashboard['stats'])
        tiles = run_query('dashboard.queues', context, {})
        assert isinstance(tiles, list) and len(tiles) == 6
        assert all(item['url'].startswith('/') for item in tiles)

    thread = run_query('chat.thread', context, {'patient_id': patient.id})
    assert {'room_id', 'messages', 'members', 'patient_id'} <= set(thread)
    assert thread['patient_id'] == patient.id

    assert run_query('clinical.appointment_times', context, {}) == []
    systems = run_query('clinical.code_systems', context, {})
    assert isinstance(systems, list) and systems
    codes = run_query('clinical.codes', context,
                      {'system': 'icd10cm', 'q': 'fever', 'online': '0'})
    assert isinstance(codes, list)
    search = run_query('patient.search', context, {'q': patient.last_name})
    assert set(search) == {'rows', 'total', 'page', 'pages', 'search'}
    with app.test_request_context('/q/patient.workspace'):
        audit_rows = run_query('patient.audit', context,
                               {'patient_id': patient.id})
    assert isinstance(audit_rows, list)
    if audit_rows:
        assert {'when', 'kind', 'event', 'actor', 'url'} <= set(audit_rows[0])
    assert isinstance(run_query('staff.permissions', context, {}), list)
    quota = run_query('radiology.quota', context, {})
    assert quota == {'quota_per_day': 0, 'booked': 0, 'remaining': None}
    balance = run_query('financial.deposit_balance', context,
                        {'patient_id': patient.id})
    assert set(balance) == {'patient_id', 'balance'}
    assert isinstance(balance['balance'], float)
    kpis = run_query('reports.kpis', context, {'period': 'month'})
    assert {'period', 'previous', 'new_patients', 'bed_occupancy'} <= set(kpis)
    activity = run_query('reports.patient_activity', context,
                         {'report_type': 'registrations'})
    assert {'report_type', 'total_count', 'records'} <= set(activity)
    menu = run_query('system.menu_items', context, {})
    assert set(menu) == {'menu_items'} and isinstance(menu['menu_items'], list)
    assert run_query('workflow.definitions', context, {}) == []
    assert isinstance(run_query('workflow.instances', context, {}), list)

    # --- QF permission runs before the Python connector --------------------
    for name in ('reports.kpis', 'financial.patient_bills', 'clinical.codes',
                 'patient.merge_preview', 'staff.permissions',
                 'medication.administration_form'):
        assert _denied_query(name), f'{name} must deny an unprivileged actor'
    # Navigation is readable by every clinical role (all roles hold
    # view_dashboard); a fully unprivileged actor is still denied.
    assert _denied_query('system.menu_items')
    assert _denied_query('system.quick_actions_api')

    # A service spec is the QF contract: an unknown connector must fail loudly,
    # never silently fall back to an unrelated Python query.
    try:
        run_query_spec({'service': 'no.such.query'}, context, {})
    except QFLanguageError as error:
        assert 'service' in str(error).lower()
    else:
        raise AssertionError('an unknown query service must fail')

    db.session.rollback()

print('QF GLOBAL QUERY TESTS PASSED')
