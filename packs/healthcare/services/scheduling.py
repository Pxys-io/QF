"""Clinic scheduling rules stored as YAML.

Example
-------
    slot_minutes: 30
    weekly:
      monday: ["09:00-12:00", "14:00-17:00"]
      tuesday: ["09:00-15:00"]
      saturday: ["10:00-13:00"]
    exceptions:
      "2026-12-25": []                 # closed all day
      "2026-12-24": ["09:00-12:00"]    # shortened day

The parser is intentionally small and validates every range so a typo in the
editor cannot silently produce a broken clinic schedule.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import yaml

DAY_NAMES = {
    'monday': 0, 'mon': 0, '0': 0,
    'tuesday': 1, 'tue': 1, '1': 1,
    'wednesday': 2, 'wed': 2, '2': 2,
    'thursday': 3, 'thu': 3, '3': 3,
    'friday': 4, 'fri': 4, '4': 4,
    'saturday': 5, 'sat': 5, '5': 5,
    'sunday': 6, 'sun': 6, '6': 6,
}
ALLOWED_KEYS = {'slot_minutes', 'weekly', 'exceptions', 'timezone', 'notes'}


class SchedulingError(ValueError):
    pass


def _parse_range(value: str) -> tuple[time, time]:
    if not isinstance(value, str) or '-' not in value:
        raise SchedulingError(f'Invalid time range {value!r}; expected "HH:MM-HH:MM".')
    start_text, end_text = [part.strip() for part in value.split('-', 1)]
    try:
        start = time.fromisoformat(start_text)
        end = time.fromisoformat(end_text)
    except ValueError as exc:
        raise SchedulingError(f'Invalid time in {value!r}: use 24-hour HH:MM.') from exc
    if start >= end:
        raise SchedulingError(f'Range {value!r} must end after it starts.')
    return start, end


def _parse_ranges(value) -> list[tuple[time, time]]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise SchedulingError('A day must be a list of "HH:MM-HH:MM" strings.')
    return [_parse_range(item) for item in value]


def parse_schedule(text: str | None) -> dict:
    """Parse and validate YAML. Raises SchedulingError with a readable message."""
    if not text or not text.strip():
        return {'slot_minutes': None, 'weekly': {}, 'exceptions': {}, 'timezone': None}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SchedulingError(f'YAML syntax error: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise SchedulingError('The schedule must be a YAML mapping.')

    unknown = set(data) - ALLOWED_KEYS
    if unknown:
        raise SchedulingError('Unknown keys: ' + ', '.join(sorted(unknown)))

    slot_minutes = data.get('slot_minutes')
    if slot_minutes is not None:
        try:
            slot_minutes = int(slot_minutes)
        except (TypeError, ValueError) as exc:
            raise SchedulingError('slot_minutes must be a number.') from exc
        if not 5 <= slot_minutes <= 240:
            raise SchedulingError('slot_minutes must be between 5 and 240.')

    weekly_raw = data.get('weekly') or {}
    if not isinstance(weekly_raw, dict):
        raise SchedulingError('weekly must be a mapping of day → list of ranges.')
    weekly: dict[int, list[tuple[time, time]]] = {}
    for day_name, ranges in weekly_raw.items():
        key = str(day_name).strip().lower()
        if key not in DAY_NAMES:
            raise SchedulingError(f'Unknown weekday {day_name!r}.')
        weekly[DAY_NAMES[key]] = _parse_ranges(ranges)

    exceptions_raw = data.get('exceptions') or {}
    if not isinstance(exceptions_raw, dict):
        raise SchedulingError('exceptions must map ISO dates to a list of ranges.')
    exceptions: dict[date, list[tuple[time, time]]] = {}
    for day_text, ranges in exceptions_raw.items():
        try:
            day = date.fromisoformat(str(day_text))
        except ValueError as exc:
            raise SchedulingError(f'Exception date {day_text!r} must be YYYY-MM-DD.') from exc
        exceptions[day] = _parse_ranges(ranges)

    return {
        'slot_minutes': slot_minutes,
        'weekly': weekly,
        'exceptions': exceptions,
        'timezone': data.get('timezone'),
    }


def validate_schedule(text: str | None) -> tuple[bool, str]:
    try:
        parse_schedule(text)
        return True, 'Schedule is valid.'
    except SchedulingError as exc:
        return False, str(exc)


def sessions_for_date(clinic, day: date) -> list[tuple[time, time]]:
    """Return the clinic's working sessions for a date.

    Priority: holiday table → YAML exception → YAML weekly pattern →
    legacy open/close + working_days fields.
    """
    from hms.models import ClinicHoliday

    if ClinicHoliday.query.filter_by(clinic_id=clinic.id, holiday_date=day).first():
        return []

    if clinic.schedule_yaml:
        try:
            schedule = parse_schedule(clinic.schedule_yaml)
        except SchedulingError:
            schedule = None
        if schedule:
            if day in schedule['exceptions']:
                return schedule['exceptions'][day]
            if schedule['weekly']:
                return schedule['weekly'].get(day.weekday(), [])

    working_days = clinic.working_days if clinic.working_days else '0,1,2,3,4'
    if str(day.weekday()) not in [d.strip() for d in working_days.split(',')]:
        return []
    try:
        start = time.fromisoformat(clinic.open_time or '09:00')
        end = time.fromisoformat(clinic.close_time or '17:00')
    except ValueError:
        return []
    return [(start, end)] if start < end else []


def slot_minutes_for(clinic) -> int:
    if clinic.schedule_yaml:
        try:
            parsed = parse_schedule(clinic.schedule_yaml)
            if parsed['slot_minutes']:
                return parsed['slot_minutes']
        except SchedulingError:
            pass
    return clinic.slot_minutes or 30


def default_schedule_yaml(clinic) -> str:
    if clinic.schedule_yaml:
        return clinic.schedule_yaml
    days = []
    for index, name in enumerate(['monday', 'tuesday', 'wednesday', 'thursday',
                                  'friday', 'saturday', 'sunday']):
        if str(index) in (clinic.working_days or '0,1,2,3,4'):
            days.append(f'  {name}: ["{clinic.open_time or "09:00"}-{clinic.close_time or "17:00"}"]')
    return ('slot_minutes: %d\nweekly:\n%s\nexceptions:\n'
            '  "2026-12-25": []   # closed all day\n' % (
                clinic.slot_minutes or 30, '\n'.join(days)))
