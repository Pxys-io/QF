"""Metadata-driven global/full-text search and faceted search regressions.

Runs against an isolated SQLite database (``/tmp/qf-search-test.db``) and an
isolated QF pages directory (``/tmp/qf-search-pages``) so the real HMS pages
and commands can be exercised end to end through Qrokflow.

Covers:
* search declarations (fields/title/subtitle/deep link/permission/tenant_scope)
* automatic index sync on real QF page commands (patient.register is a
  service/steps path), declarative update, deactivate/soft-delete, direct ORM
  writes and deletes
* permission and tenant filtering fail closed with the real User model
  (department_id) and current-spec permission changes / renamed entities
* ranking/snippets, grouped results, deep links, entity facet counts
* global search page + header search UI + autocomplete API
* facets with search, filters, post_filters, distinct, context and pagination
  consistency on list/board/report views
* CLI reindex/status/health, rebuild and stale pruning, validation, safe query
  escaping and malformed/empty/error behaviour
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import yaml
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/qf-search-test.db')
PAGES = Path('/tmp/qf-search-pages')
BAD_DIR = Path('/tmp/qf-search-bad-pages')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
shutil.rmtree(PAGES, ignore_errors=True)
shutil.rmtree(BAD_DIR, ignore_errors=True)
shutil.copytree(ROOT / 'hms' / 'pages' / 'definitions', PAGES)
BAD_DIR.mkdir(parents=True, exist_ok=True)

FIXTURE = {
    'key': 'search.fixture',
    'version': 1,
    'status': 'published',
    'name': 'Search fixture',
    'description': 'Isolated global search and facet fixtures.',
    'search': {
        'model': 'Appointment',
        'entity': 'fixture.appt',
        'label': 'Fixture appointments',
        'title': {'expr': "join_parts(record.appointment_type, record.status)"},
        'subtitle': {'field': 'notes'},
        'fields': ['notes', 'appointment_type', 'status'],
        'page': 'clinical.appointments',
        'tab': 'edit',
        'params': {'appointment_id': 'id'},
        'permission': 'view_appointments',
        'tenant_scope': 'department_id',
    },
    'widgets': {
        'fixture_search_box': {
            'type': 'search',
            'title': 'Fixture search',
            'col': 12,
            'page': 'search.global',
            'param': 'q',
            'placeholder': 'Search fixture records',
            'label': 'Search fixture',
            'suggest_query': 'qf.search.suggest',
        },
    },
    'page': {
        'title': 'Search fixture',
        'header_widgets': ['fixture_search_box'],
        'tabs': [
            {'key': 'list', 'label': 'List', 'view': 'fixture.list',
             'permission': 'view_patients', 'default': True},
            {'key': 'viewfacets', 'label': 'View facets',
             'view': 'fixture.view_facets', 'permission': 'view_patients'},
            {'key': 'board', 'label': 'Board', 'view': 'fixture.board',
             'permission': 'view_appointments'},
            {'key': 'report', 'label': 'Report', 'view': 'fixture.report',
             'permission': 'view_patients'},
        ],
    },
    'views': {
        'fixture.list': {
            'type': 'list',
            'query': 'fixture.faceted',
            'search': {'param': 'q', 'label': 'Search patients'},
            'columns': [
                {'key': 'name', 'label': 'Patient'},
                {'key': 'gender', 'label': 'Gender'},
                {'key': 'phone', 'label': 'Phone'},
            ],
            'paginate': {'size': 2},
        },
        'fixture.board': {
            'type': 'board',
            'query': 'fixture.board',
        },
        'fixture.report': {
            'type': 'report',
            'query': 'fixture.faceted',
        },
        'fixture.view_facets': {
            'type': 'list',
            'query': 'fixture.view_faceted',
            'facets': [
                {'param': 'gender', 'field': 'gender', 'label': 'Gender',
                 'options': [{'value': 'F', 'label': 'Female'},
                             {'value': 'M', 'label': 'Male'}]},
            ],
        },
    },
    'queries': {
        'fixture.faceted': {
            'permission': 'view_patients',
            'model': 'Patient',
            'rows': {
                'id': 'id',
                'name': {'expr': "record.first_name + ' ' + record.last_name"},
                'gender': 'gender',
                'phone': 'phone',
                'is_active': 'is_active',
            },
            'filters': [
                {'param': 'gender', 'field': 'gender', 'op': 'eq',
                 'default': 'all', 'skip': ['all']},
            ],
            'search': ['first_name', 'last_name', 'phone'],
            'facets': [
                {'param': 'gender', 'field': 'gender', 'label': 'Gender',
                 'catalog': 'genders', 'use_code': True},
                {'param': 'active', 'field': 'is_active', 'label': 'Active',
                 'options': [{'value': True, 'label': 'Active'},
                             {'value': False, 'label': 'Inactive'}]},
            ],
            'post_filters': [
                {'param': 'only_phone', 'default': 'all', 'skip': ['all'],
                 'expr': "params.only_phone != '1' or bool(phone)"},
            ],
            'order': [{'field': 'id', 'dir': 'asc'}],
            'paginate': {'page_param': 'page', 'size': 2},
        },
        'fixture.view_faceted': {
            'permission': 'view_patients',
            'model': 'Patient',
            'rows': {
                'id': 'id',
                'name': {'expr': "record.first_name + ' ' + record.last_name"},
                'gender': 'gender',
            },
            'search': ['first_name', 'last_name'],
            'order': [{'field': 'id', 'dir': 'asc'}],
        },
        'fixture.board': {
            'permission': 'view_appointments',
            'board': {
                'model': 'Appointment',
                'group_by': 'status',
                'filters': [
                    {'param': 'status', 'field': 'status', 'op': 'eq',
                     'default': 'all', 'skip': ['all']},
                ],
                'facets': [
                    {'param': 'status', 'field': 'status', 'label': 'Status',
                     'catalog': 'appointment_statuses', 'use_code': True},
                ],
                'lanes': [
                    {'value': 'scheduled', 'label': 'Scheduled'},
                    {'value': 'confirmed', 'label': 'Confirmed'},
                ],
                'item': {
                    'title': {'expr': "join_parts(record.appointment_type, record.status)"},
                    'subtitle': 'notes',
                },
                'stats': {},
            },
        },
    },
}


def dump(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')


FIXTURE_PATH = PAGES / 'search_fixture.yaml'
dump(FIXTURE_PATH, FIXTURE)

ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_PAGES_DIR': str(PAGES),
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
for stray in ('QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_SEED_PROFILE'):
    ENV.pop(stray, None)
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

# App startup ensures the search FTS storage (normal auto-migrate path).
os.environ['QF_AUTO_MIGRATE'] = '1'
sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import Appointment, Patient, Role, User  # noqa: E402
from hms.services import qf_search  # noqa: E402
from hms.services.pages import PageError, load_page_file, sync_pages  # noqa: E402
from hms.services.qf_language import (  # noqa: E402
    QFLanguageError, run_query_spec, validate_facets,
)
from hms.services.qf_queries import run_query  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302


def get(path, test_client=None):
    response = (test_client or client).get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


def api(path, test_client=None):
    response = (test_client or client).get(path)
    assert response.status_code == 200, (path, response.status_code,
                                        response.get_data(as_text=True))
    return response.get_json()


def index_row_count(entity=None):
    with app.app_context():
        if entity:
            return db.session.execute(db.text(
                'SELECT COUNT(*) FROM qf_search_index WHERE entity = :entity'),
                {'entity': entity}).scalar()
        return db.session.execute(db.text(
            'SELECT COUNT(*) FROM qf_search_index')).scalar()


def make_patient(last_name, first_name='Search', gender='F', phone='555-0100',
                 is_active=True, number=None):
    with app.app_context():
        patient = Patient.query.filter_by(last_name=last_name).first()
        if patient is None:
            patient = Patient(
                patient_number=number or f'PT-{last_name[:12]}-{len(last_name)}',
                first_name=first_name, last_name=last_name,
                date_of_birth=date(1980, 1, 1), gender=gender,
                phone=phone, is_active=is_active)
            db.session.add(patient)
            db.session.commit()
        return patient.id


# ---------------------------------------------------------------------------
# 1. Real UI path: declare searchable -> command create indexes immediately
# ---------------------------------------------------------------------------
token = 'SearchworthyUiToken'
response = client.post('/q/patient.list/action/patient.create', data={
    'first_name': 'Search', 'last_name': token, 'date_of_birth': '1980-01-01',
    'gender': 'F', 'phone': '555-0199', 'department_id': '1',
}, follow_redirects=False)
assert response.status_code == 302, response.status_code
assert response.headers['Location'].startswith('/q/patient.workspace')
with app.app_context():
    patient = Patient.query.filter_by(last_name=token).one()
    patient_id = patient.id
    patient_number = patient.patient_number
assert index_row_count('patient.list') >= 1, \
    'service/steps patient.register must index without manual reindex'

payload = api(f'/q/api/query/qf.search?q={token}')
assert payload['total'] >= 1, payload
assert payload['mode'] == 'results' and payload['query'] == token
result = next(item for item in payload['results']
              if item['entity'] == 'patient.list'
              and item['id'] == patient_id)
assert result['title'] == f'Search {token}'
assert result['subtitle'] == patient_number
assert result['url'] == f'/q/patient.workspace?patient_id={patient_id}'
assert result['entity_label'] == 'Patients'
assert isinstance(result['rank'], (int, float))
assert token in result['snippet']
assert '<mark>' in str(result['snippet_html'])
assert payload['groups'] and payload['groups'][0]['items']
entity_facet = payload['facets'][0]
patient_option = next(option for option in entity_facet['options']
                      if option['value'] == 'patient.list')
assert patient_option['count'] >= 1 and patient_option['label'] == 'Patients'
print('OK real patient.register command indexes and ranks with deep link')

# ---------------------------------------------------------------------------
# 2. Global search page, header search, autocomplete, safe inputs/errors
# ---------------------------------------------------------------------------
body = get(f'/q/search.global?q={token}')
assert f'Search {token}' in body
assert f'/q/patient.workspace?patient_id={patient_id}' in body
assert 'Patients' in body and 'qf-search-page-input' in body
assert '<mark>' in body
empty_body = get('/q/search.global')
assert 'Enter a search term' in empty_body
no_match = get('/q/search.global?q=NoSuchSearchTermXYZ9981')
assert 'No results found' in no_match
# Malformed pagination and hostile FTS syntax never 500 or leak details.
assert get(f'/q/search.global?q={token}&page=abc')
assert get(f'/q/search.global?q={token}&entity=patient.list&entity=bad')
hostile = api('/q/api/query/qf.search?q=%22OR%28%2A%3A%20NEAR%2F2')
assert hostile['total'] == 0 and hostile['results'] == []
long_body = api('/q/api/query/qf.search?q=' + ('x' * 500))
assert long_body['query'] and len(long_body['query']) <= 200
assert api('/q/api/query/qf.search?q=')['total'] == 0
suggestions = api(f'/q/api/query/qf.search.suggest?q={token[:8]}')
suggest = next((item for item in suggestions['suggestions']
                if item['entity'] == 'patient.list'
                and item['id'] == patient_id), None)
assert suggest is not None, suggestions
assert suggest['url'] == f'/q/patient.workspace?patient_id={patient_id}'
assert api('/q/api/query/qf.search.suggest?q=')['suggestions'] == []
response = client.get('/q/api/query/qf.search?q=x&mode=bogus')
assert response.status_code == 404
error_payload = response.get_json()
assert error_payload.get('error') and 'Traceback' not in str(error_payload)
assert 'Internal' not in str(error_payload)
# Page query error degrades to a friendly state rather than a 500.
assert 'temporarily unavailable' in get('/q/search.global?q=x&mode=bogus')
dashboard = get('/')
assert 'qf-header-search' in dashboard
assert '/q/search.global' in dashboard
assert 'data-qf-search-input' in dashboard
assert '/q/api/query/qf.search.suggest' in dashboard
# Search widget fixture renders a working GET form and suggestion hook.
fixture_body = get('/q/search.fixture')
assert 'qf-search-widget' in fixture_body
assert '/q/search.global' in fixture_body and 'Search fixture records' in fixture_body
assert 'data-qf-suggest-url' in fixture_body
print('OK global search page, header/widget UI and autocomplete API')

# ---------------------------------------------------------------------------
# 3. Update / soft-delete / restore / delete / direct ORM hooks
# ---------------------------------------------------------------------------
updated_token = 'UpdatedSearchworthyToken'
response = client.post('/q/patient.list/action/patient.update', data={
    'patient_id': patient_id, 'first_name': 'Search',
    'last_name': updated_token, 'date_of_birth': '1980-01-01',
    'gender': 'F', 'phone': '555-0199',
}, follow_redirects=False)
assert response.status_code == 302
assert api(f'/q/api/query/qf.search?q={updated_token}')['total'] >= 1
assert api(f'/q/api/query/qf.search?q={token}')['total'] == 0, \
    'old name must be removed after update'

response = client.post('/q/patient.list/action/patient.deactivate', data={
    'patient_id': patient_id,
}, follow_redirects=False)
assert response.status_code == 302
assert api(f'/q/api/query/qf.search?q={updated_token}')['total'] == 0, \
    'soft-deactivated patient must not remain searchable'
with app.app_context():
    patient = db.session.get(Patient, patient_id)
    assert patient.is_active is False
    # Direct ORM write/restore is indexed by the flush hook as well.
    patient.is_active = True
    db.session.commit()
assert api(f'/q/api/query/qf.search?q={updated_token}')['total'] >= 1
delete_token = 'DeleteHookToken'
with app.app_context():
    doomed = Patient(
        patient_number='PT-DELETE-HOOK', first_name='Delete',
        last_name=delete_token, date_of_birth=date(1980, 1, 1),
        gender='F', phone='555-0198', is_active=True)
    db.session.add(doomed)
    db.session.commit()
    doomed_id = doomed.id
assert api(f'/q/api/query/qf.search?q={delete_token}')['total'] >= 1
with app.app_context():
    doomed = db.session.get(Patient, doomed_id)
    db.session.delete(doomed)
    db.session.commit()
assert api(f'/q/api/query/qf.search?q={delete_token}')['total'] == 0, \
    'deleted records must be removed from the index'
assert index_row_count('patient.list') >= 1

direct_token = 'DirectOrmSeedToken'
make_patient(direct_token, first_name='Direct', phone='555-0111')
assert api(f'/q/api/query/qf.search?q={direct_token}')['total'] >= 1, \
    'direct ORM/seeder writes must be indexed automatically'
# User-supplied record text is escaped in snippets/titles, never rendered raw.
xss_token = 'XssSearchToken'
make_patient(xss_token, first_name='<script>alert(1)</script>',
             phone='555-0112')
xss_body = get(f'/q/search.global?q={xss_token}')
assert '<script>alert(1)</script>' not in xss_body
assert '&lt;script&gt;alert(1)&lt;/script&gt;' in xss_body
print('OK index sync on update, soft-delete, restore, delete and direct ORM writes')

# ---------------------------------------------------------------------------
# 4. Permission + tenant filtering (fail closed, current definitions)
# ---------------------------------------------------------------------------
with app.app_context():
    clinic_ids = [row[0] for row in db.session.execute(db.text(
        'SELECT id FROM clinics ORDER BY id')).all()]
    assert len(clinic_ids) >= 2, 'seed clinics missing'
    dept_a, dept_b = clinic_ids[0], clinic_ids[1]
    patient = Patient.query.filter_by(last_name=direct_token).one()
    appt_token = 'TenantAppointmentToken'
    appointment = Appointment(
        patient_id=patient.id, appointment_date=datetime.now(),
        department_id=dept_a, status='scheduled',
        appointment_type='consultation', notes=appt_token)
    db.session.add(appointment)
    db.session.commit()
    appointment_id = appointment.id
    doctor_role = Role.query.filter_by(name='Doctor').one()
    admin = User.query.filter_by(username='admin').one()
    admin_id = admin.id
    doctor_a = User(username='searchdoc_a', email='searchdoc_a@example.com',
                    password_hash=generate_password_hash('doc123'),
                    first_name='Search', last_name='DocA',
                    role_id=doctor_role.id, active=True, department_id=dept_a)
    doctor_b = User(username='searchdoc_b', email='searchdoc_b@example.com',
                    password_hash=generate_password_hash('doc123'),
                    first_name='Search', last_name='DocB',
                    role_id=doctor_role.id, active=True, department_id=dept_b)
    no_role = Role(name='SearchNoRole', permissions={'view_dashboard': True},
                   table_permissions={}, module_permissions={},
                   is_system_role=False, is_db_admin=False)
    blocked_role = Role(name='SearchBlocked', permissions={},
                        table_permissions={}, module_permissions={},
                        is_system_role=False, is_db_admin=False)
    db.session.add_all([doctor_a, doctor_b, no_role, blocked_role])
    db.session.flush()
    denied_user = User(
        username='searchdenied', email='searchdenied@example.com',
        password_hash=generate_password_hash('denied123'),
        first_name='No', last_name='Search', role_id=no_role.id,
        active=True, department_id=dept_a)
    blocked_user = User(
        username='searchblocked', email='searchblocked@example.com',
        password_hash=generate_password_hash('blocked123'),
        first_name='Blocked', last_name='Search', role_id=blocked_role.id,
        active=True, department_id=dept_a)
    db.session.add_all([denied_user, blocked_user])
    db.session.commit()
    admin = db.session.get(User, admin_id)
    assert admin.department_id is None
    admin_actor = admin
    doctor_a_actor = db.session.get(User, doctor_a.id)
    doctor_b_actor = db.session.get(User, doctor_b.id)
    denied_actor = db.session.get(User, denied_user.id)
    blocked_actor = db.session.get(User, blocked_user.id)
    ctx_admin = {'actor': admin_actor, 'session': {}}
    ctx_a = {'actor': doctor_a_actor, 'session': {}}
    ctx_b = {'actor': doctor_b_actor, 'session': {}}
    ctx_denied = {'actor': denied_actor, 'session': {}}

    # Admin without a department must fail closed on tenant-scoped entities.
    assert run_query('qf.search', ctx_admin, {'q': appt_token})['total'] == 0
    found_a = run_query('qf.search', ctx_a, {'q': appt_token})
    assert found_a['total'] == 2, found_a
    assert {item['entity'] for item in found_a['results']} == {
        'clinical.appointments', 'fixture.appt'}
    result = next(item for item in found_a['results']
                  if item['entity'] == 'clinical.appointments')
    assert result['url'] == (
        f'/q/clinical.appointments/edit?appointment_id={appointment_id}')
    assert run_query('qf.search', ctx_b, {'q': appt_token})['total'] == 0
    # A role with dashboard access but no entity permissions sees nothing
    # (per-entity fail closed); a role without dashboard access is denied.
    assert run_query('qf.search', ctx_denied, {'q': direct_token})['total'] == 0
    assert run_query('qf.search', ctx_denied, {'q': appt_token})['total'] == 0
    assert run_query('qf.search', {'actor': None, 'session': {}},
                     {'q': direct_token})['total'] == 0
    try:
        run_query('qf.search', {'actor': blocked_actor, 'session': {}},
                  {'q': direct_token})
    except Exception as error:
        assert 'permission' in str(error).lower(), error
    else:
        raise AssertionError('qf.search must enforce view_dashboard')
print('OK permission and tenant filtering fail closed with real User/clinic data')

# Tightened permission / renamed entity in the *current* definition file takes
# effect immediately without reindexing the stored rows.
fixture_text = FIXTURE_PATH.read_text(encoding='utf-8')
temporarily_changed = FIXTURE.copy()
temporarily_changed['search'] = dict(FIXTURE['search'])
temporarily_changed['search']['permission'] = 'capability_nobody_holds_xyz'
dump(FIXTURE_PATH, temporarily_changed)
qf_search.clear_definition_cache()
with app.app_context():
    context_a = {'actor': db.session.get(User, doctor_a.id), 'session': {}}
    tightened = run_query('qf.search', context_a,
                          {'q': appt_token, 'entity': 'fixture.appt'})
    assert tightened['total'] == 0, \
        'stored index rows must not win over a tightened current permission'
renamed = FIXTURE.copy()
renamed['search'] = dict(FIXTURE['search'])
renamed['search']['entity'] = 'fixture.appt.renamed'
dump(FIXTURE_PATH, renamed)
qf_search.clear_definition_cache()
with app.app_context():
    context_a = {'actor': db.session.get(User, doctor_a.id), 'session': {}}
    assert run_query('qf.search', context_a,
                     {'q': appt_token, 'entity': 'fixture.appt'})['total'] == 0
    assert run_query('qf.search', context_a,
                     {'q': appt_token, 'entity': 'fixture.appt.renamed'})['total'] == 0, \
        'old rows must not appear under a renamed entity until reindexed'
# Restore the fixture and rebuild; the renamed entity replaces stale rows.
FIXTURE_PATH.write_text(fixture_text, encoding='utf-8')
qf_search.clear_definition_cache()
print('OK permission tightening and renamed/removed entities are not leaked')

# ---------------------------------------------------------------------------
# 5. Facets on production list queries and semantic consistency
# ---------------------------------------------------------------------------
facet_token = 'FacetSemanticToken'
with app.app_context():
    for index, (first, gender, phone) in enumerate([
            ('FacetOne', 'F', '555-0201'),
            ('FacetTwo', 'F', ''),
            ('FacetThree', 'M', '555-0203')]):
        db.session.add(Patient(
            patient_number=f'PT-FACET-{index}',
            first_name=first, last_name=facet_token,
            date_of_birth=date(1980 + index, 1, 1), gender=gender,
            phone=phone or None, is_active=True))
    db.session.add(Patient(
        patient_number='PT-FACET-OTHER', first_name='Other',
        last_name='DifferentFacetToken', date_of_birth=date(1985, 1, 1),
        gender='F', phone='555-0299', is_active=True))
    db.session.add(Patient(
        patient_number='PT-FACET-INACTIVE', first_name='Inactive',
        last_name='InactiveStatusToken', date_of_birth=date(1986, 1, 1),
        gender='F', phone='555-0298', is_active=False))
    db.session.commit()
    admin_actor = User.query.filter_by(username='admin').one()
    ctx = {'actor': admin_actor, 'session': {}}

    production = run_query('patient.census', ctx, {'q': facet_token})
    assert production['total'] == 3
    assert production['facets'] and production['facets'][0]['total'] == 3
    gender_facet = next(f for f in production['facets'] if f['param'] == 'gender')
    counts = {option['value']: option['count']
              for option in gender_facet['options']}
    assert counts['F'] == 2 and counts['M'] == 1 and counts['O'] == 0
    assert sum(counts.values()) == production['total']
    care_facet = next(f for f in production['facets'] if f['param'] == 'care')
    care_counts = {option['value']: option['count']
                   for option in care_facet['options']}
    assert care_counts['registered'] == 3, care_facet
    assert sum(care_counts.values()) == 3
    filtered_prod = run_query('patient.census', ctx,
                              {'q': facet_token, 'gender': 'F'})
    assert filtered_prod['total'] == 2
    gender_facet = next(f for f in filtered_prod['facets']
                        if f['param'] == 'gender')
    assert {o['value']: o['count'] for o in gender_facet['options']}['F'] == 2

    # Search term + post_filter + facet counts stay consistent.
    spec = {
        'permission': 'view_patients',
        'model': 'Patient',
        'rows': {'id': 'id', 'name': {'expr': "record.first_name + ' ' + record.last_name"},
                 'gender': 'gender', 'phone': 'phone'},
        'search': ['first_name', 'last_name', 'phone'],
        'facets': [{'param': 'gender', 'field': 'gender', 'label': 'Gender',
                    'options': [{'value': 'F', 'label': 'Female'},
                                {'value': 'M', 'label': 'Male'}]},
                   {'param': 'active', 'field': 'is_active', 'label': 'Active',
                    'options': [{'value': True, 'label': 'Active'},
                                {'value': False, 'label': 'Inactive'}]}],
        'post_filters': [
            {'param': 'only_phone', 'default': 'all', 'skip': ['all'],
             'expr': "params.only_phone != '1' or bool(phone)"}],
        'paginate': {'size': 2},
    }
    full = run_query_spec(spec, ctx, {'q': facet_token})
    assert full['total'] == 3 and len(full['rows']) == 2
    assert full['facets'][0]['total'] == 3
    counts = {o['value']: o['count'] for o in full['facets'][0]['options']}
    assert counts == {'F': 2, 'M': 1}, counts
    assert sum(counts.values()) == full['total']
    page2 = run_query_spec(spec, ctx, {'q': facet_token, 'page': 2})
    assert len(page2['rows']) == 1 and page2['total'] == 3
    assert page2['facets'][0]['total'] == 3
    post = run_query_spec(spec, ctx, {'q': facet_token, 'only_phone': '1'})
    assert post['total'] == 2, post
    counts = {o['value']: o['count'] for o in post['facets'][0]['options']}
    assert counts == {'F': 1, 'M': 1}, counts
    assert sum(counts.values()) == post['total']

    # Distinct counts use deduped records.
    distinct_spec = {
        'permission': 'view_patients',
        'model': 'Patient',
        'rows': {'id': 'id', 'gender': 'gender'},
        'search': ['last_name'],
        'distinct': 'gender',
        'facets': [{'param': 'gender', 'field': 'gender', 'label': 'Gender'}],
    }
    distinct = run_query_spec(distinct_spec, ctx, {'q': facet_token})
    assert distinct['total'] == 2, distinct
    assert distinct['facets'][0]['total'] == 2
    counts = {o['value']: o['count'] for o in distinct['facets'][0]['options']}
    assert counts == {'F': 1, 'M': 1}, counts

    # Context-scoped filters are reflected in facet counts.
    context_spec = {
        'permission': 'view_patients',
        'model': 'Patient',
        'rows': {'id': 'id', 'gender': 'gender'},
        'filters': [{'context': 'ctx_gender', 'field': 'gender', 'op': 'eq'}],
        'search': ['last_name'],
        'facets': [{'param': 'gender', 'field': 'gender', 'label': 'Gender'}],
    }
    ctx_context = {'actor': admin_actor, 'session': {'ctx_gender': 'F'}}
    context_result = run_query_spec(context_spec, ctx_context,
                                    {'q': facet_token})
    assert context_result['total'] == 2, context_result
    counts = {o['value']: o['count']
              for o in context_result['facets'][0]['options']}
    assert counts == {'F': 2}, counts
    assert sum(counts.values()) == context_result['total']
    avoid = run_query_spec(context_spec, {'actor': admin_actor,
                                         'session': {'ctx_gender': 'M'}},
                           {'q': facet_token})
    assert avoid['total'] == 1
    assert {o['value']: o['count']
            for o in avoid['facets'][0]['options']} == {'M': 1}

    # Auto-filtering by facet param (no explicit SQL filter declared).
    auto = run_query_spec(spec, ctx, {'q': facet_token, 'gender': 'M'})
    assert auto['total'] == 1 and auto['rows'][0]['gender'] == 'M'
    assert {o['value']: o['count']
            for o in auto['facets'][0]['options']} == {'F': 0, 'M': 1}

    # Boolean facet options render SQL-safe values and filter correctly.
    bool_spec = {
        'permission': 'view_patients',
        'model': 'Patient',
        'rows': {'id': 'id', 'name': {'expr': "record.first_name + ' ' + record.last_name"},
                 'is_active': 'is_active'},
        'facets': [{'param': 'active', 'field': 'is_active', 'label': 'Active',
                    'options': [{'value': True, 'label': 'Active'},
                                {'value': False, 'label': 'Inactive'}]}],
    }
    bool_all = run_query_spec(bool_spec, ctx, {})
    active_option = next(o for o in bool_all['facets'][0]['options']
                         if o['label'] == 'Active')
    inactive_option = next(o for o in bool_all['facets'][0]['options']
                           if o['label'] == 'Inactive')
    assert active_option['value'] == 'true', active_option
    assert inactive_option['value'] == 'false', inactive_option
    bool_false = run_query_spec(bool_spec, ctx, {'active': 'false'})
    assert bool_false['total'] >= 1
    assert all(row['is_active'] is False or row['is_active'] == 0
               for row in bool_false['rows']), bool_false['rows']
    bool_true = run_query_spec(bool_spec, ctx, {'active': 'true'})
    assert bool_true['total'] >= 1
    assert all(row['is_active'] for row in bool_true['rows'])
    assert active_option['count'] == bool_true['total']
    assert inactive_option['count'] == bool_false['total']
    assert bool_true['total'] + bool_false['total'] == bool_all['total']

    # Board + report facets through metadata.
    appointment = Appointment.query.filter_by(notes=appt_token).one()
    db.session.add(Appointment(
        patient_id=appointment.patient_id, appointment_date=datetime.now(),
        department_id=appointment.department_id, status='confirmed',
        appointment_type='follow_up', notes=appt_token + '2'))
    db.session.commit()
print('OK facets respect search, post_filters, distinct, context and filters')

body = get(f'/q/patient.list?q={facet_token}')
assert 'qf-facets' in body and 'Sex' in body and 'Female (2)' in body
assert 'FacetOne' in body and 'FacetThree' in body
body = get(f'/q/patient.list?q={facet_token}&gender=F')
assert 'FacetOne' in body and 'FacetThree' not in body
assert get(f'/q/patient.list?q={facet_token}&page=abc')
fixture_list = get(f'/q/search.fixture/list?q={facet_token}')
assert 'qf-facets' in fixture_list and 'qf-facet-gender' in fixture_list
fixture_board = get('/q/search.fixture/board')
assert 'qf-facets' in fixture_board and 'Scheduled (1)' in fixture_board
assert 'Confirmed (1)' in fixture_board
fixture_board_filtered = get('/q/search.fixture/board?status=scheduled')
assert 'Scheduled (1)' in fixture_board_filtered
assert 'Confirmed (0)' in fixture_board_filtered
fixture_report = get(f'/q/search.fixture/report?q={facet_token}')
assert 'qf-facets' in fixture_report
view_facets = get(f'/q/search.fixture/viewfacets?q={facet_token}')
assert 'qf-facets' in view_facets and 'Female (2)' in view_facets
view_facets_filtered = get(
    f'/q/search.fixture/viewfacets?q={facet_token}&gender=M')
assert 'FacetThree' in view_facets_filtered
assert 'FacetOne' not in view_facets_filtered
with app.app_context():
    board_data = run_query('fixture.board', {
        'actor': User.query.filter_by(username='admin').one(), 'session': {}}, {})
    assert board_data['facets'][0]['total'] == 2
    assert board_data['lanes']
print('OK facets render in production list and fixture list/board/report views')

# ---------------------------------------------------------------------------
# 6. CLI reindex / status / health and stale pruning
# ---------------------------------------------------------------------------
with app.app_context():
    db.session.execute(db.text(
        "INSERT INTO qf_search_index (entity, model, record_id, title, body, url) "
        "VALUES ('removed.entity', 'Patient', 99999, 'Stale row', '', '')"))
    db.session.commit()
assert index_row_count('removed.entity') == 1
env = {**ENV, 'QF_AUTO_MIGRATE': '0'}
reindex = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'search-reindex'],
    cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
assert reindex.returncode == 0, (reindex.stdout, reindex.stderr)
assert 'patient.list' in reindex.stdout and 'clinical.appointments' in reindex.stdout
assert 'pruned stale entities:' in reindex.stdout
assert 'removed.entity' in reindex.stdout.split('pruned stale entities:')[-1]
assert index_row_count('removed.entity') == 0
assert index_row_count('patient.list') >= 3
status_run = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'search-status'],
    cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
assert status_run.returncode == 0, (status_run.stdout, status_run.stderr)
assert 'sqlite-fts5' in status_run.stdout and 'patient.list' in status_run.stdout
health_run = subprocess.run(
    [sys.executable, str(ROOT / 'manage.py'), 'search-health'],
    cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
assert health_run.returncode == 0, (health_run.stdout, health_run.stderr)
assert 'status:   ok' in health_run.stdout
assert 'fts: True' in health_run.stdout
# Reindexed data is still discoverable after rebuild.
assert api(f'/q/api/query/qf.search?q={direct_token}')['total'] >= 1
assert api(f'/q/api/query/qf.search?q={facet_token}')['total'] >= 3
# Portable LIKE adapter and the SQLite FTS fallback both return the same data.
with app.app_context():
    admin_actor = User.query.filter_by(username='admin').one()
    allowed_defs = qf_search._allowed_definitions(
        {'actor': admin_actor, 'session': {}})
    condition_sql, condition_params = qf_search._condition_sql(
        allowed_defs, admin_actor)
    with db.engine.connect() as connection:
        like_rows, like_total = qf_search.SearchAdapter().search(
            connection, facet_token, condition_sql, condition_params, 10, 0)
        assert like_total >= 3 and like_rows, (like_total, like_rows)
        like_counts = qf_search.SearchAdapter().count_by_entity(
            connection, facet_token, condition_sql, condition_params)
        assert like_counts.get('patient.list', 0) >= 3, like_counts
        fallback_adapter = qf_search.SQLiteFTS5Adapter()
        fallback_adapter.ensure = lambda connection: False
        fb_rows, fb_total = fallback_adapter.search(
            connection, facet_token, condition_sql, condition_params, 10, 0)
        assert fb_total >= 3 and fb_rows, (fb_total, fb_rows)
        fb_counts = fallback_adapter.count_by_entity(
            connection, facet_token, condition_sql, condition_params)
        assert fb_counts.get('patient.list', 0) >= 3, fb_counts
    # Empty index is backfilled from existing source rows on startup/upgrade.
    db.session.execute(db.text('DELETE FROM qf_search_index'))
    db.session.commit()
    backfill = qf_search.backfill_if_needed(db.engine)
    assert backfill['reindexed'] is True and backfill['total'] >= 3, backfill
assert api(f'/q/api/query/qf.search?q={facet_token}')['total'] >= 3
print('OK CLI search-reindex/search-status/search-health and stale pruning')
print('OK LIKE adapter, SQLite FTS fallback and backfill')

# ---------------------------------------------------------------------------
# 7. Validation rejects fail-open / malformed declarations
# ---------------------------------------------------------------------------
missing_permission = {'key': 'bad.no_permission', 'version': 1,
                      'name': 'Bad', 'page': {'title': 'Bad', 'tabs': []},
                      'views': {}, 'search': {'model': 'Patient',
                                              'fields': ['first_name'],
                                              'page': 'patient.list'}}
errors = qf_search.validate_search_document(missing_permission, 'bad.no_permission')
assert any('permission' in str(error) for error in errors), errors

bad_tenant = {'key': 'bad.tenant', 'version': 1, 'name': 'Bad',
              'page': {'title': 'Bad', 'tabs': []}, 'views': {},
              'search': {'model': 'Patient', 'fields': ['first_name'],
                         'page': 'patient.list', 'permission': 'view_patients',
                         'tenant_scope': 'facility_id'}}
errors = qf_search.validate_search_document(bad_tenant, 'bad.tenant')
assert any('tenant_scope' in str(error) for error in errors), errors

bad_field = {'key': 'bad.field', 'version': 1, 'name': 'Bad',
             'page': {'title': 'Bad', 'tabs': []}, 'views': {},
             'search': {'model': 'Patient', 'fields': ['not_a_field'],
                        'page': 'patient.list', 'permission': 'view_patients'}}
assert qf_search.validate_search_document(bad_field, 'bad.field')
for malformed_permission in ([''], ['  '], {'foo': False}, {'any': []}):
    doc = dict(missing_permission)
    doc['search'] = {'model': 'Patient', 'fields': ['first_name'],
                     'page': 'patient.list',
                     'permission': malformed_permission}
    assert qf_search.validate_search_document(
        doc, 'bad.permission'), malformed_permission

dump(BAD_DIR / 'bad_search.yaml', {
    'key': 'bad.page', 'version': 1, 'status': 'published', 'name': 'Bad',
    'page': {'title': 'Bad', 'tabs': [
        {'key': 'main', 'label': 'Main', 'view': 'bad.main'}]},
    'views': {'bad.main': {'type': 'list', 'query': 'patient.census'}},
    'search': {'model': 'Patient', 'fields': ['first_name'],
               'page': 'patient.list'},
})
try:
    load_page_file(str(BAD_DIR / 'bad_search.yaml'))
except PageError as exc:
    assert 'permission' in str(exc)
else:
    raise AssertionError('load_page_file accepted search metadata without permission')

assert validate_facets([{'label': 'Broken'}])
assert validate_facets({'gender': {'field': 'gender', 'options': 'not-a-list'}})
assert validate_facets([{'param': 'gender', 'field': 'gender', 'label': 'Gender'}]) == []
with app.app_context():
    try:
        run_query_spec({'model': 'Patient',
                        'facets': [{'label': 'Broken'}]},
                       {'actor': None, 'session': {}}, {})
    except QFLanguageError:
        pass
    else:
        raise AssertionError('invalid facet metadata must fail closed')
print('OK validation rejects missing permission, bad tenant scope, fields and facets')

print('QF SEARCH TESTS PASSED')
