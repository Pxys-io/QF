"""Operational thresholds shared by queues and settings screens."""
from __future__ import annotations

from hms.extensions import db
from hms.models import SystemSetting

DEFAULTS = {
    'waiting_alarm_minutes': '30',
    'task_before_minutes': '30',
    'task_after_minutes': '30',
    'procedure_warning_minutes': '60',
    'timezone': 'UTC',
    'hospital_name': 'HealthOS Hospital',
    'country': 'Ethiopia',
    'phone': '',
    'address': '',
    'bed_count': '0',
    'mrn_first_number': '80000000',
    'mrn_digits': '8',
}

INTEGER_KEYS = {
    'waiting_alarm_minutes', 'task_before_minutes', 'task_after_minutes',
    'procedure_warning_minutes', 'bed_count', 'mrn_first_number', 'mrn_digits',
}


def _tenant_filter(query):
    from hms.services.qf_tenancy import tenant_owned, current_tenant_id
    if not tenant_owned(SystemSetting):
        return query, None
    tid = current_tenant_id()
    if tid is None:
        return None, None
    return query.filter_by(tenant_id=tid), tid


def get_setting(key: str, default: str | None = None) -> str:
    q = SystemSetting.query.filter_by(key=key)
    q, _ = _tenant_filter(q)
    row = q.first() if q is not None else None
    if row is not None and row.value not in (None, ''):
        return row.value
    return default if default is not None else DEFAULTS.get(key, '')


def get_int(key: str, default: int = 0) -> int:
    try:
        return int(get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def all_settings() -> dict:
    values = dict(DEFAULTS)
    q = SystemSetting.query
    q, _ = _tenant_filter(q)
    if q is None:
        return values
    for row in q.all():
        if row.value not in (None, ''):
            values[row.key] = row.value
    return values


def save_settings(data: dict, user_id: int | None = None) -> dict:
    from hms.services.qf_tenancy import tenant_owned, current_tenant_id
    saved = {}
    tid = current_tenant_id() if tenant_owned(SystemSetting) else None
    if tenant_owned(SystemSetting) and tid is None:
        raise ValueError('Tenant context is required to update settings.')
    for key in DEFAULTS:
        if key not in data:
            continue
        value = (data.get(key) or '').strip()
        if key in INTEGER_KEYS:
            if value == '':
                value = DEFAULTS[key]
            try:
                value = str(max(int(value), 0))
            except (TypeError, ValueError):
                raise ValueError(f'{key.replace("_", " ").title()} must be a whole number.')
        q = SystemSetting.query.filter_by(key=key)
        if tenant_owned(SystemSetting):
            q = q.filter_by(tenant_id=tid)
        row = q.first()
        if row is None:
            row = SystemSetting(key=key)
            if tenant_owned(SystemSetting):
                row.tenant_id = tid
            db.session.add(row)
        row.value = value
        if hasattr(row, 'updated_by'):
            row.updated_by = user_id
        saved[key] = value
    db.session.flush()
    return saved
