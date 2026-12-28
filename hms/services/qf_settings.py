"""Generic settings I/O used by the QF engine without a feature pack.

Backward-compatible wrapper over the typed settings registry. Unknown keys keep
legacy SystemSetting key/value behavior.
"""
from __future__ import annotations

from hms.services.qf_typed_settings import (  # noqa: F401
    clear_registry_cache,
    describe_setting,
    evaluate_flag,
    flag_enabled,
    get_bool,
    get_json,
    get_setting_spec,
    list_flag_specs,
    list_flags_for_admin,
    list_setting_specs,
    list_settings_for_admin,
    load_registry,
    resolve_setting,
    set_flag_override,
    set_setting,
    validate_setting,
)


def setting(key, default=None):
    from hms.services.qf_typed_settings import get_setting_spec, _load_system_row, resolve_setting
    spec = get_setting_spec(key)
    if spec is None:
        row = _load_system_row(key)
        return row.value if row is not None else default
    value = resolve_setting(key, default=default)
    if value is None:
        return default
    stype = (spec.get('type') or 'string').lower()
    if stype == 'bool':
        return 'true' if bool(value) else 'false'
    if stype == 'int':
        return str(int(value))
    if stype == 'json':
        import json
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def get_int(key, default=0):
    from hms.services.qf_typed_settings import get_setting_spec, resolve_setting
    spec = get_setting_spec(key)
    if spec is not None:
        value = resolve_setting(key, default=default)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    try:
        return int(setting(key, default))
    except (TypeError, ValueError):
        return default
