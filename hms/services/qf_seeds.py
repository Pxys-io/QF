"""Declarative seed profiles, fixtures and deterministic demo generators (P1.20).

Profiles live in ``qf/seeds/<profile>.yaml`` (or inline under ``seeds:`` in the
project DB manifest).  A profile is an ordered list of records with relation
references, safe expressions, relative dates, deterministic random values and
explicit upsert keys.  Every write records its row identity in an engine-owned
ledger table so ``reset_project`` can remove only what the seed runner created
without dropping tables or touching unrelated data.

Public contract::

    list_profiles(directory=None) -> list[dict]
    validate_profile(name, *, directory=None, schema=None, manifest=None) -> dict
    validate_all(directory=None, *, schema=None, manifest=None) -> dict
    run_profile(name, *, engine=None, schema=None, manifest=None,
                directory=None, seed=None, dry_run=False, ...) -> dict
    reset_project(*, engine=None, schema=None, manifest=None, directory=None,
                  profile=None, dry_run=False, ...) -> dict
    fixture_rows(profile, table=None, ...) -> dict / list[dict]
    fixture_csv(profile, table, ...) -> str
    write_fixture_csv(profile, table, path, ...) -> str
    preview_profile(profile, ...) -> dict

Profile syntax (version 1)::

    version: 1
    profile: demo
    description: Demo clinic
    seed: 42                  # default deterministic RNG seed
    extends: base             # optional profile or list of profiles
    dev_only: true            # optional, also implied by {password: ...}
    params: {}                # exposed to expressions/templates as params.*
    permission: manage_data   # optional profile-level permission gate
    records:
      - model: clinics        # table name or ORM model name (Clinic)
        alias: clinic_main    # reference handle for later records
        key: {name: general}  # idempotent upsert key (mapping/list/string)
        fields:
          name: general
          display_name: General Clinic
          description: {expr: "'Seeded ' + str(seed)"}
      - model: users
        alias: demo_doctor
        key: {username: demo_doctor}
        fields:
          username: demo_doctor
          first_name: Demo
          last_name: Doctor
          role: {ref: role_doctor}          # virtual FK shorthand -> role_id
          password: {password: "doctor123"} # hashed; dev-only policy
          created_at: {date: '+2d'}         # relative date directive

Value directives:
  {ref: alias[.field]}, {$ref: alias[.field]}, "$ref.alias.field", "@alias.field"
  {expr: "<safe expression>"}               # qf_language.safe_eval subset
  {today: +3}, {today: "+3d"}, {today: "-2d"}, {date: "+2d"}, {date: "2026-01-01"}
  {days: 3}, {days_ago: 3}, {now: "+2h"}
  {rand: ...} / {$rand: ...}                 # deterministic with profile/--seed
  {password: "..."} or {password: {value: "..."}}
  {template: "Clinic {alias.name} {params.suffix}"}

The runner is tenant-aware: tables with a ``tenant_key`` column inherit the
active tenant, and the ledger and reset are scoped by tenant and project.
"""
from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import os
import random
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import (
    Column, Integer, MetaData, String, Table, Text, and_, create_engine,
    delete, insert, inspect, select, text as sql_text, update,
)
from sqlalchemy.exc import IntegrityError, OperationalError

ROOT = Path(__file__).resolve().parents[2]
PROFILE_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,60}$')
ALIAS_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
FIELD_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
STRING_REF_RE = re.compile(
    r'^(?:\$ref\.|@)([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z_][A-Za-z0-9_]*))?$')

PROFILE_KEYS = {
    'version', 'profile', 'name', 'description', 'seed', 'extends',
    'records', 'dev_only', 'params', 'permission', 'tags', 'notes',
}
RECORD_KEYS = {
    'model', 'table', 'alias', 'key', 'where', 'upsert_key', 'fields',
    'values', 'when', 'update', 'create_only', 'permission', 'description',
}
DIRECTIVE_KEYS = {
    'ref', '$ref', 'expr', 'today', 'date', 'days', 'days_ago', 'now',
    'timestamp', 'rand', '$rand', 'password', 'template',
}
LEDGER_TABLE = 'qf_seed_ledger'
LEDGER_METADATA = MetaData()
LEDGER = Table(
    LEDGER_TABLE, LEDGER_METADATA,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('project_key', String(500), nullable=False),
    Column('tenant_key', String(120), nullable=False, default='default'),
    Column('profile', String(120), nullable=False),
    Column('run_profile', String(120), nullable=False),
    Column('alias', String(120)),
    Column('table_name', String(120), nullable=False),
    Column('row_id', String(120), nullable=False),
    Column('record_key', Text),
    Column('seed', Integer, default=0),
    Column('created_at', Text),
)


class QFSeedError(Exception):
    """Raised for invalid profiles, refs, fields, permissions or run errors."""


# ---------------------------------------------------------------------------
# Paths / tenant / dev policy
# ---------------------------------------------------------------------------

def _qf_dir() -> Path:
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent
    return ROOT / 'qf'


def default_seed_dir() -> Path:
    override = os.environ.get('QF_SEED_DIR')
    if override:
        return Path(override).resolve()
    return _qf_dir() / 'seeds'


def default_project_key() -> str:
    if os.environ.get('QF_PROJECT_KEY'):
        return str(os.environ['QF_PROJECT_KEY']).strip()
    return str(_qf_dir())
    # The path is stable for a repo checkout or builder project and isolates
    # project seed ledgers on a shared database.


def _tenant_key(value: str | None = None) -> str:
    if value is not None and str(value).strip():
        return str(value).strip()
    for name in ('QF_TENANT_KEY', 'TENANT_KEY'):
        if os.environ.get(name):
            return os.environ[name].strip()
    return 'default'


def _dev_users_allowed(flag: bool | None = None) -> bool:
    if flag is True:
        return True
    if flag is False:
        return False
    env = os.environ.get('QF_ALLOW_DEV_USERS', '').strip().lower()
    if env in ('1', 'true', 'yes', 'on'):
        return True
    mode = (os.environ.get('QF_ENV') or os.environ.get('FLASK_ENV')
            or 'development').strip().lower()
    return mode not in ('production', 'prod')


def _utc_today() -> date:
    return datetime.now(timezone.utc).date()


# ---------------------------------------------------------------------------
# YAML profile loading
# ---------------------------------------------------------------------------

def _read_yaml(path: Path) -> Any:
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError) as exc:
        raise QFSeedError(f'{path}: invalid YAML: {exc}') from exc
    return {} if data is None else data


def _manifest_for_dir(directory: Path) -> Path | None:
    env_manifest = os.environ.get('QF_DB_MANIFEST')
    if env_manifest and Path(env_manifest).is_file():
        return Path(env_manifest)
    candidate = directory.parent / 'db' / 'manifest.yaml'
    if candidate.is_file():
        return candidate
    return None


def _profile_sources(directory: Path | None = None) -> dict[str, dict]:
    """Return ``{name: {doc, source, path}}`` from files + manifest seeds."""
    folder = Path(directory).resolve() if directory else default_seed_dir()
    sources: dict[str, dict] = {}
    if folder.is_dir():
        for path in sorted(list(folder.glob('*.yaml')) + list(folder.glob('*.yml'))):
            if path.name.startswith('_'):
                continue
            stem = path.stem
            if not PROFILE_NAME_RE.fullmatch(stem):
                raise QFSeedError(
                    f'{path}: profile filename must match {PROFILE_NAME_RE.pattern}')
            doc = _read_yaml(path)
            if not isinstance(doc, dict):
                raise QFSeedError(f'{path}: profile must be a mapping')
            declared = doc.get('profile', doc.get('name'))
            if declared is not None and str(declared) != stem:
                raise QFSeedError(
                    f'{path}: profile name {declared!r} does not match filename '
                    f'{stem!r}')
            if stem in sources:
                raise QFSeedError(f'{path}: duplicate profile {stem!r}')
            sources[stem] = {'doc': doc, 'source': str(path), 'path': path}
    manifest = _manifest_for_dir(folder)
    if manifest is not None:
        manifest_doc = _read_yaml(manifest)
        if not isinstance(manifest_doc, dict):
            raise QFSeedError(f'{manifest}: manifest must be a mapping')
        seeds = manifest_doc.get('seeds')
        if seeds is not None:
            if not isinstance(seeds, dict):
                raise QFSeedError(
                    f'{manifest}: seeds must be a mapping of profile -> definition')
            for name, raw in seeds.items():
                name = str(name)
                if not PROFILE_NAME_RE.fullmatch(name):
                    raise QFSeedError(f'{manifest}: invalid seed profile name {name!r}')
                if name in sources:
                    raise QFSeedError(
                        f'{manifest}: seed profile {name!r} also exists as a file')
                if not isinstance(raw, dict):
                    raise QFSeedError(
                        f'{manifest}: seed profile {name!r} must be a mapping')
                doc = dict(raw)
                declared = doc.get('profile', doc.get('name'))
                if declared is not None and str(declared) != name:
                    raise QFSeedError(
                        f'{manifest}: seed profile {name!r} declares '
                        f'{declared!r} as its name')
                sources[name] = {
                    'doc': doc, 'source': f'{manifest}#seeds.{name}', 'path': manifest,
                }
    return sources


def list_profiles(directory: str | Path | None = None) -> list[dict]:
    """List available seed profiles (including broken files, flagged)."""
    try:
        sources = _profile_sources(Path(directory) if directory else None)
    except QFSeedError:
        raise
    rows = []
    for name, entry in sorted(sources.items()):
        doc = entry['doc']
        records = doc.get('records')
        count = len(records) if isinstance(records, (list, dict)) else 0
        rows.append({
            'name': name,
            'description': doc.get('description', '') or '',
            'records': count,
            'seed': doc.get('seed'),
            'extends': doc.get('extends'),
            'dev_only': bool(doc.get('dev_only')),
            'source': entry['source'],
            'ok': True,
        })
    return rows


def profile_exists(name: str, directory: str | Path | None = None) -> bool:
    if not name or not PROFILE_NAME_RE.fullmatch(name):
        return False
    try:
        return name in _profile_sources(Path(directory) if directory else None)
    except QFSeedError:
        return False


def _load_chain(name: str, directory: Path | None,
                stack: tuple[str, ...] = ()) -> list[dict]:
    if not name or not PROFILE_NAME_RE.fullmatch(name):
        raise QFSeedError(f'invalid profile name {name!r}')
    if name in stack:
        cycle = ' -> '.join(stack + (name,))
        raise QFSeedError(f'profile extends cycle: {cycle}')
    sources = _profile_sources(directory)
    if name not in sources:
        available = ', '.join(sorted(sources)) or '(none)'
        raise QFSeedError(
            f'seed profile {name!r} not found; available: {available}')
    entry = sources[name]
    doc = entry['doc']
    if not isinstance(doc, dict):
        raise QFSeedError(f'{entry["source"]}: profile must be a mapping')
    unknown = set(doc) - PROFILE_KEYS
    if unknown:
        raise QFSeedError(
            f'{entry["source"]}: unknown profile key(s) {sorted(unknown)}')
    extends = doc.get('extends')
    if extends in (None, '', []):
        parents: list[str] = []
    elif isinstance(extends, str):
        parents = [extends]
    elif isinstance(extends, list) and all(isinstance(item, str) for item in extends):
        parents = list(extends)
    else:
        raise QFSeedError(
            f'{entry["source"]}: extends must be a profile name or list of names')
    chain: list[dict] = []
    seen: set[str] = set()
    for parent in parents:
        for item in _load_chain(parent, directory, stack + (name,)):
            if item['name'] not in seen:
                chain.append(item)
                seen.add(item['name'])
    chain.append({'name': name, 'doc': doc, 'source': entry['source']})
    return chain


# ---------------------------------------------------------------------------
# Schema / model resolution
# ---------------------------------------------------------------------------

def _load_schema(schema=None, manifest=None, directory=None):
    from hms.services import qf_schema
    if schema is not None:
        return schema
    if manifest is None and directory is not None:
        candidate = Path(directory).resolve().parent / 'db' / 'manifest.yaml'
        if candidate.is_file():
            manifest = candidate
    if manifest is not None:
        return qf_schema.load_schema(manifest)
    return qf_schema.load_schema()


def _metadata(schema):
    from hms.services import qf_schema
    return qf_schema.build_metadata(schema)


def _camel_to_snake(name: str) -> str:
    first = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', first).lower()


def _orm_table_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    try:
        from hms.services import qf_models
        for name, cls in (qf_models.MODELS or {}).items():
            table = getattr(cls, '__tablename__', None)
            if table:
                mapping[name] = table
    except Exception:
        pass
    try:
        import hms.models as core_models
        for name, cls in vars(core_models).items():
            table = getattr(cls, '__tablename__', None)
            if isinstance(table, str):
                mapping.setdefault(name, table)
    except Exception:
        pass
    return mapping


def resolve_model_table(model_name: Any, schema: dict) -> str | None:
    name = str(model_name or '').strip()
    if not name:
        return None
    if name in schema:
        return name
    lower = {table.lower(): table for table in schema}
    if name.lower() in lower:
        return lower[name.lower()]
    mapped = _orm_table_map().get(name)
    if mapped and mapped in schema:
        return mapped
    snake = _camel_to_snake(name)
    candidates = [snake, f'{snake}s']
    if snake.endswith('y'):
        candidates.append(f'{snake[:-1]}ies')
    if snake.endswith('s'):
        candidates.append(snake[:-1])
    for candidate in candidates:
        if candidate in schema:
            return candidate
        if candidate.lower() in lower:
            return lower[candidate.lower()]
    return None


def _primary_key(spec) -> str | None:
    for column in spec.columns.values():
        if column.primary_key:
            return column.name
    if 'id' in spec.columns:
        return 'id'
    return None


def _foreign_keys_for(spec, column: str) -> list:
    return [fk for fk in spec.foreign_keys
            if len(fk.columns) == 1 and fk.columns[0] == column]


def _resolve_field(table: str, spec, schema: dict, field_name: str) -> tuple[str, dict | None]:
    """Resolve a declarative field name to a column (+ virtual FK metadata)."""
    if field_name in spec.columns:
        return field_name, None
    if field_name == 'password' and 'password_hash' in spec.columns:
        return 'password_hash', {'password': True}
    candidate = f'{field_name}_id'
    if candidate in spec.columns:
        fks = _foreign_keys_for(spec, candidate)
        if fks and fks[0].target_table in schema:
            return candidate, {
                'virtual_fk': fks[0].target_table,
                'target_column': fks[0].target_column,
            }
    raise QFSeedError(
        f'table {table!r} has no column {field_name!r}'
        + (f' (or relation column {candidate!r})' if candidate in spec.columns else ''))


def _known_permissions() -> set[str] | None:
    try:
        from hms.services import qf_connectors
        if not qf_connectors.LOADED_PACKS:
            try:
                qf_connectors.load_packs()
            except Exception:
                pass
        from hms.services.qf_permission_catalog import ALL_PERMISSIONS
        return set(ALL_PERMISSIONS)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Value directives
# ---------------------------------------------------------------------------

def _is_directive(value: Any) -> bool:
    return isinstance(value, dict) and any(key in DIRECTIVE_KEYS for key in value)


def _parse_duration(value: Any, *, allow_clock: bool = False) -> tuple[str, int]:
    if isinstance(value, bool):
        raise QFSeedError(f'invalid relative duration {value!r}')
    if isinstance(value, (int, float)):
        unit = 'h' if allow_clock else 'd'
        return unit, int(value)
    if not isinstance(value, str):
        raise QFSeedError(f'invalid relative duration {value!r}')
    text_value = value.strip()
    try:
        return ('h' if allow_clock else 'd'), int(text_value)
    except ValueError:
        pass
    match = re.fullmatch(r'([+-]?\d+)\s*([A-Za-z]+)', text_value)
    if not match:
        raise QFSeedError(
            f'invalid relative duration {value!r}; use e.g. "+3d", "-2d", 3')
    amount = int(match.group(1))
    unit = match.group(2).lower()
    allowed = ('s', 'm', 'h', 'd', 'w') if allow_clock else ('d', 'w', 'm', 'y')
    if unit not in allowed:
        raise QFSeedError(
            f'unsupported time unit {unit!r} in {value!r}; use {allowed}')
    return unit, amount


def _add_months(day: date, months: int) -> date:
    year = day.year + (day.month - 1 + months) // 12
    month = (day.month - 1 + months) % 12 + 1
    import calendar
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def _apply_duration(base: date | datetime, unit: str, amount: int,
                    *, clock: bool = False):
    if clock:
        if not isinstance(base, datetime):
            base = datetime.combine(base, time.min)
        return base + timedelta(
            seconds=amount if unit == 's' else 0,
            minutes=amount if unit == 'm' else 0,
            hours=amount if unit == 'h' else 0,
            days=amount if unit == 'd' else 0,
            weeks=amount if unit == 'w' else 0,
        )
    day = base.date() if isinstance(base, datetime) else base
    if unit == 'd':
        return day + timedelta(days=amount)
    if unit == 'w':
        return day + timedelta(weeks=amount)
    if unit == 'm':
        return _add_months(day, amount)
    if unit == 'y':
        return _add_months(day, amount * 12)
    raise QFSeedError(f'unsupported date unit {unit!r}')


_RELATIVE_STRING_RE = re.compile(
    r'^(?P<base>today|now)(?:(?P<sign>[+-])\s*(?P<amount>\d+)\s*(?P<unit>[smhdwMy]))?$')


def _parse_relative_string(value: Any, today: date):
    """Resolve documented string shorthands such as ``today+3d``.

    Returns a ``date`` for ``today`` forms, a naive UTC ``datetime`` for
    ``now`` forms, or ``None`` when the string is not a relative date.
    """
    if not isinstance(value, str):
        return None
    match = _RELATIVE_STRING_RE.fullmatch(value.strip())
    if not match:
        return None
    base_name = match.group('base')
    clock = base_name == 'now'
    if clock:
        base = datetime.now(timezone.utc).replace(tzinfo=None)
    else:
        base = today
    amount_text = match.group('amount')
    if not amount_text:
        return base
    amount = int(amount_text)
    if match.group('sign') == '-':
        amount = -amount
    unit = match.group('unit')
    if unit == 'M':
        unit = 'm'
    if clock and unit in ('m',):
        # In clock mode `m` is minutes; use `M` for calendar months.
        return _apply_duration(base, 'm', amount, clock=True)
    if unit == 'y':
        return _apply_duration(base, 'y', amount, clock=False)
    if unit == 'm':
        return _apply_duration(base, 'm', amount, clock=False)
    return _apply_duration(base, unit, amount, clock=clock)


def _resolve_relative_date(directive_key: str, value: Any, today: date):
    shorthand = _parse_relative_string(value, today)
    if shorthand is not None:
        return shorthand
    clock = directive_key in ('now', 'timestamp')
    base = datetime.combine(today, time.min) if clock else today
    if clock and directive_key == 'now':
        # Keep `{now: ...}` deterministic relative to the supplied day plus
        # the actual UTC clock time only when no offset is provided.
        base = datetime.now(timezone.utc).replace(tzinfo=None)
    negative = directive_key == 'days_ago'
    if isinstance(value, dict):
        offset = value.get('offset')
        if offset is not None:
            unit, amount = _parse_duration(offset, allow_clock=clock)
            return _apply_duration(base, unit, -amount if negative else amount,
                                   clock=clock)
        total_unit = None
        total_amount = 0
        for unit_name in ('years', 'months', 'weeks', 'days', 'hours', 'minutes'):
            if unit_name in value:
                amount = value[unit_name]
                if isinstance(amount, bool) or not isinstance(amount, int):
                    raise QFSeedError(f'invalid duration {unit_name}: {amount!r}')
                if negative:
                    amount = -amount
                if unit_name == 'years':
                    base = _apply_duration(base, 'y', amount, clock=False)
                elif unit_name == 'months':
                    base = _apply_duration(base, 'm', amount, clock=False)
                elif unit_name == 'weeks':
                    base = _apply_duration(base, 'w', amount, clock=False)
                elif unit_name == 'days':
                    base = _apply_duration(base, 'd', amount, clock=clock)
                elif unit_name == 'hours' and clock:
                    base = _apply_duration(base, 'h', amount, clock=True)
                elif unit_name == 'minutes' and clock:
                    base = _apply_duration(base, 'm', amount, clock=True)
                else:
                    raise QFSeedError(
                        f'{unit_name!r} is not valid for {directive_key!r}')
                total_unit = unit_name
        if total_unit is not None:
            return base
        raise QFSeedError(
            f'invalid {directive_key!r} directive mapping {value!r}')
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value.strip()):
        try:
            parsed = date.fromisoformat(value.strip())
        except ValueError as exc:
            raise QFSeedError(f'invalid ISO date {value!r}') from exc
        if clock:
            return datetime.combine(parsed, time.min)
        return parsed
    if negative:
        value = -value if isinstance(value, (int, float)) and not isinstance(value, bool) else (
            f'-{value}' if isinstance(value, str) and not value.startswith('-') else value)
    unit, amount = _parse_duration(value, allow_clock=clock)
    if clock and unit == 'm':  # ambiguous; clock mode uses minutes
        return _apply_duration(base, 'm', amount, clock=True)
    return _apply_duration(base, unit, amount, clock=clock)


_RAND_CALL_RE = re.compile(r'^\$rand\.(int|float|choice|bool)\((.*)\)$')


def _validate_rand_spec(spec: Any) -> None:
    if isinstance(spec, list):
        if not spec:
            raise QFSeedError('rand choice list must not be empty')
        return
    if isinstance(spec, str):
        text_value = spec.strip()
        if text_value in ('bool', 'uuid', 'token'):
            return
        match = _RAND_CALL_RE.fullmatch(text_value)
        if not match:
            raise QFSeedError(
                f'invalid rand directive {spec!r}; use a mapping or $rand.int(a,b)')
        kind, args = match.group(1), [part.strip() for part in match.group(2).split(',') if part.strip()]
        if kind in ('int', 'float'):
            if len(args) != 2:
                raise QFSeedError(f'$rand.{kind} needs two numeric arguments')
            try:
                low, high = float(args[0]), float(args[1])
            except ValueError as exc:
                raise QFSeedError(f'invalid $rand.{kind} arguments') from exc
            if low > high:
                raise QFSeedError(f'$rand.{kind} minimum exceeds maximum')
        elif kind == 'choice':
            if not args:
                raise QFSeedError('$rand.choice needs at least one choice')
        return
    if not isinstance(spec, dict):
        raise QFSeedError(f'invalid rand directive {spec!r}')
    if 'choices' in spec or 'choice' in spec or 'from' in spec:
        choices = spec.get('choices', spec.get('choice', spec.get('from')))
        if not isinstance(choices, list) or not choices:
            raise QFSeedError('rand choices must be a non-empty list')
        return
    if 'int' in spec:
        bounds = spec['int']
        _validate_bounds(bounds, 'int')
        return
    if 'float' in spec:
        _validate_bounds(spec['float'], 'float')
        return
    if 'string' in spec or 'token' in spec:
        value = spec.get('string', spec.get('token'))
        if isinstance(value, bool):
            raise QFSeedError('rand string length must be a positive integer')
        return
    if 'bool' in spec or 'uuid' in spec:
        return
    raise QFSeedError(f'unsupported rand directive keys {sorted(spec)}')


def _validate_bounds(bounds: Any, kind: str) -> None:
    if isinstance(bounds, dict):
        low, high = bounds.get('min'), bounds.get('max')
    elif isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        low, high = bounds
    else:
        raise QFSeedError(
            f'rand {kind} needs [min, max] or {{min, max}}, got {bounds!r}')
    if isinstance(low, bool) or isinstance(high, bool):
        raise QFSeedError(f'rand {kind} bounds must be numbers')
    if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
        raise QFSeedError(f'rand {kind} bounds must be numbers')
    if low > high:
        raise QFSeedError(f'rand {kind} minimum exceeds maximum')


def _eval_rand(spec: Any, rng: random.Random):
    if isinstance(spec, list):
        return rng.choice(spec)
    if isinstance(spec, str):
        text_value = spec.strip()
        if text_value == 'bool':
            return rng.choice([True, False])
        if text_value == 'uuid':
            return f'{rng.getrandbits(128):032x}'
        if text_value == 'token':
            return f'{rng.getrandbits(64):016x}'
        match = _RAND_CALL_RE.fullmatch(text_value)
        if not match:
            raise QFSeedError(f'invalid rand directive {spec!r}')
        kind, raw_args = match.group(1), [
            part.strip() for part in match.group(2).split(',') if part.strip()]
        if kind == 'int':
            return rng.randint(int(float(raw_args[0])), int(float(raw_args[1])))
        if kind == 'float':
            return rng.uniform(float(raw_args[0]), float(raw_args[1]))
        if kind == 'choice':
            return rng.choice(raw_args)
        if kind == 'bool':
            return rng.choice([True, False])
        raise QFSeedError(f'unsupported rand call {text_value!r}')
    if isinstance(spec, dict):
        if 'choices' in spec or 'choice' in spec or 'from' in spec:
            choices = spec.get('choices', spec.get('choice', spec.get('from')))
            value = rng.choice(list(choices))
        elif 'int' in spec:
            bounds = spec['int']
            low, high = ((bounds.get('min'), bounds.get('max'))
                         if isinstance(bounds, dict) else bounds)
            value = rng.randint(int(low), int(high))
        elif 'float' in spec:
            bounds = spec['float']
            low, high = ((bounds.get('min'), bounds.get('max'))
                         if isinstance(bounds, dict) else bounds)
            value = rng.uniform(float(low), float(high))
            if spec.get('round') is not None:
                value = round(value, int(spec['round']))
        elif 'bool' in spec:
            value = rng.choice([True, False])
        elif 'uuid' in spec:
            value = f'{rng.getrandbits(128):032x}'
        elif 'string' in spec or 'token' in spec:
            raw = spec.get('string', spec.get('token'))
            length = int(raw if isinstance(raw, int) else
                         (raw.get('length', 8) if isinstance(raw, dict) else 8))
            charset = (raw.get('charset') if isinstance(raw, dict) else None) \
                or 'abcdefghijklmnopqrstuvwxyz0123456789'
            value = ''.join(rng.choice(charset) for _ in range(max(1, length)))
        else:
            raise QFSeedError(f'unsupported rand directive keys {sorted(spec)}')
        prefix = spec.get('prefix', '')
        suffix = spec.get('suffix', '')
        if prefix or suffix:
            value = f'{prefix}{value}{suffix}'
        return value
    raise QFSeedError(f'invalid rand directive {spec!r}')


def _validate_expression(expr: Any) -> None:
    if expr is None or isinstance(expr, bool):
        return
    if not isinstance(expr, str) or not expr.strip():
        raise QFSeedError('expression must be a non-empty string')
    try:
        tree = ast.parse(expr.strip(), mode='eval')
    except SyntaxError as exc:
        raise QFSeedError(f'invalid expression {expr!r}: {exc.msg}') from exc
    from hms.services.qf_language import _ALLOWED_NODES, EXPRESSION_FUNCTIONS
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise QFSeedError(
                f'expression {expr!r} uses unsupported syntax '
                f'{type(node).__name__}')
        if isinstance(node, ast.Attribute) and node.attr.startswith('_'):
            raise QFSeedError(
                f'expression {expr!r} may not access private attribute '
                f'{node.attr!r}')
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise QFSeedError(
                    f'expression {expr!r} has an unsupported call; only '
                    'documented named functions are allowed')
            if node.func.id not in EXPRESSION_FUNCTIONS:
                raise QFSeedError(
                    f'expression {expr!r} calls unknown function '
                    f'{node.func.id!r}')


def _validate_ref_string(value: str) -> tuple[str, str] | None:
    match = STRING_REF_RE.fullmatch(value.strip())
    if match:
        return match.group(1), match.group(2) or 'id'
    return None


def _validate_value(value: Any, *, aliases: set[str], field: str,
                    schema: dict, today: date) -> str | None:
    """Validate a field value directive; return referenced alias if any."""
    if isinstance(value, str):
        ref = _validate_ref_string(value)
        if ref:
            if ref[0] not in aliases:
                raise QFSeedError(
                    f'{field}: reference to unknown alias {ref[0]!r}')
            return ref[0]
        if _parse_relative_string(value, today) is not None:
            # Validate the duration/unit eagerly so malformed shorthands fail
            # during planning instead of silently becoming literal text.
            return None
        if re.match(r'^(?:today|now)[+-]', value.strip()):
            raise QFSeedError(
                f'{field}: invalid relative date shorthand {value!r}')
        return None
    if isinstance(value, list):
        for item in value:
            _validate_value(item, aliases=aliases, field=field,
                            schema=schema, today=today)
        return None
    if isinstance(value, dict):
        if not _is_directive(value):
            for item in value.values():
                _validate_value(item, aliases=aliases, field=field,
                                schema=schema, today=today)
            return None
        keys = set(value) & DIRECTIVE_KEYS
        if len(keys) > 1 and not (keys <= {'ref', '$ref'}):
            raise QFSeedError(f'{field}: combine only one directive per mapping')
        for key in ('ref', '$ref'):
            if key in value:
                target = value[key]
                if isinstance(target, dict):
                    target_alias = target.get('alias') or target.get('ref')
                    target_field = target.get('field', 'id')
                elif isinstance(target, str):
                    parts = target.split('.')
                    target_alias = parts[0]
                    target_field = parts[1] if len(parts) > 1 else 'id'
                else:
                    raise QFSeedError(f'{field}: invalid ref directive {value!r}')
                if not isinstance(target_alias, str) or not target_alias:
                    raise QFSeedError(f'{field}: ref alias must be a string')
                if not isinstance(target_field, str) or not FIELD_RE.fullmatch(target_field):
                    raise QFSeedError(f'{field}: invalid ref field {target_field!r}')
                if target_alias not in aliases:
                    raise QFSeedError(
                        f'{field}: reference to unknown alias {target_alias!r}')
                return target_alias
        if 'expr' in value:
            _validate_expression(value['expr'])
            return None
        for key in ('today', 'date', 'days', 'days_ago', 'now', 'timestamp'):
            if key in value:
                _resolve_relative_date(key, value[key], today)
                return None
        if 'rand' in value or '$rand' in value:
            _validate_rand_spec(value.get('rand', value.get('$rand')))
            return None
        if 'password' in value:
            raw = value['password']
            if isinstance(raw, dict):
                raw = raw.get('value')
            if not isinstance(raw, str) or not raw:
                raise QFSeedError(f'{field}: password directive needs a string')
            return None
        if 'template' in value:
            template = value['template']
            if isinstance(template, dict):
                template = template.get('template')
            if not isinstance(template, str):
                raise QFSeedError(f'{field}: template directive needs a string')
            for token in re.findall(r'\{([^{}]+)\}', template):
                key = token.strip()
                alias = key.split('.')[0]
                field_name = key.split('.')[1] if '.' in key else None
                if alias in aliases:
                    if not field_name or not FIELD_RE.fullmatch(field_name):
                        raise QFSeedError(
                            f'{field}: template placeholder {{{key}}} must '
                            'read a field from its alias')
                elif alias not in ('seed', 'today', 'today_iso', 'tenant_key',
                                   'params'):
                    raise QFSeedError(
                        f'{field}: template placeholder {{{key}}} has unknown '
                        'prefix')
            return None
    return None


def _hash_password(password: str, seed: int, alias: str | None,
                   field: str, index: int) -> str:
    """Deterministic dev-only password hash accepted by werkzeug.

    Profiles that seed passwords are dev-only and refused in production unless
    explicitly allowed; deterministic salt keeps fixture databases identical
    across runs with the same seed.
    """
    salt = hashlib.sha256(
        f'qf-seed:{seed}:{alias or index}:{field}'.encode('utf-8')
    ).hexdigest()[:16]
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'),
                                 salt.encode('utf-8'), 260000)
    return f'pbkdf2:sha256:260000${salt}${digest.hex()}'


def _rng_for(seed: int, alias: str | None, field: str, index: int) -> random.Random:
    token = f'{seed}:{alias or index}:{field}'.encode('utf-8')
    value = int.from_bytes(hashlib.sha256(token).digest()[:8], 'big')
    return random.Random(value)


# ---------------------------------------------------------------------------
# Plan construction / validation
# ---------------------------------------------------------------------------

def _normalise_records(doc: dict, source: str) -> list[dict]:
    records = doc.get('records')
    if records is None:
        return []
    if isinstance(records, dict):
        result = []
        for alias, spec in records.items():
            if not isinstance(spec, dict):
                raise QFSeedError(
                    f'{source}: record {alias!r} must be a mapping')
            record = dict(spec)
            record.setdefault('alias', str(alias))
            result.append(record)
        return result
    if not isinstance(records, list):
        raise QFSeedError(f'{source}: records must be a list or mapping')
    return list(records)


def _collect_refs(value: Any, aliases: set[str], refs: set[str]) -> None:
    if isinstance(value, str):
        ref = _validate_ref_string(value)
        if ref and ref[0] in aliases:
            refs.add(ref[0])
        return
    if isinstance(value, list):
        for item in value:
            _collect_refs(item, aliases, refs)
        return
    if isinstance(value, dict):
        if _is_directive(value):
            for key in ('ref', '$ref'):
                if key in value:
                    target = value[key]
                    if isinstance(target, dict):
                        target_alias = target.get('alias') or target.get('ref')
                    else:
                        target_alias = str(target).split('.')[0]
                    if target_alias in aliases:
                        refs.add(target_alias)
            if 'expr' in value and isinstance(value['expr'], str):
                try:
                    tree = ast.parse(value['expr'].strip(), mode='eval')
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Name) and node.id in aliases:
                            refs.add(node.id)
                except SyntaxError:
                    pass
            if 'template' in value:
                raw = value['template']
                template = raw.get('template') if isinstance(raw, dict) else raw
                if isinstance(template, str):
                    for token in re.findall(r'\{([^{}]+)\}', template):
                        alias = token.strip().split('.')[0]
                        if alias in aliases:
                            refs.add(alias)
            for key, item in value.items():
                if key not in ('ref', '$ref'):
                    _collect_refs(item, aliases, refs)
        else:
            for item in value.values():
                _collect_refs(item, aliases, refs)


def _topo_order(records: list[dict], aliases: set[str]) -> list[dict]:
    by_alias = {rec['alias']: rec for rec in records if rec.get('alias')}
    deps: dict[str, set[str]] = {}
    for index, rec in enumerate(records):
        refs: set[str] = set()
        _collect_refs(rec.get('fields', rec.get('values')), aliases, refs)
        _collect_refs(rec.get('key', rec.get('where', rec.get('upsert_key'))),
                      aliases, refs)
        deps[f'#{index}'] = set()
        for ref_alias in refs:
            target = by_alias.get(ref_alias)
            if target is not None:
                if target is rec:
                    raise QFSeedError(
                        f'record {rec.get("alias")!r} cannot reference itself')
                deps[f'#{index}'].add(f'#{records.index(target)}')
    ordered: list[dict] = []
    state: dict[str, int] = {}

    def visit(node: str):
        if state.get(node) == 1:
            raise QFSeedError('seed record reference cycle detected')
        if state.get(node) == 2:
            return
        state[node] = 1
        for dep in sorted(deps.get(node, ())):
            visit(dep)
        state[node] = 2
        ordered.append(records[int(node[1:])])

    for index in range(len(records)):
        visit(f'#{index}')
    return ordered


def build_plan(name: str, *, directory: str | Path | None = None,
               schema=None, manifest=None, today: date | None = None) -> dict:
    """Load, validate and compile a profile chain into an ordered plan."""
    today = today or _utc_today()
    schema = _load_schema(schema=schema, manifest=manifest, directory=directory)
    chain = _load_chain(name, Path(directory) if directory else None)
    errors: list[str] = []
    warnings: list[str] = []
    records: list[dict] = []
    default_seed = 0
    params: dict = {}
    dev_only = False
    profile_permission = None
    seen_aliases: set[str] = set()
    for item in chain:
        doc = item['doc']
        source = item['source']
        if doc.get('seed') is not None:
            if isinstance(doc['seed'], bool) or not isinstance(doc['seed'], int):
                errors.append(f'{source}: seed must be an integer')
            else:
                default_seed = doc['seed']
        if not isinstance(doc.get('params') or {}, dict):
            errors.append(f'{source}: params must be a mapping')
        else:
            params.update(doc.get('params') or {})
        if doc.get('dev_only'):
            dev_only = True
        if doc.get('permission') is not None:
            perm = doc.get('permission')
            if not isinstance(perm, str) or not perm:
                errors.append(f'{source}: permission must be a non-empty string')
            else:
                known = _known_permissions()
                if known is not None and perm not in known:
                    errors.append(
                        f'{source}: unknown permission {perm!r} (profile gate)')
                profile_permission = perm
        try:
            own_records = _normalise_records(doc, source)
        except QFSeedError as exc:
            errors.append(str(exc))
            continue
        for index, raw in enumerate(own_records):
            where = f'{source}:record#{index + 1}'
            if not isinstance(raw, dict):
                errors.append(f'{where}: record must be a mapping')
                continue
            unknown = set(raw) - RECORD_KEYS
            if unknown:
                errors.append(f'{where}: unknown record key(s) {sorted(unknown)}')
            raw = dict(raw)
            alias = raw.get('alias')
            if alias is not None:
                alias = str(alias)
                if not ALIAS_RE.fullmatch(alias):
                    errors.append(
                        f'{where}: alias {alias!r} must be a valid identifier')
                elif alias in seen_aliases:
                    errors.append(f'{where}: duplicate alias {alias!r}')
                else:
                    seen_aliases.add(alias)
            model = raw.get('model', raw.get('table'))
            if not model:
                errors.append(f'{where}: model is required')
                continue
            table = resolve_model_table(model, schema)
            if table is None:
                errors.append(f'{where}: unknown model/table {model!r}')
                continue
            spec = schema[table]
            pk = _primary_key(spec)
            fields = raw.get('fields', raw.get('values'))
            if not isinstance(fields, dict) or not fields:
                errors.append(f'{where}: fields must be a non-empty mapping')
                fields = {}
            key_spec = raw.get('key', raw.get('where', raw.get('upsert_key')))
            norm_key = None
            if key_spec is None:
                errors.append(f'{where}: key/where is required for idempotent upsert')
            elif isinstance(key_spec, str):
                if not FIELD_RE.fullmatch(key_spec):
                    errors.append(f'{where}: invalid key field {key_spec!r}')
                else:
                    norm_key = [key_spec]
            elif isinstance(key_spec, list):
                if not key_spec or not all(isinstance(k, str) and FIELD_RE.fullmatch(k)
                                           for k in key_spec):
                    errors.append(f'{where}: key list must contain field names')
                else:
                    norm_key = list(key_spec)
            elif isinstance(key_spec, dict):
                if not key_spec:
                    errors.append(f'{where}: key mapping must not be empty')
                else:
                    norm_key = dict(key_spec)
            else:
                errors.append(f'{where}: key must be a field, list or mapping')
            when = raw.get('when')
            if when not in (None, True, False):
                try:
                    _validate_expression(when)
                except QFSeedError as exc:
                    errors.append(f'{where}: when: {exc}')
            update_flag = raw.get('update', True)
            if not isinstance(update_flag, bool):
                errors.append(f'{where}: update must be true/false')
            create_only = raw.get('create_only') or []
            if not isinstance(create_only, list) or not all(
                    isinstance(item, str) for item in create_only):
                errors.append(f'{where}: create_only must be a list of fields')
                create_only = []
            permission = raw.get('permission')
            if permission is not None:
                if not isinstance(permission, str) or not permission:
                    errors.append(f'{where}: permission must be a non-empty string')
                else:
                    known = _known_permissions()
                    if known is not None and permission not in known:
                        errors.append(f'{where}: unknown permission {permission!r}')
            records.append({
                'profile': item['name'], 'source': source, 'index': index,
                'alias': alias, 'model': model, 'table': table, 'pk': pk,
                'fields': fields, 'key': norm_key, 'when': when,
                'update': update_flag, 'create_only': create_only,
                'permission': permission, 'spec': spec,
            })
    alias_list = sorted(seen_aliases)
    # Validate every record now that all aliases in the chain are known.
    for rec in records:
        where = (f'{rec["source"]}:record#{rec["index"] + 1}'
                 + (f' ({rec["alias"]})' if rec['alias'] else ''))
        spec = rec['spec']
        table = rec['table']
        fields = rec['fields']
        field_map: dict[str, dict] = {}
        column_sources: dict[str, str] = {}
        try:
            for field_name, value in fields.items():
                if not isinstance(field_name, str) or not FIELD_RE.fullmatch(field_name):
                    raise QFSeedError(f'invalid field name {field_name!r}')
                column, virtual = _resolve_field(table, spec, schema, field_name)
                if column in column_sources and column_sources[column] != field_name:
                    raise QFSeedError(
                        f'fields {column_sources[column]!r} and {field_name!r} '
                        f'both map to column {column!r}')
                column_sources[column] = field_name
                field_map[field_name] = {'column': column, 'virtual': virtual}
                ref_alias = _validate_value(
                    value, aliases=seen_aliases, field=where, schema=schema,
                    today=today)
                if ref_alias is not None:
                    target_rec = next((r for r in records if r['alias'] == ref_alias), None)
                    if target_rec is not None:
                        fks = _foreign_keys_for(spec, column)
                        if fks and virtual is None:
                            fk = fks[0]
                            if (target_rec['table'] != fk.target_table
                                    and target_rec['pk'] is not None):
                                errors.append(
                                    f'{where}: field {field_name!r} references '
                                    f'{ref_alias!r} ({target_rec["table"]}) but '
                                    f'FK expects {fk.target_table}')
                if isinstance(value, dict) and 'password' in value:
                    dev_only = True
                    if column != 'password_hash':
                        raise QFSeedError(
                            f'{where}: password directive requires a users-style '
                            'password_hash column')
                    if spec.columns[column].type.split('(')[0].lower() not in (
                            'string', 'text'):
                        raise QFSeedError(f'{where}: password_hash must be text')
            norm_key = rec['key']
            if isinstance(norm_key, dict):
                resolved_key: dict[str, str] = {}
                for key_field, key_value in norm_key.items():
                    if not isinstance(key_field, str) or not FIELD_RE.fullmatch(key_field):
                        raise QFSeedError(f'invalid key field {key_field!r}')
                    column, _ = _resolve_field(table, spec, schema, key_field)
                    resolved_key[column] = key_field
                    _validate_value(key_value, aliases=seen_aliases,
                                    field=f'{where}.key.{key_field}',
                                    schema=schema, today=today)
                rec['key_map'] = resolved_key
                rec['key_fields'] = list(resolved_key.values())
            else:
                resolved_key = {}
                for key_field in norm_key or []:
                    if key_field not in fields:
                        raise QFSeedError(
                            f'{where}: key field {key_field!r} is missing from fields')
                    column, _ = _resolve_field(table, spec, schema, key_field)
                    resolved_key[column] = key_field
                rec['key_map'] = resolved_key
                rec['key_fields'] = list(norm_key or [])
                if isinstance(rec['key'], dict):
                    pass
            rec['key_columns'] = list(resolved_key.keys())
            rec['field_map'] = field_map
            create_cols = []
            for name in rec['create_only']:
                column, _ = _resolve_field(table, spec, schema, name)
                create_cols.append(column)
            rec['create_only_columns'] = create_cols
            # Role permission guards validate against the permission catalogue.
            if table == 'roles' and isinstance(fields.get('permissions'), dict) \
                    and not _is_directive(fields['permissions']):
                known = _known_permissions()
                if known is not None:
                    bad = sorted(set(fields['permissions']) - known)
                    if bad:
                        raise QFSeedError(
                            f'{where}: unknown role permission(s) {bad}')
        except QFSeedError as exc:
            message = str(exc)
            if not message.startswith(where):
                message = f'{where}: {message}'
            errors.append(message)
    ordered_records: list[dict] = []
    if not errors:
        try:
            ordered_records = _topo_order(records, seen_aliases)
        except QFSeedError as exc:
            errors.append(str(exc))
    else:
        ordered_records = records
    return {
        'ok': not errors,
        'name': name,
        'chain': [item['name'] for item in chain],
        'seed': default_seed,
        'params': params,
        'dev_only': dev_only,
        'profile_permission': profile_permission,
        'records': ordered_records,
        'errors': errors,
        'warnings': warnings,
    }


def validate_profile(name: str, *, directory: str | Path | None = None,
                     schema=None, manifest=None,
                     today: date | None = None) -> dict:
    try:
        plan = build_plan(name, directory=directory, schema=schema,
                          manifest=manifest, today=today)
    except QFSeedError as exc:
        return {'ok': False, 'profile': name, 'errors': [str(exc)],
                'warnings': [], 'records': 0, 'chain': []}
    return {
        'ok': plan['ok'], 'profile': name, 'errors': plan['errors'],
        'warnings': plan['warnings'], 'records': len(plan['records']),
        'chain': plan['chain'], 'seed': plan['seed'],
        'dev_only': plan['dev_only'],
    }


def validate_all(directory: str | Path | None = None, *, schema=None,
                 manifest=None, today: date | None = None) -> dict:
    try:
        rows = list_profiles(directory)
    except QFSeedError as exc:
        return {'ok': False, 'errors': [str(exc)], 'profiles': {}}
    errors: list[str] = []
    profiles: dict[str, dict] = {}
    for row in rows:
        result = validate_profile(row['name'], directory=directory,
                                  schema=schema, manifest=manifest, today=today)
        profiles[row['name']] = result
        for error in result['errors']:
            errors.append(f'{row["name"]}: {error}')
    return {'ok': not errors, 'errors': errors, 'profiles': profiles}


# ---------------------------------------------------------------------------
# Value resolution / run
# ---------------------------------------------------------------------------

def _alias_view(entry: dict | None) -> dict:
    if not entry:
        return {}
    view = dict(entry.get('values') or {})
    view.update({key: value for key, value in entry.items()
                 if key not in ('values', 'pk_value', 'table', 'pk_column')})
    return view


def _lookup_alias_field(aliases: dict, alias: str, field: str, *,
                       conn=None, metadata=None, context: str = ''):
    entry = aliases.get(alias)
    if entry is None:
        raise QFSeedError(
            f'{context}: alias {alias!r} is not available (record skipped or '
            'failed)')
    if field in (entry.get('values') or {}):
        return entry['values'][field]
    if field == entry.get('pk_column') or field == 'id':
        return entry.get('pk_value')
    # A non-field column can still be fetched from the persisted row.
    if conn is not None and metadata is not None and entry.get('pk_value') is not None:
        table = metadata.tables.get(entry['table'])
        if table is not None and field in table.c:
            row = conn.execute(
                select(table.c[field]).where(
                    table.c[entry['pk_column']] == entry['pk_value'])).first()
            if row is not None:
                return row[0]
    raise QFSeedError(
        f'{context}: alias {alias!r} has no field {field!r}')


def _resolve_directive(directive: dict, *, aliases: dict, params: dict,
                       seed: int, today: date, tenant_key: str, index: int,
                       alias: str | None, field: str, context: str,
                       conn=None, metadata=None, resolve_value=None):
    key = next(key for key in directive if key in DIRECTIVE_KEYS)
    raw = directive[key]
    if key in ('expr',):
        _validate_expression(raw)
        from hms.services.qf_language import safe_eval
        scope = {
            'params': params, 'seed': seed, 'today': today,
            'today_iso': today.isoformat(), 'tenant_key': tenant_key,
        }
        for name, entry in aliases.items():
            if ALIAS_RE.fullmatch(name):
                scope[name] = _alias_view(entry)
        try:
            return safe_eval(raw, scope)
        except Exception as exc:
            raise QFSeedError(f'{context}: expression failed: {exc}') from exc
    if key in ('ref', '$ref'):
        target = raw
        if isinstance(target, dict):
            target_alias = target.get('alias') or target.get('ref')
            target_field = target.get('field', 'id')
        else:
            parts = str(target).split('.')
            target_alias = parts[0]
            target_field = parts[1] if len(parts) > 1 else 'id'
        return _lookup_alias_field(
            aliases, target_alias, target_field, conn=conn, metadata=metadata,
            context=context)
    if key in ('today', 'date', 'days', 'days_ago', 'now', 'timestamp'):
        return _resolve_relative_date(key, raw, today)
    if key in ('rand', '$rand'):
        spec_value = raw
        if isinstance(spec_value, str):
            text_value = spec_value.strip()
            if text_value.startswith('$rand.'):
                spec_value = text_value
        rng = _rng_for(seed, alias, field, index)
        return _eval_rand(spec_value, rng)
    if key == 'password':
        password = raw.get('value') if isinstance(raw, dict) else raw
        return _hash_password(str(password), seed, alias, field, index)
    if key == 'template':
        template = raw.get('template') if isinstance(raw, dict) else raw
        return _render_template(str(template), aliases=aliases, params=params,
                                seed=seed, today=today, tenant_key=tenant_key,
                                context=context)
    raise QFSeedError(f'{context}: unsupported directive {key!r}')


def _render_template(template: str, *, aliases: dict, params: dict, seed: int,
                     today: date, tenant_key: str, context: str) -> str:
    values = {'seed': seed, 'today': today.isoformat(),
              'today_iso': today.isoformat(), 'tenant_key': tenant_key}
    for key, value in params.items():
        values[f'params.{key}'] = value
    for alias, entry in aliases.items():
        for key, value in _alias_view(entry).items():
            values[f'{alias}.{key}'] = value

    def replace(match):
        key = match.group(1).strip()
        if key not in values:
            raise QFSeedError(
                f'{context}: template placeholder {{{key}}} is not defined')
        return str(values[key])

    return re.sub(r'\{([^{}]+)\}', replace, template)


def _resolve_value(value: Any, *, aliases: dict, params: dict, seed: int,
                   today: date, tenant_key: str, index: int,
                   alias: str | None, field: str, context: str,
                   conn=None, metadata=None):
    if isinstance(value, str):
        ref = _validate_ref_string(value)
        if ref:
            return _lookup_alias_field(
                aliases, ref[0], ref[1], conn=conn, metadata=metadata,
                context=context)
        shorthand = _parse_relative_string(value, today)
        if shorthand is not None:
            return shorthand
        if re.match(r'^(?:today|now)[+-]', value.strip()):
            raise QFSeedError(
                f'{context}: invalid relative date shorthand {value!r}')
        return value
    if isinstance(value, list):
        return [_resolve_value(item, aliases=aliases, params=params, seed=seed,
                               today=today, tenant_key=tenant_key, index=index,
                               alias=alias, field=field, context=context,
                               conn=conn, metadata=metadata)
                for item in value]
    if isinstance(value, dict):
        if not _is_directive(value):
            return {key: _resolve_value(item, aliases=aliases, params=params,
                                        seed=seed, today=today,
                                        tenant_key=tenant_key, index=index,
                                        alias=alias, field=field,
                                        context=context, conn=conn,
                                        metadata=metadata)
                    for key, item in value.items()}
        return _resolve_directive(
            value, aliases=aliases, params=params, seed=seed, today=today,
            tenant_key=tenant_key, index=index, alias=alias, field=field,
            context=context, conn=conn, metadata=metadata)
    return value


def _coerce_value(column_spec, value: Any, context: str):
    base = column_spec.type.split('(')[0].strip().lower()
    if value is None:
        return None
    if base == 'date':
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value).strip()[:10])
        except ValueError as exc:
            raise QFSeedError(
                f'{context}: expected a date, got {value!r}') from exc
    if base in ('timestamp', 'datetime'):
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        if isinstance(value, date):
            return datetime.combine(value, time.min)
        text_value = str(value).strip().replace('T', ' ')
        if len(text_value) == 10:
            try:
                return datetime.combine(date.fromisoformat(text_value), time.min)
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(str(value).strip()).replace(tzinfo=None)
        except ValueError as exc:
            raise QFSeedError(
                f'{context}: expected a timestamp, got {value!r}') from exc
    if base == 'time':
        if isinstance(value, time):
            return value
        try:
            return time.fromisoformat(str(value).strip())
        except ValueError as exc:
            raise QFSeedError(f'{context}: expected a time, got {value!r}') from exc
    if base == 'boolean':
        if isinstance(value, bool):
            return value
        token = str(value).strip().lower()
        if token in ('1', 'true', 'yes', 'on'):
            return True
        if token in ('0', 'false', 'no', 'off', ''):
            return False
        raise QFSeedError(f'{context}: expected a boolean, got {value!r}')
    if base in ('integer', 'bigint'):
        if isinstance(value, bool):
            raise QFSeedError(f'{context}: expected an integer, got boolean')
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise QFSeedError(f'{context}: expected an integer, got {value!r}') from exc
    if base in ('float', 'numeric'):
        if isinstance(value, bool):
            raise QFSeedError(f'{context}: expected a number, got boolean')
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise QFSeedError(f'{context}: expected a number, got {value!r}') from exc
    if base == 'json':
        try:
            json.dumps(value)
        except (TypeError, ValueError) as exc:
            raise QFSeedError(f'{context}: value is not JSON serializable') from exc
        return value
    if base in ('string', 'text'):
        return str(value)
    return value


def _resolve_virtual(value: Any, virtual: dict, *, aliases: dict, params: dict,
                     seed: int, today: date, tenant_key: str, index: int,
                     alias: str | None, field: str, context: str,
                     conn, metadata) -> int | Any:
    """Resolve a virtual relation field to its FK value."""
    target_table = virtual.get('virtual_fk')
    target_column = virtual.get('target_column', 'id')
    ref = _validate_ref_string(str(value)) if isinstance(value, str) else None
    is_ref = _is_directive(value) and any(k in value for k in ('ref', '$ref'))
    if ref or is_ref:
        resolved = _resolve_value(value, aliases=aliases, params=params,
                                  seed=seed, today=today, tenant_key=tenant_key,
                                  index=index, alias=alias, field=field,
                                  context=context, conn=conn, metadata=metadata)
        return _coerce_value(_schema_column(metadata, target_table, target_column),
                             resolved, context)
    if isinstance(value, dict) and _is_directive(value):
        value = _resolve_value(value, aliases=aliases, params=params,
                               seed=seed, today=today, tenant_key=tenant_key,
                               index=index, alias=alias, field=field,
                               context=context, conn=conn, metadata=metadata)
    if value is None:
        return None
    table = metadata.tables.get(target_table)
    if table is None:
        raise QFSeedError(f'{context}: FK target table {target_table!r} is missing')
    if isinstance(value, bool):
        raise QFSeedError(f'{context}: invalid FK value {value!r}')
    if isinstance(value, int):
        return value
    for candidate in ('name', 'key', 'code', 'username', 'title', 'display_name',
                      'sku', 'slug', 'value'):
        if candidate in table.c:
            row = conn.execute(
                select(table.c[target_column]).where(table.c[candidate] == value)
            ).first()
            if row is not None:
                return row[0]
    raise QFSeedError(
        f'{context}: cannot resolve {value!r} in {target_table} '
        f'(no matching name/key/code/username)')


def _schema_column(metadata, table: str, column: str):
    table_meta = metadata.tables.get(table)
    if table_meta is not None and column in table_meta.c:
        col = table_meta.c[column]
        # Wrap type in a tiny adapter exposing the schema-style `.type` string.
        from types import SimpleNamespace
        return SimpleNamespace(type=str(col.type))
    from types import SimpleNamespace
    return SimpleNamespace(type='string')


def _ledger_ensure(engine) -> None:
    LEDGER.create(bind=engine, checkfirst=True)


def _ledger_rows(engine, *, project_key: str, tenant_key: str,
                 profile: str | None = None) -> list[dict]:
    try:
        with engine.connect() as conn:
            if not inspect(conn).has_table(LEDGER_TABLE):
                return []
            stmt = select(LEDGER).where(
                and_(LEDGER.c.project_key == project_key,
                     LEDGER.c.tenant_key == tenant_key))
            if profile is not None:
                stmt = stmt.where(LEDGER.c.profile == profile)
            return [dict(row._mapping) for row in conn.execute(stmt)]
    except OperationalError:
        return []


def _ledger_owns(conn, *, project_key: str, tenant_key: str,
                 table_name: str, row_id: str) -> bool:
    row = conn.execute(
        select(LEDGER.c.id).where(and_(
            LEDGER.c.project_key == project_key,
            LEDGER.c.tenant_key == tenant_key,
            LEDGER.c.table_name == table_name,
            LEDGER.c.row_id == str(row_id),
        ))).first()
    return row is not None


def _table_exists(conn, table_name: str) -> bool:
    return inspect(conn).has_table(table_name)


def _select_existing(conn, table, conditions: list):
    try:
        return conn.execute(select(table).where(and_(*conditions))).mappings().first()
    except OperationalError:
        return None


def run_profile(name: str, *, engine=None, schema=None, manifest=None,
                directory: str | Path | None = None, seed: int | None = None,
                dry_run: bool = False, project_key: str | None = None,
                tenant_key: str | None = None,
                allow_dev_users: bool | None = None,
                today: date | None = None, params: dict | None = None,
                actor=None) -> dict:
    """Apply a declarative seed profile idempotently.

    ``dry_run=True`` performs validation and read-only existence checks; it
    never creates tables/files, inserts, updates, deletes or ledger rows.
    """
    today = today or _utc_today()
    tenant_key = _tenant_key(tenant_key)
    project_key = project_key or default_project_key()
    plan = build_plan(name, directory=directory, schema=schema, manifest=manifest,
                      today=today)
    if not plan['ok']:
        raise QFSeedError(
            f'seed profile {name!r} is invalid:\n'
            + '\n'.join(f'  - {error}' for error in plan['errors']))
    schema = _load_schema(schema=schema, manifest=manifest, directory=directory)
    metadata = _metadata(schema)
    if seed is None:
        seed = plan['seed'] if plan['seed'] is not None else 0
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise QFSeedError('seed must be an integer')
    if plan['dev_only'] and not _dev_users_allowed(allow_dev_users):
        raise QFSeedError(
            'dev-only seed profile refused in production; pass '
            '--allow-dev-users (or QF_ALLOW_DEV_USERS=1) to opt in explicitly')
    if actor is not None and plan.get('profile_permission'):
        from hms.utils import has_permission
        if not has_permission(actor, plan['profile_permission']):
            raise QFSeedError(
                f'actor lacks permission {plan["profile_permission"]!r} for '
                f'seed profile {name!r}')
    if actor is not None:
        from hms.utils import has_permission
        for rec in plan['records']:
            if rec.get('permission') and not has_permission(actor, rec['permission']):
                raise QFSeedError(
                    f'record {rec.get("alias") or rec["index"]}: actor lacks '
                    f'permission {rec["permission"]!r}')
    merged_params = dict(plan['params'])
    merged_params.update(params or {})
    report = {
        'ok': True, 'profile': name, 'chain': plan['chain'], 'seed': seed,
        'dry_run': bool(dry_run), 'tenant_key': tenant_key,
        'project_key': project_key, 'created': 0, 'updated': 0,
        'skipped': 0, 'tables': {}, 'records': [],
        'dev_users_seeded': 0,
    }

    def table_counts(table: str) -> dict:
        return report['tables'].setdefault(
            table, {'created': 0, 'updated': 0, 'skipped': 0})

    def execute(conn):
        aliases: dict[str, dict] = {}
        synthetic_pk = 0
        for rec in plan['records']:
            table_name = rec['table']
            table = metadata.tables.get(table_name)
            if table is None:
                raise QFSeedError(
                    f'record {rec["alias"] or rec["index"]}: table '
                    f'{table_name!r} is missing from metadata')
            pk = rec['pk'] or 'id'
            context = (f'profile {name!r} record {rec["alias"] or rec["index"]}')
            alias_name = rec['alias']
            if rec.get('permission') and actor is not None:
                from hms.utils import has_permission
                if not has_permission(actor, rec['permission']):
                    raise QFSeedError(
                        f'{context}: actor lacks permission {rec["permission"]!r}')
            scope_aliases = {key: _alias_view(value) for key, value in aliases.items()}
            if rec.get('when') not in (None, True, False):
                from hms.services.qf_language import safe_eval
                scope = {'params': merged_params, 'seed': seed, 'today': today,
                         'today_iso': today.isoformat(), 'tenant_key': tenant_key,
                         **{k: v for k, v in scope_aliases.items()
                            if ALIAS_RE.fullmatch(k)}}
                try:
                    should_run = bool(safe_eval(rec['when'], scope))
                except Exception as exc:
                    raise QFSeedError(f'{context}: when failed: {exc}') from exc
            else:
                should_run = rec.get('when') is not False
            if not should_run:
                report['skipped'] += 1
                table_counts(table_name)['skipped'] += 1
                report['records'].append({
                    'alias': alias_name, 'table': table_name,
                    'action': 'skipped', 'id': None,
                })
                continue
            resolved_fields: dict[str, Any] = {}
            raw_resolved: dict[str, Any] = {}
            for field_name, value in rec['fields'].items():
                info = rec['field_map'][field_name]
                column = info['column']
                virtual = info.get('virtual')
                if virtual and virtual.get('password'):
                    password = value.get('password') if isinstance(value, dict) else value
                    resolved = _hash_password(str(password), seed, alias_name,
                                              field_name, rec['index'])
                    report['dev_users_seeded'] += 1
                elif virtual:
                    resolved = _resolve_virtual(
                        value, virtual, aliases=aliases, params=merged_params,
                        seed=seed, today=today, tenant_key=tenant_key,
                        index=rec['index'], alias=alias_name, field=field_name,
                        context=f'{context}.{field_name}', conn=conn,
                        metadata=metadata)
                else:
                    resolved = _resolve_value(
                        value, aliases=aliases, params=merged_params, seed=seed,
                        today=today, tenant_key=tenant_key, index=rec['index'],
                        alias=alias_name, field=field_name,
                        context=f'{context}.{field_name}', conn=conn,
                        metadata=metadata)
                    resolved = _coerce_value(
                        rec['spec'].columns[column], resolved,
                        f'{context}.{field_name}')
                raw_resolved[field_name] = resolved
                resolved_fields[column] = resolved
            # Pin database-generated date/timestamp defaults to the seed run's
            # UTC day so demo/test fixtures remain byte-for-byte repeatable
            # when run with the same --seed and date.
            for col_name, col_spec in rec['spec'].columns.items():
                if col_name in resolved_fields:
                    continue
                if not getattr(col_spec, 'has_default', False):
                    continue
                token = str(col_spec.default or '').strip().lower()
                if token not in ('current_timestamp', 'now', 'current_date'):
                    continue
                base_type = col_spec.type.split('(')[0].strip().lower()
                if base_type == 'date':
                    resolved_fields[col_name] = today
                elif base_type in ('timestamp', 'datetime'):
                    resolved_fields[col_name] = datetime.combine(today, time.min)
            # Tenant injection for tenant-aware tables.
            if 'tenant_key' in table.c and 'tenant_key' not in resolved_fields:
                resolved_fields['tenant_key'] = tenant_key
            # Resolve lookup key values.
            key_conditions = []
            key_values: dict[str, Any] = {}
            key_map = rec.get('key_map') or {}
            if isinstance(rec['key'], dict):
                for column, key_field in key_map.items():
                    if key_field in rec['fields']:
                        val = resolved_fields.get(column)
                    else:
                        raw_key = rec['key'][key_field]
                        val = _resolve_value(
                            raw_key, aliases=aliases, params=merged_params,
                            seed=seed, today=today, tenant_key=tenant_key,
                            index=rec['index'], alias=alias_name,
                            field=f'key.{key_field}',
                            context=f'{context}.key.{key_field}', conn=conn,
                            metadata=metadata)
                        val = _coerce_value(rec['spec'].columns[column], val,
                                            f'{context}.key.{key_field}')
                    key_values[column] = val
            else:
                for column, key_field in key_map.items():
                    key_values[column] = resolved_fields.get(column)
            for column, val in key_values.items():
                if val is None:
                    raise QFSeedError(
                        f'{context}: key field {column!r} resolved to null')
                key_conditions.append(table.c[column] == val)
            if 'tenant_key' in table.c and 'tenant_key' not in key_values:
                key_conditions.append(table.c['tenant_key'] == tenant_key)
                key_values['tenant_key'] = tenant_key
            if not key_conditions:
                raise QFSeedError(f'{context}: empty upsert key')
            existing = _select_existing(conn, table, key_conditions)
            if existing is not None:
                existing_pk = existing.get(pk)
                existing_values = {key: existing.get(key) for key in table.c.keys()}
                if not rec['update']:
                    report['skipped'] += 1
                    table_counts(table_name)['skipped'] += 1
                    report['records'].append({
                        'alias': alias_name, 'table': table_name,
                        'action': 'skipped', 'id': existing_pk,
                    })
                    if alias_name:
                        aliases[alias_name] = {
                            'values': existing_values, 'pk_value': existing_pk,
                            'table': table_name, 'pk_column': pk,
                        }
                    continue
                values = {key: value for key, value in resolved_fields.items()
                          if key != pk
                          and key not in rec.get('create_only_columns', [])}
                if values:
                    conn.execute(update(table).where(table.c[pk] == existing_pk)
                                 .values(**values))
                report['updated'] += 1
                table_counts(table_name)['updated'] += 1
                report['records'].append({
                    'alias': alias_name, 'table': table_name,
                    'action': 'updated', 'id': existing_pk,
                })
                if alias_name:
                    merged = dict(existing_values)
                    merged.update(raw_resolved)
                    merged.update(resolved_fields)
                    aliases[alias_name] = {
                        'values': merged, 'pk_value': existing_pk,
                        'table': table_name, 'pk_column': pk,
                    }
                continue
            # Insert.
            insert_values = dict(resolved_fields)
            if dry_run:
                synthetic_pk -= 1
                report['created'] += 1
                table_counts(table_name)['created'] += 1
                report['records'].append({
                    'alias': alias_name, 'table': table_name,
                    'action': 'created', 'id': None,
                })
                if alias_name:
                    stored_view = dict(raw_resolved)
                    stored_view.update(resolved_fields)
                    stored_view[pk] = synthetic_pk
                    aliases[alias_name] = {
                        'values': stored_view, 'pk_value': synthetic_pk,
                        'table': table_name, 'pk_column': pk,
                    }
                continue
            try:
                result = conn.execute(insert(table).values(**insert_values))
            except Exception as exc:
                raise QFSeedError(f'{context}: insert failed: {exc}') from exc
            new_pk = None
            try:
                if result.inserted_primary_key:
                    new_pk = result.inserted_primary_key[0]
            except Exception:
                new_pk = None
            if new_pk is None:
                row = conn.execute(select(table.c[pk]).where(and_(*key_conditions))
                                   ).first()
                new_pk = row[0] if row is not None else None
            if new_pk is None:
                raise QFSeedError(f'{context}: could not determine inserted key')
            if not _ledger_owns(conn, project_key=project_key,
                                tenant_key=tenant_key, table_name=table_name,
                                row_id=str(new_pk)):
                conn.execute(insert(LEDGER).values(
                    project_key=project_key, tenant_key=tenant_key,
                    profile=rec['profile'], run_profile=name,
                    alias=alias_name, table_name=table_name,
                    row_id=str(new_pk),
                    record_key=json.dumps(key_values, sort_keys=True, default=str),
                    seed=seed,
                    created_at=datetime.now(timezone.utc).isoformat(),
                ))
            report['created'] += 1
            table_counts(table_name)['created'] += 1
            report['records'].append({
                'alias': alias_name, 'table': table_name,
                'action': 'created', 'id': new_pk,
            })
            if alias_name:
                stored = dict(raw_resolved)
                stored.update(resolved_fields)
                stored[pk] = new_pk
                aliases[alias_name] = {
                    'values': stored, 'pk_value': new_pk,
                    'table': table_name, 'pk_column': pk,
                }

    if not dry_run and engine is None:
        raise QFSeedError(
            'a database engine is required to apply a seed profile; use '
            'dry_run=True for offline planning')
    if dry_run and engine is not None and engine.url.get_backend_name() == 'sqlite':
        db_file = engine.url.database
        if db_file and db_file != ':memory:' and not Path(db_file).is_file():
            # Do not create an empty SQLite file for a read-only dry run.
            engine = None
    if dry_run or engine is None:
        if engine is not None:
            with engine.connect() as conn:
                execute(conn)
        else:
            # Offline planning: validate counts without touching any database.
            for rec in plan['records']:
                if rec.get('when') is False:
                    report['skipped'] += 1
                    table_counts(rec['table'])['skipped'] += 1
                    report['records'].append({
                        'alias': rec['alias'], 'table': rec['table'],
                        'action': 'skipped', 'id': None,
                    })
                else:
                    report['created'] += 1
                    table_counts(rec['table'])['created'] += 1
                    report['records'].append({
                        'alias': rec['alias'], 'table': rec['table'],
                        'action': 'created', 'id': None,
                    })
        return report
    _ledger_ensure(engine)
    with engine.begin() as conn:
        execute(conn)
    return report


# ---------------------------------------------------------------------------
# Ledger-scoped reset
# ---------------------------------------------------------------------------

def _delete_order(schema: dict) -> list[str]:
    parents: dict[str, set[str]] = {name: set() for name in schema}
    for name, spec in schema.items():
        for fk in spec.foreign_keys:
            if fk.target_table in parents and fk.target_table != name:
                parents[name].add(fk.target_table)
    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str):
        if name in visited or name in visiting:
            return
        visiting.add(name)
        for parent in sorted(parents.get(name, ())):
            visit(parent)
        visiting.discard(name)
        visited.add(name)
        ordered.append(name)

    for name in sorted(schema):
        visit(name)
    return ordered


def reset_project(*, engine=None, schema=None, manifest=None,
                  directory: str | Path | None = None, profile: str | None = None,
                  dry_run: bool = False, project_key: str | None = None,
                  tenant_key: str | None = None) -> dict:
    """Delete only rows created by seed runs for this project (and tenant).

    Never drops tables and never deletes rows not present in the seed ledger.
    When ``profile`` is given, only rows owned by that source profile are
    removed so sibling profiles remain isolated.  ``dry_run`` reports the rows
    that would be deleted without modifying anything.
    """
    tenant_key = _tenant_key(tenant_key)
    project_key = project_key or default_project_key()
    report = {'ok': True, 'dry_run': bool(dry_run), 'project_key': project_key,
              'tenant_key': tenant_key, 'profile': profile,
              'deleted': 0, 'by_table': {}, 'ledger_rows': 0,
              'stale_ledger_rows': 0}
    if dry_run and engine is not None and engine.url.get_backend_name() == 'sqlite':
        db_file = engine.url.database
        if db_file and db_file != ':memory:' and not Path(db_file).is_file():
            # A read-only reset preview must not create an empty SQLite file.
            engine = None
    if engine is None:
        if not dry_run:
            raise QFSeedError(
                'a database engine is required to reset project seed rows')
        return report
    rows = _ledger_rows(engine, project_key=project_key,
                        tenant_key=tenant_key, profile=profile)
    report['ledger_rows'] = len(rows)
    if not rows:
        return report
    schema_dict = _load_schema(schema=schema, manifest=manifest, directory=directory)
    metadata = _metadata(schema_dict)
    rows_by_table: dict[str, list[dict]] = {}
    for row in rows:
        rows_by_table.setdefault(row['table_name'], []).append(row)
    order = list(reversed(_delete_order(schema_dict)))
    ordered_tables = [name for name in order if name in rows_by_table]
    ordered_tables += [name for name in sorted(rows_by_table)
                       if name not in ordered_tables]

    def pk_value(table_meta, pk_col, raw: str):
        col_type = str(table_meta.c[pk_col].type).lower()
        if 'int' in col_type:
            try:
                return int(raw)
            except ValueError:
                return raw
        return raw

    def execute(conn):
        deletions = []
        for table_name in ordered_tables:
            table = metadata.tables.get(table_name)
            table_rows = rows_by_table.get(table_name, [])
            if table is None:
                report['stale_ledger_rows'] += len(table_rows)
                continue
            pk = None
            for col in table.c:
                if col.primary_key:
                    pk = col.name
                    break
            if pk is None:
                report['stale_ledger_rows'] += len(table_rows)
                continue
            ids = [pk_value(table, pk, row['row_id']) for row in table_rows]
            existing_ids = []
            if _table_exists(conn, table_name):
                for chunk_start in range(0, len(ids), 400):
                    chunk = ids[chunk_start:chunk_start + 400]
                    found = conn.execute(
                        select(table.c[pk]).where(table.c[pk].in_(chunk))
                    ).scalars().all()
                    existing_ids.extend(found)
            deleted_here = len(existing_ids)
            report['by_table'][table_name] = deleted_here
            report['deleted'] += deleted_here
            report['stale_ledger_rows'] += len(table_rows) - deleted_here
            if not dry_run and existing_ids:
                # Clear nullable references from rows outside the seed ledger
                # (for example audit logs or usage events written after a
                # seeded admin logged in) so scoped reset is not blocked by
                # history while preserving those rows.
                for other_name, other_spec in schema_dict.items():
                    other_meta = metadata.tables.get(other_name)
                    if other_meta is None:
                        continue
                    for fk in other_spec.foreign_keys:
                        if fk.target_table != table_name or len(fk.columns) != 1:
                            continue
                        ref_col = fk.columns[0]
                        if ref_col not in other_meta.c:
                            continue
                        col_spec = other_spec.columns.get(ref_col)
                        if col_spec is not None and not col_spec.nullable:
                            continue
                        if col_spec is not None and col_spec.primary_key:
                            continue
                        for chunk_start in range(0, len(existing_ids), 400):
                            chunk = existing_ids[chunk_start:chunk_start + 400]
                            conn.execute(
                                update(other_meta)
                                .where(other_meta.c[ref_col].in_(chunk))
                                .values({ref_col: None}))
                for chunk_start in range(0, len(existing_ids), 400):
                    chunk = existing_ids[chunk_start:chunk_start + 400]
                    conn.execute(delete(table).where(table.c[pk].in_(chunk)))
            deletions.extend(row['id'] for row in table_rows)
        if not dry_run and deletions:
            for chunk_start in range(0, len(deletions), 400):
                chunk = deletions[chunk_start:chunk_start + 400]
                conn.execute(delete(LEDGER).where(LEDGER.c.id.in_(chunk)))

    try:
        if dry_run:
            with engine.connect() as conn:
                execute(conn)
        else:
            with engine.begin() as conn:
                execute(conn)
    except IntegrityError as exc:
        raise QFSeedError(
            'seed reset blocked by rows outside the seed ledger referencing '
            f'seeded data: {exc}') from exc
    return report


# ---------------------------------------------------------------------------
# Fixtures / previews / CSV generation
# ---------------------------------------------------------------------------

def _rows_to_dicts(engine, table_meta, limit: int | None = None) -> list[dict]:
    pk_cols = [col for col in table_meta.c if col.primary_key]
    stmt = select(table_meta)
    if pk_cols:
        stmt = stmt.order_by(*pk_cols)
    if limit:
        stmt = stmt.limit(limit)
    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(stmt)]


def _serialise_value(value):
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False)
    return value


def preview_profile(name: str, *, directory: str | Path | None = None,
                    schema=None, manifest=None, seed: int | None = None,
                    tenant_key: str | None = None,
                    today: date | None = None, params: dict | None = None,
                    limit: int = 50, allow_dev_users: bool | None = None,
                    tables: list[str] | None = None) -> dict:
    """Run a profile in an isolated in-memory DB and return generated rows.

    Safe for builder previews and test fixture inspection: the caller's
    database is never opened or modified.
    """
    schema_dict = _load_schema(schema=schema, manifest=manifest, directory=directory)
    engine = create_engine('sqlite:///:memory:', future=True)
    from hms.services import qf_schema
    qf_schema.ensure_schema(engine, schema_dict)
    report = run_profile(
        name, engine=engine, schema=schema_dict, directory=directory,
        seed=seed, project_key='preview', tenant_key=tenant_key or 'default',
        allow_dev_users=allow_dev_users, today=today, params=params)
    if tables is None:
        tables = []
        for rec in report['records']:
            if rec['table'] not in tables:
                tables.append(rec['table'])
    metadata = _metadata(schema_dict)
    rows: dict[str, list[dict]] = {}
    for table_name in tables:
        if table_name not in metadata.tables:
            raise QFSeedError(f'unknown table {table_name!r}')
        rows[table_name] = _rows_to_dicts(
            engine, metadata.tables[table_name], limit=limit)
    engine.dispose()
    return {'report': report, 'tables': rows}


def fixture_rows(profile: str, table: str | None = None, **kwargs) -> Any:
    result = preview_profile(profile, tables=[table] if table else None, **kwargs)
    if table:
        return result['tables'].get(table, [])
    return result


def fixture_csv(profile: str, table: str, **kwargs) -> str:
    """Generate CSV text for a table from a deterministic fixture run."""
    rows = fixture_rows(profile, table, **kwargs)
    schema_dict = _load_schema(
        schema=kwargs.get('schema'), manifest=kwargs.get('manifest'),
        directory=kwargs.get('directory'))
    columns = list(schema_dict[table].columns)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction='ignore',
                            lineterminator='\n')
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _serialise_value(row.get(column))
                         for column in columns})
    return output.getvalue()


def write_fixture_csv(profile: str, table: str, path: str | Path, **kwargs) -> str:
    text_value = fixture_csv(profile, table, **kwargs)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text_value, encoding='utf-8')
    return str(target)
