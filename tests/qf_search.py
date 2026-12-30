"""QF global search, FTS index, facets (issue #5).

Run with:
    DATABASE_URL=sqlite:////tmp/qf-search.db .venv/bin/python tests/qf_search.py
"""
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import Appointment, Billing, Patient, User
from hms.services.qf_queries import run_query
from hms.services.qf_search import rebuild_index, status as search_status, search as search_fn, delete_index_record
from hms.services.qf_language import run_command_spec, run_query_spec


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


with app.app_context():
    actor = _actor()
    assert actor is not None, 'seed admin first'
    ctx = {'actor': actor, 'session': {}}

    # Create a searchable patient via declarative command spec (QF write path).
    marker = f'SEARCH{int(datetime.now().timestamp())}'
    result = run_command_spec({
        'model': 'Patient',
        'operation': 'create',
        'required': ['first_name', 'last_name', 'date_of_birth', 'gender'],
        'fields': {
            'first_name': 'first_name',
            'last_name': 'last_name',
            'date_of_birth': 'date_of_birth',
            'gender': 'gender',
            'patient_number': 'patient_number',
            'phone': 'phone',
            'is_active': {'value': True},
            'registration_date': {'expr': 'now()'},
        },
    }, ctx, {
        'first_name': marker,
        'last_name': 'FindMe',
        'date_of_birth': date(1990, 1, 1),
        'gender': 'F',
        'patient_number': f'PN-{marker}',
        'phone': '555-0100',
    })
    db.session.commit()
    pid = result['id']
    assert pid

    # Index sync after command create: record should be discoverable.
    st = search_status()
    assert 'patients' in st['indexes'], st
    # rebuild to be deterministic (and exercises rebuild path)
    rebuilt = rebuild_index('patients')
    assert rebuilt['total'] >= 1, rebuilt

    found = run_query('qf.search', ctx, {'q': marker})
    assert found['total'] >= 1, found
    urls = [r['url'] for r in found['results']]
    assert any(f'patient_id={pid}' in u for u in urls), urls
    # permission-filtered / deep link metadata present
    row = next(r for r in found['results'] if str(r['entity_id']) == str(pid))
    assert row['entity_type'] == 'patient'
    assert row['title']
    assert 'patient.workspace' in row['url']

    # Ranking/snippet: searching by unique marker should return a snippet/title.
    assert row['snippet'] is not None

    # Update via declarative command spec syncs index.
    run_command_spec({
        'model': 'Patient',
        'operation': 'update',
        'lookup': {'param': 'id', 'field': 'id'},
        'fields': {
            'phone': 'phone',
        },
    }, ctx, {'id': pid, 'phone': '555-9999'})
    db.session.commit()
    found2 = run_query('qf.search', ctx, {'q': '555-9999'})
    assert any(str(r['entity_id']) == str(pid) for r in found2['results']), found2

    # Permission filtering: denied actor gets no results.
    denied = run_query('qf.search', {'actor': _DeniedActor(), 'session': {}}, {'q': marker})
    assert denied['total'] == 0, denied
    assert denied['results'] == [], denied

    # Empty/error behavior: empty query returns empty result (no crash).
    empty = run_query('qf.search', ctx, {'q': ''})
    assert empty['results'] == [] and empty['total'] == 0

    # Unknown index key delete is safe.
    delete_index_record('patients', 999999999)
    db.session.commit()

    # Delete removes stale entries.
    # Create a throwaway patient, index it, then hard-delete via ORM and confirm
    # index cleanup hook path works via delete_index_record/rebuild.
    marker2 = f'DEL{int(datetime.now().timestamp())}'
    res2 = run_command_spec({
        'model': 'Patient',
        'operation': 'create',
        'required': ['first_name', 'last_name', 'date_of_birth', 'gender'],
        'fields': {
            'first_name': 'first_name', 'last_name': 'last_name',
            'date_of_birth': 'date_of_birth', 'gender': 'gender',
            'patient_number': 'patient_number', 'is_active': {'value': True},
            'registration_date': {'expr': 'now()'},
        },
    }, ctx, {'first_name': marker2, 'last_name': 'Gone', 'date_of_birth': date(1980, 1, 1),
             'gender': 'M', 'patient_number': f'PN-{marker2}'})
    db.session.commit()
    pid2 = res2['id']
    rebuild_index('patients')
    before = run_query('qf.search', ctx, {'q': marker2})
    assert any(str(r['entity_id']) == str(pid2) for r in before['results'])
    # Simulate delete sync (same hook used by command spec delete path).
    from hms.services.qf_search import sync_model_record
    rec2 = db.session.get(Patient, pid2)
    sync_model_record('Patient', rec2, deleted=True)
    after = run_query('qf.search', ctx, {'q': marker2})
    assert not any(str(r['entity_id']) == str(pid2) for r in after['results']), after
    # Also verify stale rows are removed by rebuild when source record is gone.
    # (rebuild re-reads source table)
    db.session.delete(rec2)
    db.session.commit()
    rebuild_index('patients')
    after_rebuild = run_query('qf.search', ctx, {'q': marker2})
    assert not any(str(r['entity_id']) == str(pid2) for r in after_rebuild['results']), after_rebuild

    # Facets: counts/filtering work in list query specs.
    # Use Appointment model with status facet.
    # create a couple appointments for the patient (best-effort; depends on schema)
    # Fallback: test facet computation via a synthetic in-memory-style spec on Patient?
    # We'll use a direct run_query_spec on a real model.
    facet_spec = {
        'model': 'Patient',
        'rows': {'id': 'id', 'gender': 'gender'},
        'filters': [],
        'search': ['first_name', 'last_name'],
        'facets': [{'field': 'gender', 'label': 'Gender'}],
        'limit': 50,
        'paginate': {'size': 50},
    }
    facet_result = run_query_spec(facet_spec, ctx, {})
    assert isinstance(facet_result, dict)
    assert 'facets' in facet_result, facet_result.keys()
    assert 'gender' in facet_result['facets']
    gender_facet = facet_result['facets']['gender']
    assert gender_facet['label'] == 'Gender'
    assert isinstance(gender_facet['options'], list)
    # at least our created patient exists
    assert any(opt['count'] >= 1 for opt in gender_facet['options']), gender_facet
    # filtering by facet value works
    facet_filtered = run_query_spec({**facet_spec, 'filters': [{'field': 'gender', 'op': 'eq', 'param': 'gender'}]}, ctx, {'gender': 'F'})
    assert all(str(r.get('gender')) == 'F' for r in facet_filtered['rows']), facet_filtered['rows'][:2]

    # Search status/health
    st2 = search_status()
    assert st2['registered'] >= 1
    assert st2['documents'] >= 1
    assert isinstance(st2['by_index'], list)

    # Suggest endpoint
    sugg = run_query('qf.search.suggest', ctx, {'q': marker})
    assert 'suggestions' in sugg

    print('qf_search: ok')
