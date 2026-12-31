"""Typed settings and feature-flag registry/service (QF P1.29).

Settings/flags are declared in YAML (qf/settings/*.yaml). Runtime provides:
- typed validation/defaults/coercion
- precedence: env > page > user > tenant > system(default/legacy)
- secret encryption at rest + masking in reads
- deterministic feature-flag rollout (stable hash), schedule, kill switch
- audit of changes

Legacy SystemSetting keys remain readable/writable for compatibility.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import current_app, has_app_context

from hms.extensions import db
from hms.services.qf_models import get_model

try:
    from cryptography.fernet import Fernet, InvalidToken
except Exception:  # pragma: no cover - dependency declared in requirements
    Fernet = None
    InvalidToken = Exception

SETTINGS_DIRNAME = 'settings'
MASK = '********'
ENV_PREFIX = 'QF_SETTING__'
SCOPE_ORDER = {'system': 0, 'tenant': 1, 'user': 2, 'page': 3}
FLAG_SCOPE_ORDER = {'system': 0, 'tenant': 1, 'user': 2}


class SettingError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Any) -> datetime | None:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _db_dir() -> Path:
    if has_app_context():
        configured = current_app.config.get('QF_DB_DIR')
        if configured:
            return Path(configured)
    return Path(__file__).resolve().parents[2] / 'qf' / 'db'


def _settings_dir() -> Path:
    # qf/settings (sibling of qf/db) is the primary registry location.
    return _db_dir().parent / SETTINGS_DIRNAME


def _load_yaml(path: Path) -> dict:
    try:
        import yaml
    except Exception:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def load_registry() -> dict[str, dict]:
    """Load settings/flags definitions from qf/settings/*.yaml."""
    reg = {'settings': {}, 'feature_flags': {}}
    root = _settings_dir()
    if not root.exists():
        return reg
    for path in sorted(root.glob('*.yaml')):
        data = _load_yaml(path)
        for section in ('settings', 'feature_flags'):
            items = data.get(section) or {}
            if isinstance(items, dict):
                for key, meta in items.items():
                    if isinstance(meta, dict):
                        merged = dict(meta)
                        merged.setdefault('key', key)
                        merged.setdefault('_source', path.name)
                        reg[section][str(key)] = merged
    return reg


def _registry() -> dict[str, dict]:
    if has_app_context():
        cached = current_app.extensions.get('qf_typed_settings')
        if cached is None:
            cached = load_registry()
            current_app.extensions['qf_typed_settings'] = cached
        return cached
    return load_registry()


def setting_def(key: str) -> dict | None:
    return (_registry().get('settings') or {}).get(key)


def flag_def(key: str) -> dict | None:
    return (_registry().get('feature_flags') or {}).get(key)


def list_setting_defs() -> list[dict]:
    items = []
    for key, meta in (_registry().get('settings') or {}).items():
        row = dict(meta)
        row['key'] = key
        items.append(row)
    return sorted(items, key=lambda r: (str(r.get('group') or ''), str(r.get('key') or '')))


def list_flag_defs() -> list[dict]:
    items = []
    for key, meta in (_registry().get('feature_flags') or {}).items():
        row = dict(meta)
        row['key'] = key
        items.append(row)
    return sorted(items, key=lambda r: str(r.get('key') or ''))


# --------------------------- permissions / scope ---------------------------

def _actor_role_name(actor: Any) -> str | None:
    if actor is None:
        return None
    role = getattr(actor, 'role', None)
    if isinstance(role, str):
        return role
    name = getattr(role, 'name', None)
    return str(name) if name else None


def _actor_permissions(actor: Any) -> set[str]:
    role = getattr(actor, 'role', None)
    perms = getattr(role, 'permissions', None)
    if isinstance(perms, dict):
        return {str(k) for k, v in perms.items() if v}
    if isinstance(perms, (list, tuple, set)):
        return {str(k) for k in perms}
    return set()


def _can(actor: Any, permission: str | None, action: str = 'read') -> bool:
    if not permission:
        return True
    role = _actor_role_name(actor)
    if role == 'Admin':
        return True
    perms = _actor_permissions(actor)
    if permission in perms:
        return True
    # common admin-style system permission implies access
    if 'manage_system' in perms and permission == 'manage_system':
        return True
    return False


def _require_permission(actor: Any, permission: str | None, action: str = 'read') -> None:
    # Internal calls (no actor context) are allowed; UI/command calls must pass actor.
    if actor is None:
        return
    if _can(actor, permission, action):
        return
    raise SettingError(f'Permission denied for {action}.')


def _allowed_scope(meta: dict, scope: str) -> bool:
    declared = str(meta.get('scope') or 'system').lower()
    if declared == 'system':
        return scope == 'system'
    if declared == 'tenant':
        return scope in ('system', 'tenant')
    if declared == 'user':
        return scope in ('system', 'tenant', 'user', 'page')
    if declared == 'page':
        return scope in ('system', 'tenant', 'user', 'page')
    return scope == 'system'


def _normalize_scope(scope: str | None, *, for_flag: bool = False) -> str:
    value = str(scope or 'system').lower().strip()
    allowed = FLAG_SCOPE_ORDER if for_flag else SCOPE_ORDER
    if value not in allowed:
        kind = 'flag' if for_flag else 'setting'
        raise SettingError(f'Unknown {kind} scope {value!r}.')
    return value


# --------------------------- coercion / validation ---------------------------

def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on'):
        return True
    if text in ('0', 'false', 'no', 'off', ''):
        return False
    raise SettingError(f'Invalid boolean value: {value!r}')


def coerce_setting_value(meta: dict, value: Any) -> Any:
    stype = str(meta.get('type') or 'string').lower()
    key = meta.get('key') or '<setting>'
    if value is None:
        return None
    if stype == 'bool':
        return _coerce_bool(value)
    if stype == 'int':
        try:
            num = int(str(value).strip())
        except Exception as exc:
            raise SettingError(f'Setting {key!r} must be an integer.') from exc
        v = meta.get('validation') or {}
        if 'min' in v and num < int(v['min']):
            raise SettingError(f'Setting {key!r} must be >= {int(v["min"])}.')
        if 'max' in v and num > int(v['max']):
            raise SettingError(f'Setting {key!r} must be <= {int(v["max"])}.')
        return num
    if stype == 'float':
        try:
            num = float(str(value).strip())
        except Exception as exc:
            raise SettingError(f'Setting {key!r} must be a number.') from exc
        v = meta.get('validation') or {}
        if 'min' in v and num < float(v['min']):
            raise SettingError(f'Setting {key!r} must be >= {v["min"]}.')
        if 'max' in v and num > float(v['max']):
            raise SettingError(f'Setting {key!r} must be <= {v["max"]}.')
        return num
    if stype == 'enum':
        options = meta.get('options') or []
        allowed = set()
        for opt in options:
            if isinstance(opt, dict):
                allowed.add(str(opt.get('value', opt.get('key', ''))))
            else:
                allowed.add(str(opt))
        text = str(value)
        if allowed and text not in allowed:
            raise SettingError(
                f'Setting {key!r} must be one of: {", ".join(sorted(allowed))}.')
        return text
    if stype == 'json':
        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(str(value))
        except Exception as exc:
            raise SettingError(f'Setting {key!r} must be valid JSON.') from exc
    if stype == 'secret':
        return str(value)
    # string/default
    text = str(value)
    v = meta.get('validation') or {}
    if 'pattern' in v:
        import re
        if not re.fullmatch(str(v['pattern']), text):
            raise SettingError(f'Setting {key!r} has invalid format.')
    if 'min_length' in v and len(text) < int(v['min_length']):
        raise SettingError(f'Setting {key!r} is too short.')
    if 'max_length' in v and len(text) > int(v['max_length']):
        raise SettingError(f'Setting {key!r} is too long.')
    return text


def _serialize_value(meta: dict, value: Any) -> str:
    stype = str(meta.get('type') or 'string').lower()
    if stype == 'json':
        return json.dumps(value)
    if stype == 'bool':
        return 'true' if bool(value) else 'false'
    return str(value)


def _deserialize_value(meta: dict, raw: Any) -> Any:
    if raw is None:
        return None
    return coerce_setting_value(meta, raw)


def _default_for(meta: dict) -> Any:
    if 'default' in meta:
        return coerce_setting_value(meta, meta.get('default'))
    return None

# --------------------------- secrets ---------------------------

def _fernet() -> Any:
    if Fernet is None:
        return None
    secret = os.environ.get('QF_SETTINGS_SECRET') or ''
    if not secret and has_app_context():
        secret = str(current_app.config.get('SECRET_KEY') or '')
    if not secret:
        secret = 'qf-dev-settings-secret'
    # derive a stable 32-byte urlsafe key
    digest = hashlib.sha256(secret.encode('utf-8')).digest()
    key = base64.urlsafe_b64encode(digest)
    try:
        return Fernet(key)
    except Exception:
        return None


def _encrypt(raw: str) -> str:
    f = _fernet()
    if f is None:
        # fallback: reversible base64 marker (still not plaintext in DB)
        return 'enc:b64:' + base64.urlsafe_b64encode(raw.encode('utf-8')).decode('ascii')
    return 'enc:v1:' + f.encrypt(raw.encode('utf-8')).decode('ascii')


def _decrypt(stored: str) -> str:
    if stored is None:
        return ''
    text = str(stored)
    if text.startswith('enc:v1:'):
        payload = text[len('enc:v1:'):]
        f = _fernet()
        if f is None:
            return ''
        try:
            return f.decrypt(payload.encode('utf-8')).decode('utf-8')
        except InvalidToken:
            # Key rotated / legacy; treat as unavailable rather than leaking.
            return ''
        except Exception:
            return ''
    if text.startswith('enc:b64:'):
        payload = text[len('enc:b64:'):]
        try:
            return base64.urlsafe_b64decode(payload.encode('utf-8')).decode('utf-8')
        except Exception:
            return ''
    # legacy plaintext secret (accepted per FSO)
    return text


def _is_secret(meta: dict) -> bool:
    return str(meta.get('type') or '').lower() == 'secret'


def _mask(value: Any) -> str:
    if value in (None, ''):
        return ''
    return MASK


# --------------------------- storage ---------------------------

def _setting_model():
    return get_model('SystemSetting')


def _override_model():
    # table is setting_overrides -> generated class SettingOverrides
    model = get_model('SettingOverrides')
    if model is None:
        model = get_model('SettingOverride')  # compat with any explicit naming
    return model


def _flag_override_model():
    model = get_model('FeatureFlagOverrides')
    if model is None:
        model = get_model('FeatureFlagOverride')
    return model


def _env_override(key: str) -> str | None:
    name = ENV_PREFIX + str(key).upper()
    if name in os.environ:
        return os.environ[name]
    # also support plain QF_SETTING_<KEY>
    alt = 'QF_SETTING_' + str(key).upper()
    if alt in os.environ:
        return os.environ[alt]
    return None


def _legacy_get_raw(key: str) -> str | None:
    SystemSetting = _setting_model()
    if SystemSetting is None:
        return None
    row = SystemSetting.query.filter_by(key=key).first()
    if row is None or row.value in (None, ''):
        return None
    return str(row.value)


def _legacy_set_raw(key: str, value: str, actor_id: int | None = None) -> None:
    SystemSetting = _setting_model()
    if SystemSetting is None:
        raise SettingError('SystemSetting model is unavailable. Run migrations.')
    row = SystemSetting.query.filter_by(key=key).first()
    if row is None:
        row = SystemSetting(key=key)
        db.session.add(row)
    row.value = value
    row.updated_by = actor_id


def _override_lookup(model: Any, *, key: str, scope: str,
                     tenant_id: int | None, user_id: int | None,
                     page_key: str | None) -> Any:
    q = model.query.filter_by(key=key, scope=scope)
    if hasattr(model, 'tenant_id'):
        q = q.filter_by(tenant_id=tenant_id)
    if hasattr(model, 'user_id'):
        q = q.filter_by(user_id=user_id)
    if hasattr(model, 'page_key'):
        q = q.filter_by(page_key=page_key)
    return q.first()


def _upsert_override(model: Any, *, key: str, scope: str,
                     tenant_id: int | None, user_id: int | None,
                     page_key: str | None, actor_id: int | None) -> Any:
    row = _override_lookup(model, key=key, scope=scope,
                           tenant_id=tenant_id, user_id=user_id,
                           page_key=page_key)
    if row is None:
        row = model(key=key, scope=scope)
        if hasattr(row, 'tenant_id'):
            row.tenant_id = tenant_id
        if hasattr(row, 'user_id'):
            row.user_id = user_id
        if hasattr(row, 'page_key'):
            row.page_key = page_key
        db.session.add(row)
    if hasattr(row, 'updated_by'):
        row.updated_by = actor_id
    return row

# --------------------------- setting resolution ---------------------------

def _context_ids(context: dict | None = None, **kwargs: Any) -> dict[str, Any]:
    context = context or {}
    actor = context.get('actor')
    tenant_id = kwargs.get('tenant_id', context.get('tenant_id'))
    user_id = kwargs.get('user_id', context.get('user_id'))
    page_key = kwargs.get('page_key', context.get('page_key'))
    if user_id is None and actor is not None:
        user_id = getattr(actor, 'id', None)
    if tenant_id is None:
        tenant = context.get('tenant')
        if tenant is not None:
            tenant_id = getattr(tenant, 'id', None)
        elif actor is not None:
            tenant_id = getattr(actor, 'tenant_id', None)
    return {'tenant_id': tenant_id, 'user_id': user_id, 'page_key': page_key,
            'actor': actor}


def _raw_override_for(meta: dict, scope: str, ids: dict[str, Any]) -> tuple[str | None, str | None]:
    model = _override_model()
    if model is None:
        return None, None
    key = meta['key']
    tenant_id = ids.get('tenant_id')
    user_id = ids.get('user_id')
    page_key = ids.get('page_key')
    # scope-specific identity matching
    if scope == 'page':
        if not page_key:
            return None, None
        row = _override_lookup(model, key=key, scope='page',
                               tenant_id=tenant_id, user_id=user_id,
                               page_key=page_key)
    elif scope == 'user':
        if not user_id:
            return None, None
        row = _override_lookup(model, key=key, scope='user',
                               tenant_id=tenant_id, user_id=user_id,
                               page_key=None)
    elif scope == 'tenant':
        if tenant_id is None:
            return None, None
        row = _override_lookup(model, key=key, scope='tenant',
                               tenant_id=tenant_id, user_id=None,
                               page_key=None)
    elif scope == 'system':
        row = _override_lookup(model, key=key, scope='system',
                               tenant_id=None, user_id=None, page_key=None)
    else:
        return None, None
    if row is None:
        return None, None
    raw = row.value
    if raw is None:
        return None, None
    if getattr(row, 'is_encrypted', False) or _is_secret(meta):
        raw = _decrypt(str(raw))
    return str(raw), scope


def resolve_setting(key: str, default: Any = None, *, context: dict | None = None,
                    tenant_id: int | None = None, user_id: int | None = None,
                    page_key: str | None = None, actor: Any = None,
                    mask_secrets: bool = False) -> dict[str, Any]:
    """Resolve a setting with precedence env > page > user > tenant > system/legacy/default."""
    meta = dict(setting_def(key) or {})
    meta.setdefault('key', key)
    meta.setdefault('type', 'string')
    meta.setdefault('scope', 'system')
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id,
                       page_key=page_key)
    if actor is None:
        actor = ids.get('actor')
    permission = meta.get('permission')
    # read permission: if caller supplied actor, enforce; otherwise allow (internal)
    if actor is not None and permission:
        _require_permission(actor, permission, 'read')

    env = _env_override(key)
    source = 'default'
    raw: Any = None
    if env is not None:
        source = 'env'
        raw = env
    else:
        # precedence: page > user > tenant > system override
        for scope in ('page', 'user', 'tenant', 'system'):
            if not _allowed_scope(meta, scope) and scope != 'system':
                # still allow reading higher scope if definition allows it
                pass
            candidate, found_scope = _raw_override_for(meta, scope, ids)
            if candidate is not None:
                raw = candidate
                source = found_scope or scope
                break
        if raw is None:
            legacy = _legacy_get_raw(key)
            if legacy is not None:
                raw = _decrypt(legacy) if _is_secret(meta) else legacy
                source = 'legacy'
            elif 'default' in meta:
                raw = meta.get('default')
                source = 'registry_default'
            else:
                raw = default
                source = 'default'

    # coerce/validate
    try:
        value = _deserialize_value(meta, raw) if raw is not None else raw
    except SettingError:
        # fall back to default/legacy-safe behavior for bad stored legacy value
        if 'default' in meta:
            value = _default_for(meta)
            source = source + '+default_fallback'
        else:
            value = raw

    is_secret = _is_secret(meta)
    display_value = _mask(value) if (is_secret and mask_secrets) else value
    return {
        'key': key,
        'value': display_value,
        'raw_value': value,
        'source': source,
        'scope': meta.get('scope', 'system'),
        'type': meta.get('type', 'string'),
        'group': meta.get('group'),
        'label': meta.get('label') or key,
        'description': meta.get('description'),
        'secret': is_secret,
        'permission': permission,
        'default': meta.get('default'),
        'options': meta.get('options'),
    }


def get_setting(key: str, default: Any = None, **kwargs: Any) -> Any:
    """Compat-friendly value getter."""
    resolved = resolve_setting(key, default, mask_secrets=False, **kwargs)
    return resolved.get('raw_value')


def setting_compat(key: str, default: Any = None) -> Any:
    """Legacy compat for qf_settings.setting() callers (no actor context)."""
    try:
        return get_setting(key, default)
    except Exception:
        # never break legacy callers
        return _legacy_get_raw(key) if _legacy_get_raw(key) is not None else default

def set_setting(key: str, value: Any, *, scope: str = 'system',
                context: dict | None = None, tenant_id: int | None = None,
                user_id: int | None = None, page_key: str | None = None,
                actor: Any = None) -> dict[str, Any]:
    meta = dict(setting_def(key) or {})
    meta.setdefault('key', key)
    meta.setdefault('type', 'string')
    meta.setdefault('scope', 'system')
    scope = _normalize_scope(scope, for_flag=False)
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id,
                       page_key=page_key)
    if actor is None:
        actor = ids.get('actor')
    actor_id = getattr(actor, 'id', None)
    _require_permission(actor, meta.get('permission'), 'write')

    if not _allowed_scope(meta, scope):
        declared = str(meta.get('scope') or 'system')
        raise SettingError(
            f"Setting {key!r} is {declared}-scoped and does not allow {scope} overrides.")

    # env override is read-only by definition (documented)
    if _env_override(key) is not None and scope == 'system':
        # allow writing DB value but env still wins at read time; not an error.
        pass

    coerced = coerce_setting_value(meta, value)
    stored = _serialize_value(meta, coerced)
    is_secret = _is_secret(meta)
    if is_secret:
        stored_db = _encrypt(stored)
    else:
        stored_db = stored

    if scope == 'system':
        # Write canonical system value to SystemSetting for compat.
        legacy_stored = stored_db if is_secret else stored
        _legacy_set_raw(key, legacy_stored, actor_id=actor_id)
        # also clear/update a system override row for consistency
        model = _override_model()
        if model is not None:
            row = _upsert_override(model, key=key, scope='system',
                                   tenant_id=None, user_id=None, page_key=None,
                                   actor_id=actor_id)
            row.value = stored_db
            if hasattr(row, 'is_encrypted'):
                row.is_encrypted = bool(is_secret)
    else:
        model = _override_model()
        if model is None:
            raise SettingError('SettingOverrides model is unavailable. Run migrations.')
        # validate required context IDs
        if scope == 'tenant' and ids.get('tenant_id') is None:
            raise SettingError('tenant_id is required for tenant scope.')
        if scope == 'user' and ids.get('user_id') is None:
            raise SettingError('user_id is required for user scope.')
        if scope == 'page' and not ids.get('page_key'):
            raise SettingError('page_key is required for page scope.')
        row = _upsert_override(
            model, key=key, scope=scope,
            tenant_id=ids.get('tenant_id') if scope in ('tenant', 'user', 'page') else None,
            user_id=ids.get('user_id') if scope in ('user', 'page') else None,
            page_key=ids.get('page_key') if scope == 'page' else None,
            actor_id=actor_id)
        row.value = stored_db
        if hasattr(row, 'is_encrypted'):
            row.is_encrypted = bool(is_secret)

    db.session.flush()
    _audit_setting_change(key=key, scope=scope, value=coerced, meta=meta,
                          actor_id=actor_id, ids=ids)
    resolved = resolve_setting(key, context=context, tenant_id=ids.get('tenant_id'),
                               user_id=ids.get('user_id'), page_key=ids.get('page_key'),
                               mask_secrets=True)
    return {'ok': True, 'key': key, 'scope': scope, 'source': resolved.get('source'),
            'value': resolved.get('value'), 'masked': is_secret}


def _audit_setting_change(*, key: str, scope: str, value: Any, meta: dict,
                          actor_id: int | None, ids: dict[str, Any]) -> None:
    try:
        from hms.utils import log_audit_event
    except Exception:
        return
    payload = {
        'key': key,
        'scope': scope,
        'type': meta.get('type', 'string'),
        'tenant_id': ids.get('tenant_id'),
        'user_id': ids.get('user_id'),
        'page_key': ids.get('page_key'),
        'value': MASK if _is_secret(meta) else value,
    }
    try:
        log_audit_event('system_settings', 0, 'UPDATE', new_values=payload,
                        user_id=actor_id)
    except Exception:
        return


def list_settings(*, context: dict | None = None, actor: Any = None,
                  tenant_id: int | None = None, user_id: int | None = None,
                  page_key: str | None = None, include_legacy: bool = True) -> list[dict]:
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id, page_key=page_key)
    if actor is None:
        actor = ids.get('actor')
    rows = []
    seen = set()
    for meta in list_setting_defs():
        key = meta['key']
        seen.add(key)
        try:
            resolved = resolve_setting(key, context=context, actor=actor,
                                       tenant_id=ids.get('tenant_id'),
                                       user_id=ids.get('user_id'),
                                       page_key=ids.get('page_key'),
                                       mask_secrets=True)
        except SettingError:
            # skip unreadable
            continue
        rows.append(resolved)
    if include_legacy:
        SystemSetting = _setting_model()
        if SystemSetting is not None:
            for row in SystemSetting.query.order_by(SystemSetting.key.asc()).all():
                if row.key in seen:
                    continue
                raw = row.value
                rows.append({
                    'key': row.key,
                    'value': raw,
                    'raw_value': raw,
                    'source': 'legacy',
                    'scope': 'system',
                    'type': 'string',
                    'group': 'legacy',
                    'label': row.key,
                    'description': 'Legacy untyped setting (SystemSetting).',
                    'secret': False,
                    'permission': 'manage_system',
                    'default': None,
                    'options': None,
                })
    return rows

# --------------------------- feature flags ---------------------------

def _flag_subject(key: str, *, tenant_id: int | None, user_id: int | None) -> str:
    # deterministic subject: prefer tenant, then user, else global
    if tenant_id is not None:
        return f'tenant:{tenant_id}'
    if user_id is not None:
        return f'user:{user_id}'
    return 'global'


def _rollout_allows(key: str, percentage: int, *, tenant_id: int | None, user_id: int | None) -> bool:
    pct = max(0, min(100, int(percentage)))
    if pct >= 100:
        return True
    if pct <= 0:
        return False
    subject = _flag_subject(key, tenant_id=tenant_id, user_id=user_id)
    digest = hashlib.sha256(f'{key}:{subject}'.encode('utf-8')).hexdigest()
    bucket = int(digest[:8], 16) % 100
    return bucket < pct


def _flag_schedule_active(meta: dict, *, now: datetime | None = None) -> bool:
    now = now or _now()
    start = _as_utc(meta.get('start_at'))
    end = _as_utc(meta.get('end_at'))
    if start and now < start:
        return False
    if end and now > end:
        return False
    return True


def _flag_override_row(key: str, *, scope: str, tenant_id: int | None, user_id: int | None):
    model = _flag_override_model()
    if model is None:
        return None
    return _override_lookup(model, key=key, scope=scope,
                            tenant_id=tenant_id, user_id=user_id, page_key=None)


def resolve_flag(key: str, *, context: dict | None = None,
                 tenant_id: int | None = None, user_id: int | None = None,
                 actor: Any = None, now: datetime | None = None) -> dict[str, Any]:
    meta = dict(flag_def(key) or {})
    meta.setdefault('key', key)
    meta.setdefault('default', False)
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id)
    if actor is None:
        actor = ids.get('actor')
    _require_permission(actor, meta.get('permission'), 'read')
    now = now or _now()

    # base/default
    enabled = bool(meta.get('default', False))
    source = 'registry'
    rollout = 100 if enabled else 0
    kill_switch = bool(meta.get('kill_switch', False))
    schedule = {'start_at': meta.get('start_at'), 'end_at': meta.get('end_at')}

    # apply overrides in precedence tenant > user? issue says "tenant/user rollout percentage".
    # We check user-specific first, then tenant, then system/global (if any).
    chosen = None
    model = _flag_override_model()
    if model is not None:
        # user override
        if ids.get('user_id') is not None:
            row = _flag_override_row(key, scope='user',
                                     tenant_id=ids.get('tenant_id'),
                                     user_id=ids.get('user_id'))
            if row is not None:
                chosen = ('user', row)
        # tenant override
        if chosen is None and ids.get('tenant_id') is not None:
            row = _flag_override_row(key, scope='tenant',
                                     tenant_id=ids.get('tenant_id'),
                                     user_id=None)
            if row is not None:
                chosen = ('tenant', row)
        # system override
        if chosen is None:
            row = _flag_override_row(key, scope='system',
                                     tenant_id=None, user_id=None)
            if row is not None:
                chosen = ('system', row)

    if chosen is not None:
        source, row = chosen
        enabled = bool(getattr(row, 'enabled', False))
        rollout = int(getattr(row, 'rollout_percentage', 100) or 0)
        kill_switch = bool(getattr(row, 'kill_switch', False))
        schedule = {'start_at': getattr(row, 'start_at', None),
                    'end_at': getattr(row, 'end_at', None)}
        # schedule on override
        if not _flag_schedule_active(schedule, now=now):
            active = False
            reason = 'schedule_inactive'
            return _flag_result(key, meta, enabled=False, source=source, rollout=rollout,
                                kill_switch=kill_switch, schedule=schedule, reason=reason)
    else:
        # registry-level schedule
        if not _flag_schedule_active(schedule, now=now):
            return _flag_result(key, meta, enabled=False, source=source, rollout=rollout,
                                kill_switch=kill_switch, schedule=schedule, reason='schedule_inactive')

    if kill_switch:
        return _flag_result(key, meta, enabled=False, source=source, rollout=rollout,
                            kill_switch=True, schedule=schedule, reason='kill_switch')

    if not enabled:
        return _flag_result(key, meta, enabled=False, source=source, rollout=rollout,
                            kill_switch=False, schedule=schedule, reason='disabled')

    # deterministic rollout
    allowed = _rollout_allows(key, rollout, tenant_id=ids.get('tenant_id'),
                              user_id=ids.get('user_id'))
    return _flag_result(key, meta, enabled=bool(allowed), source=source, rollout=rollout,
                        kill_switch=False, schedule=schedule,
                        reason='rollout' if allowed else 'rollout_excluded')


def _flag_result(key: str, meta: dict, *, enabled: bool, source: str, rollout: int,
                 kill_switch: bool, schedule: dict, reason: str) -> dict[str, Any]:
    return {
        'key': key,
        'enabled': bool(enabled),
        'default': bool(meta.get('default', False)),
        'source': source,
        'rollout_percentage': int(rollout),
        'kill_switch': bool(kill_switch),
        'start_at': schedule.get('start_at'),
        'end_at': schedule.get('end_at'),
        'reason': reason,
        'description': meta.get('description'),
        'owner': meta.get('owner'),
        'permission': meta.get('permission'),
    }


def is_flag_enabled(key: str, **kwargs: Any) -> bool:
    return bool(resolve_flag(key, **kwargs).get('enabled'))


def set_flag_override(key: str, *, scope: str = 'tenant', enabled: bool = True,
                      rollout_percentage: int = 100, kill_switch: bool = False,
                      start_at: Any = None, end_at: Any = None,
                      context: dict | None = None, tenant_id: int | None = None,
                      user_id: int | None = None, actor: Any = None) -> dict[str, Any]:
    meta = dict(flag_def(key) or {})
    meta.setdefault('key', key)
    meta.setdefault('default', False)
    scope = _normalize_scope(scope, for_flag=True)
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id)
    if actor is None:
        actor = ids.get('actor')
    actor_id = getattr(actor, 'id', None)
    _require_permission(actor, meta.get('permission'), 'write')

    model = _flag_override_model()
    if model is None:
        raise SettingError('FeatureFlagOverrides model is unavailable. Run migrations.')
    if scope == 'tenant' and ids.get('tenant_id') is None:
        raise SettingError('tenant_id is required for tenant scope.')
    if scope == 'user' and ids.get('user_id') is None:
        raise SettingError('user_id is required for user scope.')

    row = _upsert_override(
        model, key=key, scope=scope,
        tenant_id=ids.get('tenant_id') if scope in ('tenant', 'user') else None,
        user_id=ids.get('user_id') if scope == 'user' else None,
        page_key=None, actor_id=actor_id)
    row.enabled = bool(enabled)
    row.rollout_percentage = max(0, min(100, int(rollout_percentage)))
    row.kill_switch = bool(kill_switch)
    row.start_at = _as_utc(start_at)
    row.end_at = _as_utc(end_at)
    db.session.flush()
    _audit_flag_change(key=key, scope=scope, row=row, actor_id=actor_id, ids=ids, action='UPSERT')
    return resolve_flag(key, context=context, tenant_id=ids.get('tenant_id'),
                        user_id=ids.get('user_id'), actor=actor)


def clear_flag_override(key: str, *, scope: str = 'tenant',
                        context: dict | None = None, tenant_id: int | None = None,
                        user_id: int | None = None, actor: Any = None) -> dict[str, Any]:
    meta = dict(flag_def(key) or {})
    meta.setdefault('key', key)
    scope = _normalize_scope(scope, for_flag=True)
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id)
    if actor is None:
        actor = ids.get('actor')
    actor_id = getattr(actor, 'id', None)
    _require_permission(actor, meta.get('permission'), 'write')
    model = _flag_override_model()
    if model is None:
        raise SettingError('FeatureFlagOverrides model is unavailable. Run migrations.')
    row = _flag_override_row(key, scope=scope,
                             tenant_id=ids.get('tenant_id') if scope in ('tenant', 'user') else None,
                             user_id=ids.get('user_id') if scope == 'user' else None)
    if row is not None:
        db.session.delete(row)
        db.session.flush()
    _audit_flag_change(key=key, scope=scope, row=None, actor_id=actor_id, ids=ids, action='CLEAR')
    return resolve_flag(key, context=context, tenant_id=ids.get('tenant_id'),
                        user_id=ids.get('user_id'), actor=actor)


def _audit_flag_change(*, key: str, scope: str, row: Any, actor_id: int | None,
                       ids: dict[str, Any], action: str) -> None:
    try:
        from hms.utils import log_audit_event
    except Exception:
        return
    payload = {
        'key': key, 'scope': scope, 'action': action,
        'tenant_id': ids.get('tenant_id'), 'user_id': ids.get('user_id'),
    }
    if row is not None:
        payload.update({
            'enabled': bool(getattr(row, 'enabled', False)),
            'rollout_percentage': int(getattr(row, 'rollout_percentage', 100) or 0),
            'kill_switch': bool(getattr(row, 'kill_switch', False)),
            'start_at': str(getattr(row, 'start_at', None) or ''),
            'end_at': str(getattr(row, 'end_at', None) or ''),
        })
    try:
        log_audit_event('feature_flag_overrides', 0, action, new_values=payload,
                        user_id=actor_id)
    except Exception:
        return


def list_flags(*, context: dict | None = None, actor: Any = None,
               tenant_id: int | None = None, user_id: int | None = None) -> list[dict]:
    ids = _context_ids(context, tenant_id=tenant_id, user_id=user_id)
    if actor is None:
        actor = ids.get('actor')
    rows = []
    for meta in list_flag_defs():
        try:
            rows.append(resolve_flag(meta['key'], context=context, actor=actor,
                                     tenant_id=ids.get('tenant_id'),
                                     user_id=ids.get('user_id')))
        except SettingError:
            continue
    return rows

# --------------------------- QF service adapters ---------------------------

def qf_settings_registry(context: dict, params: dict | None = None):
    params = params or {}
    actor = (context or {}).get('actor')
    tenant_id = params.get('tenant_id') or (context or {}).get('tenant_id')
    user_id = params.get('user_id') or (context or {}).get('user_id')
    page_key = params.get('page_key')
    return {'items': list_settings(context=context, actor=actor,
                                   tenant_id=tenant_id, user_id=user_id,
                                   page_key=page_key, include_legacy=True)}


def qf_flags_list(context: dict, params: dict | None = None):
    params = params or {}
    actor = (context or {}).get('actor')
    tenant_id = params.get('tenant_id') or (context or {}).get('tenant_id')
    user_id = params.get('user_id') or (context or {}).get('user_id')
    return {'items': list_flags(context=context, actor=actor,
                                tenant_id=tenant_id, user_id=user_id)}


def qf_settings_detail(context: dict, params: dict | None = None):
    params = params or {}
    actor = (context or {}).get('actor')
    key = params.get('key') or params.get('setting_key')
    if not key:
        return {'items': list_settings(context=context, actor=actor)}
    return resolve_setting(str(key), context=context, actor=actor,
                           tenant_id=params.get('tenant_id'),
                           user_id=params.get('user_id'),
                           page_key=params.get('page_key'),
                           mask_secrets=True)


def qf_setting_set(context: dict, data: dict | None = None):
    data = data or {}
    actor = (context or {}).get('actor')
    key = data.get('key') or data.get('setting_key')
    if not key:
        raise SettingError('Setting key is required.')
    scope = data.get('scope') or 'system'
    value = data.get('value')
    if value is None:
        value = data.get('setting_value')
    return set_setting(str(key), value, scope=str(scope), context=context,
                       tenant_id=data.get('tenant_id') or (context or {}).get('tenant_id'),
                       user_id=data.get('user_id') or (context or {}).get('user_id'),
                       page_key=data.get('page_key'),
                       actor=actor)


def qf_flag_set(context: dict, data: dict | None = None):
    data = data or {}
    actor = (context or {}).get('actor')
    key = data.get('key') or data.get('flag_key')
    if not key:
        raise SettingError('Flag key is required.')
    return set_flag_override(
        str(key),
        scope=str(data.get('scope') or 'tenant'),
        enabled=_coerce_bool(data.get('enabled', True)),
        rollout_percentage=int(data.get('rollout_percentage') or 100),
        kill_switch=_coerce_bool(data.get('kill_switch', False)),
        start_at=data.get('start_at') or None,
        end_at=data.get('end_at') or None,
        context=context,
        tenant_id=data.get('tenant_id') or (context or {}).get('tenant_id'),
        user_id=data.get('user_id') or (context or {}).get('user_id'),
        actor=actor,
    )


def qf_flag_clear(context: dict, data: dict | None = None):
    data = data or {}
    actor = (context or {}).get('actor')
    key = data.get('key') or data.get('flag_key')
    if not key:
        raise SettingError('Flag key is required.')
    return clear_flag_override(
        str(key),
        scope=str(data.get('scope') or 'tenant'),
        context=context,
        tenant_id=data.get('tenant_id') or (context or {}).get('tenant_id'),
        user_id=data.get('user_id') or (context or {}).get('user_id'),
        actor=actor,
    )


def register_services() -> None:
    """Register query/command services in QF registries (idempotent)."""
    try:
        from hms.services.qf_queries import PYTHON_QUERIES
        PYTHON_QUERIES.setdefault('settings.registry', qf_settings_registry)
        PYTHON_QUERIES.setdefault('settings.flags', qf_flags_list)
        PYTHON_QUERIES.setdefault('settings.detail', qf_settings_detail)
    except Exception:
        pass
    try:
        from hms.capabilities.registry import PYTHON_COMMANDS
        PYTHON_COMMANDS.setdefault('settings.set', qf_setting_set)
        PYTHON_COMMANDS.setdefault('flags.set', qf_flag_set)
        PYTHON_COMMANDS.setdefault('flags.clear', qf_flag_clear)
    except Exception:
        pass


# attempt registration at import time (safe if registries exist)
try:
    register_services()
except Exception:
    pass

# --------------------------- validation ---------------------------

def validate_registry() -> list[str]:
    errors: list[str] = []
    reg = load_registry()
    seen = set()
    for key, meta in (reg.get('settings') or {}).items():
        if key in seen:
            errors.append(f'duplicate setting key: {key}')
        seen.add(key)
        stype = str(meta.get('type') or 'string').lower()
        if stype not in ('bool', 'int', 'float', 'string', 'secret', 'json', 'enum'):
            errors.append(f'{key}: unknown setting type {stype!r}')
        scope = str(meta.get('scope') or 'system').lower()
        if scope not in SCOPE_ORDER:
            errors.append(f'{key}: unknown scope {scope!r}')
        if stype == 'enum' and not meta.get('options'):
            errors.append(f'{key}: enum setting requires options')
        default = meta.get('default', None)
        if default is not None:
            try:
                coerce_setting_value({**meta, 'key': key}, default)
            except Exception as exc:
                errors.append(f'{key}: invalid default: {exc}')
    for key, meta in (reg.get('feature_flags') or {}).items():
        if key in seen:
            # same key allowed across setting/flag? better flag as duplicate warning only
            pass
        scope = str(meta.get('scope') or 'tenant').lower()
        if scope not in FLAG_SCOPE_ORDER:
            errors.append(f'flag {key}: unknown scope {scope!r}')
        pct = meta.get('rollout_percentage', 100)
        try:
            pcti = int(pct)
            if pcti < 0 or pcti > 100:
                errors.append(f'flag {key}: rollout_percentage must be 0-100')
        except Exception:
            if pct is not None:
                errors.append(f'flag {key}: rollout_percentage must be integer')
    return errors
