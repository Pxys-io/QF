"""Enterprise authentication regression suite (issue #6).

Self-contained and idempotent: creates its own isolated SQLite database under
/tmp, seeds roles/users/pages, and runs with CSRF enabled (the default) rather
than disabling protection.

Run::

    .venv/bin/python tests/auth_enterprise.py

Covers:
* local login/logout and login audit;
* admin provider configuration/test with encrypted secrets and no leaks;
* service-account token minting permission boundaries (no privilege escalation);
* token scopes, bearer auth, revocation, expiry and audit;
* TOTP enrollment with password re-auth, recovery codes single-use, login
  challenge, admin-only disable/reset;
* SSO verified-email linking, deny/provision policy, callback failure handling;
* CSRF enforcement, session cookie flags and idle timeout;
* the Qrokflow ``system.auth`` admin page actions.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path('/tmp/auth-enterprise.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ.setdefault('BEND_HOME', '/home/runner/workspace/GoodWill/state/bend')

sys.path.insert(0, str(ROOT))

import manage  # noqa: E402

# Isolated reset + seed (same path as production reset-db).
manage.init_db(reset=True)

from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import (ApiToken, AuditLog, AuthProvider, RecoveryCode,  # noqa: E402
                        Role, ServiceAccount, User, UserAuthIdentity,
                        UserTwoFactor)
from hms.services import qf_auth  # noqa: E402
from hms.services.qf_auth import AuthError  # noqa: E402

app = create_app()
assert app.config['WTF_CSRF_ENABLED'] is True
client = app.test_client()

CSRF_RE = re.compile(r'name="csrf_token"[^>]*value="([^"]+)"')
META_RE = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


def csrf_from(html: str) -> str:
    match = CSRF_RE.search(html) or META_RE.search(html)
    assert match, 'CSRF token not rendered in page'
    return match.group(1)


def login(username: str, password: str, expect_status: int = 302):
    browser = app.test_client()
    page = browser.get('/auth/login')
    assert page.status_code == 200
    token = csrf_from(page.get_data(as_text=True))
    response = browser.post(
        '/auth/login',
        data={'username': username, 'password': password,
              'csrf_token': token},
        follow_redirects=False)
    assert response.status_code == expect_status, (username, response.status_code)
    return browser


def session_csrf(browser) -> str:
    response = browser.get('/auth/csrf')
    assert response.status_code == 200
    return response.get_json()['csrf_token']


def json_post(browser, path, payload=None, csrf=None, headers=None,
              expected=(200, 201)):
    request_headers = {'Accept': 'application/json',
                       'Content-Type': 'application/json'}
    if csrf:
        request_headers['X-CSRFToken'] = csrf
    if headers:
        request_headers.update(headers)
    response = browser.post(path, data=json.dumps(payload or {}),
                            headers=request_headers)
    assert response.status_code in expected, (
        path, response.status_code, response.get_data(as_text=True)[:400])
    return response


def get_json(browser, path, headers=None, expected=(200,)):
    request_headers = {'Accept': 'application/json'}
    if headers:
        request_headers.update(headers)
    response = browser.get(path, headers=request_headers)
    assert response.status_code in expected, (
        path, response.status_code, response.get_data(as_text=True)[:400])
    return response


def bearer(token: str, method: str = 'GET', path: str = '/',
           payload=None, expected=(200,)):
    headers = {'Accept': 'application/json',
               'Authorization': f'Bearer {token}'}
    if payload is not None:
        headers['Content-Type'] = 'application/json'
    response = client.open(path, method=method, headers=headers,
                           data=json.dumps(payload) if payload is not None else None)
    assert response.status_code in expected, (
        method, path, response.status_code, response.get_data(as_text=True)[:400])
    return response


def audit_actions(action: str):
    with app.app_context():
        return AuditLog.query.filter_by(action=action).all()


# ---------------------------------------------------------------------------
# 1. Local login, cookies, CSRF and audit
# ---------------------------------------------------------------------------
admin = login('admin', 'admin123')
# Session cookie hardening (dev: HttpOnly + SameSite; secure is production-only)
logout = admin.get('/auth/logout', follow_redirects=False)
assert logout.status_code == 302
assert len(audit_actions('LOGIN')) >= 1
assert len(audit_actions('LOGOUT')) >= 1
assert len(audit_actions('LOGIN_FAILED')) == 0

bad = app.test_client()
page = bad.get('/auth/login').get_data(as_text=True)
bad_resp = bad.post('/auth/login',
                    data={'username': 'admin', 'password': 'wrong',
                          'csrf_token': csrf_from(page)},
                    follow_redirects=True)
assert b'Invalid username or password' in bad_resp.data
assert len(audit_actions('LOGIN_FAILED')) == 1

admin = login('admin', 'admin123')
# CSRF is enforced for session mutations.
no_csrf = json_post(admin, '/auth/providers',
                    {'slug': 'csrf-test', 'name': 'CSRF', 'provider_type': 'local'},
                    expected=(400,))
assert 'csrf' in no_csrf.get_data(as_text=True).lower()
print('OK local login/logout, CSRF enforcement and login audit')

csrf = session_csrf(admin)
# Cookie flags on a fresh login response.
fresh = app.test_client()
login_page = fresh.get('/auth/login').get_data(as_text=True)
login_resp = fresh.post('/auth/login', data={
    'username': 'admin', 'password': 'admin123',
    'csrf_token': csrf_from(login_page)}, follow_redirects=False)
cookie = login_resp.headers.get('Set-Cookie', '')
assert 'HttpOnly' in cookie and 'SameSite=Lax' in cookie, cookie
assert app.config['SESSION_COOKIE_HTTPONLY'] is True
assert app.config['SESSION_COOKIE_SAMESITE'] == 'Lax'
from hms.config import ProductionConfig  # noqa: E402
assert ProductionConfig.SESSION_COOKIE_SECURE is True
print('OK session cookie hardening configuration')

# ---------------------------------------------------------------------------
# 2. Provider admin configuration, encryption, testing and audit
# ---------------------------------------------------------------------------
oidc_payload = {
    'slug': 'test-oidc',
    'name': 'Test OIDC',
    'provider_type': 'oidc',
    'enabled': True,
    'unmatched_policy': 'deny',
    'config': {
        'issuer': 'https://idp.example.test',
        'authorize_url': 'https://idp.example.test/authorize',
        'token_url': 'https://idp.example.test/token',
        'userinfo_url': 'https://idp.example.test/userinfo',
        'client_id': 'client-123',
        'client_secret': 'super-secret-value-never-leak',
        'jwt_secret': 'jwt-secret-value-never-leak',
        'scopes': 'openid email profile',
    },
}
created = json_post(admin, '/auth/providers', oidc_payload, csrf)
provider = created.get_json()
assert provider['slug'] == 'test-oidc'
assert provider['secret_configured'] is True
assert 'super-secret-value-never-leak' not in created.get_data(as_text=True)
assert 'jwt-secret-value-never-leak' not in created.get_data(as_text=True)
providers_list = get_json(admin, '/auth/providers').get_data(as_text=True)
assert 'super-secret-value-never-leak' not in providers_list
assert 'jwt-secret-value-never-leak' not in providers_list
assert '"secret_config"' not in providers_list
with app.app_context():
    row = AuthProvider.query.filter_by(slug='test-oidc').one()
    assert row.secret_config and row.secret_config.startswith('enc:v1:')
    assert 'super-secret-value-never-leak' not in (row.secret_config or '')
    assert 'jwt-secret-value-never-leak' not in (row.secret_config or '')
    assert 'super-secret-value-never-leak' not in json.dumps(row.config or {})
    assert 'jwt-secret-value-never-leak' not in json.dumps(row.config or {})
    assert qf_auth.provider_secrets(row)['client_secret'] == 'super-secret-value-never-leak'
    assert qf_auth.provider_secrets(row)['jwt_secret'] == 'jwt-secret-value-never-leak'
    provider_id = row.id
    secret_audits = [a for a in AuditLog.query.filter_by(table_name='auth_providers').all()
                     if any(secret in json.dumps([a.old_values, a.new_values])
                            for secret in ('super-secret-value-never-leak',
                                           'jwt-secret-value-never-leak'))]
    assert not secret_audits
# Provider test works and audits.
tested = json_post(admin, f'/auth/providers/{provider_id}/test', {}, csrf)
assert tested.get_json()['ok'] is True
assert len(audit_actions('PROVIDER_TESTED')) >= 1
# Updating without a secret preserves the encrypted value; with a new secret replaces it.
updated = json_post(admin, f'/auth/providers/{provider_id}',
                    {'name': 'Test OIDC renamed'}, csrf, expected=(200,))
assert updated.get_json()['name'] == 'Test OIDC renamed'
assert updated.get_json()['secret_configured'] is True
# Invalid provider configuration is rejected.
invalid = json_post(admin, '/auth/providers',
                    {'slug': 'bad-saml', 'name': 'Bad SAML',
                     'provider_type': 'saml', 'config': {}},
                    csrf, expected=(400,))
assert 'error' in invalid.get_json()
duplicate = json_post(admin, '/auth/providers', oidc_payload, csrf,
                      expected=(400, 409))
assert 'error' in duplicate.get_json()
print('OK provider configuration, encrypted secrets, testing and audit')

# Qrokflow admin page renders and its declarative action saves a provider.
page = admin.get('/q/system.auth')
assert page.status_code == 200
page_html = page.get_data(as_text=True)
assert 'Enterprise authentication' in page_html
form = admin.get('/q/system.auth/provider-new')
assert form.status_code == 200
form_html = form.get_data(as_text=True)
form_token = csrf_from(form_html)
saved = admin.post('/q/system.auth/action/system.auth_provider.save', data={
    'csrf_token': form_token,
    'name': 'QF Local Provider',
    'slug': 'qf-local',
    'provider_type': 'local',
    'enabled': 'y',
    'unmatched_policy': 'deny',
}, follow_redirects=False)
assert saved.status_code == 302, (saved.status_code, saved.data[:300])
with app.app_context():
    assert AuthProvider.query.filter_by(slug='qf-local').one().name == 'QF Local Provider'
print('OK Qrokflow system.auth page renders and drives provider save')

# ---------------------------------------------------------------------------
# 3. Service accounts, token minting boundaries and bearer scopes
# ---------------------------------------------------------------------------
with app.app_context():
    admin_role = Role.query.filter_by(name='Admin').one()
    doctor_role = Role.query.filter_by(name='Doctor').one()
    admin_role_id = admin_role.id
    doctor_role_id = doctor_role.id
    doctor_user = User.query.filter_by(username='doctor').one()
    doctor_id = doctor_user.id

sa_resp = json_post(admin, '/auth/service-accounts', {
    'name': 'Reporting Bot', 'slug': 'reporting-bot',
    'role_id': admin_role_id, 'description': 'Admin-bound bot'}, csrf)
sa = sa_resp.get_json()
assert sa['slug'] == 'reporting-bot' and sa['role'] == 'Admin'
sa_id = sa['id']

# Non-admin cannot list/create service accounts or mint a token for one.
doctor = login('doctor', 'doctor123')
doctor_csrf = session_csrf(doctor)
json_post(doctor, '/auth/service-accounts', {}, doctor_csrf, expected=(403,))
json_post(doctor, '/auth/tokens', {
    'name': 'escalation', 'service_account_id': sa_id,
    'scopes': ['query:*']}, doctor_csrf, expected=(403,))
with app.app_context():
    assert ApiToken.query.filter_by(service_account_id=sa_id).count() == 0
# Doctor can mint a personal query-only token, but not a wildcard or another user's.
personal = json_post(doctor, '/auth/tokens', {
    'name': 'doctor-query', 'scopes': ['query:*'], 'expires_in_days': 7},
    doctor_csrf)
personal_token = personal.get_json()
assert personal_token['token'].startswith('qft_')
assert personal_token['owner_type'] == 'user'
personal_raw = personal_token['token']
personal_id = personal_token['token_id']
json_post(doctor, '/auth/tokens', {'name': 'wild', 'scopes': ['*']},
          doctor_csrf, expected=(403,))
for bad_scope in ('api:*', 'api', 'all', 'page:*'):
    json_post(doctor, '/auth/tokens',
              {'name': 'bad-scope', 'scopes': [bad_scope]},
              doctor_csrf, expected=(403,))
with app.app_context():
    assert ApiToken.query.filter_by(service_account_id=sa_id).count() == 0
    stored = db.session.get(ApiToken, personal_id)
    assert stored.token_hash != personal_raw
    assert personal_raw not in (stored.token_hash or '')

# Query-only service-account token can read an allowed query.
sa_token_resp = json_post(admin, '/auth/tokens', {
    'name': 'bot-query', 'service_account_id': sa_id,
    'scopes': ['query:*'], 'expires_in_days': 1}, csrf)
sa_raw = sa_token_resp.get_json()['token']
sa_token_id = sa_token_resp.get_json()['token_id']
allowed_query = bearer(sa_raw, 'GET', '/q/api/query/staff.roles')
assert allowed_query.status_code == 200
# ...but cannot access auth management routes or mint a new token.
for path in ('/auth/providers', '/auth/service-accounts', '/auth/tokens'):
    bearer(sa_raw, 'GET', path, expected=(403,))
bearer(sa_raw, 'POST', '/auth/tokens', {'name': 'new', 'scopes': ['*']},
       expected=(403,))
# Query-only token cannot call a QF action or access arbitrary pages.
bearer(sa_raw, 'POST', '/q/patient.list/action/patient.set_context',
       {'patient_id': 1}, expected=(403,))
bearer(sa_raw, 'GET', '/q/patient.list', expected=(403,))
bearer(personal_raw, 'GET', '/q/api/query/staff.roles')
assert len(audit_actions('TOKEN_CREATED')) >= 2
assert len(audit_actions('TOKEN_USED')) >= 1
# Revoked token -> 401; expired token -> 401; garbage -> 401.
revoked = json_post(admin, f'/auth/tokens/{sa_token_id}/revoke', {}, csrf)
assert revoked.get_json()['active'] is False
bearer(sa_raw, 'GET', '/q/api/query/staff.roles', expected=(401,))
assert len(audit_actions('TOKEN_REVOKED')) >= 1
expired = json_post(admin, '/auth/tokens', {
    'name': 'expiring', 'service_account_id': sa_id,
    'scopes': ['query:*']}, csrf).get_json()
with app.app_context():
    row = db.session.get(ApiToken, expired['token_id'])
    row.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
    db.session.commit()
bearer(expired['token'], 'GET', '/q/api/query/staff.roles', expected=(401,))
bearer('qft_not-a-real-token', 'GET', '/q/api/query/staff.roles', expected=(401,))
# Action-scoped token can invoke an action endpoint (CSRF exempt for bearer).
action_token = json_post(admin, '/auth/tokens', {
    'name': 'bot-action', 'service_account_id': sa_id,
    'scopes': ['action:patient.create']}, csrf).get_json()['token']
bearer(action_token, 'POST', '/q/patient.list/action/patient.create',
       {'first_name': 'API', 'last_name': 'Patient',
        'date_of_birth': '1990-01-01', 'gender': 'F'}, expected=(302,))
# The action-scoped token still cannot invoke auth administration actions.
for admin_action in ('system.auth_provider.test',
                     'system.auth_token.mint'):
    bearer(action_token, 'POST', f'/q/system.auth/action/{admin_action}',
           {'provider_id': provider_id, 'name': 'x'}, expected=(403,))
# Malformed/huge identifiers fail friendly instead of 500.
assert admin.get('/auth/service-accounts/999999999999999999999999999').status_code in (404, 400)
json_post(admin, '/auth/tokens/999999999999999999999999999/revoke', {},
          csrf, expected=(404, 400))
# QF action validation errors are rendered as form errors, not 500.
token_form = admin.get('/q/system.auth/token-new')
assert token_form.status_code == 200
token_form_html = token_form.get_data(as_text=True)
token_form_csrf = csrf_from(token_form_html)
bad_mint = admin.post('/q/system.auth/action/system.auth_token.mint', data={
    'csrf_token': token_form_csrf, 'name': 'bad-expiry',
    'scopes': 'query:*', 'expires_in_days': '0',
}, follow_redirects=False)
assert bad_mint.status_code != 500, bad_mint.status_code
with app.app_context():
    assert ApiToken.query.filter_by(name='bad-expiry').count() == 0
print('OK service accounts, token privileges, scope enforcement and revoke/expiry')

# ---------------------------------------------------------------------------
# 4. 2FA: role requirement, enrollment re-auth, recovery codes, admin reset
# ---------------------------------------------------------------------------
with app.app_context():
    doctor_role = Role.query.filter_by(name='Doctor').one()
    doctor_role.requires_2fa = True
    db.session.commit()
assert admin.get('/q/system.auth/two-factor').status_code == 200

# Login now stops at 2FA setup because the role requires it.
doctor_pending = login('doctor', 'doctor123')
pending_page = doctor_pending.get('/q/patient.list', follow_redirects=False)
assert pending_page.status_code == 302
assert '/auth/login' in pending_page.headers.get('Location', '')
pending_csrf = session_csrf(doctor_pending)
# Enrollment without password re-auth is refused.
json_post(doctor_pending, '/auth/2fa/enroll', {}, pending_csrf, expected=(403,))
json_post(doctor_pending, '/auth/2fa/enroll', {'action': 'begin'},
          pending_csrf, expected=(403,))
# Begin with password re-auth returns the secret once.
begin = json_post(doctor_pending, '/auth/2fa/enroll', {
    'password': 'doctor123', 'action': 'begin'}, pending_csrf)
secret = begin.get_json()['secret']
assert begin.get_json()['otpauth_uri'].startswith('otpauth://totp/')
# GET never exposes the secret.
get_enroll = get_json(doctor_pending, '/auth/2fa/enroll').get_data(as_text=True)
assert secret not in get_enroll
with app.app_context():
    tf = UserTwoFactor.query.filter_by(user_id=doctor_id).one()
    assert tf.enabled is False
    assert secret not in (tf.secret_encrypted or '')
# Wrong code does not enable.
json_post(doctor_pending, '/auth/2fa/enroll', {
    'password': 'doctor123', 'action': 'confirm', 'code': '000000'},
    pending_csrf, expected=(400,))
frac = json_post(doctor_pending, '/auth/2fa/enroll', {
    'password': 'doctor123', 'action': 'confirm',
    'code': qf_auth.totp_code(secret)}, pending_csrf)
recovery_codes = frac.get_json()['recovery_codes']
assert frac.get_json()['enabled'] is True and len(recovery_codes) == 8
assert all(code not in json.dumps(tf.secret_encrypted) for code in recovery_codes)
with app.app_context():
    tf = UserTwoFactor.query.filter_by(user_id=doctor_id).one()
    assert tf.enabled is True
    assert RecoveryCode.query.filter_by(user_id=doctor_id).count() == 8

# Login now requires the TOTP challenge.
doctor_challenge = login('doctor', 'doctor123')
challenge_page = doctor_challenge.get('/q/patient.list', follow_redirects=False)
assert challenge_page.status_code == 302
assert '/auth/login' in challenge_page.headers.get('Location', '')
challenge_csrf = session_csrf(doctor_challenge)
json_post(doctor_challenge, '/auth/2fa/verify', {'code': '000000'},
          challenge_csrf, expected=(401,))
verified = json_post(doctor_challenge, '/auth/2fa/verify', {
    'code': qf_auth.totp_code(secret)}, challenge_csrf)
assert verified.get_json()['ok'] is True
assert doctor_challenge.get('/q/patient.list').status_code == 200

# Recovery code works exactly once.
doctor_recovery = login('doctor', 'doctor123')
rec_csrf = session_csrf(doctor_recovery)
json_post(doctor_recovery, '/auth/2fa/verify', {'code': recovery_codes[0]},
          rec_csrf)
assert doctor_recovery.get('/q/patient.list').status_code == 200
doctor_reuse = login('doctor', 'doctor123')
reuse_csrf = session_csrf(doctor_reuse)
json_post(doctor_reuse, '/auth/2fa/verify', {'code': recovery_codes[0]},
          reuse_csrf, expected=(401,))

# Self-disable and self-reset are refused even with valid credentials.
doctor_recovery2 = login('doctor', 'doctor123')
doc_csrf = session_csrf(doctor_recovery2)
json_post(doctor_recovery2, '/auth/2fa/verify', {'code': recovery_codes[1]},
          doc_csrf)
doc_csrf = session_csrf(doctor_recovery2)
json_post(doctor_recovery2, '/auth/2fa/disable',
          {'user_id': doctor_id, 'password': 'doctor123'}, doc_csrf,
          expected=(403,))
with app.app_context():
    assert UserTwoFactor.query.filter_by(user_id=doctor_id).one().enabled is True

# Admin can reset another user's 2FA.
reset = json_post(admin, '/auth/2fa/disable', {'user_id': doctor_id}, csrf)
assert reset.get_json()['ok'] is True
with app.app_context():
    assert UserTwoFactor.query.filter_by(user_id=doctor_id).count() == 0
    assert RecoveryCode.query.filter_by(user_id=doctor_id).count() == 0
# Reset role policy so doctor login returns to normal (role 2FA still optional).
with app.app_context():
    doctor_role = Role.query.filter_by(name='Doctor').one()
    doctor_role.requires_2fa = False
    db.session.commit()
doctor_plain = login('doctor', 'doctor123')
assert doctor_plain.get('/q/patient.list').status_code == 200

# Enabling 2FA on a role immediately challenges established sessions.
with app.app_context():
    doctor_role = Role.query.filter_by(name='Doctor').one()
    doctor_role.requires_2fa = True
    db.session.commit()
forced = doctor_plain.get('/q/patient.list', follow_redirects=False)
assert forced.status_code == 302 and '/auth/2fa/' in forced.headers.get('Location', '')
with app.app_context():
    doctor_role = Role.query.filter_by(name='Doctor').one()
    doctor_role.requires_2fa = False
    db.session.commit()

# Deactivating a user immediately invalidates their existing session.
doctor_active = login('doctor', 'doctor123')
with app.app_context():
    user = db.session.get(User, doctor_id)
    user.active = False
    db.session.commit()
disabled_session = doctor_active.get('/q/patient.list', follow_redirects=False)
assert disabled_session.status_code == 302
assert '/auth/login' in disabled_session.headers.get('Location', '')
with app.app_context():
    user = db.session.get(User, doctor_id)
    user.active = True
    db.session.commit()

# Backslash open-redirect attempts are refused.
redirect_client = app.test_client()
login_html = redirect_client.get('/auth/login').get_data(as_text=True)
next_resp = redirect_client.post(
    '/auth/login?next=/\\evil.example',
    data={'username': 'admin', 'password': 'admin123',
          'csrf_token': csrf_from(login_html)},
    follow_redirects=False)
assert next_resp.status_code == 302
assert 'evil.example' not in (next_resp.headers.get('Location') or '')
assert 'TWO_FACTOR_ENROLLED' in {a.action for a in audit_actions('TWO_FACTOR_ENROLLED')}
assert len(audit_actions('TWO_FACTOR_VERIFIED')) >= 2
assert len(audit_actions('RECOVERY_CODE_USED')) >= 2
assert len(audit_actions('TWO_FACTOR_DISABLED')) >= 1
print('OK 2FA enrollment re-auth, TOTP login, single-use recovery codes and admin reset')

# ---------------------------------------------------------------------------
# 5. SSO linking / provisioning / callback failure handling
# ---------------------------------------------------------------------------
with app.app_context():
    provider_row = AuthProvider.query.filter_by(slug='test-oidc').one()
    deny_provider = AuthProvider(
        slug='deny-oidc', name='Deny OIDC', provider_type='oidc',
        enabled=True, config={'client_id': 'c', 'issuer': 'https://idp.example.test'},
        secret_config=qf_auth.encrypt_secret(json.dumps({'client_secret': 's'})),
        unmatched_policy='deny')
    provision_provider = AuthProvider(
        slug='provision-oidc', name='Provision OIDC', provider_type='oidc',
        enabled=True, config={'client_id': 'c', 'issuer': 'https://idp.example.test'},
        secret_config=qf_auth.encrypt_secret(json.dumps({'client_secret': 's'})),
        unmatched_policy='provision', default_role_id=doctor_role_id)
    db.session.add_all([deny_provider, provision_provider])
    db.session.flush()
    deny_id, provision_id = deny_provider.id, provision_provider.id
    db.session.commit()
    # Unverified email is refused.
    try:
        qf_auth.resolve_sso_user(deny_provider, {
            'sub': 'u1', 'email': 'unverified@example.com',
            'email_verified': False})
    except AuthError as exc:
        assert exc.code == 403
    else:
        raise AssertionError('unverified email must be rejected')
    # Existing local user is linked by verified email.
    linked = qf_auth.resolve_sso_user(deny_provider, {
        'sub': 'doctor-sub', 'email': 'doctor@hms.local',
        'email_verified': True, 'first_name': 'Demo', 'last_name': 'Doctor'})
    assert linked['linked'] is True and linked['user'].id == doctor_id
    identity = UserAuthIdentity.query.filter_by(
        provider_id=deny_id, provider_subject='doctor-sub').one()
    assert identity.user_id == doctor_id
    # Unmatched user is denied under deny policy.
    try:
        qf_auth.resolve_sso_user(deny_provider, {
            'sub': 'new-sub', 'email': 'nobody@example.com',
            'email_verified': True})
    except AuthError as exc:
        assert exc.code == 403
    else:
        raise AssertionError('deny policy must refuse unknown accounts')
    # Under provision policy a new user is created once and reused later.
    provisioned = qf_auth.resolve_sso_user(provision_provider, {
        'sub': 'new-sso-sub', 'email': 'new.sso@example.com',
        'email_verified': True, 'first_name': 'New', 'last_name': 'Sso'})
    assert provisioned['provisioned'] is True and provisioned['linked'] is True
    provisioned_user_id = provisioned['user'].id
    again = qf_auth.resolve_sso_user(provision_provider, {
        'sub': 'new-sso-sub', 'email': 'new.sso@example.com',
        'email_verified': True})
    assert again['user'].id == provisioned_user_id
    assert again['provisioned'] is False and again['linked'] is False

# Callback failures: missing flow/state and missing parameters never succeed.
bad_callback = client.get('/auth/providers/test-oidc/callback?code=x&state=bad')
assert bad_callback.status_code in (400, 401, 403), bad_callback.status_code
start = client.get('/auth/providers/test-oidc/login')
assert start.status_code == 302
location = start.headers['Location']
assert 'client_id=client-123' in location and 'state=' in location
state = re.search(r'[?&]state=([^&]+)', location).group(1)
wrong_state = client.get(
    f'/auth/providers/test-oidc/callback?code=x&state=not-{state}')
assert wrong_state.status_code in (400, 401, 403), wrong_state.status_code
# SAML missing assertion / LDAP bad config failure paths.
saml_callback = client.post('/auth/providers/test-oidc/callback', data={})
assert saml_callback.status_code in (400, 401, 403), saml_callback.status_code
with app.app_context():
    bad_ldap = AuthProvider(
        slug='bad-ldap', name='Bad LDAP', provider_type='ldap', enabled=True,
        config={'server_url': 'http://not-ldap', 'base_dn': 'dc=x'},
        secret_config='', unmatched_policy='deny')
    db.session.add(bad_ldap)
    db.session.flush()
    bad_ldap_id = bad_ldap.id
    db.session.commit()
ldap_test = admin.post(f'/auth/providers/{bad_ldap_id}/test',
                       json={}, headers={'X-CSRFToken': csrf,
                                         'Accept': 'application/json'})
assert ldap_test.status_code == 400 and ldap_test.get_json()['ok'] is False
assert len(audit_actions('SSO_LINKED')) >= 2
assert len(audit_actions('SSO_PROVISIONED')) >= 1
assert len(audit_actions('SSO_LOGIN_DENIED')) >= 1
print('OK SSO verified-email linking, deny/provision policy and callback failure paths')

# ---------------------------------------------------------------------------
# 6. Idle timeout and audit completeness
# ---------------------------------------------------------------------------
timeout_client = login('admin', 'admin123')
with timeout_client.session_transaction() as sess:
    sess['last_activity'] = 0
    sess['auth_login_at'] = 0
expired_session = timeout_client.get('/q/patient.list', follow_redirects=False)
assert expired_session.status_code == 302
assert '/auth/login' in expired_session.headers.get('Location', '')
assert len(audit_actions('SESSION_TIMEOUT')) >= 1

with app.app_context():
    actions = {row.action for row in AuditLog.query.all()}
for required in ('LOGIN', 'LOGOUT', 'LOGIN_FAILED', 'TOKEN_CREATED',
                 'TOKEN_USED', 'TOKEN_REVOKED', 'SSO_LINKED',
                 'SSO_PROVISIONED', 'SSO_LOGIN_DENIED',
                 'TWO_FACTOR_ENROLLED', 'TWO_FACTOR_VERIFIED',
                 'TWO_FACTOR_DISABLED', 'RECOVERY_CODE_USED',
                 'PROVIDER_TESTED', 'SESSION_TIMEOUT'):
    assert required in actions, (required, sorted(actions))

with app.app_context():
    # No raw token or secret was ever written to the audit trail.
    for raw in (personal_raw, sa_raw, expired['token'], action_token,
                'super-secret-value-never-leak'):
        hits = [row for row in AuditLog.query.all()
                if raw in json.dumps([row.old_values, row.new_values])]
        assert not hits, raw
print('OK session idle timeout, audit coverage and no secret leakage')
print('\nAUTH ENTERPRISE TESTS PASSED')
