"""Qrokflow-native database schema engine (Plan 21).

``qf/db/tables/*.yaml`` (resolved through ``qf/db/manifest.yaml``) is the
source of truth for table creation, column/index/foreign-key definitions,
schema diffing and auto-migration. ``hms/schema/definitions`` is only a
compatibility fallback for forks that have not migrated yet. SQLAlchemy models
remain the ORM mapping; Alembic is a legacy connector.

Public contract::

    load_schema(directory=None) -> dict[str, TableSpec]
    build_metadata(schema=None) -> MetaData
    diff_schema(engine, schema=None) -> dict
    ensure_schema(engine, schema=None) -> dict
    auto_migrate(engine, schema=None, allow_destructive=False) -> dict
    schema_status(engine) -> dict
"""
from __future__ import annotations

import os

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    Time,
    TIMESTAMP,
    UniqueConstraint,
    func,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from yaml.constructor import ConstructorError
from yaml.resolver import BaseResolver

from hms.services import qf_db


class QFSchemaError(Exception):
    """Raised for malformed YAML, unknown types or unresolvable references."""


DEFAULT_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schema' / 'definitions'
DEFAULT_DB_DIR = Path(os.environ.get(
    'QF_DB_DIR', Path(__file__).resolve().parents[2] / 'qf' / 'db'))

# Tables owned by machinery, not by the application schema. They are excluded
# from ``extra_tables`` so a healthy database reports a clean diff.
ENGINE_TABLES = frozenset({'alembic_version', 'qf_schema_migrations'})

TYPE_NAMES = {
    'integer', 'bigint', 'string', 'text', 'boolean', 'date', 'timestamp',
    'datetime', 'time', 'float', 'numeric', 'json', 'blob',
}

COLUMN_KEYS = {
    'type', 'primary_key', 'nullable', 'unique', 'autoincrement', 'default',
    'server_default', 'index',
}
TABLE_KEYS = {'description', 'columns', 'indexes', 'foreign_keys',
              'unique_constraints'}
INDEX_KEYS = {'name', 'columns', 'unique'}
UNIQUE_KEYS = {'name', 'columns'}
FOREIGN_KEY_KEYS = {'columns', 'target', 'ondelete', 'onupdate', 'name'}


# ---------------------------------------------------------------------------
# Spec model
# ---------------------------------------------------------------------------

@dataclass
class ColumnSpec:
    name: str
    type: str
    primary_key: bool = False
    nullable: bool = True
    unique: bool = False
    autoincrement: bool = False
    default: Any = None
    has_default: bool = False
    server_default: Any = None
    has_server_default: bool = False
    index: bool = False


@dataclass
class IndexSpec:
    name: str
    columns: list[str]
    unique: bool = False


@dataclass
class UniqueConstraintSpec:
    columns: list[str]
    name: str | None = None


@dataclass
class ForeignKeySpec:
    columns: list[str]
    target: str
    ondelete: str | None = None
    onupdate: str | None = None
    name: str | None = None

    @property
    def target_table(self) -> str:
        return self.target.rsplit('.', 1)[0]

    @property
    def target_column(self) -> str:
        return self.target.rsplit('.', 1)[1]


@dataclass
class TableSpec:
    name: str
    columns: dict[str, ColumnSpec] = field(default_factory=dict)
    indexes: list[IndexSpec] = field(default_factory=list)
    unique_constraints: list[UniqueConstraintSpec] = field(default_factory=list)
    foreign_keys: list[ForeignKeySpec] = field(default_factory=list)
    description: str | None = None
    version: int = 1
    source: str | None = None


# ---------------------------------------------------------------------------
# YAML loading + validation
# ---------------------------------------------------------------------------

class _UniqueKeyLoader(getattr(yaml, 'CSafeLoader',
                             yaml.SafeLoader)):
    """SafeLoader that rejects duplicate mapping keys instead of last-wins."""


def _construct_mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConstructorError(
                'while constructing a mapping', node.start_mark,
                f'found duplicate key {key!r}', key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _load_yaml_file(path: Path) -> dict:
    try:
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_UniqueKeyLoader)
    except ConstructorError as exc:
        mark = getattr(exc, 'problem_mark', None)
        where = f'{path.name}:{mark.line + 1}' if mark else path.name
        raise QFSchemaError(f'{where}: {exc.problem}') from exc
    except yaml.YAMLError as exc:
        raise QFSchemaError(f'{path.name}: invalid YAML: {exc}') from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise QFSchemaError(f'{path.name}: top level must be a mapping')
    return data


def _require_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise QFSchemaError(f'{where}: expected true/false, got {value!r}')
    return value


def _column_name(name: Any, where: str) -> str:
    name = str(name)
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
        raise QFSchemaError(f'{where}: invalid column name {name!r}')
    return name


def _table_name(name: Any, where: str) -> str:
    name = str(name)
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name):
        raise QFSchemaError(f'{where}: invalid table name {name!r}')
    return name


def parse_type(spec: str):
    """Parse a Plan 21 type string into a SQLAlchemy type instance."""
    if not isinstance(spec, str) or not spec.strip():
        raise QFSchemaError(f'unknown type {spec!r}')
    match = re.fullmatch(r'\s*([A-Za-z_]+)\s*(?:\(\s*([^)]*)\s*\))?\s*',
                         spec)
    if not match:
        raise QFSchemaError(f'unknown type {spec!r}')
    name = match.group(1).lower()
    args = [part.strip() for part in (match.group(2) or '').split(',')
            if part.strip()]
    if name not in TYPE_NAMES:
        raise QFSchemaError(f'unknown type {spec!r}')

    def _int_arg(position: int, label: str) -> int:
        if len(args) <= position:
            raise QFSchemaError(f'{name} requires {label} in {spec!r}')
        try:
            value = int(args[position])
        except ValueError as exc:
            raise QFSchemaError(f'{name} has non-integer {label} in {spec!r}') from exc
        if value <= 0:
            raise QFSchemaError(f'{name} has non-positive {label} in {spec!r}')
        return value

    if name == 'integer':
        return Integer()
    if name == 'bigint':
        return BigInteger()
    if name == 'string':
        return String(_int_arg(0, 'length')) if args else String()
    if name == 'text':
        return Text()
    if name == 'boolean':
        return Boolean()
    if name == 'date':
        return Date()
    if name in ('timestamp', 'datetime'):
        return TIMESTAMP()
    if name == 'time':
        return Time()
    if name == 'float':
        return Float()
    if name == 'numeric':
        if len(args) >= 2:
            return Numeric(_int_arg(0, 'precision'), _int_arg(1, 'scale'))
        if len(args) == 1:
            return Numeric(_int_arg(0, 'precision'))
        return Numeric()
    if name == 'json':
        return JSON()
    if name == 'blob':
        return LargeBinary()
    raise QFSchemaError(f'unknown type {spec!r}')  # pragma: no cover


def _parse_column(table: str, name: str, raw: Any, source: str,
                  version: int) -> ColumnSpec:
    where = f'{source}:{table}.{name}'
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise QFSchemaError(f'{where}: column definition must be a mapping')
    unknown = set(raw) - COLUMN_KEYS
    if unknown:
        raise QFSchemaError(f'{where}: unknown column key(s) {sorted(unknown)}')
    if 'type' not in raw:
        raise QFSchemaError(f'{where}: column is missing type')
    type_name = raw['type']
    parse_type(type_name)  # validation
    primary_key = _require_bool(raw.get('primary_key', False), f'{where}.primary_key')
    nullable = _require_bool(raw.get('nullable', not primary_key), f'{where}.nullable')
    if primary_key:
        nullable = False
    unique = _require_bool(raw.get('unique', False), f'{where}.unique')
    autoincrement = _require_bool(raw.get('autoincrement', False),
                                  f'{where}.autoincrement')
    index = _require_bool(raw.get('index', False), f'{where}.index')
    if autoincrement and not primary_key:
        raise QFSchemaError(f'{where}: autoincrement requires primary_key')
    if autoincrement and str(type_name).lower() not in ('integer', 'bigint'):
        raise QFSchemaError(f'{where}: autoincrement requires an integer type')
    has_default = 'default' in raw
    default = raw.get('default')
    if has_default and isinstance(default, (dict, list)):
        raise QFSchemaError(f'{where}: default must be a scalar')
    has_server_default = 'server_default' in raw
    server_default = raw.get('server_default')
    if has_server_default and isinstance(server_default, (dict, list)):
        raise QFSchemaError(f'{where}: server_default must be a scalar')
    return ColumnSpec(
        name=name,
        type=str(type_name),
        primary_key=primary_key,
        nullable=nullable,
        unique=unique,
        autoincrement=autoincrement,
        default=default,
        has_default=has_default,
        server_default=server_default,
        has_server_default=has_server_default,
        index=index,
    )


def _parse_table(name: str, raw: Any, source: str, version: int) -> TableSpec:
    where = f'{source}:{name}'
    if not isinstance(raw, dict):
        raise QFSchemaError(f'{where}: table definition must be a mapping')
    unknown = set(raw) - TABLE_KEYS
    if unknown:
        raise QFSchemaError(f'{where}: unknown table key(s) {sorted(unknown)}')
    raw_columns = raw.get('columns')
    if not isinstance(raw_columns, dict) or not raw_columns:
        raise QFSchemaError(f'{where}: columns must be a non-empty mapping')

    columns: dict[str, ColumnSpec] = {}
    for column_name, column_raw in raw_columns.items():
        clean = _column_name(column_name, where)
        columns[clean] = _parse_column(name, clean, column_raw, source, version)

    indexes: list[IndexSpec] = []
    names: set[str] = set()
    for entry in raw.get('indexes') or []:
        if not isinstance(entry, dict):
            raise QFSchemaError(f'{where}: index entry must be a mapping')
        unknown = set(entry) - INDEX_KEYS
        if unknown:
            raise QFSchemaError(f'{where}: unknown index key(s) {sorted(unknown)}')
        index_name = entry.get('name')
        if not isinstance(index_name, str) or not index_name:
            raise QFSchemaError(f'{where}: index is missing name')
        if index_name in names:
            raise QFSchemaError(f'{where}: duplicate index name {index_name!r}')
        names.add(index_name)
        index_columns = entry.get('columns')
        if not isinstance(index_columns, list) or not index_columns:
            raise QFSchemaError(f'{where}: index {index_name!r} needs columns')
        for column_name in index_columns:
            if column_name not in columns:
                raise QFSchemaError(
                    f'{where}: index {index_name!r} references unknown column '
                    f'{column_name!r}')
        indexes.append(IndexSpec(
            name=index_name,
            columns=[str(column_name) for column_name in index_columns],
            unique=_require_bool(entry.get('unique', False),
                                 f'{where}.indexes.{index_name}.unique')))

    unique_constraints: list[UniqueConstraintSpec] = []
    for entry in raw.get('unique_constraints') or []:
        if not isinstance(entry, dict):
            raise QFSchemaError(f'{where}: unique_constraint entry must be a mapping')
        unknown = set(entry) - UNIQUE_KEYS
        if unknown:
            raise QFSchemaError(
                f'{where}: unknown unique_constraint key(s) {sorted(unknown)}')
        unique_columns = entry.get('columns')
        if not isinstance(unique_columns, list) or not unique_columns:
            raise QFSchemaError(f'{where}: unique constraint needs columns')
        for column_name in unique_columns:
            if column_name not in columns:
                raise QFSchemaError(
                    f'{where}: unique constraint references unknown column '
                    f'{column_name!r}')
        unique_constraints.append(UniqueConstraintSpec(
            columns=[str(column_name) for column_name in unique_columns],
            name=entry.get('name')))

    foreign_keys: list[ForeignKeySpec] = []
    for entry in raw.get('foreign_keys') or []:
        if not isinstance(entry, dict):
            raise QFSchemaError(f'{where}: foreign_key entry must be a mapping')
        unknown = set(entry) - FOREIGN_KEY_KEYS
        if unknown:
            raise QFSchemaError(
                f'{where}: unknown foreign_key key(s) {sorted(unknown)}')
        fk_columns = entry.get('columns')
        if not isinstance(fk_columns, list) or not fk_columns:
            raise QFSchemaError(f'{where}: foreign key needs columns')
        for column_name in fk_columns:
            if column_name not in columns:
                raise QFSchemaError(
                    f'{where}: foreign key references unknown column '
                    f'{column_name!r}')
        target = entry.get('target')
        if not isinstance(target, str) or target.count('.') != 1:
            raise QFSchemaError(
                f'{where}: foreign key target must be "table.column"')
        target_table, target_column = target.split('.')
        if not target_table or not target_column:
            raise QFSchemaError(f'{where}: invalid foreign key target {target!r}')
        foreign_keys.append(ForeignKeySpec(
            columns=[str(column_name) for column_name in fk_columns],
            target=target,
            ondelete=entry.get('ondelete'),
            onupdate=entry.get('onupdate'),
            name=entry.get('name')))

    return TableSpec(
        name=name,
        columns=columns,
        indexes=indexes,
        unique_constraints=unique_constraints,
        foreign_keys=foreign_keys,
        description=raw.get('description'),
        version=version,
        source=source,
    )


def _check_foreign_key_targets(merged: dict[str, TableSpec]) -> None:
    for spec in merged.values():
        for fk in spec.foreign_keys:
            if fk.target_table not in merged:
                raise QFSchemaError(
                    f'{spec.source}:{spec.name}: foreign key target table '
                    f'{fk.target_table!r} is not defined')
            target = merged[fk.target_table]
            if fk.target_column not in target.columns:
                raise QFSchemaError(
                    f'{spec.source}:{spec.name}: foreign key target column '
                    f'{fk.target!r} does not exist')


def _merge_tables(tables: dict[str, dict], sources: dict[str, str],
                  versions: dict[str, int] | None = None) -> dict[str, TableSpec]:
    merged: dict[str, TableSpec] = {}
    origins: dict[str, str] = {}
    for raw_name, raw_table in tables.items():
        source = sources.get(raw_name, '<registry>')
        name = _table_name(raw_name, source)
        if name in merged:
            raise QFSchemaError(
                f'{source}:{name}: duplicate table already defined in '
                f'{origins[name]}')
        version = (versions or {}).get(source, 1)
        merged[name] = _parse_table(name, raw_table, source, version)
        origins[name] = source
    _check_foreign_key_targets(merged)
    return dict(sorted(merged.items()))


def _load_definition_directory(base: Path) -> dict[str, TableSpec]:
    """Legacy compatibility loader for ``hms/schema/definitions``."""
    if not base.is_dir():
        raise QFSchemaError(f'schema directory not found: {base}')
    files = sorted(base.glob('*.yaml'))
    if not files:
        raise QFSchemaError(f'no schema definitions found in {base}')

    tables: dict[str, dict] = {}
    sources: dict[str, str] = {}
    versions: dict[str, int] = {}
    for path in files:
        data = _load_yaml_file(path)
        version = data.get('version', 1)
        try:
            version = int(version)
        except (TypeError, ValueError) as exc:
            raise QFSchemaError(f'{path.name}: version must be an integer') from exc
        versions[path.name] = version
        raw_tables = data.get('tables') or {}
        if not isinstance(raw_tables, dict):
            raise QFSchemaError(f'{path.name}: tables must be a mapping')
        for raw_name, raw_table in raw_tables.items():
            name = _table_name(raw_name, path.name)
            if name in tables:
                raise QFSchemaError(
                    f'{path.name}:{name}: duplicate table already defined in '
                    f'{sources[name]}')
            tables[name] = raw_table
            sources[name] = path.name
    return _merge_tables(tables, sources, versions)


def _load_registry(base: Path | None = None) -> dict[str, TableSpec]:
    """Load tables from the consolidated qf/db manifest."""
    try:
        tables, sources = qf_db.load_tables(path=base, include_sources=True)
    except qf_db.QFDBError as exc:
        raise QFSchemaError(f'qf/db registry: {exc}') from exc
    if not tables:
        raise QFSchemaError(f'no registry tables found in {base or DEFAULT_DB_DIR}')
    return _merge_tables(tables, sources)


def load_schema(directory: str | Path | None = None) -> dict[str, TableSpec]:
    """Load and merge table definitions.

    With no argument, ``qf/db/manifest.yaml`` is authoritative. If that
    manifest is absent (an unconverted fork), the legacy
    ``hms/schema/definitions`` directory is used for compatibility. An explicit
    *directory* still loads every ``*.yaml`` in it, and an explicit manifest
    file path is accepted too.
    """
    if directory is None:
        manifest = DEFAULT_DB_DIR / 'manifest.yaml'
        if manifest.is_file():
            schema = _load_registry(manifest)
        else:
            schema = _load_definition_directory(DEFAULT_SCHEMA_DIR)
        return _merge_installed_pack_tables(schema)

    base = Path(directory)
    if base.is_file():
        schema = _load_registry(base)
    else:
        schema = _load_definition_directory(base)
    project_root = _manifest_project_root(base)
    if project_root is not None:
        return _merge_installed_pack_tables(schema, root=project_root)
    return schema


def _manifest_project_root(base: Path) -> Path | None:
    """Return the project root for an explicit qf/db manifest path, if any."""
    resolved = base.resolve()
    if resolved.is_file():
        if resolved.parent.name == 'db' and resolved.parent.parent.name == 'qf':
            root = resolved.parent.parent.parent
            if (root / 'qf' / 'packs.lock.yaml').is_file() or (
                    root / 'packs.lock.yaml').is_file() or (
                    root / 'packs').is_dir():
                return root
    elif resolved.is_dir():
        if resolved.name == 'db' and resolved.parent.name == 'qf':
            root = resolved.parent.parent
            if (root / 'qf' / 'packs.lock.yaml').is_file() or (
                    root / 'packs.lock.yaml').is_file() or (
                    root / 'packs').is_dir():
                return root
    return None


def _merge_installed_pack_tables(schema: dict[str, TableSpec],
                                 root=None) -> dict[str, TableSpec]:
    """Overlay tables from enabled installed packs recorded in the lockfile."""
    try:
        from hms.services import qf_packs
        files = qf_packs.enabled_pack_table_files(root)
    except Exception:
        return schema
    if not files:
        return schema
    merged = dict(schema)
    for _pack_name, path in files:
        try:
            data = _load_yaml_file(path)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        raw_tables = data.get('tables') or {}
        if not isinstance(raw_tables, dict):
            continue
        try:
            version = int(data.get('version', 1) or 1)
        except (TypeError, ValueError):
            version = 1
        for raw_name, raw_spec in raw_tables.items():
            name = str(raw_name)
            if name in merged or not isinstance(raw_spec, dict):
                continue
            try:
                merged[name] = _parse_table(name, raw_spec, str(path), version)
            except Exception:
                continue
    known = set(merged)
    for spec in merged.values():
        spec.foreign_keys = [
            fk for fk in spec.foreign_keys if fk.target_table in known
        ]
    return merged


# ---------------------------------------------------------------------------
# Metadata construction
# ---------------------------------------------------------------------------

def _default_sql(value: Any) -> str:
    """Return a SQL literal for a Plan 21 default token."""
    if isinstance(value, bool):
        return '1' if value else '0'
    if value is None:
        return 'NULL'
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ('current_timestamp', 'now'):
            return 'CURRENT_TIMESTAMP'
        if token == 'current_date':
            return 'CURRENT_DATE'
        return "'" + value.replace("'", "''") + "'"
    raise QFSchemaError(f'unsupported default {value!r}')


def _column_default(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in ('current_timestamp',
                                                            'now'):
        return func.current_timestamp()
    if isinstance(value, str) and value.strip().lower() == 'current_date':
        return func.current_date()
    return text(_default_sql(value))


def _expected_indexes(spec: TableSpec) -> list[IndexSpec]:
    """Explicit indexes plus indexes implied by ``Column(index: true)``."""
    result = list(spec.indexes)
    names = {index.name for index in result}
    for column in spec.columns.values():
        if not column.index:
            continue
        name = f'ix_{spec.name}_{column.name}'
        if name in names:
            continue
        result.append(IndexSpec(name=name, columns=[column.name]))
        names.add(name)
    return result


def build_metadata(schema: dict[str, TableSpec] | None = None) -> MetaData:
    """Build a SQLAlchemy ``MetaData`` from the YAML schema."""
    schema = schema or load_schema()
    metadata = MetaData()

    for name, spec in schema.items():
        columns = []
        for column in spec.columns.values():
            kwargs: dict[str, Any] = {}
            if column.primary_key:
                kwargs['primary_key'] = True
            if not column.nullable:
                kwargs['nullable'] = False
            if column.unique:
                kwargs['unique'] = True
            if column.autoincrement and column.primary_key:
                kwargs['autoincrement'] = True
            if column.has_server_default:
                kwargs['server_default'] = _column_default(column.server_default)
            elif column.has_default:
                kwargs['server_default'] = _column_default(column.default)
            columns.append(Column(column.name, parse_type(column.type), **kwargs))
        Table(name, metadata, *columns)

    for name, spec in schema.items():
        table = metadata.tables[name]
        for unique in spec.unique_constraints:
            table.append_constraint(
                UniqueConstraint(*unique.columns, name=unique.name))
        for fk in spec.foreign_keys:
            table.append_constraint(ForeignKeyConstraint(
                fk.columns, [fk.target], ondelete=fk.ondelete,
                onupdate=fk.onupdate, name=fk.name))
        for index in _expected_indexes(spec):
            Index(index.name, *[table.c[column] for column in index.columns],
                  unique=index.unique)
    return metadata


# ---------------------------------------------------------------------------
# Diffing
# ---------------------------------------------------------------------------

def _normalise_type(type_: Any) -> str:
    value = str(type_).strip().lower()
    value = re.sub(r'\s+', '', value)
    value = value.replace('character varying', 'string')
    value = value.replace('nvarchar', 'string')
    value = value.replace('varchar', 'string')
    value = value.replace('jsonb', 'json')
    value = value.replace('decimal', 'numeric')
    value = value.replace('doubleprecision', 'float')
    if value.startswith('datetime'):
        value = 'timestamp' + value[len('datetime'):]
    return value


def _live_index_names(inspector, table: str) -> set[str]:
    return {index.get('name') for index in inspector.get_indexes(table)}


def _live_unique_columns(inspector, table: str) -> set[tuple[str, ...]]:
    constraints = inspector.get_unique_constraints(table)
    result = set()
    for constraint in constraints:
        columns = constraint.get('column_names') or ()
        result.add(tuple(sorted(str(column) for column in columns)))
    # A unique index created by the QF engine (safe add-column path) is
    # semantically the same guarantee as a named unique constraint.
    for index in inspector.get_indexes(table):
        if index.get('unique'):
            columns = index.get('column_names') or ()
            result.add(tuple(sorted(str(column) for column in columns)))
    return result


def diff_schema(engine: Engine, schema: dict[str, TableSpec] | None = None) -> dict:
    """Compare YAML with the live database."""
    schema = schema or load_schema()
    inspector = inspect(engine)
    live = set(inspector.get_table_names())
    missing_tables = sorted(set(schema) - live)
    extra_tables = sorted(live - set(schema) - ENGINE_TABLES)

    missing_columns: dict[str, list[str]] = {}
    extra_columns: dict[str, list[str]] = {}
    missing_indexes: list[dict] = []
    missing_unique_constraints: list[dict] = []
    type_mismatches: dict[str, dict[str, dict]] = {}
    nullability_mismatches: dict[str, dict[str, dict]] = {}

    for name in sorted(schema):
        spec = schema[name]
        if name not in live:
            continue
        live_columns = {column['name']: column
                        for column in inspector.get_columns(name)}
        absent = [column for column in spec.columns
                  if column not in live_columns]
        if absent:
            missing_columns[name] = absent
        extra = sorted(set(live_columns) - set(spec.columns))
        if extra:
            extra_columns[name] = extra

        for column_name, column_spec in spec.columns.items():
            if column_name not in live_columns:
                continue
            expected = _normalise_type(parse_type(column_spec.type))
            actual = _normalise_type(live_columns[column_name]['type'])
            if expected != actual:
                type_mismatches.setdefault(name, {})[column_name] = {
                    'expected': column_spec.type,
                    'actual': str(live_columns[column_name]['type']),
                }
            live_nullable = bool(live_columns[column_name].get('nullable', True))
            if live_nullable != column_spec.nullable:
                nullability_mismatches.setdefault(name, {})[column_name] = {
                    'expected': column_spec.nullable,
                    'actual': live_nullable,
                }

        present_indexes = _live_index_names(inspector, name)
        for index in _expected_indexes(spec):
            if index.name not in present_indexes:
                missing_indexes.append({
                    'table': name,
                    'name': index.name,
                    'columns': list(index.columns),
                    'unique': index.unique,
                })

        expected_unique = {
            tuple(sorted(unique.columns)) for unique in spec.unique_constraints
        }
        expected_unique.update(
            (column.name,) for column in spec.columns.values() if column.unique)
        for columns in sorted(expected_unique - _live_unique_columns(inspector, name)):
            missing_unique_constraints.append({
                'table': name,
                'columns': list(columns),
            })

    return {
        'missing_tables': missing_tables,
        'extra_tables': extra_tables,
        'missing_columns': missing_columns,
        'extra_columns': extra_columns,
        'missing_indexes': missing_indexes,
        'missing_unique_constraints': missing_unique_constraints,
        'type_mismatches': type_mismatches,
        'nullability_mismatches': nullability_mismatches,
    }


def _diff_is_empty(diff: dict) -> bool:
    return not any((
        diff['missing_tables'], diff['missing_columns'], diff['missing_indexes'],
        diff['missing_unique_constraints'], diff['type_mismatches'],
        diff['nullability_mismatches'],
    ))


def schema_status(engine: Engine,
                  schema: dict[str, TableSpec] | None = None) -> dict:
    """One status dict per YAML table."""
    schema = schema or load_schema()
    diff = diff_schema(engine, schema)
    missing_tables = set(diff['missing_tables'])
    status: dict[str, dict] = {}
    for name in sorted(schema):
        indexes = [entry for entry in diff['missing_indexes']
                   if entry['table'] == name]
        unique = [entry for entry in diff['missing_unique_constraints']
                  if entry['table'] == name]
        entry = {
            'in_sync': (
                name not in missing_tables
                and name not in diff['missing_columns']
                and name not in diff['extra_columns']
                and name not in diff['type_mismatches']
                and name not in diff['nullability_mismatches']
                and not indexes and not unique
            ),
            'missing': name in missing_tables,
            'missing_columns': diff['missing_columns'].get(name, []),
            'extra_columns': diff['extra_columns'].get(name, []),
            'missing_indexes': indexes,
            'missing_unique_constraints': unique,
            'type_mismatches': diff['type_mismatches'].get(name, {}),
            'nullability_mismatches': diff['nullability_mismatches'].get(name, {}),
        }
        status[name] = entry
    return status


# ---------------------------------------------------------------------------
# Creation / migration
# ---------------------------------------------------------------------------

def _create_tables(engine: Engine, schema: dict[str, TableSpec],
                   metadata: MetaData) -> list[str]:
    inspector = inspect(engine)
    live = set(inspector.get_table_names())
    missing = [name for name in schema if name not in live]
    if missing:
        metadata.create_all(
            bind=engine,
            tables=[metadata.tables[name] for name in missing],
            checkfirst=True,
        )
    return missing


def _create_indexes(engine: Engine, schema: dict[str, TableSpec],
                    metadata: MetaData) -> tuple[list[dict], list[dict]]:
    inspector = inspect(engine)
    live = set(inspector.get_table_names())
    created: list[dict] = []
    skipped: list[dict] = []
    for name in sorted(schema):
        if name not in live:
            continue
        spec = schema[name]
        present_columns = {column['name']
                           for column in inspector.get_columns(name)}
        present_indexes = _live_index_names(inspector, name)
        for index in _expected_indexes(spec):
            if index.name in present_indexes:
                continue
            missing_columns = [column for column in index.columns
                               if column not in present_columns]
            if missing_columns:
                skipped.append({
                    'table': name,
                    'index': index.name,
                    'reason': f'columns not present: {missing_columns}',
                })
                continue
            try:
                metadata.tables[name].indexes  # ensure metadata owns the table
                match = next((candidate for candidate in
                              metadata.tables[name].indexes
                              if candidate.name == index.name), None)
                if match is None:
                    match = Index(
                        index.name,
                        *[metadata.tables[name].c[column]
                          for column in index.columns],
                        unique=index.unique,
                    )
                match.create(bind=engine, checkfirst=True)
                present_indexes.add(index.name)
                created.append({
                    'table': name,
                    'name': index.name,
                    'columns': list(index.columns),
                    'unique': index.unique,
                })
            except SQLAlchemyError as exc:
                skipped.append({
                    'table': name,
                    'index': index.name,
                    'reason': str(exc),
                })
    return created, skipped


def _create_unique_constraints(engine: Engine, schema: dict[str, TableSpec],
                               metadata: MetaData) -> tuple[list[dict], list[dict]]:
    """Add missing unique guarantees as unique indexes (safe, additive)."""
    inspector = inspect(engine)
    live = set(inspector.get_table_names())
    created: list[dict] = []
    skipped: list[dict] = []
    for name in sorted(schema):
        if name not in live:
            continue
        spec = schema[name]
        present_columns = {column['name']
                           for column in inspector.get_columns(name)}
        live_unique = _live_unique_columns(inspector, name)
        entries: list[tuple[list[str], str | None]] = [
            (list(unique.columns), unique.name)
            for unique in spec.unique_constraints
        ]
        entries.extend(([column.name], None)
                       for column in spec.columns.values() if column.unique)
        for columns, constraint_name in entries:
            key = tuple(sorted(columns))
            if key in live_unique:
                continue
            absent = [column for column in columns
                      if column not in present_columns]
            if absent:
                skipped.append({
                    'table': name,
                    'unique_columns': columns,
                    'reason': f'columns not present: {absent}',
                })
                continue
            index_name = (constraint_name
                          or f'ix_qf_uq_{name}_{"_".join(columns)}')
            try:
                Index(index_name,
                      *[metadata.tables[name].c[column] for column in columns],
                      unique=True).create(bind=engine, checkfirst=True)
                live_unique.add(key)
                created.append({
                    'table': name,
                    'name': index_name,
                    'columns': columns,
                })
            except SQLAlchemyError as exc:
                skipped.append({
                    'table': name,
                    'unique_columns': columns,
                    'reason': str(exc),
                })
    return created, skipped


def ensure_schema(engine: Engine,
                  schema: dict[str, TableSpec] | None = None) -> dict:
    """Create missing tables and indexes. Idempotent; never drops data."""
    schema = schema or load_schema()
    metadata = build_metadata(schema)
    tables_created = _create_tables(engine, schema, metadata)
    indexes_created, skipped = _create_indexes(engine, schema, metadata)
    unique_created, unique_skipped = _create_unique_constraints(
        engine, schema, metadata)
    return {
        'tables_created': tables_created,
        'indexes_created': indexes_created,
        'unique_constraints_created': unique_created,
        'skipped': skipped + unique_skipped,
    }


def _missing_columns(engine: Engine, schema: dict[str, TableSpec]) -> dict[str, list[str]]:
    inspector = inspect(engine)
    live = set(inspector.get_table_names())
    missing: dict[str, list[str]] = {}
    for name, spec in schema.items():
        if name not in live:
            continue
        live_columns = {column['name']
                        for column in inspector.get_columns(name)}
        absent = [column for column in spec.columns
                  if column not in live_columns]
        if absent:
            missing[name] = absent
    return missing


def _add_columns(engine: Engine, schema: dict[str, TableSpec]) -> tuple[dict[str, list[str]],
                                                                       list[dict]]:
    added: dict[str, list[str]] = {}
    skipped: list[dict] = []
    missing = _missing_columns(engine, schema)
    preparer = engine.dialect.identifier_preparer
    for table_name, columns in missing.items():
        for column_name in columns:
            column = schema[table_name].columns[column_name]
            if column.primary_key or column.autoincrement:
                skipped.append({
                    'table': table_name,
                    'column': column_name,
                    'reason': 'cannot add a primary-key/autoincrement column',
                })
                continue
            has_default = column.has_server_default or column.has_default
            default_value = (column.server_default if column.has_server_default
                             else column.default)
            default_sql = _default_sql(default_value) if has_default else None
            if not column.nullable and (not has_default or default_sql == 'NULL'):
                skipped.append({
                    'table': table_name,
                    'column': column_name,
                    'reason': 'NOT NULL column without a usable default',
                })
                continue
            type_sql = parse_type(column.type).compile(dialect=engine.dialect)
            statement = (
                f'ALTER TABLE {preparer.quote(table_name)} '
                f'ADD COLUMN {preparer.quote(column_name)} {type_sql}'
            )
            if not column.nullable:
                statement += ' NOT NULL'
            if default_sql is not None:
                statement += f' DEFAULT {default_sql}'
            try:
                with engine.begin() as connection:
                    connection.exec_driver_sql(statement)
            except SQLAlchemyError as exc:
                skipped.append({
                    'table': table_name,
                    'column': column_name,
                    'reason': str(exc),
                })
                continue
            added.setdefault(table_name, []).append(column_name)
    return added, skipped


def _rebuild_table(engine: Engine, schema: dict[str, TableSpec],
                   name: str) -> None:
    """SQLite create-copy-swap for a type/nullability change."""
    metadata = build_metadata(schema)
    table = metadata.tables[name]
    temp_name = f'__qf_rebuild_{name}'
    # Copy into a metadata that still knows every referenced table so foreign
    # keys resolve; only the temporary table is created.
    temp_metadata = build_metadata(schema)
    temp = temp_metadata.tables[name].to_metadata(temp_metadata,
                                                  name=temp_name)
    for index in list(temp.indexes):
        temp.indexes.discard(index)

    is_sqlite = engine.dialect.name == 'sqlite'
    with engine.connect() as connection:
        if is_sqlite:
            # PRAGMA foreign_keys is a no-op inside a transaction.
            connection.exec_driver_sql('PRAGMA foreign_keys=OFF')
            connection.commit()
        try:
            with connection.begin():
                connection.exec_driver_sql(
                    f'DROP TABLE IF EXISTS {temp_name}')
                temp_metadata.create_all(bind=connection, tables=[temp],
                                         checkfirst=False)
                common = [column.name for column in table.columns]
                quoted = [engine.dialect.identifier_preparer.quote(column)
                          for column in common]
                columns_sql = ', '.join(quoted)
                connection.exec_driver_sql(
                    f'INSERT INTO {temp_name} ({columns_sql}) '
                    f'SELECT {columns_sql} FROM {name}'
                )
                connection.exec_driver_sql(f'DROP TABLE {name}')
                connection.exec_driver_sql(
                    f'ALTER TABLE {temp_name} RENAME TO {name}')
            with connection.begin():
                for index in table.indexes:
                    index.create(bind=connection, checkfirst=True)
        finally:
            if is_sqlite:
                connection.exec_driver_sql('PRAGMA foreign_keys=ON')
                connection.commit()


_MIGRATIONS_METADATA = MetaData()
_MIGRATIONS_TABLE = Table(
    'qf_schema_migrations', _MIGRATIONS_METADATA,
    Column('id', Integer, primary_key=True),
    Column('version', Integer, nullable=False, default=1),
    Column('applied_at', TIMESTAMP, server_default=func.current_timestamp()),
    Column('changes', Text),
    Column('success', Boolean, nullable=False, default=True),
)


def _record_migration(engine: Engine, version: int, changes: list[dict],
                      success: bool) -> None:
    _MIGRATIONS_METADATA.create_all(bind=engine,
                                    tables=[_MIGRATIONS_TABLE],
                                    checkfirst=True)
    with engine.begin() as connection:
        connection.execute(_MIGRATIONS_TABLE.insert().values(
            version=version,
            changes=json.dumps(changes, default=str),
            success=success,
        ))


def _changes_for(result: dict) -> list[dict]:
    changes: list[dict] = []
    for table in result['tables_created']:
        changes.append({'type': 'create_table', 'table': table})
    for table, columns in result['columns_added'].items():
        for column in columns:
            changes.append({'type': 'add_column', 'table': table,
                            'column': column})
    for index in result['indexes_created']:
        changes.append({'type': 'create_index', 'table': index['table'],
                        'name': index['name'],
                        'columns': index['columns']})
    for unique in result['unique_constraints_created']:
        changes.append({'type': 'create_unique_constraint',
                        'table': unique['table'], 'name': unique['name'],
                        'columns': unique['columns']})
    for table in result['tables_rebuilt']:
        changes.append({'type': 'rebuild_table', 'table': table})
    return changes


def auto_migrate(engine: Engine,
                 schema: dict[str, TableSpec] | None = None,
                 allow_destructive: bool = False) -> dict:
    """Apply safe schema changes and log them to ``qf_schema_migrations``.

    Safe changes are create-table, add-column (nullable or defaulted) and
    create-index. Type/nullability changes are only applied when
    ``allow_destructive`` is explicitly true, using a SQLite batch rebuild.
    """
    schema = schema or load_schema()
    metadata = build_metadata(schema)
    result: dict[str, Any] = {
        'tables_created': [],
        'columns_added': {},
        'indexes_created': [],
        'unique_constraints_created': [],
        'tables_rebuilt': [],
        'skipped': [],
        'applied': 0,
        'changes': [],
    }
    version = max((spec.version for spec in schema.values()), default=1)

    try:
        result['tables_created'] = _create_tables(engine, schema, metadata)
        added, skipped = _add_columns(engine, schema)
        result['columns_added'] = added
        result['skipped'].extend(skipped)
        # Rebuild the metadata objects after column changes so index creation
        # sees the current tables.
        metadata = build_metadata(schema)
        indexes, index_skipped = _create_indexes(engine, schema, metadata)
        result['indexes_created'] = indexes
        result['skipped'].extend(index_skipped)
        unique_created, unique_skipped = _create_unique_constraints(
            engine, schema, metadata)
        result['unique_constraints_created'] = unique_created
        result['skipped'].extend(unique_skipped)

        if allow_destructive:
            diff = diff_schema(engine, schema)
            targets = sorted(set(diff['type_mismatches'])
                             | set(diff['nullability_mismatches']))
            for table in targets:
                _rebuild_table(engine, schema, table)
                result['tables_rebuilt'].append(table)
            if targets:
                # Indexes are recreated by _rebuild_table; refresh the report.
                refreshed = build_metadata(schema)
                result['indexes_created'], more_skipped = _create_indexes(
                    engine, schema, refreshed)
                result['skipped'].extend(more_skipped)
                result['unique_constraints_created'], more_unique_skipped = (
                    _create_unique_constraints(engine, schema, refreshed))
                result['skipped'].extend(more_unique_skipped)
    except Exception as exc:
        result['changes'] = _changes_for(result)
        try:
            _record_migration(engine, version, result['changes'], False)
        except Exception:  # pragma: no cover - best-effort failure logging
            pass
        raise QFSchemaError(f'auto_migrate failed: {exc}') from exc

    result['changes'] = _changes_for(result)
    result['applied'] = len(result['changes'])
    if result['applied']:
        _record_migration(engine, version, result['changes'], True)
    return result
