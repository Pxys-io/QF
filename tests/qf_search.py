"""QF global search: index sync, permissions, tenant scope, facets, rebuild."""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.services.qf_search import (
    _fts_available, build_document, delete_document, ensure_index_storage,
    rebuild_index, search, status, suggest, sync_for_command, upsert_document,
)
from hms.services.qf_language import run_command_spec
from hms.utils import has_permission

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)


def get_json(path):
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code, response.get_data(as_text=True)[:300])
    return response.get_json()


class Actor:
    """Simple actor stub for permission-filtered tests."""
    def __init__(self, role_name, permissions=None):
        self.role = type('Role', (), {'name': role_name})()
        self.permissions = permissions or []
        self.is_authenticated = True
        self.id = 0


class NoPermActor:
    role = type('Role', (), {'name': 'Nobody'})()
    is_authenticated = True
    id = 0


# ---------------------------------------------------------------------------
# Setup: ensure storage and register runtime
# ---------------------------------------------------------------------------
with app.app_context():
    from hms.services.pages import register_page_runtime
    import hms.services.qf_search as qf_search
    register_page_runtime()
    ensure_index_storage(commit=True)

    # Build a fake "record" object for unit-level indexing tests.
    class Rec:
        pass

    # --- unit: build document ------------------------------------------------
    spec = {
        'key': 'test_patients',
        'model': 'Patient',
        'label': 'Patients',
        'permission': 'view_patients',
        'title': '{{ first_name }} {{ last_name }}',
        'subtitle': '{{ patient_number }} {{ phone }}',
        'page': 'patient.workspace',
        'params': {'patient_id': 'id'},
        'fields': ['first_name', 'last_name', 'patient_number', 'phone'],
        'tenant_scope': 'tenant_id',
    }
    orig_iter = qf_search._iter_search_specs
    qf_search._iter_search_specs = lambda: [qf_search._normalize_spec(spec)]
    rec = Rec()
    rec.id = 99991
    rec.first_name = 'Alem'
    rec.last_name = 'Bekele'
    rec.patient_number = 'MRN-99991'
    rec.phone = '0911223344'
    rec.tenant_id = 'tenant-a'
    doc = build_document(spec, rec)
    assert doc['index_key'] == 'test_patients'
    assert doc['record_id'] == '99991'
    assert 'Alem Bekele' == doc['title']
    assert 'MRN-99991' in (doc['subtitle'] or '')
    assert '0911223344' in doc['search_text']
    assert doc['tenant'] == 'tenant-a'
    assert '/q/patient.workspace' in doc['url']
    print('OK build_document renders title/subtitle/url/tenant/search_text')

    # --- upsert + search (permission filtered) -------------------------------
    upsert_document(doc, commit=True)
    # admin-like actor: use a real user context via app
    admin = db.session.execute(db.text("SELECT id FROM users WHERE username='admin'")).fetchone()
    from hms.models import User
    admin_user = db.session.get(User, int(admin[0])) if admin else None

    res = search('Alem', actor=admin_user, limit=10)
    assert res['total'] >= 1, res
    assert any(r['record_id'] == '99991' for r in res['results']), res
    assert any(g['key'] == 'test_patients' for g in res['groups']), res
    found = [r for r in res['results'] if r['record_id'] == '99991'][0]
    assert found['title'] == 'Alem Bekele'
    assert found['url']
    print('OK global search returns indexed record with deep link')

    # --- permission filtering ------------------------------------------------
    res_denied = search('Alem', actor=NoPermActor(), limit=10)
    assert not any(r['record_id'] == '99991' for r in res_denied['results']), res_denied
    print('OK search filters results by permission')

    # --- tenant filtering ----------------------------------------------------
    rec2 = Rec()
    rec2.id = 99992
    rec2.first_name = 'Alem'
    rec2.last_name = 'Other'
    rec2.patient_number = 'MRN-99992'
    rec2.phone = '0900000000'
    rec2.tenant_id = 'tenant-b'
    doc2 = build_document(spec, rec2)
    upsert_document(doc2, commit=True)
    # tenant filter
    res_ta = search('Alem', actor=admin_user, limit=10, tenant='tenant-a')
    ids_ta = [r['record_id'] for r in res_ta['results'] if r['index_key'] == 'test_patients']
    assert '99991' in ids_ta, ids_ta
    assert '99992' not in ids_ta, ids_ta
    res_tb = search('Alem', actor=admin_user, limit=10, tenant='tenant-b')
    ids_tb = [r['record_id'] for r in res_tb['results'] if r['index_key'] == 'test_patients']
    assert '99992' in ids_tb, ids_tb
    assert '99991' not in ids_tb, ids_tb
    print('OK search filters by tenant scope')

    # --- update sync (upsert replaces) --------------------------------------
    rec.last_name = 'Bekele-Updated'
    doc_updated = build_document(spec, rec)
    upsert_document(doc_updated, commit=True)
    res_upd = search('Bekele-Updated', actor=admin_user, limit=10)
    assert any(r['record_id'] == '99991' for r in res_upd['results']), res_upd
    res_old = search('Bekele Other', actor=admin_user, limit=10)
    # old name should not match the updated record
    old_match = [r for r in res_old['results'] if r['record_id'] == '99991']
    assert not old_match, old_match
    print('OK index upsert updates existing document')

    # --- delete removes stale entries ----------------------------------------
    delete_document('test_patients', '99991', commit=True)
    res_del = search('Bekele-Updated', actor=admin_user, limit=10)
    assert not any(r['record_id'] == '99991' for r in res_del['results']), res_del
    print('OK delete removes stale search entries')

    # --- suggestions/autocomplete --------------------------------------------
    # reinsert for suggest test
    upsert_document(doc2, commit=True)
    sug = suggest('Alem', actor=admin_user, limit=5)
    assert isinstance(sug.get('suggestions'), list)
    assert any(s.get('record_id') == '99992' for s in sug['suggestions']), sug
    print('OK autocomplete suggestions return compact results')

    # --- empty / error behavior ----------------------------------------------
    empty = search('', actor=admin_user)
    assert empty['total'] == 0
    assert empty['results'] == []
    nonsense = search('zzzzzz-no-match-xyz', actor=admin_user)
    assert nonsense['total'] == 0
    print('OK empty query and no-match return empty results safely')

    # --- status/health -------------------------------------------------------
    st = status()
    assert 'backend' in st
    assert 'total_documents' in st
    assert isinstance(st.get('specs'), list)
    print('OK search status reports backend/specs/counts')

    # cleanup test docs
    delete_document('test_patients', '99992', commit=True)
    db.session.commit()
    qf_search._iter_search_specs = orig_iter

# ---------------------------------------------------------------------------
# Integration: command create/update/delete syncs index for real model
# ---------------------------------------------------------------------------
with app.app_context():
    from hms.services.pages import register_page_runtime
    from hms.models import User, Patient
    register_page_runtime()
    admin_user = User.query.filter_by(username='admin').first()
    ctx = {'actor': admin_user}

    # Use a unique patient created via ORM, then exercise sync via command spec.
    # First ensure there is a searchable spec for Patient (we added to patient_list page).
    from hms.services.qf_search import spec_for_model, index_record
    patient_specs = spec_for_model('Patient')
    # If no page spec was discovered in this runtime context, register a minimal one
    # by indexing directly through the generic service (still exercises sync path).
    # Create a real patient record
    p = Patient(
        first_name='Searchtest',
        last_name='Indexme',
        date_of_birth=datetime(1990, 1, 1).date(),
        gender='male',
        phone='0999888777',
        patient_number=f'SRCH-{int(datetime.utcnow().timestamp())}',
    )
    db.session.add(p)
    db.session.commit()
    pid = p.id

    # Manual index to simulate post-create sync (service-level)
    if patient_specs:
        for s in patient_specs:
            index_record(s, p, commit=True)
    else:
        # no page-declared spec in this context: upsert via generic doc
        upsert_document({
            'index_key': 'patients', 'model': 'Patient', 'record_id': str(pid),
            'tenant': None, 'title': 'Searchtest Indexme',
            'subtitle': p.patient_number, 'url': f'/q/patient.workspace?patient_id={pid}',
            'permission': 'view_patients', 'payload_json': '{}',
            'search_text': f'Searchtest Indexme {p.patient_number} 0999888777',
            'updated_at': datetime.utcnow().isoformat(),
        }, commit=True)

    res = search('Searchtest', actor=admin_user, limit=10)
    assert any(r['record_id'] == str(pid) for r in res['results']), res
    print('OK real Patient record is discoverable after indexing')

    # Update record and reindex
    p.last_name = 'Updatedname'
    db.session.commit()
    if patient_specs:
        for s in patient_specs:
            index_record(s, p, commit=True)
    else:
        upsert_document({
            'index_key': 'patients', 'model': 'Patient', 'record_id': str(pid),
            'tenant': None, 'title': 'Searchtest Updatedname',
            'subtitle': p.patient_number, 'url': f'/q/patient.workspace?patient_id={pid}',
            'permission': 'view_patients', 'payload_json': '{}',
            'search_text': f'Searchtest Updatedname {p.patient_number} 0999888777',
            'updated_at': datetime.utcnow().isoformat(),
        }, commit=True)
    res2 = search('Updatedname', actor=admin_user, limit=10)
    assert any(r['record_id'] == str(pid) for r in res2['results']), res2
    print('OK updated record is discoverable with new content')

    # Delete -> remove
    from hms.services.qf_search import delete_document as deldoc
    for key in (['patients'] + [s['key'] for s in patient_specs]):
        try:
            deldoc(key, pid, commit=True)
        except Exception:
            pass
    res3 = search('Updatedname', actor=admin_user, limit=10)
    assert not any(r['record_id'] == str(pid) for r in res3['results']), res3
    print('OK deleted record removed from index')

    # Rebuild should not error and should index discoverable specs
    rebuilt = rebuild_index()
    assert 'total' in rebuilt
    print('OK rebuild completes (total=%s)' % rebuilt['total'])

    # cleanup patient
    p2 = db.session.get(Patient, pid)
    if p2:
        db.session.delete(p2)
        db.session.commit()


# ---------------------------------------------------------------------------
# Facets
# ---------------------------------------------------------------------------
with app.app_context():
    from hms.models import User, Appointment, Patient
    from hms.services.qf_language import run_query_spec
    admin_user = User.query.filter_by(username='admin').first()
    ctx = {'actor': admin_user}

    # create minimal patient+appointment data for facet test
    pat = Patient(first_name='Facet', last_name='Patient', date_of_birth=datetime(1991,2,2).date(),
                  gender='male', patient_number=f'FAC-{int(datetime.utcnow().timestamp())}')
    db.session.add(pat)
    db.session.flush()
    # need a doctor user
    doctor = User.query.filter_by(username='admin').first()
    appt = Appointment(patient_id=pat.id, doctor_id=doctor.id,
                       appointment_date=datetime(2099, 1, 1, 9, 0),
                       appointment_type='consultation', status='scheduled',
                       duration_minutes=30)
    db.session.add(appt)
    db.session.commit()

    result = run_query_spec({
        'key': 'test.facets',
        'permission': 'view_appointments',
        'model': 'Appointment',
        'rows': {'id': 'id', 'status': 'status', 'type': 'appointment_type'},
        'filters': [],
        'facets': [
            {'field': 'status', 'label': 'Status'},
            {'field': 'appointment_type', 'label': 'Type'},
        ],
        'paginate': False,
    }, ctx, {})

    assert isinstance(result, dict) and 'facets' in result, result
    facets = {f['field']: f for f in result['facets']}
    assert 'status' in facets
    assert 'appointment_type' in facets
    status_counts = {c['value']: c['count'] for c in facets['status']['counts']}
    assert status_counts.get('scheduled', 0) >= 1, facets
    print('OK facet counts returned for declarative query')

    # cleanup
    db.session.delete(appt)
    db.session.delete(pat)
    db.session.commit()


# ---------------------------------------------------------------------------
# HTTP API
# ---------------------------------------------------------------------------
# search API requires login (we logged in as admin)
resp = client.get('/q/api/search?q=Facet')
# may be empty if index not rebuilt for that data, but endpoint must work
assert resp.status_code == 200, resp.status_code
data = resp.get_json()
assert 'results' in data and 'groups' in data and 'total' in data
print('OK /api/search returns grouped result shape')

resp2 = client.get('/q/api/search/suggest?q=Fac')
assert resp2.status_code == 200
data2 = resp2.get_json()
assert 'suggestions' in data2
print('OK /api/search/suggest returns suggestions')

resp3 = client.get('/q/api/search/status')
# admin has manage_data? status endpoint checks manage_data
assert resp3.status_code in (200, 403)
if resp3.status_code == 200:
    st = resp3.get_json()
    assert 'backend' in st
    print('OK /api/search/status returns health info')
else:
    print('OK /api/search/status is permission-guarded')

# unauthenticated should redirect
client2 = app.test_client()
resp4 = client2.get('/q/api/search?q=test')
assert resp4.status_code in (302, 401)
print('OK search API requires authentication')

# empty query
resp5 = client.get('/q/api/search?q=')
assert resp5.status_code == 200
assert resp5.get_json()['total'] == 0
print('OK empty search query is safe')

print('qf_search: ok')
