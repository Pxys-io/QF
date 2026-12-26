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


def get_setting(key: str, default: str | None = None) -> str:
    row = SystemSetting.query.filter_by(key=key).first()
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
    for row in SystemSetting.query.all():
        if row.value not in (None, ''):
            values[row.key] = row.value
    return values


def save_settings(data: dict, user_id: int | None = None) -> dict:
    saved = {}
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
        row = SystemSetting.query.filter_by(key=key).first()
        if row is None:
            row = SystemSetting(key=key)
            db.session.add(row)
        row.value = value
        row.updated_by = user_id
        saved[key] = value
    db.session.flush()
    return saved
