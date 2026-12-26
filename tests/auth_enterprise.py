"""Enterprise auth: tokens, scopes, 2FA, provider callbacks, audit."""
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, PROJECT_ROOT)
from app import app
from hms.extensions import db
from hms.models import User, Role, ApiToken, UserTwoFactor, RecoveryCode, AuthProvider, AuditLog

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)

# --- API token create + use + scope denial + revoke ---
r = c.post('/auth/tokens', json={'name': 't1', 'scopes': ['query:patient.census']})
assert r.status_code == 201, r.status_code
tok = r.get_json()['token']
tid = r.get_json()['id']
anon = app.test_client()
resp = anon.get('/q/api/query/patient.census', headers={'Authorization': 'Bearer ' + tok})
assert resp.status_code == 200, resp.status_code
resp2 = anon.get('/q/api/query/dashboard.recent_patients', headers={'Authorization': 'Bearer ' + tok})
assert resp2.status_code == 403, resp2.status_code
# revoked -> 401
c.post(f'/auth/tokens/{tid}/revoke')
resp3 = anon.get('/q/api/query/patient.census', headers={'Authorization': 'Bearer ' + tok})
assert resp3.status_code == 401, resp3.status_code
print('OK token auth, scope denial, revoke')

# --- expired token -> 401 ---
r = c.post('/auth/tokens', json={'name': 't2', 'scopes': ['query:patient.census']})
tok2 = r.get_json()['token']
tid2 = r.get_json()['id']
from datetime import datetime, timedelta
with app.app_context():
    t = db.session.get(ApiToken, tid2)
    t.expires_at = datetime.utcnow() - timedelta(days=1)
    db.session.commit()
resp4 = anon.get('/q/api/query/patient.census', headers={'Authorization': 'Bearer ' + tok2})
assert resp4.status_code == 401, resp4.status_code
print('OK expired token 401')

# --- 2FA enroll + verify + recovery code once ---
r = c.post('/auth/2fa/enroll', json={})
assert r.status_code == 200
secret = r.get_json()['secret']
import pyotp
code = pyotp.TOTP(secret).now()
r = c.post('/auth/2fa/enroll', json={'code': code})
assert r.status_code == 200 and r.get_json().get('ok') is True
codes = r.get_json()['recovery_codes']
assert len(codes) == 10
# status
assert c.get('/auth/2fa/status').get_json()['enabled'] is True
# recovery code works once
with app.app_context():
    u = User.query.filter_by(username='admin').first()
    from hms.services.auth_enterprise import verify_recovery_code
    assert verify_recovery_code(u.id, codes[0]) is True
    assert verify_recovery_code(u.id, codes[0]) is False
print('OK 2FA enroll + recovery code once')

# --- disable requires permission/password ---
doc = app.test_client()
doc.post('/auth/login', data={'username': 'doctor', 'password': 'doctor123'}, follow_redirects=True)
r = doc.post('/auth/2fa/disable', json={'password': 'wrong'})
assert r.status_code == 403, r.status_code
# admin can disable
r = c.post('/auth/2fa/disable', json={'password': 'admin123'})
assert r.status_code == 200, r.status_code
assert c.get('/auth/2fa/status').get_json()['enabled'] is False
print('OK 2FA disable requires password')

# --- provider callback failures ---
r = c.post('/auth/providers', json={'name': 'Google', 'type': 'oidc',
            'config': {'issuer': 'https://example.com', 'client_id': 'x'}})
assert r.status_code == 201
slug = r.get_json()['slug']
resp = app.test_client().get(f'/auth/sso/{slug}/callback')
assert resp.status_code in (302, 400), resp.status_code
resp2 = app.test_client().get(f'/auth/sso/{slug}/callback?code=abc&state=wrong')
assert resp2.status_code in (302, 400), resp2.status_code
print('OK provider callback failures')

# --- audit logging for login failure ---
c.post('/auth/logout', follow_redirects=True)
app.test_client().post('/auth/login', data={'username': 'admin', 'password': 'bad'})
with app.app_context():
    rows = AuditLog.query.filter_by(action='LOGIN_FAILED').all()
    assert len(rows) >= 1, 'no login_failed audit'
print('OK audit logging')

print('\nAUTH ENTERPRISE TESTS PASSED')
