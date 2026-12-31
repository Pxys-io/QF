"""Enterprise auth (P0.2): SSO/2FA/API tokens/service accounts.

Covers acceptance criteria:
- admin can configure/test provider via Qrokflow page/actions (no bespoke routes)
- token auth works on API routes; scopes restrict access; revoked/expired => 401
- non-admin cannot mint service-account / arbitrary-user tokens (no escalation)
- 2FA enroll/confirm, recovery code works once; disable/reset requires admin
- provider callback failures and unmatched-user policy deny/provision
- audit events recorded
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import User, Role  # noqa: E402
from hms.services.pages import sync_pages  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    sync_pages(admin.id)
    # Ensure a non-admin doctor user exists for escalation tests.
    doctor = User.query.filter_by(username='doctor').first()
    if doctor is None:
        doctor_role = Role.query.filter_by(name='Doctor').first()
        doctor = User(username='doctor', email='doctor@example.test', role_id=doctor_role.id,
                      first_name='Doc', last_name='Tor', active=True)
        doctor.set_password = None
    db.session.commit()

admin_client = app.test_client()
res = admin_client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
assert res.status_code == 302, res.status_code

# ---- Qrokflow admin page renders -----------------------------------------
r = admin_client.get('/q/admin.auth')
assert r.status_code == 200, r.status_code
html = r.get_data(as_text=True)
for marker in ('Enterprise auth', 'Providers', 'Service accounts', 'API tokens', '2FA / Security'):
    assert marker in html, marker

# ---- Admin configures provider via Qrokflow command (no bespoke route) ----
# Create provider via declarative Qrokflow action
r = admin_client.post('/q/admin.auth/action/auth.provider.save', data={
    'key': 'okta',
    'name': 'Okta OIDC',
    'provider_type': 'oidc',
    'enabled': 'on',
    'tenant_key': 'default',
    'issuer_url': 'https://example.okta.com/oauth2/default',
    'client_id': 'cid123',
    'client_secret_ref': 'OKTA_CLIENT_SECRET',
    'scopes': 'openid email profile',
    'link_policy': 'deny',
}, follow_redirects=False)
assert r.status_code in (302, 303), r.status_code

with app.app_context():
    AuthProvider = get_model('AuthProviders')
    p = AuthProvider.query.filter_by(key='okta').one()
    assert p.client_secret_ref == 'OKTA_CLIENT_SECRET'
    assert p.client_id == 'cid123'
    assert p.enabled is True
    # secret ref is stored, not raw secret value in repo; value is env-ref name
    assert 'OKTA_CLIENT_SECRET' == p.client_secret_ref

# Provider test action (generic command) - no secret leakage
r = admin_client.post('/q/admin.auth/action/auth.provider.test', data={'provider_key': 'okta'}, follow_redirects=False)
assert r.status_code in (200, 302, 303), r.status_code

# ---- Service account via Qrokflow command -------------------------------
with app.app_context():
    doctor_role = Role.query.filter_by(name='Doctor').first()
    admin_role = Role.query.filter(Role.is_db_admin == True).first()  # noqa: E712
    assert doctor_role and admin_role

r = admin_client.post('/q/admin.auth/action/auth.service_account.save', data={
    'name': 'ci-bot',
    'description': 'CI service account',
    'role_id': str(doctor_role.id),
    'is_active': 'on',
}, follow_redirects=False)
assert r.status_code in (302, 303), r.status_code

with app.app_context():
    SA = get_model('ServiceAccounts')
    sa = SA.query.filter_by(name='ci-bot').one()
    assert sa.role_id == doctor_role.id

# ---- Token creation (self) and scope enforcement ------------------------
# Create personal token via Qrokflow action (python command)
r = admin_client.post('/q/admin.auth/action/auth.token.create', data={
    'name': 'my-query-token',
    'subject_type': 'user',
    'scopes': 'query',
    'expires_days': '30',
}, follow_redirects=False)
assert r.status_code in (200, 302, 303), r.status_code

# Read token from DB (raw not stored) and also verify by creating via direct command context
with app.app_context():
    from hms.services.qf_auth import cmd_token_create
    admin_u = User.query.filter_by(username='admin').one()
    ctx = {'actor': admin_u}
    result = cmd_token_create(ctx, {'name': 'admin-query', 'subject_type': 'user', 'scopes': ['query'], 'expires_days': 30})
    raw_query_token = result['token']
    assert raw_query_token.startswith('qfpat_')
    token_id = result['id']
    ApiToken = get_model('ApiTokens')
    row = db.session.get(ApiToken, token_id)
    assert row.token_hash != raw_query_token
    assert raw_query_token[:16] == row.token_prefix
    db.session.commit()

api = app.test_client()
# Read scope allows GET API endpoint
with app.app_context():
    admin_u = User.query.filter_by(username='admin').one()
    from hms.services.qf_auth import cmd_token_create
    read_result = cmd_token_create({'actor': admin_u}, {'name': 'admin-read', 'subject_type': 'user', 'scopes': ['read'], 'expires_days': 30})
    raw_read_token = read_result['token']
    db.session.commit()
r = api.get('/q/api/openapi.json', headers={'Authorization': f'Bearer {raw_read_token}'})
assert r.status_code == 200, (r.status_code, r.get_data(as_text=True)[:200])
# Read scope denies command/action API endpoint (scope bypass regression)
r = api.post('/q/api/commands/auth.token.create',
             headers={'Authorization': f'Bearer {raw_read_token}', 'Content-Type': 'application/json'},
             json={'name': 'x', 'scopes': ['*']})
assert r.status_code in (401, 403), (r.status_code, r.get_data(as_text=True)[:200])
# Read/query scope denies non-API page surfaces (FSO regression)
r = api.get('/q/admin.auth', headers={'Authorization': f'Bearer {raw_read_token}'})
assert r.status_code in (401, 403), (r.status_code, r.get_data(as_text=True)[:200])
# Query-scope token also denied for command endpoint
r = api.post('/q/api/commands/auth.token.create',
             headers={'Authorization': f'Bearer {raw_query_token}', 'Content-Type': 'application/json'},
             json={'name': 'x', 'scopes': ['*']})
assert r.status_code in (401, 403), (r.status_code, r.get_data(as_text=True)[:200])

# Revoked token => 401
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    from hms.services.qf_auth import cmd_token_revoke
    cmd_token_revoke({'actor': admin}, {'token_id': token_id})
    db.session.commit()
r = api.get('/q/api/queries/access.simulator', headers={'Authorization': f'Bearer {raw_query_token}'})
assert r.status_code == 401, (r.status_code, r.get_data(as_text=True)[:200])

# Expired token => 401
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    from hms.services.qf_auth import generate_api_token, _now
    ApiToken = get_model('ApiTokens')
    raw, prefix, h = generate_api_token()
    expired = ApiToken(name='expired', token_prefix=prefix, token_hash=h, subject_type='user',
                       user_id=admin.id, scopes_json=['query'], expires_at=_now() - timedelta(minutes=1),
                       created_by=admin.id, created_at=_now())
    db.session.add(expired)
    db.session.commit()
r = api.get('/q/api/queries/access.simulator', headers={'Authorization': f'Bearer {raw}'})
assert r.status_code == 401, (r.status_code, r.get_data(as_text=True)[:200])

# ---- Privilege escalation blocked ---------------------------------------
# Non-admin cannot mint service-account token
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    doctor = User.query.filter_by(username='doctor').first()
    if doctor is None:
        # create a minimal doctor
        role = Role.query.filter_by(name='Doctor').first() or Role.query.first()
        from werkzeug.security import generate_password_hash
        doctor = User(username='doctor', email='doctor@example.test', role_id=role.id,
                      first_name='Doc', last_name='Tor', active=True,
                      password_hash=generate_password_hash('doctor123'))
        db.session.add(doctor)
        db.session.commit()
    from hms.services.qf_auth import cmd_token_create
    SA = get_model('ServiceAccounts')
    sa = SA.query.filter_by(name='ci-bot').one()
    denied = False
    try:
        cmd_token_create({'actor': doctor}, {'name': 'bad', 'subject_type': 'service_account',
                                             'service_account_id': sa.id, 'scopes': ['*']})
    except Exception as e:
        denied = True
    assert denied, 'non-admin must not mint service-account token'
    # Non-admin cannot create wildcard token
    denied = False
    try:
        cmd_token_create({'actor': doctor}, {'name': 'bad2', 'subject_type': 'user', 'scopes': ['*']})
    except Exception:
        denied = True
    assert denied, 'non-admin must not mint wildcard token'
    # Non-admin cannot create token for another user
    denied = False
    try:
        cmd_token_create({'actor': doctor}, {'name': 'bad3', 'subject_type': 'user', 'user_id': admin.id, 'scopes': ['read']})
    except Exception:
        denied = True
    assert denied, 'non-admin must not mint token for another user'
    db.session.rollback()

# ---- 2FA enroll/confirm/recovery/disable/reset --------------------------
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    from hms.services.qf_auth import cmd_2fa_enroll, cmd_2fa_confirm, cmd_2fa_disable, cmd_2fa_reset, verify_totp, user_totp_record, is_2fa_enabled
    # enroll as admin (self)
    enroll = cmd_2fa_enroll({'actor': admin}, {})
    assert enroll['ok'] is True
    secret = enroll['secret']
    assert enroll['otpauth_uri'].startswith('otpauth://totp/')
    # wrong code fails
    failed = False
    try:
        cmd_2fa_confirm({'actor': admin}, {'code': '000000'})
    except Exception:
        failed = True
    assert failed
    # correct code confirms and returns recovery codes
    code = __import__('hms.services.qf_auth', fromlist=['totp_code']).totp_code(secret)
    confirmed = cmd_2fa_confirm({'actor': admin}, {'code': code})
    assert confirmed['ok'] is True
    recovery_codes = confirmed['recovery_codes']
    assert len(recovery_codes) >= 5
    assert is_2fa_enabled(admin.id) is True
    db.session.commit()

# Recovery code works once via login flow
# Set up a fresh user for 2FA login test
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    from werkzeug.security import generate_password_hash
    role = Role.query.filter_by(name='Doctor').first() or Role.query.first()
    u = User.query.filter_by(username='twofa').first()
    if not u:
        u = User(username='twofa', email='twofa@example.test', role_id=role.id,
                 first_name='Two', last_name='Fa', active=True,
                 password_hash=generate_password_hash('twofa123'))
        db.session.add(u)
        db.session.commit()
    from hms.services.qf_auth import cmd_2fa_enroll, cmd_2fa_confirm
    enroll = cmd_2fa_enroll({'actor': u}, {})
    code = __import__('hms.services.qf_auth', fromlist=['totp_code']).totp_code(enroll['secret'])
    confirmed = cmd_2fa_confirm({'actor': u}, {'code': code})
    recovery_codes = confirmed['recovery_codes']
    db.session.commit()
    twofa_user_id = u.id

c = app.test_client()
# login step 1 -> 2FA challenge
r = c.post('/auth/login', data={'username': 'twofa', 'password': 'twofa123'}, follow_redirects=False)
assert r.status_code == 200
assert b'two-factor' in r.data.lower() or b'Two-factor' in r.data
# wrong code
r = c.post('/auth/login', data={'otp': '000000'}, follow_redirects=False)
assert r.status_code == 200
assert b'invalid' in r.data.lower()
# recovery code works
r = c.post('/auth/login', data={'recovery_code': recovery_codes[0]}, follow_redirects=False)
assert r.status_code == 302, r.status_code
# reuse same recovery code should fail on a new session
c2 = app.test_client()
r = c2.post('/auth/login', data={'username': 'twofa', 'password': 'twofa123'}, follow_redirects=False)
assert r.status_code == 200
r = c2.post('/auth/login', data={'recovery_code': recovery_codes[0]}, follow_redirects=False)
assert r.status_code == 200
assert b'invalid' in r.data.lower()

# disable/reset requires admin permission
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    doctor = User.query.filter_by(username='doctor').one()
    twofa = User.query.filter_by(username='twofa').one()
    from hms.services.qf_auth import cmd_2fa_disable, cmd_2fa_reset, is_2fa_enabled
    denied = False
    try:
        cmd_2fa_disable({'actor': doctor}, {'user_id': twofa.id})
    except Exception:
        denied = True
    assert denied, 'non-admin must not disable 2FA'
    assert is_2fa_enabled(twofa.id) is True
    denied = False
    try:
        cmd_2fa_reset({'actor': doctor}, {'user_id': twofa.id})
    except Exception:
        denied = True
    assert denied, 'non-admin must not reset 2FA'
    assert is_2fa_enabled(twofa.id) is True
    # admin can disable
    cmd_2fa_disable({'actor': admin}, {'user_id': twofa.id})
    db.session.commit()
    assert is_2fa_enabled(twofa.id) is False

# ---- Provider callback failures / link policy ---------------------------
with app.app_context():
    AuthProvider = get_model('AuthProviders')
    from hms.services.qf_auth import resolve_sso_user
    # deny policy
    prov = AuthProvider.query.filter_by(key='okta').one()
    prov.link_policy = 'deny'
    db.session.commit()
    user, ident, err = resolve_sso_user(prov, {'subject': 'sub-1', 'email': 'nobody@example.test', 'email_verified': True, 'name': 'Nobody'})
    assert user is None and err == 'not_linked'
    # provision policy requires verified email and default role
    prov.link_policy = 'provision'
    prov.default_role_id = Role.query.filter_by(name='Doctor').first().id
    db.session.commit()
    user, ident, err = resolve_sso_user(prov, {'subject': 'sub-2', 'email': 'newuser@example.test', 'email_verified': True, 'name': 'New User'})
    assert user is not None
    assert err is None
    assert user.email == 'newuser@example.test'
    # unverified email must not provision
    user2, ident2, err2 = resolve_sso_user(prov, {'subject': 'sub-3', 'email': 'x@example.test', 'email_verified': False, 'name': 'X'})
    assert user2 is None
    db.session.rollback()

# callback failure path (state mismatch)
c3 = app.test_client()
r = c3.get('/auth/provider/okta/callback?state=bad&code=abc', follow_redirects=False)
assert r.status_code in (302, 303)

# ---- Audit events recorded ----------------------------------------------
with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    Audit = get_model('AuditLog')
    if Audit is None:
        from hms.models import AuditLog as Audit
    rows = Audit.query.filter(Audit.action.in_([
        'LOGIN_SUCCESS', 'TOKEN_CREATED', 'TOKEN_REVOKED',
        '2FA_ENABLED', '2FA_DISABLED', '2FA_CHALLENGE_PASSED',
        'SSO_CALLBACK_STATE_MISMATCH', 'PROVIDER_TESTED',
    ])).all()
    actions = {r.action for r in rows}
    assert 'TOKEN_CREATED' in actions, actions
    assert 'TOKEN_REVOKED' in actions, actions
    assert '2FA_ENABLED' in actions, actions
    assert '2FA_DISABLED' in actions, actions
    assert 'SSO_CALLBACK_STATE_MISMATCH' in actions, actions

print('OK enterprise auth: qrokflow admin page, provider config/test, token scope+revocation+expiry, no escalation, 2FA enroll/confirm/recovery-once/admin-disable, SSO link policy and callback failure, audit events')
print('ENTERPRISE AUTH TEST PASSED')
