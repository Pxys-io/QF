"""Generic Firestore-style rule engine for the ``qf/db`` permission registry.

``qf/db/permissions/rules.yaml`` is the source of truth for row- and field-level
permission. This module loads it, validates it against the table registry and
evaluates an equation for an actor. Expressions are never executed as Python:
they are normalised and handed to :func:`hms.services.qf_language.safe_eval`,
which only accepts the documented AST subset.

Equation context::

    actor       -> object with ``id``, ``role`` (role name) and ``has(permission)``
    resource    -> the stored row (attribute or mapping access)
    data        -> the submitted payload
    table       -> the table name
    operation   -> read | create | update | delete

The registry spelling ``actor.has('view_patients')`` is normalised to a safe
membership test against the actor's capability set. Any unknown table,
operation, field or broken expression fails **closed** (denies).
"""
from __future__ import annotations

import os

import ast
import re
from functools import lru_cache
from pathlib import Path

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

from hms.services.qf_language import (EXPRESSION_FUNCTIONS, QFLanguageError,
                                      safe_eval)
from hms.utils import has_permission

ROOT = Path(__file__).resolve().parents[2]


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
    return ROOT / 'qf' / 'db'


def default_rules_path() -> Path:
    return default_db_dir() / 'permissions' / 'rules.yaml'


def default_tables_dir() -> Path:
    return default_db_dir() / 'tables'


DB_DIR = default_db_dir()
RULES_PATH = default_rules_path()
TABLES_DIR = default_tables_dir()
SCHEMA_DIR = ROOT / 'hms' / 'schema' / 'definitions'

OPERATIONS = ('read', 'create', 'update', 'delete')
FIELD_MODES = ('read', 'write')
CONTEXT_NAMES = frozenset({'actor', 'resource', 'data', 'table', 'operation'})
_ALLOWED_NAMES = CONTEXT_NAMES | frozenset(EXPRESSION_FUNCTIONS)

_HAS_CALL = re.compile(
    r"actor\.has\(\s*(['\"])([A-Za-z_][A-Za-z0-9_]*)\1\s*\)")


class RuleError(Exception):
    """A rule equation or the registry itself is unusable."""


class RuleActor:
    """Permission-aware actor wrapper exposed to an equation."""

    __slots__ = ('raw', 'id', 'role', 'permissions')

    def __init__(self, actor=None):
        role = getattr(actor, 'role', None) if actor is not None else None
        self.raw = actor
        self.id = getattr(actor, 'id', None) if actor is not None else None
        if isinstance(role, str):
            self.role = role
        else:
            self.role = getattr(role, 'name', None) if role is not None else None
        self.permissions = _PermissionSet(actor)

    def has(self, permission: str) -> bool:
        return bool(permission) and has_permission(self.raw, permission)


class _PermissionSet:
    """Set-like capability checks delegated to :func:`hms.utils.has_permission`."""

    __slots__ = ('_actor',)

    def __init__(self, actor):
        self._actor = actor

    def __contains__(self, permission) -> bool:
        return bool(permission) and has_permission(self._actor, str(permission))

    def __iter__(self):
        from hms.services.qf_permission_catalog import ALL_PERMISSIONS
        return iter(permission for permission in ALL_PERMISSIONS
                    if permission in self)

    def __len__(self):
        return sum(1 for _ in self)


def _normalise(expression) -> str:
    """Rewrite ``actor.has('x')`` into a safe capability membership test."""
    return _HAS_CALL.sub(
        lambda match: f"({match.group(2)!r} in actor.permissions)",
        str(expression))


def _scope(table, operation, actor, resource, data):
    if isinstance(actor, RuleActor):
        resolved_actor = actor
    else:
        resolved_actor = RuleActor(actor)
    return {
        'actor': resolved_actor,
        'resource': resource if resource is not None else {},
        'data': data if isinstance(data, dict) else {},
        'table': table,
        'operation': operation,
    }


def evaluate(expression, actor=None, table=None, operation=None,
             resource=None, data=None) -> bool:
    """Evaluate one equation. Anything unexpected denies the request."""
    if not isinstance(expression, str) or not expression.strip():
        return False
    scope = _scope(table, operation, actor, resource, data)
    try:
        return safe_eval(_normalise(expression), scope) is True
    except Exception:
        return False


def _expression_error(expression) -> str | None:
    """Return a human-readable problem for an expression, or ``None``."""
    if not isinstance(expression, str) or not expression.strip():
        return 'expression is empty'
    normalised = _normalise(expression)
    try:
        tree = ast.parse(normalised, mode='eval')
    except SyntaxError as exc:
        return f'invalid syntax: {exc.msg}'
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id not in _ALLOWED_NAMES:
            return f'unknown name {node.id!r}'
    try:
        safe_eval(normalised, _scope(None, None, None, None, None))
    except QFLanguageError as exc:
        return f'unsupported expression: {exc}'
    except Exception as exc:  # runtime probe failure on the empty context
        return f'cannot evaluate: {exc}'
    return None


def _yaml_tables(directory: Path) -> dict[str, frozenset[str]]:
    tables: dict[str, frozenset[str]] = {}
    for path in sorted(directory.glob('*.yaml')):
        try:
            data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
        except (OSError, yaml.YAMLError):
            continue
        for name, spec in (data.get('tables') or {}).items():
            columns = spec.get('columns') if isinstance(spec, dict) else None
            tables[str(name)] = frozenset((columns or {}).keys())
    return tables


def table_registry(db_dir=None) -> dict[str, frozenset[str]]:
    """Table -> column names, from ``qf/db/tables`` or the QF schema pack."""
    if db_dir is not None:
        base = Path(db_dir)
        tables_dir = base / 'tables'
        schema_dir = base / 'schema'
    else:
        tables_dir, schema_dir = default_tables_dir(), SCHEMA_DIR
    tables = _yaml_tables(tables_dir) if tables_dir.is_dir() else {}
    if not tables:
        tables = _yaml_tables(schema_dir)
    return tables


@lru_cache(maxsize=8)
def _load_cached(path: str, mtime_ns: int) -> dict:
    data = yaml.load(Path(path).read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
    if not isinstance(data, dict):
        raise RuleError(f'{path} must contain a mapping')
    rules = data.get('rules') or {}
    fields = data.get('fields') or {}
    if not isinstance(rules, dict) or not isinstance(fields, dict):
        raise RuleError(f'{path} must define mapping blocks "rules" and "fields"')
    return {'rules': rules, 'fields': fields}


def load_rules(path=None) -> dict:
    """Load and cache ``rules.yaml``. A missing file yields an empty registry."""
    resolved = Path(path) if path is not None else default_rules_path()
    try:
        mtime = resolved.stat().st_mtime_ns
        return _load_cached(str(resolved), mtime)
    except (OSError, RuleError, yaml.YAMLError):
        return {'rules': {}, 'fields': {}}


def allowed(table, operation, actor=None, resource=None, data=None,
            rules=None) -> bool:
    """Row-level decision for one table operation."""
    table = str(table or '')
    operation = str(operation or '')
    if operation not in OPERATIONS:
        return False
    registry = rules if rules is not None else load_rules()
    table_rules = (registry.get('rules') or {}).get(table)
    if not isinstance(table_rules, dict):
        return False
    expression = table_rules.get(operation)
    if expression is None:
        return False
    return evaluate(expression, actor, table, operation, resource, data)


def field_allowed(table, field, mode, actor=None, resource=None, data=None,
                  rules=None) -> bool:
    """Field-level decision for ``read`` visibility or ``write`` acceptance."""
    if str(mode or '') not in FIELD_MODES:
        return False
    registry = rules if rules is not None else load_rules()
    key = f'{table}.{field}'
    spec = (registry.get('fields') or {}).get(key)
    if not isinstance(spec, dict):
        return False
    expression = spec.get(mode)
    if expression is None:
        return False
    return evaluate(expression, actor, table, mode, resource, data)


def validate(rules=None, path=None, db_dir=None) -> list[str]:
    """Return every problem in the rule registry. Empty list means valid."""
    errors: list[str] = []
    loaded = rules if rules is not None else load_rules(path)
    if not isinstance(loaded, dict):
        return ['rules registry must be a mapping']
    table_rules = loaded.get('rules') or {}
    field_rules = loaded.get('fields') or {}
    if not isinstance(table_rules, dict):
        return ['"rules" must be a mapping of table -> operation -> equation']
    if not isinstance(field_rules, dict):
        return ['"fields" must be a mapping of table.column -> mode -> equation']

    registry = table_registry(db_dir)
    if not registry:
        errors.append('table registry is empty (qf/db/tables or QF schema)')
    if not table_rules:
        errors.append('no table rules are defined')

    for table in sorted(set(table_rules) - set(registry)):
        errors.append(f'{table}: table is not in the registry')
    for table in sorted(set(registry) - set(table_rules)):
        errors.append(f'{table}: missing table rules')

    for table in sorted(set(registry) & set(table_rules)):
        spec = table_rules.get(table)
        if not isinstance(spec, dict):
            errors.append(f'{table}: rule block must be a mapping')
            continue
        for key in sorted(set(spec) - set(OPERATIONS)):
            errors.append(f'{table}: unknown operation {key!r}')
        for operation in OPERATIONS:
            expression = spec.get(operation)
            if expression is None:
                errors.append(f'{table}: missing {operation} rule')
                continue
            problem = _expression_error(expression)
            if problem:
                errors.append(f'{table}.{operation}: {problem}')

    for key in sorted(field_rules):
        spec = field_rules[key]
        if not isinstance(key, str) or key.count('.') != 1:
            errors.append(f'{key!r}: field key must be table.column')
            continue
        table, column = key.split('.', 1)
        if table not in registry:
            errors.append(f'{key}: unknown table {table!r}')
            continue
        if column not in registry[table]:
            errors.append(f'{key}: unknown column {column!r}')
        if not isinstance(spec, dict) or not spec:
            errors.append(f'{key}: field rules must be a non-empty mapping')
            continue
        for mode in sorted(set(spec) - set(FIELD_MODES)):
            errors.append(f'{key}: unknown field mode {mode!r}')
        for mode in FIELD_MODES:
            expression = spec.get(mode)
            if expression is None:
                continue
            problem = _expression_error(expression)
            if problem:
                errors.append(f'{key}.{mode}: {problem}')
    return errors


def coverage(db_dir=None) -> dict:
    """Summarise what the registry covers."""
    rules_file = (Path(db_dir) / 'permissions' / 'rules.yaml'
                  if db_dir is not None else default_rules_path())
    loaded = load_rules(rules_file)
    table_rules = loaded.get('rules') or {}
    field_rules = loaded.get('fields') or {}
    registry = table_registry(db_dir)
    operations = {
        operation: sum(1 for spec in table_rules.values()
                       if isinstance(spec, dict) and spec.get(operation))
        for operation in OPERATIONS
    }
    fields = {
        mode: sum(1 for spec in field_rules.values()
                  if isinstance(spec, dict) and spec.get(mode))
        for mode in FIELD_MODES
    }
    return {
        'tables': len(table_rules),
        'registry_tables': len(registry),
        'missing_tables': sorted(set(registry) - set(table_rules)),
        'operations': operations,
        'fields': len(field_rules),
        'field_modes': fields,
        'valid': not validate(loaded),
    }
