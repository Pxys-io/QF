"""Typed settings and feature-flag registry.

Settings and flags are declared in YAML (``qf/settings/*.yaml``) and resolved
with precedence: env override > user > tenant > system > schema default.

System-scope values remain stored in ``system_settings`` for backward
compatibility. Tenant/user overrides are stored in ``setting_overrides``.
Secrets are encrypted at rest (Fernet derived from SECRET_KEY) and masked in
read APIs.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from copy import deepcopy
from datetime import datetime
from functools import lru_cache

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

ENV_PREFIX = 'QF_SETTING_'
_SECRET_PREFIX = 'enc:v1:'
_MISSING = object()


class SettingError(ValueError):
    """Invalid setting/flag value or definition."""


# ---------------------------------------------------------------------------
# Registry loading
# ---------------------------------------------------------------------------

def _qf_settings_dirs():
    from hms.services.qf_app import qf_dir
    dirs = [os.path.join(qf_dir(), 'settings')]
    # Allow packs/apps to contribute settings definitions.
    packs_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             '..', 'packs')
    packs_dir = os.path.normpath(packs_dir)
    if os.path.isdir(packs_dir):
        for name in sorted(os.listdir(packs_dir)):
            candidate = os.path.join(packs_dir, name, 'qf', 'settings')
            if os.path.isdir(candidate):
                dirs.append(candidate)
    # also support workspace-level qf/settings already covered; de-dup
    seen, out = set(), []
    for d in dirs:
        d = os.path.normpath(d)
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def _load_yaml_file(path):
    with open(path, encoding='utf-8') as handle:
        data = yaml.load(handle, Loader=_YAML_LOADER) or {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def load_registry():
    settings = {}
    flags = {}
    for directory in _qf_settings_dirs():
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(('.yaml', '.yml')):
                continue
            data = _load_yaml_file(os.path.join(directory, name))
            for item in (data.get('settings') or []):
                if isinstance(item, dict) and item.get('key'):
                    settings[item['key']] = deepcopy(item)
            # also allow mapping form
            for key, item in (data.get('settings_map') or {}).items():
                if isinstance(item, dict):
                    item = {**item, 'key': key}
                    settings[key] = deepcopy(item)
            for item in (data.get('feature_flags') or []):
                if isinstance(item, dict) and item.get('key'):
                    flags[item['key']] = deepcopy(item)
            for key, item in (data.get('feature_flags_map') or {}).items():
                if isinstance(item, dict):
                    item = {**item, 'key': key}
                    flags[key] = deepcopy(item)
    return {'settings': settings, 'feature_flags': flags}


def clear_registry_cache():
    load_registry.cache_clear()


def get_setting_spec(key):
    return deepcopy(load_registry()['settings'].get(key))


def get_flag_spec(key):
    return deepcopy(load_registry()['feature_flags'].get(key))


def list_setting_specs(scope=None, group=None):
    specs = list(load_registry()['settings'].values())
    if scope:
        specs = [s for s in specs if s.get('scope', 'system') == scope]
    if group:
        specs = [s for s in specs if s.get('group') == group]
    return sorted(deepcopy(specs), key=lambda s: (s.get('group') or '', s.get('label') or s.get('key') or ''))


def list_flag_specs():
    return sorted(deepcopy(list(load_registry()['feature_flags'].values())),
                  key=lambda s: s.get('key') or '')


# ---------------------------------------------------------------------------
# Secret encryption (local, no external service)
# ---------------------------------------------------------------------------

def _fernet():
    try:
        from cryptography.fernet import Fernet, InvalidToken  # noqa: F401
    except Exception as exc:
        raise SettingError(
            'Secret setting encryption requires the cryptography package.') from exc
    from flask import current_app
    secret = (current_app.config.get('SECRET_KEY') or 'qf-dev-secret').encode('utf-8')
    # Derive a stable 32-byte Fernet key from SECRET_KEY.
    digest = hashlib.pbkdf2_hmac('sha256', secret, b'qf-settings-secret-v1', 200_000)
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(value):
    if value is None:
        return None
    token = _fernet().encrypt(str(value).encode('utf-8')).decode('ascii')
    return _SECRET_PREFIX + token


def decrypt_secret(value):
    if value is None:
        return None
    raw = str(value)
    if not raw.startswith(_SECRET_PREFIX):
        # Backward compat: legacy plaintext secret value.
        return raw
    token = raw[len(_SECRET_PREFIX):].encode('ascii')
    try:
        return _fernet().decrypt(token).decode('utf-8')
    except Exception as exc:
        raise SettingError('Stored secret could not be decrypted.') from exc


def mask_secret(value, spec=None):
    raw = '' if value is None else str(value)
    if raw == '':
        return ''
    if spec and spec.get('mask'):
        return str(spec['mask'])
    if len(raw) <= 4:
        return '•' * len(raw)
    return '•' * max(4, len(raw) - 4) + raw[-4:]


def is_encrypted_secret(value):
    return isinstance(value, str) and value.startswith(_SECRET_PREFIX)

# ---------------------------------------------------------------------------
# Type coercion / validation
# ---------------------------------------------------------------------------

_BOOL_TRUE = {'1', 'true', 'yes', 'on', 'y', 't'}
_BOOL_FALSE = {'0', 'false', 'no', 'off', 'n', 'f', ''}


def _coerce_bool(value, spec):
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in _BOOL_TRUE:
        return True
    if raw in _BOOL_FALSE:
        return False
    raise SettingError(f"{spec.get('label') or spec['key']} must be true or false.")


def _coerce_int(value, spec):
    if isinstance(value, bool):
        raise SettingError(f"{spec.get('label') or spec['key']} must be a whole number.")
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise SettingError(f"{spec.get('label') or spec['key']} must be a whole number.") from exc
    return num


def _coerce_string(value, spec):
    if value is None:
        return ''
    if isinstance(value, (dict, list)):
        raise SettingError(f"{spec.get('label') or spec['key']} must be a string.")
    return str(value)


def _coerce_json(value, spec):
    if isinstance(value, (dict, list)):
        return value
    raw = str(value).strip()
    if raw == '':
        return None
    try:
        return json.loads(raw)
    except Exception as exc:
        raise SettingError(f"{spec.get('label') or spec['key']} must be valid JSON.") from exc


def _coerce_enum(value, spec):
    raw = _coerce_string(value, spec).strip()
    options = spec.get('options') or spec.get('choices') or []
    allowed = []
    for opt in options:
        if isinstance(opt, dict):
            allowed.append(str(opt.get('value', opt.get('key', opt.get('label', '')))))
        else:
            allowed.append(str(opt))
    if raw == '' and spec.get('nullable'):
        return ''
    if allowed and raw not in allowed:
        raise SettingError(
            f"{spec.get('label') or spec['key']} must be one of: {', '.join(allowed)}.")
    return raw


def coerce_setting_value(value, spec, *, validate=True):
    stype = (spec.get('type') or 'string').lower()
    if value is None or (isinstance(value, str) and value.strip() == '' and stype not in ('string', 'secret')):
        if spec.get('required') and validate:
            raise SettingError(f"{spec.get('label') or spec['key']} is required.")
        if value is None:
            return None
    if stype == 'bool':
        coerced = _coerce_bool(value, spec)
    elif stype == 'int':
        coerced = _coerce_int(value, spec)
    elif stype == 'json':
        coerced = _coerce_json(value, spec)
    elif stype == 'enum':
        coerced = _coerce_enum(value, spec)
    elif stype == 'secret':
        coerced = _coerce_string(value, spec)
    else:
        coerced = _coerce_string(value, spec)

    if validate:
        _validate_setting_value(coerced, spec)
    return coerced


def _validate_setting_value(value, spec):
    label = spec.get('label') or spec['key']
    stype = (spec.get('type') or 'string').lower()
    if value is None or value == '':
        if spec.get('required'):
            raise SettingError(f'{label} is required.')
        return
    if stype == 'int':
        if spec.get('min') is not None and value < int(spec['min']):
            raise SettingError(f"{label} must be at least {spec['min']}.")
        if spec.get('max') is not None and value > int(spec['max']):
            raise SettingError(f"{label} must be at most {spec['max']}.")
    if stype in ('string', 'secret'):
        if spec.get('min_length') is not None and len(str(value)) < int(spec['min_length']):
            raise SettingError(f"{label} must be at least {spec['min_length']} characters.")
        if spec.get('max_length') is not None and len(str(value)) > int(spec['max_length']):
            raise SettingError(f"{label} must be at most {spec['max_length']} characters.")
        pattern = spec.get('pattern')
        if pattern:
            import re
            if not re.fullmatch(pattern, str(value)):
                raise SettingError(f"{label} has an invalid format.")
    if stype == 'json' and spec.get('json_schema'):
        # Minimal structural validation: type check only (no external jsonschema dep).
        expected = spec['json_schema'].get('type')
        if expected == 'object' and not isinstance(value, dict):
            raise SettingError(f'{label} must be a JSON object.')
        if expected == 'array' and not isinstance(value, list):
            raise SettingError(f'{label} must be a JSON array.')


def serialize_setting_value(value, spec):
    stype = (spec.get('type') or 'string').lower()
    if value is None:
        return None
    if stype == 'bool':
        return 'true' if bool(value) else 'false'
    if stype == 'int':
        return str(int(value))
    if stype == 'json':
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    if stype == 'secret':
        return encrypt_secret(str(value))
    return str(value)


def deserialize_setting_value(raw, spec):
    if raw is None:
        return None
    stype = (spec.get('type') or 'string').lower()
    if stype == 'secret':
        return decrypt_secret(raw)
    if stype == 'bool':
        return str(raw).strip().lower() in _BOOL_TRUE
    if stype == 'int':
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            return spec.get('default')
    if stype == 'json':
        try:
            return json.loads(raw)
        except Exception:
            return spec.get('default')
    return str(raw)

# ---------------------------------------------------------------------------
# Storage (SystemSetting + optional scoped overrides)
# ---------------------------------------------------------------------------

def _system_setting_model():
    from hms.services.qf_models import get_model
    return get_model('SystemSetting')


def _override_model():
    from hms.services.qf_models import get_model
    return get_model('SettingOverride')


def _load_system_row(key):
    SystemSetting = _system_setting_model()
    if SystemSetting is None:
        return None
    return SystemSetting.query.filter_by(key=key).first()


def _load_override_row(key, scope_type, scope_id):
    SettingOverride = _override_model()
    if SettingOverride is None or not scope_id:
        return None
    return SettingOverride.query.filter_by(
        setting_key=key, scope_type=scope_type, scope_id=str(scope_id)).first()


def _env_name(key):
    return ENV_PREFIX + str(key).upper().replace('.', '_').replace('-', '_')


def _read_env(spec):
    env = spec.get('env') or _env_name(spec['key'])
    if env in os.environ:
        return os.environ[env]
    # also check uppercase key form
    if env != env.upper() and env.upper() in os.environ:
        return os.environ[env.upper()]
    return _MISSING


def _current_tenant_id(context=None):
    if context:
        tenant = context.get('tenant') or context.get('tenant_id')
        if tenant is not None:
            return getattr(tenant, 'id', tenant)
    try:
        from flask import g
        tenant = getattr(g, 'tenant_id', None) or getattr(g, 'tenant', None)
        return getattr(tenant, 'id', tenant)
    except Exception:
        return None


def _current_user_id(context=None):
    if context:
        actor = context.get('actor') or context.get('user')
        if actor is not None:
            return getattr(actor, 'id', actor)
    try:
        from flask_login import current_user
        if current_user and getattr(current_user, 'is_authenticated', False):
            return current_user.id
    except Exception:
        pass
    return None


def _display_value(raw, spec):
    if raw is None:
        return None
    stype = (spec.get('type') or 'string').lower()
    if stype == 'secret':
        try:
            plain = decrypt_secret(raw)
        except SettingError:
            plain = '***'
        return mask_secret(plain, spec)
    return deserialize_setting_value(raw, spec)


def resolve_setting(key, *, default=_MISSING, tenant_id=None, user_id=None,
                    context=None, include_source=False):
    """Resolve a setting using precedence env > user > tenant > system > default."""
    spec = get_setting_spec(key) or {'key': key, 'type': 'string', 'scope': 'system'}
    stype = (spec.get('type') or 'string').lower()
    schema_default = spec.get('default', _MISSING)
    if default is _MISSING:
        default = schema_default

    source = 'default'
    raw = _MISSING

    # env override (documented as QF_SETTING_<KEY>)
    env_val = _read_env(spec)
    if env_val is not _MISSING:
        raw = env_val
        source = 'env'
    else:
        # user scope
        uid = user_id if user_id is not None else _current_user_id(context)
        if uid and (spec.get('scope') in ('user', 'system', 'tenant', 'page') or spec.get('allow_user_override')):
            row = _load_override_row(key, 'user', uid)
            if row is not None and row.value not in (None, ''):
                raw = row.value
                source = 'user'
        # tenant scope
        if raw is _MISSING:
            tid = tenant_id if tenant_id is not None else _current_tenant_id(context)
            if tid and (spec.get('scope') in ('tenant', 'system', 'page') or spec.get('allow_tenant_override')):
                row = _load_override_row(key, 'tenant', tid)
                if row is not None and row.value not in (None, ''):
                    raw = row.value
                    source = 'tenant'
        # system scope (SystemSetting / legacy)
        if raw is _MISSING:
            row = _load_system_row(key)
            if row is not None and row.value is not None:
                # empty string is a real stored value for strings; but keep legacy default behavior
                if row.value == '' and stype not in ('string', 'secret', 'json', 'enum'):
                    raw = _MISSING
                else:
                    raw = row.value
                    source = 'system'

    if raw is _MISSING:
        value = default if default is not _MISSING else None
        source = 'default' if value is not None else 'unset'
    else:
        try:
            if stype == 'secret':
                # env overrides are plaintext; stored values are encrypted.
                value = str(raw) if source == 'env' else decrypt_secret(raw)
            else:
                value = coerce_setting_value(raw, spec, validate=False)
        except Exception:
            value = default if default is not _MISSING else spec.get('default')

    # type default normalization
    if value is _MISSING:
        value = None
    if include_source:
        return {'key': key, 'value': value, 'source': source, 'type': stype}
    return value


def get_setting(key, default=None, **kwargs):
    """Backward-compatible read. Returns raw stored string for unknown keys when present."""
    spec = get_setting_spec(key)
    if spec is None:
        # Legacy unknown key: preserve old qf_settings.setting() behavior.
        row = _load_system_row(key)
        return row.value if row is not None else default
    value = resolve_setting(key, default=default, **kwargs)
    if value is None:
        return default
    # legacy callers expect strings for string/int settings
    stype = (spec.get('type') or 'string').lower()
    if stype == 'secret':
        return value
    if stype == 'bool':
        return 'true' if value else 'false'
    if stype == 'int':
        return str(value)
    if stype == 'json':
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def get_int(key, default=0, **kwargs):
    spec = get_setting_spec(key)
    if spec is not None:
        value = resolve_setting(key, default=default, **kwargs)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    try:
        return int(get_setting(key, default, **kwargs))
    except (TypeError, ValueError):
        return default


def get_bool(key, default=False, **kwargs):
    value = resolve_setting(key, default=default, **kwargs)
    if isinstance(value, bool):
        return value
    if value is None:
        return bool(default)
    return str(value).strip().lower() in _BOOL_TRUE


def get_json(key, default=None, **kwargs):
    value = resolve_setting(key, default=default, **kwargs)
    return default if value is None else value


def _audit(table, record_id, action, old, new, user_id=None):
    try:
        from hms.utils import log_audit_event
        log_audit_event(table, record_id, action, old_values=old, new_values=new,
                        user_id=user_id)
    except Exception:
        # Audit must not break setting writes in minimal contexts, but we try.
        pass


def set_setting(key, value, *, actor_id=None, tenant_id=None, user_id=None,
                scope='system', context=None, validate=True):
    """Validate, persist and audit a setting value."""
    from hms.extensions import db
    spec = get_setting_spec(key) or {'key': key, 'type': 'string', 'scope': scope}
    stype = (spec.get('type') or 'string').lower()
    label = spec.get('label') or key

    # permission/scope checks
    spec_scope = spec.get('scope', 'system')
    if scope not in ('system', 'tenant', 'user', 'page'):
        raise SettingError(f'Unknown setting scope {scope!r}.')
    if spec_scope == 'system' and scope != 'system' and not spec.get('allow_tenant_override') and not spec.get('allow_user_override'):
        # allow explicit scope but keep semantics sane
        pass

    coerced = coerce_setting_value(value, spec, validate=validate)
    serialized = serialize_setting_value(coerced, spec)

    old_value = None
    if scope == 'system':
        SystemSetting = _system_setting_model()
        if SystemSetting is None:
            raise SettingError('SystemSetting model is unavailable.')
        row = _load_system_row(key)
        old_value = row.value if row is not None else None
        if row is None:
            row = SystemSetting(key=key)
            db.session.add(row)
        row.value = serialized
        if actor_id is not None and hasattr(row, 'updated_by'):
            row.updated_by = actor_id
        db.session.flush()
        record_id = row.id or 0
    else:
        SettingOverride = _override_model()
        if SettingOverride is None:
            raise SettingError('SettingOverride model is unavailable. Run migrations.')
        scope_id = tenant_id if scope == 'tenant' else user_id
        if not scope_id:
            raise SettingError(f'{scope} scope requires a scope id.')
        row = _load_override_row(key, scope, scope_id)
        old_value = row.value if row is not None else None
        if row is None:
            row = SettingOverride(setting_key=key, scope_type=scope,
                                  scope_id=str(scope_id))
            db.session.add(row)
        row.value = serialized
        if actor_id is not None and hasattr(row, 'updated_by'):
            row.updated_by = actor_id
        db.session.flush()
        record_id = row.id or 0

    _audit('system_settings', record_id, 'UPDATE',
           {'key': key, 'value': _display_value(old_value, spec) if old_value is not None else None, 'scope': scope},
           {'key': key, 'value': _display_value(serialized, spec), 'scope': scope, 'source': 'typed'},
           user_id=actor_id)
    return {'key': key, 'value': _display_value(serialized, spec), 'scope': scope}

# ---------------------------------------------------------------------------
# Feature flags
# ---------------------------------------------------------------------------

def _hash_bucket(flag_key, subject):
    payload = f'{flag_key}:{subject}'.encode('utf-8')
    digest = hashlib.sha256(payload).hexdigest()
    return int(digest[:8], 16) % 100


def _flag_override(key):
    # Allow DB override as a system setting key `feature_flag.<key>` or via SettingOverride.
    raw = resolve_setting(f'feature_flag.{key}', default=_MISSING)
    if raw is _MISSING:
        # also check override table directly by raw key
        return _MISSING
    return raw


def _normalize_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(',') if v.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value)]


def evaluate_flag(key, *, actor=None, tenant_id=None, user_id=None, role=None,
                  context=None, default=None):
    """Evaluate a feature flag deterministically.

    Precedence: kill_switch -> explicit override -> deny lists -> allow lists
    -> role/tenant/user targeting -> percentage rollout -> default.
    """
    spec = get_flag_spec(key) or {}
    spec_default = spec.get('default', False)
    if default is None:
        default = spec_default

    # kill switch (global emergency off)
    if spec.get('kill_switch'):
        return _flag_result(key, False, 'kill_switch', spec, actor=actor)

    # explicit override via setting key
    override = _flag_override(key)
    if override is not _MISSING and override is not None:
        ov = str(override).strip().lower()
        if ov in _BOOL_TRUE:
            return _flag_result(key, True, 'override', spec, actor=actor)
        if ov in _BOOL_FALSE:
            return _flag_result(key, False, 'override', spec, actor=actor)

    # resolve actor context
    if actor is None and context:
        actor = context.get('actor')
    if user_id is None:
        user_id = getattr(actor, 'id', None)
    if role is None:
        role = getattr(actor, 'role_name', None) or getattr(getattr(actor, 'role', None), 'name', None)
        if role is None and actor is not None and hasattr(actor, 'role'):
            try:
                role = actor.role.name
            except Exception:
                role = None
    if tenant_id is None:
        tenant_id = _current_tenant_id(context)

    deny_users = set(_normalize_list(spec.get('deny_users')))
    allow_users = set(_normalize_list(spec.get('allow_users')))
    deny_tenants = set(_normalize_list(spec.get('deny_tenants')))
    allow_tenants = set(_normalize_list(spec.get('allow_tenants')))
    allow_roles = set(_normalize_list(spec.get('allow_roles') or spec.get('roles')))
    deny_roles = set(_normalize_list(spec.get('deny_roles')))

    uid = str(user_id) if user_id is not None else None
    tid = str(tenant_id) if tenant_id is not None else None
    rname = str(role) if role is not None else None

    if uid and uid in deny_users:
        return _flag_result(key, False, 'deny_user', spec, actor=actor)
    if tid and tid in deny_tenants:
        return _flag_result(key, False, 'deny_tenant', spec, actor=actor)
    if rname and rname in deny_roles:
        return _flag_result(key, False, 'deny_role', spec, actor=actor)

    if uid and uid in allow_users:
        return _flag_result(key, True, 'allow_user', spec, actor=actor)
    if tid and tid in allow_tenants:
        return _flag_result(key, True, 'allow_tenant', spec, actor=actor)
    if rname and rname in allow_roles:
        return _flag_result(key, True, 'allow_role', spec, actor=actor)

    # percentage rollout (deterministic hash)
    percentage = spec.get('percentage', spec.get('rollout_percentage'))
    if percentage is not None:
        try:
            pct = max(0, min(100, int(percentage)))
        except (TypeError, ValueError):
            pct = 0
        subject = spec.get('rollout_subject') or 'tenant'
        if subject == 'user':
            subject_value = uid or tid or 'anonymous'
        elif subject == 'tenant':
            subject_value = tid or uid or 'global'
        else:
            subject_value = str(subject_value_for(subject, uid, tid, rname))
        bucket = _hash_bucket(key, subject_value)
        enabled = bucket < pct
        return _flag_result(key, enabled, f'percentage:{pct}', spec, actor=actor)

    # scheduled enable/disable (local, no external service)
    now = datetime.utcnow()
    start_at = spec.get('start_at')
    end_at = spec.get('end_at')
    if start_at:
        try:
            start_dt = datetime.fromisoformat(str(start_at))
            if now < start_dt:
                return _flag_result(key, False, 'scheduled_not_started', spec, actor=actor)
        except Exception:
            pass
    if end_at:
        try:
            end_dt = datetime.fromisoformat(str(end_at))
            if now > end_dt:
                return _flag_result(key, False, 'scheduled_expired', spec, actor=actor)
        except Exception:
            pass

    return _flag_result(key, bool(default), 'default', spec, actor=actor)


def subject_value_for(subject, uid, tid, rname):
    if subject == 'user':
        return uid or 'anonymous'
    if subject == 'role':
        return rname or 'unknown'
    if subject == 'tenant':
        return tid or 'global'
    return tid or uid or 'global'


def _flag_result(key, enabled, reason, spec, actor=None):
    # lightweight usage audit: only log explicit checks when spec asks.
    if spec.get('audit_checks'):
        try:
            actor_id = getattr(actor, 'id', None)
            _audit('feature_flags', 0, 'CHECK',
                   None,
                   {'key': key, 'enabled': bool(enabled), 'reason': reason},
                   user_id=actor_id)
        except Exception:
            pass
    return bool(enabled)


def flag_enabled(key, **kwargs):
    return evaluate_flag(key, **kwargs)


def explain_flag(key, **kwargs):
    spec = get_flag_spec(key) or {}
    # run evaluation but also expose metadata
    # capture reason by re-running logic? easier to duplicate minimal: use evaluate_flag
    # but our evaluate_flag returns bool. We can compute reason by a second pass.
    # Simpler: reimplement small wrapper.
    # For now return metadata + result.
    enabled = evaluate_flag(key, **kwargs)
    return {
        'key': key,
        'enabled': enabled,
        'default': spec.get('default', False),
        'kill_switch': bool(spec.get('kill_switch')),
        'percentage': spec.get('percentage', spec.get('rollout_percentage')),
        'owner': spec.get('owner'),
        'description': spec.get('description'),
    }


def set_flag_override(key, enabled, *, actor_id=None, scope='system', tenant_id=None, user_id=None):
    """Store a flag override as a typed setting (system scope by default)."""
    # store as feature_flag.<key> system setting
    skey = f'feature_flag.{key}'
    # ensure a spec exists in registry-like way? we allow ad-hoc override keys.
    reg = load_registry()
    if skey not in reg['settings']:
        # Register ephemeral spec in memory? No - better just use bool coercion.
        pass
    spec = {'key': skey, 'type': 'bool', 'scope': scope, 'label': f'Flag override: {key}'}
    coerced = coerce_setting_value(enabled, spec, validate=True)
    serialized = serialize_setting_value(coerced, spec)
    from hms.extensions import db
    if scope == 'system':
        SystemSetting = _system_setting_model()
        row = _load_system_row(skey)
        old_value = row.value if row is not None else None
        if row is None:
            row = SystemSetting(key=skey)
            db.session.add(row)
        row.value = serialized
        if actor_id is not None and hasattr(row, 'updated_by'):
            row.updated_by = actor_id
        db.session.flush()
        record_id = row.id or 0
    else:
        SettingOverride = _override_model()
        if SettingOverride is None:
            raise SettingError('SettingOverride model is unavailable. Run migrations.')
        scope_id = tenant_id if scope == 'tenant' else user_id
        if not scope_id:
            raise SettingError(f'{scope} scope requires a scope id.')
        row = _load_override_row(skey, scope, scope_id)
        old_value = row.value if row is not None else None
        if row is None:
            row = SettingOverride(setting_key=skey, scope_type=scope, scope_id=str(scope_id))
            db.session.add(row)
        row.value = serialized
        if actor_id is not None and hasattr(row, 'updated_by'):
            row.updated_by = actor_id
        db.session.flush()
        record_id = row.id or 0
    _audit('system_settings', record_id, 'UPDATE',
           {'key': skey, 'value': old_value, 'scope': scope},
           {'key': skey, 'value': serialized, 'scope': scope, 'kind': 'feature_flag_override'},
           user_id=actor_id)
    return {'key': key, 'enabled': bool(coerced), 'scope': scope}


def list_flags_for_admin(*, actor=None, tenant_id=None, user_id=None, role=None, context=None):
    rows = []
    for spec in list_flag_specs():
        key = spec['key']
        rows.append({
            'key': key,
            'name': spec.get('label') or key,
            'description': spec.get('description') or '',
            'owner': spec.get('owner') or '',
            'default': bool(spec.get('default', False)),
            'kill_switch': bool(spec.get('kill_switch')),
            'percentage': spec.get('percentage', spec.get('rollout_percentage')),
            'enabled': evaluate_flag(key, actor=actor, tenant_id=tenant_id,
                                     user_id=user_id, role=role, context=context),
            'override': resolve_setting(f'feature_flag.{key}', default=None),
        })
    return rows

# ---------------------------------------------------------------------------
# Admin/introspection helpers
# ---------------------------------------------------------------------------

def describe_setting(key, *, context=None):
    spec = get_setting_spec(key)
    if not spec:
        row = _load_system_row(key)
        return {
            'key': key, 'type': 'string', 'scope': 'system',
            'value': row.value if row else None,
            'default': None, 'source': 'system' if row else 'unset',
            'known': False,
        }
    resolved = resolve_setting(key, context=context, include_source=True)
    raw_row = _load_system_row(key)
    display = resolved['value']
    if spec.get('type') == 'secret':
        display = mask_secret(display, spec) if display else ''
    return {
        'key': key,
        'label': spec.get('label') or key,
        'help': spec.get('help') or spec.get('description') or '',
        'group': spec.get('group') or 'General',
        'type': spec.get('type', 'string'),
        'scope': spec.get('scope', 'system'),
        'default': spec.get('default'),
        'options': spec.get('options') or spec.get('choices') or [],
        'value': display,
        'source': resolved['source'],
        'env': spec.get('env') or _env_name(key),
        'read_permission': spec.get('read_permission') or spec.get('permission'),
        'write_permission': spec.get('write_permission') or spec.get('permission'),
        'deprecated': bool(spec.get('deprecated')),
        'known': True,
    }


def list_settings_for_admin(*, group=None, scope=None, context=None):
    rows = []
    for spec in list_setting_specs(scope=scope, group=group):
        rows.append(describe_setting(spec['key'], context=context))
    # include unknown system settings? No - keep typed registry as source of truth.
    return rows


def validate_setting(key, value):
    spec = get_setting_spec(key)
    if not spec:
        return {'key': key, 'valid': True, 'known': False}
    try:
        coerced = coerce_setting_value(value, spec, validate=True)
        return {'key': key, 'valid': True, 'known': True, 'value': coerced}
    except SettingError as exc:
        return {'key': key, 'valid': False, 'known': True, 'error': str(exc)}
