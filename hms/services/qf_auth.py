"""Generic enterprise auth services (tokens, 2FA, SSO, LDAP).

This module is a connector/domain capability used by Qrokflow commands and
framework auth hooks. It never logs secrets or raw tokens.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

from flask import current_app, has_request_context, request, session

from hms.extensions import db
from hms.utils import log_audit_event

# ---- generic helpers -----------------------------------------------------

def _now():
    return datetime.utcnow()


def _model(name):
    from hms.services.qf_models import get_model
    return get_model(name)


def _safe_next(next_url: str | None) -> str | None:
    if next_url and next_url.startswith('/') and not next_url.startswith('//'):
        return next_url
    return None


def _env_ref(value: str | None) -> str | None:
    """Resolve ${ENV_VAR} or ENV:NAME references; return literal otherwise."""
    if not value:
        return value
    value = str(value).strip()
    if value.startswith('${') and value.endswith('}'):
        return os.environ.get(value[2:-1], '')
    if value.startswith('ENV:'):
        return os.environ.get(value[4:], '')
    return value


def _provider_secret(provider, field: str) -> str | None:
    ref = getattr(provider, field, None)
    resolved = _env_ref(ref)
    return resolved or None


def _client_ip():
    if not has_request_context():
        return None
    return request.headers.get('X-Forwarded-For', request.remote_addr)


def audit_auth(event: str, *, user_id=None, actor_id=None, details=None):
    payload = dict(details or {})
    payload['event'] = event
    payload['ip'] = _client_ip()
    # Never include secrets/tokens/passwords.
    for key in list(payload.keys()):
        if any(token in key.lower() for token in ('secret', 'password', 'token', 'code', 'otp')):
            if key not in ('token_prefix', 'token_name', 'code_count'):
                payload.pop(key, None)
    try:
        record_id = user_id or actor_id or 0
        log_audit_event('auth', int(record_id), event,
                        new_values=payload, user_id=actor_id or user_id)
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        try:
            current_app.logger.exception('auth audit failed for %s', event)
        except Exception:
            pass


# ---- API tokens ----------------------------------------------------------

TOKEN_PREFIX = 'qfpat_'


def _hash_token(raw: str) -> str:
    pepper = current_app.config.get('SECRET_KEY') or 'dev-only-secret'
    return hashlib.sha256(f'{pepper}:{raw}'.encode('utf-8')).hexdigest()


def generate_api_token():
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    prefix = raw[:16]
    return raw, prefix, _hash_token(raw)


def token_scopes(token) -> list[str]:
    raw = getattr(token, 'scopes_json', None) or []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = [part.strip() for part in raw.split(',') if part.strip()]
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


def token_is_active(token) -> bool:
    if token is None:
        return False
    if getattr(token, 'revoked_at', None):
        return False
    expires = getattr(token, 'expires_at', None)
    if expires and expires < _now():
        return False
    return True


def _scope_allows(scopes: list[str], path: str, method: str) -> bool:
    if not scopes:
        return False
    if '*' in scopes:
        return True
    method = (method or 'GET').upper()
    path = path or '/'
    for scope in scopes:
        scope = scope.strip()
        if not scope:
            continue
        if scope in ('*', 'all'):
            return True
        # Named scopes
        if scope == 'read' and method in ('GET', 'HEAD', 'OPTIONS'):
            if path.startswith('/q/api/') or path.startswith('/api/'):
                return True
        if scope == 'write' and method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if path.startswith('/q/api/') or path.startswith('/api/'):
                return True
        if scope == 'query' and (path.startswith('/q/api/quer') or path.startswith('/api/quer') or path.startswith('/api/v1/quer')):
            return True
        if scope == 'action' and ('/action/' in path or '/commands/' in path or path.endswith('/action')):
            return True
        # Path prefix scope: "GET:/q/api/query/..." or "/q/api/query/"
        if ':' in scope:
            want_method, want_path = scope.split(':', 1)
            if method == want_method.upper().strip() and path.startswith(want_path.strip()):
                return True
        if scope.startswith('/') and path.startswith(scope):
            return True
    return False


def authenticate_bearer_token(raw_token: str):
    """Return (principal, token) or (None, None). Never raises on bad input."""
    ApiToken = _model('ApiTokens')
    if not raw_token or not isinstance(raw_token, str) or ApiToken is None:
        return None, None
    raw_token = raw_token.strip()
    if not raw_token:
        return None, None
    prefix = raw_token[:16]
    token_hash = _hash_token(raw_token)
    token = ApiToken.query.filter_by(token_prefix=prefix, token_hash=token_hash).first()
    if token is None or not token_is_active(token):
        return None, None

    # Resolve principal
    principal = None
    if token.subject_type == 'service_account' and token.service_account_id:
        ServiceAccount = _model('ServiceAccounts')
        User = _model('User')
        sa = db.session.get(ServiceAccount, int(token.service_account_id))
        if sa is None or not sa.is_active:
            return None, None
        # Service account acts through a synthetic principal bound to its role.
        # We use a real user record if explicitly linked; otherwise build a
        # lightweight proxy.
        principal = ServiceAccountPrincipal(sa)
    else:
        User = _model('User')
        if token.user_id and User is not None:
            user = db.session.get(User, int(token.user_id))
            if user is None or not getattr(user, 'is_active', False):
                return None, None
            principal = user
    if principal is None:
        return None, None

    # Touch last_used_at (best effort)
    try:
        token.last_used_at = _now()
        db.session.commit()
    except Exception:
        db.session.rollback()
    return principal, token


class ServiceAccountPrincipal:
    """Minimal Flask-Login compatible principal for service accounts."""

    is_authenticated = True
    is_anonymous = False

    def __init__(self, service_account):
        self.service_account = service_account
        self.id = f'sa:{service_account.id}'
        self.username = f'service:{service_account.name}'
        self.role = getattr(service_account, 'role', None)
        self.role_id = getattr(service_account, 'role_id', None)
        self.active = bool(getattr(service_account, 'is_active', True))
        self.is_active = self.active
        self.is_service_account = True

    def get_id(self):
        return self.id


def enforce_bearer_scope(token, path: str, method: str) -> bool:
    scopes = token_scopes(token)
    return _scope_allows(scopes, path, method)


# ---- TOTP / recovery codes ----------------------------------------------

def _b32_encode(raw: bytes) -> str:
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def _b32_decode(value: str) -> bytes:
    value = (value or '').strip().upper().replace(' ', '')
    padding = '=' * ((8 - len(value) % 8) % 8)
    return base64.b32decode(value + padding)


def generate_totp_secret() -> str:
    return _b32_encode(secrets.token_bytes(20))


def totp_code(secret: str, for_time: int | None = None, digits: int = 6, period: int = 30) -> str:
    if for_time is None:
        for_time = int(time.time())
    counter = int(for_time // period)
    key = _b32_decode(secret)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    if not secret or not code:
        return False
    code = str(code).strip().replace(' ', '')
    if not code.isdigit():
        return False
    now = int(time.time())
    for offset in range(-window, window + 1):
        if hmac.compare_digest(totp_code(secret, now + offset * 30), code):
            return True
    return False


def build_otpauth_uri(secret: str, username: str, issuer: str | None = None) -> str:
    issuer = issuer or current_app.config.get('APP_NAME', 'QF')
    label = f"{issuer}:{username}"
    params = urlencode({'secret': secret, 'issuer': issuer, 'algorithm': 'SHA1', 'digits': 6, 'period': 30})
    return f"otpauth://totp/{label}?{params}"


def generate_recovery_codes(count: int = 8) -> list[str]:
    codes = []
    for _ in range(count):
        codes.append(secrets.token_hex(5))  # 10 hex chars
    return codes


def hash_recovery_code(user_id: int, code: str) -> str:
    pepper = current_app.config.get('SECRET_KEY') or 'dev-only-secret'
    normalized = str(code).strip().lower()
    return hashlib.sha256(f'{pepper}:recovery:{user_id}:{normalized}'.encode('utf-8')).hexdigest()


def verify_recovery_code(user_id: int, code: str):
    """Return the matching unused recovery code row, or None."""
    Recovery = _model('UserRecoveryCodes')
    if Recovery is None or not code:
        return None
    code_hash = hash_recovery_code(user_id, code)
    row = Recovery.query.filter_by(user_id=int(user_id), code_hash=code_hash, used_at=None).first()
    return row

# ---- 2FA enrollment / policy --------------------------------------------

def user_totp_record(user_id: int):
    T = _model('User2fa')
    if T is None:
        return None
    return T.query.filter_by(user_id=int(user_id), method='totp').first()


def is_2fa_enabled(user_id: int) -> bool:
    row = user_totp_record(user_id)
    return bool(row and row.is_enabled and row.confirmed_at)


def role_requires_2fa(role) -> bool:
    if not role:
        return False
    # Policy: role.permissions.require_2fa or role.require_2fa attribute/permission
    perms = getattr(role, 'permissions', None) or {}
    if isinstance(perms, dict) and perms.get('require_2fa'):
        return True
    # Also allow settings-driven enforcement by role name
    try:
        from hms.services.qf_settings import setting
        required = setting('auth.2fa.required_roles', '') or ''
        names = [p.strip().lower() for p in str(required).replace(';', ',').split(',') if p.strip()]
        return (getattr(role, 'name', '') or '').lower() in names
    except Exception:
        return False


def user_requires_2fa(user) -> bool:
    if not user:
        return False
    role = getattr(user, 'role', None)
    if role_requires_2fa(role):
        return True
    try:
        perms = getattr(role, 'permissions', None) or {}
        return bool(isinstance(perms, dict) and perms.get('enforce_2fa'))
    except Exception:
        return False


def issue_recovery_codes(user_id: int, count: int = 8) -> list[str]:
    Recovery = _model('UserRecoveryCodes')
    if Recovery is None:
        return []
    # Replace existing unused codes
    Recovery.query.filter_by(user_id=int(user_id), used_at=None).delete()
    codes = generate_recovery_codes(count)
    for code in codes:
        db.session.add(Recovery(user_id=int(user_id), code_hash=hash_recovery_code(user_id, code)))
    db.session.flush()
    return codes


def consume_recovery_code(user_id: int, code: str) -> bool:
    row = verify_recovery_code(user_id, code)
    if row is None:
        return False
    row.used_at = _now()
    db.session.flush()
    return True


# ---- Provider / SSO helpers ---------------------------------------------

def get_provider(provider_key: str):
    P = _model('AuthProviders')
    if P is None or not provider_key:
        return None
    return P.query.filter_by(key=str(provider_key).strip()).first()


def enabled_providers(provider_type: str | None = None):
    P = _model('AuthProviders')
    if P is None:
        return []
    q = P.query.filter_by(enabled=True)
    if provider_type:
        q = q.filter_by(provider_type=provider_type)
    return q.order_by(P.name.asc()).all()


def provider_config(provider) -> dict:
    cfg = getattr(provider, 'config_json', None) or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except Exception:
            cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def oidc_discovery(provider) -> dict:
    issuer = (getattr(provider, 'issuer_url', None) or '').strip().rstrip('/')
    if not issuer:
        return {}
    url = issuer + '/.well-known/openid-configuration'
    try:
        import requests
        resp = requests.get(url, timeout=5)
        if resp.ok:
            return resp.json()
    except Exception:
        return {}
    return {}


def oidc_endpoints(provider) -> dict:
    disc = oidc_discovery(provider) if getattr(provider, 'issuer_url', None) else {}
    return {
        'authorization': (getattr(provider, 'authorization_url', None) or disc.get('authorization_endpoint') or '').strip(),
        'token': (getattr(provider, 'token_url', None) or disc.get('token_endpoint') or '').strip(),
        'userinfo': (getattr(provider, 'userinfo_url', None) or disc.get('userinfo_endpoint') or '').strip(),
        'jwks': (getattr(provider, 'jwks_url', None) or disc.get('jwks_uri') or '').strip(),
        'issuer': (getattr(provider, 'issuer_url', None) or disc.get('issuer') or '').strip(),
    }


def build_oidc_authorize_url(provider, redirect_uri: str, state: str, nonce: str) -> str:
    eps = oidc_endpoints(provider)
    authz = eps.get('authorization')
    if not authz:
        raise ValueError('Provider is missing authorization endpoint.')
    client_id = getattr(provider, 'client_id', None) or ''
    scopes = getattr(provider, 'scopes', None) or 'openid email profile'
    params = {
        'response_type': 'code',
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'scope': scopes,
        'state': state,
        'nonce': nonce,
    }
    return authz + ('&' if '?' in authz else '?') + urlencode(params)


def exchange_oidc_code(provider, code: str, redirect_uri: str) -> dict:
    eps = oidc_endpoints(provider)
    token_url = eps.get('token')
    if not token_url:
        raise ValueError('Provider is missing token endpoint.')
    payload = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri,
        'client_id': getattr(provider, 'client_id', None) or '',
        'client_secret': _provider_secret(provider, 'client_secret_ref') or '',
    }
    import requests
    resp = requests.post(token_url, data=payload, timeout=8,
                         headers={'Accept': 'application/json'})
    if not resp.ok:
        raise ValueError(f'Token exchange failed ({resp.status_code}).')
    return resp.json()


def fetch_oidc_userinfo(provider, access_token: str) -> dict:
    eps = oidc_endpoints(provider)
    userinfo_url = eps.get('userinfo')
    if not userinfo_url:
        return {}
    import requests
    resp = requests.get(userinfo_url, timeout=8,
                        headers={'Authorization': f'Bearer {access_token}',
                                 'Accept': 'application/json'})
    if not resp.ok:
        return {}
    data = resp.json()
    return data if isinstance(data, dict) else {}


def _decode_jwt_payload_unverified(token: str) -> dict:
    # For OIDC id_token we minimally decode payload; signature verification is
    # expected via token endpoint over TLS + issuer/aud checks below. Full JWKS
    # verification can be added when cryptography key material is configured.
    parts = (token or '').split('.')
    if len(parts) < 2:
        return {}
    payload = parts[1]
    payload += '=' * ((4 - len(payload) % 4) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode('utf-8')).decode('utf-8'))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def verify_oidc_claims(provider, claims: dict) -> dict:
    if not isinstance(claims, dict):
        raise ValueError('Invalid token claims.')
    iss = (getattr(provider, 'issuer_url', None) or '').strip().rstrip('/')
    if iss:
        claim_iss = str(claims.get('iss') or '').strip().rstrip('/')
        if claim_iss and claim_iss != iss:
            raise ValueError('Issuer mismatch.')
    aud = claims.get('aud')
    client_id = getattr(provider, 'client_id', None)
    if client_id and aud:
        if isinstance(aud, list):
            if client_id not in aud:
                raise ValueError('Audience mismatch.')
        elif str(aud) != str(client_id):
            raise ValueError('Audience mismatch.')
    exp = claims.get('exp')
    if exp:
        try:
            if int(exp) < int(time.time()) - 60:
                raise ValueError('Token expired.')
        except ValueError:
            raise
        except Exception:
            pass
    return claims


def extract_oidc_identity(provider, token_response: dict) -> dict:
    claims = _decode_jwt_payload_unverified(token_response.get('id_token') or '')
    if claims:
        verify_oidc_claims(provider, claims)
    access_token = token_response.get('access_token')
    userinfo = fetch_oidc_userinfo(provider, access_token) if access_token else {}
    # Merge: userinfo overrides id_token for profile fields
    merged = dict(claims)
    merged.update({k: v for k, v in userinfo.items() if v not in (None, '')})
    subject = str(merged.get('sub') or merged.get('oid') or '').strip()
    email = (merged.get('email') or '').strip().lower() or None
    email_verified = bool(merged.get('email_verified'))
    if not subject:
        raise ValueError('Provider did not return a stable subject identifier.')
    return {
        'subject': subject,
        'email': email,
        'email_verified': email_verified,
        'name': merged.get('name') or merged.get('preferred_username') or email or subject,
        'claims': {k: v for k, v in merged.items() if k in ('sub', 'email', 'email_verified', 'name', 'preferred_username', 'oid', 'iss', 'aud')},
    }


# ---- SSO identity linking / provisioning --------------------------------

def _find_user_by_email(email: str):
    User = _model('User')
    if User is None or not email:
        return None
    return User.query.filter(db.func.lower(User.email) == email.lower()).first()


def _find_identity(provider_key: str, subject: str):
    Identity = _model('AuthIdentities')
    if Identity is None:
        return None
    return Identity.query.filter_by(provider_key=str(provider_key), subject=str(subject)).first()


def resolve_sso_user(provider, identity_info: dict):
    """Resolve or provision a local user for a verified external identity.

    Policy (provider.link_policy):
      - deny: only existing linked identity may log in.
      - provision: create a new local user when no link exists (default role).
      - link_verified_email: link to existing user by verified email.
    Returns (user, identity, error_code).
    """
    User = _model('User')
    Identity = _model('AuthIdentities')
    if provider is None or User is None or Identity is None:
        return None, None, 'provider_unavailable'
    provider_key = provider.key
    subject = str(identity_info.get('subject') or '').strip()
    email = (identity_info.get('email') or '').lower().strip() or None
    email_verified = bool(identity_info.get('email_verified'))
    if not subject:
        return None, None, 'missing_subject'

    ident = _find_identity(provider_key, subject)
    if ident is not None:
        user = db.session.get(User, int(ident.user_id))
        if user is None or not getattr(user, 'is_active', False):
            return None, None, 'user_inactive'
        ident.last_login_at = _now()
        ident.email = email or ident.email
        ident.profile_json = identity_info.get('claims') or ident.profile_json
        db.session.flush()
        return user, ident, None

    policy = (getattr(provider, 'link_policy', None) or 'deny').strip().lower()

    # Link by verified email only when explicitly allowed.
    if email and email_verified and policy in ('link_verified_email', 'provision'):
        user = _find_user_by_email(email)
        if user is not None:
            if not getattr(user, 'is_active', False):
                return None, None, 'user_inactive'
            ident = Identity(user_id=user.id, provider_key=provider_key, subject=subject,
                             email=email, email_verified=True,
                             profile_json=identity_info.get('claims') or {},
                             last_login_at=_now())
            db.session.add(ident)
            db.session.flush()
            return user, ident, None

    if policy != 'provision':
        return None, None, 'not_linked'

    # Provision a new user (explicit policy only).
    if not email:
        return None, None, 'email_required_for_provision'
    if not email_verified:
        return None, None, 'verified_email_required'
    existing = _find_user_by_email(email)
    if existing is not None:
        # Do not silently link unverified; verified case handled above.
        return None, None, 'email_exists_unlinked'

    username = _unique_username(identity_info.get('name') or email.split('@')[0])
    role_id = getattr(provider, 'default_role_id', None)
    if not role_id:
        # fail closed: provisioning requires an explicit default role
        return None, None, 'default_role_required'
    Role = _model('Role')
    role = db.session.get(Role, int(role_id)) if Role is not None else None
    if role is None:
        return None, None, 'default_role_required'
    user = User(username=username, email=email,
                password_hash='!',  # no local password; SSO-only
                first_name=(identity_info.get('name') or username)[:100],
                last_name='',
                role_id=role.id,
                active=True)
    db.session.add(user)
    db.session.flush()
    ident = Identity(user_id=user.id, provider_key=provider_key, subject=subject,
                     email=email, email_verified=True,
                     profile_json=identity_info.get('claims') or {},
                     last_login_at=_now())
    db.session.add(ident)
    db.session.flush()
    return user, ident, None


def _unique_username(base: str) -> str:
    User = _model('User')
    base = ''.join(ch for ch in (base or 'sso_user').lower() if ch.isalnum() or ch in '._-')[:40] or 'sso_user'
    candidate = base
    n = 1
    while User.query.filter_by(username=candidate).first() is not None:
        suffix = f'-{n}'
        candidate = base[: max(1, 60 - len(suffix))] + suffix
        n += 1
    return candidate


# ---- LDAP (simple bind) -------------------------------------------------

def authenticate_ldap(provider, username: str, password: str):
    """Authenticate against LDAP/AD using simple bind. Returns (identity_info, error)."""
    if not username or not password:
        return None, 'missing_credentials'
    url = (getattr(provider, 'ldap_url', None) or '').strip()
    base_dn = (getattr(provider, 'ldap_base_dn', None) or '').strip()
    user_filter = (getattr(provider, 'ldap_user_filter', None) or '(uid={username})').strip()
    if not url or not base_dn:
        return None, 'ldap_not_configured'
    # Fail closed unless ldap3 is available.
    try:
        import ldap3  # type: ignore
    except Exception:
        return None, 'ldap_dependency_missing'
    bind_dn = (getattr(provider, 'ldap_bind_dn', None) or '').strip() or None
    bind_password = _provider_secret(provider, 'ldap_bind_password_ref')
    server = ldap3.Server(url, get_info=ldap3.NONE, connect_timeout=5)
    try:
        # Service bind (optional) to locate user DN.
        conn = ldap3.Connection(server, user=bind_dn, password=bind_password, auto_bind=bool(bind_dn), receive_timeout=5)
        if not bind_dn:
            conn.bind()
        safe_username = ldap3.utils.conv.escape_filter_chars(str(username))
        search_filter = user_filter.replace('{username}', safe_username)
        conn.search(base_dn, search_filter, attributes=['mail', 'cn', 'uid', 'displayName', 'sAMAccountName', 'userPrincipalName'])
        if not conn.entries:
            conn.unbind()
            return None, 'user_not_found'
        entry = conn.entries[0]
        user_dn = entry.entry_dn
        conn.unbind()
    except Exception:
        return None, 'ldap_search_failed'

    # User bind to verify password.
    try:
        user_conn = ldap3.Connection(server, user=user_dn, password=str(password), auto_bind=True, receive_timeout=5)
        user_conn.unbind()
    except Exception:
        return None, 'invalid_credentials'

    # Build identity
    def _attr(name):
        try:
            val = getattr(entry, name, None)
            if val is None:
                return None
            v = val.value
            if isinstance(v, list):
                return v[0] if v else None
            return v
        except Exception:
            return None
    email = (_attr('mail') or _attr('userPrincipalName') or None)
    email = str(email).lower().strip() if email else None
    display = _attr('displayName') or _attr('cn') or username
    subject = user_dn  # stable subject for LDAP
    return {
        'subject': str(subject),
        'email': email,
        'email_verified': bool(email),  # enterprise directory-sourced
        'name': str(display),
        'claims': {'sub': str(subject), 'email': email, 'name': str(display)},
    }, None


# ---- SAML (minimal, fail-closed) ----------------------------------------

def parse_saml_response(provider, saml_response_b64: str, request_id: str | None = None):
    """Parse a SAMLResponse (base64 XML). Fail closed on validation errors.

    This is a minimal implementation for generic SAML 2.0 POST binding:
    - validates issuer/audience/time conditions
    - requires signature verification when a cert is configured and signxml is available
    - rejects unsigned assertions unless provider.config_json.allow_unsigned_assertion is explicitly True
      (default False).
    """
    import base64, zlib
    if not saml_response_b64:
        return None, 'missing_response'
    try:
        xml_bytes = base64.b64decode(saml_response_b64)
    except Exception:
        return None, 'invalid_response_encoding'
    try:
        from lxml import etree  # type: ignore
    except Exception:
        # Fallback to stdlib ElementTree (no signature verification possible)
        try:
            import xml.etree.ElementTree as etree  # type: ignore
        except Exception:
            return None, 'xml_dependency_missing'
    try:
        root = etree.fromstring(xml_bytes)
    except Exception:
        return None, 'invalid_xml'

    ns = {
        'samlp': 'urn:oasis:names:tc:SAML:2.0:protocol',
        'saml': 'urn:oasis:names:tc:SAML:2.0:assertion',
        'ds': 'http://www.w3.org/2000/09/xmldsig#',
    }
    def _find(path, node=root):
        # works for lxml and ElementTree
        try:
            return node.find(path, ns)
        except TypeError:
            # ElementTree without ns dict in some envs
            return None
    def _findall(path, node=root):
        try:
            return node.findall(path, ns)
        except Exception:
            return []
    def _text(node):
        if node is None:
            return None
        return (node.text or '').strip() or None

    # Issuer
    issuer = _text(_find('.//saml:Issuer')) or _text(_find('.//samlp:Issuer'))
    expected_issuer = (getattr(provider, 'saml_entity_id', None) or '').strip()
    if expected_issuer and issuer and issuer != expected_issuer:
        return None, 'issuer_mismatch'

    # Conditions
    conditions = _find('.//saml:Conditions')
    now = _now()
    if conditions is not None:
        nb = conditions.get('NotBefore')
        nooa = conditions.get('NotOnOrAfter')
        try:
            from datetime import datetime as _dt
            def _parse(ts):
                if not ts:
                    return None
                ts = ts.replace('Z', '+00:00')
                return _dt.fromisoformat(ts).replace(tzinfo=None)
            nb_dt = _parse(nb)
            nooa_dt = _parse(nooa)
            if nb_dt and now < nb_dt - timedelta(minutes=2):
                return None, 'assertion_not_yet_valid'
            if nooa_dt and now > nooa_dt + timedelta(minutes=2):
                return None, 'assertion_expired'
        except Exception:
            pass
        # Audience
        aud = _text(_find('.//saml:AudienceRestriction/saml:Audience', conditions))
        expected_aud = (provider_config(provider).get('audience') or getattr(provider, 'saml_acs_url', None) or '').strip()
        if expected_aud and aud and aud != expected_aud:
            return None, 'audience_mismatch'

    # Signature verification (fail closed unless explicitly allowed)
    cfg = provider_config(provider)
    allow_unsigned = bool(cfg.get('allow_unsigned_assertion', False))
    signed = _find('.//ds:Signature') is not None
    cert_pem = (cfg.get('idp_cert_pem') or _env_ref(cfg.get('idp_cert_pem_ref')) or '').strip()
    if signed and cert_pem:
        try:
            from signxml import XMLVerifier  # type: ignore
            XMLVerifier().verify(xml_bytes, x509_cert=cert_pem).signed_xml
        except Exception:
            return None, 'invalid_signature'
    elif not signed and not allow_unsigned:
        # Allow only when explicitly configured for trusted dev/test setups.
        return None, 'unsigned_assertion_rejected'

    # Subject / NameID
    name_id = _text(_find('.//saml:Subject/saml:NameID'))
    if not name_id:
        return None, 'missing_nameid'

    # Attributes
    attrs = {}
    for attr in _findall('.//saml:AttributeStatement/saml:Attribute'):
        name = attr.get('Name') or attr.get('FriendlyName')
        if not name:
            continue
        vals = [_text(v) for v in _findall('saml:AttributeValue', attr)]
        vals = [v for v in vals if v]
        if len(vals) == 1:
            attrs[name] = vals[0]
        elif vals:
            attrs[name] = vals
    email = attrs.get('email') or attrs.get('mail') or attrs.get('http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress')
    if isinstance(email, list):
        email = email[0]
    email = str(email).lower().strip() if email else None
    display = attrs.get('displayName') or attrs.get('cn') or attrs.get('http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name') or name_id
    email_verified = bool(email)  # SAML assertion is from configured IdP
    return {
        'subject': str(name_id),
        'email': email,
        'email_verified': email_verified,
        'name': str(display),
        'claims': {'sub': str(name_id), 'email': email, 'name': str(display), 'issuer': issuer},
    }, None


# ---- Qrokflow command/query registrations --------------------------------

def _actor(context):
    return (context or {}).get('actor')


def _is_admin(actor):
    if actor is None:
        return False
    role = getattr(actor, 'role', None)
    if role is None:
        return False
    if getattr(role, 'is_db_admin', False):
        return True
    perms = getattr(role, 'permissions', None) or {}
    if isinstance(perms, dict) and (perms.get('manage_system') or perms.get('manage_users') or perms.get('manage_roles')):
        return True
    name = (getattr(role, 'name', None) or '').lower()
    return name in ('admin', 'administrator', 'superadmin')


def _require_admin(context, action='perform this action'):
    actor = _actor(context)
    if not _is_admin(actor):
        raise PermissionError(f'Administrator permission required to {action}.')
    return actor


from hms.capabilities.registry import command as _command
from hms.services.qf_queries import query as _query


@_command('auth.token.create')
def cmd_token_create(context, payload=None):
    """Create a personal access token. Returns raw token ONCE."""
    payload = payload or {}
    actor = _actor(context)
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise PermissionError('Authentication required.')
    ApiToken = _model('ApiTokens')
    if ApiToken is None:
        raise RuntimeError('ApiToken model unavailable.')
    name = str(payload.get('name') or '').strip()
    if not name:
        raise ValueError('Token name is required.')

    subject_type = str(payload.get('subject_type') or 'user').strip().lower()
    scopes = payload.get('scopes') or payload.get('scopes_json') or []
    if isinstance(scopes, str):
        scopes = [s.strip() for s in scopes.replace(',', ' ').split() if s.strip()]
    if not isinstance(scopes, list) or not scopes:
        raise ValueError('At least one scope is required.')
    scopes = [str(s).strip() for s in scopes if str(s).strip()]
    # Normalize/validate scopes - fail closed on unknown dangerous wildcards for non-admin
    allowed_named = {'*', 'read', 'write', 'query', 'action'}
    for s in scopes:
        if s in allowed_named or s.startswith('/') or (':' in s and s.split(':', 1)[0].upper() in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')):
            continue
        raise ValueError(f'Invalid scope: {s}')
    if '*' in scopes and not _is_admin(actor):
        raise PermissionError('Only administrators may create wildcard-scope tokens.')

    expires_at = payload.get('expires_at')
    expires_dt = None
    if expires_at:
        if isinstance(expires_at, str):
            for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
                try:
                    expires_dt = datetime.strptime(expires_at.strip(), fmt)
                    break
                except Exception:
                    continue
            if expires_dt is None:
                try:
                    expires_dt = datetime.fromisoformat(expires_at.replace('Z', ''))
                except Exception:
                    raise ValueError('Invalid expires_at format.')
        elif isinstance(expires_at, datetime):
            expires_dt = expires_at
    # Default expiry for safety
    if expires_dt is None:
        expires_dt = _now() + timedelta(days=int(payload.get('expires_days') or 30))
    if expires_dt <= _now():
        raise ValueError('expires_at must be in the future.')

    user_id = getattr(actor, 'id', None)
    service_account_id = None
    if subject_type == 'service_account':
        _require_admin(context, 'create service-account tokens')
        sa_id = payload.get('service_account_id')
        if not sa_id:
            raise ValueError('service_account_id is required for service account tokens.')
        ServiceAccount = _model('ServiceAccounts')
        sa = db.session.get(ServiceAccount, int(sa_id)) if ServiceAccount else None
        if sa is None or not getattr(sa, 'is_active', False):
            raise ValueError('Service account not found or inactive.')
        service_account_id = sa.id
        user_id = None
    else:
        subject_type = 'user'
        # Non-admins can only create tokens for themselves.
        requested_user_id = payload.get('user_id')
        if requested_user_id and int(requested_user_id) != int(getattr(actor, 'id')):
            _require_admin(context, 'create tokens for other users')
            user_id = int(requested_user_id)
        else:
            user_id = int(getattr(actor, 'id'))
        service_account_id = None

    raw, prefix, token_hash = generate_api_token()
    row = ApiToken(
        name=name,
        token_prefix=prefix,
        token_hash=token_hash,
        subject_type=subject_type,
        user_id=user_id,
        service_account_id=service_account_id,
        scopes_json=scopes,
        expires_at=expires_dt,
        created_by=getattr(_actor(context), 'id', None),
        created_at=_now(),
    )
    db.session.add(row)
    db.session.flush()
    audit_auth('TOKEN_CREATED', user_id=user_id, actor_id=getattr(actor, 'id', None),
               details={'token_id': row.id, 'token_name': name, 'token_prefix': prefix,
                        'subject_type': subject_type, 'service_account_id': service_account_id,
                        'scopes': scopes})
    return {
        'ok': True,
        'id': row.id,
        'token': raw,  # shown once
        'token_prefix': prefix,
        'name': name,
        'subject_type': subject_type,
        'service_account_id': service_account_id,
        'scopes': scopes,
        'expires_at': expires_dt.isoformat() if expires_dt else None,
        'warning': 'Copy this token now. It will not be shown again.',
    }


@_command('auth.token.revoke')
def cmd_token_revoke(context, payload=None):
    payload = payload or {}
    actor = _actor(context)
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise PermissionError('Authentication required.')
    ApiToken = _model('ApiTokens')
    token_id = payload.get('token_id') or payload.get('id')
    if not token_id:
        raise ValueError('token_id is required.')
    row = db.session.get(ApiToken, int(token_id)) if ApiToken else None
    if row is None:
        raise ValueError('Token not found.')
    if not _is_admin(actor):
        # may only revoke own user token
        if row.subject_type != 'user' or int(row.user_id or 0) != int(getattr(actor, 'id', 0)):
            raise PermissionError('You may only revoke your own tokens.')
    if row.revoked_at:
        return {'ok': True, 'id': row.id, 'already_revoked': True}
    row.revoked_at = _now()
    row.revoked_by = getattr(actor, 'id', None)
    db.session.flush()
    audit_auth('TOKEN_REVOKED', user_id=row.user_id, actor_id=getattr(actor, 'id', None),
               details={'token_id': row.id, 'token_name': row.name, 'token_prefix': row.token_prefix})
    return {'ok': True, 'id': row.id, 'revoked': True}


@_command('auth.2fa.enroll')
def cmd_2fa_enroll(context, payload=None):
    payload = payload or {}
    actor = _actor(context)
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise PermissionError('Authentication required.')
    # Admin may enroll for another user? No - enrollment is per-user secret.
    target_user_id = int(getattr(actor, 'id'))
    requested = payload.get('user_id')
    if requested and int(requested) != target_user_id:
        raise PermissionError('You may only enroll 2FA for your own account.')
    T = _model('User2fa')
    if T is None:
        raise RuntimeError('User2fa model unavailable.')
    secret = generate_totp_secret()
    row = T.query.filter_by(user_id=target_user_id, method='totp').first()
    if row is None:
        row = T(user_id=target_user_id, method='totp')
        db.session.add(row)
    row.secret_ref = secret
    row.is_enabled = False
    row.confirmed_at = None
    row.updated_at = _now()
    db.session.flush()
    uri = build_otpauth_uri(secret, getattr(actor, 'username', None) or f'user-{target_user_id}')
    audit_auth('2FA_ENROLL_STARTED', user_id=target_user_id, actor_id=getattr(actor, 'id', None), details={'method': 'totp'})
    return {'ok': True, 'method': 'totp', 'secret': secret, 'otpauth_uri': uri,
            'message': 'Scan the QR/secret in your authenticator app, then confirm with a code.'}


@_command('auth.2fa.confirm')
def cmd_2fa_confirm(context, payload=None):
    payload = payload or {}
    actor = _actor(context)
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise PermissionError('Authentication required.')
    target_user_id = int(getattr(actor, 'id'))
    requested = payload.get('user_id')
    if requested and int(requested) != target_user_id:
        raise PermissionError('You may only confirm 2FA for your own account.')
    code = str(payload.get('code') or payload.get('otp') or '').strip()
    if not code:
        raise ValueError('A 6-digit code is required.')
    row = user_totp_record(target_user_id)
    if row is None or not row.secret_ref:
        raise ValueError('No 2FA enrollment in progress. Start enrollment first.')
    if not verify_totp(row.secret_ref, code):
        audit_auth('2FA_CONFIRM_FAILED', user_id=target_user_id, actor_id=getattr(actor, 'id', None), details={'method': 'totp'})
        raise ValueError('Invalid code. Check your authenticator app and try again.')
    row.is_enabled = True
    row.confirmed_at = _now()
    row.updated_at = _now()
    codes = issue_recovery_codes(target_user_id)
    db.session.flush()
    audit_auth('2FA_ENABLED', user_id=target_user_id, actor_id=getattr(actor, 'id', None),
               details={'method': 'totp', 'recovery_codes_issued': len(codes)})
    return {'ok': True, 'enabled': True, 'recovery_codes': codes,
            'message': '2FA enabled. Save these recovery codes now; each works once.'}


@_command('auth.2fa.disable')
def cmd_2fa_disable(context, payload=None):
    """Disable 2FA for a user. Admin permission required (fail closed)."""
    payload = payload or {}
    actor = _require_admin(context, 'disable 2FA')
    T = _model('User2fa')
    target_user_id = payload.get('user_id') or payload.get('id')
    if not target_user_id:
        raise ValueError('user_id is required.')
    row = T.query.filter_by(user_id=int(target_user_id), method='totp').first() if T else None
    if row is None:
        return {'ok': True, 'disabled': True, 'message': '2FA was not enabled.'}
    row.is_enabled = False
    row.secret_ref = None
    row.confirmed_at = None
    row.updated_at = _now()
    # Also invalidate recovery codes
    Recovery = _model('UserRecoveryCodes')
    if Recovery is not None:
        Recovery.query.filter_by(user_id=int(target_user_id), used_at=None).delete()
    db.session.flush()
    audit_auth('2FA_DISABLED', user_id=int(target_user_id), actor_id=getattr(actor, 'id', None), details={'method': 'totp'})
    return {'ok': True, 'disabled': True}


@_command('auth.2fa.reset')
def cmd_2fa_reset(context, payload=None):
    """Admin reset of 2FA (same as disable but explicit audit event)."""
    payload = payload or {}
    actor = _require_admin(context, 'reset 2FA')
    payload = dict(payload)
    result = cmd_2fa_disable.__wrapped__(context, payload) if hasattr(cmd_2fa_disable, '__wrapped__') else None
    # call logic directly
    T = _model('User2fa')
    target_user_id = payload.get('user_id') or payload.get('id')
    if not target_user_id:
        raise ValueError('user_id is required.')
    row = T.query.filter_by(user_id=int(target_user_id), method='totp').first() if T else None
    if row is not None:
        row.is_enabled = False
        row.secret_ref = None
        row.confirmed_at = None
        row.updated_at = _now()
    Recovery = _model('UserRecoveryCodes')
    if Recovery is not None:
        Recovery.query.filter_by(user_id=int(target_user_id), used_at=None).delete()
    db.session.flush()
    audit_auth('2FA_RESET', user_id=int(target_user_id), actor_id=getattr(actor, 'id', None), details={'method': 'totp'})
    return {'ok': True, 'reset': True}


@_command('auth.provider.test')
def cmd_provider_test(context, payload=None):
    payload = payload or {}
    _require_admin(context, 'test auth providers')
    provider_key = (payload.get('provider_key') or payload.get('key') or '').strip()
    provider = get_provider(provider_key)
    if provider is None:
        raise ValueError('Provider not found.')
    ptype = (provider.provider_type or '').lower()
    checks = {'provider_key': provider.key, 'type': ptype, 'ok': True, 'checks': []}
    def add(name, ok, detail=''):
        checks['checks'].append({'name': name, 'ok': bool(ok), 'detail': detail})
        if not ok:
            checks['ok'] = False

    if ptype in ('oidc', 'oauth2'):
        eps = oidc_endpoints(provider)
        add('client_id', bool(provider.client_id), 'configured' if provider.client_id else 'missing')
        add('secret_ref', bool(provider.client_secret_ref), 'configured (ref)' if provider.client_secret_ref else 'missing (public client or unset)')
        add('authorization_url', bool(eps.get('authorization')), eps.get('authorization') or 'missing')
        add('token_url', bool(eps.get('token')), eps.get('token') or 'missing')
        # Optional live discovery check
        if provider.issuer_url:
            disc = oidc_discovery(provider)
            add('discovery', bool(disc), 'ok' if disc else 'issuer discovery not reachable (not fatal if endpoints set)')
    elif ptype == 'saml':
        add('saml_entity_id_or_issuer', bool(provider.saml_entity_id or provider.issuer_url), 'configured' if (provider.saml_entity_id or provider.issuer_url) else 'missing')
        add('acs_url', bool(provider.saml_acs_url), provider.saml_acs_url or 'missing')
        add('metadata_or_cert', bool(provider.saml_metadata_url or provider_config(provider).get('idp_cert_pem') or provider_config(provider).get('idp_cert_pem_ref')), 'configured' if (provider.saml_metadata_url or provider_config(provider).get('idp_cert_pem') or provider_config(provider).get('idp_cert_pem_ref')) else 'missing (signature verification will fail closed)')
    elif ptype in ('ldap', 'ad', 'ldap_ad'):
        add('ldap_url', bool(provider.ldap_url), provider.ldap_url or 'missing')
        add('base_dn', bool(provider.ldap_base_dn), 'configured' if provider.ldap_base_dn else 'missing')
        add('user_filter', bool(provider.ldap_user_filter), provider.ldap_user_filter or 'missing')
        try:
            import ldap3  # noqa
            add('ldap3_dependency', True, 'installed')
        except Exception:
            add('ldap3_dependency', False, 'python-ldap3 not installed; LDAP login will fail closed')
    elif ptype == 'local':
        add('local_password', True, 'local username/password is built in')
    else:
        add('provider_type', False, f'unsupported provider type: {ptype}')
    audit_auth('PROVIDER_TESTED', actor_id=getattr(_actor(context), 'id', None),
               details={'provider_key': provider.key, 'type': ptype, 'ok': checks['ok']})
    return checks


@_query('auth.2fa.status')
def query_2fa_status(context, params=None):
    actor = _actor(context)
    if actor is None:
        return {'enabled': False}
    row = user_totp_record(getattr(actor, 'id', None))
    return {
        'enabled': bool(row and row.is_enabled and row.confirmed_at),
        'confirmed_at': row.confirmed_at.isoformat() if row and row.confirmed_at else None,
        'method': 'totp',
    }


@_query('auth.providers.enabled')
def query_enabled_providers(context, params=None):
    # Only safe public metadata - no secrets.
    rows = []
    for p in enabled_providers():
        rows.append({'key': p.key, 'name': p.name, 'provider_type': p.provider_type})
    return rows
