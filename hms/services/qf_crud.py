"""Coarse table-level CRUD permissions for the QF DB registry.

``qf/db/permissions/crud.yaml`` is the first permission gate: may a role touch
a table at all? The row/field-level equation layer lives in
``qf/db/permissions/rules.yaml`` and is evaluated separately.

Public contract::

    load_crud()                     -> {table: {read/create/update/delete: [roles]}}
    validate()                      -> list[str]  (empty means valid)
    allowed(table, operation, actor) -> bool
    require(table, operation, actor) -> None, raises QFCrudError on denial
    coverage()                      -> table/operation counts and unguarded tables

The module is independent of the Flask app and the database, so it can be used
by commands, queries, tests and the data layer. An actor may be a role name, a
mapping with ``role``/``role_name``, or an object with ``.role.name``.
"""
from __future__ import annotations

import os

from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError

ROLES = (
    'Admin',
    'Doctor',
    'Nurse',
    'Receptionist',
    'Lab Technician',
    'Blood Bank Doctor',
    'Pharmacist',
    'User',
)
OPERATIONS = ('read', 'create', 'update', 'delete')
WRITE_OPERATIONS = ('create', 'update', 'delete')

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def default_db_dir() -> Path:
    try:
        from hms.services.qf_releases import active_runtime_paths
        override = active_runtime_paths()
        if override and override.get('db_dir'):
            return Path(override['db_dir']).resolve()
    except ImportError:
        pass
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve()
    return PROJECT_ROOT / 'qf' / 'db'


DEFAULT_DB_DIR = default_db_dir()


class QFCrudError(Exception):
    """Unknown table/operation/role or a malformed CRUD contract."""


# ---------------------------------------------------------------------------
# YAML loading
# ---------------------------------------------------------------------------

class _UniqueKeyLoader(getattr(yaml, 'CSafeLoader',
                             yaml.SafeLoader)):
    """SafeLoader that rejects duplicate mapping keys instead of hiding them."""


def _construct_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConstructorError(
                None, None, f'duplicate key {key!r}', key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _db_dir(db_dir: str | Path | None = None) -> Path:
    return Path(db_dir).resolve() if db_dir else default_db_dir()


def load_manifest(db_dir: str | Path | None = None) -> dict:
    """Read ``qf/db/manifest.yaml`` and return its paths/packs contract."""
    path = _db_dir(db_dir) / 'manifest.yaml'
    if not path.exists():
        raise QFCrudError(f'DB manifest not found: {path}')
    try:
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise QFCrudError(f'{path}: invalid YAML: {exc}') from exc
    if not isinstance(data, dict):
        raise QFCrudError(f'{path}: top level must be a mapping')
    return data


def permissions_dir(db_dir: str | Path | None = None) -> Path:
    """Resolve the manifest's permissions path."""
    base = _db_dir(db_dir)
    paths = load_manifest(base).get('paths') or {}
    return base / (paths.get('permissions') or 'permissions')


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise QFCrudError(f'CRUD contract not found: {path}')
    try:
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise QFCrudError(f'{path}: invalid YAML: {exc}') from exc
    if not isinstance(data, dict):
        raise QFCrudError(f'{path}: top level must be a mapping')
    return data


def load_crud(path: str | Path | None = None,
              db_dir: str | Path | None = None) -> dict[str, dict]:
    """Load the coarse CRUD contract through the DB manifest."""
    target = Path(path) if path else permissions_dir(db_dir) / 'crud.yaml'
    document = _read_yaml(target)
    tables = document.get('tables')
    if not isinstance(tables, dict):
        raise QFCrudError(f'{target}: "tables" must be a mapping')
    return tables


def _pack_table_files(db_dir: str | Path | None = None) -> list[Path]:
    base = _db_dir(db_dir)
    manifest = load_manifest(base)
    paths = manifest.get('paths') or {}
    tables_dir = base / (paths.get('tables') or 'tables')
    files: list[Path] = []
    for pack in (manifest.get('packs') or {}).values():
        names = (pack or {}).get('tables') or []
        if isinstance(names, str):
            names = [names]
        files.extend(tables_dir / name for name in names)
    if not files and tables_dir.is_dir():
        files = sorted(tables_dir.glob('*.yaml'))
    return files


def known_tables(db_dir: str | Path | None = None) -> set[str]:
    """Known schema tables from ``qf/db/tables`` (legacy schema fallback)."""
    names: set[str] = set()
    for path in _pack_table_files(db_dir):
        if not path.exists():
            continue
        document = _read_yaml(path)
        tables = document.get('tables') or {}
        if isinstance(tables, dict):
            names.update(str(name) for name in tables)
    if names:
        return names
    # The consolidated qf/db/tables packs are built from these files. Keep the
    # validator useful while a worktree is mid-migration.
    fallback = PROJECT_ROOT / 'hms' / 'schema' / 'definitions'
    for path in sorted(fallback.glob('*.yaml')):
        document = _read_yaml(path)
        tables = document.get('tables') or {}
        if isinstance(tables, dict):
            names.update(str(name) for name in tables)
    return names


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(path: str | Path | None = None,
             db_dir: str | Path | None = None) -> list[str]:
    """Return every contract error; an empty list means the file is valid."""
    try:
        tables = load_crud(path, db_dir)
    except QFCrudError as exc:
        return [str(exc)]

    errors: list[str] = []
    known = known_tables(db_dir)
    if not tables:
        errors.append('no tables declared')

    for name in sorted(set(tables) - known):
        errors.append(f'{name}: unknown table (not in qf/db/tables)')
    for name in sorted(known - set(tables)):
        errors.append(f'{name}: table is missing from crud.yaml')

    for name, spec in tables.items():
        if not isinstance(spec, dict):
            errors.append(f'{name}: table spec must be a mapping')
            continue
        unknown_keys = set(spec) - set(OPERATIONS)
        for key in sorted(unknown_keys):
            errors.append(f'{name}: unknown operation {key!r}')
        for operation in OPERATIONS:
            if operation not in spec:
                errors.append(f'{name}: missing {operation} operation')
                continue
            roles = spec[operation]
            if not isinstance(roles, list):
                errors.append(f'{name}.{operation}: must be a list of roles')
                continue
            seen = set()
            for role in roles:
                if role not in ROLES:
                    errors.append(f'{name}.{operation}: unknown role {role!r}')
                if role in seen:
                    errors.append(
                        f'{name}.{operation}: duplicate role {role!r}')
                seen.add(role)
        if isinstance(spec.get('read'), list) and not spec['read']:
            errors.append(f'{name}: read must not be empty for a queried table')
    return errors


def validate_or_raise(path: str | Path | None = None,
                      db_dir: str | Path | None = None) -> None:
    errors = validate(path, db_dir)
    if errors:
        raise QFCrudError('; '.join(errors))


# ---------------------------------------------------------------------------
# Enforcement
# ---------------------------------------------------------------------------

def _role_name(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        for key in ('name', 'role', 'role_name'):
            name = _role_name(value.get(key))
            if name:
                return name
        return None
    name = getattr(value, 'name', None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def actor_role(actor) -> str | None:
    """Resolve a role name from a role string, mapping or user-like object."""
    if actor is None:
        return None
    if isinstance(actor, str):
        return _role_name(actor)
    if isinstance(actor, dict):
        for key in ('role', 'role_name'):
            name = _role_name(actor.get(key))
            if name:
                return name
        return None
    role = getattr(actor, 'role', None)
    name = _role_name(role)
    if name:
        return name
    return _role_name(getattr(actor, 'role_name', None))


def _table_spec(tables: dict, table: str) -> dict:
    spec = tables.get(table)
    if spec is None:
        raise QFCrudError(f'unknown table {table!r}')
    if not isinstance(spec, dict):
        raise QFCrudError(f'{table!r}: table spec must be a mapping')
    return spec


def allowed(table: str, operation: str, actor,
            tables: dict | None = None) -> bool:
    """Return whether ``actor`` may perform ``operation`` on ``table``.

    Unknown tables, operations and roles are hard errors: a typo must fail
    closed, never silently grant access. Admin breaks the glass for reads and
    writes; delete stays explicit so an immutable log cannot be erased.
    """
    contract = tables if tables is not None else load_crud()
    spec = _table_spec(contract, table)
    operation = (operation or '').strip().lower()
    if operation not in OPERATIONS:
        raise QFCrudError(f'unknown operation {operation!r}')

    role = actor_role(actor)
    if not role:
        raise QFCrudError('actor has no role')
    if role not in ROLES:
        raise QFCrudError(f'unknown role {role!r}')

    roles = spec.get(operation) or []
    if not isinstance(roles, list):
        raise QFCrudError(f'{table}.{operation}: must be a list of roles')
    if role == 'Admin' and (operation != 'delete' or role in roles):
        return True
    return role in roles


def require(table: str, operation: str, actor,
            tables: dict | None = None) -> None:
    """Raise a clear QFCrudError unless the actor is allowed."""
    if allowed(table, operation, actor, tables):
        return
    role = actor_role(actor) or 'unknown role'
    raise QFCrudError(
        f'role {role!r} may not {operation} table {table!r}')


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def coverage(tables: dict | None = None) -> dict:
    """Summarise table/operation coverage and tables with no user write path."""
    contract = tables if tables is not None else load_crud()
    tables_with_operation = {
        operation: sum(1 for spec in contract.values()
                       if isinstance(spec, dict) and spec.get(operation))
        for operation in OPERATIONS
    }
    allow_pairs = sum(
        len(spec.get(operation) or [])
        for spec in contract.values() if isinstance(spec, dict)
        for operation in OPERATIONS
    )
    unguarded = sorted(
        name for name, spec in contract.items()
        if isinstance(spec, dict)
        and not any(spec.get(operation) for operation in WRITE_OPERATIONS)
    )
    return {
        'tables': len(contract),
        'roles': len(ROLES),
        'operations': len(OPERATIONS),
        'tables_with_operation': tables_with_operation,
        'allow_pairs': allow_pairs,
        'unguarded_tables': unguarded,
    }
