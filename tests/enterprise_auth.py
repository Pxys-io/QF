"""Targeted enterprise auth regressions (P0.2 / issue #6).

Covers: DB-backed token auth, revoked/expired => 401, scope denial on real
query/command endpoints, 2FA enrollment+confirm+login+recovery-once+admin-disable,
provider callback failure safety, audit logging, and existing session login.
"""
import os, sys, tempfile
from datetime import datetime, timedelta

# isolated DB
_db = tempfile.NamedTemporaryFile(prefix='qf-ent-auth-', suffix='.db', delete=False)
_db.close()
os.environ['DATABASE_URL'] = 'sqlite:///' + _db.name
os.environ.setdefault('QF_AUTO_MIGRATE', '1')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app
from hms.extensions import db
from hms.models import User, Role
from werkzeug.security import generate_password_hash
from hms.services.pages import sync_pages

app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

with app.app_context():
    db.create_all()
    # minimal seed
    admin_role = Role(name='Admin', permissions={'manage_system': True, 'manage_users': True, 'manage_data': True, 'view_dashboard': True}, is_system_role=True)
    db.session.add(admin_role)
    db.session.flush()
    admin = User(username='admin', email='admin@example.com', password_hash=generate_password_hash('admin123'),
                 first_name='Admin', last_name='User', role_id=admin_role.id, active=True)
    db.session.add(admin)
    doc_role = Role(name='Doctor', permissions={'view_dashboard': True})
    db.session.add(doc_role)
    db.session.flush()
    doctor = User(username='doctor', email='doctor@example.com', password_hash=generate_password_hash('doctor123'),
                  first_name='Doc', last_name='Tor', role_id=doc_role.id, active=True)
    db.session.add(doctor)
    db.session.commit()
    sync_pages(actor_id=admin.id)
    db.session.commit()

client = app.test_client()

def login(username, password):
    return client.post('/auth/login', data={'username': username, 'password': password}, follow_redirects=False)

# --- existing session login still works ---
r = login('admin', 'admin123')
assert r.status_code == 302, r.status_code
r = client.get('/q/system.auth', follow_redirects=False)
assert r.status_code == 200, ('admin can open QF auth page', r.status_code, r.location)
body = r.get_data(as_text=True)
assert 'Enterprise auth' in body
print('OK existing session login works and QF auth page renders')

# --- service account / token creation (default no-scope denied) ---
with app.app_context():
    admin = User.query.filter_by(username='admin').first()
    doctor = User.query.filter_by(username='doctor').first()
    ctx = {'actor': admin}
    from hms.services.qf_auth import cmd_auth_service_account_save, cmd_auth_token_create, cmd_auth_token_revoke, cmd_auth_policy_save
    from hms.services.qf_auth import cmd_auth_provider_save, cmd_auth_provider_test, cmd_auth_2fa_manage
    sa = cmd_auth_service_account_save(ctx, {'name':'ci-bot','role_id': admin.role_id,'is_active':True,'description':'CI'})
    assert sa['service_account_id']

    # non-admin cannot create wildcard scope
    try:
        cmd_auth_token_create({'actor': doctor}, {'name':'bad','scopes':'*'})
        raise AssertionError('wildcard must require admin')
    except Exception as e:
        assert 'admin' in str(e).lower() or 'permission' in str(e).lower()
    print('OK non-admin cannot mint wildcard token')

    # create token with NO scopes -> should deny
    noscope = cmd_auth_token_create(ctx, {'name':'noscope','scopes':'','service_account_id': sa['service_account_id']})
    # grab plaintext from session
    from flask import session as flask_session
    # we cannot access session here; instead create via direct helper
    from hms.services.qf_auth import _new_token, _model
    raw, prefix, token_hash = _new_token()
    PAT = _model('PersonalAccessTokens')
    row = PAT(name='noscope2', token_prefix=prefix, token_hash=token_hash,
              service_account_id=sa['service_account_id'], scopes=[], created_by=admin.id,
              created_at=datetime.utcnow())
    db.session.add(row); db.session.commit()
    noscope_raw = raw
    noscope_id = row.id

    # scoped token allowed for specific query only
    raw2, prefix2, hash2 = _new_token()
    scoped = PAT(name='scoped', token_prefix=prefix2, token_hash=hash2,
                 service_account_id=sa['service_account_id'],
                 scopes=['query:auth.providers'], created_by=admin.id,
                 created_at=datetime.utcnow())
    db.session.add(scoped); db.session.commit()
    scoped_raw = raw2
    scoped_id = scoped.id

    # expired token
    raw3, prefix3, hash3 = _new_token()
    expired = PAT(name='expired', token_prefix=prefix3, token_hash=hash3,
                  user_id=admin.id, scopes=['query:auth.providers'], created_by=admin.id,
                  expires_at=datetime.utcnow() - timedelta(hours=1), created_at=datetime.utcnow())
    db.session.add(expired); db.session.commit()
    expired_raw = raw3

    # revoked token
    raw4, prefix4, hash4 = _new_token()
    revoked = PAT(name='revoked', token_prefix=prefix4, token_hash=hash4,
                  user_id=admin.id, scopes=['query:auth.providers'], created_by=admin.id,
                  revoked_at=datetime.utcnow(), created_at=datetime.utcnow())
    db.session.add(revoked); db.session.commit()
    revoked_raw = raw4

print('OK tokens created')

# Expose the specific queries/commands needed for token-scope tests.
with app.app_context():
    from hms.services import qf_api
    from hms.services.pages import load_page_file
    qf_api.register_api_runtime()
    qf_api.enable_query('auth.providers')
    # load real command spec for a permitted-command test
    page = load_page_file('hms/pages/definitions/system_auth.yaml')
    cmd_spec = (page.get('commands') or {}).get('auth.policy.save')
    qf_api.enable_command('auth.policy.save', spec=cmd_spec)

# Use a fresh client for bearer-token checks (no session)
api = app.test_client()

# no-scope token denied on query endpoint
r = api.get('/api/queries/auth.providers', headers={'Authorization': f'Bearer {noscope_raw}'})
assert r.status_code in (401, 403), ('no-scope token must be denied', r.status_code, r.get_data(as_text=True))
print('OK no-scope token denied', r.status_code)

# scoped token allowed for permitted query
r = api.get('/api/queries/auth.providers', headers={'Authorization': f'Bearer {scoped_raw}'})
assert r.status_code == 200, ('scoped token should access permitted query', r.status_code, r.get_data(as_text=True))
print('OK scoped token can access permitted query')

# scoped token denied for non-permitted command endpoint
r = api.post('/api/commands/auth.policy.save', json={'tenant_key':'default'}, headers={'Authorization': f'Bearer {scoped_raw}'})
assert r.status_code in (401, 403), ('scoped token must not access other command', r.status_code, r.get_data(as_text=True))
print('OK scoped token denied for non-permitted command', r.status_code)

# expired/revoked => 401
r = api.get('/api/queries/auth.providers', headers={'Authorization': f'Bearer {expired_raw}'})
assert r.status_code == 401, ('expired token must be 401', r.status_code)
r = api.get('/api/queries/auth.providers', headers={'Authorization': f'Bearer {revoked_raw}'})
assert r.status_code == 401, ('revoked token must be 401', r.status_code)
print('OK expired/revoked tokens return 401')

# --- 2FA flow ---
with app.app_context():
    from hms.services.qf_auth import cmd_auth_2fa_manage, verify_totp, _get_two_factor, _decrypt_secret, totp_code
    admin = User.query.filter_by(username='admin').first()
    doctor = User.query.filter_by(username='doctor').first()
    # doctor enrolls self
    # simulate session for pending setup by calling through flask test request context
# 2FA via HTTP (uses session for enrollment state)
# login as doctor
c2 = app.test_client()
r = c2.post('/auth/login', data={'username':'doctor','password':'doctor123'}, follow_redirects=False)
assert r.status_code == 302

# enroll
r = c2.post('/q/system.auth/action/auth.2fa.manage', data={
    'operation': 'enroll',
    'target_user_id': '',
    'otp_code': '',
}, follow_redirects=False)
# action endpoint may redirect
assert r.status_code in (302, 200), ('enroll action', r.status_code)

# read pending secret from session
with c2.session_transaction() as sess:
    setup = sess.get('qf_2fa_setup') or {}
    # find doctor's entry
    doc_id = None
    # get from DB
with app.app_context():
    doctor = User.query.filter_by(username='doctor').first()
    doc_id = doctor.id
with c2.session_transaction() as sess:
    setup = (sess.get('qf_2fa_setup') or {}).get(str(doc_id)) or {}
    secret = setup.get('secret')
assert secret, ('secret should be in session', setup)
print('OK 2FA enroll generated secret')

# confirm with valid TOTP
from hms.services.qf_auth import totp_code as _totp
code = _totp(secret)
r = c2.post('/q/system.auth/action/auth.2fa.manage', data={
    'operation': 'confirm',
    'target_user_id': str(doc_id),
    'otp_code': code,
}, follow_redirects=False)
assert r.status_code in (302, 200), ('confirm action', r.status_code)

# verify enabled and recovery codes shown once
with app.app_context():
    from hms.services.qf_auth import _get_two_factor
    from hms.services.qf_models import get_model
    row = _get_two_factor(doc_id)
    assert row and row.enabled, '2FA must be enabled'
    Recovery = get_model('UserRecoveryCodes')
    codes = Recovery.query.filter_by(user_id=doc_id).all()
    assert len(codes) == 8
    unused = [c for c in codes if c.used_at is None]
    assert len(unused) == 8
print('OK 2FA confirm enabled and recovery codes stored (hashed)')

# login now requires 2FA
c3 = app.test_client()
r = c3.post('/auth/login', data={'username':'doctor','password':'doctor123'}, follow_redirects=False)
assert r.status_code == 200, ('should show 2FA challenge, not redirect', r.status_code)
body = r.get_data(as_text=True)
assert 'Two-factor' in body or 'otp_code' in body

# wrong code fails
r = c3.post('/auth/login', data={'otp_code': '000000'}, follow_redirects=False)
assert r.status_code == 200
assert 'Invalid' in r.get_data(as_text=True)

# correct code logs in
good = _totp(secret)
r = c3.post('/auth/login', data={'otp_code': good}, follow_redirects=False)
assert r.status_code == 302, ('2fa login should redirect', r.status_code, r.get_data(as_text=True)[:200])
print('OK 2FA login challenge works')

# recovery code works once
# need a fresh pending login
with app.app_context():
    from hms.services.qf_models import get_model
    Recovery = get_model('UserRecoveryCodes')
    # get a raw code by generating a known one? we don't have plaintext. create a known one.
    from hms.services.qf_auth import _hash_recovery_code
    RecoveryCode = get_model('UserRecoveryCodes')
    known = 'abcde-12345'
    rc = RecoveryCode(user_id=doc_id, code_hash=_hash_recovery_code(known), created_at=datetime.utcnow())
    db.session.add(rc); db.session.commit()

c4 = app.test_client()
r = c4.post('/auth/login', data={'username':'doctor','password':'doctor123'}, follow_redirects=False)
assert r.status_code == 200
r = c4.post('/auth/login', data={'otp_code': known}, follow_redirects=False)
assert r.status_code == 302, ('recovery code should login', r.status_code)
# reuse fails
c5 = app.test_client()
r = c5.post('/auth/login', data={'username':'doctor','password':'doctor123'}, follow_redirects=False)
assert r.status_code == 200
r = c5.post('/auth/login', data={'otp_code': known}, follow_redirects=False)
assert r.status_code == 200, ('reused recovery code must fail', r.status_code)
print('OK recovery code works once')

# admin disable requires admin permission (command enforces)
with app.app_context():
    from hms.services.qf_auth import cmd_auth_2fa_manage
    admin = User.query.filter_by(username='admin').first()
    doctor = User.query.filter_by(username='doctor').first()
    # doctor cannot disable other? (self disable also requires admin per our impl)
    try:
        cmd_auth_2fa_manage({'actor': doctor}, {'operation':'disable','target_user_id': doc_id})
        raise AssertionError('non-admin disable should fail')
    except Exception as e:
        assert 'permission' in str(e).lower() or 'admin' in str(e).lower()
    # admin can disable
    res = cmd_auth_2fa_manage({'actor': admin}, {'operation':'disable','target_user_id': doc_id})
    assert res.get('disabled') is True
    row = _get_two_factor(doc_id)
    assert row is None
print('OK admin-gated disable enforced')

# --- provider callback failure safe / no raw exception leakage ---
c6 = app.test_client()
r = c6.get('/auth/sso/nope/callback?code=x&state=y', follow_redirects=False)
assert r.status_code in (302, 400)
# should redirect to login with generic message, not leak stack
if r.status_code == 302:
    # follow to see flash
    r2 = c6.get('/auth/login')
    body = r2.get_data(as_text=True)
    assert 'Traceback' not in body
    assert 'SSO sign-in failed' in body or 'Contact an administrator' in body
print('OK SSO callback failure is safe/generic')

# --- provider save does not expose secrets ---
with app.app_context():
    from hms.services.qf_auth import cmd_auth_provider_save, q_auth_provider_form
    admin = User.query.filter_by(username='admin').first()
    ctx = {'actor': admin}
    saved = cmd_auth_provider_save(ctx, {
        'name':'Google','key':'google','provider_type':'oidc','enabled':True,
        'match_policy':'deny','issuer_url':'https://accounts.google.com',
        'client_id':'cid','client_secret':'super-secret','redirect_uri':'https://example.com/cb','scopes':'openid email profile'
    })
    form = q_auth_provider_form(ctx, {'provider_id': saved['provider_id']})
    assert form['client_secret'] == ''
    assert form['client_id'] == 'cid'
    assert 'super-secret' not in str(form)
    # audit exists
    from hms.services.qf_models import get_model
    Audit = get_model('AuditLog') or get_model('AuditLogs')
    logs = Audit.query.filter_by(table_name='auth_providers').all()
    assert any(l.action in ('CREATE','UPDATE','TEST') for l in logs)
    assert not any('super-secret' in str((l.new_values or {})) for l in logs)
print('OK provider secrets redacted and audit logged')

# --- 2FA required by role policy blocks login until enrolled ---
with app.app_context():
    from hms.services.qf_auth import cmd_auth_policy_save
    from hms.services.qf_models import get_model
    admin = User.query.filter_by(username='admin').first()
    doctor = User.query.filter_by(username='doctor').first()
    # ensure doctor has no 2fa
    # create policy requiring 2FA for doctor role
    AuthPolicies = get_model('AuthPolicies')
    p = AuthPolicies(tenant_key='default', role_id=doctor.role_id, require_2fa=True,
                     session_idle_minutes=30, session_absolute_hours=12)
    db.session.add(p); db.session.commit()

c7 = app.test_client()
r = c7.post('/auth/login', data={'username':'doctor','password':'doctor123'}, follow_redirects=False)
# should NOT be logged in; should show error
assert r.status_code == 200
body = r.get_data(as_text=True)
assert 'Two-factor authentication is required' in body
# ensure not authenticated
r2 = c7.get('/q/system.auth', follow_redirects=False)
assert r2.status_code in (302, 401)
print('OK role 2FA policy blocks unenrolled user')

print('ALL ENTERPRISE AUTH TESTS PASSED')
