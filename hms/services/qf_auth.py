"""Generic enterprise auth capabilities (P0.2).

Platform service: provider config/test, SSO identity linking, 2FA (TOTP +
recovery codes), personal access tokens, service accounts, and scope checks.
No page-specific routes/templates; Qrokflow pages call these commands/queries.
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

from hms.capabilities.registry import CapabilityError, WorkflowError, command
from hms.extensions import db
from hms.services.qf_language import QFLanguageError
from hms.services.qf_queries import query
from hms.utils import has_permission, log_audit_event

SENSITIVE_CONFIG_KEYS = {
    'client_secret', 'secret', 'bind_password', 'password', 'private_key',
    'client_secret_value', 'api_key', 'token', 'refresh_token',
}
REDACTED = '********'


def _now():
    return datetime.utcnow()


def _model(name):
    from hms.services.qf_models import get_model
    return get_model(name)


def _actor_id(actor):
    return getattr(actor, 'id', None)


def _is_admin(actor):
    return has_permission(actor, 'manage_system') or has_permission(actor, 'manage_users')


def _require_admin(actor, permission='manage_system'):
    if not has_permission(actor, permission):
        raise QFLanguageError('You do not have permission to perform this action.')
    return actor


def _audit(table, record_id, action, old=None, new=None, actor=None):
    try:
        log_audit_event(table, record_id, action, old_values=old,
                        new_values=new, user_id=_actor_id(actor))
    except Exception:
        db.session.rollback()


def _redact_config(config: dict | None) -> dict:
    out = {}
    for k, v in (config or {}).items():
        if k.lower() in SENSITIVE_CONFIG_KEYS:
            out[k] = REDACTED if v not in (None, '') else ''
        else:
            out[k] = v
    return out


def _merge_secret_config(existing: dict | None, incoming: dict | None) -> dict:
    existing = dict(existing or {})
    incoming = dict(incoming or {})
    merged = dict(existing)
    for k, v in incoming.items():
        if k.lower() in SENSITIVE_CONFIG_KEYS:
            if v in (None, '', REDACTED):
                continue
            merged[k] = v
        else:
            merged[k] = v
    return merged


def _hash_token(raw: str) -> str:
    secret = (os.environ.get('SECRET_KEY') or 'dev-only-secret').encode('utf-8')
    return hmac.new(secret, raw.encode('utf-8'), hashlib.sha256).hexdigest()


def _new_token():
    raw = 'qfpat_' + secrets.token_urlsafe(32)
    return raw, raw[:12], _hash_token(raw)


def _parse_scopes(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        items = value
    else:
        items = str(value).replace('\n', ',').split(',')
    scopes = []
    for item in items:
        s = str(item).strip()
        if s:
            scopes.append(s)
    # de-dupe preserve order
    seen = set()
    out = []
    for s in scopes:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _scope_allows(scopes: list[str], *, kind: str, name: str = None,
                  entity: str = None, method: str = None) -> bool:
    """Explicit scope check against Qrokflow resource names.

    Default deny when scopes are empty/missing. '*' grants all.
    """
    scopes = _parse_scopes(scopes)
    if not scopes:
        return False
    if '*' in scopes:
        return True
    name = (name or '').strip()
    entity = (entity or '').strip()
    method = (method or '').strip().lower()
    for scope in scopes:
        s = scope.strip()
        if s == '*':
            return True
        if kind == 'query':
            if s in ('query:*', f'query:{name}'):
                return True
            # allow read-style query scope for named query
            if name and s == name:
                return True
        elif kind == 'command':
            if s in ('command:*', f'command:{name}'):
                return True
            if name and s == name:
                return True
        elif kind == 'entity':
            if s in ('entity:*', f'entity:{entity}:*'):
                return True
            if method in ('get', 'list', 'read', 'head'):
                if s in (f'entity:{entity}:read', f'entity:{entity}:list', f'entity:{entity}:get'):
                    return True
            if method in ('post', 'create'):
                if s == f'entity:{entity}:create':
                    return True
            if method in ('put', 'patch', 'update'):
                if s == f'entity:{entity}:update':
                    return True
            if method in ('delete',):
                if s == f'entity:{entity}:delete':
                    return True
    return False


def token_is_valid(token_row) -> bool:
    if token_row is None:
        return False
    if getattr(token_row, 'revoked_at', None):
        return False
    expires = getattr(token_row, 'expires_at', None)
    if expires and expires < _now():
        return False
    return True


def resolve_bearer_token(raw_token: str):
    """Resolve a DB-backed PAT/service-account token to (actor, token_row).

    Returns (None, None) when not a DB token. Raises ValueError for invalid
    DB token (revoked/expired) so callers can return 401.
    """
    if not raw_token:
        return None, None
    PAT = _model('PersonalAccessTokens')
    if PAT is None:
        return None, None
    # Only handle our tokens or any hash match; avoid leaking details.
    token_hash = _hash_token(raw_token)
    row = None
    try:
        row = PAT.query.filter_by(token_hash=token_hash).first()
    except Exception:
        db.session.rollback()
        return None, None
    if row is None:
        return None, None
    if not token_is_valid(row):
        raise ValueError('Token is revoked or expired')
    actor = _token_actor(row)
    if actor is None:
        raise ValueError('Token principal is inactive or missing')
    try:
        row.last_used_at = _now()
        db.session.add(row)
        db.session.commit()
    except Exception:
        db.session.rollback()
    return actor, row


def _token_actor(token_row):
    User = _model('User')
    ServiceAccount = _model('ServiceAccounts')
    # service account token
    sa_id = getattr(token_row, 'service_account_id', None)
    if sa_id and ServiceAccount is not None:
        sa = db.session.get(ServiceAccount, int(sa_id))
        if sa is None or not getattr(sa, 'is_active', True):
            return None
        # Build a synthetic principal proxying the service account's role.
        principal = type('ServiceAccountPrincipal', (), {})()
        principal.id = None
        principal.username = f'service-account:{sa.name}'
        principal.is_active = True
        principal.active = True
        principal.is_authenticated = True
        principal.role_id = sa.role_id
        principal.role = getattr(sa, 'role', None)
        principal.service_account_id = sa.id
        principal.is_service_account = True
        principal._sa = sa
        # bind role permissions through role relationship if loaded
        if principal.role is None and sa.role_id:
            Role = _model('Role')
            principal.role = db.session.get(Role, int(sa.role_id)) if Role else None
        return principal
    # personal token
    uid = getattr(token_row, 'user_id', None)
    if uid and User is not None:
        user = db.session.get(User, int(uid))
        if user is None or not getattr(user, 'is_active', True):
            return None
        return user
    return None


def enforce_api_scope(actor, *, kind: str, name: str = None, entity: str = None,
                      method: str = None):
    """Enforce token scopes for DB-token-authenticated principals.

    Session-authenticated users are not scope-limited here (normal permissions
    still apply). DB token principals carry `_qf_token_scopes`.
    """
    scopes = getattr(actor, '_qf_token_scopes', None)
    if scopes is None:
        return True
    if not _scope_allows(scopes, kind=kind, name=name, entity=entity, method=method):
        raise PermissionError('Token scope not allowed for this action.')
    return True

# ------------------------- TOTP (stdlib, RFC 6238) -------------------------

def _b32_encode(raw: bytes) -> str:
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def _b32_decode(value: str) -> bytes:
    v = (value or '').strip().upper().replace(' ', '')
    padding = '=' * ((8 - len(v) % 8) % 8)
    return base64.b32decode(v + padding)


def generate_totp_secret() -> str:
    return _b32_encode(secrets.token_bytes(20))


def _hotp(secret: str, counter: int, digits: int = 6) -> str:
    key = _b32_decode(secret)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def totp_code(secret: str, for_time: int = None, period: int = 30, digits: int = 6) -> str:
    if for_time is None:
        for_time = int(time.time())
    counter = int(for_time // period)
    return _hotp(secret, counter, digits=digits)


def verify_totp(secret: str, code: str, window: int = 1, period: int = 30) -> bool:
    if not secret or not code:
        return False
    code = str(code).strip().replace(' ', '')
    if not code.isdigit():
        return False
    now = int(time.time())
    for offset in range(-window, window + 1):
        if totp_code(secret, for_time=now + (offset * period), period=period) == code:
            return True
    return False


def otpauth_uri(secret: str, username: str, issuer: str = 'QF') -> str:
    label = f"{issuer}:{username}"
    params = urlencode({'secret': secret, 'issuer': issuer, 'algorithm': 'SHA1', 'digits': 6, 'period': 30})
    return f"otpauth://totp/{label}?{params}"


def _encrypt_secret(value: str) -> str:
    """Minimal reversible protection for TOTP secrets at rest.

    Uses HMAC-derived XOR keystream keyed by SECRET_KEY. Not a substitute for a
    KMS in production, but avoids storing plaintext secrets and keeps the
    implementation self-contained without adding dependencies.
    """
    if value is None:
        return ''
    key = (os.environ.get('SECRET_KEY') or 'dev-only-secret').encode('utf-8')
    raw = value.encode('utf-8')
    nonce = secrets.token_bytes(16)
    stream = b''
    counter = 0
    while len(stream) < len(raw):
        stream += hmac.new(key, nonce + struct.pack('>I', counter), hashlib.sha256).digest()
        counter += 1
    cipher = bytes(a ^ b for a, b in zip(raw, stream))
    return 'v1:' + base64.urlsafe_b64encode(nonce + cipher).decode('ascii')


def _decrypt_secret(value: str) -> str:
    if not value:
        return ''
    if not value.startswith('v1:'):
        # backward compat for plain value (should not happen)
        return value
    key = (os.environ.get('SECRET_KEY') or 'dev-only-secret').encode('utf-8')
    blob = base64.urlsafe_b64decode(value[3:].encode('ascii'))
    nonce, cipher = blob[:16], blob[16:]
    stream = b''
    counter = 0
    while len(stream) < len(cipher):
        stream += hmac.new(key, nonce + struct.pack('>I', counter), hashlib.sha256).digest()
        counter += 1
    raw = bytes(a ^ b for a, b in zip(cipher, stream))
    return raw.decode('utf-8')


def _hash_recovery_code(code: str) -> str:
    norm = str(code or '').strip().lower().replace('-', '')
    secret = (os.environ.get('SECRET_KEY') or 'dev-only-secret').encode('utf-8')
    return hmac.new(secret, ('recovery:' + norm).encode('utf-8'), hashlib.sha256).hexdigest()


def _generate_recovery_codes(count: int = 8) -> list[str]:
    codes = []
    for _ in range(count):
        raw = secrets.token_hex(5)
        codes.append(raw[:5] + '-' + raw[5:])
    return codes

# ------------------------- Queries ----------------------------------------

def _safe_provider_row(row):
    config = dict(row.config or {})
    # never expose secret_config values
    return {
        'id': row.id,
        'provider_id': row.id,
        'name': row.name,
        'key': row.key,
        'provider_type': row.provider_type,
        'enabled': bool(row.enabled),
        'match_policy': row.match_policy or 'deny',
        'provision_role_id': row.provision_role_id,
        'issuer_url': config.get('issuer_url') or config.get('metadata_url') or '',
        'client_id': config.get('client_id') or config.get('bind_dn') or '',
        'redirect_uri': config.get('redirect_uri') or '',
        'scopes': config.get('scopes') or 'openid email profile',
        'authorization_endpoint': config.get('authorization_endpoint') or '',
        'token_endpoint': config.get('token_endpoint') or '',
        'userinfo_endpoint': config.get('userinfo_endpoint') or '',
        'ldap_url': config.get('ldap_url') or '',
        'ldap_base_dn': config.get('ldap_base_dn') or '',
        'ldap_user_filter': config.get('ldap_user_filter') or '(uid={username})',
        'client_secret': '',  # never return secret
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def q_auth_provider_form(context, params):
    _require_admin((context or {}).get('actor'), 'manage_system')
    AuthProviders = _model('AuthProviders')
    pid = (params or {}).get('provider_id')
    if not pid:
        return {
            'provider_id': '', 'name': '', 'key': '', 'provider_type': 'oidc',
            'enabled': True, 'match_policy': 'deny', 'provision_role_id': '',
            'issuer_url': '', 'client_id': '', 'client_secret': '', 'redirect_uri': '',
            'scopes': 'openid email profile', 'authorization_endpoint': '',
            'token_endpoint': '', 'userinfo_endpoint': '', 'ldap_url': '',
            'ldap_base_dn': '', 'ldap_user_filter': '(uid={username})',
        }
    row = db.session.get(AuthProviders, int(pid))
    if row is None:
        return {'error': 'Provider not found.'}
    return _safe_provider_row(row)


def q_auth_service_accounts(context, params):
    _require_admin((context or {}).get('actor'), 'manage_system')
    ServiceAccounts = _model('ServiceAccounts')
    rows = ServiceAccounts.query.order_by(ServiceAccounts.name.asc()).all()
    out = []
    for r in rows:
        role = getattr(r, 'role', None)
        out.append({
            'id': r.id,
            'service_account_id': r.id,
            'name': r.name,
            'description': r.description or '',
            'role_id': r.role_id,
            'role_name': role.name if role else (str(r.role_id) if r.role_id else ''),
            'is_active': bool(r.is_active),
            'active_label': 'Active' if r.is_active else 'Inactive',
            'created_at': r.created_at.isoformat() if r.created_at else None,
        })
    return out


def q_auth_tokens(context, params):
    actor = (context or {}).get('actor')
    if not (has_permission(actor, 'manage_users') or has_permission(actor, 'manage_system')):
        raise QFLanguageError('You do not have permission to view tokens.')
    PAT = _model('PersonalAccessTokens')
    User = _model('User')
    ServiceAccounts = _model('ServiceAccounts')
    q = PAT.query.order_by(PAT.created_at.desc())
    # non-admins only see their own tokens
    if not _is_admin(actor):
        q = q.filter_by(user_id=_actor_id(actor), service_account_id=None)
    rows = q.limit(500).all()
    out = []
    for r in rows:
        owner = ''
        if r.service_account_id:
            sa = db.session.get(ServiceAccounts, int(r.service_account_id)) if ServiceAccounts else None
            owner = f"service:{sa.name}" if sa else f"service:{r.service_account_id}"
        elif r.user_id:
            u = db.session.get(User, int(r.user_id)) if User else None
            owner = u.username if u else f"user:{r.user_id}"
        scopes = _parse_scopes(r.scopes)
        status = 'Revoked' if r.revoked_at else ('Expired' if (r.expires_at and r.expires_at < _now()) else 'Active')
        out.append({
            'id': r.id,
            'token_id': r.id,
            'name': r.name,
            'token_prefix': r.token_prefix,
            'owner_label': owner,
            'scopes_label': ', '.join(scopes) if scopes else '(none - denied)',
            'expires_at': r.expires_at.isoformat() if r.expires_at else '',
            'last_used_at': r.last_used_at.isoformat() if r.last_used_at else '',
            'status_label': status,
        })
    return out


def q_auth_token_created(context, params):
    actor = (context or {}).get('actor')
    if not (has_permission(actor, 'manage_users') or has_permission(actor, 'manage_system')):
        raise QFLanguageError('You do not have permission to view tokens.')
    # one-time secret stored in session by command
    try:
        from flask import session
        payload = session.pop('qf_last_created_token', None) or {}
    except Exception:
        payload = {}
    if not payload:
        return {'name': '', 'token_prefix': '', 'scopes_label': '', 'expires_at': '', 'token_plain': '(token is shown only once after creation)'}
    # only show to same user who created it
    if payload.get('created_by') != _actor_id(actor):
        return {'name': '', 'token_prefix': '', 'scopes_label': '', 'expires_at': '', 'token_plain': '(token is shown only once after creation)'}
    return payload


def q_auth_policies(context, params):
    _require_admin((context or {}).get('actor'), 'manage_system')
    AuthPolicies = _model('AuthPolicies')
    Role = _model('Role')
    rows = AuthPolicies.query.order_by(AuthPolicies.tenant_key.asc(), AuthPolicies.role_id.asc()).all()
    out = []
    for r in rows:
        role = db.session.get(Role, int(r.role_id)) if (r.role_id and Role) else None
        out.append({
            'id': r.id,
            'policy_id': r.id,
            'tenant_key': r.tenant_key,
            'role_id': r.role_id,
            'role_name': role.name if role else '(tenant default)',
            'require_2fa': bool(r.require_2fa),
            'require_2fa_label': 'Required' if r.require_2fa else 'Optional',
            'session_idle_minutes': r.session_idle_minutes,
            'session_absolute_hours': r.session_absolute_hours,
            'updated_at': r.updated_at.isoformat() if r.updated_at else None,
        })
    return out


def q_auth_my_2fa(context, params):
    actor = (context or {}).get('actor')
    if actor is None:
        raise QFLanguageError('Authentication required.')
    UserTwoFactor = _model('UserTwoFactor')
    target_id = (params or {}).get('target_user_id') or _actor_id(actor)
    try:
        target_id = int(target_id)
    except Exception:
        target_id = _actor_id(actor)
    if target_id != _actor_id(actor) and not _is_admin(actor):
        raise QFLanguageError('You do not have permission to manage another user\'s 2FA.')
    row = None
    if UserTwoFactor is not None:
        row = UserTwoFactor.query.filter_by(user_id=target_id, method='totp').first()
    status = 'Not enrolled'
    if row:
        status = 'Enabled' if row.enabled else 'Pending confirmation'
    pending = {}
    try:
        from flask import session
        pending = (session.get('qf_2fa_setup') or {}).get(str(target_id)) or {}
    except Exception:
        pending = {}
    return {
        'target_user_id': target_id,
        'operation': 'enroll',
        'otp_code': '',
        'two_factor_status': status,
        'setup_secret': pending.get('secret', ''),
        'otpauth_uri': pending.get('otpauth_uri', ''),
        'recovery_codes': '',
    }

# ------------------------- Commands ---------------------------------------

def cmd_auth_provider_save(context, data):
    actor = (context or {}).get('actor')
    _require_admin(actor, 'manage_system')
    AuthProviders = _model('AuthProviders')
    data = data or {}
    pid = data.get('provider_id')
    row = db.session.get(AuthProviders, int(pid)) if pid else None
    creating = row is None
    if creating:
        row = AuthProviders()
    row.name = (data.get('name') or '').strip()
    row.key = (data.get('key') or '').strip()
    row.provider_type = (data.get('provider_type') or '').strip().lower()
    row.enabled = str(data.get('enabled')).lower() in ('1', 'true', 'yes', 'on') or data.get('enabled') is True
    row.match_policy = (data.get('match_policy') or 'deny').strip().lower()
    if row.match_policy not in ('deny', 'provision', 'link_verified_email'):
        raise QFLanguageError('match_policy must be deny, provision, or link_verified_email.')
    if row.provider_type not in ('local', 'oidc', 'saml', 'ldap'):
        raise QFLanguageError('provider_type must be local, oidc, saml, or ldap.')
    if not row.name or not row.key:
        raise QFLanguageError('Name and key are required.')
    prov_role = data.get('provision_role_id')
    row.provision_role_id = int(prov_role) if prov_role not in (None, '', 0, '0') else None
    # non-secret config
    config = dict(row.config or {})
    for field in ('issuer_url', 'metadata_url', 'client_id', 'redirect_uri', 'scopes',
                  'authorization_endpoint', 'token_endpoint', 'userinfo_endpoint',
                  'ldap_url', 'ldap_base_dn', 'ldap_user_filter', 'bind_dn'):
        if field in data and data.get(field) not in (None, ''):
            config[field] = str(data.get(field)).strip()
        elif field in data and data.get(field) == '':
            config.pop(field, None)
    # support ldap bind dn alias
    if data.get('client_id') and row.provider_type == 'ldap':
        config['bind_dn'] = str(data.get('client_id')).strip()
    row.config = config
    # secret config - only update when a new secret is provided
    secrets_existing = dict(row.secret_config or {})
    new_secret = data.get('client_secret')
    if new_secret not in (None, '', REDACTED):
        key_name = 'bind_password' if row.provider_type == 'ldap' else 'client_secret'
        secrets_existing[key_name] = str(new_secret)
    row.secret_config = secrets_existing
    row.updated_by = _actor_id(actor)
    row.updated_at = _now()
    db.session.add(row)
    db.session.flush()
    _audit('auth_providers', row.id, 'CREATE' if creating else 'UPDATE',
           new={'key': row.key, 'type': row.provider_type, 'enabled': row.enabled,
                'match_policy': row.match_policy, 'summary': f'provider {row.key} saved'},
           actor=actor)
    db.session.commit()
    return {'provider_id': row.id, 'id': row.id, 'saved': True}


def cmd_auth_service_account_save(context, data):
    actor = (context or {}).get('actor')
    _require_admin(actor, 'manage_system')
    SA = _model('ServiceAccounts')
    data = data or {}
    sid = data.get('service_account_id')
    row = db.session.get(SA, int(sid)) if sid else None
    creating = row is None
    if creating:
        row = SA()
        row.created_by = _actor_id(actor)
    row.name = (data.get('name') or '').strip()
    if not row.name:
        raise QFLanguageError('Service account name is required.')
    role_id = data.get('role_id')
    if role_id in (None, '', 0, '0'):
        raise QFLanguageError('Service account role_id is required.')
    row.role_id = int(role_id)
    row.description = (data.get('description') or '').strip() or None
    row.is_active = str(data.get('is_active')).lower() in ('1', 'true', 'yes', 'on') or data.get('is_active') is True
    row.updated_at = _now()
    db.session.add(row)
    db.session.flush()
    _audit('service_accounts', row.id, 'CREATE' if creating else 'UPDATE',
           new={'name': row.name, 'role_id': row.role_id, 'is_active': row.is_active,
                'summary': f'service account {row.name} saved'},
           actor=actor)
    db.session.commit()
    return {'service_account_id': row.id, 'id': row.id, 'saved': True}


def cmd_auth_token_create(context, data):
    actor = (context or {}).get('actor')
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise QFLanguageError('Authentication required.')
    if not (has_permission(actor, 'manage_users') or has_permission(actor, 'manage_system') or has_permission(actor, 'view_dashboard')):
        # allow any logged-in user to create personal token? better require manage_users for safety in this system.
        raise QFLanguageError('You do not have permission to create API tokens.')
    PAT = _model('PersonalAccessTokens')
    SA = _model('ServiceAccounts')
    data = data or {}

    # Revoke flow (same form for simplicity)
    revoke_id = data.get('revoke_token_id')
    if revoke_id not in (None, '', 0, '0'):
        return cmd_auth_token_revoke(context, {'token_id': revoke_id, 'reason': data.get('revoke_reason')})

    name = (data.get('name') or '').strip()
    if not name:
        raise QFLanguageError('Token name is required.')
    scopes = _parse_scopes(data.get('scopes'))
    # default deny: omitted scopes means no access. Keep as empty list.
    # But never silently upgrade to '*'.
    sa_id = data.get('service_account_id')
    service_account_id = int(sa_id) if sa_id not in (None, '', 0, '0') else None
    if service_account_id is not None:
        _require_admin(actor, 'manage_system')
        sa = db.session.get(SA, service_account_id) if SA else None
        if sa is None:
            raise QFLanguageError('Service account not found.')
        if not sa.is_active:
            raise QFLanguageError('Service account is inactive.')
    else:
        # personal token bound to actor
        service_account_id = None

    # prevent privilege escalation: non-admin cannot mint service account tokens or * scopes for others.
    if '*' in scopes and not _is_admin(actor):
        raise QFLanguageError('Wildcard token scope requires admin permission.')

    expires_at = None
    raw_exp = (data.get('expires_at') or '').strip()
    if raw_exp:
        try:
            expires_at = datetime.fromisoformat(raw_exp.replace('Z', '+00:00')).replace(tzinfo=None)
        except Exception:
            raise QFLanguageError('expires_at must be ISO datetime (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS).')

    raw, prefix, token_hash = _new_token()
    row = PAT(
        name=name,
        token_prefix=prefix,
        token_hash=token_hash,
        user_id=_actor_id(actor) if service_account_id is None else None,
        service_account_id=service_account_id,
        scopes=scopes,
        expires_at=expires_at,
        created_by=_actor_id(actor),
        created_at=_now(),
    )
    db.session.add(row)
    db.session.flush()
    _audit('personal_access_tokens', row.id, 'CREATE',
           new={'name': name, 'token_prefix': prefix, 'scopes': scopes,
                'service_account_id': service_account_id,
                'expires_at': raw_exp or None,
                'summary': f'token {prefix} created'},
           actor=actor)
    db.session.commit()

    # one-time display via session (never logged)
    try:
        from flask import session
        session['qf_last_created_token'] = {
            'name': name,
            'token_prefix': prefix,
            'scopes_label': ', '.join(scopes) if scopes else '(none - denied)',
            'expires_at': raw_exp,
            'token_plain': raw,
            'created_by': _actor_id(actor),
        }
    except Exception:
        pass
    return {'token_id': row.id, 'id': row.id, 'token_prefix': prefix, 'created': True}


def cmd_auth_token_revoke(context, data):
    actor = (context or {}).get('actor')
    if actor is None or not getattr(actor, 'is_authenticated', False):
        raise QFLanguageError('Authentication required.')
    PAT = _model('PersonalAccessTokens')
    data = data or {}
    tid = data.get('token_id') or data.get('revoke_token_id')
    if not tid:
        raise QFLanguageError('token_id is required.')
    row = db.session.get(PAT, int(tid))
    if row is None:
        raise QFLanguageError('Token not found.')
    # owner or admin
    if row.user_id != _actor_id(actor) and not _is_admin(actor):
        raise QFLanguageError('You do not have permission to revoke this token.')
    if row.service_account_id and not _is_admin(actor):
        raise QFLanguageError('Only admins can revoke service-account tokens.')
    if row.revoked_at:
        return {'token_id': row.id, 'revoked': True}
    row.revoked_at = _now()
    row.revoked_by = _actor_id(actor)
    db.session.add(row)
    _audit('personal_access_tokens', row.id, 'REVOKE',
           new={'token_prefix': row.token_prefix, 'reason': (data.get('reason') or '').strip() or None,
                'summary': f'token {row.token_prefix} revoked'},
           actor=actor)
    db.session.commit()
    return {'token_id': row.id, 'revoked': True}

def cmd_auth_policy_save(context, data):
    actor = (context or {}).get('actor')
    _require_admin(actor, 'manage_system')
    AuthPolicies = _model('AuthPolicies')
    data = data or {}
    pid = data.get('policy_id')
    row = db.session.get(AuthPolicies, int(pid)) if pid else None
    creating = row is None
    if creating:
        row = AuthPolicies()
    row.tenant_key = (data.get('tenant_key') or 'default').strip() or 'default'
    role_id = data.get('role_id')
    row.role_id = int(role_id) if role_id not in (None, '', 0, '0') else None
    row.require_2fa = str(data.get('require_2fa')).lower() in ('1', 'true', 'yes', 'on') or data.get('require_2fa') is True
    try:
        row.session_idle_minutes = max(5, int(data.get('session_idle_minutes') or 30))
    except Exception:
        row.session_idle_minutes = 30
    try:
        row.session_absolute_hours = max(1, int(data.get('session_absolute_hours') or 12))
    except Exception:
        row.session_absolute_hours = 12
    row.updated_by = _actor_id(actor)
    row.updated_at = _now()
    db.session.add(row)
    db.session.flush()
    _audit('auth_policies', row.id, 'CREATE' if creating else 'UPDATE',
           new={'tenant_key': row.tenant_key, 'role_id': row.role_id,
                'require_2fa': row.require_2fa,
                'summary': f'auth policy saved for {row.tenant_key}'},
           actor=actor)
    db.session.commit()
    return {'policy_id': row.id, 'id': row.id, 'saved': True}


def _get_two_factor(user_id):
    UserTwoFactor = _model('UserTwoFactor')
    if UserTwoFactor is None:
        return None
    return UserTwoFactor.query.filter_by(user_id=int(user_id), method='totp').first()


def cmd_auth_2fa_manage(context, data):
    actor = (context or {}).get('actor')
    if actor is None:
        raise QFLanguageError('Authentication required.')
    data = data or {}
    op = (data.get('operation') or '').strip().lower()
    target_id = data.get('target_user_id') or _actor_id(actor)
    try:
        target_id = int(target_id)
    except Exception:
        target_id = _actor_id(actor)
    if target_id != _actor_id(actor) and not _is_admin(actor):
        raise QFLanguageError('Only admins can manage another user\'s 2FA.')
    User = _model('User')
    target = db.session.get(User, target_id)
    if target is None:
        raise QFLanguageError('Target user not found.')

    if op == 'enroll':
        if target_id != _actor_id(actor) and not _is_admin(actor):
            raise QFLanguageError('Not allowed.')
        secret = generate_totp_secret()
        uri = otpauth_uri(secret, getattr(target, 'username', str(target_id)))
        try:
            from flask import session
            bucket = session.get('qf_2fa_setup') or {}
            bucket[str(target_id)] = {'secret': secret, 'otpauth_uri': uri}
            session['qf_2fa_setup'] = bucket
        except Exception:
            pass
        _audit('user_two_factor', target_id, 'ENROLL_START',
               new={'user_id': target_id, 'summary': f'2fa enrollment started for {target.username}'},
               actor=actor)
        db.session.commit()
        return {'enrolled': False, 'setup_secret': secret, 'otpauth_uri': uri,
                'message': 'Secret generated. Confirm with a TOTP code to enable 2FA.'}

    if op == 'confirm':
        try:
            from flask import session
            bucket = session.get('qf_2fa_setup') or {}
            pending = bucket.get(str(target_id)) or {}
        except Exception:
            bucket, pending = {}, {}
        secret = pending.get('secret')
        if not secret:
            raise QFLanguageError('No pending 2FA enrollment found. Start enrollment first.')
        code = (data.get('otp_code') or '').strip()
        if not verify_totp(secret, code):
            _audit('user_two_factor', target_id, 'ENROLL_CONFIRM_FAILED',
                   new={'user_id': target_id, 'summary': '2fa confirm failed'}, actor=actor)
            db.session.commit()
            raise QFLanguageError('Invalid TOTP code.')
        UserTwoFactor = _model('UserTwoFactor')
        Recovery = _model('UserRecoveryCodes')
        row = _get_two_factor(target_id)
        creating = row is None
        if creating:
            row = UserTwoFactor(user_id=target_id, method='totp')
        row.secret_encrypted = _encrypt_secret(secret)
        row.enabled = True
        row.confirmed_at = _now()
        row.updated_at = _now()
        db.session.add(row)
        db.session.flush()
        # replace recovery codes
        if Recovery is not None:
            Recovery.query.filter_by(user_id=target_id).delete()
        codes = _generate_recovery_codes(8)
        for c in codes:
            db.session.add(Recovery(user_id=target_id, two_factor_id=row.id,
                                    code_hash=_hash_recovery_code(c), created_at=_now()))
        # clear pending
        try:
            from flask import session
            bucket = session.get('qf_2fa_setup') or {}
            bucket.pop(str(target_id), None)
            session['qf_2fa_setup'] = bucket
        except Exception:
            pass
        _audit('user_two_factor', row.id, 'ENABLED',
               new={'user_id': target_id, 'summary': f'2fa enabled for {target.username}'}, actor=actor)
        db.session.commit()
        return {'enabled': True, 'recovery_codes': codes,
                'message': '2FA enabled. Save recovery codes now; they are shown once.'}

    if op == 'disable':
        # issue says disable/reset requires admin permission
        _require_admin(actor, 'manage_users')
        row = _get_two_factor(target_id)
        if row is None:
            return {'disabled': True, 'message': '2FA was not enabled.'}
        Recovery = _model('UserRecoveryCodes')
        if Recovery is not None:
            Recovery.query.filter_by(user_id=target_id).delete()
        db.session.delete(row)
        _audit('user_two_factor', target_id, 'DISABLED',
               new={'user_id': target_id, 'summary': f'2fa disabled for {target.username}'}, actor=actor)
        db.session.commit()
        return {'disabled': True}

    if op == 'regenerate_recovery':
        _require_admin(actor, 'manage_users')
        row = _get_two_factor(target_id)
        if row is None or not row.enabled:
            raise QFLanguageError('2FA is not enabled for this user.')
        Recovery = _model('UserRecoveryCodes')
        if Recovery is not None:
            Recovery.query.filter_by(user_id=target_id).delete()
        codes = _generate_recovery_codes(8)
        for c in codes:
            db.session.add(Recovery(user_id=target_id, two_factor_id=row.id,
                                    code_hash=_hash_recovery_code(c), created_at=_now()))
        _audit('user_two_factor', row.id, 'RECOVERY_REGENERATED',
               new={'user_id': target_id, 'summary': f'recovery codes regenerated for {target.username}'},
               actor=actor)
        db.session.commit()
        return {'regenerated': True, 'recovery_codes': codes,
                'message': 'Recovery codes regenerated. Save them now; they are shown once.'}

    raise QFLanguageError('Unknown 2FA operation. Use enroll, confirm, disable, or regenerate_recovery.')


# ------------------------- Registration -----------------------------------

def _register():
    from hms.services.qf_domain import register
    for name, func in {
        'auth.provider.form': q_auth_provider_form,
        'auth.service_accounts': q_auth_service_accounts,
        'auth.tokens': q_auth_tokens,
        'auth.token_created': q_auth_token_created,
        'auth.policies': q_auth_policies,
        'auth.my_2fa': q_auth_my_2fa,
    }.items():
        register('domain.system', 'query', name, func)
    for name, func in {
        'auth.provider.save': cmd_auth_provider_save,
        'auth.service_account.save': cmd_auth_service_account_save,
        'auth.token.create': cmd_auth_token_create,
        'auth.token.revoke': cmd_auth_token_revoke,
        'auth.policy.save': cmd_auth_policy_save,
        'auth.2fa.manage': cmd_auth_2fa_manage,
    }.items():
        register('domain.system', 'command', name, func)


_register()

# ------------------------- SSO / provider test -----------------------------

def _provider_by_key(key):
    AuthProviders = _model('AuthProviders')
    if AuthProviders is None:
        return None
    return AuthProviders.query.filter_by(key=key).first()


def _provider_secret(provider, name, alt=None):
    secrets = dict(provider.secret_config or {})
    v = secrets.get(name) or (secrets.get(alt) if alt else None)
    return v or ''


def _http_json(method, url, *, headers=None, data=None, timeout=10):
    import urllib.request
    import urllib.error
    body = None
    req_headers = dict(headers or {})
    if data is not None:
        if isinstance(data, dict):
            body = urlencode(data).encode('utf-8')
            req_headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')
        elif isinstance(data, (str, bytes)):
            body = data.encode('utf-8') if isinstance(data, str) else data
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, {'raw': raw}
    except urllib.error.HTTPError as e:
        raw = e.read().decode('utf-8', errors='replace')
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {'error': 'http_error', 'status': e.code}
    except Exception:
        # Do not leak internal exception details (may contain secrets/URLs)
        return 0, {'error': 'connection_failed'}


def cmd_auth_provider_test(context, data):
    actor = (context or {}).get('actor')
    _require_admin(actor, 'manage_system')
    data = data or {}
    pid = data.get('provider_id') or data.get('id')
    key = data.get('provider_key') or data.get('key')
    AuthProviders = _model('AuthProviders')
    row = None
    if pid:
        row = db.session.get(AuthProviders, int(pid))
    elif key:
        row = _provider_by_key(str(key))
    if row is None:
        raise QFLanguageError('Provider not found.')
    config = dict(row.config or {})
    result = {'provider': row.key, 'type': row.provider_type, 'ok': False}
    try:
        if row.provider_type == 'oidc':
            issuer = (config.get('issuer_url') or config.get('metadata_url') or '').rstrip('/')
            if not issuer:
                result['message'] = 'Missing issuer_url.'
            else:
                url = issuer + '/.well-known/openid-configuration'
                status, payload = _http_json('GET', url, headers={'Accept': 'application/json'})
                if status == 200 and isinstance(payload, dict) and payload.get('issuer'):
                    result['ok'] = True
                    result['message'] = 'OIDC discovery document loaded.'
                    result['issuer'] = str(payload.get('issuer'))
                    result['authorization_endpoint'] = bool(payload.get('authorization_endpoint'))
                    result['token_endpoint'] = bool(payload.get('token_endpoint'))
                else:
                    result['message'] = 'OIDC discovery failed.'
        elif row.provider_type == 'ldap':
            ldap_url = (config.get('ldap_url') or '').strip()
            if not ldap_url:
                result['message'] = 'Missing ldap_url.'
            else:
                # basic connectivity check only (no bind with secrets in logs)
                import urllib.parse
                parsed = urllib.parse.urlparse(ldap_url)
                if parsed.scheme not in ('ldap', 'ldaps'):
                    result['message'] = 'LDAP URL must use ldap:// or ldaps://.'
                else:
                    result['ok'] = True
                    result['message'] = 'LDAP configuration looks structurally valid (connectivity/bind not fully verified in this test).'
        elif row.provider_type == 'saml':
            meta = (config.get('metadata_url') or config.get('issuer_url') or '').strip()
            if meta:
                status, payload = _http_json('GET', meta, headers={'Accept': 'application/xml,text/xml,*/*'})
                result['ok'] = status == 200
                result['message'] = 'SAML metadata endpoint reachable.' if status == 200 else 'SAML metadata fetch failed.'
            else:
                # config-only validation
                missing = [k for k in ('sso_url',) if not config.get(k) and not config.get('issuer_url')]
                result['ok'] = len(missing) == 0
                result['message'] = 'SAML configuration saved.' if result['ok'] else 'Missing SAML SSO URL/metadata.'
        elif row.provider_type == 'local':
            result['ok'] = True
            result['message'] = 'Local password provider is built in.'
        else:
            result['message'] = 'Unknown provider type.'
    except Exception:
        result['ok'] = False
        result['message'] = 'Provider test failed.'
    _audit('auth_providers', row.id, 'TEST',
           new={'provider': row.key, 'type': row.provider_type, 'ok': result['ok'],
                'summary': f"provider {row.key} test {'ok' if result['ok'] else 'failed'}"},
           actor=actor)
    db.session.commit()
    return result


def sso_start(provider_key, redirect_uri=None):
    provider = _provider_by_key(provider_key)
    if provider is None or not provider.enabled:
        raise QFLanguageError('Provider not found or disabled.')
    if provider.provider_type != 'oidc':
        raise QFLanguageError('Only OIDC start flow is implemented in this generic endpoint.')
    config = dict(provider.config or {})
    issuer = (config.get('issuer_url') or '').rstrip('/')
    if not issuer:
        raise QFLanguageError('Provider missing issuer_url.')
    # discover
    status, disc = _http_json('GET', issuer + '/.well-known/openid-configuration', headers={'Accept': 'application/json'})
    auth_ep = config.get('authorization_endpoint') or (disc.get('authorization_endpoint') if isinstance(disc, dict) else None)
    if not auth_ep:
        raise QFLanguageError('Provider authorization endpoint unavailable.')
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    try:
        from flask import session
        session['qf_sso_state'] = state
        session['qf_sso_nonce'] = nonce
        session['qf_sso_provider'] = provider_key
        session['qf_sso_redirect'] = redirect_uri or '/'
    except Exception:
        pass
    client_id = config.get('client_id') or ''
    callback = config.get('redirect_uri') or redirect_uri or ''
    scopes = config.get('scopes') or 'openid email profile'
    params = {
        'response_type': 'code',
        'client_id': client_id,
        'redirect_uri': callback,
        'scope': scopes,
        'state': state,
        'nonce': nonce,
    }
    return auth_ep + ('&' if '?' in auth_ep else '?') + urlencode(params)


def _decode_jwt_payload_unverified(token):
    # Minimal decode (no signature verification here) - used only after direct
    # token endpoint response over TLS; we validate iss/aud/nonce/email_verified.
    try:
        parts = token.split('.')
        if len(parts) < 2:
            return {}
        payload = parts[1] + '=' * ((4 - len(parts[1]) % 4) % 4)
        return json.loads(base64.urlsafe_b64decode(payload.encode('ascii')).decode('utf-8'))
    except Exception:
        return {}


def sso_callback(provider_key, request_args):
    provider = _provider_by_key(provider_key)
    if provider is None or not provider.enabled:
        raise QFLanguageError('Provider not found or disabled.')
    if provider.provider_type != 'oidc':
        raise QFLanguageError('Only OIDC callback is implemented in this generic endpoint.')
    from flask import session
    state = request_args.get('state')
    if not state or state != session.get('qf_sso_state'):
        raise QFLanguageError('Invalid SSO state.')
    if session.get('qf_sso_provider') != provider_key:
        raise QFLanguageError('SSO provider mismatch.')
    code = request_args.get('code')
    if not code:
        err = request_args.get('error') or 'missing_code'
        raise QFLanguageError(f'SSO callback failed: {err}')
    config = dict(provider.config or {})
    issuer = (config.get('issuer_url') or '').rstrip('/')
    status, disc = _http_json('GET', issuer + '/.well-known/openid-configuration', headers={'Accept': 'application/json'})
    token_ep = config.get('token_endpoint') or (disc.get('token_endpoint') if isinstance(disc, dict) else None)
    userinfo_ep = config.get('userinfo_endpoint') or (disc.get('userinfo_endpoint') if isinstance(disc, dict) else None)
    if not token_ep:
        raise QFLanguageError('Provider token endpoint unavailable.')
    client_id = config.get('client_id') or ''
    client_secret = _provider_secret(provider, 'client_secret')
    redirect_uri = config.get('redirect_uri') or ''
    status, tok = _http_json('POST', token_ep, data={
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri,
        'client_id': client_id,
        'client_secret': client_secret,
    }, headers={'Accept': 'application/json'})
    if status != 200 or not isinstance(tok, dict) or tok.get('error'):
        raise QFLanguageError('Token exchange failed.')
    id_claims = _decode_jwt_payload_unverified(tok.get('id_token') or '')
    access_token = tok.get('access_token')
    userinfo = {}
    if access_token and userinfo_ep:
        st2, ui = _http_json('GET', userinfo_ep, headers={'Authorization': f'Bearer {access_token}', 'Accept': 'application/json'})
        if st2 == 200 and isinstance(ui, dict):
            userinfo = ui
    claims = {}
    claims.update(id_claims if isinstance(id_claims, dict) else {})
    claims.update(userinfo if isinstance(userinfo, dict) else {})

    # validate basic claims
    iss = claims.get('iss')
    if issuer and iss and str(iss).rstrip('/') != issuer.rstrip('/'):
        raise QFLanguageError('Issuer mismatch.')
    aud = claims.get('aud')
    if aud and client_id:
        if isinstance(aud, list):
            ok_aud = client_id in aud
        else:
            ok_aud = str(aud) == client_id
        if not ok_aud:
            raise QFLanguageError('Audience mismatch.')
    nonce = session.get('qf_sso_nonce')
    if nonce and claims.get('nonce') and claims.get('nonce') != nonce:
        raise QFLanguageError('Nonce mismatch.')

    subject = str(claims.get('sub') or '').strip()
    email = (claims.get('email') or '').strip().lower() or None
    email_verified = claims.get('email_verified')
    # CRITICAL: missing email_verified must NOT be treated as verified.
    email_verified = True if email_verified is True else False

    if not subject:
        raise QFLanguageError('Provider did not return a subject.')

    user = _resolve_sso_user(provider, subject=subject, email=email, email_verified=email_verified, claims=claims)
    # link/update identity
    _upsert_identity(provider, user, subject=subject, email=email, email_verified=email_verified, claims=claims)
    _audit('auth_identities', user.id, 'SSO_LOGIN',
           new={'provider': provider.key, 'subject': subject, 'email_verified': email_verified,
                'summary': f'sso login via {provider.key}'}, actor=user)
    db.session.commit()
    # clear sso session state
    for k in ('qf_sso_state', 'qf_sso_nonce', 'qf_sso_provider'):
        session.pop(k, None)
    next_page = session.pop('qf_sso_redirect', None) or '/'
    return user, next_page


def _resolve_sso_user(provider, *, subject, email, email_verified, claims):
    AuthIdentities = _model('AuthIdentities')
    User = _model('User')
    # 1) existing subject link wins
    ident = AuthIdentities.query.filter_by(provider_key=provider.key, subject=subject).first()
    if ident:
        user = db.session.get(User, int(ident.user_id))
        if user and user.is_active:
            return user
        raise QFLanguageError('Linked user is inactive.')

    # 2) no subject link: follow explicit policy
    policy = (provider.match_policy or 'deny').strip().lower()
    if policy == 'link_verified_email':
        if not email or not email_verified:
            raise QFLanguageError('Verified email required to link account.')
        user = User.query.filter_by(email=email).first()
        if user and user.is_active:
            return user
        raise QFLanguageError('No matching active user for verified email.')
    if policy == 'provision':
        if not email or not email_verified:
            raise QFLanguageError('Verified email required for provisioning.')
        existing = User.query.filter((User.email == email)).first()
        if existing:
            # do not auto-link to existing by email unless explicitly allowed above
            raise QFLanguageError('Account exists but is not linked to this provider subject.')
        # provision new user (explicit policy)
        username_base = (email.split('@')[0] or f'sso_{provider.key}_{secrets.token_hex(3)}')[:40]
        username = username_base
        n = 1
        while User.query.filter_by(username=username).first():
            n += 1
            username = f"{username_base}{n}"[:50]
        from werkzeug.security import generate_password_hash
        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(secrets.token_urlsafe(24)),
            first_name=(claims.get('given_name') or claims.get('name') or username)[:100],
            last_name=(claims.get('family_name') or 'SSO')[:100],
            role_id=provider.provision_role_id,
            active=True,
        )
        db.session.add(user)
        db.session.flush()
        _audit('users', user.id, 'SSO_PROVISION',
               new={'provider': provider.key, 'email': email, 'subject': subject,
                    'summary': f'user provisioned via {provider.key}'}, actor=None)
        return user
    # default deny
    raise QFLanguageError('No linked identity for this provider subject and policy denies automatic access.')


def _upsert_identity(provider, user, *, subject, email, email_verified, claims):
    AuthIdentities = _model('AuthIdentities')
    ident = AuthIdentities.query.filter_by(provider_key=provider.key, subject=subject).first()
    if ident is None:
        ident = AuthIdentities(provider_id=provider.id, provider_key=provider.key,
                               subject=subject, user_id=user.id)
    ident.user_id = user.id
    ident.email = email
    ident.email_verified = bool(email_verified)
    ident.profile = {'name': claims.get('name'), 'preferred_username': claims.get('preferred_username')}
    ident.last_login_at = _now()
    db.session.add(ident)
    return ident


# register test command
def _register_more():
    from hms.services.qf_domain import register
    register('domain.system', 'command', 'auth.provider.test', cmd_auth_provider_test)

_register_more()


def ldap_authenticate(provider_key, username, password):
    provider = _provider_by_key(provider_key)
    if provider is None or not provider.enabled:
        raise QFLanguageError('Provider not found or disabled.')
    if provider.provider_type != 'ldap':
        raise QFLanguageError('Provider is not LDAP.')
    config = dict(provider.config or {})
    ldap_url = (config.get('ldap_url') or '').strip()
    base_dn = (config.get('ldap_base_dn') or '').strip()
    user_filter = (config.get('ldap_user_filter') or '(uid={username})').strip()
    if not ldap_url or not base_dn:
        raise QFLanguageError('LDAP provider is not configured.')
    try:
        import ldap3  # optional dependency
    except Exception:
        raise QFLanguageError('LDAP connector is not available on this server.')
    # Bind/search as service account if configured
    bind_dn = config.get('bind_dn') or config.get('client_id') or ''
    bind_password = _provider_secret(provider, 'bind_password', 'client_secret')
    server = ldap3.Server(ldap_url, get_info=ldap3.NONE)
    try:
        if bind_dn:
            conn = ldap3.Connection(server, user=bind_dn, password=bind_password, auto_bind=True)
        else:
            conn = ldap3.Connection(server, auto_bind=True)
    except Exception:
        raise QFLanguageError('LDAP service bind failed.')
    safe_username = username.replace('\\', '').replace('(', '').replace(')', '').replace('*', '')
    search_filter = user_filter.replace('{username}', safe_username)
    conn.search(base_dn, search_filter, attributes=['uid', 'mail', 'cn', 'givenName', 'sn'])
    if not conn.entries:
        raise QFLanguageError('Invalid LDAP credentials.')
    entry = conn.entries[0]
    user_dn = str(entry.entry_dn)
    # verify user password by binding
    try:
        user_conn = ldap3.Connection(server, user=user_dn, password=password, auto_bind=True)
        user_conn.unbind()
    except Exception:
        raise QFLanguageError('Invalid LDAP credentials.')
    subject = user_dn
    email = str(getattr(entry, 'mail', '') or '').lower() or None
    # LDAP directory email is not a verified email assertion in the OIDC sense;
    # treat as not verified unless policy allows explicit link by subject.
    claims = {'name': str(getattr(entry, 'cn', '') or username), 'preferred_username': username}
    user = _resolve_sso_user(provider, subject=subject, email=email, email_verified=False, claims=claims)
    _upsert_identity(provider, user, subject=subject, email=email, email_verified=False, claims=claims)
    _audit('auth_identities', user.id, 'LDAP_LOGIN',
           new={'provider': provider.key, 'subject': subject, 'summary': f'ldap login via {provider.key}'}, actor=user)
    db.session.commit()
    return user
