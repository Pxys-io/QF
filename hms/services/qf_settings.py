"""Settings read helpers.

Delegates to typed settings service (QF P1.29) when available, with legacy
SystemSetting fallback for compatibility.
"""
from __future__ import annotations

from hms.services.qf_models import get_model


def setting(key, default=None):
    try:
        from hms.services.qf_typed_settings import setting_compat
        return setting_compat(key, default)
    except Exception:
        SystemSetting = get_model('SystemSetting')
        if SystemSetting is None:
            return default
        row = SystemSetting.query.filter_by(key=key).first()
        return row.value if row is not None else default


def get_int(key, default=0):
    try:
        return int(setting(key, default))
    except (TypeError, ValueError):
        return default
