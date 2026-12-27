"""Generic settings I/O used by the QF engine without a feature pack."""
from __future__ import annotations


def setting(key, default=None):
    from hms.services.qf_models import get_model
    from hms.services.qf_tenancy import tenant_runtime
    SystemSetting = get_model('SystemSetting')
    if SystemSetting is None:
        return default
    with tenant_runtime({}):
        row = SystemSetting.query.filter_by(key=key).first()
        return row.value if row is not None else default


def get_int(key, default=0):
    try:
        return int(setting(key, default))
    except (TypeError, ValueError):
        return default
