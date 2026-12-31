"""Declarative migration registry for the QF schema engine (Plan 21 §6).

``qf/db/migrations/*.yaml`` is the ordered source of truth for migration
*definitions and applied history*. ``hms.services.qf_schema`` remains the
executor: this module resolves declarative operations into a target schema,
calls ``ensure_schema`` / ``auto_migrate`` and records every migration id with
its change set in the engine bookkeeping table ``qf_schema_migrations``.

Public contract::

    load_migrations(directory=None) -> list[Migration]
    pending(engine, directory=None) -> list[Migration]
    apply(engine, allow_destructive=False, schema=None, directory=None) -> dict
    status(engine, directory=None) -> dict

A migration is a small YAML file::

    id: 0002-patients-middle-name
    description: Add an optional middle name to patients
    operations:
      - {type: add_column, table: patients,
         column: {name: middle_name, type: string(80)}}

Supported operations: ``create_table`` (reference a table spec by name or give
an inline ``spec``), ``add_column``, ``create_index`` and ``rebuild_table``.
``rebuild_table`` is destructive and only runs with ``allow_destructive=True``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import (
    TIMESTAMP,
    Boolean,
    Column,
    Integer,
    MetaData,
    Table,
    Text,
    and_,
    func,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from hms.services.qf_schema import (
    INDEX_KEYS,
    QFSchemaError,
    _load_yaml_file,
    _parse_column,
    _parse_table,
    auto_migrate,
    ensure_schema,
    load_schema,
)


class QFMigrationError(Exception):
    """Raised for an invalid registry or an unapplicable migration."""


REPO_DB_DIR = Path(__file__).resolve().parents[2] / 'qf' / 'db'
DEFAULT_MIGRATIONS_DIR = REPO_DB_DIR / 'migrations'
DEFAULT_TABLES_DIR = REPO_DB_DIR / 'tables'


def effective_db_dir() -> Path:
    """The active project's ``qf/db`` directory (env-aware, repo default)."""
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR'])
    if os.environ.get('QF_DB_MANIFEST'):
        return Path(os.environ['QF_DB_MANIFEST']).parent
    return REPO_DB_DIR


def default_migrations_dir() -> Path:
    return effective_db_dir() / 'migrations'


def default_tables_dir() -> Path:
    return effective_db_dir() / 'tables'


def effective_schema(directory: str | Path | None = None):
    """Load the active project's schema from its manifest when available."""
    if directory is not None:
        return load_schema(directory)
    manifest_env = os.environ.get('QF_DB_MANIFEST')
    if manifest_env and Path(manifest_env).is_file():
        return load_schema(manifest_env)
    db_dir = effective_db_dir()
    manifest = db_dir / 'manifest.yaml'
    if manifest.is_file():
        return load_schema(manifest)
    return load_schema()

MIGRATION_ID_RE = re.compile(r'^(?P<number>\d{4})-(?P<slug>[a-z0-9][a-z0-9-]*)$')
NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

# Keys allowed per operation type. ``spec``/``columns`` carry an inline table
# definition; the other keys are the operation's own arguments.
OPERATION_KEYS = {
    'create_table': {'type', 'table', 'spec', 'columns'},
    'add_column': {'type', 'table', 'column', 'definition'},
    'create_index': {'type', 'table', 'index'},
    'rebuild_table': {'type', 'table', 'reason', 'spec', 'columns'},
    'backfill': {'type', 'table', 'set', 'where', 'batch_size'},
}
DESTRUCTIVE_OPS = frozenset({'rebuild_table'})
DATA_OPS = frozenset({'backfill'})
BACKFILL_OPS = frozenset({'eq', 'ne', 'in', 'gte', 'lte', 'gt', 'lt'})


@dataclass
class Migration:
    """One declarative migration loaded from ``qf/db/migrations``."""

    id: str
    number: int
    description: str
    operations: list[dict[str, Any]] = field(default_factory=list)
    source: str = ''
    checksum: str = ''

    @property
    def destructive(self) -> bool:
        return any(op.get('type') in DESTRUCTIVE_OPS
                   for op in self.operations)

    @property
    def destructive_reasons(self) -> list[str]:
        return [str(op.get('reason') or 'unspecified')
                for op in self.operations
                if op.get('type') in DESTRUCTIVE_OPS]


# ---------------------------------------------------------------------------
# Ledger (engine bookkeeping, same table the schema engine already owns)
# ---------------------------------------------------------------------------

_LEDGER_METADATA = MetaData()
_LEDGER = Table(
    'qf_schema_migrations', _LEDGER_METADATA,
    Column('id', Integer, primary_key=True),
    Column('version', Integer, nullable=False, default=1),
    Column('applied_at', TIMESTAMP, server_default=func.current_timestamp()),
    Column('changes', Text),
    Column('success', Boolean, nullable=False, default=True),
)

MARKER_TYPE = 'migration'


def _ensure_ledger(engine: Engine) -> None:
    _LEDGER_METADATA.create_all(bind=engine, tables=[_LEDGER], checkfirst=True)


def _record(engine: Engine, migration: Migration, changes: list[dict],
            success: bool) -> None:
    _ensure_ledger(engine)
    payload = [{
        'type': MARKER_TYPE,
        'id': migration.id,
        'number': migration.number,
        'description': migration.description,
        'checksum': migration.checksum,
    }] + changes
    with engine.begin() as connection:
        connection.execute(_LEDGER.insert().values(
            version=migration.number,
            changes=json.dumps(payload, default=str),
            success=success,
        ))


def _read_ledger(engine: Engine) -> list[dict]:
    _ensure_ledger(engine)
    with engine.connect() as connection:
        rows = connection.execute(
            select(_LEDGER).order_by(_LEDGER.c.id)).fetchall()
    entries: list[dict] = []
    for row in rows:
        try:
            changes = json.loads(row.changes or '[]')
        except (TypeError, ValueError):
            changes = []
        if not isinstance(changes, list):
            changes = []
        marker = next(
            (change for change in changes
             if isinstance(change, dict)
             and change.get('type') == MARKER_TYPE
             and change.get('id')),
            None,
        )
        entries.append({
            'row_id': row.id,
            'migration_id': marker.get('id') if marker else None,
            'checksum': marker.get('checksum') if marker else None,
            'version': row.version,
            'applied_at': row.applied_at,
            'changes': changes,
            'success': bool(row.success),
        })
    return entries


def applied_ids(engine: Engine) -> list[str]:
    """Migration ids recorded as successful, in ledger order."""
    seen: list[str] = []
    for entry in _read_ledger(engine):
        migration_id = entry['migration_id']
        if entry['success'] and migration_id and migration_id not in seen:
            seen.append(migration_id)
    return seen


# ---------------------------------------------------------------------------
# Loading + validation
# ---------------------------------------------------------------------------

def _validate_identifier(value: Any, where: str, label: str) -> str:
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise QFMigrationError(f'{where}: invalid {label} {value!r}')
    return value


def _inline_table_spec(op: dict, source: str, table: str) -> dict:
    spec = op.get('spec') or {}
    if not isinstance(spec, dict):
        raise QFMigrationError(
            f'{source}:{table}: create_table spec must be a mapping')
    if 'columns' in op:
        if not isinstance(op['columns'], dict):
            raise QFMigrationError(
                f'{source}:{table}: create_table columns must be a mapping')
        spec = {**spec, 'columns': op['columns']}
    return spec


def _column_parts(op: dict, source: str, table: str) -> tuple[str, dict]:
    raw = op.get('column')
    if isinstance(raw, dict):
        raw = dict(raw)
        name = raw.pop('name', None)
        if name is None:
            raise QFMigrationError(
                f'{source}:{table}: add_column column mapping needs a name')
        return _validate_identifier(name, f'{source}:{table}', 'column'), raw
    if isinstance(raw, str):
        definition = op.get('definition')
        if not isinstance(definition, dict):
            raise QFMigrationError(
                f'{source}:{table}: add_column {raw!r} needs a definition '
                f'mapping (or use "column: {{name: ..., type: ...}}")')
        return _validate_identifier(raw, f'{source}:{table}', 'column'), \
            dict(definition)
    raise QFMigrationError(
        f'{source}:{table}: add_column needs a column mapping or name')


def _validate_index(op: dict, source: str, table: str) -> None:
    index = op.get('index')
    where = f'{source}:{table}: create_index'
    if not isinstance(index, dict):
        raise QFMigrationError(f'{where}: index must be a mapping')
    unknown = set(index) - INDEX_KEYS
    if unknown:
        raise QFMigrationError(f'{where}: unknown index key(s) {sorted(unknown)}')
    name = index.get('name')
    if not isinstance(name, str) or not name:
        raise QFMigrationError(f'{where}: index is missing name')
    columns = index.get('columns')
    if not isinstance(columns, list) or not columns:
        raise QFMigrationError(f'{where}: index {name!r} needs columns')
    for column in columns:
        _validate_identifier(column, where, 'index column')
    if 'unique' in index and not isinstance(index['unique'], bool):
        raise QFMigrationError(f'{where}: index {name!r} unique must be true/false')


def _validate_operations(operations: Any, source: str) -> list[dict]:
    if not isinstance(operations, list) or not operations:
        raise QFMigrationError(f'{source}: operations must be a non-empty list')
    validated: list[dict] = []
    for position, op in enumerate(operations, start=1):
        where = f'{source}: operation #{position}'
        if not isinstance(op, dict):
            raise QFMigrationError(f'{where}: operation must be a mapping')
        op_type = op.get('type')
        if op_type not in OPERATION_KEYS:
            raise QFMigrationError(
                f'{where}: unknown operation type {op_type!r}; expected one of '
                f'{sorted(OPERATION_KEYS)}')
        unknown = set(op) - OPERATION_KEYS[op_type]
        if unknown:
            raise QFMigrationError(
                f'{where}: unknown key(s) {sorted(unknown)} for {op_type}')
        table = _validate_identifier(op.get('table'), where, 'table')
        op = dict(op)

        if op_type == 'create_table':
            if 'spec' in op or 'columns' in op:
                spec = _inline_table_spec(op, source, table)
                try:
                    _parse_table(table, spec, source, 1)
                except QFSchemaError as exc:
                    raise QFMigrationError(str(exc)) from exc
        elif op_type == 'add_column':
            column, raw = _column_parts(op, source, table)
            try:
                _parse_column(table, column, raw, source, 1)
            except QFSchemaError as exc:
                raise QFMigrationError(str(exc)) from exc
        elif op_type == 'create_index':
            _validate_index(op, source, table)
        elif op_type == 'rebuild_table':
            if not isinstance(op.get('reason'), str) or not op['reason'].strip():
                raise QFMigrationError(
                    f'{where}: rebuild_table {table!r} needs a reason')
            if 'spec' in op or 'columns' in op:
                spec = _inline_table_spec(op, source, table)
                try:
                    _parse_table(table, spec, source, 1)
                except QFSchemaError as exc:
                    raise QFMigrationError(str(exc)) from exc
        elif op_type == 'backfill':
            mapping = op.get('set')
            if not isinstance(mapping, dict) or not mapping:
                raise QFMigrationError(
                    f'{where}: backfill {table!r} needs a non-empty set mapping')
            for column, value in mapping.items():
                _validate_identifier(column, where, 'backfill column')
                if isinstance(value, dict):
                    if set(value) != {'expr'} or not isinstance(value.get('expr'), str):
                        raise QFMigrationError(
                            f"{where}: backfill set {column!r} mapping must be "
                            f"{{expr: '<expression>'}} or a literal value")
            where_filters = op.get('where') or []
            if not isinstance(where_filters, list):
                raise QFMigrationError(
                    f'{where}: backfill where must be a list of filter maps')
            for condition in where_filters:
                if not isinstance(condition, dict) or not condition.get('field'):
                    raise QFMigrationError(
                        f'{where}: backfill where item needs a field')
                if condition.get('op', 'eq') not in BACKFILL_OPS:
                    raise QFMigrationError(
                        f'{where}: unsupported backfill where op '
                        f'{condition.get("op")!r}')
                _validate_identifier(condition['field'], where,
                                     'backfill where field')
            if 'batch_size' in op:
                size = op['batch_size']
                if isinstance(size, bool) or not isinstance(size, int) or size < 1:
                    raise QFMigrationError(
                        f'{where}: backfill batch_size must be a positive integer')
        validated.append(op)
    return validated


def load_migrations(directory: str | Path | None = None) -> list[Migration]:
    """Load, validate and order every migration in *directory*.

    Raises ``QFMigrationError`` for a non-YAML id, a file/id mismatch, a
    duplicate id, a gap in the id sequence, or a malformed operation.
    """
    base = Path(directory) if directory is not None else default_migrations_dir()
    if not base.is_dir():
        if directory is None:
            return []
        raise QFMigrationError(f'migration directory not found: {base}')
    files = sorted(base.glob('*.yaml'))
    if not files:
        if directory is None:
            return []
        raise QFMigrationError(f'no migration specs found in {base}')

    migrations: list[Migration] = []
    by_id: dict[str, str] = {}
    by_number: dict[int, str] = {}

    for path in files:
        try:
            data = _load_yaml_file(path)
        except QFSchemaError as exc:
            raise QFMigrationError(str(exc)) from exc
        migration_id = data.get('id')
        if not isinstance(migration_id, str):
            raise QFMigrationError(f'{path.name}: id must be a string')
        match = MIGRATION_ID_RE.match(migration_id)
        if not match:
            raise QFMigrationError(
                f'{path.name}: invalid migration id {migration_id!r}; expected '
                f'NNNN-slug (for example 0002-add-status)')
        if path.stem != migration_id:
            raise QFMigrationError(
                f'{path.name}: file name must match the id '
                f'{migration_id!r} ({migration_id}.yaml)')
        if migration_id in by_id:
            raise QFMigrationError(
                f'{path.name}: duplicate migration id {migration_id!r} '
                f'(already defined in {by_id[migration_id]})')
        number = int(match.group('number'))
        if number in by_number:
            raise QFMigrationError(
                f'{path.name}: duplicate migration number {number:04d} used by '
                f'{by_number[number]!r}')
        description = data.get('description', '')
        if not isinstance(description, str):
            raise QFMigrationError(
                f'{path.name}: description must be a string')
        operations = _validate_operations(data.get('operations'), path.name)

        by_id[migration_id] = path.name
        by_number[number] = migration_id
        migrations.append(Migration(
            id=migration_id,
            number=number,
            description=description,
            operations=operations,
            source=path.name,
            checksum=hashlib.sha256(path.read_bytes()).hexdigest(),
        ))

    migrations.sort(key=lambda migration: migration.number)
    expected = 1
    for migration in migrations:
        if migration.number != expected:
            if migration.number > expected:
                raise QFMigrationError(
                    f'{migration.source}: migration ids must be contiguous from '
                    f'0001; missing {expected:04d} before '
                    f'{migration.id!r}')
            raise QFMigrationError(
                f'{migration.source}: migration ids must start at 0001; got '
                f'{migration.id!r}')
        expected += 1
    return migrations


# ---------------------------------------------------------------------------
# Table registry resolution
# ---------------------------------------------------------------------------

def load_table_specs(definitions_dir: str | Path | None = None,
                     tables_dir: str | Path | None = None) -> dict:
    """Table specs for ``create_table`` references.

    ``hms/schema/definitions`` is the engine's schema source; the consolidated
    ``qf/db/tables`` registry overlays it when present. A partial registry is
    tolerated (the definitions remain the fallback), so parallel work on the
    tables folder never makes the migration registry unusable.
    """
    try:
        if definitions_dir is not None:
            specs = load_schema(definitions_dir)
        else:
            specs = effective_schema()
    except QFSchemaError as exc:
        raise QFMigrationError(f'table registry unavailable: {exc}') from exc
    qf_dir = Path(tables_dir) if tables_dir is not None else default_tables_dir()
    if qf_dir.is_dir() and any(qf_dir.glob('*.yaml')):
        try:
            specs.update(load_schema(qf_dir))
        except QFSchemaError:
            # Mid-write registry (for example a table split in progress):
            # fall back to the engine definitions rather than failing.
            pass
    return specs


def _resolve_create_table(op: dict, schema: dict, registry: dict,
                          source: str) -> Any:
    table = op['table']
    if 'spec' in op or 'columns' in op:
        spec = _inline_table_spec(op, source, table)
        try:
            parsed = _parse_table(table, spec, source, 1)
        except QFSchemaError as exc:
            raise QFMigrationError(str(exc)) from exc
        return parsed
    if table in schema:
        # Already part of the base schema: keep the caller's (possibly drifted)
        # definition so apply() can diff it as intended.
        return schema[table]
    if table in registry:
        return copy.deepcopy(registry[table])
    raise QFMigrationError(
        f'{source}: create_table {table!r} is not defined in the table '
        f'registry (qf/db/tables or hms/schema/definitions)')


# ---------------------------------------------------------------------------
# Operation -> target schema
# ---------------------------------------------------------------------------

def _copy_once(schema: dict, table: str, copied: set[str]) -> Any:
    if table not in schema:
        raise QFMigrationError(
            f'migration references unknown table {table!r}; declare it first '
            f'with create_table')
    if table not in copied:
        schema[table] = copy.deepcopy(schema[table])
        copied.add(table)
    return schema[table]


def target_schema(schema: dict, migration: Migration,
                  registry: dict | None = None) -> dict:
    """Return a copy of *schema* with the migration operations applied."""
    from hms.services.qf_schema import IndexSpec

    registry = registry if registry is not None else load_table_specs()
    result = dict(schema)
    copied: set[str] = set()

    for op in migration.operations:
        op_type = op['type']
        table = op['table']
        if op_type == 'create_table':
            result[table] = _resolve_create_table(op, schema, registry,
                                                  migration.source)
            copied.discard(table)
        elif op_type == 'add_column':
            spec = _copy_once(result, table, copied)
            name, raw = _column_parts(op, migration.source, table)
            try:
                column = _parse_column(table, name, raw, migration.source, 1)
            except QFSchemaError as exc:
                raise QFMigrationError(str(exc)) from exc
            existing = spec.columns.get(name)
            if existing is not None:
                if (existing.type != column.type
                        or existing.nullable != column.nullable):
                    raise QFMigrationError(
                        f'{migration.source}:{table}.{name} is already defined '
                        f'with a different type/nullability; use rebuild_table')
                continue
            spec.columns[name] = column
        elif op_type == 'create_index':
            spec = _copy_once(result, table, copied)
            index = op['index']
            if any(existing.name == index['name'] for existing in spec.indexes):
                continue
            for column in index['columns']:
                if column not in spec.columns:
                    raise QFMigrationError(
                        f'{migration.source}:{table}: index {index["name"]!r} '
                        f'references unknown column {column!r}')
            spec.indexes.append(IndexSpec(
                name=index['name'],
                columns=[str(column) for column in index['columns']],
                unique=bool(index.get('unique', False)),
            ))
        elif op_type == 'rebuild_table':
            if 'spec' in op or 'columns' in op:
                result[table] = _resolve_create_table(
                    op, schema, registry, migration.source)
                copied.discard(table)
        elif op_type == 'backfill':
            # Data-only operation: table existence is checked against the
            # live database when the backfill executes.
            if table not in result and table in registry:
                result[table] = copy.deepcopy(registry[table])
        else:  # pragma: no cover - guarded by _validate_operations
            raise QFMigrationError(
                f'{migration.source}: unknown operation type {op_type!r}')
    return result


def _operation_summaries(migration: Migration) -> list[dict]:
    summaries: list[dict] = []
    for op in migration.operations:
        summary = {'type': op['type']}
        for key in ('table', 'column', 'index', 'reason'):
            if key in op:
                summary[key] = op[key]
        if op['type'] == 'backfill':
            summary['set'] = sorted((op.get('set') or {}).keys())
            summary['where'] = op.get('where') or []
        summaries.append(summary)
    return summaries


# ---------------------------------------------------------------------------
# Data backfill operations
# ---------------------------------------------------------------------------

def _sql_condition(column, condition: dict):
    value = condition.get('value')
    op = condition.get('op', 'eq')
    if op == 'ne':
        return column != value
    if op == 'in':
        return column.in_(value if isinstance(value, list) else [value])
    if op == 'gte':
        return column >= value
    if op == 'lte':
        return column <= value
    if op == 'gt':
        return column > value
    if op == 'lt':
        return column < value
    return column == value


def _run_backfill(engine: Engine, migration: Migration, op: dict,
                  dry_run: bool = False) -> dict:
    from hms.services.qf_language import safe_eval

    table_name = op['table']
    metadata = MetaData()
    try:
        table = Table(table_name, metadata, autoload_with=engine)
    except SQLAlchemyError as exc:
        raise QFMigrationError(
            f'{migration.source}: backfill table {table_name!r} could not be '
            f'mapped: {exc}') from exc
    columns = set(table.columns.keys())
    for column in (op.get('set') or {}):
        if column not in columns:
            raise QFMigrationError(
                f'{migration.source}: backfill references unknown column '
                f'{table_name}.{column}')
    conditions = []
    for condition in op.get('where') or []:
        field = condition.get('field')
        if field not in columns:
            raise QFMigrationError(
                f'{migration.source}: backfill where references unknown column '
                f'{table_name}.{field}')
        conditions.append(_sql_condition(table.c[field], condition))
    pk_name = 'id' if 'id' in columns else next(iter(table.primary_key.columns.keys()), None)
    if pk_name is None:
        raise QFMigrationError(
            f'{migration.source}: backfill table {table_name!r} needs a '
            f'primary key column')
    query = select(table)
    if conditions:
        query = query.where(and_(*conditions))
    query = query.order_by(table.c[pk_name])
    batch_size = int(op.get('batch_size') or 500)
    matched = updated = 0
    sample: list[dict] = []
    with engine.begin() as connection:
        offset = 0
        while True:
            rows = connection.execute(
                query.limit(batch_size).offset(offset)).mappings().all()
            if not rows:
                break
            for row in rows:
                matched += 1
                record = dict(row)
                scope = {'record': record, 'row': record, 'old': record}
                changes = {}
                for column, spec in (op.get('set') or {}).items():
                    if isinstance(spec, dict) and 'expr' in spec:
                        value = safe_eval(spec['expr'], scope)
                    else:
                        value = spec
                    if record.get(column) != value:
                        changes[column] = value
                if not changes:
                    continue
                if len(sample) < 5:
                    sample.append({'pk': record.get(pk_name),
                                   'before': {k: record.get(k) for k in changes},
                                   'after': changes})
                if not dry_run:
                    connection.execute(
                        table.update()
                        .where(table.c[pk_name] == record[pk_name])
                        .values(**changes))
                updated += 1
            if dry_run:
                offset += len(rows)
            else:
                # Updated rows remain in the same result window otherwise.
                offset += len(rows)
    return {'table': table_name, 'matched': matched, 'updated': 0 if dry_run else updated,
            'would_update': updated, 'sample': sample, 'dry_run': dry_run}


def _apply_data_ops(engine: Engine, migration: Migration,
                    dry_run: bool = False) -> list[dict]:
    results = []
    for op in migration.operations:
        if op.get('type') in DATA_OPS:
            results.append(_run_backfill(engine, migration, op,
                                         dry_run=dry_run))
    return results


# ---------------------------------------------------------------------------
# Public operations
# ---------------------------------------------------------------------------

def pending(engine: Engine,
            directory: str | Path | None = None) -> list[Migration]:
    """Migrations that do not have a successful ledger entry yet."""
    applied = set(applied_ids(engine))
    return [migration for migration in load_migrations(directory)
            if migration.id not in applied]


def apply(engine: Engine, allow_destructive: bool = False,
          schema: dict | None = None,
          directory: str | Path | None = None,
          dry_run: bool = False) -> dict:
    """Apply pending migrations in id order and record each change set.

    Returns ``{'applied': [...], 'skipped': [...], 'failed': [...],
    'changes': [...]}``. A destructive migration is skipped (and left pending)
    unless *allow_destructive* is true. A failed migration is recorded with
    ``success: false`` and stops the run so later ids are never applied out of
    order. ``dry_run=True`` computes the plan without mutating the database or
    recording ledger entries.
    """
    migrations = load_migrations(directory)
    registry = load_table_specs()
    working = copy.deepcopy(schema) if schema is not None else effective_schema()
    already = set(applied_ids(engine))

    result: dict[str, Any] = {
        'applied': [],
        'skipped': [],
        'failed': [],
        'changes': [],
        'tables_created': [],
        'columns_added': {},
        'tables_rebuilt': [],
        'data_changes': [],
        'dry_run': bool(dry_run),
    }

    for migration in migrations:
        if migration.id in already:
            continue
        if migration.destructive and not allow_destructive:
            result['skipped'].append({
                'id': migration.id,
                'reason': 'destructive operation requires '
                          'allow_destructive=True '
                          f'({", ".join(migration.destructive_reasons)})',
            })
            break

        try:
            candidate = target_schema(working, migration, registry)
            if dry_run:
                from hms.services.qf_schema import diff_schema
                diff = diff_schema(engine, candidate)
                planned = {
                    'missing_tables': diff.get('missing_tables', []),
                    'missing_columns': diff.get('missing_columns', {}),
                    'missing_indexes': diff.get('missing_indexes', []),
                    'type_mismatches': diff.get('type_mismatches', {}),
                    'nullability_mismatches': diff.get('nullability_mismatches', {}),
                }
                data = _apply_data_ops(engine, migration, dry_run=True)
                result['changes'].append({
                    'id': migration.id,
                    'planned': planned,
                    'data': data,
                })
                result['data_changes'].extend(data)
                working = candidate
                result['applied'].append(migration.id)
                continue
            ensured = ensure_schema(engine, candidate)
            migrated = auto_migrate(engine, candidate,
                                    allow_destructive=allow_destructive)
            data_results = _apply_data_ops(engine, migration, dry_run=False)
        except (QFMigrationError, QFSchemaError) as exc:
            if not dry_run:
                _record(engine, migration, _operation_summaries(migration), False)
            result['failed'].append({'id': migration.id, 'error': str(exc)})
            break
        except SQLAlchemyError as exc:  # pragma: no cover - defensive
            if not dry_run:
                _record(engine, migration, _operation_summaries(migration), False)
            result['failed'].append({'id': migration.id, 'error': str(exc)})
            break

        changes = _operation_summaries(migration) + migrated['changes']
        for data_change in data_results:
            changes.append({
                'type': 'backfill',
                'table': data_change['table'],
                'matched': data_change['matched'],
                'updated': data_change['updated'],
            })
        try:
            _record(engine, migration, changes, True)
        except SQLAlchemyError as exc:  # pragma: no cover - defensive
            result['failed'].append({
                'id': migration.id,
                'error': f'could not record migration: {exc}',
            })
            break

        working = candidate
        already.add(migration.id)
        result['applied'].append(migration.id)
        result['changes'].extend(changes)
        result['data_changes'].extend(data_results)
        result['tables_created'].extend(ensured['tables_created'])
        for table, columns in migrated['columns_added'].items():
            result['columns_added'].setdefault(table, []).extend(columns)
        result['tables_rebuilt'].extend(migrated['tables_rebuilt'])

    return result


def status(engine: Engine,
           directory: str | Path | None = None) -> dict:
    """Applied / pending / failed summary for every registered migration."""
    migrations = load_migrations(directory)
    success: dict[str, dict] = {}
    failed: dict[str, dict] = {}
    for entry in _read_ledger(engine):
        migration_id = entry['migration_id']
        if not migration_id:
            continue
        if entry['success']:
            success[migration_id] = entry
        elif migration_id not in success:
            failed[migration_id] = entry

    rows: list[dict] = []
    applied: list[str] = []
    pending_ids: list[str] = []
    failed_ids: list[str] = []
    checksum_mismatches: list[str] = []
    for migration in migrations:
        if migration.id in success:
            state = 'applied'
            applied.append(migration.id)
            entry = success[migration.id]
            recorded = entry.get('checksum')
            checksum_ok = (recorded is None or not recorded
                           or recorded == migration.checksum)
            if not checksum_ok:
                checksum_mismatches.append(migration.id)
        elif migration.id in failed:
            state = 'failed'
            failed_ids.append(migration.id)
            entry = failed[migration.id]
            checksum_ok = True
        else:
            state = 'pending'
            pending_ids.append(migration.id)
            entry = None
            checksum_ok = True
        rows.append({
            'id': migration.id,
            'description': migration.description,
            'state': state,
            'destructive': migration.destructive,
            'checksum': migration.checksum,
            'recorded_checksum': entry.get('checksum') if entry else None,
            'checksum_ok': checksum_ok,
            'applied_at': entry['applied_at'] if entry else None,
            'changes': entry['changes'] if entry else [],
        })

    return {
        'migrations': rows,
        'applied': applied,
        'pending': pending_ids,
        'failed': failed_ids,
        'checksum_mismatches': checksum_mismatches,
        'total': len(rows),
        'in_sync': (not pending_ids and not failed_ids
                    and not checksum_mismatches),
    }


def db_version(engine: Engine,
               directory: str | Path | None = None) -> dict:
    """Return the database schema version summary for *engine*.

    ``current`` is the highest applied migration in registry order (or None on
    an empty/unmigrated database); ``head`` is the newest declared migration.
    Checksum mismatches mean an applied migration file changed after it was
    recorded (drift) and keep ``in_sync`` false.
    """
    report = status(engine, directory)
    migrations = load_migrations(directory)
    applied_ids_set = set(report['applied'])
    current = None
    current_number = 0
    for migration in migrations:
        if migration.id in applied_ids_set:
            current = migration.id
            current_number = migration.number
    head = migrations[-1] if migrations else None
    return {
        'current': current,
        'current_number': current_number,
        'head': head.id if head else None,
        'head_number': head.number if head else 0,
        'outdated': bool(report['pending']),
        'pending': report['pending'],
        'failed': report['failed'],
        'checksum_mismatches': report['checksum_mismatches'],
        'in_sync': report['in_sync'],
        'total': report['total'],
        'applied_count': len(report['applied']),
    }


def create_migration(slug: str, description: str | None = None,
                     directory: str | Path | None = None) -> Path:
    """Create the next numbered migration spec without overwriting anything.

    The returned file contains an empty ``operations`` list; fill it and run
    ``manage.py schema-migrate`` (or ``--dry-run`` first).
    """
    clean = re.sub(r'[^a-z0-9]+', '-', (slug or '').strip().lower()).strip('-')
    if not clean:
        raise QFMigrationError('migration slug is required (lowercase letters, numbers, hyphens)')
    base = Path(directory) if directory is not None else default_migrations_dir()
    base.mkdir(parents=True, exist_ok=True)
    existing = sorted(base.glob('*.yaml'))
    numbers = []
    for path in existing:
        match = MIGRATION_ID_RE.match(path.stem)
        if match:
            numbers.append(int(match.group('number')))
    number = (max(numbers) + 1) if numbers else 1
    migration_id = f'{number:04d}-{clean}'
    target = base / f'{migration_id}.yaml'
    if target.exists():
        raise QFMigrationError(f'migration {migration_id!r} already exists')
    desc = (description or clean.replace('-', ' ')).strip()
    target.write_text(
        f'id: {migration_id}\n'
        f'description: {desc}\n'
        f'operations: []\n',
        encoding='utf-8',
    )
    return target
