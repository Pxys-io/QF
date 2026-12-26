"""Basic hardening checks: open redirect, identifier validation, auth gates."""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.models import MetaTable

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()

# Open redirect must not leave the site.
r = c.post('/auth/login?next=//evil.example', data={
    'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
assert r.status_code == 302
assert 'evil.example' not in (r.headers.get('Location') or ''), r.headers
print('OK open redirect blocked')

# Invalid dynamic table names are rejected before touching the database.
before = 0
with app.app_context():
    before = MetaTable.query.count()
for bad in ['bad name!', 'Uppercase', '../hack', 'sqlite_thing', 'patients']:
    r = c.post('/q/core.tables/action/core.table.save', data={
        'name': bad, 'display_name': 'Bad', 'module_name': 'custom',
        'is_active': 'y'}, follow_redirects=True)
    assert r.status_code == 200
with app.app_context():
    assert MetaTable.query.count() == before, 'invalid table was created'
print('OK invalid table names rejected')

# Invalid field names are rejected.
with app.app_context():
    mt = MetaTable.query.filter_by(name='vitals').first()
    if not mt:
        print('SKIP field validation (no vitals table)')
    else:
        mtid = mt.id
if 'mtid' in locals():
    r = c.post('/q/core.tables/action/core.field.save', data={'table_id': mtid, 'name': 'bad-name', 'display_name': 'Bad', 'field_type': 'string',
        'display_order': '0', 'is_nullable': 'y', 'is_visible_in_list': 'y',
        'is_visible_in_form': 'y'}, follow_redirects=True)
    assert b'must start with a lowercase letter' in r.data
    print('OK invalid field name rejected')

# Anonymous access is redirected to login for protected routes.
anon = app.test_client()
for path in ['/q/patient.list', '/q/staff.directory', '/q/core.tables', '/q/reports.overview']:
    r = anon.get(path, follow_redirects=False)
    assert r.status_code == 302 and '/auth/login' in r.headers.get('Location', ''), (path, r.status_code)
print('OK anonymous routes redirect to login')

# Health probe is public and reports SQLite.
r = anon.get('/health')
assert r.status_code == 200 and r.get_json()['database'] == 'sqlite'
print('OK health endpoint')
print('\nSECURITY CHECKS PASSED')
