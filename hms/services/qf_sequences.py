"""Offline idempotent configurable sequence / ID generator.

Sequence rules are declarative and project-owned::

    sequences:
      lab_accession:
        format: "LAB-####-####-####"     # random digits (RNG)
      food_order:
        format: "ORD-YYYY-MM-DD-{seq:04}" # daily sequential counter
        reset: daily
      receipt:
        format: "RCP-{device}-{ulid}"

Format tokens
-------------
Literal text plus:
* Date/time: bare ``YYYY``, ``YY``, ``MM``, ``DD``, ``HH``, ``mm``, ``ss``
  (also accepted inside braces, e.g. ``{YYYY}``).
* Random digits: each run of ``#`` (e.g. ``####`` = 4 digits) or
  ``{rand:4}``.
* Explicit random helpers: ``{hex:8}``, ``{uuid}``, ``{ulid}`` and
  ``{device}``.
* Sequential counter: ``{seq}`` (width 4), ``{seq:04}`` or ``{seq:4}``.
  Multiple ``{seq}`` tokens render the same allocated counter value.
* Escaped literal braces: ``{{`` and ``}}``.

Counters and every allocated value are persisted in the local database, so the
generator is offline-first (no network, clock or external service dependency)
and atomic across concurrent writers. Passing an idempotency key makes a call
replay-safe: the same key + same payload returns the original value without
consuming another number; reusing the key with a different payload or sequence
raises a conflict. Random tokens are generated once and stored with the
allocation, so retries are deterministic even for RNG formats.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    TIMESTAMP,
    func,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError

from hms.capabilities.registry import WorkflowError
from hms.extensions import db


class QFSequenceError(WorkflowError):
    """Raised for an invalid sequence rule or allocation failure."""


class QFSequenceConflictError(QFSequenceError):
    """Raised when an idempotency key is reused with a different request."""


SEQUENCE_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]{0,119}$')
SEQUENCE_SPEC_KEYS = {
    'format', 'description', 'reset', 'scope', 'device', 'permission',
}
RESET_ALIASES = {
    '': 'never', 'never': 'never', 'none': 'never', 'global': 'never',
    'day': 'daily', 'daily': 'daily',
    'month': 'monthly', 'monthly': 'monthly',
    'year': 'yearly', 'yearly': 'yearly', 'annual': 'yearly',
}
RESET_VALUES = ('never', 'daily', 'monthly', 'yearly')
DATE_TOKENS = ('YYYY', 'YY', 'MM', 'DD', 'HH', 'mm', 'ss')
DATE_FORMATS = {
    'YYYY': '%Y', 'YY': '%y', 'MM': '%m', 'DD': '%d',
    'HH': '%H', 'mm': '%M', 'ss': '%S',
}
MAX_FORMAT_LENGTH = 200
MAX_VALUE_LENGTH = 255

_DATE_RE = re.compile(r'^(?:YYYY|YY|MM|DD|HH|mm|ss)$')
_SEQ_RE = re.compile(r'^(?:seq|sequence)(?::(\d{1,2}))?$', re.IGNORECASE)
_RAND_RE = re.compile(r'^(?:rand|rng|digits)(?::(\d{1,3}))?$', re.IGNORECASE)
_HEX_RE = re.compile(r'^(?:hex|random_hex)(?::(\d{1,3}))?$', re.IGNORECASE)

# Active registry: key -> normalized definition.
SEQUENCES: dict[str, dict[str, Any]] = {}
_PROJECT_LOADED = False

# Local Core table projections used by the allocator. The canonical table
# definitions live in qf/db/tables/platform.yaml and migration 0009.
_META = MetaData()
_COUNTERS = Table(
    'qf_sequence_counters', _META,
    Column('id', Integer, primary_key=True),
    Column('sequence_key', String(120), nullable=False),
    Column('scope_key', String(160), nullable=False),
    Column('current_value', BigInteger, nullable=False),
    Column('updated_at', TIMESTAMP, server_default=func.current_timestamp()),
)
_ALLOCATIONS = Table(
    'qf_sequence_allocations', _META,
    Column('id', Integer, primary_key=True),
    Column('sequence_key', String(120), nullable=False),
    Column('value', String(255), nullable=False),
    Column('scope_key', String(160), nullable=False),
    Column('idempotency_key', String(200)),
    Column('payload_hash', String(64), nullable=False),
    Column('created_at', TIMESTAMP, server_default=func.current_timestamp()),
)


# ---------------------------------------------------------------------------
# Declaration loading / validation
# ---------------------------------------------------------------------------

def _qf_dir() -> Path:
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent
    if os.environ.get('QF_DB_MANIFEST'):
        return Path(os.environ['QF_DB_MANIFEST']).resolve().parent.parent
    return Path(__file__).resolve().parents[2] / 'qf'


def project_sequence_files() -> list[Path]:
    base = _qf_dir()
    files: list[Path] = []
    for name in ('sequences.yaml', 'sequences.yml'):
        path = base / name
        if path.is_file():
            files.append(path)
    folder = base / 'sequences'
    if folder.is_dir():
        files.extend(sorted(list(folder.glob('*.yaml')) +
                            list(folder.glob('*.yml'))))
    return files


def _parse_brace_token(content: str, source: str) -> tuple[str, Any]:
    raw = content.strip()
    if not raw:
        raise QFSequenceError(f'{source}: empty format token {{}}')
    upper = raw.upper()
    # Date/time tokens are case-sensitive except a few friendly lowercase
    # aliases for year/day/hour.
    if raw in DATE_TOKENS:
        return ('date', raw)
    if upper in ('YYYY', 'DD', 'HH') and raw == raw.lower():
        return ('date', {'yyyy': 'YYYY', 'dd': 'DD', 'hh': 'HH'}[raw])
    if upper == 'YY' and raw == 'yy':
        return ('date', 'YY')
    match = _SEQ_RE.match(raw)
    if match:
        width = int(match.group(1)) if match.group(1) else 4
        if not 1 <= width <= 18:
            raise QFSequenceError(
                f'{source}: sequence width must be between 1 and 18')
        return ('seq', width)
    match = _RAND_RE.match(raw)
    if match:
        count = int(match.group(1)) if match.group(1) else 4
        if not 1 <= count <= 64:
            raise QFSequenceError(
                f'{source}: random digit count must be between 1 and 64')
        return ('rand', count)
    match = _HEX_RE.match(raw)
    if match:
        count = int(match.group(1)) if match.group(1) else 8
        if not 1 <= count <= 128:
            raise QFSequenceError(
                f'{source}: random hex length must be between 1 and 128')
        return ('hex', count)
    if raw.lower() in ('ulid', 'uuid', 'device'):
        return (raw.lower(), None)
    raise QFSequenceError(
        f'{source}: unknown format token {{{raw}}}; use date tokens '
        '(YYYY/MM/DD), {seq:N}, ####, {rand:N}, {hex:N}, {uuid}, {ulid} '
        'or {device}')


@lru_cache(maxsize=256)
def parse_sequence_format(fmt: str) -> tuple[tuple[str, Any], ...]:
    """Parse a sequence format string into validated tokens."""
    if not isinstance(fmt, str) or not fmt.strip():
        raise QFSequenceError('sequence format must be a non-empty string')
    if len(fmt) > MAX_FORMAT_LENGTH:
        raise QFSequenceError(
            f'sequence format is too long ({len(fmt)} > {MAX_FORMAT_LENGTH})')
    tokens: list[tuple[str, Any]] = []
    literal: list[str] = []
    index = 0
    length = len(fmt)

    def flush():
        if literal:
            tokens.append(('literal', ''.join(literal)))
            literal.clear()

    while index < length:
        char = fmt[index]
        if char == '{':
            if index + 1 < length and fmt[index + 1] == '{':
                literal.append('{')
                index += 2
                continue
            end = fmt.find('}', index + 1)
            if end == -1:
                raise QFSequenceError(
                    f'sequence format {fmt!r} has an unclosed "{{"')
            flush()
            tokens.append(_parse_brace_token(fmt[index + 1:end], repr(fmt)))
            index = end + 1
            continue
        if char == '}':
            if index + 1 < length and fmt[index + 1] == '}':
                literal.append('}')
                index += 2
                continue
            raise QFSequenceError(
                f'sequence format {fmt!r} has an unmatched "}}"')
        if char == '#':
            end = index
            while end < length and fmt[end] == '#':
                end += 1
            flush()
            tokens.append(('rand', end - index))
            index = end
            continue
        matched = next((token for token in DATE_TOKENS
                        if fmt.startswith(token, index)), None)
        if matched:
            flush()
            tokens.append(('date', matched))
            index += len(matched)
            continue
        literal.append(char)
        index += 1
    flush()
    if not tokens:
        raise QFSequenceError('sequence format must contain at least one token')
    return tuple(tokens)


def validate_sequence_spec(name: str, spec: Any) -> dict[str, Any]:
    """Validate one definition and return its normalized form."""
    if not isinstance(name, str) or not SEQUENCE_NAME_RE.match(name):
        raise QFSequenceError(
            f'invalid sequence key {name!r}; expected letters, numbers, '
            'underscore, dot or hyphen (max 120 chars)')
    if not isinstance(spec, dict):
        raise QFSequenceError(f'sequence {name!r} must be a mapping')
    unknown = set(spec) - SEQUENCE_SPEC_KEYS
    if unknown:
        raise QFSequenceError(
            f'sequence {name!r} has unknown key(s): {sorted(unknown)}')
    fmt = spec.get('format')
    parse_sequence_format(fmt)
    reset_raw = spec.get('reset', 'never')
    if not isinstance(reset_raw, str) or reset_raw.lower() not in RESET_ALIASES:
        raise QFSequenceError(
            f'sequence {name!r}: reset must be one of '
            f'{", ".join(RESET_VALUES)}')
    description = spec.get('description', '')
    if description is not None and not isinstance(description, str):
        raise QFSequenceError(f'sequence {name!r}: description must be text')
    permission = spec.get('permission')
    if permission is not None and not isinstance(permission, str):
        raise QFSequenceError(f'sequence {name!r}: permission must be text')
    for key in ('scope', 'device'):
        value = spec.get(key)
        if value is None or isinstance(value, str):
            continue
        if not isinstance(value, dict):
            raise QFSequenceError(
                f'sequence {name!r}: {key} must be text or a mapping')
        if set(value) - {'param', 'value', 'default', 'env'}:
            raise QFSequenceError(
                f'sequence {name!r}: {key} mapping keys must be '
                'param/value/default/env')
        if not any(key_name in value for key_name in ('param', 'value', 'env')):
            raise QFSequenceError(
                f'sequence {name!r}: {key} mapping needs param, value or env')
    return {
        'key': name,
        'format': fmt,
        'description': description or '',
        'reset': RESET_ALIASES[reset_raw.lower()],
        'scope': spec.get('scope'),
        'device': spec.get('device'),
        'permission': permission,
    }


def register_sequences(document: dict[str, Any] | None) -> list[str]:
    """Collect a document's top-level ``sequences:`` mapping."""
    if not isinstance(document, dict):
        return []
    defs = document.get('sequences')
    if defs is None:
        return []
    if not isinstance(defs, dict):
        raise QFSequenceError('sequences must be a mapping')
    registered: list[str] = []
    for name, spec in defs.items():
        normalized = validate_sequence_spec(str(name), spec)
        SEQUENCES[normalized['key']] = normalized
        registered.append(normalized['key'])
    return registered


def register_sequence(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    normalized = validate_sequence_spec(name, spec)
    SEQUENCES[name] = normalized
    return normalized


def clear_sequences() -> None:
    global _PROJECT_LOADED
    SEQUENCES.clear()
    _PROJECT_LOADED = False


def load_project_sequences(force: bool = False) -> list[str]:
    """Load project-level ``qf/sequences.yaml`` / ``qf/sequences/*.yaml``."""
    global _PROJECT_LOADED
    if _PROJECT_LOADED and not force:
        return []
    registered: list[str] = []
    for path in project_sequence_files():
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:
            raise QFSequenceError(f'{path}: invalid YAML: {exc}') from exc
        if not isinstance(data, dict):
            raise QFSequenceError(f'{path}: top level must be a mapping')
        # Accept both {sequences: {...}} and a bare sequence mapping.
        document = data if isinstance(data.get('sequences'), dict) else {
            'sequences': data}
        registered.extend(register_sequences(document))
    _PROJECT_LOADED = True
    return registered


def get_sequence(name: str) -> dict[str, Any]:
    if name not in SEQUENCES and not _PROJECT_LOADED:
        load_project_sequences()
    spec = SEQUENCES.get(name)
    if spec is None:
        raise QFSequenceError(f'Unknown sequence {name!r}.')
    return spec


def list_sequences() -> dict[str, dict[str, Any]]:
    if not _PROJECT_LOADED:
        load_project_sequences()
    return dict(SEQUENCES)


def validate_sequences_document(document: dict[str, Any] | None) -> None:
    if not isinstance(document, dict):
        return
    defs = document.get('sequences')
    if defs is None:
        return
    if not isinstance(defs, dict):
        raise QFSequenceError('sequences must be a mapping')
    for name, spec in defs.items():
        validate_sequence_spec(str(name), spec)


# ---------------------------------------------------------------------------
# Format rendering
# ---------------------------------------------------------------------------

def _ulid(now: datetime | None = None) -> str:
    """Time-sortable 26-character Crockford Base32 ULID."""
    alphabet = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
    moment = now or datetime.now()
    millis = int(moment.timestamp() * 1000)
    value = (millis << 80) | secrets.randbits(80)
    chars = ['0'] * 26
    for position in range(25, -1, -1):
        chars[position] = alphabet[value & 0x1F]
        value >>= 5
    return ''.join(chars)


def _random_digits(count: int) -> str:
    return ''.join(secrets.choice('0123456789') for _ in range(count))


def _random_hex(count: int) -> str:
    return ''.join(secrets.choice('0123456789abcdef') for _ in range(count))


def _sanitize_device(value: Any) -> str:
    text_value = str(value or '').strip()
    if not text_value:
        text_value = os.environ.get('QF_DEVICE_ID') or 'local'
    clean = re.sub(r'[^A-Za-z0-9._-]+', '-', text_value).strip('-')
    return clean or 'local'


def _resolve_value(raw: Any, data: dict, params: dict, default: Any = None):
    if isinstance(raw, dict):
        if 'param' in raw:
            name = raw.get('param')
            if name in data and data.get(name) not in (None, ''):
                return data.get(name)
            if name in params and params.get(name) not in (None, ''):
                return params.get(name)
            return raw.get('default')
        if 'env' in raw:
            return os.environ.get(str(raw.get('env')), raw.get('default'))
        if 'value' in raw:
            return raw.get('value')
        return raw.get('default')
    if isinstance(raw, str):
        if raw.startswith('$'):
            return data.get(raw[1:], params.get(raw[1:], default))
        if raw.startswith('env:'):
            return os.environ.get(raw[4:], default)
    return raw if raw not in (None, '') else default


def _render_format(tokens, *, now: datetime, seq_number: int | None,
                   device: str) -> str:
    parts: list[str] = []
    for kind, value in tokens:
        if kind == 'literal':
            parts.append(value)
        elif kind == 'date':
            parts.append(now.strftime(DATE_FORMATS[value]))
        elif kind == 'seq':
            number = int(seq_number or 0)
            parts.append(str(number).zfill(int(value)))
        elif kind == 'rand':
            parts.append(_random_digits(int(value)))
        elif kind == 'hex':
            parts.append(_random_hex(int(value)))
        elif kind == 'uuid':
            parts.append(str(uuid.uuid4()))
        elif kind == 'ulid':
            parts.append(_ulid(now))
        elif kind == 'device':
            parts.append(device)
        else:  # pragma: no cover - guarded by parser
            raise QFSequenceError(f'unknown sequence token {kind!r}')
    return ''.join(parts)


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _next_counter(sequence_key: str, scope_key: str) -> int:
    """Atomically increment and return the counter for this key/scope."""
    bind = db.session.get_bind()
    dialect = bind.dialect.name if bind is not None else 'sqlite'
    if dialect in ('sqlite', 'postgresql'):
        statement = text(
            'INSERT INTO qf_sequence_counters '
            '(sequence_key, scope_key, current_value, updated_at) '
            'VALUES (:sequence_key, :scope_key, 1, CURRENT_TIMESTAMP) '
            'ON CONFLICT (sequence_key, scope_key) DO UPDATE SET '
            'current_value = qf_sequence_counters.current_value + 1, '
            'updated_at = CURRENT_TIMESTAMP '
            'RETURNING current_value'
        )
        return int(db.session.execute(statement, {
            'sequence_key': sequence_key, 'scope_key': scope_key,
        }).scalar_one())
    # Portable fallback for other dialects (row lock when supported).
    query = select(_COUNTERS).where(
        _COUNTERS.c.sequence_key == sequence_key,
        _COUNTERS.c.scope_key == scope_key)
    try:
        row = db.session.execute(query.with_for_update()).mappings().first()
    except Exception:  # pragma: no cover - dialect without FOR UPDATE
        row = db.session.execute(query).mappings().first()
    if row is None:
        db.session.execute(_COUNTERS.insert().values(
            sequence_key=sequence_key, scope_key=scope_key, current_value=1))
        return 1
    value = int(row['current_value'] or 0) + 1
    db.session.execute(
        _COUNTERS.update()
        .where(_COUNTERS.c.id == row['id'])
        .values(current_value=value, updated_at=func.current_timestamp()))
    return value


def _find_allocation_by_idempotency(idempotency_key: str):
    return db.session.execute(
        select(_ALLOCATIONS)
        .where(_ALLOCATIONS.c.idempotency_key == idempotency_key)
    ).mappings().first()


def _payload_hash(sequence_key: str, scope_key: str, fmt: str,
                  device: str, params: dict) -> str:
    payload = json.dumps({
        'sequence': sequence_key,
        'scope': scope_key,
        'format': fmt,
        'device': device,
        'params': params or {},
    }, sort_keys=True, default=str, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _replay(existing, sequence_key: str, payload_hash: str) -> dict[str, Any]:
    if (existing['sequence_key'] != sequence_key
            or existing['payload_hash'] != payload_hash):
        raise QFSequenceConflictError(
            'Idempotency key was already used for a different sequence, '
            'scope or payload.')
    return {
        'key': existing['sequence_key'],
        'sequence': existing['sequence_key'],
        'value': existing['value'],
        'scope': existing['scope_key'],
        'idempotency_key': existing['idempotency_key'],
        'replayed': True,
    }


def _check_permission(spec: dict[str, Any], context: dict | None) -> None:
    permission = spec.get('permission')
    if not permission:
        return
    context = context or {}
    actor = context.get('actor')
    if actor is None:
        try:
            from flask import has_request_context
            from flask_login import current_user
            if has_request_context() and getattr(current_user, 'is_authenticated', False):
                actor = current_user
        except Exception:
            actor = None
    from hms.utils import has_permission
    if not actor or not has_permission(actor, permission):
        raise QFSequenceError(
            'You do not have permission to generate this sequence.')


# ---------------------------------------------------------------------------
# Public allocation API
# ---------------------------------------------------------------------------

def allocate_sequence(sequence_key: str, *,
                      context: dict | None = None,
                      data: dict | None = None,
                      params: dict | None = None,
                      idempotency_key: str | None = None,
                      scope: str | None = None,
                      device: str | None = None,
                      now: datetime | date | None = None,
                      attempts: int = 8) -> dict[str, Any]:
    """Allocate one value and return metadata (including replay status).

    This function works entirely against the local database: no network call
    or external service is involved. Callers inside an existing transaction
    can rely on normal transaction semantics: a rollback also rolls back the
    allocation/counter, while a committed allocation replays by idempotency
    key even after process restart or offline reconnect.
    """
    spec = get_sequence(sequence_key)
    _check_permission(spec, context)
    data = dict(data or {})
    params = dict(params if params is not None else data)
    moment = now or datetime.now()
    if isinstance(moment, date) and not isinstance(moment, datetime):
        moment = datetime.combine(moment, datetime.min.time())

    scope_value = _resolve_value(
        spec.get('scope') if scope is None else scope,
        data, params, default='global')
    scope_value = str(scope_value or 'global').strip() or 'global'
    reset = spec.get('reset', 'never')
    if reset == 'daily':
        period = moment.strftime('%Y%m%d')
    elif reset == 'monthly':
        period = moment.strftime('%Y%m')
    elif reset == 'yearly':
        period = moment.strftime('%Y')
    else:
        period = ''
    scope_key = f'{scope_value}|{period}' if period else scope_value
    if len(scope_key) > 160:
        raise QFSequenceError(
            'sequence scope key is too long (max 160 characters)')

    device_value = _sanitize_device(
        device if device not in (None, '') else _resolve_value(
            spec.get('device'), data, params, default=None))
    tokens = parse_sequence_format(spec['format'])
    idem = (str(idempotency_key).strip()
            if idempotency_key not in (None, '') else None)
    if idem and len(idem) > 200:
        raise QFSequenceError(
            'idempotency key is too long (max 200 characters)')
    payload_hash = _payload_hash(
        sequence_key, scope_key, spec['format'], device_value, params)

    if idem:
        existing = _find_allocation_by_idempotency(idem)
        if existing is not None:
            return _replay(existing, sequence_key, payload_hash)

    needs_sequence = any(kind == 'seq' for kind, _ in tokens)
    last_error: Exception | None = None
    for _attempt in range(max(int(attempts or 1), 1)):
        try:
            # Counter increment + ledger insert share a savepoint so a race
            # (duplicate idempotency key or random collision) rolls back the
            # counter too instead of leaving a silent gap.
            with db.session.begin_nested():
                seq_number = (_next_counter(sequence_key, scope_key)
                              if needs_sequence else None)
                value = _render_format(tokens, now=moment,
                                       seq_number=seq_number,
                                       device=device_value)
                if not value or len(value) > MAX_VALUE_LENGTH:
                    raise QFSequenceError(
                        f'sequence {sequence_key!r} produced a value with '
                        f'invalid length ({len(value)}; max {MAX_VALUE_LENGTH})')
                db.session.execute(_ALLOCATIONS.insert().values(
                    sequence_key=sequence_key,
                    value=value,
                    scope_key=scope_key,
                    idempotency_key=idem,
                    payload_hash=payload_hash,
                ))
            return {
                'key': sequence_key,
                'sequence': sequence_key,
                'value': value,
                'scope': scope_key,
                'idempotency_key': idem,
                'replayed': False,
            }
        except IntegrityError as exc:
            last_error = exc
            if idem:
                existing = _find_allocation_by_idempotency(idem)
                if existing is not None:
                    return _replay(existing, sequence_key, payload_hash)
            continue
    raise QFSequenceError(
        f'Could not allocate a unique value for sequence {sequence_key!r}. '
        'The format may be constant or exhausted; add random digits or a '
        'sequence token.'
    ) from last_error


def generate_sequence(sequence_key: str, **kwargs) -> str:
    """Return just the allocated identifier string."""
    return allocate_sequence(sequence_key, **kwargs)['value']


def sequence_expression(sequence_key: str, idempotency_key=None,
                        scope=None) -> str:
    """Safe-expression helper: ``sequence('food_order', 'request-123')``."""
    return generate_sequence(str(sequence_key),
                             idempotency_key=idempotency_key,
                             scope=scope)
