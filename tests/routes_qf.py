"""QF route purity: the home dashboard is served by ``pages.page`` only.

Run against an isolated database::

    DATABASE_URL=sqlite:////tmp/qf-r1.db .venv/bin/python tests/routes_qf.py

The test seeds a throwaway SQLite database at ``/tmp/qf-r1.db``. It never
touches ``instance/hms.db`` or a running server.
"""
import os
import sys

DB_PATH = '/tmp/qf-r1.db'
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

for _suffix in ('', '-wal', '-shm'):
    try:
        os.remove(DB_PATH + _suffix)
    except FileNotFoundError:
        pass

# Must be set before app/config import, and must win over .env.
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
sys.path.insert(0, PROJECT_ROOT)

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import Role, User  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

# ---------------------------------------------------------------------------
# Isolated seed: schema, roles/admin and published QF pages.
# ---------------------------------------------------------------------------
with app.app_context():
    import manage

    db.create_all()
    manage.seed_roles()
    manage.seed_admin()
    manage.seed_pages()

    assert Role.query.filter_by(name='Admin').first() is not None
    assert User.query.filter_by(username='admin').first() is not None

# ---------------------------------------------------------------------------
# URL map: ``/`` and ``/dashboard`` must be the generic QF page endpoint.
# ---------------------------------------------------------------------------
rules = {(str(rule), rule.endpoint) for rule in app.url_map.iter_rules()}
assert ('/', 'pages.page') in rules, sorted(rules)
assert ('/dashboard', 'pages.page') in rules, sorted(rules)
assert ('/q/<key>', 'pages.page') in rules, sorted(rules)
assert not any(endpoint == 'dashboard' for _path, endpoint in rules), \
    'legacy dashboard endpoint still registered'
print('OK / and /dashboard are aliases of pages.page; no legacy dashboard endpoint')

# ---------------------------------------------------------------------------
# Login must still land on the dashboard, not on a login/error loop.
# ---------------------------------------------------------------------------
client = app.test_client()
response = client.post('/auth/login',
                       data={'username': 'admin', 'password': 'admin123'})
assert response.status_code == 302, response.status_code
landing = response.headers['Location']
assert landing in ('/', '/q/home.dashboard'), landing

response = client.get(landing)
assert response.status_code == 200, (landing, response.status_code)
print(f'OK post-login redirect lands on the QF dashboard ({landing})')

# ---------------------------------------------------------------------------
# Legacy home URLs and the canonical QF URL all render the same QF page.
# ---------------------------------------------------------------------------
for path in ('/', '/dashboard', '/q/home.dashboard', '/?tab=activity&q=demo'):
    response = client.get(path)
    assert response.status_code in (200, 301, 302, 303, 307, 308), \
        (path, response.status_code)
    if response.status_code in (301, 302, 303, 307, 308):
        location = response.headers.get('Location', '')
        assert '/q/home.dashboard' in location, (path, location)
        continue
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    assert 'Overview' in body and 'Activity' in body, path
print('OK /, /dashboard and /q/home.dashboard render the QF dashboard')

# Query string is preserved (render uses request.args; a redirect keeps it).
response = client.get('/dashboard?patient_id=999')
assert response.status_code in (200, 302), response.status_code
if response.status_code == 302:
    assert 'patient_id=999' in response.headers['Location']
print('OK legacy dashboard query string reaches the QF page')

# ---------------------------------------------------------------------------
# Framework/connector routes stay available.
# ---------------------------------------------------------------------------
response = client.get('/health')
assert response.status_code == 200, response.status_code
payload = response.get_json()
assert payload['status'] == 'ok' and payload['database'] == 'sqlite', payload
print('OK /health is 200')

anonymous = app.test_client()
response = anonymous.get('/auth/login')
assert response.status_code == 200, response.status_code
print('OK /auth/login is 200')

# ---------------------------------------------------------------------------
# Unknown legacy page paths are gone (not silently mounted feature routes).
# ---------------------------------------------------------------------------
legacy_paths = (
    '/patients', '/appointments', '/medical_records', '/lab_tests',
    '/billing', '/reports', '/staff', '/settings', '/dashboard/legacy',
    '/queue', '/bloodbank',
)
for path in legacy_paths:
    response = client.get(path)
    assert response.status_code == 404, (path, response.status_code)
print(f'OK {len(legacy_paths)} unknown legacy page paths return 404')

print('QF ROUTE PURITY PASSED')
