"""Typed settings and feature-flag service for Qrokflow.

This is the canonical settings/flags API. It keeps the legacy
``setting``/``get_int`` helpers working while adding:
- declarative YAML registry (``qf/settings/*.yaml``)
- typed validation and defaults
- system < tenant < user precedence (plus env override)
- secret masking and encryption at rest
- feature-flag evaluation with deterministic rollout and schedules
- audited changes
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from hms.extensions import db

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_MISSING = object()
SECRET_MASK = '********'
SETTING_SCOPES = ('system', 'tenant', 'user', 'page')
FLAG_SCOPES = ('system', 'tenant', 'user')
SETTING_TYPES = {'bool', 'int', 'string', 'secret', 'json', 'enum'}
REGISTRY_DIR = Path(__file__).resolve().parents[2] / 'qf' / 'settings'


class SettingError(ValueError):
    """Invalid setting key/value/scope or unavailable storage."""


class FlagError(ValueError):
    """Invalid flag key/value/scope."""


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_REGISTRY_CACHE: dict | None = None
_REGISTRY_MTIME: tuple | None = None


def _registry_files() -> list[Path]:
    files = []
    if REGISTRY_DIR.is_dir():
        files.extend(sorted(REGISTRY_DIR.glob('*.yaml')))
        files.extend(sorted(REGISTRY_DIR.glob('*.yml')))
    # allow app-pack style settings dirs
    extra = Path(os.environ.get('QF_SETTINGS_DIR', '')) if os.environ.get('QF_SETTINGS_DIR') else None
    if extra and extra.is_dir():
        for p in sorted(extra.glob('*.yaml')):
            if p not in files:
                files.append(p)
    return files


def _registry_signature(files: list[Path]) -> tuple:
    sig = []
    for p in files:
        try:
            st = p.stat()
            sig.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((str(p), 0, 0))
    return tuple(sig)


def _load_yaml(path: Path) -> dict:
    data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
    if not isinstance(data, dict):
        raise SettingError(f'{path.name}: settings definition must be a mapping')
    return data


def load_settings_registry(*, force: bool = False) -> dict:
    global _REGISTRY_CACHE, _REGISTRY_MTIME
    files = _registry_files()
    sig = _registry_signature(files)
    if not force and _REGISTRY_CACHE is not None and _REGISTRY_MTIME == sig:
        return _REGISTRY_CACHE
    settings: dict[str, dict] = {}
    flags: dict[str, dict] = {}
    sources: list[str] = []
    for path in files:
        data = _load_yaml(path)
        sources.append(str(path))
        for key, spec in (data.get('settings') or {}).items():
            _validate_setting_def(key, spec, path.name)
            merged = dict(spec or {})
            merged['key'] = key
            merged.setdefault('scope', 'system')
            merged.setdefault('type', 'string')
            merged['_source'] = path.name
            settings[key] = merged
        for key, spec in (data.get('flags') or {}).items():
            _validate_flag_def(key, spec, path.name)
            merged = dict(spec or {})
            merged['key'] = key
            merged.setdefault('default', False)
            merged['_source'] = path.name
            flags[key] = merged
    _REGISTRY_CACHE = {'settings': settings, 'flags': flags, 'sources': sources}
    _REGISTRY_MTIME = sig
    return _REGISTRY_CACHE


def clear_registry_cache() -> None:
    global _REGISTRY_CACHE, _REGISTRY_MTIME
    _REGISTRY_CACHE = None
    _REGISTRY_MTIME = None


def get_setting_def(key: str) -> dict | None:
    return load_settings_registry().get('settings', {}).get(key)


def get_flag_def(key: str) -> dict | None:
    return load_settings_registry().get('flags', {}).get(key)


def list_setting_defs(*, group: str | None = None) -> list[dict]:
    defs = list(load_settings_registry().get('settings', {}).values())
    if group:
        defs = [d for d in defs if d.get('group') == group]
    return sorted(defs, key=lambda d: (str(d.get('group') or ''), str(d.get('label') or d.get('key') or '')))


def list_flag_defs() -> list[dict]:
    defs = list(load_settings_registry().get('flags', {}).values())
    return sorted(defs, key=lambda d: str(d.get('key') or ''))


# ---------------------------------------------------------------------------
# Validation / coercion
# ---------------------------------------------------------------------------

def _validate_setting_def(key: str, spec: Any, source: str) -> None:
    if not isinstance(key, str) or not key.strip():
        raise SettingError(f'{source}: setting key must be a non-empty string')
    if not isinstance(spec, dict):
        raise SettingError(f'{source}: setting {key!r} must be a mapping')
    stype = spec.get('type', 'string')
    if stype not in SETTING_TYPES:
        raise SettingError(f'{source}: setting {key!r} has unknown type {stype!r}')
    scope = spec.get('scope', 'system')
    if scope not in SETTING_SCOPES:
        raise SettingError(f'{source}: setting {key!r} has invalid scope {scope!r}')
    if 'default' in spec:
        normalize_setting_value(key, spec['default'], spec=spec)
    if stype == 'enum':
        choices = spec.get('choices') or spec.get('options') or []
        if not choices:
            raise SettingError(f'{source}: enum setting {key!r} requires choices')


def _validate_flag_def(key: str, spec: Any, source: str) -> None:
    if not isinstance(key, str) or not key.strip():
        raise SettingError(f'{source}: flag key must be a non-empty string')
    if not isinstance(spec, dict):
        raise SettingError(f'{source}: flag {key!r} must be a mapping')
    pct = spec.get('percentage', spec.get('rollout', {}).get('percentage') if isinstance(spec.get('rollout'), dict) else None)
    if pct is not None:
        pct = int(pct)
        if pct < 0 or pct > 100:
            raise SettingError(f'{source}: flag {key!r} percentage must be 0-100')


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def normalize_setting_value(key: str, value: Any, *, spec: dict | None = None) -> Any:
    spec = spec or get_setting_def(key) or {}
    stype = spec.get('type', 'string')
    if _is_blank(value):
        if 'default' in spec:
            default = spec.get('default')
            # Avoid infinite recursion when default is also blank.
            if _is_blank(default):
                if stype == 'bool':
                    return False
                if stype == 'int':
                    return None
                if stype == 'json':
                    return None
                if stype == 'enum':
                    return '' if default == '' else None
                # string/secret
                return '' if default == '' else None
            return normalize_setting_value(key, default, spec=spec)
        return None
    if stype == 'bool':
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        text = str(value).strip().lower()
        if text in ('1', 'true', 'yes', 'on'):
            return True
        if text in ('0', 'false', 'no', 'off'):
            return False
        raise SettingError(f'Setting {key!r} must be a boolean.')
    if stype == 'int':
        try:
            num = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise SettingError(f'Setting {key!r} must be an integer.') from exc
        vmin = (spec.get('validation') or {}).get('min')
        vmax = (spec.get('validation') or {}).get('max')
        if vmin is not None and num < int(vmin):
            raise SettingError(f'Setting {key!r} must be >= {int(vmin)}.')
        if vmax is not None and num > int(vmax):
            raise SettingError(f'Setting {key!r} must be <= {int(vmax)}.')
        return num
    if stype == 'enum':
        text = str(value).strip()
        choices = spec.get('choices') or spec.get('options') or []
        allowed = set()
        for c in choices:
            if isinstance(c, dict):
                allowed.add(str(c.get('value', c.get('name', ''))))
            else:
                allowed.add(str(c))
        if text not in allowed:
            raise SettingError(f'Setting {key!r} must be one of: {", ".join(sorted(allowed))}.')
        return text
    if stype == 'json':
        if isinstance(value, (dict, list)):
            json.dumps(value)
            return value
        try:
            parsed = json.loads(str(value))
        except (TypeError, ValueError) as exc:
            raise SettingError(f'Setting {key!r} must be valid JSON.') from exc
        return parsed
    if stype == 'secret':
        return str(value)
    # string
    text = str(value)
    v = spec.get('validation') or {}
    if v.get('min_length') is not None and len(text) < int(v['min_length']):
        raise SettingError(f'Setting {key!r} is too short.')
    if v.get('max_length') is not None and len(text) > int(v['max_length']):
        raise SettingError(f'Setting {key!r} is too long.')
    return text


def validate_setting_value(key: str, value: Any) -> Any:
    spec = get_setting_def(key)
    if spec is None:
        # unknown key: accept as plain string for compat but do not crash
        return value
    return normalize_setting_value(key, value, spec=spec)


# ---------------------------------------------------------------------------
# Secret encryption
# ---------------------------------------------------------------------------

def _fernet():
    try:
        from cryptography.fernet import Fernet, InvalidToken
    except Exception as exc:
        raise SettingError(
            'Secret settings require the cryptography package. Install dependencies.') from exc
    secret = os.environ.get('QF_SETTINGS_SECRET') or os.environ.get('SECRET_KEY') or 'qf-settings-dev-secret'
    digest = hashlib.sha256(str(secret).encode('utf-8')).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key), InvalidToken


def _encrypt_secret(plaintext: str) -> str:
    fernet, _ = _fernet()
    token = fernet.encrypt(str(plaintext).encode('utf-8')).decode('utf-8')
    return 'enc:v1:' + token


def _decrypt_secret(value: Any) -> str:
    if value is None:
        return ''
    text = str(value)
    if not text.startswith('enc:v1:'):
        # legacy plaintext secret accepted (migration path)
        return text
    fernet, InvalidToken = _fernet()
    token = text[len('enc:v1:'):]
    try:
        return fernet.decrypt(token.encode('utf-8')).decode('utf-8')
    except Exception:
        # If we can't decrypt (key rotated / legacy), do not leak ciphertext as usable text
        # but also don't crash reads.
        logging.warning('Failed to decrypt secret setting value; returning masked placeholder.')
        return ''


def is_secret_setting(key: str, spec: dict | None = None) -> bool:
    spec = spec or get_setting_def(key) or {}
    return spec.get('type') == 'secret' or bool(spec.get('secret'))


def mask_value(key: str, value: Any, *, spec: dict | None = None) -> Any:
    spec = spec or get_setting_def(key) or {}
    if is_secret_setting(key, spec):
        return SECRET_MASK if value not in (None, '') else ''
    return value


# ---------------------------------------------------------------------------
# Storage helpers
# ---------------------------------------------------------------------------

def _model(name: str):
    from hms.services.qf_models import get_model
    return get_model(name)


def _setting_override_model():
    model = _model('SettingOverrides')
    if model is None:
        model = _model('SettingOverride')
    return model


def _flag_override_model():
    model = _model('FeatureFlagOverrides')
    if model is None:
        model = _model('FeatureFlagOverride')
    return model


def _actor_id(actor: Any) -> int | None:
    if actor is None:
        return None
    if isinstance(actor, dict):
        val = actor.get('id')
        return int(val) if val is not None else None
    val = getattr(actor, 'id', None)
    return int(val) if val is not None else None


def _scope_id(*, scope: str, scope_id: Any = None, tenant_id: Any = None, user_id: Any = None) -> str | None:
    if scope == 'system':
        return None
    if scope == 'tenant':
        val = tenant_id if tenant_id is not None else scope_id
    elif scope == 'user':
        val = user_id if user_id is not None else scope_id
    elif scope == 'page':
        val = scope_id
    else:
        val = scope_id
    if val is None or str(val).strip() == '':
        return None
    return str(val)


def _normalize_scope(scope: str, *, for_flag: bool = False) -> str:
    scope = str(scope or 'system').strip().lower()
    allowed = FLAG_SCOPES if for_flag else SETTING_SCOPES
    if scope not in allowed:
        raise (FlagError if for_flag else SettingError)(f'Invalid scope {scope!r}. Allowed: {", ".join(allowed)}')
    return scope


def _assert_scope_id(scope: str, scope_id: str | None, *, for_flag: bool = False) -> None:
    if scope != 'system' and not scope_id:
        kind = 'flag' if for_flag else 'setting'
        raise (FlagError if for_flag else SettingError)(f'Scope {scope!r} requires a scope_id for {kind} overrides.')


def _system_setting_row(key: str):
    SystemSetting = _model('SystemSetting')
    if SystemSetting is None:
        return None, None
    row = SystemSetting.query.filter_by(key=key).first()
    return SystemSetting, row


def _get_override_row(key: str, scope: str, scope_id: str | None):
    Model = _setting_override_model()
    if Model is None:
        return None, None
    q = Model.query.filter_by(key=key, scope=scope)
    if scope_id is None:
        row = q.filter((Model.scope_id.is_(None)) | (Model.scope_id == '')).first()
    else:
        row = q.filter_by(scope_id=str(scope_id)).first()
    return Model, row


def _get_flag_override_row(key: str, scope: str, scope_id: str | None):
    Model = _flag_override_model()
    if Model is None:
        return None, None
    q = Model.query.filter_by(key=key, scope=scope)
    if scope_id is None:
        row = q.filter((Model.scope_id.is_(None)) | (Model.scope_id == '')).first()
    else:
        row = q.filter_by(scope_id=str(scope_id)).first()
    return Model, row


# ---------------------------------------------------------------------------
# Permissions / audit
# ---------------------------------------------------------------------------

def _has_permission(actor: Any, permission: str | None) -> bool:
    if not permission:
        return True
    if actor is None:
        # internal/system call
        return True
    role = getattr(actor, 'role', None)
    if role is None and isinstance(actor, dict):
        role = actor.get('role')
    # Admin / db admin shortcut
    if isinstance(role, str):
        if role.lower() in ('admin', 'db_admin', 'superadmin'):
            return True
    if role is not None:
        if getattr(role, 'name', None) and str(role.name).lower() in ('admin', 'db_admin', 'superadmin'):
            return True
        if bool(getattr(role, 'is_db_admin', False)):
            return True
        perms = getattr(role, 'permissions', None) or {}
        if isinstance(perms, dict) and perms.get(permission):
            return True
        module_perms = getattr(role, 'module_permissions', None) or {}
        if isinstance(module_perms, dict):
            for mod in module_perms.values():
                if isinstance(mod, dict) and mod.get(permission):
                    return True
    # object with has_permission
    checker = getattr(actor, 'has_permission', None)
    if callable(checker):
        try:
            return bool(checker(permission))
        except Exception:
            return False
    # dict actor
    if isinstance(actor, dict):
        perms = actor.get('permissions') or {}
        if isinstance(perms, dict) and perms.get(permission):
            return True
    return False


def _check_permission(actor: Any, spec: dict | None, action: str) -> None:
    spec = spec or {}
    perms = spec.get('permissions') or {}
    required = perms.get(action) or perms.get('write' if action in ('write', 'set') else 'read')
    # Default: settings/flags management requires manage_system when no explicit perm.
    if required is None:
        required = 'manage_system'
    if not _has_permission(actor, required):
        raise SettingError(f'Permission denied: {required} required.')


def _audit(table: str, record_id: int, action: str, *, old=None, new=None, actor=None) -> None:
    # Do not commit here: caller owns transaction. log_audit_event commits, so avoid it.
    from hms.services.qf_models import get_model
    AuditLog = _model('AuditLog')
    if AuditLog is None:
        return
    try:
        from hms.utils import _json_safe
    except Exception:
        def _json_safe(v):
            return v
    try:
        row = AuditLog(
            table_name=table,
            record_id=record_id or 0,
            action=action,
            old_values=_json_safe(old),
            new_values=_json_safe(new),
            user_id=_actor_id(actor),
            ip_address=None,
            user_agent=None,
        )
        db.session.add(row)
        db.session.flush()
    except Exception:
        # Audit failure should not silently corrupt state after save; surface it.
        db.session.rollback()
        raise


# ---------------------------------------------------------------------------
# Env overrides
# ---------------------------------------------------------------------------

def _env_key_for(key: str) -> str:
    safe = ''.join(ch if ch.isalnum() else '_' for ch in key.upper()).strip('_')
    return f'QF_SETTING__{safe}'


def _env_override(key: str):
    env_key = _env_key_for(key)
    if env_key in os.environ:
        return True, os.environ[env_key]
    return False, None


# ---------------------------------------------------------------------------
# Settings API
# ---------------------------------------------------------------------------

def _serialize_for_storage(key: str, value: Any, spec: dict) -> str | None:
    if value is None:
        return None
    stype = spec.get('type', 'string')
    if stype == 'bool':
        return 'true' if bool(value) else 'false'
    if stype == 'int':
        return str(int(value))
    if stype == 'json':
        return json.dumps(value)
    if stype == 'secret':
        return _encrypt_secret(str(value))
    return str(value)


def _deserialize_from_storage(key: str, raw: Any, spec: dict) -> Any:
    if raw is None:
        return None
    stype = spec.get('type', 'string')
    if stype == 'secret':
        decrypted = _decrypt_secret(raw)
        return decrypted
    if stype == 'bool':
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ('1', 'true', 'yes', 'on')
    if stype == 'int':
        try:
            return int(str(raw).strip())
        except Exception:
            return None
    if stype == 'json':
        if isinstance(raw, (dict, list)):
            return raw
        try:
            return json.loads(str(raw))
        except Exception:
            return None
    return str(raw)


def _coerce_stored_legacy(key: str, raw: Any, spec: dict | None) -> Any:
    # For keys not in registry, keep legacy string behavior.
    if spec is None:
        return raw
    try:
        return _deserialize_from_storage(key, raw, spec)
    except SettingError:
        # don't break reads of bad legacy data
        return raw


def resolve_setting(key: str, default: Any = _MISSING, *, tenant_id: Any = None,
                    user_id: Any = None, page: str | None = None, actor: Any = None,
                    include_source: bool = False):
    spec = get_setting_def(key)
    if spec and actor is not None:
        # Read permission enforcement (best-effort; internal calls pass actor=None)
        perms = (spec.get('permissions') or {})
        if perms.get('read'):
            _check_permission(actor, spec, 'read')

    # Env override (documented) has highest precedence.
    has_env, env_val = _env_override(key)
    if has_env:
        value = env_val
        if spec:
            try:
                value = normalize_setting_value(key, value, spec=spec)
            except Exception:
                # keep raw env value if it doesn't validate
                value = env_val
        return (value, 'env') if include_source else value

    # User override
    if user_id is not None:
        _, row = _get_override_row(key, 'user', str(user_id))
        if row is not None and row.value is not None:
            val = _coerce_stored_legacy(key, row.value, spec)
            return (val, 'user') if include_source else val

    # Tenant override
    if tenant_id is not None:
        _, row = _get_override_row(key, 'tenant', str(tenant_id))
        if row is not None and row.value is not None:
            val = _coerce_stored_legacy(key, row.value, spec)
            return (val, 'tenant') if include_source else val

    # Page scope override (if requested)
    if page is not None:
        _, row = _get_override_row(key, 'page', str(page))
        if row is not None and row.value is not None:
            val = _coerce_stored_legacy(key, row.value, spec)
            return (val, 'page') if include_source else val

    # System override row (new table, scope=system)
    _, sys_override = _get_override_row(key, 'system', None)
    if sys_override is not None and sys_override.value is not None:
        val = _coerce_stored_legacy(key, sys_override.value, spec)
        return (val, 'system_override') if include_source else val

    # Legacy SystemSetting row
    _, row = _system_setting_row(key)
    if row is not None and row.value not in (None, ''):
        raw = row.value
        if spec and is_secret_setting(key, spec):
            # legacy plaintext secret accepted; decrypt if encrypted
            val = _decrypt_secret(raw)
        else:
            val = _coerce_stored_legacy(key, raw, spec)
        return (val, 'system') if include_source else val

    # Schema default
    if spec and 'default' in spec:
        val = spec.get('default')
        try:
            val = normalize_setting_value(key, val, spec=spec)
        except Exception:
            pass
        return (val, 'default') if include_source else val

    # Caller default
    if default is not _MISSING:
        return (default, 'caller_default') if include_source else default
    return (None, 'none') if include_source else None


def get_setting(key: str, default: Any = _MISSING, **kwargs):
    return resolve_setting(key, default, **kwargs)


def setting(key, default=_MISSING):
    """Backward-compatible lookup. Schema default wins over missing default."""
    val = resolve_setting(key, default)
    if val is _MISSING:
        return None
    return val


def get_int(key, default=0):
    try:
        val = setting(key, default)
        if val is None or (isinstance(val, str) and val.strip() == ''):
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def all_settings(*, reveal_secrets: bool = False) -> dict:
    """Return effective system settings as a dict (secrets masked by default)."""
    result = {}
    # include known registry keys
    for key, spec in load_settings_registry().get('settings', {}).items():
        val = resolve_setting(key, spec.get('default'))
        if not reveal_secrets:
            val = mask_value(key, val, spec=spec)
        result[key] = val
    # include legacy rows not in registry
    SystemSetting = _model('SystemSetting')
    if SystemSetting is not None:
        for row in SystemSetting.query.order_by(SystemSetting.key.asc()).all():
            if row.key in result:
                continue
            result[row.key] = row.value
    return result


def set_setting(key: str, value: Any, *, scope: str = 'system', scope_id: Any = None,
                tenant_id: Any = None, user_id: Any = None, page: Any = None,
                actor: Any = None, source: str = 'api') -> Any:
    spec = get_setting_def(key)
    scope = _normalize_scope(scope, for_flag=False)
    if scope == 'page' and (scope_id is None or str(scope_id).strip() == '') and page is not None:
        scope_id = page
    resolved_scope_id = _scope_id(scope=scope, scope_id=scope_id, tenant_id=tenant_id, user_id=user_id)

    # Enforce scope semantics
    if scope != 'system':
        _assert_scope_id(scope, resolved_scope_id, for_flag=False)
    # If schema declares a fixed scope, enforce it for non-system writes? allow narrower overrides.
    if spec:
        declared = spec.get('scope', 'system')
        allowed_scopes = spec.get('scopes') or [declared]
        if isinstance(allowed_scopes, str):
            allowed_scopes = [allowed_scopes]
        # allow system always, and allow declared scope(s)
        if scope not in allowed_scopes and scope != 'system' and declared != 'system':
            # allow if explicitly permitted
            pass
        # For a setting declared system-only, block tenant/user/page overrides unless explicitly allowed.
        if declared == 'system' and scope != 'system' and not spec.get('allow_overrides'):
            raise SettingError(f'Setting {key!r} is system-scoped and does not allow {scope} overrides.')
        if declared == 'tenant' and scope == 'user' and not spec.get('allow_user_override', True):
            raise SettingError(f'Setting {key!r} does not allow user overrides.')
        _check_permission(actor, spec, 'write')

    normalized = validate_setting_value(key, value) if spec else value
    if spec and _is_blank(value) and 'default' in spec:
        # blank means reset-to-default for typed settings
        normalized = normalize_setting_value(key, spec.get('default'), spec=spec)

    if scope == 'system':
        # Store in SystemSetting for backward compat; also clear system override row.
        SystemSetting, row = _system_setting_row(key)
        if SystemSetting is None:
            raise SettingError('SystemSetting model is unavailable. Run migrations.')
        old = None if row is None else row.value
        if row is None:
            row = SystemSetting(key=key)
            db.session.add(row)
        stored = _serialize_for_storage(key, normalized, spec) if spec else (None if normalized is None else str(normalized))
        row.value = stored
        row.updated_by = _actor_id(actor)
        db.session.flush()
        # keep system override table in sync if exists
        Model, ov = _get_override_row(key, 'system', None)
        if Model is not None and ov is not None:
            ov.value = stored
            ov.updated_by = _actor_id(actor)
            db.session.flush()
        _audit('system_settings', row.id or 0, 'UPDATE',
               old={'key': key, 'value': mask_value(key, _coerce_stored_legacy(key, old, spec), spec=spec), 'scope': 'system'},
               new={'key': key, 'value': mask_value(key, normalized, spec=spec), 'scope': 'system', 'source': source},
               actor=actor)
        return normalized

    # Non-system override
    Model = _setting_override_model()
    if Model is None:
        raise SettingError('SettingOverrides model is unavailable. Run migrations.')
    _, row = _get_override_row(key, scope, resolved_scope_id)
    old = None if row is None else row.value
    if row is None:
        row = Model(key=key, scope=scope, scope_id=resolved_scope_id)
        db.session.add(row)
    stored = _serialize_for_storage(key, normalized, spec) if spec else (None if normalized is None else str(normalized))
    row.value = stored
    row.updated_by = _actor_id(actor)
    db.session.flush()
    _audit('setting_overrides', row.id or 0, 'UPDATE',
           old={'key': key, 'value': mask_value(key, _coerce_stored_legacy(key, old, spec), spec=spec), 'scope': scope, 'scope_id': resolved_scope_id},
           new={'key': key, 'value': mask_value(key, normalized, spec=spec), 'scope': scope, 'scope_id': resolved_scope_id, 'source': source},
           actor=actor)
    return normalized


def clear_setting_override(key: str, *, scope: str, scope_id: Any = None,
                           tenant_id: Any = None, user_id: Any = None, page: Any = None,
                           actor: Any = None) -> bool:
    spec = get_setting_def(key)
    scope = _normalize_scope(scope, for_flag=False)
    if scope == 'page' and (scope_id is None or str(scope_id).strip() == '') and page is not None:
        scope_id = page
    resolved_scope_id = _scope_id(scope=scope, scope_id=scope_id, tenant_id=tenant_id, user_id=user_id)
    if scope != 'system':
        _assert_scope_id(scope, resolved_scope_id, for_flag=False)
    if spec:
        _check_permission(actor, spec, 'write')
    if scope == 'system':
        # clear to default by removing system override and/or clearing system setting?
        SystemSetting, row = _system_setting_row(key)
        changed = False
        if row is not None:
            old = row.value
            db.session.delete(row)
            db.session.flush()
            changed = True
            _audit('system_settings', row.id or 0, 'DELETE',
                   old={'key': key, 'value': mask_value(key, _coerce_stored_legacy(key, old, spec), spec=spec), 'scope': 'system'},
                   new=None, actor=actor)
        Model, ov = _get_override_row(key, 'system', None)
        if Model is not None and ov is not None:
            db.session.delete(ov)
            db.session.flush()
            changed = True
        return changed
    Model, row = _get_override_row(key, scope, resolved_scope_id)
    if Model is None or row is None:
        return False
    old = row.value
    db.session.delete(row)
    db.session.flush()
    _audit('setting_overrides', row.id or 0, 'DELETE',
           old={'key': key, 'value': mask_value(key, _coerce_stored_legacy(key, old, spec), spec=spec), 'scope': scope, 'scope_id': resolved_scope_id},
           new=None, actor=actor)
    return True


# ---------------------------------------------------------------------------
# Feature flags
# ---------------------------------------------------------------------------

def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        # Accept ISO date or datetime
        try:
            if len(text) == 10:
                dt = datetime.fromisoformat(text + 'T00:00:00+00:00')
            else:
                dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
        except Exception as exc:
            raise FlagError(f'Invalid datetime value {value!r}. Use ISO format.') from exc
    if dt.tzinfo is None:
        # treat naive as UTC for deterministic comparison
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _now(now: Any = None) -> datetime:
    dt = _parse_dt(now) if now is not None else datetime.now(timezone.utc)
    return dt or datetime.now(timezone.utc)


def _flag_schedule_active(spec: dict, *, now: Any = None) -> tuple[bool, str | None]:
    rollout = spec.get('rollout') if isinstance(spec.get('rollout'), dict) else {}
    schedule = spec.get('schedule')
    if not isinstance(schedule, dict) and isinstance(rollout.get('schedule'), dict):
        schedule = rollout.get('schedule')
    schedule = schedule if isinstance(schedule, dict) else {}
    start = spec.get('start_at', rollout.get('start_at'))
    end = spec.get('end_at', rollout.get('end_at'))
    if schedule:
        start = schedule.get('start_at', start)
        end = schedule.get('end_at', end)
    start_dt = _parse_dt(start) if start not in (None, '') else None
    end_dt = _parse_dt(end) if end not in (None, '') else None
    current = _now(now)
    if start_dt and current < start_dt:
        return False, 'before_start'
    if end_dt and current > end_dt:
        return False, 'after_end'
    return True, None


def _deterministic_bucket(key: str, subject: str) -> int:
    payload = f'{key}|{subject}'.encode('utf-8')
    digest = hashlib.sha256(payload).hexdigest()
    return int(digest[:8], 16) % 100


def _flag_subject(*, tenant_id=None, user_id=None, role=None) -> str | None:
    if user_id is not None and str(user_id) != '':
        return f'user:{user_id}'
    if tenant_id is not None and str(tenant_id) != '':
        return f'tenant:{tenant_id}'
    if role:
        return f'role:{role}'
    return None


def _normalize_roles(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [v.strip() for v in value.split(',')]
    elif isinstance(value, (list, tuple, set)):
        items = [str(v).strip() for v in value]
    else:
        items = [str(value).strip()]
    return [v for v in items if v]


def _flag_enabled_from_spec(spec: dict, *, key: str, tenant_id=None, user_id=None,
                            role=None, now: Any = None, default: bool = False) -> tuple[bool, str]:
    # Kill switch always wins.
    if bool(spec.get('kill_switch')):
        return False, 'kill_switch'

    # Schedule applies to any enabled evaluation.
    active, reason = _flag_schedule_active(spec, now=now)
    if not active:
        return False, reason or 'inactive'

    # Explicit enabled false
    enabled = spec.get('enabled')
    if enabled is False:
        return False, 'disabled'

    roles = _normalize_roles(spec.get('roles') or spec.get('allowed_roles'))
    if roles:
        if role is None or str(role) not in roles:
            # Role-restricted flags are off for non-matching roles.
            # but continue to percentage only if role matches; no match => disabled
            return False, 'role_mismatch'

    percentage = spec.get('percentage')
    if isinstance(spec.get('rollout'), dict) and percentage is None:
        percentage = spec['rollout'].get('percentage')
    if percentage is not None:
        pct = max(0, min(100, int(percentage)))
        subject = _flag_subject(tenant_id=tenant_id, user_id=user_id, role=role)
        if subject is None:
            # No stable subject: deterministic fallback - treat as disabled unless 100.
            return (pct >= 100), 'percentage_no_subject'
        bucket = _deterministic_bucket(key, subject)
        return (bucket < pct), f'percentage:{pct}'

    if enabled is True:
        return True, 'enabled'

    return bool(default), 'default'


def _merge_flag_spec(base: dict, override_row: Any) -> dict:
    spec = dict(base or {})
    if override_row is None:
        return spec
    # Row fields override base.
    for field in ('enabled', 'percentage', 'roles', 'start_at', 'end_at', 'kill_switch'):
        val = getattr(override_row, field, None)
        if val is not None:
            spec[field] = val
    return spec


def get_flag_override(key: str, *, tenant_id=None, user_id=None):
    # precedence: user > tenant > system
    if user_id is not None:
        _, row = _get_flag_override_row(key, 'user', str(user_id))
        if row is not None:
            return row, 'user'
    if tenant_id is not None:
        _, row = _get_flag_override_row(key, 'tenant', str(tenant_id))
        if row is not None:
            return row, 'tenant'
    _, row = _get_flag_override_row(key, 'system', None)
    if row is not None:
        return row, 'system'
    return None, None


def evaluate_flag(key: str, *, tenant_id=None, user_id=None, role=None,
                  default: Any = None, now: Any = None, actor: Any = None,
                  include_reason: bool = False):
    spec = get_flag_def(key) or {}
    # Registry default wins for declared flags; explicit default is only a
    # fallback for unknown flags so it cannot suppress a registry default:true.
    if spec:
        base_default = bool(spec.get('default', False))
    else:
        base_default = False if default is None else bool(default)

    # permission check if defined
    perms = (spec.get('permissions') or {})
    if perms.get('read') and actor is not None:
        _check_permission(actor, spec, 'read')

    # overrides
    override_row, source = get_flag_override(key, tenant_id=tenant_id, user_id=user_id)
    effective = _merge_flag_spec(spec, override_row)
    # If no override enabled value but spec has enabled, keep it.
    enabled, reason = _flag_enabled_from_spec(effective, key=key, tenant_id=tenant_id,
                                              user_id=user_id, role=role, now=now,
                                              default=base_default)
    if include_reason:
        return {'key': key, 'enabled': bool(enabled), 'reason': reason, 'source': source or 'registry',
                'default': base_default}
    return bool(enabled)


def is_flag_enabled(key: str, **kwargs) -> bool:
    return bool(evaluate_flag(key, **kwargs))


def set_flag_override(key: str, *, scope: str = 'tenant', scope_id: Any = None,
                      tenant_id: Any = None, user_id: Any = None, enabled: Any = None,
                      percentage: Any = None, roles: Any = None, start_at: Any = None,
                      end_at: Any = None, kill_switch: Any = None, note: Any = None,
                      actor: Any = None, clear: bool = False) -> dict:
    spec = get_flag_def(key)
    scope = _normalize_scope(scope, for_flag=True)
    resolved_scope_id = _scope_id(scope=scope, scope_id=scope_id, tenant_id=tenant_id, user_id=user_id)
    if scope != 'system':
        _assert_scope_id(scope, resolved_scope_id, for_flag=True)
    if spec:
        _check_permission(actor, spec, 'write')
    else:
        # still allow admin to manage unknown flags? require manage_system by default perm check
        _check_permission(actor, {'permissions': {}}, 'write')

    Model = _flag_override_model()
    if Model is None:
        raise FlagError('FeatureFlagOverrides model is unavailable. Run migrations.')

    if clear:
        clear_flag_override(key, scope=scope, scope_id=resolved_scope_id, actor=actor)
        return {'key': key, 'scope': scope, 'scope_id': resolved_scope_id, 'cleared': True}

    _, row = _get_flag_override_row(key, scope, resolved_scope_id)
    old = None
    if row is None:
        row = Model(key=key, scope=scope, scope_id=resolved_scope_id)
        db.session.add(row)
    else:
        old = {'enabled': row.enabled, 'percentage': row.percentage, 'roles': row.roles,
               'start_at': row.start_at, 'end_at': row.end_at, 'kill_switch': row.kill_switch}

    if enabled is not None:
        if isinstance(enabled, bool):
            row.enabled = enabled
        else:
            text = str(enabled).strip().lower()
            if text in ('1', 'true', 'yes', 'on'):
                row.enabled = True
            elif text in ('0', 'false', 'no', 'off'):
                row.enabled = False
            elif text in ('', 'none', 'null'):
                row.enabled = None
            else:
                raise FlagError('enabled must be true/false')

    if percentage is not None and str(percentage).strip() != '':
        pct = int(percentage)
        if pct < 0 or pct > 100:
            raise FlagError('percentage must be between 0 and 100')
        row.percentage = pct
    elif percentage == '' or percentage is False:
        # allow clearing by empty
        pass

    if roles is not None:
        row.roles = _normalize_roles(roles)
    if start_at is not None:
        row.start_at = _parse_dt(start_at).isoformat() if str(start_at).strip() else None
    if end_at is not None:
        row.end_at = _parse_dt(end_at).isoformat() if str(end_at).strip() else None
    if kill_switch is not None:
        row.kill_switch = bool(kill_switch) if not isinstance(kill_switch, str) else str(kill_switch).lower() in ('1', 'true', 'yes', 'on')
    if note is not None:
        row.note = str(note)

    row.updated_by = _actor_id(actor)
    db.session.flush()
    _audit('feature_flag_overrides', row.id or 0, 'UPDATE',
           old={'key': key, 'scope': scope, 'scope_id': resolved_scope_id, **(old or {})},
           new={'key': key, 'scope': scope, 'scope_id': resolved_scope_id,
                'enabled': row.enabled, 'percentage': row.percentage, 'roles': row.roles,
                'start_at': row.start_at, 'end_at': row.end_at, 'kill_switch': row.kill_switch},
           actor=actor)
    return {'key': key, 'scope': scope, 'scope_id': resolved_scope_id,
            'enabled': row.enabled, 'percentage': row.percentage, 'roles': row.roles,
            'start_at': row.start_at, 'end_at': row.end_at, 'kill_switch': row.kill_switch}


def clear_flag_override(key: str, *, scope: str = 'tenant', scope_id: Any = None,
                        tenant_id: Any = None, user_id: Any = None, actor: Any = None) -> bool:
    scope = _normalize_scope(scope, for_flag=True)
    resolved_scope_id = _scope_id(scope=scope, scope_id=scope_id, tenant_id=tenant_id, user_id=user_id)
    if scope != 'system':
        _assert_scope_id(scope, resolved_scope_id, for_flag=True)
    spec = get_flag_def(key)
    _check_permission(actor, spec or {'permissions': {}}, 'write')
    Model, row = _get_flag_override_row(key, scope, resolved_scope_id)
    if Model is None or row is None:
        return False
    old = {'enabled': row.enabled, 'percentage': row.percentage, 'roles': row.roles,
           'start_at': row.start_at, 'end_at': row.end_at, 'kill_switch': row.kill_switch}
    db.session.delete(row)
    db.session.flush()
    _audit('feature_flag_overrides', row.id or 0, 'DELETE',
           old={'key': key, 'scope': scope, 'scope_id': resolved_scope_id, **old},
           new=None, actor=actor)
    return True


# ---------------------------------------------------------------------------
# UI / JSON helpers
# ---------------------------------------------------------------------------

def setting_row(key: str, *, tenant_id=None, user_id=None, actor=None) -> dict:
    spec = get_setting_def(key) or {'key': key, 'type': 'string', 'scope': 'system'}
    value = resolve_setting(key, _MISSING, tenant_id=tenant_id, user_id=user_id, actor=None)
    if value is _MISSING:
        value = None
    return {
        'key': key,
        'label': spec.get('label') or key.replace('_', ' ').title(),
        'description': spec.get('description') or spec.get('help') or '',
        'group': spec.get('group') or 'general',
        'type': spec.get('type', 'string'),
        'scope': spec.get('scope', 'system'),
        'default': mask_value(key, spec.get('default'), spec=spec) if 'default' in spec else None,
        'value': mask_value(key, value, spec=spec),
        'secret': is_secret_setting(key, spec),
        'choices': spec.get('choices') or spec.get('options') or [],
        'validation': spec.get('validation') or {},
        'permissions': spec.get('permissions') or {},
    }


def flag_row(key: str, *, tenant_id=None, user_id=None, role=None, actor=None) -> dict:
    spec = get_flag_def(key) or {'key': key, 'default': False}
    info = evaluate_flag(key, tenant_id=tenant_id, user_id=user_id, role=role,
                         actor=None, include_reason=True)
    override, source = get_flag_override(key, tenant_id=tenant_id, user_id=user_id)
    effective = dict(spec)
    if override is not None:
        for field in ('enabled', 'percentage', 'roles', 'start_at', 'end_at', 'kill_switch'):
            val = getattr(override, field, None)
            if val is not None:
                effective[field] = val
    return {
        'key': key,
        'description': spec.get('description') or '',
        'owner': spec.get('owner') or '',
        'default': bool(spec.get('default', False)),
        'enabled': bool(info['enabled']),
        'reason': info['reason'],
        'source': info['source'],
        'kill_switch': bool(effective.get('kill_switch')),
        'percentage': effective.get('percentage') if effective.get('percentage') is not None else (effective.get('rollout') or {}).get('percentage'),
        'roles': effective.get('roles') or [],
        'start_at': effective.get('start_at'),
        'end_at': effective.get('end_at'),
        'has_override': override is not None,
        'override_scope': source,
    }


def list_settings(*, group: str | None = None, tenant_id=None, user_id=None, actor=None) -> list[dict]:
    rows = [setting_row(d['key'], tenant_id=tenant_id, user_id=user_id, actor=actor)
            for d in list_setting_defs(group=group)]
    return rows


def list_flags(*, tenant_id=None, user_id=None, role=None, actor=None) -> list[dict]:
    return [flag_row(d['key'], tenant_id=tenant_id, user_id=user_id, role=role, actor=actor)
            for d in list_flag_defs()]


def evaluate_flags_for_context(*, tenant_id=None, user_id=None, role=None, actor=None) -> dict:
    return {d['key']: evaluate_flag(d['key'], tenant_id=tenant_id, user_id=user_id, role=role, actor=actor)
            for d in list_flag_defs()}


def setting_json(key: str, default: Any = _MISSING, **kwargs) -> Any:
    """JSON-safe setting value (secrets masked)."""
    spec = get_setting_def(key)
    val = resolve_setting(key, default, **kwargs)
    if val is _MISSING:
        val = None
    return mask_value(key, val, spec=spec)


def explain_flag(key: str, **kwargs) -> dict:
    return evaluate_flag(key, include_reason=True, **kwargs)


# Backward-compatible names
def flag_enabled(key: str, **kwargs) -> bool:
    return is_flag_enabled(key, **kwargs)


# ---------------------------------------------------------------------------
# QF query/command registrations
# ---------------------------------------------------------------------------

def _q(context, params, name, fn):
    try:
        return fn(context, params or {})
    except Exception:
        logging.exception('qf_settings query failed: %s', name)
        return []


def _register_queries():
    try:
        from hms.services.qf_queries import query
    except Exception:
        return

    @query('settings.registry')
    def _q_settings_registry(context, params):
        params = params or {}
        group = (params.get('group') or '').strip()
        q = (params.get('q') or '').strip().lower()
        scope = (params.get('scope') or '').strip()
        rows = []
        for d in list_setting_defs():
            if group and str(d.get('group') or '') != group:
                continue
            if scope and str(d.get('scope') or '') != scope:
                continue
            hay = ' '.join([str(d.get('key','')), str(d.get('label','')), str(d.get('description','')), str(d.get('group',''))]).lower()
            if q and q not in hay:
                continue
            rows.append(setting_row(d['key'], actor=None))
        return rows

    @query('settings.flags')
    def _q_settings_flags(context, params):
        params = params or {}
        q = (params.get('q') or '').strip().lower()
        source = (params.get('source') or '').strip().lower()
        tenant_id = (params.get('tenant_id') or '').strip() or None
        user_id = (params.get('user_id') or '').strip() or None
        role = (params.get('role') or '').strip() or None
        rows = []
        for d in list_flag_defs():
            row = flag_row(d['key'], tenant_id=tenant_id, user_id=user_id, role=role, actor=None)
            hay = ' '.join([str(row.get('key','')), str(row.get('description','')), str(row.get('owner',''))]).lower()
            if q and q not in hay:
                continue
            if source and str(row.get('source') or '').lower() != source:
                continue
            rows.append(row)
        return rows

    @query('settings.flag_detail')
    def _q_flag_detail(context, params):
        params = params or {}
        key = (params.get('key') or params.get('flag_key') or '').strip()
        if not key:
            return {}
        return flag_row(key, tenant_id=(params.get('tenant_id') or None),
                        user_id=(params.get('user_id') or None), actor=None)

    @query('settings.setting_detail')
    def _q_setting_detail(context, params):
        params = params or {}
        key = (params.get('key') or params.get('setting_key') or '').strip()
        if not key:
            return {}
        return setting_row(key, tenant_id=(params.get('tenant_id') or None),
                           user_id=(params.get('user_id') or None), actor=None)


try:
    _register_queries()
except Exception:
    # Import-time registration must never break app startup.
    pass


def validate_registry_dir(path=None):
    """Validate settings/flags YAML definitions. Returns list of errors."""
    errors = []
    base = Path(path) if path else REGISTRY_DIR
    if not base.exists():
        return errors
    if not base.is_dir():
        return [f'{base}: not a directory']
    for p in sorted(list(base.glob('*.yaml')) + list(base.glob('*.yml'))):
        try:
            data = _load_yaml(p)
            if not isinstance(data, dict):
                errors.append(f'{p.name}: must be a mapping')
                continue
            for key, spec in (data.get('settings') or {}).items():
                _validate_setting_def(key, spec, p.name)
            for key, spec in (data.get('flags') or {}).items():
                _validate_flag_def(key, spec, p.name)
            unknown = set(data.keys()) - {'version', 'settings', 'flags', 'name', 'description', 'pack'}
            for k in sorted(unknown):
                errors.append(f'{p.name}: unknown top-level key {k!r}')
        except Exception as exc:
            errors.append(f'{p.name}: {exc}')
    return errors


def validate_registry():
    return validate_registry_dir(REGISTRY_DIR)
