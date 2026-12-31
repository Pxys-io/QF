"""Generic settings I/O used by the QF engine without a feature pack."""
from __future__ import annotations


def _scoped_query(model, key):
    from hms.services.qf_tenancy import tenant_owned, current_tenant_id
    q = model.query.filter_by(key=key)
    if tenant_owned(model):
        tid = current_tenant_id()
        if tid is None:
            return None
        q = q.filter_by(tenant_id=tid)
    return q


def setting(key, default=None):
    from hms.services.qf_models import get_model
    SystemSetting = get_model('SystemSetting')
    if SystemSetting is None:
        return default
    q = _scoped_query(SystemSetting, key)
    row = q.first() if q is not None else None
    return row.value if row is not None and row.value not in (None, '') else default


def get_int(key, default=0):
    try:
        return int(setting(key, default))
    except (TypeError, ValueError):
        return default
