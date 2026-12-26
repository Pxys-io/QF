"""Enterprise auth helpers: tokens, 2FA, providers, SSO."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import string
from datetime import datetime, timedelta

from hms.extensions import db
from hms.models import (User, Role, ApiToken, ServiceAccount, UserTwoFactor,
                        RecoveryCode, AuthProvider, UserAuthIdentity)
from hms.utils import log_audit_event
from hms.services.crypto import encrypt, decrypt


# ---------- API tokens ----------

def hash_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_token():
    return 'qf_' + secrets.token_urlsafe(40)


def create_api_token(name, scopes=None, user_id=None, service_account_id=None,
                     expires_in_days=None, created_by=None):
    raw = generate_token()
    token = ApiToken(
        name=name,
        token_hash=hash_token(raw),
        scopes=list(scopes or []),
        user_id=user_id,
        service_account_id=service_account_id,
        expires_at=(datetime.utcnow() + timedelta(days=expires_in_days)
                    if expires_in_days else None),
        created_by=created_by,
    )
    db.session.add(token)
    db.session.commit()
    log_audit_event('api_tokens', token.id, 'CREATE', new_values={
        'name': name, 'scopes': scopes, 'user_id': user_id,
        'service_account_id': service_account_id}, user_id=created_by)
    return token, raw


def verify_api_token(raw):
    if not raw:
        return None
    th = hash_token(raw)
    token = ApiToken.query.filter_by(token_hash=th).first()
    if token is None:
        return None
    if token.revoked_at is not None:
        return None
    if token.expires_at is not None and token.expires_at < datetime.utcnow():
        return None
    # resolve principal
    if token.user_id:
        principal = db.session.get(User, token.user_id)
    elif token.service_account_id:
        principal = db.session.get(ServiceAccount, token.service_account_id)
    else:
        principal = None
    if principal is None:
        return None
    if hasattr(principal, 'is_active') and not principal.is_active:
        return None
    if hasattr(principal, 'active') and not principal.active:
        return None
    token.last_used_at = datetime.utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    try:
        log_audit_event('api_tokens', token.id, 'USE', new_values={'scopes': token.scopes},
                        user_id=(token.user_id or None))
    except Exception:
        pass
    # attach token metadata
    principal._api_token = token
    principal._auth_method = 'token'
    principal._token_scopes = token.scopes or []
    return principal


def revoke_api_token(token_id, actor_id=None):
    token = db.session.get(ApiToken, token_id)
    if token is None:
        return False
    token.revoked_at = datetime.utcnow()
    db.session.commit()
    log_audit_event('api_tokens', token.id, 'REVOKE', user_id=actor_id)
    return True


def token_has_scope(scopes, required):
    scopes = scopes or []
    req = required or ''
    req_name = req.split(':')[-1] if ':' in req else req
    for s in scopes:
        s = str(s).strip()
        if s in ('*', 'all', 'admin', 'full'):
            return True
        if s == req or s == req_name:
            return True
        if ':' in s:
            ns, val = s.split(':', 1)
            if ':' in req:
                rns, rval = req.split(':', 1)
            else:
                rns, rval = '', req
            if ns in ('*', rns, '') and val in ('*', 'all', rval, req_name):
                return True
        # bare kind grants
        if s.lower() in ('read', 'write', 'query', 'action', 'read:*'):
            if req.startswith(s.lower()):
                return True
    return False


# ---------- 2FA / TOTP ----------

def get_or_create_two_factor(user_id):
    tf = UserTwoFactor.query.filter_by(user_id=user_id).first()
    if tf is None:
        import pyotp
        secret = pyotp.random_base32()
        tf = UserTwoFactor(user_id=user_id, secret_blob=encrypt(secret), enabled=False)
        db.session.add(tf)
        db.session.commit()
    return tf


def get_totp_secret(tf):
    return decrypt(tf.secret_blob)


def generate_recovery_codes(user_id, count=10):
    # remove existing unused? keep; generate new batch
    codes = []
    for _ in range(count):
        code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(10))
        code = code[:5] + '-' + code[5:]
        codes.append(code)
        rc = RecoveryCode(user_id=user_id, code_hash=hashlib.sha256(code.encode()).hexdigest())
        db.session.add(rc)
    db.session.commit()
    return codes


def verify_totp(user_id, code):
    tf = UserTwoFactor.query.filter_by(user_id=user_id).first()
    if not tf or not tf.enabled:
        return False
    secret = get_totp_secret(tf)
    import pyotp
    totp = pyotp.TOTP(secret)
    ok = totp.verify(code, valid_window=1)
    if ok:
        tf.last_used_at = datetime.utcnow()
        db.session.commit()
    return ok


def verify_recovery_code(user_id, code):
    code = (code or '').strip().upper()
    h = hashlib.sha256(code.encode()).hexdigest()
    rc = RecoveryCode.query.filter_by(user_id=user_id, code_hash=h).first()
    if rc is None or rc.used_at is not None:
        return False
    rc.used_at = datetime.utcnow()
    db.session.commit()
    log_audit_event('recovery_codes', rc.id, 'USE', user_id=user_id)
    return True


def enable_two_factor(user_id):
    tf = UserTwoFactor.query.filter_by(user_id=user_id).first()
    if tf is None:
        tf = get_or_create_two_factor(user_id)
    tf.enabled = True
    tf.enrolled_at = datetime.utcnow()
    db.session.commit()
    log_audit_event('user_two_factor', tf.id, 'ENABLE', user_id=user_id)


def disable_two_factor(user_id, actor_id=None):
    tf = UserTwoFactor.query.filter_by(user_id=user_id).first()
    if tf:
        tf.enabled = False
        db.session.commit()
        # remove recovery codes
        RecoveryCode.query.filter_by(user_id=user_id).delete()
        db.session.commit()
        log_audit_event('user_two_factor', tf.id, 'DISABLE', user_id=actor_id or user_id)


# ---------- Providers ----------

def create_provider(name, ptype, slug=None, config=None, secret=None, created_by=None):
    if not slug:
        slug = name.lower().replace(' ', '-').replace('/', '-')
    p = AuthProvider(name=name, slug=slug, type=ptype,
                     config=config or {}, secret_blob=encrypt(secret) if secret else None,
                     created_by=created_by, is_active=True)
    db.session.add(p)
    db.session.commit()
    log_audit_event('auth_providers', p.id, 'CREATE', new_values={'name': name, 'type': ptype}, user_id=created_by)
    return p


def get_provider(slug):
    return AuthProvider.query.filter_by(slug=slug, is_active=True).first()


def test_provider(provider):
    ptype = provider.type
    cfg = provider.config or {}
    if ptype in ('oauth2', 'oidc'):
        # try discovery if issuer provided
        issuer = cfg.get('issuer') or cfg.get('discovery_url')
        if issuer:
            import requests
            url = issuer.rstrip('/') + '/.well-known/openid-configuration'
            try:
                r = requests.get(url, timeout=5)
                r.raise_for_status()
                return True, 'discovery ok'
            except Exception as e:
                return False, str(e)
        if cfg.get('authorization_endpoint') and cfg.get('token_endpoint'):
            return True, 'endpoints configured'
        return False, 'missing endpoints'
    if ptype == 'ldap':
        try:
            import ldap3
            server = ldap3.Server(cfg.get('server_uri') or cfg.get('uri'), get_info=ldap3.ALL)
            conn = ldap3.Connection(server, user=cfg.get('bind_dn'), password=decrypt(provider.secret_blob), auto_bind=True)
            conn.unbind()
            return True, 'bind ok'
        except Exception as e:
            return False, str(e)
    if ptype == 'saml':
        if cfg.get('idp_entity_id') and (cfg.get('idp_sso_url') or cfg.get('sso_url')):
            return True, 'metadata ok'
        return False, 'missing idp metadata'
    if ptype == 'local':
        return True, 'local provider ok'
    return False, 'unknown type'


# ---------- OIDC helpers ----------

def oidc_discovery(cfg):
    issuer = cfg.get('issuer')
    if not issuer:
        return cfg
    import requests
    url = issuer.rstrip('/') + '/.well-known/openid-configuration'
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    meta = r.json()
    cfg = dict(cfg)
    cfg.setdefault('authorization_endpoint', meta.get('authorization_endpoint'))
    cfg.setdefault('token_endpoint', meta.get('token_endpoint'))
    cfg.setdefault('userinfo_endpoint', meta.get('userinfo_endpoint'))
    cfg.setdefault('jwks_uri', meta.get('jwks_uri'))
    return cfg


def oidc_begin(provider, redirect_uri):
    cfg = oidc_discovery(provider.config or {})
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    params = {
        'response_type': 'code',
        'client_id': cfg.get('client_id'),
        'redirect_uri': redirect_uri,
        'scope': cfg.get('scope', 'openid email profile'),
        'state': state,
        'nonce': nonce,
    }
    from urllib.parse import urlencode
    url = cfg['authorization_endpoint'] + '?' + urlencode(params)
    return url, state, nonce


def oidc_callback(provider, code, redirect_uri):
    cfg = oidc_discovery(provider.config or {})
    import requests
    data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri,
        'client_id': cfg.get('client_id'),
        'client_secret': decrypt(provider.secret_blob),
    }
    r = requests.post(cfg['token_endpoint'], data=data, timeout=10)
    r.raise_for_status()
    tokens = r.json()
    access = tokens.get('access_token')
    # userinfo
    ui = {}
    if cfg.get('userinfo_endpoint'):
        r2 = requests.get(cfg['userinfo_endpoint'], headers={'Authorization': 'Bearer ' + access}, timeout=10)
        r2.raise_for_status()
        ui = r2.json()
    return tokens, ui


def link_or_provision_user(provider, subject, email, email_verified, policy, default_role_name):
    identity = UserAuthIdentity.query.filter_by(provider_id=provider.id, provider_subject=subject).first()
    if identity:
        identity.last_used_at = datetime.utcnow()
        db.session.commit()
        user = db.session.get(User, identity.user_id)
        return user, 'linked'
    # try by email
    user = None
    if email and email_verified:
        user = User.query.filter_by(email=email).first()
    if user is not None:
        ident = UserAuthIdentity(user_id=user.id, provider_id=provider.id,
                                 provider_subject=subject, email=email, email_verified=email_verified)
        db.session.add(ident)
        db.session.commit()
        log_audit_event('user_auth_identities', ident.id, 'LINK', new_values={'provider': provider.slug, 'email': email}, user_id=user.id)
        return user, 'linked'
    if policy != 'provision':
        return None, 'denied'
    # provision
    role = Role.query.filter_by(name=default_role_name or 'User').first()
    if role is None:
        role = Role.query.first()
    username = email.split('@')[0] if email else f'sso_{subject[:8]}'
    # ensure unique
    base = username
    i = 1
    while User.query.filter_by(username=username).first():
        username = f'{base}{i}'
        i += 1
    import werkzeug.security
    user = User(username=username, email=email or f'{subject}@local',
                password_hash=werkzeug.security.generate_password_hash(secrets.token_urlsafe(24)),
                first_name=(ui_first_name(email)), last_name='',
                role_id=role.id if role else None, active=True)
    db.session.add(user)
    db.session.commit()
    ident = UserAuthIdentity(user_id=user.id, provider_id=provider.id,
                             provider_subject=subject, email=email, email_verified=email_verified)
    db.session.add(ident)
    db.session.commit()
    log_audit_event('user_auth_identities', ident.id, 'PROVISION', new_values={'provider': provider.slug}, user_id=user.id)
    return user, 'provisioned'


def ui_first_name(email):
    if email:
        return email.split('@')[0]
    return 'SSO'
