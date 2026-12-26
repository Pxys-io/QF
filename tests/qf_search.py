"""Global search / FTS index regressions.

Covers:
- search index definition loaded from page metadata
- index sync after declarative command create/update/delete
- rebuild via service
- permission/tenant filtering
- ranking/snippets
- facets counts/filtering in declarative query specs
- empty/error behavior

Run with:
  DATABASE_URL=sqlite:////tmp/qf-search.db .venv/bin/python manage.py reset-db
  DATABASE_URL=sqlite:////tmp/qf-search.db .venv/bin/python tests/qf_search.py
"""
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import User
from hms.services.pages import register_page_runtime
from hms.services.qf_language import run_command_spec
from hms.services.qf_search import (
    SEARCH_SPECS,
    ensure_search_tables,
    health,
    rebuild,
    search,
    status,
    suggest,
)

app.config['WTF_CSRF_ENABLED'] = False


class _DeniedRole:
    is_db_admin = False
    permissions = {}
    table_permissions = {}
    module_permissions = {}


class _DeniedActor:
    role = _DeniedRole()
    id = None
    tenant_id = None
    facility_id = None


class _TenantActor:
    def __init__(self, base, tenant_id):
        self.id = getattr(base, 'id', None)
        self.role = base.role
        self.tenant_id = tenant_id
        self.facility_id = tenant_id


def _actor():
    return User.query.filter(User.username == 'admin').first() or User.query.first()


CREATE_SPEC = {
    'operation': 'create',
    'model': 'Patient',
    'permission': 'create_patient',
    'required': ['first_name', 'last_name', 'date_of_birth'],
    'defaults': {
        'is_active': {'value': True},
    },
    'fields': {
        'first_name': 'first_name',
        'last_name': 'last_name',
        'date_of_birth': 'date_of_birth',
        'gender': 'gender',
        'phone': 'phone',
        'email': 'email',
        'patient_number': 'patient_number',
        'registration_date': 'registration_date',
        'is_active': 'is_active',
    },
    'result': {'id': 'id', 'patient_number': 'patient_number'},
}

UPDATE_SPEC = {
    'operation': 'update',
    'model': 'Patient',
    'permission': 'edit_patient',
    'lookup': {'param': 'id'},
    'fields': {
        'phone': 'phone',
        'email': 'email',
    },
    'result': {'id': 'id'},
}

DELETE_SPEC = {
    'operation': 'delete',
    'model': 'Patient',
    'permission': 'edit_patient',
    'db_guard': False,  # patients CRUD disallows delete; test exercises command delete sync path
    'lookup': {'param': 'id'},
}


with app.app_context():
    register_page_runtime()
    ensure_search_tables()

    # Metadata-driven definition loaded.
    assert 'patient.list' in SEARCH_SPECS, sorted(SEARCH_SPECS.keys())
    spec = SEARCH_SPECS['patient.list']
    assert spec['model'] == 'Patient'
    assert 'first_name' in spec['fields']
    assert spec['permission'] == 'view_patients'
    assert spec['url']['page'] == 'patient.workspace'

    actor = _actor()
    assert actor is not None
    context = {'actor': actor, 'session': {}}

    stamp = datetime.now().strftime('%H%M%S%f')
    number = f'SRCH{stamp[-8:]}'
    unique_name = f'Zebraphone{stamp[-6:]}'

    # Create via declarative command -> indexed automatically.
    created = run_command_spec(CREATE_SPEC, context, {
        'first_name': unique_name,
        'last_name': 'Searchcase',
        'date_of_birth': date(1991, 2, 3),
        'gender': 'F',
        'phone': '5550009999',
        'email': f'{unique_name.lower()}@example.test',
        'patient_number': number,
        'registration_date': datetime.now(),
        'is_active': True,
    })
    db.session.commit()
    pid = created['id']
    assert pid

    res = search(unique_name, actor, limit=10)
    assert res['total'] >= 1
    assert any(r['record_id'] == str(pid) for r in res['results'])
    hit = [r for r in res['results'] if r['record_id'] == str(pid)][0]
    assert hit['entity']
    assert hit['url'] and 'patient.workspace' in hit['url']
    assert str(pid) in hit['url']
    assert hit['title']
    # snippet/title should reflect indexed content
    blob = ' '.join([hit.get('title',''), hit.get('subtitle',''), hit.get('snippet','')]).lower()
    assert unique_name.lower() in blob or number.lower() in blob

    # Permission filtering (fail-closed).
    denied = search(unique_name, _DeniedActor(), limit=10)
    assert not any(r['record_id'] == str(pid) for r in denied['results'])

    # Update via declarative command -> index updates.
    run_command_spec(UPDATE_SPEC, context, {'id': pid, 'phone': '5551112222', 'email': f'{unique_name.lower()}@example.test'})
    db.session.commit()
    res2 = search('5551112222', actor, limit=10)
    assert any(r['record_id'] == str(pid) for r in res2['results'])

    # Suggestions / autocomplete.
    suggestions = suggest(unique_name[:6], actor, limit=5)
    assert isinstance(suggestions, list)
    assert any(s.get('url') for s in suggestions)

    # Empty / error behavior.
    empty = search('', actor)
    assert empty['results'] == []
    assert empty['total'] == 0
    nonsense = search('no-such-term-zzzzqqq', actor)
    assert isinstance(nonsense['results'], list)

    # Rebuild.
    info_before = status()
    assert info_before['indexed_total'] >= 1
    rebuilt = rebuild()
    assert rebuilt['indexed'] >= 1
    assert rebuilt['specs'] >= 1
    info_after = status()
    assert info_after['indexed_total'] >= 1
    h = health()
    assert h['ok'] is True
    assert h['backend'] in ('sqlite-fts5', 'sql-like')

    # Delete via declarative command -> stale entry removed.
    run_command_spec(DELETE_SPEC, context, {'id': pid})
    db.session.commit()
    after_delete = search(unique_name, actor, limit=10)
    assert not any(r['record_id'] == str(pid) for r in after_delete['results'])

    # Facets counts/filtering in declarative query specs.
    from hms.services.qf_language import run_query_spec
    # create two tiny records via direct ORM for deterministic facet counts
    from hms.services.qf_models import get_model
    Patient = get_model('Patient')
    base = dict(date_of_birth=date(1990,1,1), registration_date=datetime.now(), is_active=True)
    p1 = Patient(patient_number=f'FC{stamp[-6:]}A', first_name='Facet', last_name='Alpha', gender='M', phone='1', **base)
    p2 = Patient(patient_number=f'FC{stamp[-6:]}B', first_name='Facet', last_name='Beta', gender='F', phone='2', **base)
    p3 = Patient(patient_number=f'FC{stamp[-6:]}C', first_name='Facet', last_name='Gamma', gender='F', phone='3', **base)
    db.session.add_all([p1, p2, p3])
    db.session.commit()

    facet_spec = {
        'key': 'test.facets.patients',
        'model': 'Patient',
        'filters': [
            {'field': 'last_name', 'op': 'like', 'param': 'ln'},
            {'field': 'gender', 'op': 'eq', 'param': 'gender', 'skip': ['all', '']},
        ],
        'facets': [
            {'field': 'gender', 'label': 'Gender', 'param': 'gender'},
        ],
        'order': [{'field': 'id', 'dir': 'asc'}],
        'rows': {'id': 'id', 'last_name': 'last_name', 'gender': 'gender'},
        'paginate': False,
    }
    rows = run_query_spec(facet_spec, context, {'ln': ''})
    # rows_only? no, paginate False returns rows unless facets added => dict
    # our implementation returns dict when facets present
    assert isinstance(rows, dict)
    facet_rows = rows.get('facets') or []
    assert facet_rows and facet_rows[0]['field'] == 'gender'
    counts = {r['value']: r['count'] for r in facet_rows[0]['rows']}
    # at least our 3 records exist (others may too)
    assert counts.get('F', 0) >= 2
    assert counts.get('M', 0) >= 1

    # facet filter narrows results
    filtered = run_query_spec(facet_spec, context, {'ln': '', 'gender': 'M'})
    assert isinstance(filtered, dict)
    assert all(r['gender'] == 'M' for r in filtered['rows'])
    # facet counts for gender should still show both (exclude own param)
    counts2 = {r['value']: r['count'] for r in filtered['facets'][0]['rows']}
    assert counts2.get('F', 0) >= 2
    assert counts2.get('M', 0) >= 1

    # Tenant filtering: index a synthetic row with tenant scope and verify isolation.
    from hms.services.qf_search import _upsert_row, delete_index_entry, _ensure_ready
    _ensure_ready()
    _upsert_row({
        'index_key': 'tenant.test',
        'model_name': 'Patient',
        'record_id': 'tenant-1',
        'tenant_scope': 'TENANT_A',
        'entity': 'TenantThing',
        'title': f'TenantOnly {unique_name}',
        'subtitle': 'A',
        'body': f'tenantonly {unique_name}',
        'url_page': 'patient.workspace',
        'url_tab': None,
        'url_params_json': '{"patient_id": 1}',
        'permission': 'view_patients',
        'updated_at': datetime.now().isoformat(),
    })
    db.session.commit()
    # register fake spec so permission resolves
    SEARCH_SPECS['tenant.test'] = {
        'key': 'tenant.test', 'model': 'Patient', 'fields': ['first_name'],
        'title': 'title', 'subtitle': '', 'permission': 'view_patients',
        'url': {'page': 'patient.workspace', 'params': {'patient_id': 'row.id'}},
        'entity': 'TenantThing', 'tenant_scope': 'tenant_id',
    }
    admin_res = search(f'TenantOnly {unique_name}', actor, limit=10)
    assert any(r['record_id'] == 'tenant-1' for r in admin_res['results'])
    other_tenant = _TenantActor(actor, 'TENANT_B')
    denied_tenant = search(f'TenantOnly {unique_name}', other_tenant, limit=10)
    assert not any(r['record_id'] == 'tenant-1' for r in denied_tenant['results'])
    same_tenant = _TenantActor(actor, 'TENANT_A')
    ok_tenant = search(f'TenantOnly {unique_name}', same_tenant, limit=10)
    assert any(r['record_id'] == 'tenant-1' for r in ok_tenant['results'])
    delete_index_entry('tenant.test', 'tenant-1')
    db.session.commit()

    print('qf_search: ok')
