"""Generated QF API smoke tests."""
import os
import sys

DB_PATH = '/tmp/qf-api-smoke.db'
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for suf in ('', '-wal', '-shm'):
    try:
        os.remove(DB_PATH + suf)
    except FileNotFoundError:
        pass
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
os.environ['QF_API_EXPOSE_ALL'] = '1'
sys.path.insert(0, PROJECT_ROOT)

from app import app
from hms.extensions import db

with app.app_context():
    import manage
    db.create_all()
    manage.seed_roles()
    manage.seed_admin()
    manage.seed_pages()

c = app.test_client()
r = c.post('/api/token', json={'username': 'admin', 'password': 'admin123'})
assert r.status_code == 200, r.status_code
tok = r.get_json()['access_token']
H = {'Authorization': 'Bearer ' + tok}

# unauthorized
assert c.get('/api/entities/patients').status_code == 401

# list
r = c.get('/api/entities/patients', headers=H)
assert r.status_code == 200, r.status_code
assert 'meta' in r.get_json()

# create
r = c.post('/api/entities/patients', json={
    'first_name': 'Api', 'last_name': 'Test', 'patient_number': 'API1',
    'date_of_birth': '1990-01-01', 'gender': 'M'}, headers=H)
assert r.status_code == 201, (r.status_code, r.get_json())
pid = r.get_json()['data']['id']

# get
r = c.get(f'/api/entities/patients/{pid}', headers=H)
assert r.status_code == 200 and r.get_json()['data']['first_name'] == 'Api'

# update
r = c.patch(f'/api/entities/patients/{pid}', json={'first_name': 'Changed'}, headers=H)
assert r.status_code == 200 and r.get_json()['data']['first_name'] == 'Changed'

# delete
# delete on a table where delete is allowed
r = c.post('/api/entities/catalogs', json={'key':'t','name':'TestCat'}, headers=H)
assert r.status_code == 201, r.get_json()
cid = r.get_json()['data']['id']
r = c.delete(f'/api/entities/catalogs/{cid}', headers=H)
assert r.status_code == 200 and r.get_json().get('deleted') is True

# openapi
r = c.get('/api/openapi.json')
assert r.status_code == 200 and 'paths' in r.get_json()
assert '/api/entities/patients' in r.get_json()['paths']

# docs
assert c.get('/api/docs').status_code == 200

# graphql
r = c.post('/api/graphql', json={'query': '{ patients { id first_name } }'}, headers=H)
assert r.status_code == 200 and 'data' in r.get_json()

# default deny is env-controlled; with expose all entities present
from hms.services.qf_api import API_ENTITIES
assert 'patients' in API_ENTITIES

print('QF API TESTS PASSED')
