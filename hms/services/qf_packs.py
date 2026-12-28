"""Installable QF pack format, dependency resolver, lockfile and registry.

A QF pack is a directory with a ``pack.yaml`` manifest. The manifest declares
the pack identity (name, semver version, QF compatibility), dependencies and
the pack assets (tables, relations, migrations, permissions, pages, queries,
commands, services, seeds, connectors and assets).

Installing a pack into a QF project is transactional: the pack is staged,
validated, dependency-resolved, materialised into the project and its schema,
migrations and seeds are applied. Any failure restores the project files,
lockfile, installed pack directories and (for SQLite) the project database.

The lockfile ``qf/packs.lock.yaml`` is deterministic (sorted keys, sorted
packs, content checksums) and records the exact installed pack set.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

try:  # libyaml is faster when present
    _YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    _YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)
except Exception:  # pragma: no cover - defensive
    _YAML_LOADER = yaml.SafeLoader
    _YAML_DUMPER = yaml.SafeDumper


QF_VERSION = os.environ.get('QF_VERSION', '1.1.0')
PACK_FILE = 'pack.yaml'
LOCK_REL = Path('qf') / 'packs.lock.yaml'
PACK_NAME_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
MIGRATION_ID_RE = re.compile(
    r'^(?P<number>\d{4})-(?P<slug>[a-z0-9][a-z0-9-]*)$')
SEMVER_RE = re.compile(
    r'^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?'
    r'(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$')

MAX_ARCHIVE_FILES = 10000
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
SIGNATURE_FILE = 'qf-pack.signature'

PACK_ROOTS = Path(__file__).resolve().parents[2]

_ALLOWED_MANIFEST_KEYS = {
    'name', 'version', 'description', 'qf', 'compat', 'compat_qf',
    'requires_qf', 'compatibility', 'dependencies', 'tables', 'relations',
    'migrations', 'permissions', 'pages', 'queries', 'commands', 'services',
    'seeds', 'connectors', 'assets', 'navigation', 'uninstall', 'license',
    'author', 'homepage', 'repository', 'tags', 'keywords', 'icon',
    'maintainers', 'readme', 'schema',
}


class PackError(Exception):
    """Base class for pack format, resolution and lifecycle failures."""


class PackValidationError(PackError):
    """A manifest or pack asset is malformed or unsafe."""


class PackDependencyError(PackError):
    """Pack dependencies or the QF compatibility constraint cannot be met."""


class PackConflictError(PackDependencyError):
    """Two packs/project definitions conflict."""


class PackInstallError(PackError):
    """An install/upgrade/uninstall operation failed."""


class PackReferenceError(PackError):
    """Another page, table or pack still references this pack."""


class ConstraintError(PackValidationError):
    """A version constraint is malformed."""


# Compatibility aliases used by older callers.
QFPackError = PackError
QFPackValidationError = PackValidationError
QFPackDependencyError = PackDependencyError


# ---------------------------------------------------------------------------
# YAML helpers
# ---------------------------------------------------------------------------

def _unique_mapping(loader, node, deep=False):
    from yaml.constructor import ConstructorError

    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConstructorError(
                'while constructing a mapping', node.start_mark,
                f'found duplicate key {key!r}', key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


class _UniqueLoader(getattr(yaml, 'CSafeLoader', yaml.SafeLoader)):
    pass


_UniqueLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def _read_yaml(path: Path, *, label: str | None = None) -> Any:
    label = label or str(path)
    try:
        data = yaml.load(path.read_text(encoding='utf-8'),
                         Loader=_UniqueLoader)
    except Exception as exc:
        raise PackValidationError(f'{label}: invalid YAML: {exc}') from exc
    return {} if data is None else data


def _dump_yaml(data: Any, *, sort_keys: bool = False) -> str:
    return yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=sort_keys,
                     allow_unicode=True, default_flow_style=False)


def _semver_key(version: str) -> tuple:
    parsed = _parse_version(version)
    prerelease = parsed[3]
    # Release > prerelease for the same numeric triple.
    pre_key = (1,) if not prerelease else (0, prerelease)
    return (parsed[0], parsed[1], parsed[2], pre_key)


# ---------------------------------------------------------------------------
# Semver + constraints
# ---------------------------------------------------------------------------

def _parse_version(value: str) -> tuple[int, int, int, tuple]:
    if not isinstance(value, str):
        raise ConstraintError(f'invalid version {value!r}')
    match = SEMVER_RE.match(value.strip())
    if not match:
        raise ConstraintError(f'invalid semantic version {value!r}')
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    patch = int(match.group(3) or 0)
    prerelease = match.group(4) or ''
    pre_parts = tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in prerelease.split('.') if part) if prerelease else ()
    return major, minor, patch, pre_parts


def normalize_version(value: str) -> str:
    major, minor, patch, pre = _parse_version(value)
    suffix = ''
    if pre:
        suffix = '-' + '.'.join(str(part[1]) for part in pre)
    return f'{major}.{minor}.{patch}{suffix}'


def compare_versions(left: str, right: str) -> int:
    a = _parse_version(left)
    b = _parse_version(right)
    if a[:3] != b[:3]:
        return -1 if a[:3] < b[:3] else 1
    if not a[3] and not b[3]:
        return 0
    if not a[3]:
        return 1
    if not b[3]:
        return -1
    if a[3] == b[3]:
        return 0
    return -1 if a[3] < b[3] else 1


def _split_alternatives(constraint: str) -> list[str]:
    return [part.strip() for part in re.split(r'\|\|', constraint)
            if part.strip()]


def _compare_clause(version: str, clause: str) -> bool:
    clause = clause.strip()
    if not clause or clause in ('*', 'x', 'X'):
        return True
    match = re.match(r'^(>=|<=|==|!=|>|<|=|\^|~)?\s*(.+)$', clause)
    if not match:
        raise ConstraintError(f'invalid version constraint {clause!r}')
    op = match.group(1) or '=='
    raw = match.group(2).strip()
    if op in ('^', '~'):
        base = _parse_version(raw)
        major, minor, patch = base[:3]
        if op == '^':
            upper = (major + 1, 0, 0) if major else (
                (0, minor + 1, 0) if minor else (0, 0, patch + 1))
        else:
            upper = (major, minor + 1, 0) if major or minor else (
                (0, 0, patch + 1))
        return (compare_versions(version, f'{major}.{minor}.{patch}') >= 0
                and compare_versions(version, f'{upper[0]}.{upper[1]}.{upper[2]}') < 0)
    if raw in ('*', 'x', 'X'):
        return op == '!=' if op == '!=' else True
    # Wildcards such as 1.x / 1.2.*
    if '*' in raw or 'x' in raw or 'X' in raw:
        parts = raw.replace('*', 'x').split('.')
        actual = _parse_version(version)[:3]
        for index, part in enumerate(parts[:3]):
            if part.lower() == 'x':
                break
            if int(part) != actual[index]:
                if op in ('!=',):
                    return True
                return False
        if op == '!=':
            return False
        return op in ('=', '==', '>=', '<=')
    comparison = compare_versions(version, raw)
    return {
        '=': comparison == 0,
        '==': comparison == 0,
        '>=': comparison >= 0,
        '<=': comparison <= 0,
        '>': comparison > 0,
        '<': comparison < 0,
        '!=': comparison != 0,
    }[op]


def satisfies(version: str, constraint: str | None) -> bool:
    """Return True when *version* satisfies *constraint* (``*`` matches all)."""
    _parse_version(version)
    if constraint is None:
        return True
    constraint = str(constraint).strip()
    if not constraint or constraint in ('*', 'any'):
        return True
    for alternative in _split_alternatives(constraint):
        normalized = re.sub(r'(>=|<=|==|!=|>|<|=|\^|~)\s+', r'\1',
                            alternative)
        tokens = [token.strip() for token in
                  re.split(r'[,\s]+', normalized) if token.strip()]
        if not tokens:
            continue
        if all(_compare_clause(version, token) for token in tokens):
            return True
    return False


def validate_constraint(constraint: str) -> str:
    if constraint is None:
        return '*'
    if not isinstance(constraint, str):
        raise ConstraintError(f'version constraint must be a string, got {constraint!r}')
    value = constraint.strip() or '*'
    # Validate parseable by testing against a neutral version.
    try:
        satisfies('0.0.0', value)
    except ConstraintError:
        raise
    except Exception as exc:
        raise ConstraintError(f'invalid version constraint {value!r}') from exc
    return value


def qf_compatible(manifest: dict, qf_version: str | None = None) -> bool:
    version = qf_version or os.environ.get('QF_VERSION') or QF_VERSION
    return satisfies(version, manifest.get('qf') or '*')


# ---------------------------------------------------------------------------
# Safe paths / names
# ---------------------------------------------------------------------------

def validate_pack_name(name: Any) -> str:
    if not isinstance(name, str) or not PACK_NAME_RE.fullmatch(name):
        raise PackValidationError(
            f'invalid pack name {name!r}: use lowercase letters, digits, '
            '"_" or "-" (starting with a letter); "." and ".." are forbidden')
    if name in ('.', '..') or '/' in name or '\\' in name:
        raise PackValidationError(f'invalid pack name {name!r}')
    return name


# Backward-compatible alias.
validate_name = validate_pack_name


def _validate_rel_path(rel: Any, root: Path, label: str = 'path') -> tuple[str, Path]:
    if not isinstance(rel, str) or not rel.strip():
        raise PackValidationError(f'{root}: {label} must be a non-empty string')
    if '\x00' in rel or '\\' in rel:
        raise PackValidationError(
            f'{root}: {label} {rel!r} contains an unsafe character')
    posix = PurePosixPath(rel)
    if posix.is_absolute() or any(part in ('..', '.') for part in posix.parts):
        raise PackValidationError(
            f'{root}: {label} {rel!r} must be a safe relative path')
    root_resolved = root.resolve()
    resolved = (root_resolved / Path(*posix.parts)).resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise PackValidationError(
            f'{root}: {label} {rel!r} resolves outside the pack directory')
    normalized = posix.as_posix()
    return normalized, resolved


def _safe_join(base: Path, *parts: str) -> Path:
    base = base.resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and base not in target.parents:
        raise PackValidationError(
            f'path {target} escapes the base directory {base}')
    return target


def _safe_pack_dir(root: Path, name: str) -> Path:
    name = validate_pack_name(name)
    return _safe_join(root, name)


# ---------------------------------------------------------------------------
# Manifest normalisation / validation
# ---------------------------------------------------------------------------

def _normalize_qf_compat(data: dict) -> str:
    for key in ('qf', 'compat', 'compat_qf', 'qf_version', 'compatible_qf',
                'requires_qf', 'requires', 'required_qf', 'compatibility'):
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, dict):
            value = value.get('qf') or value.get('version') or '*'
        return validate_constraint(str(value))
    return '*'


def _normalize_dependencies(value: Any, own_name: str) -> dict[str, str]:
    if value is None:
        return {}
    result: dict[str, str] = {}
    if isinstance(value, dict):
        for raw_name, raw_constraint in value.items():
            name = validate_pack_name(str(raw_name))
            if isinstance(raw_constraint, dict):
                raw_constraint = (raw_constraint.get('version')
                                  or raw_constraint.get('constraint') or '*')
            constraint = validate_constraint(
                '*' if raw_constraint is None else str(raw_constraint))
            result[name] = constraint
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                text = item.strip()
                if '@' in text and not re.match(r'^[a-z][a-z0-9_-]*@', text):
                    pass
                if re.match(r'^[a-z][a-z0-9_-]{0,63}@', text):
                    name_part, constraint_part = text.split('@', 1)
                    result[validate_pack_name(name_part)] = validate_constraint(
                        constraint_part or '*')
                    continue
                match = re.match(r'^([a-z][a-z0-9_-]{0,63})(.*)$', text)
                if not match:
                    raise PackValidationError(
                        f'invalid dependency {item!r}; expected name or '
                        'name version-constraint')
                name = validate_pack_name(match.group(1))
                constraint = validate_constraint(match.group(2).strip() or '*')
            elif isinstance(item, dict):
                if 'name' not in item:
                    # Support {core_platform: ">=1.0.0"} list entries.
                    if len(item) == 1:
                        raw_name, raw_constraint = next(iter(item.items()))
                        name = validate_pack_name(str(raw_name))
                        constraint = validate_constraint(
                            '*' if raw_constraint is None else str(raw_constraint))
                    else:
                        raise PackValidationError(
                            f'invalid dependency entry {item!r}')
                else:
                    name = validate_pack_name(str(item['name']))
                    raw_constraint = (item.get('version')
                                      or item.get('constraint') or '*')
                    constraint = validate_constraint(str(raw_constraint))
            else:
                raise PackValidationError(f'invalid dependency entry {item!r}')
            result[name] = constraint
    else:
        raise PackValidationError(
            'dependencies must be a mapping or a list of pack requirements')
    if own_name in result:
        raise PackValidationError(f'pack {own_name!r} cannot depend on itself')
    return dict(sorted(result.items()))


def _expand_asset_entry(entry: str, root: Path, kind: str) -> list[str]:
    rel, resolved = _validate_rel_path(entry, root, f'{kind} path')
    if resolved.is_dir():
        if kind in ('connectors', 'assets'):
            if not any(resolved.iterdir()):
                raise PackValidationError(
                    f'{root}: {kind} directory {rel!r} is empty')
            return [rel]
        files = []
        for path in sorted(resolved.rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts:
                continue
            if path.suffix not in ('.yaml', '.yml'):
                continue
            sub = path.relative_to(root.resolve()).as_posix()
            _validate_rel_path(sub, root, f'{kind} file')
            files.append(sub)
        if not files:
            raise PackValidationError(
                f'{root}: {kind} directory {rel!r} contains no YAML files')
        return files
    if not resolved.is_file():
        raise PackValidationError(f'{root}: {kind} path not found: {entry!r}')
    if kind not in ('connectors', 'assets') and resolved.suffix not in ('.yaml', '.yml'):
        raise PackValidationError(
            f'{root}: {kind} file {entry!r} must be a .yaml/.yml file')
    return [rel]


def _normalize_asset_list(value: Any, root: Path, kind: str) -> list[str]:
    if value is None:
        return []
    entries: list[str] = []
    if isinstance(value, str):
        entries = [value]
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                entries.append(item)
            elif isinstance(item, dict):
                if 'files' in item:
                    entries.extend(str(part) for part in item['files'])
                elif 'path' in item:
                    entries.append(str(item['path']))
                elif 'file' in item:
                    entries.append(str(item['file']))
                else:
                    raise PackValidationError(
                        f'invalid {kind} entry {item!r}')
            else:
                raise PackValidationError(f'invalid {kind} entry {item!r}')
    elif isinstance(value, dict):
        if 'files' in value:
            entries = [str(part) for part in value['files']]
        elif 'path' in value:
            entries = [str(value['path'])]
        else:
            raise PackValidationError(
                f'{kind} must be a list of relative paths')
    else:
        raise PackValidationError(f'{kind} must be a list of relative paths')
    result: list[str] = []
    for entry in entries:
        result.extend(_expand_asset_entry(entry, root, kind))
    # Preserve manifest order but remove exact duplicates.
    seen = set()
    ordered = []
    for item in result:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _normalize_runtime_assets(value: Any, root: Path, kind: str):
    """Return ``(file_paths, inline_mapping)`` for queries/commands/services."""
    if value is None:
        return [], {}
    if isinstance(value, dict):
        if 'files' in value and set(value) <= {'files'}:
            return _normalize_asset_list(value['files'], root, kind), {}
        if kind in value and isinstance(value[kind], dict) and len(value) == 1:
            return [], dict(value[kind])
        if not value:
            return [], {}
        return [], dict(value)
    paths: list[str] = []
    inline: dict = {}
    if isinstance(value, str):
        paths = _normalize_asset_list([value], root, kind)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                paths.extend(_normalize_asset_list([item], root, kind))
            elif isinstance(item, dict):
                if 'path' in item or 'file' in item:
                    paths.extend(_normalize_asset_list(
                        [item.get('path') or item.get('file')], root, kind))
                elif 'files' in item:
                    paths.extend(_normalize_asset_list(item['files'], root, kind))
                else:
                    inline.update(item)
            else:
                raise PackValidationError(f'invalid {kind} entry {item!r}')
    else:
        raise PackValidationError(
            f'{kind} must be a path list or an inline mapping')
    if inline and paths:
        raise PackValidationError(
            f'{kind} cannot mix file paths and inline mappings')
    return paths, inline


def _seed_string(value: str, root: Path) -> tuple[list[str], list[dict]]:
    if (root / value).exists() or '/' in value or value.endswith(('.yaml', '.yml')):
        return _normalize_asset_list([value], root, 'seeds'), []
    if re.fullmatch(r'[a-z][a-z0-9_.-]*', value):
        return [], [{'seeder': value}]
    return _normalize_asset_list([value], root, 'seeds'), []


def _normalize_seeds(value: Any, root: Path):
    if value is None:
        return [], []
    paths: list[str] = []
    inline: list[dict] = []
    if isinstance(value, str):
        found_paths, found_inline = _seed_string(value, root)
        paths.extend(found_paths)
        inline.extend(found_inline)
    elif isinstance(value, dict):
        if 'files' in value:
            paths = _normalize_asset_list(value['files'], root, 'seeds')
        elif 'table' in value or 'seeder' in value:
            inline = [dict(value)]
        else:
            raise PackValidationError(
                'seeds must be file paths or seed operations')
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                found_paths, found_inline = _seed_string(item, root)
                paths.extend(found_paths)
                inline.extend(found_inline)
            elif isinstance(item, dict):
                if 'path' in item or 'file' in item:
                    paths.extend(_normalize_asset_list(
                        [item.get('path') or item.get('file')], root, 'seeds'))
                elif 'files' in item:
                    paths.extend(_normalize_asset_list(item['files'], root, 'seeds'))
                elif 'table' in item or 'seeder' in item:
                    inline.append(dict(item))
                else:
                    raise PackValidationError(
                        f'invalid seed entry {item!r}')
            else:
                raise PackValidationError(f'invalid seed entry {item!r}')
    else:
        raise PackValidationError('seeds must be a list of paths or operations')
    return paths, inline


def _normalize_uninstall(value: Any) -> dict:
    if value is None:
        return {'data': 'refuse'}
    if isinstance(value, str):
        value = {'data': value}
    if not isinstance(value, dict):
        raise PackValidationError('uninstall must be a mapping')
    policy = value.get('data', 'refuse')
    if policy not in ('refuse', 'keep', 'drop'):
        raise PackValidationError(
            f'uninstall.data must be refuse, keep or drop; got {policy!r}')
    result = {'data': policy}
    if 'migrations' in value:
        result['migrations'] = str(value['migrations'])
    return result


def _read_yaml_mapping(path: Path, label: str) -> dict:
    data = _read_yaml(path, label=label)
    if not isinstance(data, dict):
        raise PackValidationError(f'{label}: top level must be a mapping')
    return data


def _validate_table_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        tables = data.get('tables')
        if not isinstance(tables, dict):
            raise PackValidationError(f'{rel}: "tables" must be a mapping')


def _validate_relation_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        relations = data.get('relations')
        if not isinstance(relations, dict):
            raise PackValidationError(f'{rel}: "relations" must be a mapping')


def _validate_page_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        name = path.name
        if not name.startswith('_'):
            key = data.get('key')
            if not isinstance(key, str) or not key.strip():
                raise PackValidationError(
                    f'{rel}: page document needs a non-empty key')


def _validate_migration_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        operations = data.get('operations')
        if not isinstance(operations, list) or not operations:
            raise PackValidationError(
                f'{rel}: migration operations must be a non-empty list')
        for position, operation in enumerate(operations, start=1):
            if not isinstance(operation, dict):
                raise PackValidationError(
                    f'{rel}: operation #{position} must be a mapping')
            if operation.get('type') not in (
                    'create_table', 'add_column', 'create_index',
                    'rebuild_table'):
                raise PackValidationError(
                    f'{rel}: operation #{position} has unsupported type '
                    f'{operation.get("type")!r}')
            if not isinstance(operation.get('table'), str):
                raise PackValidationError(
                    f'{rel}: operation #{position} needs a table name')


def _validate_permission_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        if not any(key in data for key in ('tables', 'rules', 'fields')):
            raise PackValidationError(
                f'{rel}: permissions file needs tables, rules or fields')


def _validate_navigation_file(root: Path, rel: str | None) -> str | None:
    if not rel:
        return None
    normalized, resolved = _validate_rel_path(rel, root, 'navigation path')
    if not resolved.is_file():
        raise PackValidationError(f'{root}: navigation file not found: {rel!r}')
    data = _read_yaml_mapping(resolved, rel)
    navigation = data.get('navigation', data)
    if not isinstance(navigation, dict):
        raise PackValidationError(f'{rel}: navigation must be a mapping')
    groups = navigation.get('groups')
    if groups is not None and not isinstance(groups, list):
        raise PackValidationError(f'{rel}: navigation.groups must be a list')
    return normalized


def _validate_service_files(root: Path, files: list[str]) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        if 'services' in data and not isinstance(data['services'], dict):
            raise PackValidationError(f'{rel}: services must be a mapping')


def _validate_query_command_files(root: Path, files: list[str], kind: str) -> None:
    for rel in files:
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        if kind in data and not isinstance(data[kind], dict):
            raise PackValidationError(f'{rel}: {kind} must be a mapping')


def _validate_connectors(root: Path, files: list[str]) -> None:
    for rel in files:
        _, resolved = _validate_rel_path(rel, root, 'connector path')
        if not resolved.exists():
            raise PackValidationError(f'{root}: connector path not found: {rel!r}')
        if resolved.is_dir():
            if not any(path.is_file() for path in resolved.rglob('*.py')):
                raise PackValidationError(
                    f'{root}: connector directory {rel!r} has no Python files')
        elif resolved.suffix != '.py':
            raise PackValidationError(
                f'{root}: connector file {rel!r} must be .py')


def validate(source: dict | str | Path, base: str | Path | None = None) -> dict:
    """Validate and normalise a pack manifest.

    *source* may be a mapping or a path to ``pack.yaml`` / a pack directory.
    The directory must contain ``pack.yaml`` directly; recursive discovery is
    intentionally not performed here (use :func:`discover_packs` for a packs
    container directory). Raises :class:`PackValidationError`.
    """
    if isinstance(source, (str, Path)):
        path = Path(source)
        if path.is_dir():
            candidate = path / PACK_FILE
            if not candidate.is_file():
                raise PackValidationError(
                    f'{path}: no {PACK_FILE} found at pack root '
                    '(container directories are scanned with discover_packs)')
            path = candidate
        if not path.is_file():
            raise PackValidationError(f'pack manifest not found: {path}')
        root = Path(base).resolve() if base is not None else path.parent.resolve()
        raw = _read_yaml_mapping(path, str(path))
    elif isinstance(source, dict):
        raw = copy.deepcopy(source)
        root = Path(base).resolve() if base is not None else Path(
            str(raw.get('root') or '.')).resolve()
    else:
        raise PackValidationError('pack manifest must be a mapping or path')

    name = validate_pack_name(raw.get('name'))
    version_raw = raw.get('version')
    try:
        version = normalize_version(version_raw)
    except ConstraintError as exc:
        raise PackValidationError(f'{name}: {exc}') from exc
    description = raw.get('description', '')
    if description is None:
        description = ''
    if not isinstance(description, str):
        raise PackValidationError(f'{name}: description must be a string')

    qf = _normalize_qf_compat(raw)
    dependencies = _normalize_dependencies(raw.get('dependencies'), name)

    tables = _normalize_asset_list(raw.get('tables'), root, 'tables')
    relations = _normalize_asset_list(raw.get('relations'), root, 'relations')
    migrations = _normalize_asset_list(raw.get('migrations'), root, 'migrations')
    permissions = _normalize_asset_list(raw.get('permissions'), root, 'permissions')
    pages = _normalize_asset_list(raw.get('pages'), root, 'pages')
    queries_paths, inline_queries = _normalize_runtime_assets(
        raw.get('queries'), root, 'queries')
    commands_paths, inline_commands = _normalize_runtime_assets(
        raw.get('commands'), root, 'commands')
    services_paths, inline_services = _normalize_runtime_assets(
        raw.get('services'), root, 'services')
    seeds_paths, inline_seeds = _normalize_seeds(raw.get('seeds'), root)
    connectors = _normalize_asset_list(raw.get('connectors'), root, 'connectors')
    assets = _normalize_asset_list(raw.get('assets'), root, 'assets')
    navigation = _validate_navigation_file(root, raw.get('navigation'))
    uninstall = _normalize_uninstall(raw.get('uninstall'))

    _validate_table_files(root, tables)
    _validate_relation_files(root, relations)
    _validate_migration_files(root, migrations)
    _validate_permission_files(root, permissions)
    _validate_page_files(root, pages)
    _validate_query_command_files(root, queries_paths, 'queries')
    _validate_query_command_files(root, commands_paths, 'commands')
    _validate_service_files(root, services_paths)
    _validate_connectors(root, connectors)
    for rel in seeds_paths:
        _read_yaml_mapping(_safe_join(root, rel), rel)

    if not isinstance(inline_queries, dict) or not isinstance(inline_commands, dict):
        raise PackValidationError(f'{name}: inline queries/commands must be mappings')
    if not isinstance(inline_services, dict):
        raise PackValidationError(f'{name}: inline services must be a mapping')

    manifest = {
        'name': name,
        'version': version,
        'description': description.strip(),
        'qf': qf,
        'dependencies': dependencies,
        'tables': tables,
        'relations': relations,
        'migrations': migrations,
        'permissions': permissions,
        'pages': pages,
        'queries': queries_paths,
        'commands': commands_paths,
        'services': services_paths,
        'seeds': seeds_paths,
        'connectors': connectors,
        'assets': assets,
        'navigation': navigation,
        'uninstall': uninstall,
        'inline_queries': inline_queries,
        'inline_commands': inline_commands,
        'inline_services': inline_services,
        'inline_seeds': inline_seeds,
        'root': str(root),
    }
    return manifest


def load_manifest_file(path: str | Path, base: str | Path | None = None) -> dict:
    """Load and validate a single pack manifest file (or pack directory)."""
    return validate(path, base=base)


def validation_report(source: dict | str | Path) -> dict:
    try:
        manifest = validate(source)
        return {'ok': True, 'errors': [], 'warnings': [],
                'manifest': manifest}
    except PackError as exc:
        return {'ok': False, 'errors': [str(exc)], 'warnings': [],
                'manifest': None}


def validate_pack(source: dict | str | Path) -> dict:
    """Alias returning a validation report (never raises)."""
    return validation_report(source)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover_pack_paths(root: str | Path) -> list[Path]:
    """Return pack directories inside *root*.

    If *root* itself contains ``pack.yaml`` it is a single pack. Otherwise
    immediate child directories containing ``pack.yaml`` are returned, plus
    one version-level layout ``<root>/<name>/<version>/pack.yaml``. The
    container directory itself is never treated as a pack when child packs
    exist, and no recursive ``rglob`` search is done.
    """
    base = Path(root).resolve()
    if (base / PACK_FILE).is_file():
        return [base]
    if not base.is_dir():
        return []
    found: list[Path] = []
    for child in sorted(base.iterdir(), key=lambda item: item.name):
        if child.is_symlink():
            continue
        if not child.is_dir() or child.name.startswith('.'):
            continue
        if (child / PACK_FILE).is_file():
            found.append(child.resolve())
            continue
        # Versioned registry layout: <name>/<version>/pack.yaml
        version_dirs = [
            sub for sub in sorted(child.iterdir(), key=lambda item: item.name)
            if not sub.is_symlink() and sub.is_dir()
            and (sub / PACK_FILE).is_file()
        ]
        if version_dirs:
            found.extend(sub.resolve() for sub in version_dirs)
    return found


def discover_packs(root: str | Path) -> list[str]:
    """Return sorted pack names discovered under *root*."""
    names = []
    for path in discover_pack_paths(root):
        manifest = load_manifest_file(path)
        names.append(manifest['name'])
    return sorted(dict.fromkeys(names))


def discover_pack_manifests(root: str | Path) -> list[dict]:
    return [load_manifest_file(path) for path in discover_pack_paths(root)]


# ---------------------------------------------------------------------------
# Checksums, signing, archives
# ---------------------------------------------------------------------------

def _pack_files(root: Path) -> list[Path]:
    files = []
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise PackValidationError(
                f'{path}: symlinks are not allowed in packs')
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        parts = set(rel.parts)
        if '__pycache__' in parts or '.git' in parts:
            continue
        if path.name in (SIGNATURE_FILE,) or path.suffix in ('.pyc', '.pyo'):
            continue
        if path.name in ('.DS_Store',) or path.suffix in ('.db',):
            continue
        files.append(path)
    return files


def pack_checksum(pack_dir: str | Path) -> str:
    root = Path(pack_dir).resolve()
    if not (root / PACK_FILE).is_file():
        raise PackValidationError(f'{root}: not a pack directory (missing {PACK_FILE})')
    digest = hashlib.sha256()
    for path in _pack_files(root):
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode('utf-8'))
        digest.update(b'\x00')
        digest.update(path.read_bytes())
        digest.update(b'\x00')
    return 'sha256:' + digest.hexdigest()


def sign_checksum(checksum: str, signing_key: str | bytes) -> str:
    if isinstance(signing_key, str):
        signing_key = signing_key.encode('utf-8')
    digest = hmac.new(signing_key, checksum.encode('utf-8'),
                      hashlib.sha256).hexdigest()
    return 'hmac-sha256:' + digest


def verify_signature(checksum: str, signature: str, signing_key: str | bytes) -> bool:
    expected = sign_checksum(checksum, signing_key)
    return hmac.compare_digest(expected, str(signature))


def export_pack(source: str | Path, output: str | Path | None = None,
                fmt: str | None = None,
                signing_key: str | bytes | None = None) -> bytes:
    """Export a pack directory as a deterministic zip/tar archive."""
    root = Path(source).resolve()
    manifest = load_manifest_file(root)
    checksum = pack_checksum(root)
    files = [root / PACK_FILE] + [
        path for path in _pack_files(root)
        if path.relative_to(root).as_posix() != PACK_FILE
    ]
    if fmt is None:
        if output is not None:
            name = str(output).lower()
            if name.endswith(('.tar.gz', '.tgz')):
                fmt = 'tar.gz'
            elif name.endswith('.tar'):
                fmt = 'tar'
            else:
                fmt = 'zip'
        else:
            fmt = 'zip'
    fmt = fmt.lower()
    if fmt not in ('zip', 'tar', 'tar.gz', 'tgz'):
        raise PackValidationError(f'unsupported archive format {fmt!r}')
    signature_text = ''
    if signing_key:
        signature_text = (
            f'checksum: {checksum}\n'
            f'signature: {sign_checksum(checksum, signing_key)}\n')
    entry_map = {path.relative_to(root).as_posix(): path.read_bytes()
                 for path in files}
    # Ensure pack.yaml is present exactly once.
    entry_map[PACK_FILE] = (root / PACK_FILE).read_bytes()
    if signature_text:
        entry_map[SIGNATURE_FILE] = signature_text.encode('utf-8')
    ordered = sorted(entry_map.items())
    if fmt == 'zip':
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for rel, data in ordered:
                info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o100644 & 0xFFFF) << 16
                archive.writestr(info, data)
        data = buffer.getvalue()
    else:
        buffer = io.BytesIO()
        if fmt in ('tar.gz', 'tgz'):
            import gzip
            gzip_handle = gzip.GzipFile(fileobj=buffer, mode='wb', mtime=0)
            tar_handle = tarfile.open(fileobj=gzip_handle, mode='w')
        else:
            tar_handle = tarfile.open(fileobj=buffer, mode='w')
            gzip_handle = None
        with tar_handle:
            for rel, data in ordered:
                info = tarfile.TarInfo(rel)
                info.size = len(data)
                info.mtime = 0
                info.mode = 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ''
                tar_handle.addfile(info, io.BytesIO(data))
        if gzip_handle is not None:
            gzip_handle.close()
        data = buffer.getvalue()
    if output is not None:
        out = Path(output)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + '.tmp')
        tmp.write_bytes(data)
        tmp.replace(out)
    return data


def _archive_kind(data: bytes) -> str:
    if data[:4] == b'PK\x03\x04' or data[:4] == b'PK\x05\x06':
        return 'zip'
    if data[:2] == b'\x1f\x8b':
        return 'tar'
    if len(data) > 262 and data[257:262] == b'ustar':
        return 'tar'
    if data.startswith(b'!<arch>'):
        return 'tar'
    raise PackValidationError('unrecognised pack archive format (expected zip or tar)')


def unpack_pack(source: bytes | str | Path | io.BufferedIOBase,
                target: str | Path, *, expected_checksum: str | None = None,
                signing_key: str | bytes | None = None) -> Path:
    """Safely extract a pack archive into *target* and return the pack root.

    Every member is validated before extraction: absolute paths, ``..``,
    backslashes, symlinks, hard links, device/fifo entries, duplicate entries
    and oversized archives are rejected. No ``extractall`` is used.
    """
    try:
        if isinstance(target, (bytes, bytearray)) or hasattr(target, 'read'):
            source, target = target, source
        elif isinstance(target, (str, Path)) and Path(str(target)).is_file():
            source, target = target, source
    except Exception:
        pass
    if isinstance(source, (str, Path)):
        data = Path(source).read_bytes()
    elif hasattr(source, 'read'):
        data = source.read()
    elif isinstance(source, (bytes, bytearray)):
        data = bytes(source)
    else:
        raise PackValidationError('unpack_pack expects bytes, a file or a path')
    if len(data) > MAX_ARCHIVE_BYTES:
        raise PackValidationError('pack archive is too large')
    kind = _archive_kind(data)
    base = Path(target).resolve()
    base.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.qf-unpack-',
                                  dir=str(base.parent)))
    seen: set[str] = set()
    total_files = 0
    total_bytes = 0

    def checked_target(name: str) -> tuple[str, Path]:
        if not isinstance(name, str) or not name or '\x00' in name or '\\' in name:
            raise PackValidationError(f'unsafe archive member name {name!r}')
        # Strip a single trailing slash on directories only.
        stripped = name.rstrip('/')
        posix = PurePosixPath(stripped)
        if posix.is_absolute() or any(part in ('..', '.', '') for part in posix.parts):
            raise PackValidationError(
                f'archive member escapes the target directory: {name!r}')
        rel = posix.as_posix()
        if rel in seen:
            raise PackValidationError(f'duplicate archive member {rel!r}')
        seen.add(rel)
        dest = _safe_join(stage, *posix.parts)
        return rel, dest

    if kind == 'zip':
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise PackValidationError(f'invalid zip archive: {exc}') from exc
        with archive:
            for member in archive.infolist():
                rel, dest = checked_target(member.filename)
                mode = (member.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise PackValidationError(
                        f'archive member {member.filename!r} is a symlink')
                if member.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                if mode and not (stat.S_ISREG(mode) or stat.S_IFMT(mode) == 0):
                    raise PackValidationError(
                        f'archive member {member.filename!r} is not a regular file')
                total_files += 1
                if total_files > MAX_ARCHIVE_FILES:
                    raise PackValidationError('archive contains too many files')
                if member.file_size > MAX_ARCHIVE_BYTES:
                    raise PackValidationError(
                        f'archive member {member.filename!r} is too large')
                dest.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(member) as src, dest.open('wb') as sink:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        written += len(chunk)
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ARCHIVE_BYTES:
                            raise PackValidationError('archive is too large')
                        if written > MAX_ARCHIVE_BYTES:
                            raise PackValidationError(
                                f'archive member {member.filename!r} is too large')
                        sink.write(chunk)
    else:
        try:
            archive = tarfile.open(fileobj=io.BytesIO(data), mode='r:*')
        except tarfile.TarError as exc:
            raise PackValidationError(f'invalid tar archive: {exc}') from exc
        with archive:
            for member in archive.getmembers():
                rel, dest = checked_target(member.name)
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isreg():
                    raise PackValidationError(
                        f'archive member {member.name!r} is not a regular file')
                total_files += 1
                if total_files > MAX_ARCHIVE_FILES:
                    raise PackValidationError('archive contains too many files')
                if member.size > MAX_ARCHIVE_BYTES:
                    raise PackValidationError(
                        f'archive member {member.name!r} is too large')
                src = archive.extractfile(member)
                if src is None:
                    raise PackValidationError(
                        f'could not read archive member {member.name!r}')
                dest.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with src, dest.open('wb') as sink:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        written += len(chunk)
                        total_bytes += len(chunk)
                        if total_bytes > MAX_ARCHIVE_BYTES:
                            raise PackValidationError('archive is too large')
                        if written > MAX_ARCHIVE_BYTES:
                            raise PackValidationError(
                                f'archive member {member.name!r} is too large')
                        sink.write(chunk)
    try:
        if (stage / PACK_FILE).is_file():
            root_rel = Path('.')
            root = stage
        else:
            children = [child for child in stage.iterdir() if child.is_dir()
                        and (child / PACK_FILE).is_file()]
            if len(children) == 1:
                root_rel = children[0].name
                root = children[0].resolve()
            else:
                raise PackValidationError(
                    f'pack archive has no {PACK_FILE} at its root')
        manifest = load_manifest_file(root)
        if expected_checksum:
            actual = pack_checksum(root)
            if actual != expected_checksum:
                raise PackValidationError(
                    f'{manifest["name"]}: checksum mismatch (expected '
                    f'{expected_checksum}, got {actual})')
        signature_path = root / SIGNATURE_FILE
        if signing_key:
            if not signature_path.is_file():
                raise PackValidationError(
                    f'{manifest["name"]}: pack signing key supplied but '
                    f'{SIGNATURE_FILE} is missing')
            lines = dict(
                line.split(':', 1) for line in
                signature_path.read_text(encoding='utf-8').splitlines()
                if ':' in line)
            signed_checksum = (lines.get('checksum') or '').strip()
            signature = (lines.get('signature') or '').strip()
            if not signed_checksum or not signature:
                raise PackValidationError(
                    f'{manifest["name"]}: {SIGNATURE_FILE} is incomplete')
            actual_checksum = pack_checksum(root)
            if signed_checksum != actual_checksum:
                raise PackValidationError(
                    f'{manifest["name"]}: signed checksum does not match pack '
                    f'contents (signed {signed_checksum}, actual {actual_checksum})')
            if not verify_signature(actual_checksum, signature, signing_key):
                raise PackValidationError(
                    f'{manifest["name"]}: pack signature verification failed')
        dest_root = base if root_rel == Path('.') else base / root_rel
        dest_root.mkdir(parents=True, exist_ok=True)
        for child in root.iterdir():
            destination = dest_root / child.name
            if destination.exists():
                if destination.is_dir() and child.is_dir():
                    shutil.copytree(child, destination, dirs_exist_ok=True,
                                    symlinks=False)
                else:
                    if destination.is_dir():
                        shutil.rmtree(destination)
                    else:
                        destination.unlink()
                    if child.is_dir():
                        shutil.copytree(child, destination, symlinks=False)
                    else:
                        shutil.copy2(child, destination)
            elif child.is_dir():
                shutil.copytree(child, destination, symlinks=False)
            else:
                shutil.copy2(child, destination)
        return dest_root
    finally:
        shutil.rmtree(stage, ignore_errors=True)


# ---------------------------------------------------------------------------
# Registry adapters
# ---------------------------------------------------------------------------

class LocalDirectoryRegistry:
    """Pack registry backed by a local directory of pack directories."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def candidates(self, name: str) -> list[dict]:
        validate_pack_name(name)
        result = []
        for pack_path in discover_pack_paths(self.root):
            try:
                manifest = load_manifest_file(pack_path)
            except PackValidationError:
                continue
            if manifest['name'] == name:
                manifest = dict(manifest)
                manifest['_source_path'] = str(pack_path)
                manifest['_source'] = f'local:{pack_path}'
                result.append(manifest)
        result.sort(key=lambda item: _semver_key(item['version']), reverse=True)
        return result

    def list_packs(self) -> list[dict]:
        result = []
        for pack_path in discover_pack_paths(self.root):
            try:
                manifest = load_manifest_file(pack_path)
            except PackValidationError:
                continue
            item = dict(manifest)
            item['_source_path'] = str(pack_path)
            item['_source'] = f'local:{pack_path}'
            result.append(item)
        result.sort(key=lambda item: (item['name'], _semver_key(item['version'])))
        return result

    def resolve(self, name: str, constraint: str = '*') -> dict | None:
        for manifest in self.candidates(name):
            if satisfies(manifest['version'], constraint):
                return manifest
        return None


class UrlRegistry:
    """Registry backed by an HTTP(S)/file ``index.json`` and archive URLs."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip('/')

    def _index(self) -> list[dict]:
        url = self.base_url + '/index.json'
        parsed = urllib.parse.urlparse(url)
        try:
            if parsed.scheme == 'file':
                path = Path(urllib.request.url2pathname(parsed.path))
                data = json.loads(path.read_text(encoding='utf-8'))
            else:
                with urllib.request.urlopen(url, timeout=20) as response:
                    data = json.loads(response.read().decode('utf-8'))
        except Exception as exc:
            raise PackDependencyError(
                f'cannot read pack registry index {url}: {exc}') from exc
        if isinstance(data, dict):
            data = data.get('packs') or []
        if not isinstance(data, list):
            raise PackDependencyError(f'{url}: registry index must be a list')
        result = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            name = validate_pack_name(entry.get('name'))
            version = normalize_version(entry.get('version'))
            constraints = entry.get('dependencies') or {}
            if not isinstance(constraints, dict):
                raise PackDependencyError(f'{url}: invalid dependencies for {name}')
            result.append({
                'name': name,
                'version': version,
                'description': entry.get('description', ''),
                'qf': validate_constraint(entry.get('qf', '*')),
                'dependencies': _normalize_dependencies(constraints, name),
                '_source_url': entry.get('url') or entry.get('archive'),
                '_source': f'url:{url}',
            })
        return result

    def candidates(self, name: str) -> list[dict]:
        validate_pack_name(name)
        result = [item for item in self._index() if item['name'] == name]
        result.sort(key=lambda item: _semver_key(item['version']), reverse=True)
        return result

    def list_packs(self) -> list[dict]:
        return sorted(self._index(),
                      key=lambda item: (item['name'], _semver_key(item['version'])))

    def resolve(self, name: str, constraint: str = '*') -> dict | None:
        for manifest in self.candidates(name):
            if satisfies(manifest['version'], constraint):
                return manifest
        return None


class GitHubReleaseRegistry:
    """Registry adapter for GitHub release assets named ``<pack>-<version>.<ext>``."""

    def __init__(self, repo: str, api_base: str = 'https://api.github.com'):
        if not re.match(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$', repo or ''):
            raise PackValidationError(
                f'invalid GitHub repository {repo!r}; expected owner/repo')
        self.repo = repo
        self.api_base = api_base.rstrip('/')

    def list_packs(self) -> list[dict]:
        url = f'{self.api_base}/repos/{self.repo}/releases?per_page=100'
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                releases = json.loads(response.read().decode('utf-8'))
        except Exception as exc:
            raise PackDependencyError(
                f'cannot read GitHub releases for {self.repo}: {exc}') from exc
        result = []
        for release in releases:
            for asset in release.get('assets') or []:
                name = str(asset.get('name') or '')
                match = re.match(
                    r'^([a-z][a-z0-9_-]*?)-(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)'
                    r'\.(zip|tar\.gz|tgz|tar)$', name)
                if not match:
                    continue
                pack_name = validate_pack_name(match.group(1))
                version = normalize_version(match.group(2))
                result.append({
                    'name': pack_name,
                    'version': version,
                    'description': release.get('name') or '',
                    'qf': '*',
                    'dependencies': {},
                    '_source_url': asset.get('browser_download_url'),
                    '_source': f'github:{self.repo}',
                    '_asset': name,
                })
        result.sort(key=lambda item: (item['name'], _semver_key(item['version'])))
        return result

    def candidates(self, name: str) -> list[dict]:
        validate_pack_name(name)
        result = [item for item in self.list_packs() if item['name'] == name]
        result.sort(key=lambda item: _semver_key(item['version']), reverse=True)
        return result

    def resolve(self, name: str, constraint: str = '*') -> dict | None:
        for manifest in self.candidates(name):
            if satisfies(manifest['version'], constraint):
                return manifest
        return None


class CompositeRegistry:
    def __init__(self, registries: list[Any] | None = None):
        self.registries = list(registries or [])

    def candidates(self, name: str) -> list[dict]:
        validate_pack_name(name)
        result = []
        for registry in self.registries:
            if hasattr(registry, 'candidates'):
                result.extend(registry.candidates(name))
            elif hasattr(registry, 'list_packs'):
                result.extend(item for item in registry.list_packs()
                              if item.get('name') == name)
        result.sort(key=lambda item: _semver_key(item['version']), reverse=True)
        return result

    def list_packs(self) -> list[dict]:
        result = []
        for registry in self.registries:
            if hasattr(registry, 'list_packs'):
                result.extend(registry.list_packs())
        result.sort(key=lambda item: (item['name'], _semver_key(item['version'])))
        return result

    def resolve(self, name: str, constraint: str = '*') -> dict | None:
        for manifest in self.candidates(name):
            if satisfies(manifest['version'], constraint):
                return manifest
        return None


def _as_registry(item: Any) -> Any:
    if hasattr(item, 'list_packs') or hasattr(item, 'candidates'):
        return item
    text = str(item).strip()
    if text.startswith('github:') or (
            'github.com/' in text and text.endswith('.git') is False
            and '/releases' not in text and not text.endswith(('.zip', '.tar.gz'))):
        if text.startswith('github:'):
            repo = text.split(':', 1)[1]
        else:
            parsed = urllib.parse.urlparse(text)
            repo = '/'.join(parsed.path.strip('/').split('/')[:2])
        return GitHubReleaseRegistry(repo)
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme in ('http', 'https'):
        return UrlRegistry(text)
    return LocalDirectoryRegistry(text)


def build_registries(extra: Any = None, *,
                     project_root: str | Path | None = None,
                     source_parent: Path | None = None) -> CompositeRegistry:
    registries: list[Any] = []
    raw = extra
    if raw is None:
        env_value = os.environ.get('QF_PACK_REGISTRY', '')
        parts = [part.strip() for part in re.split(r'[,%s]' % re.escape(os.pathsep),
                                                   env_value) if part.strip()]
        raw = parts
    if isinstance(raw, (str, Path)):
        raw = [raw]
    for item in raw or []:
        if item:
            registries.append(_as_registry(item))
    if source_parent is not None and Path(source_parent).is_dir():
        registries.append(LocalDirectoryRegistry(source_parent))
    if project_root is not None:
        local_registry = Path(project_root) / 'registry'
        if local_registry.is_dir():
            registries.append(LocalDirectoryRegistry(local_registry))
    default_packs = PACK_ROOTS / 'packs'
    if default_packs.is_dir():
        registries.append(LocalDirectoryRegistry(default_packs))
    examples_dir = PACK_ROOTS / 'examples'
    if examples_dir.is_dir() and any(
            (child / PACK_FILE).is_file() for child in examples_dir.iterdir()
            if child.is_dir()):
        registries.append(LocalDirectoryRegistry(examples_dir))
    return CompositeRegistry(registries)


def registry_listing(registries: Any = None, *,
                     project_root: str | Path | None = None) -> list[dict]:
    composite = registries if isinstance(registries, CompositeRegistry) else \
        build_registries(registries, project_root=project_root)
    result = []
    for item in composite.list_packs():
        result.append({
            'name': item.get('name'),
            'version': item.get('version'),
            'description': item.get('description', ''),
            'qf': item.get('qf', '*'),
            'dependencies': item.get('dependencies') or {},
            'source': item.get('_source') or item.get('_source_path')
                      or item.get('_source_url'),
            'path': item.get('_source_path'),
            'available': True,
        })
    return result


# ---------------------------------------------------------------------------
# Project paths / lockfile
# ---------------------------------------------------------------------------

def project_paths(root: str | Path) -> dict[str, Path]:
    base = Path(root).resolve()
    if base.name == 'qf' and (base / 'db').is_dir():
        base = base.parent
    qf = base / 'qf'
    lock = (qf / 'packs.lock.yaml') if qf.is_dir() else (base / 'packs.lock.yaml')
    return {
        'root': base,
        'qf': qf,
        'db': qf / 'db',
        'manifest': qf / 'db' / 'manifest.yaml',
        'tables': qf / 'db' / 'tables',
        'relations': qf / 'db' / 'relations',
        'migrations': qf / 'db' / 'migrations',
        'permissions': qf / 'db' / 'permissions',
        'pages': base / 'pages',
        'services': qf / 'services',
        'packs': qf / 'packs',
        'lock': lock,
        'app': qf / 'app.yaml',
        'navigation': qf / 'navigation.yaml',
    }


def lockfile_path(root: str | Path) -> Path:
    return project_paths(root)['lock']


def read_lockfile(root: str | Path) -> dict:
    paths = project_paths(root)
    candidates = [paths['lock'], paths['root'] / 'packs.lock.yaml']
    path = next((item for item in candidates if item.is_file()), None)
    if path is None:
        return {'version': 1, 'qf_version': QF_VERSION, 'packs': {}}
    data = _read_yaml(path, label=str(path))
    if not isinstance(data, dict):
        raise PackValidationError(f'{path}: lockfile must be a mapping')
    packs = data.get('packs')
    if packs is None:
        packs = {}
    if not isinstance(packs, dict):
        raise PackValidationError(f'{path}: lockfile packs must be a mapping')
    return {
        'version': int(data.get('version') or 1),
        'qf_version': str(data.get('qf_version') or QF_VERSION),
        'packs': packs,
    }


# Older name used in some callers.
load_lockfile = read_lockfile


def _dump_lock(lock: dict) -> str:
    packs = {}
    for name in sorted((lock.get('packs') or {}).keys()):
        entry = lock['packs'][name]
        if not isinstance(entry, dict):
            raise PackValidationError(f'lock entry {name!r} must be a mapping')
        packs[name] = entry
    document = {
        'version': int(lock.get('version') or 1),
        'qf_version': str(lock.get('qf_version') or QF_VERSION),
        'packs': packs,
    }
    return _dump_yaml(document, sort_keys=True)


def write_lockfile(root: str | Path, lock: dict | None = None,
                   *, rebuild: bool = False) -> dict:
    paths = project_paths(root)
    if lock is None or rebuild:
        lock = build_lockfile(root)
    paths['lock'].parent.mkdir(parents=True, exist_ok=True)
    text = _dump_lock(lock)
    tmp = paths['lock'].with_name(paths['lock'].name + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(paths['lock'])
    return lock


def _installed_pack_records(root: str | Path) -> dict[str, dict]:
    """Discover every installed pack directory, including malformed ones."""
    paths = project_paths(root)
    found: dict[str, dict] = {}
    folders = [paths['packs'], paths['root'] / 'packs']
    if not paths['manifest'].is_file():
        # A container directory (for example the repository ``packs/``)
        # passed directly as --root.
        folders.append(paths['root'])
    for folder in folders:
        if not folder.is_dir():
            continue
        for pack_path in discover_pack_paths(folder):
            try:
                manifest = load_manifest_file(pack_path)
                name = manifest['name']
                record = {'name': name, 'path': pack_path,
                          'manifest': manifest, 'error': None}
            except PackError as exc:
                raw = None
                try:
                    raw = _read_yaml(pack_path / PACK_FILE,
                                     label=str(pack_path / PACK_FILE))
                except PackError:
                    raw = None
                raw_name = raw.get('name') if isinstance(raw, dict) else None
                if isinstance(raw_name, str) and PACK_NAME_RE.fullmatch(raw_name):
                    name = raw_name
                elif pack_path.parent != folder and PACK_NAME_RE.fullmatch(
                        pack_path.parent.name):
                    name = pack_path.parent.name
                elif PACK_NAME_RE.fullmatch(pack_path.name):
                    name = pack_path.name
                else:
                    name = re.sub(r'[^a-z0-9_-]+', '-',
                                  pack_path.name.lower()).strip('-') or 'invalid-pack'
                    if not PACK_NAME_RE.fullmatch(name):
                        name = 'invalid-pack'
                record = {'name': name, 'path': pack_path,
                          'manifest': None, 'error': str(exc),
                          'raw': raw}
            while name in found:
                name = f'{name}-{pack_path.parent.name}-{pack_path.name}'
                name = re.sub(r'[^a-z0-9_-]+', '-', name.lower())
            record['name'] = name
            found.setdefault(name, record)
    return found


def _installed_pack_dirs(root: str | Path) -> dict[str, Path]:
    records = _installed_pack_records(root)
    return {name: record['path'] for name, record in records.items()
            if record.get('manifest') is not None}


def _materialized_yaml_names(root: Path, pack_name: str, kind: str) -> list[str]:
    paths = project_paths(root)
    folder = paths['tables'] if kind == 'tables' else paths['relations']
    path = folder / f'{pack_name}.yaml'
    if not path.is_file():
        return []
    try:
        data = _read_yaml_mapping(path, str(path))
    except PackError:
        return []
    key = 'tables' if kind == 'tables' else 'relations'
    section = data.get(key) or {}
    if not isinstance(section, dict):
        return []
    return sorted(str(name) for name in section)


def _reconstruct_pack_files(root: Path, manifest: dict, pack_name: str) -> list[str]:
    paths = project_paths(root)
    files: list[str] = []
    for rel in (f'qf/db/tables/{pack_name}.yaml',
                f'qf/db/relations/{pack_name}.yaml'):
        if (root / rel).is_file():
            files.append(rel)
    for folder in (paths['pages'], paths['services']):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob('*.yaml')):
            rel = path.relative_to(root).as_posix()
            name = path.name
            if name.startswith(f'_{pack_name}__') or name.startswith(
                    f'{pack_name}__') or name == f'{pack_name}.yaml':
                files.append(rel)
    # Project pages whose content matches the pack's page bytes (including an
    # overridden project page such as home_dashboard.yaml).
    pack_page_bytes = set()
    pack_root = Path(manifest['root'])
    for rel in manifest.get('pages', []):
        try:
            pack_page_bytes.add(_safe_join(pack_root, rel).read_bytes())
        except Exception:
            continue
    if paths['pages'].is_dir():
        for path in sorted(paths['pages'].glob('*.yaml')):
            rel = path.relative_to(root).as_posix()
            if rel in files or path.name.startswith('_'):
                continue
            try:
                if path.read_bytes() in pack_page_bytes:
                    files.append(rel)
            except OSError:
                continue
    # Override backups identify project pages replaced by the pack.
    backup_root = paths['qf'] / '.pack_backups' / pack_name
    if backup_root.is_dir():
        for backup in sorted(backup_root.rglob('*')):
            if backup.is_file():
                rel_path = backup.relative_to(backup_root).as_posix()
                if rel_path not in files and (root / rel_path).is_file():
                    files.append(rel_path)
    return sorted(dict.fromkeys(files))


def _reconstruct_lock_entry(root: Path, manifest: dict,
                            pack_name: str,
                            pack_path: Path | None = None) -> dict:
    paths = project_paths(root)
    checksum_path = pack_path or (paths['packs'] / pack_name)
    entry = {
        'name': pack_name,
        'version': manifest['version'],
        'checksum': pack_checksum(checksum_path),
        'qf': manifest['qf'],
        'dependencies': manifest['dependencies'],
        'description': manifest.get('description', ''),
        'enabled': True,
        'source': f'local:qf/packs/{pack_name}',
        'tables': sorted(_manifest_table_names(manifest)),
        'relations': sorted(_manifest_relation_names(manifest)),
        'pages': sorted(_manifest_page_keys(manifest)),
        'queries': sorted(_manifest_runtime_names(manifest, 'queries')),
        'commands': sorted(_manifest_runtime_names(manifest, 'commands')),
        'services': sorted(_manifest_service_names(manifest)),
        'owned_tables': _materialized_yaml_names(root, pack_name, 'tables'),
        'owned_relations': _materialized_yaml_names(root, pack_name,
                                                    'relations'),
        'files': _reconstruct_pack_files(root, manifest, pack_name),
        'permissions': {'crud': [], 'rules': [], 'fields': []},
        'navigation_added': {'groups': [], 'items': []},
        'migrations': [],
        'seeds': sorted(manifest.get('seeds', [])) + [
            f'inline:{index}'
            for index in range(len(manifest.get('inline_seeds', [])))],
        'connector_dir': (f'packs/{pack_name}'
                          if (root / 'packs' / pack_name).is_dir() else None),
        'assets_dir': (f'assets/{pack_name}'
                       if (root / 'assets' / pack_name).is_dir() else None),
        'overridden_files': [],
        'uninstall': manifest.get('uninstall') or {'data': 'refuse'},
    }
    try:
        entries = _pack_migration_entries(manifest, [])
        entry['migrations'] = [
            {'source': item['source'], 'id': item['id'],
             'sha256': item['sha256']} for item in entries]
    except PackError:
        entry['migrations'] = []
    backup_root = paths['qf'] / '.pack_backups' / pack_name
    if backup_root.is_dir():
        overrides = []
        for backup in sorted(backup_root.rglob('*')):
            if backup.is_file():
                rel_path = backup.relative_to(backup_root).as_posix()
                overrides.append({
                    'path': rel_path,
                    'backup': backup.relative_to(root).as_posix(),
                })
        entry['overridden_files'] = overrides
    return entry


def build_lockfile(root: str | Path) -> dict:
    """Rebuild the lockfile from installed pack manifests, preserving metadata.

    Existing entries whose directories are temporarily absent are preserved
    (with their checksum) rather than silently dropped. Malformed pack
    directories are recorded with an ``error`` field instead of vanishing.
    """
    base = Path(root).resolve()
    previous = read_lockfile(base)
    packs = copy.deepcopy(previous.get('packs') or {})
    records = _installed_pack_records(base)
    for name, record in sorted(records.items()):
        pack_path = record['path']
        manifest = record.get('manifest')
        entry = packs.get(name)
        if not isinstance(entry, dict):
            entry = {}
        if manifest is None:
            checksum = None
            try:
                checksum = pack_checksum(pack_path)
            except PackError:
                pass
            entry.setdefault('version', None)
            entry['checksum'] = checksum or entry.get('checksum')
            entry.setdefault('enabled', True)
            entry.setdefault('source', f'local:{pack_path}')
            entry['error'] = record.get('error') or 'invalid pack manifest'
            packs[name] = entry
            continue
        entry.pop('error', None)
        checksum = pack_checksum(pack_path)
        if not entry:
            entry = _reconstruct_lock_entry(base, manifest, name, pack_path)
        entry.update({
            'version': manifest['version'],
            'checksum': checksum,
            'qf': manifest['qf'],
            'dependencies': manifest['dependencies'],
            'description': manifest.get('description', ''),
            'tables': sorted(_manifest_table_names(manifest)),
            'relations': sorted(_manifest_relation_names(manifest)),
            'pages': sorted(_manifest_page_keys(manifest)),
            'queries': sorted(_manifest_runtime_names(manifest, 'queries')),
            'commands': sorted(_manifest_runtime_names(manifest, 'commands')),
            'services': sorted(_manifest_service_names(manifest)),
        })
        entry.setdefault('enabled', True)
        entry.setdefault('source', f'local:qf/packs/{name}')
        entry.setdefault('owned_tables',
                         _materialized_yaml_names(base, name, 'tables'))
        entry.setdefault('owned_relations',
                         _materialized_yaml_names(base, name, 'relations'))
        entry.setdefault('files',
                         _reconstruct_pack_files(base, manifest, name))
        entry.setdefault('permissions',
                         {'crud': [], 'rules': [], 'fields': []})
        entry.setdefault('navigation_added', {'groups': [], 'items': []})
        entry.setdefault('seeds', sorted(manifest.get('seeds', [])) + [
            f'inline:{index}'
            for index in range(len(manifest.get('inline_seeds', [])))])
        entry.setdefault('connector_dir',
                         f'packs/{name}'
                         if (base / 'packs' / name).is_dir() else None)
        entry.setdefault('assets_dir',
                         f'assets/{name}'
                         if (base / 'assets' / name).is_dir() else None)
        entry.setdefault('overridden_files', [])
        entry.setdefault('uninstall',
                         manifest.get('uninstall') or {'data': 'refuse'})
        if 'migrations' not in entry:
            try:
                entries = _pack_migration_entries(manifest, [])
                entry['migrations'] = [
                    {'source': item['source'], 'id': item['id'],
                     'sha256': item['sha256']} for item in entries]
            except PackError:
                entry['migrations'] = []
        packs[name] = entry
    lock = {
        'version': int(previous.get('version') or 1),
        'qf_version': str(previous.get('qf_version') or QF_VERSION),
        'packs': packs,
    }
    return lock


def lock_project(root: str | Path) -> dict:
    return write_lockfile(root, rebuild=True)


pack_lock = lock_project


def _manifest_table_names(manifest: dict) -> set[str]:
    root = Path(manifest['root'])
    names: set[str] = set()
    for rel in manifest.get('tables', []):
        data = _read_yaml(_safe_join(root, rel), label=rel)
        if isinstance(data, dict) and isinstance(data.get('tables'), dict):
            names.update(str(name) for name in data['tables'])
    return names


def _manifest_relation_names(manifest: dict) -> set[str]:
    root = Path(manifest['root'])
    names: set[str] = set()
    for rel in manifest.get('relations', []):
        data = _read_yaml(_safe_join(root, rel), label=rel)
        if isinstance(data, dict) and isinstance(data.get('relations'), dict):
            names.update(str(name) for name in data['relations'])
    return names


def _manifest_page_keys(manifest: dict) -> set[str]:
    root = Path(manifest['root'])
    keys: set[str] = set()
    for rel in manifest.get('pages', []):
        path = _safe_join(root, rel)
        if path.name.startswith('_'):
            continue
        data = _read_yaml(path, label=rel)
        if isinstance(data, dict) and isinstance(data.get('key'), str):
            keys.add(data['key'])
    return keys


def _manifest_runtime_names(manifest: dict, kind: str) -> set[str]:
    root = Path(manifest['root'])
    names: set[str] = set()
    paths = set(manifest.get('queries', []) if kind == 'queries'
                else manifest.get('commands', []))
    paths.update(manifest.get('pages', []))
    for rel in sorted(paths):
        path = _safe_join(root, rel)
        if not path.is_file():
            continue
        try:
            data = _read_yaml(path, label=rel)
        except PackError:
            continue
        if isinstance(data, dict) and isinstance(data.get(kind), dict):
            names.update(str(name) for name in data[kind])
    inline = manifest.get('inline_queries' if kind == 'queries'
                          else 'inline_commands') or {}
    if isinstance(inline, dict):
        names.update(str(name) for name in inline)
    return names


def _manifest_service_names(manifest: dict) -> set[str]:
    root = Path(manifest['root'])
    names: set[str] = set()
    for rel in manifest.get('services', []):
        data = _read_yaml(_safe_join(root, rel), label=rel)
        if isinstance(data, dict) and isinstance(data.get('services'), dict):
            names.update(str(name) for name in data['services'])
    inline = manifest.get('inline_services') or {}
    if isinstance(inline, dict):
        names.update(str(name) for name in inline)
    return names


def list_installed_packs(root: str | Path) -> list[dict]:
    """List every installed/discovered pack under *root* (never just one)."""
    paths = project_paths(root)
    lock = read_lockfile(root)
    lock_packs = lock.get('packs') or {}
    records = _installed_pack_records(root)
    names = sorted(set(lock_packs) | set(records))
    result = []
    for name in names:
        entry = lock_packs.get(name) or {}
        record = records.get(name) or {}
        pack_path = record.get('path')
        manifest = record.get('manifest')
        error = record.get('error') or entry.get('error')
        if record.get('raw') is not None and manifest is None and not error:
            error = 'invalid pack manifest'
        version = entry.get('version') or (manifest or {}).get('version')
        if version is None and isinstance(record.get('raw'), dict):
            version = record['raw'].get('version')
        checksum = entry.get('checksum')
        if pack_path is not None and not checksum:
            try:
                checksum = pack_checksum(pack_path)
            except PackError:
                pass
        result.append({
            'name': name,
            'version': version,
            'enabled': bool(entry.get('enabled', True)),
            'checksum': checksum,
            'source': entry.get('source') or (
                f'local:{pack_path}' if pack_path else None),
            'path': str(pack_path) if pack_path else None,
            'dependencies': entry.get('dependencies')
                            or (manifest or {}).get('dependencies') or {},
            'tables': entry.get('tables')
                      or (sorted(_manifest_table_names(manifest))
                          if manifest else entry.get('tables') or []),
            'pages': entry.get('pages') or (sorted(_manifest_page_keys(manifest))
                                            if manifest else []),
            'installed': bool(entry),
            'error': error,
        })
    return result


def apply_installed_seeds(root: str | Path | None = None, engine=None,
                          schema=None) -> dict:
    """Apply declarative seeds for enabled installed packs (idempotent)."""
    if root is None:
        root = _project_root_from_env()
    if root is None:
        return {'packs': 0, 'inserted': 0, 'skipped': 0}
    paths = project_paths(root)
    if not paths['lock'].is_file():
        return {'packs': 0, 'inserted': 0, 'skipped': 0}
    lock = read_lockfile(root)
    if not lock.get('packs'):
        return {'packs': 0, 'inserted': 0, 'skipped': 0}
    from sqlalchemy import create_engine

    own_engine = engine is None
    snapshot_tx = None
    if own_engine:
        db_path = paths['root'] / 'app.db'
        engine = create_engine(f'sqlite:///{db_path}', future=True)
    try:
        if schema is None:
            from hms.services import qf_schema
            schema = qf_schema.load_schema(paths['manifest'])
        counts = {'packs': 0, 'inserted': 0, 'skipped': 0}
        for name, entry in sorted(lock.get('packs', {}).items()):
            if not entry.get('enabled', True):
                continue
            pack_dir = paths['packs'] / name
            if not (pack_dir / PACK_FILE).is_file():
                continue
            manifest = load_manifest_file(pack_dir)
            ops = _collect_seed_ops(manifest)
            if not ops:
                continue
            counts['packs'] += 1
            result = _apply_seed_ops(engine, schema, ops)
            counts['inserted'] += result['inserted']
            counts['skipped'] += result['skipped']
        return counts
    finally:
        if own_engine:
            engine.dispose()


def _project_root_from_env() -> Path | None:
    if os.environ.get('QF_PACK_ROOT'):
        return Path(os.environ['QF_PACK_ROOT']).resolve()
    if os.environ.get('QF_APP_DIR'):
        base = Path(os.environ['QF_APP_DIR']).resolve()
        if base.name == 'qf':
            return base.parent
        return base
    if os.environ.get('QF_DB_DIR'):
        base = Path(os.environ['QF_DB_DIR']).resolve()
        if base.name == 'db' and base.parent.name == 'qf':
            return base.parent.parent
        return base
    return None


# ---------------------------------------------------------------------------
# Project scaffolding / transaction
# ---------------------------------------------------------------------------

def ensure_project(root: str | Path, name: str | None = None) -> Path:
    """Create a minimal QF project layout when *root* is not a project yet."""
    paths = project_paths(root)
    base = paths['root']
    if paths['manifest'].is_file():
        return base
    base.mkdir(parents=True, exist_ok=True)
    for folder in (paths['tables'], paths['relations'], paths['migrations'],
                   paths['permissions'], paths['services'], paths['pages'],
                   paths['packs']):
        folder.mkdir(parents=True, exist_ok=True)
    project_name = name or base.name.replace('-', ' ').replace('_', ' ').title() or 'QF Project'
    slug = re.sub(r'[^a-z0-9]+', '-', project_name.lower()).strip('-') or 'qf-project'
    if not paths['app'].is_file():
        paths['app'].write_text(_dump_yaml({'app': {
            'name': project_name,
            'short_name': project_name[:24],
            'tagline': 'A Qrokflow application',
            'icon': 'fas fa-cube',
            'login_title': project_name,
            'login_subtitle': f'Sign in to {project_name}',
            'show_patient_context': False,
            'show_default_credentials': True,
        }}), encoding='utf-8')
    if not paths['navigation'].is_file():
        paths['navigation'].write_text(_dump_yaml({'navigation': {'groups': []}}),
                                       encoding='utf-8')
    if not paths['manifest'].is_file():
        (paths['tables'] / 'app.yaml').write_text(
            _dump_yaml({'version': 1, 'tables': {}}), encoding='utf-8')
        (paths['relations'] / 'app.yaml').write_text(
            _dump_yaml({'version': 1, 'relations': {}}), encoding='utf-8')
        paths['manifest'].write_text(_dump_yaml({
            'version': 1,
            'name': slug,
            'description': project_name,
            'paths': {
                'tables': 'tables',
                'relations': 'relations',
                'migrations': 'migrations',
                'permissions': 'permissions',
            },
            'packs': {
                'app': {'tables': ['app.yaml'], 'relations': ['app.yaml']},
            },
        }), encoding='utf-8')
    crud_path = paths['permissions'] / 'crud.yaml'
    if not crud_path.is_file():
        crud_path.write_text(_dump_yaml({'version': 1, 'tables': {}}),
                             encoding='utf-8')
    rules_path = paths['permissions'] / 'rules.yaml'
    if not rules_path.is_file():
        rules_path.write_text(_dump_yaml({'version': 1, 'rules': {}, 'fields': {}}),
                              encoding='utf-8')
    return base


class _Transaction:
    """File/directory snapshot used to make install/upgrade/uninstall atomic."""

    def __init__(self, root: Path):
        self.root = root
        self._files: dict[Path, bytes | None] = {}
        self._trees: dict[Path, Path | None] = {}
        self._backup_root = Path(tempfile.mkdtemp(
            prefix='qf-pack-tx-', dir=_temp_base()))

    _SYMLINK_PREFIX = b'__QF_SYMLINK__:'

    def track(self, path: str | Path) -> None:
        path = Path(path)
        if path in self._files or path in self._trees:
            return
        if any(path == tree or tree in path.parents for tree in self._trees):
            return
        if path.is_symlink():
            self._files[path] = (self._SYMLINK_PREFIX
                                 + os.readlink(path).encode('utf-8'))
            return
        if path.is_dir():
            self.track_tree(path)
            return
        self._files[path] = path.read_bytes() if path.is_file() else None

    def track_tree(self, path: str | Path) -> None:
        path = Path(path)
        if path in self._trees or any(path == tree or tree in path.parents
                                      for tree in self._trees):
            return
        if path.is_symlink():
            self.track(path)
            return
        if path.exists() and path.is_file():
            self.track(path)
            return
        backup = None
        if path.is_dir():
            backup = self._backup_root / f'backup-{len(self._trees)}'
            shutil.copytree(path, backup)
        self._trees[path] = backup

    def write_bytes(self, path: str | Path, data: bytes) -> None:
        path = Path(path)
        self.track(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.qf-pack.tmp')
        tmp.write_bytes(data)
        tmp.replace(path)

    def write_text(self, path: str | Path, text: str) -> None:
        self.write_bytes(path, text.encode('utf-8'))

    def write_yaml(self, path: str | Path, data: Any) -> None:
        self.write_text(path, _dump_yaml(data))

    def delete(self, path: str | Path, *, tree: bool = False) -> None:
        path = Path(path)
        if path.is_symlink():
            self.track(path)
            path.unlink()
            return
        if tree:
            self.track_tree(path)
            if path.is_dir():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()
            return
        self.track(path)
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()

    def replace_tree(self, path: str | Path, source: Path) -> None:
        path = Path(path)
        self.track_tree(path)
        if path.exists():
            shutil.rmtree(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, path, symlinks=False)

    def rollback(self) -> None:
        for path, backup in self._trees.items():
            try:
                if path.exists():
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
                if backup is not None and backup.exists():
                    shutil.copytree(backup, path)
            except Exception:
                pass
        for path, data in self._files.items():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if data is not None and data.startswith(self._SYMLINK_PREFIX):
                    if path.is_symlink() or path.is_file():
                        path.unlink()
                    elif path.is_dir():
                        shutil.rmtree(path)
                    os.symlink(
                        data[len(self._SYMLINK_PREFIX):].decode('utf-8'),
                        path)
                elif data is None:
                    if path.is_symlink() or path.is_file():
                        path.unlink()
                    elif path.is_dir():
                        shutil.rmtree(path)
                else:
                    if path.is_symlink():
                        path.unlink()
                    path.write_bytes(data)
            except Exception:
                pass

    def commit(self) -> None:
        shutil.rmtree(self._backup_root, ignore_errors=True)

    def cleanup(self) -> None:
        shutil.rmtree(self._backup_root, ignore_errors=True)


def _temp_base() -> str:
    preferred = Path('/tmp/opencode')
    if preferred.is_dir():
        return str(preferred)
    return tempfile.gettempdir()


def _new_tempdir(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix, dir=_temp_base()))


# ---------------------------------------------------------------------------
# Staging sources + dependency resolution
# ---------------------------------------------------------------------------

def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read(MAX_ARCHIVE_BYTES + 1)
    except Exception as exc:
        raise PackInstallError(f'cannot download pack from {url}: {exc}') from exc


def _copy_pack_tree(source: Path, target: Path) -> None:
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo', '.DS_Store',
                                    '*.db')
    for path in source.rglob('*'):
        if path.is_symlink():
            raise PackValidationError(
                f'{source}: symlinks are not allowed in packs ({path})')
    shutil.copytree(source, target, symlinks=False, ignore=ignore,
                    dirs_exist_ok=True)


def _select_pack_dir(container: Path, name: str | None = None,
                     version: str | None = None) -> Path:
    """Pick the pack directory inside a container (including versioned layouts)."""
    matches: list[tuple[tuple, Path, str]] = []
    available: list[str] = []
    for pack_path in discover_pack_paths(container):
        try:
            manifest = load_manifest_file(pack_path)
        except PackValidationError:
            continue
        available.append(manifest['name'])
        if name and manifest['name'] != name:
            continue
        if version and not satisfies(manifest['version'], version):
            continue
        matches.append((_semver_key(manifest['version']), pack_path,
                        manifest['name']))
    if not matches:
        raise PackInstallError(
            f'{container}: pack {name!r} not found '
            f'(available: {", ".join(sorted(set(available))) or "none"})')
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def _stage_source(source: Any, *, registry: CompositeRegistry | None = None,
                  version: str | None = None, name: str | None = None,
                  temp_root: Path,
                  signing_key: str | bytes | None = None) -> dict:
    """Materialise *source* into a temporary pack directory and validate it."""
    staged = temp_root / 'source'
    staged.mkdir(parents=True, exist_ok=True)
    origin = str(source) if not isinstance(source, (bytes, bytearray)) else 'archive:bytes'
    if isinstance(source, (bytes, bytearray)):
        root = unpack_pack(bytes(source), staged, signing_key=signing_key)
    else:
        text = str(source)
        parsed = urllib.parse.urlparse(text)
        path = Path(text).expanduser()
        if path.exists():
            if path.is_dir():
                if (path / PACK_FILE).is_file():
                    selected = path
                else:
                    selected = _select_pack_dir(path, name=name, version=version)
                _copy_pack_tree(selected, staged)
                root = staged
            elif path.is_file():
                if path.name == PACK_FILE:
                    _copy_pack_tree(path.parent, staged)
                    root = staged
                else:
                    root = unpack_pack(path, staged,
                                       signing_key=signing_key)
            else:
                raise PackInstallError(f'pack source not found: {source}')
        elif parsed.scheme in ('http', 'https', 'file'):
            if parsed.scheme == 'file':
                file_path = Path(urllib.request.url2pathname(parsed.path))
                root = unpack_pack(file_path, staged,
                                   signing_key=signing_key)
            else:
                root = unpack_pack(_download(text), staged,
                                   signing_key=signing_key)
        else:
            # Registry reference: name or name@version
            ref_name = text
            ref_constraint = version or '*'
            if '@' in text and not version:
                ref_name, ref_constraint = text.rsplit('@', 1)
            if name:
                ref_name = name
            ref_name = validate_pack_name(ref_name.strip())
            if registry is None:
                raise PackInstallError(
                    f'cannot resolve pack {text!r}: no registry configured')
            candidate = registry.resolve(ref_name, validate_constraint(ref_constraint))
            if candidate is None:
                raise PackDependencyError(
                    f'pack {ref_name!r} matching {ref_constraint!r} was not '
                    f'found in the configured pack registry')
            root = _materialize_candidate(candidate, staged,
                                          signing_key=signing_key)
            origin = candidate.get('_source', origin)
    manifest = load_manifest_file(root)
    if name and manifest['name'] != name:
        raise PackValidationError(
            f'source manifest name {manifest["name"]!r} does not match {name!r}')
    if version:
        constraint = validate_constraint(version)
        if not satisfies(manifest['version'], constraint):
            raise PackDependencyError(
                f'pack {manifest["name"]} version {manifest["version"]} does '
                f'not satisfy requested constraint {constraint!r}')
    if not qf_compatible(manifest):
        raise PackDependencyError(
            f'pack {manifest["name"]} {manifest["version"]} requires QF '
            f'{manifest["qf"]}, but this runtime is QF {QF_VERSION}')
    return {'manifest': manifest, 'dir': root, 'origin': origin}

def _materialize_candidate(candidate: dict, target: Path,
                           signing_key: str | bytes | None = None) -> Path:
    source_path = candidate.get('_source_path')
    if source_path and Path(source_path).is_dir():
        _copy_pack_tree(Path(source_path), target)
        return target
    url = candidate.get('_source_url')
    if not url:
        raise PackDependencyError(
            f'registry entry for {candidate.get("name")} has no source path '
            'or download URL')
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == 'file':
        source_path = Path(urllib.request.url2pathname(parsed.path))
        if source_path.is_dir():
            _copy_pack_tree(source_path, target)
            return target
        return unpack_pack(source_path, target, signing_key=signing_key)
    return unpack_pack(_download(url), target, signing_key=signing_key)

def _installed_manifests(root: Path) -> dict[str, dict]:
    installed = _installed_pack_dirs(root)
    result = {}
    for name, pack_path in installed.items():
        try:
            result[name] = load_manifest_file(pack_path)
        except PackError:
            continue
    return result


def _resolve_plan(*, root: Path, target: dict, registries: CompositeRegistry,
                  qf_version: str | None = None) -> dict:
    """Resolve the target pack and its dependency closure.

    Returns ``{'selected': {name: candidate}, 'order': [names]}`` where each
    candidate is a mapping with ``manifest``/``_source_path`` or staged dir.
    Installed packs are fixed unless they are the target being upgraded.
    """
    qf_version = qf_version or os.environ.get('QF_VERSION') or QF_VERSION
    lock = read_lockfile(root)
    installed_dirs = _installed_pack_dirs(root)
    installed_manifests = {}
    for name, pack_path in installed_dirs.items():
        try:
            manifest = load_manifest_file(pack_path)
        except PackError:
            continue
        installed_manifests[name] = manifest
    target_entry = lock.get('packs', {}).get(target['manifest']['name'], {})

    fixed: dict[str, dict] = {}
    for name, manifest in installed_manifests.items():
        entry = lock.get('packs', {}).get(name, {})
        fixed[name] = {
            'manifest': manifest,
            'installed': True,
            'path': installed_dirs[name],
            'enabled': bool(entry.get('enabled', True)),
        }
    target_name = target['manifest']['name']
    fixed[target_name] = {
        'manifest': target['manifest'],
        'installed': target_name in installed_manifests,
        'target': True,
        'path': target['dir'],
        'origin': target['origin'],
    }

    constraints: dict[str, list[tuple[str, str]]] = {}

    def add_constraint(name: str, constraint: str, requester: str) -> None:
        constraints.setdefault(name, []).append((constraint, requester))

    add_constraint(target_name, '*', 'install request')
    # Installed packs' dependency constraints remain active, except for the
    # target being upgraded/replaced (its dependencies come from the new
    # manifest when the target candidate is selected).
    for name, manifest in installed_manifests.items():
        if name == target_name:
            continue
        for dep, constraint in manifest.get('dependencies', {}).items():
            add_constraint(dep, constraint, f'{name}@{manifest["version"]}')
    # If the target is being upgraded, include its dependencies (added when
    # selected below); if target itself is installed it is replaced.

    selected: dict[str, dict] = {}
    failure_reasons: list[str] = []

    def candidates_for(name: str) -> list[dict]:
        if name in fixed:
            return [fixed[name]]
        wrapped = []
        for candidate in registries.candidates(name):
            if 'manifest' in candidate:
                wrapped.append(candidate)
            else:
                entry = dict(candidate)
                entry['manifest'] = candidate
                wrapped.append(entry)
        return wrapped

    def backtrack(stack: tuple[str, ...] = ()) -> bool:
        pending = sorted(name for name in constraints if name not in selected)
        if not pending:
            return True
        name = pending[0]
        candidates = candidates_for(name)
        if not candidates:
            failure_reasons.append(
                f'{name}: no pack found in installed packs or registry')
            return False
        for candidate in candidates:
            manifest = candidate['manifest']
            constraints_for_name = constraints.get(name, [])
            if not all(satisfies(manifest['version'], constraint)
                       for constraint, _ in constraints_for_name):
                continue
            if not qf_compatible(manifest, qf_version):
                continue
            if name in stack:
                failure_reasons.append(
                    f'{name}: dependency cycle: {" -> ".join(stack + (name,))}')
                continue
            selected[name] = candidate
            added: list[tuple[str, str, str]] = []
            ok = True
            reasons_before = len(failure_reasons)
            for dep, constraint in manifest.get('dependencies', {}).items():
                if dep == name:
                    failure_reasons.append(
                        f'{name}@{manifest["version"]}: cannot depend on itself')
                    ok = False
                    break
                if dep in selected and not satisfies(
                        selected[dep]['manifest']['version'], constraint):
                    failure_reasons.append(
                        f'{name}@{manifest["version"]} requires '
                        f'{dep} {constraint}, but {dep} '
                        f'{selected[dep]["manifest"]["version"]} is selected')
                    ok = False
                    break
                if dep in fixed and not selected.get(dep) and not satisfies(
                        fixed[dep]['manifest']['version'], constraint):
                    failure_reasons.append(
                        f'{name}@{manifest["version"]} requires '
                        f'{dep} {constraint}, but {dep} '
                        f'{fixed[dep]["manifest"]["version"]} is installed')
                    ok = False
                    break
                requester = f'{name}@{manifest["version"]}'
                constraints.setdefault(dep, []).append((constraint, requester))
                added.append((dep, constraint, requester))
            if ok and backtrack(stack + (name,)):
                return True
            for dep, constraint, requester in added:
                bucket = constraints.get(dep, [])
                try:
                    bucket.remove((constraint, requester))
                except ValueError:
                    pass
                if not bucket:
                    constraints.pop(dep, None)
            del selected[name]
        return False

    if not backtrack():
        details = []
        for name in sorted(constraints):
            versions = []
            if name in fixed:
                versions = [fixed[name]['manifest']['version']]
            else:
                versions = [cand['manifest']['version']
                            for cand in registries.candidates(name)]
            required = '; '.join(
                f'{constraint} (from {requester})'
                for constraint, requester in constraints[name])
            available = ', '.join(versions) if versions else 'none'
            details.append(f'  - {name}: requires {required}; available: {available}')
        extra = ''
        if failure_reasons:
            unique = list(dict.fromkeys(failure_reasons))[:6]
            extra = '\n  ' + '\n  '.join(unique)
        raise PackDependencyError(
            'Cannot resolve pack dependencies for '
            f'{target_name}@{target["manifest"]["version"]}:\n' +
            '\n'.join(details) + extra)

    # Validate all selected versions against the final constraint set.
    for name, candidate in selected.items():
        manifest = candidate['manifest']
        if not qf_compatible(manifest, qf_version):
            raise PackDependencyError(
                f'pack {name} {manifest["version"]} requires QF {manifest["qf"]}, '
                f'but this runtime is QF {qf_version}')
        for constraint, requester in constraints.get(name, []):
            if not satisfies(manifest['version'], constraint):
                raise PackDependencyError(
                    f'{name} {manifest["version"]} does not satisfy '
                    f'{constraint} required by {requester}')
        if candidate.get('installed') and not candidate.get('target'):
            entry = lock.get('packs', {}).get(name, {})
            if not entry.get('enabled', True):
                raise PackDependencyError(
                    f'pack {name} is installed but disabled; enable it before '
                    'installing packs that depend on it')

    order = _dependency_order(selected, target_name)
    # Return only the target + packs that are not installed (new dependencies);
    # installed packs are already materialised.
    return {'selected': selected, 'order': order, 'fixed': fixed,
            'installed_manifests': installed_manifests}


def _dependency_order(selected: dict[str, dict], target_name: str) -> list[str]:
    ordered: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise PackDependencyError(f'dependency cycle involving {name!r}')
        visiting.add(name)
        candidate = selected.get(name)
        if candidate:
            for dep in sorted(candidate['manifest'].get('dependencies', {})):
                if dep in selected:
                    visit(dep)
        visiting.remove(name)
        visited.add(name)
        ordered.append(name)

    if target_name in selected:
        visit(target_name)
    for name in sorted(selected):
        visit(name)
    return ordered


def resolve_dependencies(root: str | Path, pack: str | dict,
                         *, registry: Any = None,
                         version: str | None = None) -> dict:
    """Resolve a pack requirement against installed packs and registries."""
    base = Path(root).resolve()
    temp_root = _new_tempdir('qf-pack-resolve-')
    try:
        regs = build_registries(registry, project_root=base)
        if isinstance(pack, dict):
            source_dir = Path(pack.get('root') or base)
            staged_dir = temp_root / 'source'
            _copy_pack_tree(source_dir, staged_dir)
            target = _stage_source(staged_dir, registry=regs, version=version,
                                   temp_root=temp_root)
        else:
            candidate_path = Path(str(pack))
            if candidate_path.exists():
                target = _stage_source(candidate_path, registry=regs,
                                       version=version, temp_root=temp_root)
            else:
                name = str(pack)
                ref_version = version
                if '@' in name and not version:
                    name, ref_version = name.rsplit('@', 1)
                target = _stage_source(name, registry=regs, version=ref_version,
                                       temp_root=temp_root)
        if target['dir'].parent != temp_root:
            pass
        plan = _resolve_plan(root=base, target=target, registries=regs)
        result = []
        for name in plan['order']:
            candidate = plan['selected'][name]
            manifest = candidate['manifest']
            result.append({
                'name': name,
                'version': manifest['version'],
                'qf': manifest['qf'],
                'dependencies': manifest['dependencies'],
                'installed': bool(candidate.get('installed')),
                'target': bool(candidate.get('target')),
                'source': candidate.get('origin')
                          or candidate.get('path')
                          or candidate.get('_source'),
            })
        return {'ok': True, 'packs': result,
                'order': plan['order']}
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# Parsing helpers for pack assets
# ---------------------------------------------------------------------------

def _parse_tables(manifest: dict) -> dict[str, dict]:
    root = Path(manifest['root'])
    tables: dict[str, dict] = {}
    for rel in manifest.get('tables', []):
        data = _read_yaml_mapping(_safe_join(root, rel), rel)
        for raw_name, spec in (data.get('tables') or {}).items():
            name = str(raw_name)
            if name in tables:
                raise PackValidationError(
                    f'pack {manifest["name"]}: duplicate table {name!r}')
            if not isinstance(spec, dict):
                raise PackValidationError(
                    f'{rel}:{name}: table spec must be a mapping')
            tables[name] = spec
    return tables


def _parse_relations(manifest: dict) -> dict[str, dict]:
    root = Path(manifest['root'])
    relations: dict[str, dict] = {}
    for rel in manifest.get('relations', []):
        data = _read_yaml_mapping(_safe_join(root, rel), rel)
        for raw_name, spec in (data.get('relations') or {}).items():
            name = str(raw_name)
            if name in relations:
                raise PackValidationError(
                    f'pack {manifest["name"]}: duplicate relation {name!r}')
            if not isinstance(spec, dict):
                raise PackValidationError(
                    f'{rel}:{name}: relation spec must be a mapping')
            relations[name] = spec
    return relations


def _parse_pages(manifest: dict) -> tuple[list[tuple[str, bytes, dict]], list[tuple[str, bytes, dict]]]:
    root = Path(manifest['root'])
    pages: list[tuple[str, bytes, dict]] = []
    fragments: list[tuple[str, bytes, dict]] = []
    seen: set[str] = set()
    for rel in manifest.get('pages', []):
        if rel in seen:
            continue
        seen.add(rel)
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        item = (rel, path.read_bytes(), data)
        if path.name.startswith('_'):
            fragments.append(item)
        else:
            pages.append(item)
    return pages, fragments


def _parse_permissions(manifest: dict) -> tuple[dict, dict, dict]:
    root = Path(manifest['root'])
    crud: dict[str, dict] = {}
    rules: dict[str, dict] = {}
    fields: dict[str, dict] = {}
    for rel in manifest.get('permissions', []):
        data = _read_yaml_mapping(_safe_join(root, rel), rel)
        if isinstance(data.get('tables'), dict):
            for table, spec in data['tables'].items():
                crud[str(table)] = spec
        if isinstance(data.get('rules'), dict):
            for table, expr in data['rules'].items():
                rules[str(table)] = expr
        if isinstance(data.get('fields'), dict):
            for key, spec in data['fields'].items():
                fields[str(key)] = spec
    return crud, rules, fields


def _parse_services(manifest: dict) -> list[tuple[str, bytes, dict]]:
    root = Path(manifest['root'])
    result = []
    for rel in manifest.get('services', []):
        path = _safe_join(root, rel)
        data = _read_yaml_mapping(path, rel)
        services = data.get('services') or {}
        if not isinstance(services, dict):
            raise PackValidationError(f'{rel}: services must be a mapping')
        result.append((rel, path.read_bytes(), services))
    return result


def _parse_runtime_fragments(manifest: dict) -> list[tuple[str, dict]]:
    """Return global pages fragments for query/command files and inline specs."""
    root = Path(manifest['root'])
    result: list[tuple[str, dict]] = []
    seen_paths: set[str] = set()
    for kind in ('queries', 'commands'):
        for rel in manifest.get(kind, []):
            if rel in seen_paths:
                continue
            path = _safe_join(root, rel)
            data = _read_yaml_mapping(path, rel)
            if 'queries' not in data and 'commands' not in data:
                # A bare mapping is interpreted as the requested kind.
                payload = {kind: data.get(kind, data)}
            else:
                payload = data
            result.append((rel, payload))
            seen_paths.add(rel)
    inline = {}
    if manifest.get('inline_queries'):
        inline['queries'] = manifest['inline_queries']
    if manifest.get('inline_commands'):
        inline['commands'] = manifest['inline_commands']
    if inline:
        result.append(('__inline_runtime__.yaml', inline))
    return result


def _collect_seed_ops(manifest: dict) -> list[dict]:
    root = Path(manifest['root'])
    operations: list[dict] = []
    for rel in manifest.get('seeds', []):
        data = _read_yaml_mapping(_safe_join(root, rel), rel)
        if isinstance(data.get('seeds'), list):
            entries = data['seeds']
        elif 'table' in data or 'seeder' in data:
            entries = [data]
        else:
            raise PackValidationError(f'{rel}: seed file needs a seeds list')
        for entry in entries:
            if not isinstance(entry, dict):
                raise PackValidationError(f'{rel}: seed entry must be a mapping')
            operations.append(entry)
    for entry in manifest.get('inline_seeds', []):
        if isinstance(entry, dict):
            operations.append(entry)
    for entry in operations:
        if 'seeder' in entry:
            continue
        if not isinstance(entry.get('table'), str) or not entry['table']:
            raise PackValidationError('seed entry needs a table name')
        rows = entry.get('rows')
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise PackValidationError(
                f'seed for {entry["table"]!r} needs a rows list of mappings')
    return operations


def _apply_seed_ops(engine, schema: dict, operations: list[dict]) -> dict:
    from sqlalchemy import select, text
    from hms.services import qf_schema

    inserted = 0
    skipped = 0
    metadata = qf_schema.build_metadata(schema)
    for entry in operations:
        if 'seeder' in entry:
            from hms.services.qf_seeders import run_seeder
            run_seeder(str(entry['seeder']))
            continue
        table_name = str(entry['table'])
        if table_name not in metadata.tables:
            raise PackInstallError(
                f'seed references unknown table {table_name!r}')
        table = metadata.tables[table_name]
        columns = set(table.c.keys())
        rows = entry.get('rows') or []
        key = entry.get('key') or entry.get('key_fields')
        if isinstance(key, str):
            key = [key]
        if key is not None and not isinstance(key, list):
            raise PackInstallError(
                f'seed key for {table_name!r} must be a list of column names')
        with engine.begin() as connection:
            for row in rows:
                values = {str(k): v for k, v in row.items() if str(k) in columns}
                if not values:
                    raise PackInstallError(
                        f'seed row for {table_name!r} has no known columns')
                lookup = key
                if lookup is None:
                    lookup = ['id'] if 'id' in values else list(values)
                for column in lookup:
                    if column not in values:
                        raise PackInstallError(
                            f'seed row for {table_name!r} is missing key '
                            f'column {column!r}')
                query = select(table.c[lookup[0]]).where(*[
                    table.c[column] == values[column] for column in lookup
                ]).limit(1)
                exists = connection.execute(query).first()
                if exists:
                    skipped += 1
                    continue
                connection.execute(table.insert().values(**values))
                inserted += 1
    return {'inserted': inserted, 'skipped': skipped}


def _pack_migration_entries(manifest: dict, old_mapping: list[dict] | None = None):
    """Build a deterministic per-pack migration plan (with namespaced ids)."""
    root = Path(manifest['root'])
    pack = manifest['name']
    old_mapping = old_mapping or []
    old_by_source = {item.get('source'): item
                     for item in old_mapping if isinstance(item, dict)}
    entries = []
    for rel in manifest.get('migrations', []):
        path = _safe_join(root, rel)
        raw_bytes = path.read_bytes()
        digest = 'sha256:' + hashlib.sha256(raw_bytes).hexdigest()
        data = _read_yaml_mapping(path, rel)
        original_id = str(data.get('id') or path.stem)
        if rel in old_by_source:
            previous = old_by_source[rel]
            if previous.get('sha256') and previous['sha256'] != digest:
                raise PackConflictError(
                    f'pack {pack}: migration {rel!r} was modified after it was '
                    'installed; add a new migration instead of editing applied '
                    'migrations')
            entries.append({
                'source': rel,
                'id': previous['id'],
                'sha256': digest,
                'data': data,
            })
        else:
            entries.append({
                'source': rel,
                'id': None,
                'sha256': digest,
                'original_id': original_id,
                'data': data,
            })
    # Keep old migration sources: removing an applied migration is destructive.
    new_sources = {entry['source'] for entry in entries}
    for source, previous in old_by_source.items():
        if source not in new_sources:
            raise PackConflictError(
                f'pack {pack}: migration {source!r} was removed from the pack; '
                'applied migration history must remain contiguous')
    used_numbers = set()
    for entry in entries:
        if entry['id']:
            match = MIGRATION_ID_RE.match(entry['id'])
            if match:
                used_numbers.add(int(match.group('number')))
    next_number = 1
    pack_slug = re.sub(r'[^a-z0-9]+', '-', pack.lower()).strip('-')
    for entry in entries:
        if entry['id'] is None:
            while next_number in used_numbers:
                next_number += 1
            used_numbers.add(next_number)
            slug_source = entry.get('original_id') or Path(entry['source']).stem
            slug = re.sub(r'^\d+[-_]', '', slug_source)
            slug = re.sub(r'[^a-z0-9]+', '-', slug.lower()).strip('-')
            slug = slug[:28] or 'init'
            entry['id'] = f'{next_number:04d}-{pack_slug}-{slug}'
            next_number += 1
    entries.sort(key=lambda item: item['id'])
    # Re-number deterministically when old mapping exists but ids are contiguous.
    return entries


def _apply_pack_migrations(engine, schema: dict, manifest: dict,
                           entries: list[dict]) -> dict:
    from hms.services import qf_migrations
    temp_dir = _new_tempdir('qf-pack-migrations-')
    try:
        for entry in entries:
            data = copy.deepcopy(entry['data'])
            data['id'] = entry['id']
            path = temp_dir / f"{entry['id']}.yaml"
            path.write_text(_dump_yaml(data), encoding='utf-8')
        if not entries:
            return {'applied': [], 'failed': [], 'skipped': [], 'ok': True}
        result = qf_migrations.apply(engine, allow_destructive=False,
                                     schema=schema, directory=temp_dir)
        if result.get('failed'):
            failed = result['failed']
            raise PackInstallError(
                f'pack {manifest["name"]} migration(s) failed: {failed}')
        if result.get('skipped'):
            skipped = result['skipped']
            raise PackInstallError(
                f'pack {manifest["name"]} has destructive migration(s) that '
                f'require explicit rebuild approval: {skipped}')
        return result
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _read_db_schema(manifest_path: Path):
    from hms.services import qf_schema
    return qf_schema.load_schema(manifest_path)


def _schema_table_names(schema: dict) -> set[str]:
    return set(schema.keys())


def _ensure_baseline_migration(paths: dict[str, Path], schema: dict,
                               tx: _Transaction) -> None:
    migrations_dir = paths['migrations']
    if migrations_dir.is_dir() and any(migrations_dir.glob('*.yaml')):
        return
    operations = [{'type': 'create_table', 'table': name}
                  for name in sorted(schema)]
    if not operations:
        return
    tx.write_yaml(migrations_dir / '0001-baseline.yaml', {
        'id': '0001-baseline',
        'description': 'Initial project schema',
        'operations': operations,
    })


def _default_permission_entries(table: str) -> tuple[dict, str]:
    return ({
        'read': ['Admin'],
        'create': ['Admin'],
        'update': ['Admin'],
        'delete': ['Admin'],
    }, "actor.has('manage_system')")


# ---------------------------------------------------------------------------
# Materialisation
# ---------------------------------------------------------------------------

def _materialize_pack(root: Path, manifest: dict, pack_dir: Path,
                      tx: _Transaction, entry: dict, *,
                      existing_entry: dict | None = None,
                      mode: str = 'install',
                      extra_pack_files: set[str] | None = None) -> dict:
    """Write a pack's assets into the project through *tx*.

    Returns metadata used to complete the lock entry. Does not write the
    lockfile or touch the database.
    """
    paths = project_paths(root)
    prior = existing_entry or {}
    owned_tables = set(prior.get('owned_tables') or [])
    owned_relations = set(prior.get('owned_relations') or [])
    prior_files = list(prior.get('files') or [])
    overrides = {
        item['path']: item['backup']
        for item in prior.get('overridden_files') or []
        if isinstance(item, dict) and item.get('path') and item.get('backup')
    }
    other_lock = read_lockfile(root)
    other_pack_files = set()
    for other_name, other_entry in (other_lock.get('packs') or {}).items():
        if other_name == manifest['name'] or not isinstance(other_entry, dict):
            continue
        other_pack_files.update(other_entry.get('files') or [])
    if extra_pack_files:
        other_pack_files.update(extra_pack_files)

    # --- tables / relations -------------------------------------------------
    all_tables, all_relations = {}, {}
    for rel in sorted(paths['tables'].glob('*.yaml')) if paths['tables'].is_dir() else []:
        if rel.name == f'{manifest["name"]}.yaml':
            continue
        data = _read_yaml_mapping(rel, str(rel))
        all_tables.update(data.get('tables') or {})
    for rel in sorted(paths['relations'].glob('*.yaml')) if paths['relations'].is_dir() else []:
        if rel.name == f'{manifest["name"]}.yaml':
            continue
        data = _read_yaml_mapping(rel, str(rel))
        all_relations.update(data.get('relations') or {})

    pack_tables = _parse_tables(manifest)
    pack_relations = _parse_relations(manifest)
    new_tables = {}
    for name, spec in sorted(pack_tables.items()):
        if name in all_tables:
            if not _schema_equal(all_tables[name], spec):
                raise PackConflictError(
                    f'pack {manifest["name"]}: table {name!r} is already '
                    'defined in the project with a different schema')
            continue
        new_tables[name] = spec
        owned_tables.add(name)
    new_relations = {}
    for name, spec in sorted(pack_relations.items()):
        if name in all_relations:
            if not _schema_equal(all_relations[name], spec):
                raise PackConflictError(
                    f'pack {manifest["name"]}: relation {name!r} is already '
                    'defined in the project with a different definition')
            continue
        new_relations[name] = spec
        owned_relations.add(name)

    table_rel = f'qf/db/tables/{manifest["name"]}.yaml'
    relation_rel = f'qf/db/relations/{manifest["name"]}.yaml'
    if new_tables:
        tx.write_yaml(paths['tables'] / f'{manifest["name"]}.yaml', {
            'version': 1,
            'description': f'{manifest["name"]} pack tables',
            'tables': new_tables,
        })
    else:
        target = paths['tables'] / f'{manifest["name"]}.yaml'
        if target.is_file():
            tx.delete(target)
    if new_relations:
        tx.write_yaml(paths['relations'] / f'{manifest["name"]}.yaml', {
            'version': 1,
            'relations': new_relations,
        })
    else:
        target = paths['relations'] / f'{manifest["name"]}.yaml'
        if target.is_file():
            tx.delete(target)

    manifest_data = _read_yaml_mapping(paths['manifest'], str(paths['manifest']))
    packs = manifest_data.setdefault('packs', {})
    if not isinstance(packs, dict):
        raise PackValidationError(f'{paths["manifest"]}: packs must be a mapping')
    if new_tables or new_relations:
        packs[manifest['name']] = {
            'tables': [f'{manifest["name"]}.yaml'] if new_tables else [],
            'relations': [f'{manifest["name"]}.yaml'] if new_relations else [],
        }
    else:
        packs.pop(manifest['name'], None)
    if not packs:
        packs['app'] = {'tables': [], 'relations': []}
    tx.write_yaml(paths['manifest'], manifest_data)

    # --- permissions --------------------------------------------------------
    crud_added = list(prior.get('permissions', {}).get('crud') or [])
    rules_added = list(prior.get('permissions', {}).get('rules') or [])
    fields_added = list(prior.get('permissions', {}).get('fields') or [])
    pack_crud, pack_rules, pack_fields = _parse_permissions(manifest)
    crud_path = paths['permissions'] / 'crud.yaml'
    rules_path = paths['permissions'] / 'rules.yaml'
    crud_doc = _read_yaml_mapping(crud_path, str(crud_path)) if crud_path.is_file() else {
        'version': 1, 'tables': {}}
    rules_doc = _read_yaml_mapping(rules_path, str(rules_path)) if rules_path.is_file() else {
        'version': 1, 'rules': {}, 'fields': {}}
    crud_tables = crud_doc.setdefault('tables', {})
    rule_tables = rules_doc.setdefault('rules', {})
    field_rules = rules_doc.setdefault('fields', {})
    changed_crud = changed_rules = False
    for table, spec in sorted(pack_crud.items()):
        if table not in crud_tables:
            crud_tables[table] = spec
            changed_crud = True
            if table not in crud_added:
                crud_added.append(table)
    for table, expr in sorted(pack_rules.items()):
        if table not in rule_tables:
            rule_tables[table] = expr
            changed_rules = True
            if table not in rules_added:
                rules_added.append(table)
    for key, spec in sorted(pack_fields.items()):
        if key not in field_rules:
            field_rules[key] = spec
            changed_rules = True
            if key not in fields_added:
                fields_added.append(key)
    # Ensure newly owned tables have safe default permissions.
    for table in sorted(owned_tables):
        if table not in crud_tables:
            default_crud, _ = _default_permission_entries(table)
            crud_tables[table] = default_crud
            changed_crud = True
            if table not in crud_added:
                crud_added.append(table)
        if table not in rule_tables:
            _, default_rule = _default_permission_entries(table)
            rule_tables[table] = default_rule
            changed_rules = True
            if table not in rules_added:
                rules_added.append(table)
    if changed_crud:
        crud_doc['tables'] = dict(sorted(crud_tables.items()))
        tx.write_yaml(crud_path, crud_doc)
    if changed_rules:
        rules_doc['rules'] = dict(sorted(rule_tables.items()))
        rules_doc['fields'] = dict(sorted(field_rules.items()))
        tx.write_yaml(rules_path, rules_doc)

    # --- pages / runtime fragments / services -------------------------------
    pages, fragments = _parse_pages(manifest)
    old_runtime_files = {
        rel for rel in prior_files
        if rel.startswith('pages/') or rel.startswith('qf/services/')
    }
    existing_pages = {}
    if paths['pages'].is_dir():
        for path in sorted(paths['pages'].glob('*.yaml')):
            rel = path.relative_to(root).as_posix()
            if rel in old_runtime_files:
                continue
            if path.name.startswith('_'):
                continue
            data = _read_yaml_mapping(path, str(path))
            key = data.get('key')
            if key:
                existing_pages[key] = rel
    files = [
        rel for rel in prior_files
        if rel not in old_runtime_files
        and rel not in (table_rel, relation_rel)
    ]
    if new_tables:
        files.append(table_rel)
    if new_relations:
        files.append(relation_rel)

    pack_prefix = manifest['name']
    written_runtime: set[str] = set()
    page_keys: list[str] = []
    queries: set[str] = set()
    commands: set[str] = set()
    services: set[str] = set()

    def page_target_name(filename: str, fragment: bool) -> str:
        safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', filename)
        if safe.startswith('_'):
            stem = safe[1:]
            return f'_{pack_prefix}__{stem}'
        return safe

    written_sources: dict[str, str] = {}

    def write_runtime_file(rel_source: str, payload: bytes, *,
                           force_prefix: bool = False,
                           global_fragment: bool = False) -> str:
        filename = Path(rel_source).name
        fragment = filename.startswith('_') or global_fragment
        if global_fragment:
            stem = re.sub(r'[^A-Za-z0-9_.-]+', '_', filename).lstrip('_')
            target_name = f'_{pack_prefix}__{stem}'
        elif fragment:
            target_name = page_target_name(filename, True)
        else:
            target_name = page_target_name(filename, False)
            full = paths['pages'] / target_name
            if full.exists() and full.relative_to(root).as_posix() not in old_runtime_files:
                target_name = f'{pack_prefix}__{target_name}'
        target = paths['pages'] / target_name
        rel = target.relative_to(root).as_posix()
        if rel in written_runtime:
            return rel
        # Conflict check for non-page fragments from another pack.
        if target.exists() and rel not in old_runtime_files and fragment:
            existing = target.read_bytes()
            if existing == payload:
                return rel
            raise PackConflictError(
                f'pack {manifest["name"]}: page fragment {rel} already exists')
        if not fragment and payload:
            data = yaml.load(payload, Loader=_LoaderForBytes())
            key = data.get('key') if isinstance(data, dict) else None
            existing_rel = existing_pages.get(key)
            if existing_rel and existing_rel not in old_runtime_files:
                if existing_rel in other_pack_files:
                    raise PackConflictError(
                        f'pack {manifest["name"]}: page key {key!r} is '
                        f'already defined by another pack in {existing_rel}')
                target = root / existing_rel
                rel = existing_rel
                existing_bytes = target.read_bytes() if target.is_file() else b''
                if existing_bytes != payload and rel not in overrides:
                    backup_rel = f'qf/.pack_backups/{pack_prefix}/{rel}'
                    tx.write_bytes(root / backup_rel, existing_bytes)
                    overrides[rel] = backup_rel
        tx.write_bytes(target, payload)
        written_runtime.add(rel)
        written_sources[rel_source] = rel
        files.append(rel)
        return rel

    for rel, payload, data in pages:
        target_rel = write_runtime_file(rel, payload)
        page_keys.append(str(data.get('key')))
        for kind, bucket in (('queries', queries), ('commands', commands)):
            if isinstance(data.get(kind), dict):
                bucket.update(str(name) for name in data[kind])
    for rel, payload, data in fragments:
        write_runtime_file(rel, payload)
        for kind, bucket in (('queries', queries), ('commands', commands)):
            if isinstance(data.get(kind), dict):
                bucket.update(str(name) for name in data[kind])
    for rel, data in _parse_runtime_fragments(manifest):
        if rel == '__inline_runtime__.yaml__':
            payload = _dump_yaml(data).encode('utf-8')
            write_runtime_file('_inline.yaml', payload, force_prefix=True,
                               global_fragment=True)
        elif rel not in written_sources:
            source_path = _safe_join(Path(manifest['root']), rel)
            write_runtime_file(rel, source_path.read_bytes(),
                               global_fragment=True)
        for kind, bucket in (('queries', queries), ('commands', commands)):
            if isinstance(data.get(kind), dict):
                bucket.update(str(name) for name in data[kind])

    # Services
    existing_services = {}
    if paths['services'].is_dir():
        for path in sorted(paths['services'].glob('*.yaml')):
            rel = path.relative_to(root).as_posix()
            if rel in old_runtime_files:
                continue
            data = _read_yaml_mapping(path, str(path))
            for name in (data.get('services') or {}):
                existing_services[str(name)] = rel
    for rel, payload, entries in _parse_services(manifest):
        for name in entries:
            if str(name) in existing_services:
                raise PackConflictError(
                    f'pack {manifest["name"]}: service {name!r} already '
                    f'defined in {existing_services[str(name)]}')
            services.add(str(name))
        target = paths['services'] / f'{manifest["name"]}__{Path(rel).name}'
        tx.write_bytes(target, payload)
        target_rel = target.relative_to(root).as_posix()
        written_runtime.add(target_rel)
        files.append(target_rel)
    if manifest.get('inline_services'):
        doc = {'version': 1, 'services': manifest['inline_services']}
        for name in manifest['inline_services']:
            if str(name) in existing_services:
                raise PackConflictError(
                    f'pack {manifest["name"]}: service {name!r} already '
                    f'defined in {existing_services[str(name)]}')
            services.add(str(name))
        target = paths['services'] / f'{manifest["name"]}.yaml'
        tx.write_yaml(target, doc)
        target_rel = target.relative_to(root).as_posix()
        written_runtime.add(target_rel)
        files.append(target_rel)

    # Delete runtime files from the old pack version that are no longer used.
    for old_rel in sorted(old_runtime_files):
        if old_rel not in written_runtime:
            old_path = root / old_rel
            if old_path.is_file():
                tx.delete(old_path)

    # --- navigation ---------------------------------------------------------
    nav_added = {'groups': [], 'items': []}
    nav_path = paths['navigation']
    if manifest.get('navigation'):
        pack_nav_doc = _read_yaml_mapping(
            _safe_join(Path(manifest['root']), manifest['navigation']),
            manifest['navigation'])
        incoming = (pack_nav_doc.get('navigation') or pack_nav_doc).get('groups') or []
        project_nav = _read_yaml_mapping(nav_path, str(nav_path)) if nav_path.is_file() else {
            'navigation': {'groups': []}}
        navigation = project_nav.setdefault('navigation', {'groups': []})
        groups = navigation.setdefault('groups', [])
        # First remove any previous pack additions.
        previous_nav = prior.get('navigation_added') or {}
        for item_ref in previous_nav.get('items') or []:
            for group in groups:
                if group.get('label') != item_ref.get('group'):
                    continue
                group['items'] = [
                    item for item in (group.get('items') or [])
                    if not _nav_item_matches(item, item_ref)
                ]
        for group_label in previous_nav.get('groups') or []:
            groups[:] = [group for group in groups
                         if group.get('label') != group_label]
        for incoming_group in incoming:
            if not isinstance(incoming_group, dict):
                continue
            label = incoming_group.get('label')
            existing = next((group for group in groups
                             if group.get('label') == label), None)
            if existing is None:
                groups.append(copy.deepcopy(incoming_group))
                nav_added['groups'].append(label)
                for item in incoming_group.get('items') or []:
                    nav_added['items'].append(_nav_item_ref(label, item))
            else:
                existing_items = existing.setdefault('items', [])
                for item in incoming_group.get('items') or []:
                    if item in existing_items:
                        continue
                    existing_items.append(copy.deepcopy(item))
                    nav_added['items'].append(_nav_item_ref(label, item))
        tx.write_yaml(nav_path, project_nav)

    # --- connectors / assets ------------------------------------------------
    connector_files: list[str] = []
    connector_dir_rel = prior.get('connector_dir')
    if manifest.get('connectors'):
        base = _safe_join(root, 'packs', manifest['name'])
        tx.track_tree(base)
        if base.exists() and not connector_dir_rel:
            raise PackConflictError(
                f'pack {manifest["name"]}: project path {base} already exists')
        if base.exists():
            shutil.rmtree(base)
        base.mkdir(parents=True, exist_ok=True)
        init_root = paths['root'] / 'packs' / '__init__.py'
        if not init_root.is_file():
            tx.write_text(init_root, '"""Project-local QF packs."""\n')
        source_root = Path(manifest['root'])
        source_init = source_root / '__init__.py'
        if source_init.is_file():
            tx.write_bytes(base / '__init__.py', source_init.read_bytes())
        else:
            tx.write_text(base / '__init__.py',
                          f'"""Installed QF pack {manifest["name"]}."""\n')
        for rel in manifest['connectors']:
            src = _safe_join(source_root, rel)
            dest = _safe_join(base, rel)
            if src.is_dir():
                for path in sorted(src.rglob('*')):
                    if not path.is_file() or '__pycache__' in path.parts:
                        continue
                    rel_sub = path.relative_to(src)
                    target = dest / rel_sub
                    tx.write_bytes(target, path.read_bytes())
                    connector_files.append(target.relative_to(root).as_posix())
            elif src.is_file():
                tx.write_bytes(dest, src.read_bytes())
                connector_files.append(dest.relative_to(root).as_posix())
        connector_dir_rel = f'packs/{manifest["name"]}'
    elif connector_dir_rel:
        tx.delete(root / connector_dir_rel, tree=True)
        connector_dir_rel = None

    assets_dir_rel = prior.get('assets_dir')
    if manifest.get('assets'):
        base = _safe_join(root, 'assets', manifest['name'])
        tx.track_tree(base)
        if base.exists():
            shutil.rmtree(base)
        base.mkdir(parents=True, exist_ok=True)
        source_root = Path(manifest['root'])
        for rel in manifest['assets']:
            src = _safe_join(source_root, rel)
            dest = _safe_join(base, rel)
            if src.is_dir():
                shutil.copytree(src, dest, dirs_exist_ok=True, symlinks=False)
            elif src.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(src.read_bytes())
        assets_dir_rel = f'assets/{manifest["name"]}'
    elif assets_dir_rel:
        tx.delete(root / assets_dir_rel, tree=True)
        assets_dir_rel = None

    # --- migrations ---------------------------------------------------------
    migration_entries = _pack_migration_entries(
        manifest, prior.get('migrations') if isinstance(prior.get('migrations'), list) else None)
    migrations_lock = [
        {'source': item['source'], 'id': item['id'], 'sha256': item['sha256']}
        for item in migration_entries
    ]

    # --- seeds --------------------------------------------------------------
    seed_ops = _collect_seed_ops(manifest)
    seed_sources = sorted(manifest.get('seeds', []))
    if manifest.get('inline_seeds'):
        seed_sources.extend(f'inline:{index}' for index in
                            range(len(manifest['inline_seeds'])))

    entry.update({
        'name': manifest['name'],
        'version': manifest['version'],
        'qf': manifest['qf'],
        'description': manifest.get('description', ''),
        'dependencies': manifest['dependencies'],
        'checksum': pack_checksum(pack_dir),
        'enabled': True if mode == 'enable' else bool(prior.get('enabled', True)),
        'files': sorted(dict.fromkeys(files)),
        'owned_tables': sorted(owned_tables),
        'owned_relations': sorted(owned_relations),
        'tables': sorted(_manifest_table_names(manifest)),
        'relations': sorted(_manifest_relation_names(manifest)),
        'pages': sorted(set(page_keys)),
        'queries': sorted(queries),
        'commands': sorted(commands),
        'services': sorted(services),
        'permissions': {
            'crud': sorted(set(crud_added)),
            'rules': sorted(set(rules_added)),
            'fields': sorted(set(fields_added)),
        },
        'navigation_added': {
            'groups': sorted(set(nav_added['groups']), key=str),
            'items': sorted(
                [{'group': item['group'], 'label': item['label'],
                  'page': item.get('page'), 'tab': item.get('tab')}
                 for item in nav_added['items']],
                key=lambda item: tuple(str(item.get(key) or '')
                                       for key in ('group', 'label', 'page', 'tab'))),
        },
        'migrations': migrations_lock,
        'seeds': seed_sources,
        'connector_dir': connector_dir_rel,
        'assets_dir': assets_dir_rel,
        'overridden_files': [
            {'path': path, 'backup': backup}
            for path, backup in sorted(overrides.items())
        ],
        'uninstall': manifest.get('uninstall') or {'data': 'refuse'},
    })
    return {'migration_entries': migration_entries, 'seed_ops': seed_ops,
            'connector_files': connector_files}


def _LoaderForBytes():
    return _UniqueLoader


def _canonical(value: Any) -> str:
    return _dump_yaml(value, sort_keys=True)


def _strip_empty(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            item = _strip_empty(item)
            if item is None or item == [] or item == {}:
                continue
            cleaned[key] = item
        return cleaned
    if isinstance(value, list):
        return [_strip_empty(item) for item in value]
    return value


def _schema_equal(left: Any, right: Any) -> bool:
    return _canonical(_strip_empty(left)) == _canonical(_strip_empty(right))


def _nav_item_ref(group: str, item: dict) -> dict:
    return {
        'group': group,
        'label': item.get('label'),
        'page': item.get('page'),
        'tab': item.get('tab'),
    }


def _nav_item_matches(item: dict, ref: dict) -> bool:
    return (item.get('label') == ref.get('label')
            and item.get('page') == ref.get('page')
            and item.get('tab') == ref.get('tab'))


# ---------------------------------------------------------------------------
# Database application helper
# ---------------------------------------------------------------------------

def _resolve_engine(root: Path, database: Any = None):
    from sqlalchemy import create_engine

    if database is not None:
        text = str(database)
        url = text if '://' in text else f'sqlite:///{Path(text)}'
    else:
        db_path = root / 'app.db'
        url = f'sqlite:///{db_path}'
    engine = create_engine(url, future=True)
    db_file = None
    if engine.url.get_backend_name() == 'sqlite':
        db_file = engine.url.database
        if db_file and db_file != ':memory:':
            db_file = Path(db_file).resolve()
    return engine, db_file


def _apply_pack_to_database(root: Path, manifest: dict, pack_dir: Path,
                            migration_entries: list[dict], seed_ops: list[dict],
                            database: Any = None) -> dict:
    paths = project_paths(root)
    engine, db_file = _resolve_engine(root, database)
    result = {'database': str(engine.url)}
    try:
        schema = _read_db_schema(paths['manifest'])
        from hms.services import qf_schema
        ensured = qf_schema.auto_migrate(engine, schema,
                                         allow_destructive=False)
        result['schema'] = ensured
        migrations = _apply_pack_migrations(engine, schema, manifest,
                                           migration_entries)
        result['migrations'] = {
            'applied': migrations.get('applied', []),
            'failed': migrations.get('failed', []),
            'skipped': migrations.get('skipped', []),
        }
        seeds = _apply_seed_ops(engine, schema, seed_ops) if seed_ops else {
            'inserted': 0, 'skipped': 0}
        result['seeds'] = seeds
        return result
    finally:
        engine.dispose()


def _track_database(tx: _Transaction, root: Path, database: Any = None) -> None:
    try:
        engine, db_file = _resolve_engine(root, database)
        url = str(engine.url)
        engine.dispose()
    except Exception:
        return
    if db_file is not None:
        for suffix in ('', '-wal', '-shm'):
            tx.track(Path(str(db_file) + suffix))


# ---------------------------------------------------------------------------
# Install / upgrade / uninstall / disable / enable
# ---------------------------------------------------------------------------

def install_pack(root: str | Path, source: Any = None, *,
                 name: str | None = None,
                 version: str | None = None,
                 registry: Any = None,
                 apply: bool = True,
                 database: Any = None,
                 force: bool = False,
                 signing_key: str | bytes | None = None) -> dict:
    """Install a pack (and its dependency closure) into a QF project.

    The operation is transactional: manifest validation, dependency
    resolution, file materialisation, schema/migration/seed application and
    lockfile update either all succeed or all changes are rolled back.
    """
    if source is None and name:
        source = name
    if source is None:
        raise PackInstallError('install_pack requires a pack source or name')
    try:
        root_candidate = Path(str(root))
        if (isinstance(source, (str, Path))
                and (root_candidate / PACK_FILE).is_file()):
            source_candidate = Path(str(source))
            if not source_candidate.exists() or (
                    source_candidate.is_dir()
                    and not (source_candidate / PACK_FILE).is_file()):
                root, source = source, root
    except Exception:
        pass
    paths = project_paths(root)
    base = paths['root']
    temp_root = _new_tempdir('qf-pack-install-')
    tx = None
    scaffold_created: list[Path] = []
    root_existed = base.exists()
    try:
        registries = build_registries(registry, project_root=base)
        source_path = None
        try:
            candidate_path = Path(str(source))
            if candidate_path.exists():
                source_path = candidate_path.resolve()
        except Exception:
            source_path = None
        # If the source is a pack directory, its parent is a useful local registry
        # for sibling dependencies.
        if source_path is not None and source_path.is_dir():
            extra_regs = []
            if discover_pack_paths(source_path):
                extra_regs.append(LocalDirectoryRegistry(source_path))
            siblings = source_path.parent
            if siblings.is_dir() and any(
                    (child / PACK_FILE).is_file()
                    for child in siblings.iterdir() if child.is_dir()):
                extra_regs.append(LocalDirectoryRegistry(siblings))
            if extra_regs:
                registries = CompositeRegistry(extra_regs + registries.registries)
        target = _stage_source(source, registry=registries,
                               version=version, name=name,
                               temp_root=temp_root,
                               signing_key=signing_key)
        pack_name = target['manifest']['name']
        if not paths['manifest'].is_file():
            before = set()
            if base.exists():
                before = {item.resolve() for item in base.rglob('*')}
            ensure_project(base, name=name if source is None else None)
            paths = project_paths(base)
            scaffold_created = [
                item for item in base.rglob('*')
                if item.resolve() not in before
            ]
        lock = read_lockfile(base)
        existing = lock.get('packs', {}).get(pack_name)
        installed_dirs = _installed_pack_dirs(base)
        already_installed = bool(existing or pack_name in installed_dirs)
        if already_installed and not force:
            raise PackConflictError(
                f'pack {pack_name!r} is already installed; use upgrade_pack '
                'or install_pack(force=True) to replace it')
        plan = _resolve_plan(root=base, target=target, registries=registries)
        # Determine packs to materialise: target plus new dependencies.
        to_install = []
        for item_name in plan['order']:
            candidate = plan['selected'][item_name]
            if item_name == pack_name:
                to_install.append((item_name, candidate))
            elif not candidate.get('installed'):
                to_install.append((item_name, candidate))
        # Materialise each new dependency first, then the target.
        tx = _Transaction(base)
        _track_database(tx, base, database)
        staged_dirs: dict[str, Path] = {}
        staged_sources: dict[str, str] = {}
        for item_name, candidate in to_install:
            if candidate.get('target'):
                staged = target['dir']
                staged_sources[item_name] = _normalize_source(source, item_name)
            else:
                staged = temp_root / f'pack-{item_name}'
                _materialize_candidate(candidate, staged,
                                       signing_key=signing_key)
                staged_sources[item_name] = (
                    candidate.get('_source') or candidate.get('origin')
                    or candidate.get('path') or f'registry:{item_name}')
            manifest = load_manifest_file(staged)
            staged_dirs[item_name] = staged
        result_packs = []
        session_files: set[str] = set()
        for item_name, candidate in to_install:
            staged = staged_dirs[item_name]
            manifest = load_manifest_file(staged)
            old_entry = copy.deepcopy(lock.get('packs', {}).get(item_name))
            # Remove old pack directory on replace; track for rollback.
            pack_dir_target = _safe_join(paths['packs'], item_name)
            tx.track_tree(pack_dir_target)
            new_entry = copy.deepcopy(old_entry or {})
            new_entry['source'] = staged_sources.get(
                item_name, f'registry:{item_name}')
            materialized = _materialize_pack(
                base, manifest, staged, tx, new_entry,
                existing_entry=old_entry, mode='upgrade' if old_entry else 'install',
                extra_pack_files=session_files)
            if pack_dir_target.exists():
                shutil.rmtree(pack_dir_target)
            _copy_pack_tree(staged, pack_dir_target)
            session_files.update(new_entry.get('files') or [])
            result = None
            if apply:
                result = _apply_pack_to_database(
                    base, manifest, staged,
                    materialized['migration_entries'], materialized['seed_ops'],
                    database=database)
            lock.setdefault('packs', {})[item_name] = new_entry
            result_packs.append({
                'name': item_name,
                'version': manifest['version'],
                'checksum': new_entry['checksum'],
                'migrations': (result or {}).get('migrations'),
                'seeds': (result or {}).get('seeds'),
            })
        # Ensure project migration registry is valid (baseline when fresh).
        schema = _read_db_schema(paths['manifest'])
        _ensure_baseline_migration(paths, schema, tx)
        tx.write_text(paths['lock'], _dump_lock(lock))
        tx.commit()
        return {
            'ok': True,
            'root': str(base),
            'installed': result_packs,
            'packs': sorted(lock.get('packs', {}).keys()),
            'lockfile': str(paths['lock']),
        }
    except Exception:
        if tx is not None:
            tx.rollback()
        for item in sorted(scaffold_created, key=lambda p: len(p.parts), reverse=True):
            try:
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    item.rmdir()
            except OSError:
                pass
        if not root_existed:
            try:
                base.rmdir()
            except OSError:
                pass
        raise
    finally:
        if tx is not None:
            tx.cleanup()
        shutil.rmtree(temp_root, ignore_errors=True)


def _normalize_source(source: Any, pack_name: str) -> str:
    if isinstance(source, (bytes, bytearray)):
        return 'archive:upload'
    text = str(source)
    try:
        path = Path(text)
        if path.exists():
            if path.is_file():
                return f'archive:{path.name}'
            return f'local:{path.resolve()}'
    except Exception:
        pass
    if text == pack_name or text.startswith(pack_name + '@'):
        return f'registry:{text}'
    return text


def upgrade_pack(root: str | Path, name: str, *,
                 version: str | None = None,
                 source: Any = None,
                 registry: Any = None,
                 apply: bool = True,
                 database: Any = None,
                 force: bool = False,
                 signing_key: str | bytes | None = None) -> dict:
    """Upgrade (or explicitly replace) an installed pack atomically."""
    try:
        if (isinstance(name, (str, Path)) and Path(str(name)).is_dir()
                and isinstance(root, (str, Path))
                and PACK_NAME_RE.fullmatch(str(root).strip())):
            root, name = name, str(root)
        candidate_source = Path(str(name))
        if (candidate_source.is_dir()
                and (candidate_source / PACK_FILE).is_file()
                and source is None):
            name = load_manifest_file(candidate_source)['name']
            source = candidate_source
    except Exception:
        pass
    name = validate_pack_name(name)
    base = Path(root).resolve()
    paths = project_paths(base)
    if not paths['manifest'].is_file():
        raise PackInstallError(f'{base}: not a QF project (missing qf/db/manifest.yaml)')
    lock = read_lockfile(base)
    existing_entry = (lock.get('packs') or {}).get(name)
    installed_dir = _safe_join(paths['packs'], name)
    if existing_entry is None and not (installed_dir / PACK_FILE).is_file():
        raise PackInstallError(f'pack {name!r} is not installed in {base}')
    if existing_entry and not existing_entry.get('enabled', True):
        raise PackInstallError(
            f'pack {name!r} is disabled; enable it before upgrading')
    old_version = (existing_entry or {}).get('version')
    if old_version is None and (installed_dir / PACK_FILE).is_file():
        old_version = load_manifest_file(installed_dir)['version']
    registries = build_registries(registry, project_root=base)
    temp_root = _new_tempdir('qf-pack-upgrade-')
    tx = None
    try:
        if source is None:
            candidate = registries.resolve(name, validate_constraint(version or '*'))
            if candidate is None:
                raise PackDependencyError(
                    f'no upgrade for pack {name!r} matching '
                    f'{version or "*"} found in registry')
            staged_source: Any = candidate
        else:
            try:
                candidate_path = Path(str(source))
            except Exception:
                candidate_path = None
            staged_source = source
            if candidate_path is not None and candidate_path.is_dir():
                extra_regs = []
                if discover_pack_paths(candidate_path):
                    extra_regs.append(LocalDirectoryRegistry(candidate_path))
                parent = candidate_path.parent
                if any((child / PACK_FILE).is_file()
                       for child in parent.iterdir() if child.is_dir()):
                    extra_regs.append(LocalDirectoryRegistry(parent))
                if extra_regs:
                    registries = CompositeRegistry(extra_regs + registries.registries)
        if (isinstance(staged_source, dict)
                and ('_source_path' in staged_source
                     or '_source_url' in staged_source)
                and 'manifest' not in staged_source):
            target_dir = _materialize_candidate(
                staged_source, temp_root / 'source', signing_key=signing_key)
            manifest = load_manifest_file(target_dir)
            target = {'manifest': manifest, 'dir': target_dir,
                      'origin': staged_source.get('_source', 'registry')}
        elif isinstance(staged_source, dict) and 'manifest' in staged_source:
            target = staged_source
        else:
            target = _stage_source(staged_source, registry=registries,
                                   version=version, name=name,
                                   temp_root=temp_root,
                                   signing_key=signing_key)
        if target['manifest']['name'] != name:
            raise PackValidationError(
                f'upgrade source is pack {target["manifest"]["name"]!r}, expected {name!r}')
        new_version = target['manifest']['version']
        if old_version and compare_versions(new_version, old_version) < 0 and not force:
            raise PackDependencyError(
                f'cannot downgrade pack {name} from {old_version} to '
                f'{new_version} without force=True')
        if old_version and compare_versions(new_version, old_version) == 0 and not force:
            if existing_entry and existing_entry.get('checksum') == pack_checksum(target['dir']):
                return {'ok': True, 'name': name, 'version': new_version,
                        'changed': False, 'message': 'already at this version'}
            raise PackConflictError(
                f'pack {name} {new_version} is already installed; pass '
                'force=True to reinstall the same version')
        plan = _resolve_plan(root=base, target=target, registries=registries)
        # Dependencies first (new deps only), then target upgrade.
        to_process = []
        for item_name in plan['order']:
            candidate = plan['selected'][item_name]
            if item_name == name:
                to_process.append((item_name, candidate))
            elif not candidate.get('installed'):
                to_process.append((item_name, candidate))
        tx = _Transaction(base)
        _track_database(tx, base, database)
        staged_dirs: dict[str, Path] = {}
        for item_name, candidate in to_process:
            if item_name == name:
                staged_dirs[item_name] = target['dir']
            elif candidate.get('target'):
                staged_dirs[item_name] = candidate['path']
            else:
                dest = temp_root / f'pack-{item_name}'
                _materialize_candidate(candidate, dest,
                                       signing_key=signing_key)
                staged_dirs[item_name] = dest
        installed_result = []
        session_files = set()
        for item_name, candidate in to_process:
            staged = staged_dirs[item_name]
            manifest = load_manifest_file(staged)
            old_entry = copy.deepcopy(lock.get('packs', {}).get(item_name))
            pack_dir_target = _safe_join(paths['packs'], item_name)
            tx.track_tree(pack_dir_target)
            new_entry = copy.deepcopy(old_entry or {})
            materialized = _materialize_pack(
                base, manifest, staged, tx, new_entry,
                existing_entry=old_entry, mode='upgrade' if old_entry else 'install',
                extra_pack_files=session_files)
            if pack_dir_target.exists():
                shutil.rmtree(pack_dir_target)
            _copy_pack_tree(staged, pack_dir_target)
            session_files.update(new_entry.get('files') or [])
            result = None
            if apply:
                result = _apply_pack_to_database(
                    base, manifest, staged,
                    materialized['migration_entries'], materialized['seed_ops'],
                    database=database)
            new_entry['source'] = _normalize_source(
                source if item_name == name and source is not None
                else (candidate.get('_source') or candidate.get('origin')
                      or candidate.get('path') or f'registry:{item_name}'),
                item_name)
            lock.setdefault('packs', {})[item_name] = new_entry
            installed_result.append({
                'name': item_name,
                'from_version': (old_entry or {}).get('version'),
                'version': manifest['version'],
                'checksum': new_entry['checksum'],
                'migrations': (result or {}).get('migrations'),
                'seeds': (result or {}).get('seeds'),
            })
        schema = _read_db_schema(paths['manifest'])
        _ensure_baseline_migration(paths, schema, tx)
        tx.write_text(paths['lock'], _dump_lock(lock))
        tx.commit()
        return {
            'ok': True,
            'name': name,
            'from_version': old_version,
            'to_version': new_version,
            'changed': True,
            'packs': installed_result,
            'lockfile': str(paths['lock']),
        }
    except Exception:
        if tx is not None:
            tx.rollback()
        raise
    finally:
        if tx is not None:
            tx.cleanup()
        shutil.rmtree(temp_root, ignore_errors=True)


def _dependents_of(lock: dict, name: str) -> list[dict]:
    dependents = []
    for other_name, entry in sorted((lock.get('packs') or {}).items()):
        if other_name == name or not isinstance(entry, dict):
            continue
        deps = entry.get('dependencies') or {}
        if name in deps:
            dependents.append({
                'name': other_name,
                'version': entry.get('version'),
                'constraint': deps[name],
                'enabled': bool(entry.get('enabled', True)),
            })
    return dependents


def _walk_yaml_strings(value: Any, path: tuple = ()):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk_yaml_strings(key, path + ('key',))
            yield from _walk_yaml_strings(item, path + (str(key),))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_yaml_strings(item, path + (str(index),))
    elif isinstance(value, str):
        yield path, value


def _camel_table(table: str) -> str:
    return ''.join(part.capitalize() for part in table.split('_'))


def _pack_reference_names(manifest: dict | None, entry: dict) -> dict[str, set[str]]:
    names = {
        'pages': set(entry.get('pages') or []),
        'tables': set(entry.get('owned_tables') or entry.get('tables') or []),
        'queries': set(entry.get('queries') or []),
        'commands': set(entry.get('commands') or []),
        'services': set(entry.get('services') or []),
    }
    if manifest:
        names['pages'] |= _manifest_page_keys(manifest)
        names['queries'] |= _manifest_runtime_names(manifest, 'queries')
        names['commands'] |= _manifest_runtime_names(manifest, 'commands')
        names['services'] |= _manifest_service_names(manifest)
    return names


def _find_external_references(root: Path, name: str, entry: dict,
                              manifest: dict | None) -> list[dict]:
    paths = project_paths(root)
    references = _pack_reference_names(manifest, entry)
    owned_files = {
        rel for rel in entry.get('files') or []
        if rel.startswith('pages/') or rel.startswith('qf/services/')
    }
    scanner_files: list[Path] = []
    for folder, pattern in ((paths['pages'], '*.yaml'),
                            (paths['services'], '*.yaml')):
        if folder.is_dir():
            scanner_files.extend(sorted(folder.glob(pattern)))
    if paths['navigation'].is_file():
        scanner_files.append(paths['navigation'])
    findings: list[dict] = []
    # Also detect FK/relation references from tables owned by other packs.
    remaining_tables = {}
    if paths['tables'].is_dir():
        target_table_file = f'{name}.yaml'
        for table_path in sorted(paths['tables'].glob('*.yaml')):
            if table_path.name == target_table_file or \
                    table_path.relative_to(root).as_posix() in owned_files:
                continue
            data = _read_yaml_mapping(table_path, str(table_path))
            for table_name, spec in (data.get('tables') or {}).items():
                if isinstance(spec, dict):
                    spec = dict(spec)
                    spec['_source'] = table_path.relative_to(root).as_posix()
                remaining_tables[str(table_name)] = spec
    for table_name, spec in remaining_tables.items():
        if not isinstance(spec, dict):
            continue
        for fk in spec.get('foreign_keys') or []:
            target = str(fk.get('target') or '')
            target_table = target.split('.', 1)[0] if '.' in target else ''
            if target_table in references['tables']:
                findings.append({
                    'file': spec.get('_source', 'qf/db/tables'),
                    'reference': target,
                    'kind': 'foreign_key',
                    'message': f'table {table_name} references {target}',
                })
    if paths['relations'].is_dir():
        for relation_path in sorted(paths['relations'].glob('*.yaml')):
            if relation_path.name == f'{name}.yaml':
                continue
            try:
                data = _read_yaml_mapping(relation_path, str(relation_path))
            except PackError:
                continue
            for rel_name, spec in (data.get('relations') or {}).items():
                if not isinstance(spec, dict):
                    continue
                touched = {spec.get('from'), spec.get('to'), spec.get('secondary')}
                if touched & references['tables']:
                    findings.append({
                        'file': relation_path.relative_to(root).as_posix(),
                        'reference': rel_name,
                        'kind': 'relation',
                        'message': f'relation {rel_name} references pack table',
                    })
    owned_nav_items = {
        (item.get('group'), item.get('label'), item.get('page'), item.get('tab'))
        for item in (entry.get('navigation_added') or {}).get('items') or []
    }
    owned_nav_groups = set((entry.get('navigation_added') or {}).get('groups') or [])
    table_key_hints = {
        'model', 'model_name', 'table', 'table_name', 'table_id',
        'source_model', 'target_model', 'source_table', 'target_table',
    }
    for path in scanner_files:
        rel = path.relative_to(root).as_posix()
        if rel in owned_files:
            continue
        try:
            data = _read_yaml_mapping(path, str(path))
        except PackError:
            continue
        matched: list[str] = []
        if rel == 'qf/navigation.yaml':
            groups = ((data.get('navigation') or data).get('groups') or [])
            for group in groups:
                if not isinstance(group, dict):
                    continue
                group_label = group.get('label')
                if group_label in owned_nav_groups:
                    continue
                for item in group.get('items') or []:
                    if not isinstance(item, dict):
                        continue
                    nav_key = (group_label, item.get('label'),
                               item.get('page'), item.get('tab'))
                    if nav_key in owned_nav_items:
                        continue
                    for prompt_key in ('page', 'tab'):
                        value = item.get(prompt_key)
                        if value and (
                                value in references['pages']
                                or value in references['queries']
                                or value in references['commands']):
                            matched.append(str(value))
        else:
            for yaml_path, value in _walk_yaml_strings(data):
                if not value:
                    continue
                key_hint = yaml_path[-1] if yaml_path else ''
                for kind in ('pages', 'queries', 'commands', 'services'):
                    if value in references[kind]:
                        matched.append(value)
                if key_hint in table_key_hints:
                    for table in references['tables']:
                        if value in (table, _camel_table(table)):
                            matched.append(value)
        if matched:
            findings.append({
                'file': rel,
                'reference': sorted(set(matched))[0],
                'references': sorted(set(matched)),
                'kind': 'yaml',
            })
    # Deduplicate findings while keeping deterministic order.
    unique = []
    seen = set()
    for finding in sorted(findings, key=lambda item: (item['file'], item['reference'])):
        key = (finding['file'], finding['reference'])
        if key in seen:
            continue
        seen.add(key)
        unique.append(finding)
    return unique


def _nav_labels_for_page(nav_doc: dict, page_key: str) -> set[str]:
    labels = set()
    groups = ((nav_doc.get('navigation') or nav_doc).get('groups') or [])
    for group in groups:
        for item in (group.get('items') or []):
            if item.get('page') == page_key:
                labels.add(item.get('label'))
    return labels


def _table_row_count(engine, table_name: str) -> int | None:
    from sqlalchemy import inspect, select, func, MetaData, Table

    try:
        inspector = inspect(engine)
        if table_name not in inspector.get_table_names():
            return None
        metadata = MetaData()
        table = Table(table_name, metadata, autoload_with=engine)
        with engine.connect() as connection:
            return int(connection.execute(
                select(func.count()).select_from(table)).scalar() or 0)
    except Exception:
        return None


def _drop_tables(engine, tables: list[str]) -> list[str]:
    from sqlalchemy import inspect
    dropped = []
    try:
        existing = set(inspect(engine).get_table_names())
    except Exception:
        existing = set()
    with engine.begin() as connection:
        try:
            connection.exec_driver_sql('PRAGMA foreign_keys=OFF')
        except Exception:
            pass
        for table in tables:
            if table in existing:
                quoted = '"' + table.replace('"', '""') + '"'
                connection.exec_driver_sql(f'DROP TABLE IF EXISTS {quoted}')
                dropped.append(table)
    return dropped


def _remove_pack_contributions(root: Path, name: str, entry: dict,
                               manifest: dict | None, tx: _Transaction) -> dict:
    paths = project_paths(root)
    removed_files = []
    for rel in entry.get('files') or []:
        path = root / rel
        if path.is_file():
            tx.delete(path)
            removed_files.append(rel)
    # Restore project pages that this pack replaced.
    override_backups = []
    for item in entry.get('overridden_files') or []:
        if not isinstance(item, dict):
            continue
        path = root / str(item.get('path') or '')
        backup = root / str(item.get('backup') or '')
        if str(item.get('path') or '') and backup.is_file():
            tx.write_bytes(path, backup.read_bytes())
            tx.delete(backup)
            override_backups.append(item.get('path'))
    backup_root = paths['qf'] / '.pack_backups' / name
    if backup_root.is_dir() and not any(backup_root.iterdir()):
        try:
            backup_root.rmdir()
        except OSError:
            pass
    # Permissions added by the pack.
    perms = entry.get('permissions') or {}
    if any(perms.get(key) for key in ('crud', 'rules', 'fields')):
        crud_path = paths['permissions'] / 'crud.yaml'
        rules_path = paths['permissions'] / 'rules.yaml'
        if perms.get('crud') and crud_path.is_file():
            doc = _read_yaml_mapping(crud_path, str(crud_path))
            tables = doc.get('tables') or {}
            changed = False
            for table in perms['crud']:
                if table in tables:
                    tables.pop(table, None)
                    changed = True
            if changed:
                doc['tables'] = tables
                tx.write_yaml(crud_path, doc)
        if (perms.get('rules') or perms.get('fields')) and rules_path.is_file():
            doc = _read_yaml_mapping(rules_path, str(rules_path))
            rules = doc.get('rules') or {}
            fields = doc.get('fields') or {}
            changed = False
            for table in perms.get('rules') or []:
                if table in rules:
                    rules.pop(table, None)
                    changed = True
            for key in perms.get('fields') or []:
                if key in fields:
                    fields.pop(key, None)
                    changed = True
            if changed:
                doc['rules'] = rules
                doc['fields'] = fields
                tx.write_yaml(rules_path, doc)
    # Navigation additions.
    nav_added = entry.get('navigation_added') or {}
    if (nav_added.get('groups') or nav_added.get('items')) and paths['navigation'].is_file():
        doc = _read_yaml_mapping(paths['navigation'], str(paths['navigation']))
        navigation = doc.setdefault('navigation', {'groups': []})
        groups = navigation.setdefault('groups', [])
        for ref in nav_added.get('items') or []:
            for group in groups:
                if group.get('label') != ref.get('group'):
                    continue
                group['items'] = [item for item in (group.get('items') or [])
                                  if not _nav_item_matches(item, ref)]
        for label in nav_added.get('groups') or []:
            groups[:] = [group for group in groups if group.get('label') != label]
        tx.write_yaml(paths['navigation'], doc)
    # Manifest pack entry / table and relation files.
    manifest_data = _read_yaml_mapping(paths['manifest'], str(paths['manifest']))
    packs = manifest_data.get('packs') or {}
    if name in packs:
        packs.pop(name, None)
        if not packs:
            packs['app'] = {'tables': [], 'relations': []}
        manifest_data['packs'] = packs
        tx.write_yaml(paths['manifest'], manifest_data)
    for rel in (f'qf/db/tables/{name}.yaml', f'qf/db/relations/{name}.yaml'):
        path = root / rel
        if path.is_file():
            tx.delete(path)
    # Installed pack directory, connectors, assets.
    tx.delete(paths['packs'] / name, tree=True)
    if entry.get('connector_dir'):
        tx.delete(root / entry['connector_dir'], tree=True)
    if entry.get('assets_dir'):
        tx.delete(root / entry['assets_dir'], tree=True)
    return {'files': removed_files}


def uninstall_pack(root: str | Path, name: str, *,
                   keep_data: bool = False,
                   drop_data: bool = False,
                   database: Any = None,
                   force: bool = False) -> dict:
    """Uninstall a pack, refusing if dependents, references or data remain."""
    try:
        if (isinstance(name, (str, Path)) and Path(str(name)).is_dir()
                and isinstance(root, (str, Path))
                and PACK_NAME_RE.fullmatch(str(root).strip())):
            root, name = name, str(root)
    except Exception:
        pass
    name = validate_pack_name(name)
    base = Path(root).resolve()
    paths = project_paths(base)
    lock = read_lockfile(base)
    entry = copy.deepcopy((lock.get('packs') or {}).get(name))
    installed_dirs = _installed_pack_dirs(base)
    pack_path = installed_dirs.get(name)
    if entry is None and pack_path is None:
        raise PackInstallError(f'pack {name!r} is not installed in {base}')
    manifest = None
    if pack_path is not None:
        manifest = load_manifest_file(pack_path)
    if entry is None:
        entry = {
            'name': name,
            'version': (manifest or {}).get('version'),
            'dependencies': (manifest or {}).get('dependencies') or {},
            'tables': sorted(_manifest_table_names(manifest)) if manifest else [],
            'owned_tables': sorted(_manifest_table_names(manifest)) if manifest else [],
            'pages': sorted(_manifest_page_keys(manifest)) if manifest else [],
            'files': [],
            'permissions': {},
            'navigation_added': {},
        }
    # Dependents check runs before any mutation.
    dependents = _dependents_of(lock, name)
    if dependents:
        detail = ', '.join(
            f"{item['name']}@{item['version']} requires {item['constraint']}"
            for item in dependents)
        raise PackDependencyError(
            f'cannot uninstall pack {name!r}: required by {detail}. '
            'Remove or upgrade the dependent pack(s) first.')
    references = _find_external_references(base, name, entry, manifest)
    if references:
        lines = []
        for item in references:
            if item.get('message'):
                lines.append(f"  - {item['message']} ({item['file']})")
            else:
                lines.append(f"  - {item['file']} references {item['reference']}")
        raise PackReferenceError(
            f'cannot uninstall pack {name!r}: project still references it:\n' +
            '\n'.join(lines))
    if keep_data and drop_data:
        raise PackInstallError(
            'keep_data and drop_data are mutually exclusive; choose one')
    policy = ((manifest or {}).get('uninstall')
              or entry.get('uninstall') or {}).get('data', 'refuse')
    keep = bool(keep_data or policy == 'keep')
    drop = bool(drop_data or (policy == 'drop' and not keep_data))
    if 'owned_tables' in entry:
        owned_tables = list(entry.get('owned_tables') or [])
    else:
        owned_tables = _materialized_yaml_names(base, name, 'tables')
    engine, _ = _resolve_engine(base, database)
    has_data = []
    try:
        for table in owned_tables:
            count = _table_row_count(engine, table)
            if count:
                has_data.append((table, count))
        if has_data and not keep and not drop:
            detail = ', '.join(f'{table}={count}' for table, count in has_data)
            raise PackInstallError(
                f'cannot uninstall pack {name!r}: tables contain data '
                f'({detail}). Use keep_data/--keep-data to remove the pack while '
                'keeping database tables and rows, or --drop-data to drop them.')
        tx = _Transaction(base)
        _track_database(tx, base, database)
        try:
            if not keep:
                dropped = _drop_tables(engine, owned_tables)
            else:
                dropped = []
            engine.dispose()
            _remove_pack_contributions(base, name, entry, manifest, tx)
            if pack_path is not None:
                target_pack_path = _safe_pack_dir(paths['packs'], name)
                try:
                    resolved_pack = pack_path.resolve()
                    resolved_base = base.resolve()
                    if (resolved_pack != target_pack_path.resolve()
                            and (resolved_pack == resolved_base
                                 or resolved_base in resolved_pack.parents)):
                        tx.delete(pack_path, tree=True)
                except OSError:
                    pass
            packs = lock.setdefault('packs', {})
            packs.pop(name, None)
            tx.write_text(paths['lock'], _dump_lock(lock))
            tx.commit()
            return {
                'ok': True,
                'name': name,
                'removed': True,
                'kept_data': keep,
                'dropped_tables': dropped,
                'lockfile': str(paths['lock']),
            }
        except Exception:
            tx.rollback()
            raise
        finally:
            tx.cleanup()
    finally:
        engine.dispose()


def disable_pack(root: str | Path, name: str) -> dict:
    """Disable a pack: remove its pages/services/navigation but keep data."""
    name = validate_pack_name(name)
    base = Path(root).resolve()
    paths = project_paths(base)
    lock = read_lockfile(base)
    entry = copy.deepcopy((lock.get('packs') or {}).get(name))
    pack_path = _installed_pack_dirs(base).get(name)
    if entry is None:
        raise PackInstallError(f'pack {name!r} is not installed in {base}')
    if not entry.get('enabled', True):
        raise PackInstallError(f'pack {name!r} is already disabled')
    manifest = load_manifest_file(pack_path) if pack_path else None
    dependents = [item for item in _dependents_of(lock, name)
                  if item.get('enabled', True)]
    if dependents:
        detail = ', '.join(f"{item['name']}@{item['version']}" for item in dependents)
        raise PackDependencyError(
            f'cannot disable pack {name!r}: enabled dependent pack(s): {detail}')
    references = _find_external_references(base, name, entry, manifest)
    if references:
        raise PackReferenceError(
            f'cannot disable pack {name!r}: project still references it: '
            + ', '.join(f"{item['file']} -> {item['reference']}"
                        for item in references))
    tx = _Transaction(base)
    try:
        files = list(entry.get('files') or [])
        for rel in files:
            if rel.startswith('pages/') or rel.startswith('qf/services/'):
                path = base / rel
                if path.is_file():
                    tx.delete(path)
        if entry.get('connector_dir'):
            tx.delete(base / entry['connector_dir'], tree=True)
            entry['connector_dir'] = None
        if entry.get('assets_dir'):
            tx.delete(base / entry['assets_dir'], tree=True)
            entry['assets_dir'] = None
        # Restore any project page this pack replaced while it is disabled.
        for item in entry.get('overridden_files') or []:
            if not isinstance(item, dict):
                continue
            target = base / str(item.get('path') or '')
            backup = base / str(item.get('backup') or '')
            if str(item.get('path') or '') and backup.is_file():
                tx.write_bytes(target, backup.read_bytes())
        nav_added = entry.get('navigation_added') or {}
        if (nav_added.get('groups') or nav_added.get('items')) and paths['navigation'].is_file():
            doc = _read_yaml_mapping(paths['navigation'], str(paths['navigation']))
            navigation = doc.setdefault('navigation', {'groups': []})
            groups = navigation.setdefault('groups', [])
            for ref in nav_added.get('items') or []:
                for group in groups:
                    if group.get('label') != ref.get('group'):
                        continue
                    group['items'] = [item for item in (group.get('items') or [])
                                      if not _nav_item_matches(item, ref)]
            for label in nav_added.get('groups') or []:
                groups[:] = [group for group in groups if group.get('label') != label]
            tx.write_yaml(paths['navigation'], doc)
        entry['enabled'] = False
        lock.setdefault('packs', {})[name] = entry
        tx.write_text(paths['lock'], _dump_lock(lock))
        tx.commit()
        return {'ok': True, 'name': name, 'enabled': False,
                'lockfile': str(paths['lock'])}
    except Exception:
        tx.rollback()
        raise
    finally:
        tx.cleanup()


def enable_pack(root: str | Path, name: str, *, apply: bool = True,
                database: Any = None) -> dict:
    """Re-enable a disabled pack, restoring its runtime assets."""
    name = validate_pack_name(name)
    base = Path(root).resolve()
    paths = project_paths(base)
    lock = read_lockfile(base)
    entry = copy.deepcopy((lock.get('packs') or {}).get(name))
    if entry is None:
        raise PackInstallError(f'pack {name!r} is not installed in {base}')
    if entry.get('enabled', True):
        raise PackInstallError(f'pack {name!r} is already enabled')
    pack_dir = _safe_join(paths['packs'], name)
    if not (pack_dir / PACK_FILE).is_file():
        raise PackInstallError(
            f'pack {name!r}: installed pack directory is missing')
    manifest = load_manifest_file(pack_dir)
    for dep, constraint in manifest.get('dependencies', {}).items():
        dep_entry = (lock.get('packs') or {}).get(dep)
        if dep_entry is None:
            raise PackDependencyError(
                f'pack {name!r} depends on {dep} {constraint}, which is not installed')
        if not dep_entry.get('enabled', True):
            raise PackDependencyError(
                f'pack {name!r} depends on disabled pack {dep!r}; enable {dep} first')
        if not satisfies(dep_entry.get('version', '0.0.0'), constraint):
            raise PackDependencyError(
                f'pack {name!r} depends on {dep} {constraint}, but '
                f'{dep_entry.get("version")} is installed')
    if not qf_compatible(manifest):
        raise PackDependencyError(
            f'pack {name} {manifest["version"]} requires QF {manifest["qf"]}')
    tx = _Transaction(base)
    _track_database(tx, base, database)
    try:
        new_entry = copy.deepcopy(entry)
        new_entry['enabled'] = True
        materialized = _materialize_pack(
            base, manifest, pack_dir, tx, new_entry,
            existing_entry=entry, mode='enable')
        result = None
        if apply:
            _track_database(tx, base, database)
            result = _apply_pack_to_database(
                base, manifest, pack_dir,
                materialized['migration_entries'], materialized['seed_ops'],
                database=database)
        lock.setdefault('packs', {})[name] = new_entry
        tx.write_text(paths['lock'], _dump_lock(lock))
        tx.commit()
        return {'ok': True, 'name': name, 'enabled': True,
                'migrations': (result or {}).get('migrations'),
                'seeds': (result or {}).get('seeds'),
                'lockfile': str(paths['lock'])}
    except Exception:
        tx.rollback()
        raise
    finally:
        tx.cleanup()


def import_pack(root: str | Path, source: Any, **kwargs) -> dict:
    """Import a pack archive (or directory/URL) into a project."""
    return install_pack(root, source, **kwargs)


# ---------------------------------------------------------------------------
# Friendly CLI-facing helpers
# ---------------------------------------------------------------------------

def pack_overview(root: str | Path, *, registry: Any = None) -> dict:
    paths = project_paths(root)
    installed = list_installed_packs(root)
    try:
        lock = read_lockfile(root)
    except PackError:
        lock = {'version': 1, 'qf_version': QF_VERSION, 'packs': {}}
    available = []
    try:
        available = registry_listing(registry, project_root=paths['root'])
    except PackError as exc:
        available = []
    validation = validate_installed_project(root)
    return {
        'root': str(paths['root']),
        'installed': installed,
        'available': available,
        'lock': lock,
        'validation': validation,
    }


def validate_installed_project(root: str | Path) -> dict:
    errors = []
    warnings = []
    base = Path(root).resolve()
    paths = project_paths(base)
    records = _installed_pack_records(base)
    discovered = {name: record['path'] for name, record in records.items()
                  if record.get('manifest') is not None}
    if not records and not paths['manifest'].is_file():
        return {'ok': True, 'errors': [], 'warnings': []}
    for name, record in sorted(records.items()):
        if record.get('manifest') is None:
            errors.append(f'{name}: {record.get("error") or "invalid pack manifest"}')
            continue
        report = validation_report(record['path'])
        if not report['ok']:
            errors.extend(f'{name}: {error}' for error in report['errors'])
    if paths['manifest'].is_file():
        try:
            from hms.services import qf_db, qf_schema
            qf_db.validate(path=paths['manifest'])
            qf_schema.load_schema(paths['manifest'])
        except Exception as exc:
            errors.append(f'project schema: {exc}')
    try:
        lock = read_lockfile(base)
        for name, entry in (lock.get('packs') or {}).items():
            if entry.get('error'):
                errors.append(f'lockfile: pack {name}: {entry["error"]}')
            if not entry.get('version'):
                errors.append(f'lockfile: pack {name} has no version')
            if not entry.get('checksum'):
                errors.append(f'lockfile: pack {name} has no checksum')
            pack_path = discovered.get(name)
            if pack_path and entry.get('checksum'):
                actual = pack_checksum(pack_path)
                if actual != entry['checksum']:
                    errors.append(
                        f'lockfile: pack {name} checksum mismatch '
                        f'({entry["checksum"]} != {actual})')
    except PackError as exc:
        errors.append(str(exc))
    return {'ok': not errors, 'errors': errors, 'warnings': warnings}
