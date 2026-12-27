"""Enterprise authentication primitives for Qrokflow (issue #6).

This module intentionally uses the Python standard library plus the
project's existing Flask/SQLAlchemy dependencies.  It provides:

* authenticated encryption for provider secrets and TOTP seeds;
* RFC 6238 TOTP, recovery codes and token helpers;
* scoped personal and service-account API tokens;
* authentication provider configuration, validation and seeding;
* OIDC/OAuth2, SAML and LDAP sign-in helpers;
* SSO identity linking and optional just-in-time provisioning.

Secrets are never written to logs or audit rows.  Database models and Flask
helpers are imported lazily so this module can be imported from scripts and
seeds before the application has been created.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# Errors and small helpers
# ---------------------------------------------------------------------------

class AuthError(Exception):
    """Domain error carrying an HTTP status code and safe user message."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code


def _utcnow() -> datetime:
    """Return a naive UTC timestamp matching SQLAlchemy TIMESTAMP columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_naive_utc(value: Any) -> datetime | None:
    if value is None or value == '':
        return None
    if isinstance(value, str):
        return _parse_iso(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    raise ValueError('Expected a datetime value.')


def _parse_iso(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError('Expected an ISO timestamp string.')
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat()
    return str(value)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'y', 'on', 't'):
        return True
    if text in ('0', 'false', 'no', 'n', 'off', 'f', ''):
        return False
    return default


def _to_int(value: Any, field: str = 'id') -> int:
    if isinstance(value, bool):
        raise AuthError(f'Invalid {field}.', 400)
    try:
        result = int(str(value).strip())
    except (TypeError, ValueError):
        raise AuthError(f'Invalid {field}.', 400)
    return result


def _model(name: str):
    """Resolve a core ORM model lazily."""
    from hms import models
    model = getattr(models, name, None)
    if model is None:
        raise AuthError('Required data model is not available.', 500)
    return model


def _session():
    from hms.extensions import db
    return db.session


def _audit(table: str, record_id: int, action: str, old_values=None,
           new_values=None, user_id=None) -> None:
    from hms.utils import log_audit_event
    log_audit_event(table, record_id, action, old_values=old_values,
                    new_values=new_values, user_id=user_id)


# ---------------------------------------------------------------------------
# Authenticated secret encryption
# ---------------------------------------------------------------------------

_ENC_PREFIX = 'enc:v1:'


def _app_secret() -> str:
    """Return the active application secret without importing Flask eagerly."""
    try:
        from flask import current_app, has_app_context
        if has_app_context():
            value = current_app.config.get('SECRET_KEY') or getattr(
                current_app, 'secret_key', None)
            if value:
                return str(value)
    except Exception:
        pass
    env_value = os.environ.get('SECRET_KEY') or os.environ.get('SESSION_SECRET')
    if env_value:
        return env_value
    try:
        from hms.config import Config
        value = getattr(Config, 'SECRET_KEY', None)
        if value:
            return str(value)
    except Exception:
        pass
    return 'hospital-mgmt-dev-secret-key'


def _derived_keys() -> tuple[bytes, bytes]:
    master = hashlib.sha256(
        ('qf-auth-secrets-v1:' + _app_secret()).encode('utf-8')).digest()
    key_enc = hmac.new(master, b'encryption', hashlib.sha256).digest()
    key_mac = hmac.new(master, b'authentication', hashlib.sha256).digest()
    return key_enc, key_mac


def _keystream_xor(data: bytes, nonce: bytes, key_enc: bytes) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < len(data):
        block = hmac.new(
            key_enc, nonce + counter.to_bytes(4, 'big'),
            hashlib.sha256).digest()
        chunk = data[len(out):len(out) + len(block)]
        out.extend(a ^ b for a, b in zip(chunk, block))
        counter += 1
    return bytes(out)


def encrypt_secret(value: str) -> str:
    """Encrypt a secret using a stdlib HMAC-CTR construction.

    Format: ``enc:v1:`` + base64url(nonce || ciphertext || tag).
    Empty values are stored as an empty string.
    """
    if value is None or value == '':
        return ''
    if not isinstance(value, str):
        value = str(value)
    key_enc, key_mac = _derived_keys()
    nonce = os.urandom(16)
    ciphertext = _keystream_xor(value.encode('utf-8'), nonce, key_enc)
    tag = hmac.new(key_mac, nonce + ciphertext, hashlib.sha256).digest()
    blob = base64.urlsafe_b64encode(nonce + ciphertext + tag).decode('ascii')
    return _ENC_PREFIX + blob


def decrypt_secret(value: str) -> str:
    """Decrypt a value produced by :func:`encrypt_secret`.

    Missing values return ``''``. Malformed or tampered values raise
    :class:`AuthError` without echoing any stored material.
    """
    if value is None or value == '':
        return ''
    if not isinstance(value, str) or not value.startswith(_ENC_PREFIX):
        raise AuthError('Could not decrypt stored secret.')
    try:
        blob = base64.urlsafe_b64decode(
            value[len(_ENC_PREFIX):].encode('ascii'))
        if len(blob) < 16 + 32:
            raise ValueError('short ciphertext')
        nonce = blob[:16]
        tag = blob[-32:]
        ciphertext = blob[16:-32]
        key_enc, key_mac = _derived_keys()
        expected = hmac.new(key_mac, nonce + ciphertext,
                            hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise ValueError('bad tag')
        plain = _keystream_xor(ciphertext, nonce, key_enc)
        return plain.decode('utf-8')
    except AuthError:
        raise
    except Exception:
        raise AuthError('Could not decrypt stored secret.')


# ---------------------------------------------------------------------------
# TOTP and recovery codes (RFC 6238)
# ---------------------------------------------------------------------------

def _b32decode(secret: str) -> bytes:
    text = str(secret or '').strip().replace(' ', '').upper()
    if not text:
        raise ValueError('empty secret')
    padding = '=' * ((8 - len(text) % 8) % 8)
    return base64.b32decode(text + padding, casefold=True)


def generate_totp_secret() -> str:
    """Return a base32 encoded 160-bit TOTP secret."""
    return base64.b32encode(os.urandom(20)).decode('ascii').rstrip('=')


def _totp_at_counter(key: bytes, counter: int, digits: int = 6) -> str:
    digest = hmac.new(key, struct.pack('>Q', counter),
                      hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = ((digest[offset] & 0x7F) << 24) | (
        digest[offset + 1] << 16) | (
        digest[offset + 2] << 8) | digest[offset + 3]
    return str(binary % (10 ** digits)).zfill(digits)


def _totp_timestamp(at: Any = None) -> float:
    if at is None:
        return time.time()
    if isinstance(at, datetime):
        if at.tzinfo is not None:
            return at.timestamp()
        return at.replace(tzinfo=timezone.utc).timestamp()
    return float(at)


def totp_code(secret: str, at=None, digits: int = 6, step: int = 30) -> str:
    """Compute the TOTP code for *secret* at the given time."""
    key = _b32decode(secret)
    timestamp = _totp_timestamp(at)
    counter = int(timestamp // int(step))
    return _totp_at_counter(key, counter, int(digits))


def verify_totp(secret: str, code: str, at=None, window: int = 1) -> bool:
    """Verify a TOTP code allowing +/- *window* time steps."""
    if code is None:
        return False
    candidate = str(code).strip().replace(' ', '')
    if not candidate or not candidate.isdigit():
        return False
    try:
        key = _b32decode(secret)
        timestamp = _totp_timestamp(at)
        counter = int(timestamp // 30)
        digits = len(candidate)
        if digits < 6 or digits > 10:
            return False
        for offset in range(-int(window), int(window) + 1):
            if counter + offset < 0:
                continue
            expected = _totp_at_counter(key, counter + offset, digits)
            if hmac.compare_digest(candidate, expected):
                return True
        return False
    except Exception:
        return False


def totp_uri(secret: str, account: str, issuer: str = 'HealthOS') -> str:
    """Build an otpauth:// provisioning URI."""
    label = f'{issuer}:{account}'
    params = urllib.parse.urlencode([
        ('secret', secret),
        ('issuer', issuer),
        ('algorithm', 'SHA1'),
        ('digits', '6'),
        ('period', '30'),
    ])
    return f'otpauth://totp/{urllib.parse.quote(label, safe=":")}?{params}'


_RECOVERY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def generate_recovery_codes() -> list[str]:
    """Generate eight unique ten-character recovery codes."""
    codes: list[str] = []
    seen: set[str] = set()
    while len(codes) < 8:
        body = ''.join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        code = f'{body[:5]}-{body[5:]}'
        if code in seen:
            continue
        seen.add(code)
        codes.append(code)
    return codes


def hash_recovery_code(code: str) -> str:
    """Return the canonical SHA-256 hex hash of a recovery code."""
    normalized = re.sub(r'[\s-]+', '', str(code or '')).upper()
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def store_recovery_codes(user_id: int, codes: Iterable[str]) -> int:
    """Store hashed recovery codes for a user; return the count stored."""
    RecoveryCode = _model('RecoveryCode')
    session = _session()
    uid = _to_int(user_id, 'user_id')
    count = 0
    for code in codes or []:
        if not str(code or '').strip():
            continue
        record = RecoveryCode(user_id=uid,
                              code_hash=hash_recovery_code(code))
        session.add(record)
        count += 1
    session.flush()
    return count


def consume_recovery_code(user, code: str) -> bool:
    """Consume one unused recovery code for *user*.

    Returns ``True`` when a matching unused code was marked as used.
    Unknown, already-used and empty codes return ``False``.
    """
    if user is None or code is None:
        return False
    RecoveryCode = _model('RecoveryCode')
    session = _session()
    user_id = getattr(user, 'id', user)
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return False
    code_hash = hash_recovery_code(code)
    record = RecoveryCode.query.filter_by(
        user_id=user_id, code_hash=code_hash, used_at=None).first()
    if record is None:
        return False
    record.used_at = _utcnow()
    session.flush()
    _audit('recovery_codes', record.id, 'RECOVERY_CODE_USED',
           new_values={'user_id': user_id}, user_id=user_id)
    return True


def count_unused_recovery_codes(user_id: int) -> int:
    """Count recovery codes not yet consumed for a user."""
    RecoveryCode = _model('RecoveryCode')
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    return RecoveryCode.query.filter_by(user_id=uid, used_at=None).count()


# ---------------------------------------------------------------------------
# API tokens
# ---------------------------------------------------------------------------

def generate_token() -> str:
    """Generate a new raw API token (only shown once to the caller)."""
    return 'qft_' + secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    """Return the SHA-256 hex digest stored for an API token."""
    return hashlib.sha256(str(raw or '').encode('utf-8')).hexdigest()


def parse_scopes(scopes) -> list[str]:
    """Normalize token scopes from a list, JSON string or delimited text."""
    if scopes is None:
        return []
    if isinstance(scopes, dict):
        scopes = scopes.get('scopes', scopes.get('scope'))
        if scopes is None:
            return []
    if isinstance(scopes, str):
        text = scopes.strip()
        if not text:
            return []
        if text.startswith('['):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, (list, tuple)):
                    return parse_scopes(parsed)
            except Exception:
                pass
        raw_items = re.split(r'[,\s]+', text)
    elif isinstance(scopes, (list, tuple, set)):
        raw_items = []
        for item in scopes:
            if isinstance(item, str):
                raw_items.extend(re.split(r'[,\s]+', item))
            elif item is not None:
                raw_items.append(str(item))
    else:
        raw_items = re.split(r'[,\s]+', str(scopes))

    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        cleaned = str(item or '').strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        result.append(cleaned)
    return result


def scope_allows(scopes, kind: str, name: str = '', page: str = '') -> bool:
    """Return True if a token scope set permits an endpoint call.

    Supported scopes include ``*``, ``api:*``, ``read``/``query:*``,
    ``write``/``action:*``, ``export:*``, ``page:<page>`` and wildcard
    function patterns such as ``query:patient.*``.
    """
    parsed = [str(item).strip().lower() for item in parse_scopes(scopes)]
    if not parsed:
        return False
    if any(item in ('*', 'api', 'api:*') for item in parsed):
        return True

    raw_kind = str(kind or '').strip().lower()
    if raw_kind in ('query', 'queries', 'read', 'read:query'):
        target = 'query'
    elif raw_kind in ('action', 'actions', 'write', 'write:action',
                      'command', 'commands'):
        target = 'action'
    elif raw_kind in ('export', 'exports'):
        target = 'export'
    elif raw_kind in ('auth', 'admin'):
        target = 'auth'
    else:
        target = raw_kind

    name_l = str(name or '').strip().lower()
    page_l = str(page or '').strip().lower()

    def _match(value: str, pattern: str) -> bool:
        if pattern == '*':
            return True
        return fnmatchcase(value, pattern.lower())

    query_aliases = {'query', 'queries', 'read'}
    action_aliases = {'action', 'actions', 'write'}
    export_aliases = {'export', 'exports'}

    for scope in parsed:
        if scope in ('query', 'queries', 'read', 'read:query'):
            if target == 'query':
                return True
        if scope in ('action', 'actions', 'write', 'write:action'):
            if target == 'action':
                return True
        if scope in export_aliases:
            if target == 'export':
                return True
        if scope == 'auth' and target == 'auth':
            return True

        if ':' not in scope:
            continue
        prefix, pattern = scope.split(':', 1)
        pattern = pattern.strip()
        if not pattern:
            continue

        if prefix in query_aliases:
            if target == 'query':
                if prefix == 'read' and pattern == 'query':
                    return True
                if pattern == '*' or _match(name_l, pattern):
                    return True
        elif prefix in action_aliases:
            if target == 'action':
                if prefix == 'write' and pattern == 'action':
                    return True
                if pattern == '*' or _match(name_l, pattern):
                    return True
        elif prefix in export_aliases:
            if target == 'export' and _match(name_l, pattern):
                return True
        elif prefix == 'page':
            if target in ('query', 'action') and page_l and _match(page_l, pattern):
                return True
        elif prefix == 'auth':
            if target == 'auth' and (pattern == '*' or _match(name_l, pattern)):
                return True
    return False


def serialize_token(token) -> dict:
    """Serialize an ApiToken without exposing its hash or raw value."""
    sa = getattr(token, 'service_account', None)
    user = getattr(token, 'user', None)
    if token.service_account_id:
        owner_type = 'service_account'
        owner = (getattr(sa, 'name', None) or getattr(sa, 'slug', None)
                 if sa is not None else None)
    else:
        owner_type = 'user'
        owner = getattr(user, 'username', None) if user is not None else None

    expires_at = _as_naive_utc(getattr(token, 'expires_at', None))
    revoked_at = _as_naive_utc(getattr(token, 'revoked_at', None))
    active = revoked_at is None and (
        expires_at is None or expires_at > _utcnow())
    return {
        'id': getattr(token, 'id', None),
        'name': getattr(token, 'name', None),
        'token_prefix': getattr(token, 'token_prefix', None),
        'user_id': getattr(token, 'user_id', None),
        'service_account_id': getattr(token, 'service_account_id', None),
        'owner_type': owner_type,
        'owner': owner if owner is not None else getattr(token, 'owner', None),
        'scopes': parse_scopes(getattr(token, 'scopes', None)),
        'expires_at': _iso(expires_at),
        'revoked_at': _iso(revoked_at),
        'last_used_at': _iso(_as_naive_utc(getattr(token, 'last_used_at', None))),
        'active': active,
        'created_at': _iso(_as_naive_utc(getattr(token, 'created_at', None))),
    }


def is_admin_actor(actor) -> bool:
    """Return True for a human session user with administrative rights.

    API-token principals are never administrators for auth management.
    """
    if actor is None:
        return False
    if getattr(actor, 'is_api_token', False):
        return False
    if getattr(actor, 'is_authenticated', True) is False:
        return False
    if getattr(actor, 'active', True) is False:
        return False
    role = getattr(actor, 'role', None)
    if role is None:
        role_id = getattr(actor, 'role_id', None)
        if role_id is not None:
            try:
                Role = _model('Role')
                session = _session()
                role = session.get(Role, role_id)
            except Exception:
                role = None
    if role is None:
        return False
    if getattr(role, 'is_db_admin', False):
        return True
    if str(getattr(role, 'name', '') or '') == 'Admin':
        return True
    try:
        from hms.utils import has_permission
        for permission in ('manage_system', 'manage_roles', 'manage_users'):
            if has_permission(actor, permission):
                return True
    except Exception:
        pass
    return False


def _load_auth_policy() -> dict:
    try:
        data = load_auth_yaml()
        auth = data.get('auth') if isinstance(data, dict) else {}
        return auth if isinstance(auth, dict) else {}
    except Exception:
        return {}


def mint_token(actor, payload: dict) -> dict:
    """Mint a scoped personal or service-account API token."""
    if actor is None or getattr(actor, 'is_authenticated', True) is False:
        raise AuthError('Authentication required.', 401)
    if getattr(actor, 'is_api_token', False):
        raise AuthError('API tokens cannot mint new tokens.', 403)
    if not getattr(actor, 'id', None):
        raise AuthError('Authentication required.', 401)
    if not isinstance(payload, dict):
        try:
            payload = dict(payload)
        except Exception:
            raise AuthError('Invalid token request.', 400)

    admin = is_admin_actor(actor)
    actor_id = int(actor.id)
    ApiToken = _model('ApiToken')
    session = _session()

    sa_raw = payload.get('service_account_id')
    user_raw = payload.get('user_id')
    if sa_raw in ('', None):
        sa_raw = None
    if user_raw in ('', None):
        user_raw = None
    if sa_raw is not None and user_raw is not None:
        raise AuthError(
            'Specify either service_account_id or user_id, not both.', 400)

    service_account = None
    user = None
    if sa_raw is not None:
        if not admin:
            raise AuthError(
                'Only administrators can mint service-account tokens.', 403)
        ServiceAccount = _model('ServiceAccount')
        sa_id = _to_int(sa_raw, 'service account id')
        service_account = session.get(ServiceAccount, sa_id)
        if service_account is None:
            raise AuthError('Service account not found.', 404)
        if not getattr(service_account, 'active', True):
            raise AuthError('Service account is disabled.', 400)
        user_id = None
        service_account_id = service_account.id
    elif user_raw is not None:
        target_id = _to_int(user_raw, 'user id')
        if target_id != actor_id and not admin:
            raise AuthError(
                'Only administrators can mint tokens for other users.', 403)
        User = _model('User')
        user = session.get(User, target_id)
        if user is None:
            raise AuthError('User not found.', 404)
        if not getattr(user, 'active', True):
            raise AuthError('User is disabled.', 400)
        user_id = user.id
        service_account_id = None
    else:
        User = _model('User')
        user = session.get(User, actor_id)
        if user is None:
            raise AuthError('User not found.', 404)
        if not getattr(user, 'active', True):
            raise AuthError('User is disabled.', 400)
        user_id = actor_id
        service_account_id = None

    if 'scopes' in payload or 'scope' in payload:
        scopes = parse_scopes(payload.get('scopes',
                                          payload.get('scope')))
    else:
        scopes = ['*'] if admin else ['query:*']

    if not admin:
        for scope in scopes:
            lowered = scope.lower().strip()
            if lowered in ('*', 'all', 'api', 'api:*', 'page', 'page:*'):
                raise AuthError(
                    'Only administrators can request the wildcard scope.', 403)
            if lowered == 'auth' or lowered.startswith('auth:'):
                raise AuthError(
                    'Only administrators can request authentication scopes.', 403)

    expires_at = payload.get('expires_at')
    if expires_at not in (None, ''):
        try:
            expires_dt = _as_naive_utc(expires_at)
        except Exception:
            raise AuthError('Invalid token expiry.', 400)
        if expires_dt is None or expires_dt <= _utcnow():
            raise AuthError('Token expiry must be in the future.', 400)
    else:
        days_raw = payload.get(
            'expires_in_days',
            payload.get('expiry_days'))
        if days_raw in (None, ''):
            policy = _load_auth_policy()
            days_raw = (policy.get('tokens') or {}).get(
                'default_expiry_days', 30)
        try:
            days = int(days_raw)
        except (TypeError, ValueError):
            raise AuthError(
                'Expiry days must be a whole number between 1 and 3650.', 400)
        if days < 1 or days > 3650:
            raise AuthError(
                'Expiry days must be between 1 and 3650.', 400)
        expires_dt = _utcnow() + timedelta(days=days)

    name = str(payload.get('name') or 'API token').strip() or 'API token'
    if len(name) > 200:
        name = name[:200]

    raw_token = generate_token()
    token = ApiToken(
        name=name,
        token_hash=hash_token(raw_token),
        token_prefix=raw_token[:12],
        user_id=user_id,
        service_account_id=service_account_id,
        scopes=scopes,
        expires_at=expires_dt,
        created_by=actor_id,
    )
    session.add(token)
    session.flush()

    safe_values = {
        'name': name,
        'scopes': scopes,
        'user_id': user_id,
        'service_account_id': service_account_id,
        'expires_at': _iso(expires_dt),
    }
    _audit('api_tokens', token.id, 'TOKEN_CREATED',
           new_values=safe_values, user_id=actor_id)

    result = serialize_token(token)
    result.update({
        'token': raw_token,
        'token_id': token.id,
        'message': 'Token created. Copy it now; it will not be shown again.',
    })
    return result


def revoke_token(actor, token_id) -> dict:
    """Revoke an API token (administrators or the personal token owner)."""
    if actor is None:
        raise AuthError('Authentication required.', 401)
    ApiToken = _model('ApiToken')
    session = _session()
    try:
        tid = int(token_id)
    except (TypeError, ValueError, OverflowError):
        raise AuthError('Token not found.', 404)
    try:
        token = session.get(ApiToken, tid)
    except (OverflowError, ValueError):
        token = None
    if token is None:
        raise AuthError('Token not found.', 404)

    admin = is_admin_actor(actor)
    actor_id = getattr(actor, 'id', None)
    own_personal = (
        not getattr(actor, 'is_api_token', False)
        and token.user_id is not None
        and token.service_account_id is None
        and actor_id is not None
        and int(token.user_id) == int(actor_id)
    )
    if not (admin or own_personal):
        raise AuthError('You cannot revoke this token.', 403)

    if token.revoked_at is None:
        token.revoked_at = _utcnow()
        session.flush()
        _audit('api_tokens', token.id, 'TOKEN_REVOKED',
               new_values={'revoked_at': _iso(token.revoked_at)},
               user_id=actor_id)
        result = serialize_token(token)
        result['message'] = 'Token revoked.'
        return result
    result = serialize_token(token)
    result['message'] = 'Token was already revoked.'
    return result


def list_tokens(actor, include_all: bool = False) -> list[dict]:
    """List tokens visible to *actor* newest first."""
    if actor is None:
        return []
    ApiToken = _model('ApiToken')
    if include_all and is_admin_actor(actor):
        query = ApiToken.query.order_by(
            ApiToken.created_at.desc(), ApiToken.id.desc())
        return [serialize_token(token) for token in query.all()]
    actor_id = getattr(actor, 'id', None)
    if actor_id is None or getattr(actor, 'is_api_token', False):
        return []
    query = ApiToken.query.filter_by(
        user_id=int(actor_id), service_account_id=None).order_by(
        ApiToken.created_at.desc(), ApiToken.id.desc())
    return [serialize_token(token) for token in query.all()]


class TokenPrincipal:
    """Flask-Login compatible principal backed by an API token."""

    is_authenticated = True
    is_anonymous = False
    is_api_token = True

    def __init__(self, token, user=None, service_account=None, role=None):
        self.token = token
        self.user = user
        self.service_account = service_account
        self.role = role
        self.active = True
        self.analyzed = False

    @property
    def is_active(self) -> bool:
        return True

    @property
    def id(self):
        if self.user is not None:
            return self.user.id
        if self.service_account is not None:
            # QF commands record created_by/audit user ids as user FK values;
            # attribute machine actions to the administrator who created the
            # service account rather than a negative id that breaks FKs.
            creator = getattr(self.service_account, 'created_by', None)
            if creator:
                return int(creator)
            return -int(self.service_account.id)
        return -int(getattr(self.token, 'id', 0) or 0)

    @property
    def username(self) -> str:
        if self.service_account is not None:
            return (getattr(self.service_account, 'name', None)
                    or getattr(self.service_account, 'slug', None)
                    or f'token_{self.token.token_prefix or self.token.id}')
        return f'token_{getattr(self.token, "token_prefix", None) or self.token.id}'

    def get_id(self) -> str:
        return f'token:{self.token.id}'


def authenticate_bearer(raw: str):
    """Validate a bearer token and return a :class:`TokenPrincipal`."""
    if not raw or not isinstance(raw, str):
        raise AuthError('Authentication token is required.', 401)
    raw = raw.strip()
    if not raw:
        raise AuthError('Authentication token is required.', 401)
    ApiToken = _model('ApiToken')
    Role = _model('Role')
    session = _session()
    token = ApiToken.query.filter_by(token_hash=hash_token(raw)).first()
    if token is None:
        raise AuthError('Invalid API token.', 401)
    if token.revoked_at is not None:
        raise AuthError('API token has been revoked.', 401)
    expires_at = _as_naive_utc(token.expires_at)
    if expires_at is not None and expires_at <= _utcnow():
        raise AuthError('API token has expired.', 401)

    if token.service_account_id:
        ServiceAccount = _model('ServiceAccount')
        sa = token.service_account
        if sa is None:
            sa = session.get(ServiceAccount, token.service_account_id)
        if sa is None or not getattr(sa, 'active', True):
            raise AuthError('Service account is disabled.', 401)
        role = sa.role
        if role is None:
            role = session.get(Role, sa.role_id)
        if role is None:
            raise AuthError('Service account has no valid role.', 401)
        principal = TokenPrincipal(token, service_account=sa, role=role)
    elif token.user_id:
        User = _model('User')
        user = token.user
        if user is None:
            user = session.get(User, token.user_id)
        if user is None or not getattr(user, 'active', True):
            raise AuthError('User account is disabled.', 401)
        role = user.role
        if role is None:
            role = session.get(Role, user.role_id)
        if role is None:
            raise AuthError('User has no valid role.', 401)
        principal = TokenPrincipal(token, user=user, role=role)
    else:
        raise AuthError('API token has no valid owner.', 401)

    token.last_used_at = _utcnow()
    try:
        session.commit()
    except Exception:
        session.rollback()
    return principal


def validate_token_scope(principal, endpoint_kind: str, name: str = '',
                         page: str = '') -> bool:
    """Return True if principal (or its token) may call the endpoint."""
    if principal is None:
        return False
    if not getattr(principal, 'is_api_token', False):
        return True
    token = getattr(principal, 'token', None)
    if token is None:
        return False
    return scope_allows(getattr(token, 'scopes', None), endpoint_kind,
                        name=name, page=page)


# ---------------------------------------------------------------------------
# Auth providers
# ---------------------------------------------------------------------------

PROVIDER_TYPES = ('local', 'oauth2', 'oidc', 'saml', 'ldap')
SECRET_KEYS = ('client_secret', 'bind_password', 'secret', 'password',
               'api_secret', 'private_key', 'jwt_secret', 'signing_key',
               'token_secret', 'certificate_password')

_META_FIELDS = {
    'slug', 'key', 'name', 'provider_type', 'type', 'kind', 'enabled',
    'is_active', 'active', 'allowed_domains', 'unmatched_policy',
    'default_role_id', 'id', 'provider_id', 'service_account_id',
    'user_id', 'csrf_token', 'token_id', '_next', '_tab',
}
_SLUG_RE = re.compile(r'^[a-z][a-z0-9_-]{1,60}$')


def _normalize_domains(value) -> list[str]:
    if value is None or value == '':
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith('['):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return _normalize_domains(parsed)
            except Exception:
                pass
        items: Iterable[Any] = re.split(r'[,\s]+', text)
    elif isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item is None:
            continue
        domain = str(item).strip().lower()
        if '@' in domain and not domain.startswith('@'):
            domain = domain.rsplit('@', 1)[1]
        domain = domain.lstrip('@').strip()
        if not domain or domain in seen:
            continue
        seen.add(domain)
        result.append(domain)
    return result


def _is_secret_key(key: Any) -> bool:
    return isinstance(key, str) and key.strip().lower() in SECRET_KEYS


def split_provider_payload(payload: dict) -> tuple[dict, dict]:
    """Split a provider request payload into non-secret config and secrets.

    The input is never mutated. Provider-level metadata (slug, type,
    enabled, domains, policy) is normalized into the returned config dict
    alongside provider-specific settings; secret keys are moved to the
    returned secrets dict.
    """
    if not isinstance(payload, dict):
        try:
            payload = dict(payload)
        except Exception:
            raise AuthError('Invalid provider payload.', 400)

    raw_config = payload.get('config')
    if isinstance(raw_config, str):
        try:
            raw_config = json.loads(raw_config)
        except Exception:
            raw_config = {}
    if not isinstance(raw_config, dict):
        raw_config = {}

    config: dict[str, Any] = {}
    secrets_out: dict[str, str] = {}

    def _collect_secret(key: str, value: Any) -> None:
        if value is None:
            return
        if isinstance(value, str) and not value.strip():
            return
        secrets_out[key.strip().lower()] = value if isinstance(value, str) else str(value)

    def _scrub(value: Any) -> Any:
        """Deep-copy config while moving nested sensitive keys to secrets."""
        if isinstance(value, dict):
            cleaned = {}
            for key, item in value.items():
                if _is_secret_key(key):
                    _collect_secret(key, item)
                else:
                    cleaned[key] = _scrub(item)
            return cleaned
        if isinstance(value, list):
            return [_scrub(item) for item in value]
        return value

    # Nested config values (non-secret settings plus any misplaced secrets).
    for key, value in raw_config.items():
        if _is_secret_key(key):
            _collect_secret(key, value)
        else:
            config[key] = _scrub(value)

    # Explicit secret containers.
    for container_key in ('secrets', 'secret_config'):
        container = payload.get(container_key)
        if isinstance(container, dict):
            for key, value in container.items():
                _collect_secret(key, value)

    # Top-level fields. Form baggage (``_next``, ``provider_id``, ``*_env``)
    # must never be persisted into the provider's config JSON.
    for key, value in payload.items():
        if key in ('config', 'secrets', 'secret_config'):
            continue
        if _is_secret_key(key):
            _collect_secret(key, value)
        elif (key in _META_FIELDS
              or not isinstance(key, str)
              or key.startswith('_')
              or key.endswith('_env')):
            continue
        else:
            config[key] = _scrub(value)

    def _pick(*names):
        for name in names:
            if name in payload and payload.get(name) not in (None, ''):
                return payload.get(name)
        for name in names:
            if name in raw_config and raw_config.get(name) not in (None, ''):
                return raw_config.get(name)
        return None

    slug_raw = _pick('slug', 'key')
    slug = str(slug_raw or '').strip().lower()
    provider_type_raw = _pick('provider_type', 'type', 'kind')
    provider_type = str(provider_type_raw or '').strip().lower()
    name_raw = _pick('name')
    name = str(name_raw).strip() if name_raw is not None else ''

    enabled_raw = _pick('enabled', 'is_active', 'active')
    enabled = _as_bool(enabled_raw, True) if enabled_raw is not None else True

    domains_raw = _pick('allowed_domains')
    allowed_domains = _normalize_domains(domains_raw)

    policy_raw = _pick('unmatched_policy')
    unmatched_policy = str(policy_raw or 'deny').strip().lower()
    if unmatched_policy not in ('deny', 'provision'):
        unmatched_policy = 'deny'

    default_role_raw = _pick('default_role_id')
    default_role_id = None
    if default_role_raw not in (None, ''):
        try:
            default_role_id = int(default_role_raw)
        except (TypeError, ValueError):
            default_role_id = None

    config['slug'] = slug
    config['provider_type'] = provider_type
    config['name'] = name
    config['enabled'] = enabled
    config['allowed_domains'] = allowed_domains
    config['unmatched_policy'] = unmatched_policy
    config['default_role_id'] = default_role_id
    return config, secrets_out


def _valid_http_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urllib.parse.urlparse(value.strip())
        return parsed.scheme in ('http', 'https') and bool(parsed.netloc)
    except Exception:
        return False


def validate_provider_config(provider_type: str, config: dict,
                             secret_config: dict) -> list[str]:
    """Validate provider settings and return human-readable errors.

    Error messages only mention field names and never include secret values.
    """
    ptype = str(provider_type or '').strip().lower()
    cfg = config if isinstance(config, dict) else {}
    sec = secret_config if isinstance(secret_config, dict) else {}
    errors: list[str] = []

    if ptype not in PROVIDER_TYPES:
        return ['Provider type must be one of local, oauth2, oidc, saml or ldap.']
    if ptype == 'local':
        return []

    if ptype in ('oidc', 'oauth2'):
        if not str(cfg.get('client_id') or '').strip():
            errors.append('Client ID is required.')
        if not str(sec.get('client_secret') or cfg.get('client_secret') or '').strip():
            errors.append('Client secret is required.')
        issuer = cfg.get('issuer')
        discovery = cfg.get('discovery_url')
        authorize = cfg.get('authorize_url') or cfg.get('authorization_endpoint')
        token_url = cfg.get('token_url') or cfg.get('token_endpoint')
        has_endpoint = False
        if issuer:
            if not _valid_http_url(issuer):
                errors.append('Issuer must be a valid http(s) URL.')
            else:
                has_endpoint = True
        if discovery:
            if not _valid_http_url(discovery):
                errors.append('Discovery URL must be a valid http(s) URL.')
            else:
                has_endpoint = True
        if authorize or token_url:
            if authorize and not _valid_http_url(authorize):
                errors.append('Authorization URL must be a valid http(s) URL.')
            if token_url and not _valid_http_url(token_url):
                errors.append('Token URL must be a valid http(s) URL.')
            if authorize and token_url:
                has_endpoint = True
            elif not (issuer or discovery):
                errors.append(
                    'Both authorization and token URLs are required when '
                    'no issuer or discovery URL is configured.')
        if not has_endpoint:
            errors.append(
                'Configure an issuer, a discovery URL, or both authorization '
                'and token URLs.')
        for optional in ('jwks_uri', 'userinfo_url', 'test_url'):
            if cfg.get(optional) and not _valid_http_url(cfg.get(optional)):
                errors.append(
                    f'{optional.replace("_", " ").title()} must be a valid http(s) URL.')
        return errors

    if ptype == 'saml':
        if not str(cfg.get('entity_id') or '').strip():
            errors.append('SAML entity ID is required.')
        if not str(cfg.get('sso_url') or '').strip():
            errors.append('SAML SSO URL is required.')
        elif not _valid_http_url(cfg.get('sso_url')):
            errors.append('SAML SSO URL must be a valid http(s) URL.')
        certificate = cfg.get('certificate') or sec.get('certificate')
        if not str(certificate or '').strip() and not _as_bool(
                cfg.get('allow_unsigned'), False):
            errors.append(
                'SAML signing certificate is required unless allow_unsigned is enabled.')
        acs_url = cfg.get('acs_url')
        if acs_url and not _valid_http_url(acs_url):
            errors.append('SAML ACS URL must be a valid http(s) URL.')
        return errors

    if ptype == 'ldap':
        server_url = str(cfg.get('server_url') or '').strip()
        if not server_url:
            errors.append('LDAP server URL is required.')
        else:
            try:
                parsed = urllib.parse.urlparse(server_url)
                if parsed.scheme not in ('ldap', 'ldaps') or not parsed.hostname:
                    errors.append(
                        'LDAP server URL must use ldap:// or ldaps:// with a host.')
            except Exception:
                errors.append(
                    'LDAP server URL must use ldap:// or ldaps:// with a host.')
        if not str(cfg.get('base_dn') or '').strip():
            errors.append('LDAP base DN is required.')
        bind_dn = str(cfg.get('bind_dn') or '').strip()
        user_template = str(cfg.get('user_dn_template') or '').strip()
        if not bind_dn and not user_template:
            errors.append(
                'An LDAP bind DN or user DN template is required.')
        if bind_dn and not str(sec.get('bind_password')
                               or cfg.get('bind_password') or '').strip():
            errors.append(
                'LDAP bind password is required when a bind DN is configured.')
        return errors

    return errors


def provider_secrets(provider) -> dict:
    """Decrypt and return a provider's secret configuration."""
    raw = getattr(provider, 'secret_config', None)
    if not raw:
        return {}
    try:
        plain = decrypt_secret(raw)
        if not plain:
            return {}
        data = json.loads(plain)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _safe_provider_values(provider) -> dict:
    cfg = provider.config if isinstance(provider.config, dict) else {}
    return {
        'slug': provider.slug,
        'name': provider.name,
        'provider_type': provider.provider_type,
        'enabled': bool(provider.enabled),
        'config_keys': sorted(
            key for key in cfg.keys() if not _is_secret_key(key)),
        'secret_configured': bool(provider.secret_config),
    }


def serialize_provider(provider) -> dict:
    """Serialize an AuthProvider without any secret material."""
    cfg = provider.config if isinstance(provider.config, dict) else {}
    safe_cfg = {key: value for key, value in cfg.items()
                if not _is_secret_key(key)}
    return {
        'id': getattr(provider, 'id', None),
        'slug': getattr(provider, 'slug', None),
        'key': getattr(provider, 'slug', None),
        'name': getattr(provider, 'name', None),
        'provider_type': getattr(provider, 'provider_type', None),
        'type': getattr(provider, 'provider_type', None),
        'enabled': bool(getattr(provider, 'enabled', False)),
        'active': bool(getattr(provider, 'enabled', False)),
        'config': safe_cfg,
        'allowed_domains': _normalize_domains(
            getattr(provider, 'allowed_domains', None)),
        'unmatched_policy': getattr(provider, 'unmatched_policy', None) or 'deny',
        'default_role_id': getattr(provider, 'default_role_id', None),
        'secret_configured': bool(getattr(provider, 'secret_config', None)),
        'last_tested_at': _iso(_as_naive_utc(
            getattr(provider, 'last_tested_at', None))),
        'last_test_ok': getattr(provider, 'last_test_ok', None),
        'last_test_message': getattr(provider, 'last_test_message', None),
        'created_at': _iso(_as_naive_utc(
            getattr(provider, 'created_at', None))),
        'updated_at': _iso(_as_naive_utc(
            getattr(provider, 'updated_at', None))),
    }


def save_provider(actor, payload, provider=None):
    """Create or update an authentication provider (administrators only)."""
    if not is_admin_actor(actor):
        raise AuthError(
            'Only administrators can manage authentication providers.', 403)
    if not isinstance(payload, dict):
        try:
            payload = dict(payload)
        except Exception:
            raise AuthError('Invalid provider payload.', 400)

    split_cfg, secrets_in = split_provider_payload(payload)
    raw_nested = payload.get('config') if isinstance(payload.get('config'), dict) else {}

    def _supplied(*keys) -> bool:
        return any(key in payload for key in keys) or any(
            key in raw_nested for key in keys)

    AuthProvider = _model('AuthProvider')
    session = _session()

    existing = None
    if provider is not None:
        if isinstance(provider, int):
            existing = session.get(AuthProvider, provider)
            if existing is None:
                raise AuthError('Authentication provider not found.', 404)
        elif hasattr(provider, 'slug'):
            existing = provider
        else:
            try:
                existing = session.get(AuthProvider, int(provider))
            except (TypeError, ValueError):
                existing = None
            if existing is None:
                raise AuthError('Authentication provider not found.', 404)
    else:
        payload_id = payload.get('id') or payload.get('provider_id')
        if payload_id not in (None, ''):
            pid = _to_int(payload_id, 'provider id')
            try:
                existing = session.get(AuthProvider, pid)
            except (OverflowError, ValueError):
                existing = None
            if existing is None:
                raise AuthError('Authentication provider not found.', 404)
        # A create without an id is a real create: duplicate slugs are
        # rejected below instead of silently updating another provider.

    is_new = existing is None
    old_values = _safe_provider_values(existing) if existing is not None else None

    slug = (split_cfg.get('slug') or '').strip().lower()
    if not slug and existing is not None:
        slug = existing.slug
    if not slug or not _SLUG_RE.fullmatch(slug):
        raise AuthError(
            'Slug must start with a letter and use 2-61 lower-case letters, '
            'digits, dashes or underscores.', 400)

    provider_type = (split_cfg.get('provider_type') or '').strip().lower()
    if not provider_type and existing is not None:
        provider_type = existing.provider_type
    if provider_type not in PROVIDER_TYPES:
        raise AuthError(
            'Provider type must be one of local, oauth2, oidc, saml or ldap.',
            400)

    conflict = AuthProvider.query.filter_by(slug=slug).first()
    if conflict is not None and (existing is None or conflict.id != existing.id):
        raise AuthError(
            'A provider with this slug already exists.', 400)

    name = (split_cfg.get('name') or '').strip()
    if not name:
        name = existing.name if existing is not None else slug
    if len(name) > 200:
        name = name[:200]

    enabled = bool(split_cfg.get('enabled', True)) if _supplied(
        'enabled', 'is_active', 'active') else (
        bool(existing.enabled) if existing is not None else True)

    allowed_domains = (_normalize_domains(split_cfg.get('allowed_domains'))
                       if _supplied('allowed_domains')
                       else (_normalize_domains(
                           getattr(existing, 'allowed_domains', None))
                           if existing is not None else []))
    unmatched_policy = (str(split_cfg.get('unmatched_policy') or 'deny').lower()
                        if _supplied('unmatched_policy')
                        else (getattr(existing, 'unmatched_policy', None)
                              if existing is not None else 'deny'))
    if unmatched_policy not in ('deny', 'provision'):
        unmatched_policy = 'deny'

    if _supplied('default_role_id'):
        default_role_id = split_cfg.get('default_role_id')
    else:
        default_role_id = (getattr(existing, 'default_role_id', None)
                           if existing is not None else None)

    extra_config = {
        key: value for key, value in split_cfg.items()
        if (key not in _META_FIELDS and not _is_secret_key(key)
            and isinstance(key, str) and not key.startswith('_')
            and not key.endswith('_env'))
    }
    existing_config = (dict(existing.config)
                       if existing is not None and isinstance(existing.config, dict)
                       else {})
    merged_config = {key: value for key, value in existing_config.items()
                     if not _is_secret_key(key)}
    merged_config.update(extra_config)

    existing_secret_raw = (getattr(existing, 'secret_config', None) or '')
    existing_secrets = provider_secrets(existing) if existing_secret_raw else {}
    merged_secrets = dict(existing_secrets)
    new_secret_provided = False
    for key, value in secrets_in.items():
        if value is not None and str(value).strip() != '':
            merged_secrets[key] = value
            new_secret_provided = True

    if not new_secret_provided and existing_secret_raw:
        secret_config_value = existing_secret_raw
    elif merged_secrets:
        secret_config_value = encrypt_secret(
            json.dumps(merged_secrets, sort_keys=True))
    else:
        secret_config_value = ''

    errors = validate_provider_config(provider_type, merged_config,
                                      merged_secrets)
    if errors:
        raise AuthError(' '.join(errors), 400)

    if existing is None:
        existing = AuthProvider()
        session.add(existing)
    existing.slug = slug
    existing.name = name
    existing.provider_type = provider_type
    existing.enabled = enabled
    existing.config = merged_config
    existing.secret_config = secret_config_value
    existing.allowed_domains = allowed_domains
    existing.unmatched_policy = unmatched_policy
    existing.default_role_id = default_role_id
    existing.updated_at = _utcnow()
    session.flush()

    new_values = _safe_provider_values(existing)
    _audit('auth_providers', existing.id,
           'CREATE' if is_new else 'UPDATE',
           old_values=old_values, new_values=new_values,
           user_id=getattr(actor, 'id', None))
    return existing


def test_provider(provider, actor=None) -> dict:
    """Run a structural, offline configuration test for a provider."""
    if provider is None:
        raise AuthError('Authentication provider not found.', 404)
    cfg = provider.config if isinstance(provider.config, dict) else {}
    secrets_cfg = provider_secrets(provider)
    errors = validate_provider_config(
        getattr(provider, 'provider_type', ''), cfg, secrets_cfg)
    ok = len(errors) == 0
    if ok:
        provider_label = str(getattr(provider, 'provider_type', 'provider') or
                             'provider').upper()
        message = f'{provider_label} configuration is valid.'
    else:
        message = ' '.join(errors)
    provider.last_tested_at = _utcnow()
    provider.last_test_ok = ok
    provider.last_test_message = message[:500]
    session = _session()
    session.flush()
    _audit('auth_providers', provider.id, 'PROVIDER_TESTED',
           new_values={'ok': ok, 'message': message[:500]},
           user_id=getattr(actor, 'id', None) if actor is not None else None)
    return {'ok': ok, 'message': message, 'errors': errors}


def find_provider(ref):
    """Find an authentication provider by integer id or slug."""
    if ref is None or ref == '':
        return None
    AuthProvider = _model('AuthProvider')
    session = _session()
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        try:
            provider = session.get(AuthProvider, int(ref))
        except (TypeError, ValueError, OverflowError):
            provider = None
        if provider is not None:
            return provider
        if isinstance(ref, int):
            return None
    slug = str(ref).strip().lower()
    if not slug:
        return None
    return AuthProvider.query.filter_by(slug=slug).first()


def list_providers() -> list:
    """Return all configured authentication providers."""
    AuthProvider = _model('AuthProvider')
    return AuthProvider.query.order_by(
        AuthProvider.name.asc(), AuthProvider.id.asc()).all()


# ---------------------------------------------------------------------------
# YAML configuration and seeding
# ---------------------------------------------------------------------------

def _interpolate_env(text: str) -> str:
    pattern = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}')

    def _replace(match):
        return os.environ.get(match.group(1), '')

    return pattern.sub(_replace, text)


def _resolve_auth_env(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(key, str) and key.endswith('_env') and isinstance(item, str):
                base = key[:-4]
                env_name = item.strip()
                if env_name.startswith('${') and env_name.endswith('}'):
                    env_name = env_name[2:-1].strip()
                if env_name:
                    resolved = os.environ.get(env_name)
                    if resolved is not None:
                        out[base] = resolved
                continue
            out[key] = _resolve_auth_env(item)
        for key, item in list(out.items()):
            if (isinstance(key, str) and isinstance(item, str)
                    and key.strip().lower() in SECRET_KEYS):
                out[key] = _interpolate_env(item)
        return out
    if isinstance(value, list):
        return [_resolve_auth_env(item) for item in value]
    return value


def load_auth_yaml() -> dict:
    """Read ``qf/auth.yaml`` and resolve environment secret references."""
    path = None
    try:
        from hms.services.qf_app import qf_dir
        path = Path(qf_dir()) / 'auth.yaml'
    except Exception:
        path = Path(__file__).resolve().parents[2] / 'qf' / 'auth.yaml'
    if path is None or not path.is_file():
        return {}
    try:
        import yaml
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    resolved = _resolve_auth_env(data)
    return resolved if isinstance(resolved, dict) else {}


def seed_auth_providers() -> list:
    """Idempotently seed the local provider and YAML-declared providers."""
    try:
        AuthProvider = _model('AuthProvider')
        Role = _model('Role')
        session = _session()
        # Probe the table to stay safe on minimal/unmigrated databases.
        AuthProvider.query.limit(1).all()
    except Exception:
        try:
            _session().rollback()
        except Exception:
            pass
        return []

    try:
        data = load_auth_yaml()
        auth = data.get('auth') if isinstance(data.get('auth'), dict) else {}
        local_cfg = auth.get('local') if isinstance(auth.get('local'), dict) else {}
        local_enabled = _as_bool(local_cfg.get('enabled'), True)
        local_label = str(local_cfg.get('label') or 'Local password').strip()

        local = AuthProvider.query.filter_by(slug='local').first()
        if local is None:
            local = AuthProvider(
                slug='local',
                name=local_label,
                provider_type='local',
                enabled=local_enabled,
                config={},
                secret_config='',
                allowed_domains=[],
                unmatched_policy='deny',
            )
            session.add(local)
        else:
            local.enabled = local_enabled
            if not local.provider_type:
                local.provider_type = 'local'
            if not local.name:
                local.name = local_label

        yaml_providers = auth.get('providers')
        if not isinstance(yaml_providers, list):
            yaml_providers = data.get('providers')
        if not isinstance(yaml_providers, list):
            yaml_providers = []

        for entry in yaml_providers:
            if not isinstance(entry, dict):
                continue
            cfg, secrets_in = split_provider_payload(entry)
            slug = str(cfg.get('slug') or '').strip().lower()
            if not slug or not _SLUG_RE.fullmatch(slug):
                continue
            if AuthProvider.query.filter_by(slug=slug).first() is not None:
                continue
            provider_type = (str(cfg.get('provider_type') or '').strip().lower()
                             or 'oidc')
            if provider_type not in PROVIDER_TYPES:
                continue
            config = {
                key: value for key, value in cfg.items()
                if key not in _META_FIELDS and not _is_secret_key(key)
            }
            if validate_provider_config(provider_type, config, secrets_in):
                continue
            default_role_id = cfg.get('default_role_id')
            if isinstance(default_role_id, str) and default_role_id.strip():
                if default_role_id.strip().isdigit():
                    default_role_id = int(default_role_id)
                else:
                    role = Role.query.filter_by(
                        name=default_role_id.strip()).first()
                    default_role_id = role.id if role else None
            elif default_role_id is not None:
                try:
                    default_role_id = int(default_role_id)
                except (TypeError, ValueError):
                    default_role_id = None
            unmatched = str(cfg.get('unmatched_policy') or 'deny').lower()
            if unmatched not in ('deny', 'provision'):
                unmatched = 'deny'
            secret_text = (encrypt_secret(
                json.dumps(secrets_in, sort_keys=True)) if secrets_in else '')
            provider = AuthProvider(
                slug=slug,
                name=str(cfg.get('name') or slug)[:200],
                provider_type=provider_type,
                enabled=_as_bool(cfg.get('enabled'), True),
                config=config,
                secret_config=secret_text,
                allowed_domains=_normalize_domains(cfg.get('allowed_domains')),
                unmatched_policy=unmatched,
                default_role_id=default_role_id,
            )
            session.add(provider)

        session.commit()
        return AuthProvider.query.order_by(AuthProvider.id.asc()).all()
    except Exception:
        try:
            _session().rollback()
        except Exception:
            pass
        return []


# ---------------------------------------------------------------------------
# SSO: HTTP helpers, OIDC/OAuth2
# ---------------------------------------------------------------------------

def http_json(url: str, payload=None, headers=None, timeout: int = 10):
    """Perform an HTTP request and decode a JSON response.

    Tests can monkeypatch this function to avoid outbound network calls.
    """
    if not _valid_http_url(url):
        raise AuthError('Invalid authentication endpoint URL.', 400)
    method = 'GET'
    data = None
    request_headers = {'Accept': 'application/json'}
    if headers:
        request_headers.update({str(k): str(v) for k, v in headers.items()})
    if payload is not None:
        method = 'POST'
        content_type = ''
        for key, value in request_headers.items():
            if key.lower() == 'content-type':
                content_type = value.lower()
                break
        if isinstance(payload, bytes):
            data = payload
        elif isinstance(payload, str):
            data = payload.encode('utf-8')
        elif isinstance(payload, dict):
            if 'application/x-www-form-urlencoded' in content_type:
                data = urllib.parse.urlencode(payload).encode('utf-8')
            else:
                data = json.dumps(payload).encode('utf-8')
                if not content_type:
                    request_headers['Content-Type'] = 'application/json'
        else:
            data = str(payload).encode('utf-8')
    request = urllib.request.Request(url, data=data, headers=request_headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, 'status', 200)
            raw = response.read()
    except urllib.error.HTTPError:
        raise AuthError('Authentication provider request failed.', 502)
    except Exception:
        raise AuthError('Authentication provider request failed.', 502)
    if status and int(status) >= 400:
        raise AuthError('Authentication provider request failed.', 502)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode('utf-8'))
    except Exception:
        raise AuthError(
            'Authentication provider returned an invalid response.', 502)


def oidc_discover(provider) -> dict:
    """Fetch an OIDC discovery document for *provider*."""
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    url = str(cfg.get('discovery_url') or '').strip()
    if not url:
        issuer = str(cfg.get('issuer') or '').strip()
        if not issuer:
            raise AuthError(
                'OIDC issuer or discovery URL is not configured.', 400)
        url = issuer.rstrip('/') + '/.well-known/openid-configuration'
    document = http_json(url, headers={'Accept': 'application/json'})
    if not isinstance(document, dict) or not document:
        raise AuthError('OIDC discovery document is invalid.', 502)
    return document


def _b64url_decode(value: str) -> bytes:
    if isinstance(value, bytes):
        raw = value
    else:
        raw = str(value or '').encode('ascii')
    padding = b'=' * ((4 - len(raw) % 4) % 4)
    return base64.urlsafe_b64decode(raw + padding)


_RSA_DIGEST_INFO = {
    'sha256': bytes.fromhex('3031300d060960864801650304020105000420'),
    'sha384': bytes.fromhex('3041300d060960864801650304020205000430'),
    'sha512': bytes.fromhex('3051300d060960864801650304020305000440'),
}


def _rsa_verify_pkcs1v15(n: int, e: int, signature: bytes,
                         data: bytes, hash_name: str) -> bool:
    key_size = (n.bit_length() + 7) // 8
    if key_size <= 0 or len(signature) > key_size:
        return False
    sig_int = int.from_bytes(signature, 'big')
    if sig_int <= 0 or sig_int >= n:
        return False
    encoded = pow(sig_int, e, n).to_bytes(key_size, 'big')
    digest = hashlib.new(hash_name, data).digest()
    prefix = _RSA_DIGEST_INFO.get(hash_name)
    if prefix is None:
        return False
    pad_len = key_size - len(prefix) - len(digest) - 3
    if pad_len < 8:
        return False
    expected = (b'\x00\x01' + b'\xff' * pad_len + b'\x00'
                + prefix + digest)
    return hmac.compare_digest(encoded, expected)


def _get_jwks(provider) -> list:
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    jwks = cfg.get('jwks')
    keys = None
    if isinstance(jwks, dict):
        if isinstance(jwks.get('keys'), list):
            keys = jwks.get('keys')
        elif 'kty' in jwks:
            keys = [jwks]
    elif isinstance(jwks, list):
        keys = jwks
    if not keys:
        jwks_uri = str(cfg.get('jwks_uri') or '').strip()
        if not jwks_uri and (cfg.get('discovery_url') or cfg.get('issuer')):
            try:
                document = oidc_discover(provider)
                jwks_uri = str(document.get('jwks_uri') or '').strip()
            except AuthError:
                jwks_uri = ''
        if jwks_uri:
            response = http_json(jwks_uri, headers={'Accept': 'application/json'})
            if isinstance(response, dict) and isinstance(response.get('keys'), list):
                keys = response.get('keys')
            elif isinstance(response, list):
                keys = response
    return keys if isinstance(keys, list) else []


def verify_jwt(token: str, provider, nonce: str | None = None) -> dict:
    """Verify an OIDC JWT (HS* or RS* with PKCS#1 v1.5) and its claims."""
    if not isinstance(token, str):
        raise AuthError('Invalid identity token.', 401)
    parts = token.strip().split('.')
    if len(parts) != 3:
        raise AuthError('Invalid identity token.', 401)
    header_b64, payload_b64, signature_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode('utf-8'))
        claims = json.loads(_b64url_decode(payload_b64).decode('utf-8'))
        signature = _b64url_decode(signature_b64)
    except Exception:
        raise AuthError('Invalid identity token.', 401)
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise AuthError('Invalid identity token.', 401)
    alg = str(header.get('alg') or '')
    if alg.lower() in ('', 'none') or alg.lower() == 'none':
        raise AuthError('Unsupported identity token algorithm.', 401)

    signing_input = f'{header_b64}.{payload_b64}'.encode('ascii')
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    secrets_cfg = provider_secrets(provider)

    if alg in ('HS256', 'HS384', 'HS512'):
        hash_name = {'HS256': 'sha256', 'HS384': 'sha384',
                     'HS512': 'sha512'}[alg]
        secret = (secrets_cfg.get('client_secret')
                  or cfg.get('jwt_secret')
                  or secrets_cfg.get('jwt_secret'))
        if not secret:
            raise AuthError('Token signing key is not configured.', 401)
        expected = hmac.new(str(secret).encode('utf-8'), signing_input,
                            getattr(hashlib, hash_name)).digest()
        if not hmac.compare_digest(signature, expected):
            raise AuthError('Identity token signature is invalid.', 401)
    elif alg in ('RS256', 'RS384', 'RS512'):
        hash_name = {'RS256': 'sha256', 'RS384': 'sha384',
                     'RS512': 'sha512'}[alg]
        keys = [key for key in _get_jwks(provider)
                if isinstance(key, dict) and key.get('kty') == 'RSA'
                and key.get('n') and key.get('e')]
        kid = header.get('kid')
        if kid:
            matching = [key for key in keys if key.get('kid') == kid]
            if matching:
                keys = matching
        if not keys:
            raise AuthError('Token signing key is not available.', 401)
        verified = False
        for key in keys:
            try:
                n = int.from_bytes(_b64url_decode(key['n']), 'big')
                e = int.from_bytes(_b64url_decode(key['e']), 'big')
                if _rsa_verify_pkcs1v15(n, e, signature, signing_input,
                                        hash_name):
                    verified = True
                    break
            except Exception:
                continue
        if not verified:
            raise AuthError('Identity token signature is invalid.', 401)
    else:
        raise AuthError('Unsupported identity token algorithm.', 401)

    # Claim validation
    now = time.time()
    if 'exp' not in claims:
        raise AuthError('Identity token is missing an expiration.', 401)
    try:
        exp = float(claims['exp'])
    except (TypeError, ValueError):
        raise AuthError('Identity token expiration is invalid.', 401)
    if exp <= now:
        raise AuthError('Identity token has expired.', 401)
    if claims.get('nbf') is not None:
        try:
            nbf = float(claims['nbf'])
        except (TypeError, ValueError):
            raise AuthError('Identity token not-before claim is invalid.', 401)
        if now < nbf:
            raise AuthError('Identity token is not yet valid.', 401)
    if claims.get('iat') is not None:
        try:
            iat = float(claims['iat'])
        except (TypeError, ValueError):
            raise AuthError('Identity token issued-at claim is invalid.', 401)
        if iat > now + 300:
            raise AuthError('Identity token was issued in the future.', 401)

    expected_issuer = cfg.get('issuer')
    if not expected_issuer and cfg.get('discovery_url'):
        try:
            expected_issuer = oidc_discover(provider).get('issuer')
        except AuthError:
            expected_issuer = None
    if expected_issuer:
        actual = claims.get('iss')
        if str(actual or '').rstrip('/') != str(expected_issuer).rstrip('/'):
            raise AuthError('Identity token issuer is invalid.', 401)

    expected_aud = cfg.get('client_id') or cfg.get('audience')
    if expected_aud:
        aud = claims.get('aud')
        if isinstance(aud, (list, tuple)):
            audience_ok = str(expected_aud) in [str(a) for a in aud]
        else:
            audience_ok = isinstance(aud, str) and aud == str(expected_aud)
        if not audience_ok:
            raise AuthError('Identity token audience is invalid.', 401)

    if nonce is not None:
        if str(claims.get('nonce') or '') != str(nonce):
            raise AuthError('Identity token nonce is invalid.', 401)
    return claims


def oidc_claims(provider, code: str, redirect_uri: str,
                nonce: str | None = None) -> dict:
    """Exchange an authorization code and return normalized user claims."""
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    secrets_cfg = provider_secrets(provider)
    discovery = None
    token_url = (cfg.get('token_url') or cfg.get('token_endpoint')
                 or '').strip()
    if not token_url:
        discovery = oidc_discover(provider)
        token_url = str(discovery.get('token_endpoint') or '').strip()
    if not token_url:
        raise AuthError('Token endpoint is not configured.', 400)

    form = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': redirect_uri,
        'client_id': cfg.get('client_id') or '',
        'client_secret': secrets_cfg.get('client_secret') or '',
    }
    response = http_json(
        token_url, payload=form,
        headers={'Content-Type': 'application/x-www-form-urlencoded',
                 'Accept': 'application/json'})
    if not isinstance(response, dict):
        raise AuthError('Authentication provider returned an invalid response.', 502)
    if response.get('error'):
        raise AuthError('Authentication provider rejected the authorization code.', 401)

    raw_claims = None
    id_token = response.get('id_token')
    if id_token:
        raw_claims = verify_jwt(str(id_token), provider, nonce=nonce)
    else:
        access_token = response.get('access_token')
        if not access_token:
            raise AuthError(
                'Authentication provider did not return an identity token.', 401)
        userinfo_url = (cfg.get('userinfo_url')
                        or cfg.get('userinfo_endpoint') or '').strip()
        if not userinfo_url:
            if discovery is None:
                discovery = oidc_discover(provider)
            userinfo_url = str(discovery.get('userinfo_endpoint') or '').strip()
        if not userinfo_url:
            raise AuthError('User information endpoint is not configured.', 400)
        raw_claims = http_json(
            userinfo_url,
            headers={'Authorization': f'Bearer {access_token}',
                     'Accept': 'application/json'})
    if not isinstance(raw_claims, dict):
        raise AuthError('Authentication provider returned invalid claims.', 502)

    # Normalize a few common aliases before applying provider policy.
    normalized_input = dict(raw_claims)
    if not normalized_input.get('sub'):
        normalized_input['sub'] = (normalized_input.get('subject')
                                   or normalized_input.get('id')
                                   or normalized_input.get('email'))
    return normalize_claims(provider, normalized_input)


def build_authorize_url(provider, redirect_uri: str, state: str,
                        nonce: str) -> str:
    """Build the authorization redirect URL for OAuth2/OIDC."""
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    ptype = str(getattr(provider, 'provider_type', '') or '').strip().lower()
    if ptype not in ('oidc', 'oauth2'):
        raise AuthError('Provider does not support OAuth2/OIDC sign-in.', 400)
    endpoint = (cfg.get('authorize_url')
                or cfg.get('authorization_endpoint') or '').strip()
    if not endpoint:
        document = oidc_discover(provider)
        endpoint = str(document.get('authorization_endpoint')
                       or document.get('authorize_url') or '').strip()
    if not endpoint or not _valid_http_url(endpoint):
        raise AuthError('Authorization endpoint is not configured.', 400)

    scope = cfg.get('scope')
    if isinstance(scope, (list, tuple)):
        scope = ' '.join(str(item) for item in scope)
    if not scope:
        scope = 'openid email profile' if ptype == 'oidc' else 'email profile'
    params = [
        ('client_id', cfg.get('client_id') or ''),
        ('redirect_uri', redirect_uri),
        ('response_type', 'code'),
        ('scope', scope),
        ('state', state),
    ]
    if ptype == 'oidc' and nonce:
        params.append(('nonce', nonce))
    parsed = urllib.parse.urlparse(endpoint)
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = urllib.parse.urlencode(existing + params)
    return urllib.parse.urlunparse(parsed._replace(query=query))


# ---------------------------------------------------------------------------
# SAML 2.0 helpers
# ---------------------------------------------------------------------------

def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ''
    return tag.rsplit('}', 1)[-1]


def _find_descendant(root, name: str):
    for element in root.iter():
        if _local_name(element.tag) == name:
            return element
    return None


def _iter_descendants(root, name: str):
    for element in root.iter():
        if _local_name(element.tag) == name:
            yield element


def _direct_child(root, name: str):
    for element in list(root):
        if _local_name(element.tag) == name:
            return element
    return None


def saml_authn_request(provider, request_id: str, acs_url: str,
                       relay_state: str | None = None) -> str:
    """Build a SAML HTTP-Redirect AuthnRequest URL."""
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    sso_url = str(cfg.get('sso_url') or '').strip()
    entity_id = str(cfg.get('entity_id') or '').strip()
    if not sso_url or not _valid_http_url(sso_url):
        raise AuthError('SAML SSO URL is not configured.', 400)
    issue_instant = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    esc = (lambda value: str(value).replace('&', '&amp;')
           .replace('"', '&quot;').replace('<', '&lt;').replace('>', '&gt;'))
    xml = (
        '<samlp:AuthnRequest '
        'xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" '
        'xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
        f'ID="{esc(request_id)}" Version="2.0" '
        f'IssueInstant="{issue_instant}" Destination="{esc(sso_url)}" '
        'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'AssertionConsumerServiceURL="{esc(acs_url)}">'
        f'<saml:Issuer>{esc(entity_id)}</saml:Issuer>'
        '</samlp:AuthnRequest>'
    )
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    deflated = compressor.compress(xml.encode('utf-8')) + compressor.flush()
    encoded = base64.b64encode(deflated).decode('ascii')
    parsed = urllib.parse.urlparse(sso_url)
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = urllib.parse.urlencode(existing + [
        ('SAMLRequest', encoded),
        ('RelayState', relay_state if relay_state is not None else request_id),
    ])
    return urllib.parse.urlunparse(parsed._replace(query=query))


def _der_read(data: bytes, pos: int = 0):
    if pos >= len(data):
        raise ValueError('truncated DER')
    tag = data[pos]
    pos += 1
    if pos >= len(data):
        raise ValueError('truncated DER length')
    first = data[pos]
    pos += 1
    if first & 0x80:
        length_bytes = first & 0x7F
        if length_bytes == 0 or length_bytes > 4 or pos + length_bytes > len(data):
            raise ValueError('invalid DER length')
        length = int.from_bytes(data[pos:pos + length_bytes], 'big')
        pos += length_bytes
    else:
        length = first
    if pos + length > len(data):
        raise ValueError('truncated DER value')
    return tag, data[pos:pos + length], pos + length


def _der_children(data: bytes) -> list:
    children = []
    pos = 0
    while pos < len(data):
        tag, value, pos = _der_read(data, pos)
        children.append((tag, value))
    return children


def _rsa_key_from_spki(der: bytes) -> tuple[int, int]:
    tag, value, _ = _der_read(der, 0)
    if tag != 0x30:
        raise ValueError('not a public key')
    fields = _der_children(value)
    bit_string = None
    for field_tag, field_value in fields:
        if field_tag == 0x03:
            bit_string = field_value
            break
    if bit_string is None or len(bit_string) < 2:
        raise ValueError('missing public key bits')
    # First byte of BIT STRING is the number of unused bits.
    key_bytes = bit_string[1:]
    tag, key_value, _ = _der_read(key_bytes, 0)
    if tag != 0x30:
        raise ValueError('invalid RSA key')
    ints = _der_children(key_value)
    if len(ints) < 2 or ints[0][0] != 0x02 or ints[1][0] != 0x02:
        raise ValueError('invalid RSA integers')
    return (int.from_bytes(ints[0][1], 'big'),
            int.from_bytes(ints[1][1], 'big'))


def _rsa_key_from_certificate(certificate: str) -> tuple[int, int]:
    if not isinstance(certificate, str) or not certificate.strip():
        raise ValueError('missing certificate')
    match = re.search(
        r'-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END [A-Z0-9 ]+-----',
        certificate, re.S)
    if match:
        label = match.group(1).strip().upper()
        der = base64.b64decode(''.join(match.group(2).split()))
    else:
        label = 'CERTIFICATE'
        der = base64.b64decode(''.join(certificate.split()))
    if label == 'CERTIFICATE':
        tag, cert_value, _ = _der_read(der, 0)
        if tag != 0x30:
            raise ValueError('invalid certificate')
        children = _der_children(cert_value)
        if not children or children[0][0] != 0x30:
            raise ValueError('invalid certificate')
        fields = _der_children(children[0][1])
        index = 0
        if fields and fields[0][0] == 0xA0:
            index = 1
        # serial, signature, issuer, validity, subject, subjectPublicKeyInfo
        spki_index = index + 5
        if spki_index >= len(fields) or fields[spki_index][0] != 0x30:
            raise ValueError('missing subject public key info')
        return _rsa_key_from_spki(
            b'\x30' + _der_length_bytes(len(fields[spki_index][1]))
            + fields[spki_index][1])
    if label == 'PUBLIC KEY':
        return _rsa_key_from_spki(der)
    if label == 'RSA PUBLIC KEY':
        tag, value, _ = _der_read(der, 0)
        if tag != 0x30:
            raise ValueError('invalid RSA public key')
        ints = _der_children(value)
        if len(ints) < 2:
            raise ValueError('invalid RSA public key')
        return (int.from_bytes(ints[0][1], 'big'),
                int.from_bytes(ints[1][1], 'big'))
    raise ValueError('unsupported key/certificate format')


def _der_length_bytes(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(encoded)]) + encoded


def _saml_namespaces(xml_text: str) -> None:
    for prefix, uri in re.findall(
            r'xmlns:([A-Za-z_][A-Za-z0-9_.-]*)="([^"]+)"', xml_text or ''):
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass


def _xml_candidates(element, xml_text: str) -> list[bytes]:
    """Explicit canonical C14N bytes for an XML subtree (stdlib only).

    Both Reference digests and SignedInfo signatures are verified against the
    same canonical serialization (never a mixture of raw ElementTree bytes and
    canonical bytes).
    """
    _saml_namespaces(xml_text)
    candidates: list[bytes] = []
    try:
        raw = ET.tostring(element, encoding='utf-8')
    except Exception:
        return candidates
    try:
        text = raw.decode('utf-8')
        canon = ET.canonicalize(text, strip_text=False).encode('utf-8')
        candidates.append(canon)
    except Exception:
        pass
    return candidates


def _element_path(root, target):
    if root is target:
        return []
    for index, child in enumerate(list(root)):
        path = _element_path(child, target)
        if path is not None:
            return [index] + path
    return None


def _remove_preserving_tail(parent, child):
    """Remove an element while keeping its trailing whitespace text node.

    XML canonicalisation treats the tail text as a sibling text node; naive
    ElementTree removal would drop it and change the Reference digest.
    """
    children = list(parent)
    try:
        index = children.index(child)
    except ValueError:
        return
    tail = child.tail or ''
    parent.remove(child)
    if tail:
        if index > 0:
            previous = children[index - 1]
            previous.tail = (previous.tail or '') + tail
        else:
            parent.text = (parent.text or '') + tail


def _deep_copy_without_signatures(target, skip_path=None):
    clone = copy.deepcopy(target)
    if skip_path is not None:
        if skip_path:
            parent = clone
            for index in skip_path[:-1]:
                parent = list(parent)[index]
            children = list(parent)
            if 0 <= skip_path[-1] < len(children):
                _remove_preserving_tail(parent, children[skip_path[-1]])
        elif skip_path == []:
            return None
        return clone
    for parent in list(clone.iter()):
        for child in list(parent):
            if _local_name(child.tag) == 'Signature':
                _remove_preserving_tail(parent, child)
    return clone


def _digest_for_reference(xml_text: str, root, target, reference_el,
                          signature_el, assertion_el) -> bool:
    digest_value_el = _direct_child(reference_el, 'DigestValue')
    if digest_value_el is None:
        return False
    digest_method = _direct_child(reference_el, 'DigestMethod')
    algorithm = str(digest_method.get('Algorithm') if digest_method is not None else '')
    digest_name = None
    for candidate in ('sha256', 'sha384', 'sha512'):
        if candidate in algorithm.lower():
            digest_name = candidate
            break
    if digest_name is None:
        return False
    try:
        expected = base64.b64decode(''.join((digest_value_el.text or '').split()))
    except Exception:
        return False
    if not expected:
        return False
    # The signed reference must cover the exact assertion being read (either
    # the assertion itself or the Response document containing it). This
    # prevents XML signature wrapping / copied-Signature attacks.
    covered = False
    if target is assertion_el:
        covered = True
    elif target is root:
        covered = any(el is assertion_el for el in root.iter())
    if not covered:
        return False
    if not any(el is signature_el for el in target.iter()):
        return False
    # Determine whether the enveloped-signature transform is declared.
    transforms = []
    transforms_el = _direct_child(reference_el, 'Transforms')
    if transforms_el is not None:
        for item in list(transforms_el):
            if _local_name(item.tag) == 'Transform':
                transforms.append(str(item.get('Algorithm') or '').lower())
    enveloped = (not transforms) or any(
        'enveloped-signature' in value for value in transforms)

    clones = []
    if enveloped:
        path = _element_path(target, signature_el)
        single = _deep_copy_without_signatures(target, skip_path=path)
        if single is not None:
            clones.append(single)
        clones.append(_deep_copy_without_signatures(target))
    else:
        clones.append(copy.deepcopy(target))
    for clone in clones:
        for payload in _xml_candidates(clone, xml_text):
            if hmac.compare_digest(
                    hashlib.new(digest_name, payload).digest(), expected):
                return True
    return False


def _verify_saml_signature(xml_text: str, signature_el, certificate: str,
                           root=None, assertion_el=None) -> bool:
    """Verify a SAML XML-DSig signature and its Reference digest.

    The SignedInfo RSA signature is checked, and every referenced element is
    resolved and its digest recomputed over the parsed assertion/response.
    This rejects copied-Signature / signature-wrapping forgeries.
    """
    try:
        if root is None:
            root = ET.fromstring(xml_text)
        signed_info_el = _direct_child(signature_el, 'SignedInfo')
        signature_value_el = _direct_child(signature_el, 'SignatureValue')
        if signed_info_el is None or signature_value_el is None:
            return False
        signature_b64 = ''.join((signature_value_el.text or '').split())
        if not signature_b64:
            return False
        signature = base64.b64decode(signature_b64)
        method_el = _direct_child(signed_info_el, 'SignatureMethod')
        algorithm = str(method_el.get('Algorithm') if method_el is not None else '')
        sig_hash = None
        for candidate in ('sha256', 'sha384', 'sha512'):
            if candidate in algorithm.lower():
                sig_hash = candidate
                break
        if sig_hash is None:
            return False
        references = [child for child in list(signed_info_el)
                      if _local_name(child.tag) == 'Reference']
        if not references:
            return False
        verified_reference = False
        for ref in references:
            uri = str(ref.get('URI') or '').strip()
            if uri.startswith('#'):
                target_id = uri[1:]
                target = None
                for element in root.iter():
                    if any(element.get(attr) == target_id
                           for attr in ('ID', 'Id', 'id')):
                        target = element
                        break
            elif uri == '':
                target = root
            else:
                target = None
            if target is None:
                continue
            if _digest_for_reference(xml_text, root, target, ref,
                                     signature_el, assertion_el):
                verified_reference = True
                break
        if not verified_reference:
            return False
        candidates = _xml_candidates(signed_info_el, xml_text)
        # Also try the canonical form of an exact source subtree. This keeps
        # namespace-prefix context identical to the signed document while
        # still hashing only explicit canonical bytes.
        for match in re.finditer(
                r'<(?P<p>(?:[A-Za-z0-9_]+:)?)SignedInfo\b.*?</(?P=p)SignedInfo>',
                xml_text, re.S):
            try:
                raw = ET.canonicalize(match.group(0), strip_text=False).encode('utf-8')
            except Exception:
                continue
            if raw not in candidates:
                candidates.append(raw)
        n, e = _rsa_key_from_certificate(certificate)
        for candidate in candidates:
            if _rsa_verify_pkcs1v15(n, e, signature, candidate, sig_hash):
                return True
        return False
    except Exception:
        return False


_SAML_SEEN: dict[tuple[str, str], float] = {}
_SAML_SEEN_LOCK = threading.Lock()


def _saml_replay_check(issuer: str, assertion_id: str) -> bool:
    """Return True when a SAML assertion is fresh (not replayed)."""
    if not assertion_id:
        return True
    key = (str(issuer or ''), str(assertion_id))
    now = time.time()
    with _SAML_SEEN_LOCK:
        for stale_key in [k for k, seen_at in _SAML_SEEN.items()
                          if now - seen_at > 900]:
            _SAML_SEEN.pop(stale_key, None)
        if key in _SAML_SEEN:
            return False
        _SAML_SEEN[key] = now
        return True


def _allow_unsigned_saml(cfg: dict) -> bool:
    if not _as_bool(cfg.get('allow_unsigned'), False):
        return False
    if os.environ.get('QF_ALLOW_UNSIGNED_SAML') == '1':
        return True
    try:
        from flask import current_app, has_app_context
        if has_app_context() and current_app.config.get('TESTING'):
            return True
    except Exception:
        pass
    return False


def _parse_saml_time(value: str) -> datetime:
    text = str(value or '').strip()
    if not text:
        raise ValueError('missing time')
    return _parse_iso(text)


def _saml_attributes(assertion_el) -> dict:
    attrs: dict[str, str] = {}
    for attr_el in _iter_descendants(assertion_el, 'Attribute'):
        name = (attr_el.get('Name') or attr_el.get('FriendlyName')
                or '').strip()
        if not name:
            continue
        values = []
        for value_el in _iter_descendants(attr_el, 'AttributeValue'):
            text = ''.join(value_el.itertext()).strip()
            if text:
                values.append(text)
        if not values:
            continue
        key = name.lower()
        attrs.setdefault(key, values[0])
    return attrs


def saml_parse_response(provider, saml_response: str,
                        request_id: str | None = None,
                        acs_url: str | None = None) -> dict:
    """Parse and validate a SAML Response and return user claims.

    ``allow_unsigned`` is intended only for local tests and development; a
    signed response is always preferred and verified when a certificate is
    configured.
    """
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    secrets_cfg = provider_secrets(provider)
    if not isinstance(saml_response, str) or not saml_response.strip():
        raise AuthError('SAML response is missing.', 401)
    try:
        raw_xml = base64.b64decode(''.join(saml_response.split()),
                                   validate=True)
        xml_text = raw_xml.decode('utf-8')
        root = ET.fromstring(xml_text)
    except Exception:
        raise AuthError('Invalid SAML response.', 401)
    if _local_name(root.tag) != 'Response':
        raise AuthError('Invalid SAML response.', 401)

    status_el = _find_descendant(root, 'StatusCode')
    status_value = str(status_el.get('Value') or '') if status_el is not None else ''
    if not (status_value == 'Success' or status_value.endswith(':Success')):
        raise AuthError('SAML authentication was not successful.', 401)

    expected_issuer = str(
        cfg.get('idp_issuer') or cfg.get('idp_entity_id')
        or cfg.get('issuer') or cfg.get('entity_id') or '').strip()
    issuer_el = _find_descendant(root, 'Issuer')
    issuer = (issuer_el.text or '').strip() if issuer_el is not None else ''
    if not issuer or (expected_issuer and issuer != expected_issuer):
        raise AuthError('SAML issuer does not match.', 401)

    destination = str(root.get('Destination') or '').strip()
    expected_acs = str(acs_url or cfg.get('acs_url') or '').strip()
    if expected_acs and destination != expected_acs:
        raise AuthError('SAML destination does not match.', 401)
    in_response_to = str(root.get('InResponseTo') or '').strip()
    if request_id and in_response_to != str(request_id):
        raise AuthError('SAML response does not match the request.', 401)

    assertion_el = _find_descendant(root, 'Assertion')
    if assertion_el is None:
        raise AuthError('SAML response does not contain an assertion.', 401)

    audiences = [''.join(el.itertext()).strip()
                 for el in _iter_descendants(assertion_el, 'Audience')]
    audiences = [item for item in audiences if item]
    expected_audience = str(
        cfg.get('audience') or cfg.get('sp_entity_id')
        or cfg.get('entity_id') or '').strip()
    if audiences and expected_audience and expected_audience not in audiences:
        raise AuthError('SAML audience does not match.', 401)

    conditions_el = _find_descendant(assertion_el, 'Conditions')
    now = datetime.now(timezone.utc)
    if conditions_el is not None:
        not_before = conditions_el.get('NotBefore')
        not_on_or_after = conditions_el.get('NotOnOrAfter')
        try:
            skew_seconds = int(cfg.get('clock_skew_seconds') or 0)
        except (TypeError, ValueError):
            skew_seconds = 0
        skew = timedelta(seconds=max(0, skew_seconds))
        try:
            if not_before:
                nb = _parse_saml_time(not_before).replace(tzinfo=timezone.utc)
                if now < nb - skew:
                    raise AuthError('SAML assertion is not yet valid.', 401)
            if not_on_or_after:
                noa = _parse_saml_time(not_on_or_after).replace(
                    tzinfo=timezone.utc)
                if now >= noa + skew:
                    raise AuthError('SAML assertion has expired.', 401)
        except AuthError:
            raise
        except Exception:
            raise AuthError('SAML assertion conditions are invalid.', 401)

    assertion_signatures = [
        child for child in list(assertion_el)
        if _local_name(child.tag) == 'Signature']
    response_signatures = [
        child for child in list(root) if _local_name(child.tag) == 'Signature']
    signature_candidates = assertion_signatures + response_signatures
    signed_verified = False
    allow_unsigned = _allow_unsigned_saml(cfg)
    if signature_candidates:
        certificate = str(cfg.get('certificate')
                          or secrets_cfg.get('certificate') or '')
        if not certificate:
            raise AuthError('SAML signing certificate is not configured.', 401)
        for signature_el in signature_candidates:
            if _verify_saml_signature(xml_text, signature_el, certificate,
                                      root=root, assertion_el=assertion_el):
                signed_verified = True
                break
        if not signed_verified:
            raise AuthError('SAML signature could not be verified', 401)
    elif not allow_unsigned:
        raise AuthError('SAML response is not signed', 401)

    name_id_el = _find_descendant(assertion_el, 'NameID')
    subject = (name_id_el.text or '').strip() if name_id_el is not None else ''
    attrs = _saml_attributes(assertion_el)

    def _attr(*names):
        for name in names:
            if name in attrs and attrs[name]:
                return attrs[name]
        return ''

    email = _attr(
        'email', 'mail', 'emailaddress', 'email_address',
        'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress',
        'urn:oid:0.9.2342.19200300.100.1.3')
    if not email and '@' in subject:
        email = subject
    first_name = _attr(
        'first_name', 'firstname', 'givenname', 'given_name', 'givenName'.lower(),
        'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname')
    last_name = _attr(
        'last_name', 'lastname', 'surname', 'sn', 'family_name',
        'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname')
    full_name = _attr('name', 'displayname', 'display_name', 'cn')
    username = _attr('username', 'uid', 'samaccountname', 'preferred_username',
                     'userprincipalname')
    if full_name and not first_name and not last_name:
        pieces = full_name.split()
        first_name = pieces[0] if pieces else ''
        last_name = ' '.join(pieces[1:]) if len(pieces) > 1 else ''
    if not subject:
        subject = _attr('subject', 'uid', 'samaccountname') or email or username
    if not username and email:
        username = email.split('@', 1)[0]

    assertion_id = str(assertion_el.get('ID') or assertion_el.get('Id')
                       or assertion_el.get('id') or '').strip()
    if not _saml_replay_check(issuer, assertion_id):
        raise AuthError('SAML assertion has already been used.', 401)
    email_verified = bool(signed_verified or allow_unsigned)
    return {
        'subject': subject,
        'sub': subject,
        'email': email.lower(),
        'email_verified': email_verified,
        'first_name': first_name,
        'last_name': last_name,
        'name': full_name,
        'username': username,
        'attributes': attrs,
    }


# ---------------------------------------------------------------------------
# LDAP (minimal stdlib LDAP v3 BER implementation)
# ---------------------------------------------------------------------------

def _ldap_escape(value: str) -> str:
    out = []
    for char in str(value or ''):
        if char in ('\\', '*', '(', ')', '\x00'):
            out.append('\\%02x' % ord(char))
        else:
            out.append(char)
    return ''.join(out)


def _ber_tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _der_length_bytes(len(value)) + value


def _ber_int(value: int, tag: int = 0x02) -> bytes:
    if value == 0:
        payload = b'\x00'
    elif value > 0:
        payload = value.to_bytes((value.bit_length() + 7) // 8, 'big')
        if payload[0] & 0x80:
            payload = b'\x00' + payload
    else:
        length = 1
        while True:
            try:
                payload = value.to_bytes(length, 'big', signed=True)
                break
            except OverflowError:
                length += 1
    return _ber_tlv(tag, payload)


def _ber_octet(value) -> bytes:
    if isinstance(value, str):
        value = value.encode('utf-8')
    return _ber_tlv(0x04, value or b'')


def _ber_bool(value: bool) -> bytes:
    return _ber_tlv(0x01, b'\xff' if value else b'\x00')


def _ber_filter_bytes(filter_text: str) -> bytes:
    text = str(filter_text or '').strip()
    pos = 0

    def parse():
        nonlocal pos
        if pos >= len(text) or text[pos] != '(':
            raise ValueError('invalid filter')
        pos += 1
        if pos < len(text) and text[pos] in '&|!':
            op = text[pos]
            pos += 1
            children = []
            while pos < len(text) and text[pos] == '(':
                children.append(parse())
            if pos >= len(text) or text[pos] != ')':
                raise ValueError('invalid filter')
            pos += 1
            if op == '!':
                if len(children) != 1:
                    raise ValueError('invalid not filter')
                return _ber_tlv(0xA2, children[0])
            return _ber_tlv(0xA0 if op == '&' else 0xA1,
                            b''.join(children))
        start = pos
        while pos < len(text) and text[pos] not in '=<>~':
            pos += 1
        if pos >= len(text) or text[pos] != '=':
            raise ValueError('unsupported filter')
        attr = text[start:pos]
        pos += 1
        val_start = pos
        while pos < len(text):
            if text[pos] == '\\':
                pos += 2
                continue
            if text[pos] == ')':
                break
            pos += 1
        if pos >= len(text):
            raise ValueError('invalid filter')
        raw_val = text[val_start:pos]
        pos += 1
        decoded = bytearray()
        i = 0
        while i < len(raw_val):
            if (raw_val[i] == '\\' and i + 2 < len(raw_val)
                    and re.match(r'^[0-9a-fA-F]{2}$', raw_val[i + 1:i + 3])):
                decoded.append(int(raw_val[i + 1:i + 3], 16))
                i += 3
            else:
                decoded.extend(raw_val[i].encode('utf-8'))
                i += 1
        return _ber_tlv(0xA3, _ber_octet(attr) + _ber_tlv(0x04, bytes(decoded)))

    result = parse()
    if pos != len(text):
        raise ValueError('trailing filter data')
    return result


def _recv_exact(sock, length: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < length:
        chunk = sock.recv(length - len(chunks))
        if not chunk:
            raise ConnectionError('LDAP connection closed')
        chunks.extend(chunk)
    return bytes(chunks)


def _ldap_read_tlv(sock):
    tag = _recv_exact(sock, 1)[0]
    first = _recv_exact(sock, 1)[0]
    if first & 0x80:
        count = first & 0x7F
        if count == 0 or count > 4:
            raise ValueError('invalid BER length')
        length = int.from_bytes(_recv_exact(sock, count), 'big')
    else:
        length = first
    value = _recv_exact(sock, length) if length else b''
    return tag, value


def _ldap_send(sock, message_id: int, op_tag: int, op_body: bytes) -> None:
    op = _ber_tlv(op_tag, op_body)
    envelope = _ber_int(message_id) + op
    sock.sendall(_ber_tlv(0x30, envelope))


def _ldap_read_message(sock):
    tag, value = _ldap_read_tlv(sock)
    if tag != 0x30:
        raise ValueError('invalid LDAP message')
    children = _der_children(value)
    if len(children) < 2:
        raise ValueError('invalid LDAP message')
    message_id = int.from_bytes(children[0][1], 'big')
    op_tag, op_value = children[1]
    return message_id, op_tag, op_value


def _ldap_result_code(op_value: bytes) -> int:
    children = _der_children(op_value)
    if not children:
        raise ValueError('missing result code')
    return int.from_bytes(children[0][1], 'big')


def _ldap_simple_bind(sock, message_id: int, dn: str, password: str) -> None:
    body = (_ber_int(3) + _ber_octet(dn)
            + _ber_tlv(0x80, password.encode('utf-8')))
    _ldap_send(sock, message_id, 0x60, body)
    _, op_tag, op_value = _ldap_read_message(sock)
    if op_tag != 0x61 or _ldap_result_code(op_value) != 0:
        raise AuthError('LDAP authentication failed.', 401)


def _ldap_parse_entry(op_value: bytes) -> tuple[str, dict]:
    children = _der_children(op_value)
    if len(children) < 2:
        return '', {}
    dn = children[0][1].decode('utf-8', errors='replace')
    attrs: dict[str, list[str]] = {}
    for attr_tag, attr_value in _der_children(children[1][1]):
        if attr_tag != 0x30:
            continue
        parts = _der_children(attr_value)
        if len(parts) < 2:
            continue
        name = parts[0][1].decode('utf-8', errors='replace')
        values = []
        for val_tag, val_bytes in _der_children(parts[1][1]):
            if val_tag == 0x04:
                values.append(val_bytes.decode('utf-8', errors='replace'))
        attrs[name] = values
    return dn, attrs


def ldap_authenticate(provider, username: str, password: str) -> dict:
    """Authenticate a username/password against an LDAP provider.

    A minimal LDAP v3 simple-bind/search implementation is included so the
    module does not require an optional third-party LDAP dependency.
    """
    if not str(username or '').strip() or not str(password or ''):
        raise AuthError('Username and password are required.', 400)
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}
    secrets_cfg = provider_secrets(provider)
    server_url = str(cfg.get('server_url') or '').strip()
    base_dn = str(cfg.get('base_dn') or '').strip()
    if not server_url or not base_dn:
        raise AuthError('LDAP authentication failed.', 401)
    try:
        parsed = urllib.parse.urlparse(server_url)
        if parsed.scheme not in ('ldap', 'ldaps') or not parsed.hostname:
            raise AuthError('LDAP authentication failed.', 401)
        port = parsed.port or (636 if parsed.scheme == 'ldaps' else 389)
        timeout = float(cfg.get('timeout') or 10)
    except AuthError:
        raise
    except Exception:
        raise AuthError('LDAP authentication failed.', 401)

    bind_dn = str(cfg.get('bind_dn') or '').strip()
    bind_password = str(secrets_cfg.get('bind_password') or '')
    escaped_username = _ldap_escape(username.strip())
    filter_template = str(cfg.get('user_filter') or '').strip()
    if not filter_template:
        filter_template = '(|(uid={username})(sAMAccountName={username}))'
    filter_text = filter_template.replace('{username}', escaped_username)
    if '%s' in filter_text:
        filter_text = filter_text.replace('%s', escaped_username)
    try:
        filter_bytes = _ber_filter_bytes(filter_text)
    except Exception:
        raise AuthError('LDAP authentication failed.', 401)

    raw_attrs = cfg.get('attributes')
    if isinstance(raw_attrs, list) and raw_attrs:
        attrs = [str(item) for item in raw_attrs if str(item).strip()]
    else:
        attrs = ['uid', 'sAMAccountName', 'mail', 'cn', 'sn', 'givenName',
                 'displayName', 'userPrincipalName', 'telephoneNumber']
    attr_sequence = _ber_tlv(0x30, b''.join(_ber_octet(a) for a in attrs))

    sock = None
    try:
        sock = socket.create_connection((parsed.hostname, port),
                                        timeout=timeout)
        if parsed.scheme == 'ldaps':
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
        message_id = 1
        if bind_dn:
            _ldap_simple_bind(sock, message_id, bind_dn, bind_password)
            message_id += 1
        search_body = (
            _ber_octet(base_dn)
            + _ber_int(2, tag=0x0A)
            + _ber_int(0, tag=0x0A)
            + _ber_int(0)
            + _ber_int(0)
            + _ber_bool(False)
            + filter_bytes
            + attr_sequence
        )
        _ldap_send(sock, message_id, 0x63, search_body)
        message_id += 1
        entries = []
        while True:
            _, op_tag, op_value = _ldap_read_message(sock)
            if op_tag == 0x64:
                entries.append(_ldap_parse_entry(op_value))
            elif op_tag == 0x65:
                if _ldap_result_code(op_value) != 0:
                    raise AuthError('LDAP authentication failed.', 401)
                break
            elif op_tag == 0x78:  # intermediate response
                continue
            else:
                raise AuthError('LDAP authentication failed.', 401)
        if not entries:
            raise AuthError('LDAP authentication failed.', 401)
        user_dn, found_attrs = entries[0]
        if not user_dn:
            raise AuthError('LDAP authentication failed.', 401)
        _ldap_simple_bind(sock, message_id, user_dn, str(password))
        try:
            _ldap_send(sock, message_id + 1, 0x42, b'')
        except Exception:
            pass
    except AuthError:
        raise
    except Exception:
        raise AuthError('LDAP authentication failed.', 401)
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def _first(*names):
        for name in names:
            for key, values in found_attrs.items():
                if key.lower() == name.lower() and values:
                    return values[0]
        return ''

    email = _first('mail', 'userPrincipalName', 'email')
    uid = _first('uid', 'sAMAccountName', 'userPrincipalName')
    cn = _first('cn', 'displayName') or user_dn
    given = _first('givenName')
    sn = _first('sn')
    if cn and not given and not sn:
        pieces = cn.split()
        given = pieces[0] if pieces else ''
        sn = ' '.join(pieces[1:]) if len(pieces) > 1 else ''
    if not email and '@' in uid:
        email = uid
    if not email:
        email = ''
    subject = uid or user_dn
    return {
        'subject': subject,
        'sub': subject,
        'username': uid or (email.split('@', 1)[0] if email else user_dn),
        'email': email.lower(),
        'email_verified': True,
        'first_name': given,
        'last_name': sn,
        'name': cn,
    }


# ---------------------------------------------------------------------------
# Claim normalization and SSO account resolution
# ---------------------------------------------------------------------------

def normalize_claims(provider, claims) -> dict:
    """Normalize provider claims and enforce domain/email policy."""
    raw = dict(claims or {}) if isinstance(claims, dict) else {}
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}

    subject_raw = (raw.get('sub') or raw.get('subject')
                   or raw.get('id') or raw.get('name_id')
                   or raw.get('nameID') or raw.get('user_id') or '')
    subject = str(subject_raw or '').strip()

    email_raw = (raw.get('email') or raw.get('mail')
                 or raw.get('emailAddress') or raw.get('upn') or '')
    email = str(email_raw or '').strip().lower()

    if _as_bool(cfg.get('trust_email'), False):
        email_verified = True
    else:
        email_verified = _as_bool(
            raw.get('email_verified', raw.get('emailVerified')), False)

    name_raw = raw.get('name') or raw.get('display_name') or ''
    name = str(name_raw or '').strip()
    first_name = str(raw.get('first_name') or raw.get('given_name')
                     or raw.get('firstname') or '').strip()
    last_name = str(raw.get('last_name') or raw.get('family_name')
                    or raw.get('surname') or raw.get('sn') or '').strip()
    if (not first_name and not last_name) and name:
        pieces = name.split()
        first_name = pieces[0] if pieces else ''
        last_name = ' '.join(pieces[1:]) if len(pieces) > 1 else ''
    if not first_name and not last_name and email:
        # Keep first/last empty here; provisioning applies final fallbacks.
        pass
    username = str(raw.get('username') or raw.get('preferred_username')
                   or raw.get('user_name') or '').strip()
    if not username and email:
        username = email.split('@', 1)[0]

    allowed_domains = _normalize_domains(
        getattr(provider, 'allowed_domains', None)
        or cfg.get('allowed_domains'))
    if allowed_domains:
        domain = email.rsplit('@', 1)[1] if '@' in email else ''
        if not domain:
            raise AuthError('Email domain is not allowed.', 403)
        allowed = False
        for pattern in allowed_domains:
            pattern = pattern.lstrip('@')
            if pattern.startswith('*.'):
                suffix = pattern[2:]
                if domain == suffix or domain.endswith('.' + suffix):
                    allowed = True
                    break
            elif domain == pattern or domain.endswith('.' + pattern):
                allowed = True
                break
        if not allowed:
            raise AuthError('Email domain is not allowed.', 403)

    require_verified = _as_bool(
        cfg.get('require_verified_email',
                _load_auth_policy().get('require_verified_email', True)),
        True)
    if require_verified and not email:
        raise AuthError('Email address is required.', 403)

    normalized = dict(raw)
    normalized.update({
        'subject': subject,
        'sub': subject,
        'email': email,
        'email_verified': bool(email_verified),
        'first_name': first_name,
        'last_name': last_name,
        'name': name,
        'username': username,
    })
    return normalized


def _unique_username(base: str) -> str:
    User = _model('User')
    cleaned = re.sub(r'[^a-z0-9._-]+', '', str(base or '').lower()).strip('._-')
    if not cleaned:
        cleaned = 'user'
    cleaned = cleaned[:36]
    for _ in range(25):
        candidate = f'{cleaned}_{secrets.token_hex(3)}'
        if User.query.filter_by(username=candidate).first() is None:
            return candidate
    return f'user_{secrets.token_hex(8)}'


def resolve_sso_user(provider, claims, actor_ip=None) -> dict:
    """Link or provision a local user from normalized SSO claims.

    Returns ``{'user': user, 'linked': bool, 'provisioned': bool}``.
    """
    if provider is None:
        raise AuthError('Authentication provider not found.', 404)
    User = _model('User')
    UserAuthIdentity = _model('UserAuthIdentity')
    Role = _model('Role')
    session = _session()
    cfg = provider.config if isinstance(getattr(provider, 'config', None),
                                        dict) else {}

    normalized = normalize_claims(provider, claims)
    subject = str(normalized.get('subject') or '').strip()
    if not subject:
        raise AuthError('Identity provider did not return a subject.', 401)
    require_verified = _as_bool(
        cfg.get('require_verified_email',
                _load_auth_policy().get('require_verified_email', True)),
        True)
    if require_verified and not normalized.get('email_verified'):
        raise AuthError('Email address is not verified.', 403)
    email = str(normalized.get('email') or '').strip().lower()
    if require_verified and not email:
        raise AuthError('Email address is not verified.', 403)

    now = _utcnow()
    provider_slug = getattr(provider, 'slug', None) or str(provider.id)

    identity = UserAuthIdentity.query.filter_by(
        provider_id=provider.id, provider_subject=subject).first()
    if identity is not None:
        user = identity.user or session.get(User, identity.user_id)
        if user is None or not getattr(user, 'active', True):
            raise AuthError('This account is disabled.', 403)
        identity.email = email or identity.email
        identity.email_verified = bool(normalized.get('email_verified'))
        identity.last_login_at = now
        user.last_login = now
        session.flush()
        _audit('users', user.id, 'SSO_LOGIN',
               new_values={'provider': provider_slug, 'email': email},
               user_id=user.id)
        return {'user': user, 'linked': False, 'provisioned': False}

    if email:
        from sqlalchemy import func
        user = User.query.filter(func.lower(User.email) == email).first()
    else:
        user = None

    if user is not None:
        if not getattr(user, 'active', True):
            raise AuthError('This account is disabled.', 403)
        existing_for_user = UserAuthIdentity.query.filter_by(
            provider_id=provider.id, user_id=user.id).first()
        if existing_for_user is not None and (
                existing_for_user.provider_subject != subject):
            raise AuthError(
                'This account is already linked to a different identity.', 403)
        identity = UserAuthIdentity(
            user_id=user.id,
            provider_id=provider.id,
            provider_subject=subject,
            email=email,
            email_verified=bool(normalized.get('email_verified')),
            last_login_at=now,
        )
        session.add(identity)
        user.last_login = now
        session.flush()
        _audit('user_auth_identities', identity.id, 'SSO_LINKED',
               new_values={'provider': provider_slug, 'user_id': user.id,
                           'email': email},
               user_id=user.id)
        _audit('users', user.id, 'SSO_LOGIN',
               new_values={'provider': provider_slug, 'email': email},
               user_id=user.id)
        return {'user': user, 'linked': True, 'provisioned': False}

    policy = (getattr(provider, 'unmatched_policy', None)
              or _load_auth_policy().get('unmatched_policy') or 'deny')
    policy = str(policy).strip().lower()
    if policy != 'provision':
        _audit('users', 0, 'SSO_LOGIN_DENIED',
               new_values={'provider': provider_slug, 'email': email,
                           'reason': 'unmatched_account'})
        raise AuthError(
            'No matching account for this identity provider.', 403)

    role = None
    if getattr(provider, 'default_role_id', None):
        role = session.get(Role, provider.default_role_id)
    if role is None:
        role = Role.query.filter_by(name='User').first()
    if role is None:
        raise AuthError(
            'No default role is configured for automatic provisioning.', 400)

    username = _unique_username(normalized.get('username')
                                or normalized.get('email', '').split('@')[0])
    first_name = str(normalized.get('first_name') or '').strip() or 'SSO'
    last_name = str(normalized.get('last_name') or '').strip() or 'User'
    from werkzeug.security import generate_password_hash
    random_password = secrets.token_urlsafe(32)
    user = User(
        username=username,
        email=email,
        password_hash=generate_password_hash(random_password),
        first_name=first_name[:100],
        last_name=last_name[:100],
        role_id=role.id,
        active=True,
        last_login=now,
    )
    session.add(user)
    session.flush()
    identity = UserAuthIdentity(
        user_id=user.id,
        provider_id=provider.id,
        provider_subject=subject,
        email=email,
        email_verified=bool(normalized.get('email_verified')),
        last_login_at=now,
    )
    session.add(identity)
    session.flush()
    _audit('users', user.id, 'SSO_PROVISIONED',
           new_values={'provider': provider_slug, 'email': email,
                       'username': username, 'role_id': role.id},
           user_id=user.id)
    _audit('user_auth_identities', identity.id, 'SSO_LINKED',
           new_values={'provider': provider_slug, 'user_id': user.id,
                       'email': email},
           user_id=user.id)
    _audit('users', user.id, 'SSO_LOGIN',
           new_values={'provider': provider_slug, 'email': email},
           user_id=user.id)
    return {'user': user, 'linked': True, 'provisioned': True}
