"""Enterprise auth smoke/security tests: tokens, scopes, 2FA, providers."""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = '/tmp/ent-auth.db'
for _suffix in ('', '-wal', '-shm'):
    try:
        os.remove(DB_PATH + _suffix)
    except FileNotFoundError:
        pass
os.environ['DATABASE_URL'] = 'sqlite:///' + DB_PATH
sys.path.insert(0, PROJECT_ROOT)

from app import app
from hms.extensions import db
from hms.models import Role, User, ServiceAccount, ApiToken, TwoFactorSecret, AuthProvider, LoginAudit

app.config['WTF_CSRF_ENABLED'] = False

with app.app_context():
    import manage
    db.create_all()
    manage.seed_roles()
    manage.seed_admin()
    manage.seed_demo_doctor()

client = app.test_client()

# login admin
r = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
assert r.status_code == 302, r.status_code

# create a service account (admin only)
r = client.post('/auth/service-accounts', json={'name': 'svc1', 'role_id': 1})
assert r.status_code == 201, r.get_data(as_text=True)
sa_id = r.get_json()['id']

# non-admin cannot create service account
doc_client = app.test_client()
doc_client.post('/auth/login', data={'username': 'doctor', 'password': 'doctor123'})
r = doc_client.post('/auth/service-accounts', json={'name': 'svc2', 'role_id': 1})
assert r.status_code == 403, r.status_code

# non-admin cannot mint token for service account
r = doc_client.post('/auth/tokens', json={'name': 'bad', 'service_account_id': sa_id, 'scopes': ['*']})
assert r.status_code == 403, r.status_code

# admin mints scoped token
r = client.post('/auth/tokens', json={'name': 'scoped', 'scopes': ['query']})
assert r.status_code == 201, r.get_data(as_text=True)
scoped = r.get_json()
token = scoped['token']

# scoped token cannot access management endpoints
tc = app.test_client()
tc.environ_base['HTTP_AUTHORIZATION'] = 'Bearer ' + token
assert tc.get('/auth/providers').status_code == 403
assert tc.get('/auth/service-accounts').status_code == 403
assert tc.get('/auth/tokens').status_code == 403

# revoked token returns 401
r = client.post('/auth/tokens', json={'name': 'revokable', 'scopes': ['*']})
raw = r.get_json()['token']
rid = r.get_json()['id']
client.post(f'/auth/tokens/{rid}/revoke')
tr = app.test_client()
tr.environ_base['HTTP_AUTHORIZATION'] = 'Bearer ' + raw
assert tr.get('/auth/providers').status_code == 401

# expired token returns 401
import datetime
r = client.post('/auth/tokens', json={'name': 'expired', 'scopes': ['*'], 'expires_in_days': -1})
raw = r.get_json()['token']
te = app.test_client()
te.environ_base['HTTP_AUTHORIZATION'] = 'Bearer ' + raw
assert te.get('/auth/providers').status_code == 401

# 2FA flow
r = client.post('/auth/2fa/enroll')
assert r.status_code == 200, r.get_data(as_text=True)
data = r.get_json()
secret = data['secret']
codes = data['recovery_codes']
import pyotp
code = pyotp.TOTP(secret).now()
r = client.post('/auth/2fa/verify', json={'code': code})
assert r.status_code == 200, r.get_data(as_text=True)

# recovery code works once
client.get('/auth/logout')
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
rc = codes[0]
r = client.post('/auth/2fa/challenge', data={'code': rc})
assert r.status_code == 302, r.status_code
client.get('/auth/logout')
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
r = client.post('/auth/2fa/challenge', data={'code': rc})
assert r.status_code != 302  # reused code rejected

# disable requires admin: doctor cannot disable admin's 2FA
doc_client.post('/auth/login', data={'username': 'doctor', 'password': 'doctor123'})
r = doc_client.post('/auth/2fa/disable', json={'user_id': 1})
assert r.status_code == 403, r.status_code

# admin disables own 2FA (requires admin permission; admin has it)
client.get('/auth/logout')
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
r = client.post('/auth/2fa/challenge', data={'code': pyotp.TOTP(secret).now()})
assert r.status_code == 302
r = client.post('/auth/2fa/disable', json={})
assert r.status_code == 200, r.get_data(as_text=True)

# provider callback failure
r = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
r = client.post('/auth/providers', json={'name': 'badoidc', 'provider_type': 'oidc', 'config': {'issuer': 'http://127.0.0.1:1/'}})
assert r.status_code == 201, r.get_data(as_text=True)
pid = r.get_json()['id']
# test endpoint reports failure
r = client.post(f'/auth/providers/{pid}/test')
assert r.status_code == 400, r.get_data(as_text=True)
# sso callback returns error for bad provider? callback for non-enabled? try
r = client.get(f'/auth/sso/{pid}/callback')
assert r.status_code in (400, 401, 403, 404, 500), r.status_code

# audit logging present
with app.app_context():
    assert LoginAudit.query.filter_by(event='LOGIN').count() >= 1
    assert LoginAudit.query.filter_by(event='TOKEN_CREATED').count() >= 1

# cleanup 2FA for admin (admin disable allowed)
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})
# admin may be in 2fa challenge? disable via session if logged in; ensure login complete
print('ENTERPRISE AUTH TESTS PASSED')
