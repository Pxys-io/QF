"""Installable QF module/pack format, dependency resolver and registry.

A QF pack is a directory with a manifest at ``qf/pack.yaml`` (or
``pack.yaml``) and optional Python connectors, pages, declarative tables,
relations, permissions, migrations, seeds and assets::

    packs/warehouse_erp/
      qf/pack.yaml
      pages/*.yaml
      db/tables/*.yaml
      db/migrations/*.yaml
      db/seeds/*.yaml

Installed packs live under ``<root>/packs/<name>`` and the deterministic
lockfile is ``<root>/qf/packs.lock.yaml``.

The module is deliberately self-contained and safe:

* manifests are validated (name, semver, QF compatibility, dependency
  constraints, asset containment);
* dependency resolution is transitive and reports every conflict before any
  file or database mutation;
* installs/upgrades/uninstalls are staged and rolled back atomically;
* archives (zip/tar) reject path traversal, links and devices and verify an
  embedded checksum before extraction is accepted;
* the lockfile records exact versions, checksums and enabled state and can
  reproduce the exact pack set;
* uninstall/disable refuse to break dependent packs, pages or live data and
  support an explicit ``keep_data`` policy.

This is generic platform infrastructure (engine), not a vertical module.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tarfile
import tempfile
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

QF_VERSION = '1.1.0'
LOCKFILE_REL = 'qf/packs.lock.yaml'
LEGACY_LOCKFILE_REL = 'packs.lock.yaml'
MANIFEST_RELS = ('qf/pack.yaml', 'pack.yaml')
PACK_NAME_RE = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
SEMVER_RE = re.compile(
    r'^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)'
    r'(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+(?P<build>[0-9A-Za-z.-]+))?$')

IGNORED_DIRS = frozenset({
    '__pycache__', '.git', '.hg', '.svn', '.pytest_cache', '.mypy_cache',
    '.ruff_cache', '.qf-pack-tmp',
})
IGNORED_SUFFIXES = frozenset({'.pyc', '.pyo', '.tmp'})
IGNORED_FILES = frozenset({'.DS_Store', 'Thumbs.db'})
MAX_ARCHIVE_MEMBERS = 5000
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_SINGLE_MEMBER_BYTES = 50 * 1024 * 1024
ARCHIVE_META_PATH = '.qf-pack/pack-metadata.json'
_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)


class PackError(Exception):
    """Base error for pack operations."""


class PackManifestError(PackError):
    """A manifest or pack asset is malformed."""


class PackValidationError(PackError):
    """Pack validation failed."""


class PackDependencyError(PackError):
    """A dependency is missing or cannot be satisfied."""


class PackConflictError(PackDependencyError):
    """A dependency or installed version conflicts with the request."""


class PackNotFoundError(PackError):
    """The pack path, name or manifest was not found."""


class PackIntegrityError(PackError):
    """Checksum, signature or archive safety verification failed."""


class PackInUseError(PackError):
    """A pack cannot be removed/disabled safely while still referenced."""


class PackArchiveError(PackIntegrityError):
    """An archive is malformed or unsafe."""


# ---------------------------------------------------------------------------
# Semver + constraints
# ---------------------------------------------------------------------------

@functools.total_ordering
@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple = ()
    raw: str = ''

    @classmethod
    def parse(cls, value: str) -> 'SemVer':
        if not isinstance(value, str):
            raise PackManifestError(f'invalid version {value!r}: expected a semver string')
        match = SEMVER_RE.match(value.strip())
        if not match:
            raise PackManifestError(
                f'invalid version {value!r}: expected MAJOR.MINOR.PATCH '
                '(for example 1.2.0)')
        pre = tuple(match.group('pre').split('.')) if match.group('pre') else ()
        return cls(int(match.group('major')), int(match.group('minor')),
                   int(match.group('patch')), pre, value.strip())

    def __str__(self) -> str:
        return self.raw or f'{self.major}.{self.minor}.{self.patch}'

    def _key(self):
        return (self.major, self.minor, self.patch)

    def __eq__(self, other) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        return (self._key(), self.prerelease) == (other._key(), other.prerelease)

    def __lt__(self, other) -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented
        if self._key() != other._key():
            return self._key() < other._key()
        if not self.prerelease and other.prerelease:
            return False
        if self.prerelease and not other.prerelease:
            return True
        for left, right in zip(self.prerelease, other.prerelease):
            if left == right:
                continue
            left_num = left.isdigit()
            right_num = right.isdigit()
            if left_num and right_num:
                return int(left) < int(right)
            if left_num != right_num:
                return left_num
            return left < right
        return len(self.prerelease) < len(other.prerelease)


def parse_version(value: str) -> SemVer:
    return SemVer.parse(value)


def _wildcard_base(token: str) -> SemVer | None:
    """Return lower bound for a wildcard version token, or None."""
    parts = token.lstrip('v').split('.')
    nums = []
    wildcard = False
    for part in parts:
        if part in ('x', 'X', '*'):
            wildcard = True
            nums.append(0)
        else:
            if wildcard or not part.isdigit():
                raise PackManifestError(f'invalid version constraint {token!r}')
            nums.append(int(part))
    while len(nums) < 3:
        nums.append(0)
    if not wildcard and len(parts) < 3:
        wildcard = True
    if len(nums) > 3:
        raise PackManifestError(f'invalid version constraint {token!r}')
    if wildcard:
        # fill trailing zeros; upper bound computed by caller based on prefix
        return SemVer(nums[0], nums[1], nums[2], (), token)
    return SemVer(nums[0], nums[1], nums[2], (), token)


def _expand_clause(clause: str) -> list[tuple[str, SemVer]]:
    clause = clause.strip()
    if not clause or clause in ('*', 'x', 'X'):
        return []
    match = re.match(r'^(>=|<=|==|!=|~=|~|\^|>|<|=)?\s*(.+)$', clause)
    if not match:
        raise PackManifestError(f'invalid version constraint {clause!r}')
    op = match.group(1) or '='
    raw = match.group(2).strip()
    if raw in ('*', 'x', 'X'):
        if op in ('=', '>=', '~=', '~', '^'):
            return []
        raise PackManifestError(f'invalid version constraint {clause!r}')

    # Wildcards (1.x, 1.2.*) are ranges unless an explicit relational op
    # was supplied; in that case use the zero-filled lower bound.
    has_wildcard = any(part in ('x', 'X', '*') for part in raw.split('.'))
    if has_wildcard:
        if op not in ('=', '=='):
            raise PackManifestError(
                f'wildcard version {raw!r} cannot be combined with {op!r}')
        parts = raw.split('.')
        major = int(parts[0]) if parts[0].isdigit() else 0
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        patch = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        lower = SemVer(major, minor, patch, (), raw)
        if (len(parts) == 1 or parts[0] in ('x', 'X', '*')
                or (len(parts) >= 2 and parts[1] in ('x', 'X', '*'))):
            upper = SemVer(major + 1, 0, 0, (), f'{major + 1}.0.0')
        elif len(parts) == 2 or (len(parts) >= 3 and parts[2] in ('x', 'X', '*')):
            upper = SemVer(major, minor + 1, 0, (), f'{major}.{minor + 1}.0')
        else:
            upper = SemVer(major, minor, patch + 1, (), f'{major}.{minor}.{patch + 1}')
        return [('>=', lower), ('<', upper)]

    if re.fullmatch(r'\d+(?:\.\d+)?', raw):
        raw = raw + ('.0' if '.' in raw else '.0.0')
        if raw.count('.') == 1:
            raw += '.0'
    version = SemVer.parse(raw)
    if op in ('=', '=='):
        return [('=', version)]
    if op in ('>', '>=', '<', '<='):
        return [(op, version)]
    if op == '!=':
        return [('!=', version)]
    if op in ('~', '~='):
        upper = SemVer(version.major, version.minor + 1, 0, (),
                       f'{version.major}.{version.minor + 1}.0')
        return [('>=', version), ('<', upper)]
    if op == '^':
        if version.major > 0:
            upper = SemVer(version.major + 1, 0, 0, (), f'{version.major + 1}.0.0')
        elif version.minor > 0:
            upper = SemVer(0, version.minor + 1, 0, (), f'0.{version.minor + 1}.0')
        else:
            upper = SemVer(0, 0, version.patch + 1, (),
                           f'0.0.{version.patch + 1}')
        return [('>=', version), ('<', upper)]
    raise PackManifestError(f'invalid version constraint {clause!r}')


@functools.lru_cache(maxsize=512)
def parse_constraint(constraint: str) -> tuple:
    if constraint is None:
        constraint = '*'
    if not isinstance(constraint, str):
        raise PackManifestError(f'invalid version constraint {constraint!r}')
    alternatives = []
    for alternative in constraint.split('||'):
        clauses = []
        for piece in re.split(r'[,\s]+', alternative.strip()):
            if not piece:
                continue
            clauses.extend(_expand_clause(piece))
        alternatives.append(tuple(clauses))
    if not alternatives:
        alternatives = [()]
    return tuple(alternatives)


def _clause_ok(version: SemVer, op: str, bound: SemVer) -> bool:
    if op == '=':
        return version == bound
    if op == '!=':
        return version != bound
    if op == '>':
        return version > bound
    if op == '>=':
        return version >= bound
    if op == '<':
        return version < bound
    if op == '<=':
        return version <= bound
    return False


def satisfies(version: str | SemVer, constraint: str) -> bool:
    parsed_version = version if isinstance(version, SemVer) else parse_version(version)
    groups = parse_constraint(str(constraint or '*'))
    return any(all(_clause_ok(parsed_version, op, bound)
                   for op, bound in clauses) for clauses in groups)


def _normalise_constraint(value, where: str) -> str:
    if isinstance(value, (list, tuple)):
        return ' || '.join(_normalise_constraint(item, where) for item in value)
    if isinstance(value, dict):
        value = value.get('constraint', value.get('version', value.get('range', '*')))
        if not isinstance(value, str):
            raise PackManifestError(f'{where}: version constraint must be a string')
    if value is None:
        return '*'
    if not isinstance(value, str):
        raise PackManifestError(f'{where}: version constraint must be a string')
    parse_constraint(value)
    return value.strip() or '*'


def _normalise_dependencies(raw, where: str) -> dict[str, str]:
    if raw is None:
        return {}
    deps: dict[str, str] = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            _validate_pack_name(name, where=f'{where} dependency')
            deps[str(name)] = _normalise_constraint(value, f'{where} dependency {name!r}')
        return dict(sorted(deps.items()))
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str):
                bits = entry.strip().split(None, 1)
                name = bits[0]
                constraint = bits[1] if len(bits) > 1 else '*'
            elif isinstance(entry, dict):
                name = entry.get('name')
                constraint = entry.get('constraint', entry.get('version', '*'))
            else:
                raise PackManifestError(f'{where}: invalid dependency entry {entry!r}')
            _validate_pack_name(name, where=f'{where} dependency')
            deps[str(name)] = _normalise_constraint(
                constraint, f'{where} dependency {name!r}')
        return dict(sorted(deps.items()))
    raise PackManifestError(f'{where}: dependencies must be a mapping or list')


# ---------------------------------------------------------------------------
# YAML + manifest discovery/validation
# ---------------------------------------------------------------------------

def _read_yaml(path: Path) -> Any:
    try:
        data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise PackManifestError(f'{path}: invalid YAML: {exc}') from exc
    return data


def _dump_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=True,
                     allow_unicode=True, default_flow_style=False,
                     width=1000)


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(text, encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _validate_pack_name(name, *, where: str = 'pack name') -> str:
    if not isinstance(name, str) or not name:
        raise PackManifestError(f'{where}: must be a non-empty string')
    if name in ('.', '..') or '/' in name or '\\' in name:
        raise PackManifestError(f'{where}: unsafe pack name {name!r}')
    if not PACK_NAME_RE.fullmatch(name):
        raise PackManifestError(
            f'{where}: invalid pack name {name!r}; use lowercase letters, '
            'digits, underscores or hyphens (starting with a letter)')
    return name


def _manifest_path_for_dir(pack_dir: Path) -> Path | None:
    """Find a manifest directly inside *pack_dir* (never recursively)."""
    for rel in MANIFEST_RELS:
        candidate = pack_dir / rel
        if candidate.is_file():
            return candidate
    return None


def _pack_dir_for_manifest(manifest_path: Path) -> Path:
    """Return the pack root for a manifest file path."""
    manifest_path = Path(manifest_path).resolve()
    if manifest_path.name == 'pack.yaml' and manifest_path.parent.name == 'qf':
        return manifest_path.parent.parent
    return manifest_path.parent


def load_manifest_file(path: str | Path) -> dict:
    """Load a pack manifest from a manifest file or pack directory.

    Directory lookup checks only ``<dir>/qf/pack.yaml`` and ``<dir>/pack.yaml``.
    It never recursively searches, so a container directory such as ``packs/``
    is never mistaken for a single pack.
    """
    candidate = Path(path)
    if candidate.is_dir():
        manifest_path = _manifest_path_for_dir(candidate)
        if manifest_path is None:
            raise PackNotFoundError(
                f'no pack manifest found in {candidate} '
                '(expected qf/pack.yaml or pack.yaml)')
    elif candidate.is_file():
        manifest_path = candidate
    else:
        raise PackNotFoundError(f'pack manifest not found: {candidate}')
    data = _read_yaml(manifest_path)
    if not isinstance(data, dict):
        raise PackManifestError(f'{manifest_path}: manifest must be a mapping')
    if not data.get('name') or not data.get('version'):
        raise PackManifestError(
            f'{manifest_path}: manifest needs name and version')
    return data


def discover_pack_paths(root: str | Path) -> list[Path]:
    """Return every pack directory directly under *root* (or *root* itself)."""
    base = Path(root)
    if not base.is_dir():
        return []
    children = []
    for child in sorted(base.iterdir(), key=lambda item: item.name):
        if (child.is_dir() and not child.name.startswith('.')
                and _manifest_path_for_dir(child) is not None):
            children.append(child)
    if children:
        return children
    if _manifest_path_for_dir(base) is not None:
        return [base]
    return []


def discover_packs(root: str | Path) -> list[str]:
    """Return sorted pack names directly under *root* (or *root* itself).

    ``discover_packs('packs')`` returns all sibling packs such as
    ``core_platform``, ``healthcare`` and ``warehouse_erp``; it never treats the
    container directory as one pack.
    """
    names = []
    for path in discover_pack_paths(root):
        try:
            manifest = load_manifest_file(path)
            names.append(str(manifest['name']))
        except PackError:
            continue
    return sorted(set(names))


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return list(value.values())
    return [value]


def _entry_name(entry) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ('name', 'key', 'file', 'path', 'id'):
            if entry.get(key):
                return str(entry[key])
    return ''


def _entry_file(entry) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ('file', 'path', 'source'):
            if entry.get(key):
                return str(entry[key])
    return None


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _host_project_root(pack_dir: Path) -> Path | None:
    """Find a host QF project that may own bundled pack assets."""
    for parent in [pack_dir, *pack_dir.parents]:
        if (parent / 'qf' / 'db' / 'manifest.yaml').is_file():
            return parent
    return None


def _resolve_asset_file(pack_dir: Path, entry, kind: str,
                        host_root: Path | None) -> Path | None:
    """Resolve a manifest asset entry to a file inside the pack/host project."""
    raw = _entry_file(entry)
    if not raw:
        return None
    # Explicit relative path in the pack.
    if '/' in raw or raw.startswith('.'):
        candidate = Path(raw)
        if candidate.is_absolute() or '..' in candidate.parts:
            raise PackManifestError(
                f'{pack_dir}: {kind} asset path escapes the pack: {raw!r}')
        full = pack_dir / candidate
        if not _inside(full, pack_dir):
            raise PackManifestError(
                f'{pack_dir}: {kind} asset path escapes the pack: {raw!r}')
        if full.exists():
            return full
        if full.is_dir():
            return full
        # Host fallback for bundled manifests that name host files.
        if host_root is not None:
            for rel in (raw, f'qf/db/tables/{raw}',
                        f'qf/db/relations/{raw}',
                        f'hms/pages/definitions/{raw}', f'pages/{raw}'):
                host = host_root / rel
                if _inside(host, host_root) and host.is_file():
                    return host
        return None

    # Bare logical name or filename: resolve in the standard pack locations.
    direct = pack_dir / raw
    if direct.is_file() and _inside(direct, pack_dir):
        return direct
    if direct.is_dir() and _inside(direct, pack_dir):
        return direct
    candidates = []
    stem = raw[:-5] if raw.endswith('.yaml') else (raw[:-4] if raw.endswith('.yml') else raw)
    if kind == 'tables':
        candidates += [pack_dir / 'db' / 'tables' / f'{stem}.yaml',
                       pack_dir / 'qf' / 'db' / 'tables' / f'{stem}.yaml',
                       pack_dir / 'tables' / f'{stem}.yaml']
    elif kind == 'relations':
        candidates += [pack_dir / 'db' / 'relations' / f'{stem}.yaml',
                       pack_dir / 'qf' / 'db' / 'relations' / f'{stem}.yaml',
                       pack_dir / 'relations' / f'{stem}.yaml']
    elif kind == 'pages':
        candidates += [pack_dir / 'pages' / raw,
                       pack_dir / 'pages' / f'{stem}.yaml',
                       pack_dir / 'pages' / f'{stem}.yml']
    elif kind == 'permissions':
        candidates += [pack_dir / 'db' / 'permissions' / f'{stem}.yaml',
                       pack_dir / 'permissions' / f'{stem}.yaml',
                       pack_dir / 'qf' / 'db' / 'permissions' / f'{stem}.yaml']
    elif kind in ('migrations', 'seeds'):
        candidates += [pack_dir / 'db' / kind / raw,
                       pack_dir / 'db' / kind / f'{stem}.yaml',
                       pack_dir / kind / f'{stem}.yaml',
                       pack_dir / 'qf' / 'db' / kind / f'{stem}.yaml']
    for candidate in candidates:
        if candidate.exists():
            return candidate
    if host_root is not None:
        host_candidates = []
        if kind == 'tables':
            host_candidates += [host_root / 'qf' / 'db' / 'tables' / raw,
                                host_root / 'qf' / 'db' / 'tables' / f'{stem}.yaml']
        elif kind == 'relations':
            host_candidates += [host_root / 'qf' / 'db' / 'relations' / raw,
                                host_root / 'qf' / 'db' / 'relations' / f'{stem}.yaml']
        elif kind == 'pages':
            host_candidates += [host_root / 'hms' / 'pages' / 'definitions' / raw,
                                host_root / 'hms' / 'pages' / 'definitions' / f'{stem}.yaml',
                                host_root / 'pages' / raw,
                                host_root / 'pages' / f'{stem}.yaml']
        elif kind == 'permissions':
            host_candidates += [host_root / 'qf' / 'db' / 'permissions' / raw,
                                host_root / 'qf' / 'db' / 'permissions' / f'{stem}.yaml']
        for candidate in host_candidates:
            if _inside(candidate, host_root) and candidate.is_file():
                return candidate
    return None


def _resolve_asset_files(pack_dir: Path, info: 'PackInfo', kind: str,
                         *, strict: bool = False) -> list[Path]:
    entries = getattr(info, kind)
    host_root = _host_project_root(pack_dir)
    files: list[Path] = []
    for entry in entries:
        if isinstance(entry, str) and entry in ('', '.'):
            continue
        resolved = _resolve_asset_file(pack_dir, entry, kind, host_root)
        if resolved is None:
            # Directory names such as `pages` are expanded.
            if isinstance(entry, str) and (pack_dir / entry).is_dir():
                resolved = pack_dir / entry
            elif strict and not info.bundled:
                raise PackManifestError(
                    f'{pack_dir}: {kind} asset not found: {entry!r}')
            else:
                continue
        if resolved.is_dir():
            files.extend(sorted(p for p in resolved.rglob('*')
                                if p.is_file() and p.suffix in ('.yaml', '.yml')))
        elif resolved.is_file():
            files.append(resolved)
    # De-duplicate while preserving deterministic order.
    unique = []
    seen = set()
    for path in files:
        key = str(path.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


@dataclass
class PackInfo:
    name: str
    version: str
    description: str
    compat_qf: str
    dependencies: dict[str, str]
    pack_dir: Path
    manifest_path: Path
    raw: dict = field(default_factory=dict)
    tables: list = field(default_factory=list)
    relations: list = field(default_factory=list)
    pages: list = field(default_factory=list)
    queries: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    services: list = field(default_factory=list)
    seeds: list = field(default_factory=list)
    migrations: list = field(default_factory=list)
    permissions: list = field(default_factory=list)
    connectors: list = field(default_factory=list)
    assets: list = field(default_factory=list)
    bundled: bool = False
    uninstall_policy: dict = field(default_factory=dict)

    @property
    def semver(self) -> SemVer:
        return parse_version(self.version)

    def summary(self) -> dict:
        return {
            'name': self.name,
            'version': self.version,
            'description': self.description,
        }


def _manifest_compat(data: dict, manifest_path: Path) -> str:
    compat = data.get('compat')
    if isinstance(compat, dict):
        compat = compat.get('qf', compat.get('qrokflow', compat.get('qf_version')))
    if compat is None:
        compat = data.get('qf_version', data.get('compat_qf', '*'))
    if compat is None:
        compat = '*'
    if not isinstance(compat, str):
        raise PackManifestError(
            f'{manifest_path}: compat.qf must be a version constraint string')
    parse_constraint(compat)
    return compat.strip() or '*'


def parse_manifest(data: dict, pack_dir: str | Path | None = None,
                   manifest_path: str | Path | None = None) -> PackInfo:
    if not isinstance(data, dict):
        raise PackManifestError('pack manifest must be a mapping')
    pack_dir = Path(pack_dir).resolve() if pack_dir is not None else Path('.')
    manifest_path = (Path(manifest_path) if manifest_path is not None
                     else pack_dir / 'qf/pack.yaml')
    name = data.get('name')
    _validate_pack_name(name, where=f'{manifest_path}: pack name')
    version = data.get('version')
    if not isinstance(version, str) or not version:
        raise PackManifestError(f'{manifest_path}: version is required')
    parse_version(version)
    compat_qf = _manifest_compat(data, manifest_path)
    dependencies = _normalise_dependencies(data.get('dependencies'), str(manifest_path))
    uninstall_policy = data.get('uninstall_policy') or data.get('uninstall') or {}
    if not isinstance(uninstall_policy, dict):
        raise PackManifestError(
            f'{manifest_path}: uninstall_policy must be a mapping')
    return PackInfo(
        name=name,
        version=version,
        description=str(data.get('description') or ''),
        compat_qf=compat_qf,
        dependencies=dependencies,
        pack_dir=pack_dir,
        manifest_path=manifest_path,
        raw=dict(data),
        tables=_as_list(data.get('tables')),
        relations=_as_list(data.get('relations')),
        pages=_as_list(data.get('pages')),
        queries=_as_list(data.get('queries')),
        commands=_as_list(data.get('commands')),
        services=_as_list(data.get('services')),
        seeds=_as_list(data.get('seeds')),
        migrations=_as_list(data.get('migrations')),
        permissions=_as_list(data.get('permissions')),
        connectors=_as_list(data.get('connectors')),
        assets=_as_list(data.get('assets')),
        bundled=bool(data.get('bundled', False)),
        uninstall_policy=dict(uninstall_policy),
    )


def load_pack_info(pack_dir: str | Path) -> PackInfo:
    base = Path(pack_dir).resolve()
    manifest_path = _manifest_path_for_dir(base)
    if manifest_path is None:
        raise PackNotFoundError(
            f'no pack manifest found in {base} '
            '(expected qf/pack.yaml or pack.yaml)')
    data = _read_yaml(manifest_path)
    if not isinstance(data, dict):
        raise PackManifestError(f'{manifest_path}: manifest must be a mapping')
    return parse_manifest(data, base, manifest_path)


def validate_manifest(data_or_dir, *, pack_dir: str | Path | None = None,
                      manifest_path: str | Path | None = None,
                      qf_version: str = QF_VERSION,
                      check_assets: bool = True) -> list[str]:
    """Return a list of validation errors for a manifest."""
    errors: list[str] = []
    try:
        if isinstance(data_or_dir, (str, Path)):
            base = Path(data_or_dir)
            if base.is_dir():
                manifest = _manifest_path_for_dir(base)
                if manifest is None:
                    return [f'{base}: no pack manifest found']
                info = parse_manifest(_read_yaml(manifest), base, manifest)
            else:
                if not base.is_file():
                    return [f'{base}: manifest not found']
                info = parse_manifest(_read_yaml(base),
                                      _pack_dir_for_manifest(base), base)
        elif isinstance(data_or_dir, PackInfo):
            info = data_or_dir
        else:
            info = parse_manifest(data_or_dir, pack_dir, manifest_path)
    except PackError as exc:
        return [str(exc)]

    if info.compat_qf and not satisfies(qf_version, info.compat_qf):
        errors.append(
            f"pack {info.name!r} requires QF {info.compat_qf}, current QF is {qf_version}")
    for dep, constraint in info.dependencies.items():
        if dep == info.name:
            errors.append(f'pack {info.name!r} depends on itself')
            continue
        try:
            _validate_pack_name(dep, where=f'{info.name} dependency')
            satisfies('0.0.0', constraint)
        except PackError as exc:
            errors.append(str(exc))

    if check_assets:
        for kind in ('tables', 'relations', 'pages', 'permissions',
                     'migrations', 'seeds'):
            entries = getattr(info, kind)
            for entry in entries:
                if isinstance(entry, dict) and not _entry_file(entry):
                    continue
                raw = _entry_file(entry)
                if not raw:
                    continue
                try:
                    resolved = _resolve_asset_file(
                        info.pack_dir, entry, kind, _host_project_root(info.pack_dir))
                except PackError as exc:
                    errors.append(str(exc))
                    continue
                if resolved is None and not info.bundled:
                    direct = info.pack_dir / raw
                    if not (direct.is_dir() and _inside(direct, info.pack_dir)):
                        errors.append(
                            f'{info.name}: {kind} asset not found: {raw!r}')
        # Explicit connector paths must stay inside the pack.
        for entry in info.connectors:
            raw = _entry_file(entry)
            if raw and ('/' in raw or raw.endswith('.py')):
                candidate = info.pack_dir / raw
                if not _inside(candidate, info.pack_dir):
                    errors.append(f'{info.name}: connector path escapes pack: {raw!r}')
                elif not candidate.exists():
                    errors.append(f'{info.name}: connector not found: {raw!r}')
    return errors


def validate_manifest_file(pack: str | Path, **kwargs) -> dict:
    info = load_pack_info(pack)
    errors = validate_manifest(info, **kwargs)
    return {'ok': not errors, 'errors': errors, 'manifest': info.raw,
            'name': info.name, 'version': info.version}


# ---------------------------------------------------------------------------
# Checksums and deterministic file iteration
# ---------------------------------------------------------------------------

def _ignored(rel_parts: tuple[str, ...], name: str) -> bool:
    if any(part in IGNORED_DIRS for part in rel_parts):
        return True
    if name in IGNORED_FILES:
        return True
    if Path(name).suffix in IGNORED_SUFFIXES:
        return True
    return False


def iter_pack_files(pack_dir: str | Path) -> Iterable[tuple[str, Path]]:
    """Yield sorted ``(posix_relative_path, path)`` for checksum/export."""
    base = Path(pack_dir)
    entries: list[tuple[str, Path]] = []
    for path in base.rglob('*'):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(base)
        if _ignored(rel.parts[:-1], path.name):
            continue
        entries.append((rel.as_posix(), path))
    entries.sort(key=lambda item: item[0])
    return entries


def checksum_dir(pack_dir: str | Path) -> str:
    """Deterministic content checksum excluding caches and environment files."""
    digest = hashlib.sha256()
    files = list(iter_pack_files(pack_dir))
    for rel, path in files:
        digest.update(rel.encode('utf-8'))
        digest.update(b'\0')
        file_digest = hashlib.sha256()
        with path.open('rb') as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                file_digest.update(chunk)
                digest.update(chunk)
        digest.update(b'\0')
        digest.update(file_digest.hexdigest().encode('ascii'))
        digest.update(b'\n')
    return 'sha256:' + digest.hexdigest()


def _normalise_checksum(value: str) -> str:
    if not value:
        return ''
    value = str(value).strip()
    if value.startswith('sha256:'):
        return value
    return f'sha256:{value}'


def _check_checksum(pack_dir: Path, expected: str | None,
                    label: str = 'pack') -> str:
    actual = checksum_dir(pack_dir)
    if expected and _normalise_checksum(expected) != actual:
        raise PackIntegrityError(
            f'{label}: checksum mismatch (expected {expected}, got {actual})')
    return actual


def _sign_checksum(checksum: str, key: str) -> str:
    return 'hmac-sha256:' + hmac.new(
        str(key).encode('utf-8'), checksum.encode('utf-8'),
        hashlib.sha256).hexdigest()


def _verify_signature(checksum: str, signature: str, key: str) -> bool:
    expected = _sign_checksum(checksum, key)
    return hmac.compare_digest(expected, signature)


# ---------------------------------------------------------------------------
# Archive export/import (safe extraction)
# ---------------------------------------------------------------------------

def _validate_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or '\x00' in name:
        raise PackArchiveError(f'archive contains an invalid entry: {name!r}')
    normalised = name.replace('\\', '/')
    if normalised.startswith('/') or re.match(r'^[A-Za-z]:', normalised):
        raise PackArchiveError(f'archive entry is absolute: {name!r}')
    parts = normalised.split('/')
    if any(part == '..' for part in parts):
        raise PackArchiveError(f'archive entry escapes the extraction root: {name!r}')
    cleaned = '/'.join(part for part in parts if part not in ('', '.'))
    if not cleaned:
        raise PackArchiveError(f'archive contains an empty entry: {name!r}')
    return cleaned


def _safe_target(base: Path, rel: str) -> Path:
    target = (base / rel).resolve()
    root = base.resolve()
    if target != root and root not in target.parents:
        raise PackArchiveError(f'archive entry escapes the extraction root: {rel!r}')
    return target


def _extract_zip(archive: Path, destination: Path) -> list[str]:
    members: list[str] = []
    try:
        with zipfile.ZipFile(archive) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ARCHIVE_MEMBERS:
                raise PackArchiveError('archive has too many entries')
            total = 0
            seen = set()
            for info in infos:
                rel = _validate_member_name(info.filename)
                if rel in seen:
                    raise PackArchiveError(f'archive has duplicate entry: {info.filename!r}')
                seen.add(rel)
                if info.is_dir():
                    _safe_target(destination, rel).mkdir(parents=True, exist_ok=True)
                    continue
                # Reject symlinks stored in zip external attributes.
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise PackArchiveError(f'archive contains a symlink: {info.filename!r}')
                if info.file_size > MAX_SINGLE_MEMBER_BYTES:
                    raise PackArchiveError(f'archive entry is too large: {info.filename!r}')
                total += info.file_size
                if total > MAX_ARCHIVE_BYTES:
                    raise PackArchiveError('archive is too large after extraction')
                target = _safe_target(destination, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, target.open('wb') as sink:
                    shutil.copyfileobj(source, sink, length=1024 * 1024)
                members.append(rel)
    except (zipfile.BadZipFile, OSError) as exc:
        raise PackArchiveError(f'invalid zip archive {archive}: {exc}') from exc
    return members


def _extract_tar(archive: Path, destination: Path) -> list[str]:
    members: list[str] = []
    try:
        with tarfile.open(archive, 'r:*') as tf:
            entries = tf.getmembers()
            if len(entries) > MAX_ARCHIVE_MEMBERS:
                raise PackArchiveError('archive has too many entries')
            total = 0
            seen = set()
            for member in entries:
                rel = _validate_member_name(member.name)
                if rel in seen:
                    raise PackArchiveError(f'archive has duplicate entry: {member.name!r}')
                seen.add(rel)
                if member.isdir():
                    _safe_target(destination, rel).mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isreg() or member.issym() or member.islnk():
                    raise PackArchiveError(
                        f'archive contains an unsupported entry type: {member.name!r}')
                if member.size > MAX_SINGLE_MEMBER_BYTES:
                    raise PackArchiveError(f'archive entry is too large: {member.name!r}')
                total += member.size
                if total > MAX_ARCHIVE_BYTES:
                    raise PackArchiveError('archive is too large after extraction')
                target = _safe_target(destination, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tf.extractfile(member)
                if source is None:
                    raise PackArchiveError(
                        f'could not read archive member: {member.name!r}')
                with source, target.open('wb') as sink:
                    shutil.copyfileobj(source, sink, length=1024 * 1024)
                members.append(rel)
    except (tarfile.TarError, OSError) as exc:
        raise PackArchiveError(f'invalid tar archive {archive}: {exc}') from exc
    return members


def unpack_pack(archive: str | Path, destination: str | Path, *,
                checksum: str | None = None,
                signing_key: str | None = None) -> Path:
    """Safely extract a pack archive and verify embedded metadata.

    Returns the path of the extracted pack directory. The destination is
    treated as a scratch directory; callers that install move the returned
    directory into place only after verification succeeds. A pack archive must
    either carry embedded checksum metadata or be verified with an explicit
    ``checksum``; signed archives require the matching ``signing_key``.
    """
    archive_path = Path(archive)
    if not archive_path.is_file():
        raise PackArchiveError(f'archive not found: {archive_path}')
    dest = Path(destination)
    dest_existed = dest.exists()
    parent_existed = dest.parent.exists()
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Extract into an isolated scratch directory so a bad archive never leaves
    # partial files directly in the destination.
    scratch = Path(tempfile.mkdtemp(prefix='.unpack-', dir=str(dest.parent)))
    success = False
    try:
        metadata = _read_archive_metadata(archive_path)
        if zipfile.is_zipfile(archive_path):
            members = _extract_zip(archive_path, scratch)
        else:
            members = _extract_tar(archive_path, scratch)

        if metadata is None:
            if not checksum:
                raise PackArchiveError(
                    'archive is missing .qf-pack checksum metadata; '
                    'pass checksum= to verify it explicitly')
            candidates = [p for p in scratch.iterdir()
                          if p.is_dir() and not p.name.startswith('.')]
            if len(candidates) == 1 and _manifest_path_for_dir(candidates[0]):
                pack_root = candidates[0]
            elif _manifest_path_for_dir(scratch):
                pack_root = scratch
            else:
                raise PackArchiveError(
                    'archive does not contain a pack (missing qf/pack.yaml)')
        else:
            name = metadata.get('name')
            _validate_pack_name(name, where='archive metadata name')
            expected_version = metadata.get('version')
            unexpected = [
                rel for rel in members
                if rel != ARCHIVE_META_PATH and not rel.startswith(f'{name}/')
            ]
            if unexpected:
                raise PackArchiveError(
                    'archive contains entries outside the pack root: '
                    + ', '.join(unexpected[:5]))
            pack_root = scratch / name
            if not pack_root.is_dir():
                raise PackArchiveError(
                    f'archive metadata names pack {name!r} but that '
                    'directory is missing')

        if _manifest_path_for_dir(pack_root) is None:
            raise PackArchiveError(
                f'archive root {pack_root.name!r} has no QF pack manifest')
        info = load_pack_info(pack_root)
        if metadata is not None:
            if metadata.get('name') and metadata['name'] != info.name:
                raise PackArchiveError(
                    f"archive metadata name {metadata['name']!r} does not match "
                    f"manifest name {info.name!r}")
            if metadata.get('version') and str(metadata['version']) != info.version:
                raise PackArchiveError(
                    f"archive metadata version {metadata['version']!r} does not "
                    f"match manifest version {info.version!r}")
        actual = checksum_dir(pack_root)
        metadata_checksum = metadata.get('checksum') if metadata else None
        if metadata_checksum:
            if _normalise_checksum(metadata_checksum) != actual:
                raise PackIntegrityError(
                    f'archive checksum mismatch: metadata says {metadata_checksum}, '
                    f'computed {actual}')
        if checksum and _normalise_checksum(checksum) != actual:
            raise PackIntegrityError(
                f'archive checksum mismatch: expected {checksum}, computed {actual}')
        signature = metadata.get('signature') if metadata else None
        if signature:
            if not signing_key:
                raise PackIntegrityError(
                    'archive is signed but no signing key was supplied')
            if not _verify_signature(actual, str(signature), signing_key):
                raise PackIntegrityError('archive signature verification failed')
        elif signing_key:
            raise PackIntegrityError('archive is not signed but a signing key was supplied')

        # Move the verified pack root into place atomically.
        dest.mkdir(parents=True, exist_ok=True)
        final = dest / info.name
        if final.exists():
            shutil.rmtree(final)
        shutil.move(str(pack_root), str(final))
        success = True
        return final
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        if not success:
            if not dest_existed and dest.exists() and not any(dest.iterdir()):
                try:
                    dest.rmdir()
                except OSError:
                    pass
            if not parent_existed and dest.parent.exists() and not any(dest.parent.iterdir()):
                try:
                    dest.parent.rmdir()
                except OSError:
                    pass

def _read_archive_metadata(archive: Path) -> dict | None:
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                if ARCHIVE_META_PATH in zf.namelist():
                    return json.loads(zf.read(ARCHIVE_META_PATH).decode('utf-8'))
            return None
        with tarfile.open(archive, 'r:*') as tf:
            try:
                member = tf.getmember(ARCHIVE_META_PATH)
            except KeyError:
                return None
            handle = tf.extractfile(member)
            if handle is None:
                return None
            with handle:
                return json.loads(handle.read().decode('utf-8'))
    except (zipfile.BadZipFile, tarfile.TarError, OSError, ValueError) as exc:
        raise PackArchiveError(f'invalid archive metadata in {archive}: {exc}') from exc


def export_pack(pack: str | Path, output: str | Path | None = None, *,
                root: str | Path | None = None,
                format: str | None = None,
                signing_key: str | None = None) -> Path:
    """Create a deterministic zip/tar.gz archive with embedded checksum."""
    raw_path = Path(pack)
    if not raw_path.exists() and root is not None:
        candidate = Path(root) / 'packs' / str(pack)
        if candidate.exists():
            raw_path = candidate
    if not raw_path.exists():
        raise PackNotFoundError(f'pack not found: {pack}')
    pack_dir = raw_path.resolve()
    info = load_pack_info(pack_dir)
    errors = validate_manifest(info)
    if errors:
        raise PackValidationError('; '.join(errors))
    checksum = checksum_dir(pack_dir)
    metadata = {
        'format': 'qf-pack/1',
        'name': info.name,
        'version': info.version,
        'checksum': checksum,
        'checksum_algorithm': 'sha256',
    }
    if signing_key:
        metadata['signature'] = _sign_checksum(checksum, str(signing_key))
        metadata['signature_algorithm'] = 'hmac-sha256'
    metadata_bytes = json.dumps(metadata, sort_keys=True, indent=2).encode('utf-8')

    if output is None:
        output = Path.cwd() / f'{info.name}-{info.version}.zip'
    output = Path(output)
    suffix = str(output).lower()
    fmt = format
    if fmt is None:
        if suffix.endswith(('.tar.gz', '.tgz')):
            fmt = 'tar.gz'
        else:
            fmt = 'zip'
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f'.{output.name}.{uuid.uuid4().hex}.tmp')
    files = list(iter_pack_files(pack_dir))
    try:
        if fmt == 'zip':
            with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zf:
                def _write(rel: str, data: bytes):
                    info_zip = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
                    info_zip.compress_type = zipfile.ZIP_DEFLATED
                    info_zip.external_attr = 0o644 << 16
                    zf.writestr(info_zip, data)
                _write(ARCHIVE_META_PATH, metadata_bytes)
                for rel, path in files:
                    _write(f'{info.name}/{rel}', path.read_bytes())
        elif fmt in ('tar', 'tar.gz', 'tgz'):
            mode = 'w:gz' if fmt in ('tar.gz', 'tgz') else 'w'
            with tarfile.open(tmp, mode) as tf:
                def _add(rel: str, data: bytes):
                    member = tarfile.TarInfo(rel)
                    member.size = len(data)
                    member.mtime = 0
                    member.mode = 0o644
                    member.uid = member.gid = 0
                    member.uname = member.gname = ''
                    tf.addfile(member, io.BytesIO(data))
                _add(ARCHIVE_META_PATH, metadata_bytes)
                for rel, path in files:
                    _add(f'{info.name}/{rel}', path.read_bytes())
        else:
            raise PackError(f'unsupported archive format: {fmt}')
        os.replace(tmp, output)
    finally:
        tmp.unlink(missing_ok=True)
    return output


# ---------------------------------------------------------------------------
# Registry adapters
# ---------------------------------------------------------------------------

class Registry:
    """Interface for pack registries (local directory or remote release feed)."""

    def list_packs(self) -> list[str]:
        raise NotImplementedError

    def versions(self, name: str) -> list[str]:
        raise NotImplementedError

    def fetch(self, name: str, version: str, destination: str | Path) -> Path:
        raise NotImplementedError


class LocalRegistry(Registry):
    """A local directory of unpacked packs or exported archives.

    Layouts supported under ``base``::

        <base>/<name>/<version>/...          (unpacked versioned pack)
        <base>/<name>/...                    (single unpacked pack)
        <base>/<name>-<version>.zip|.tar.gz  (archives)
        <base>/<name>/<version>.zip|.tar.gz
    """

    def __init__(self, base: str | Path):
        self.base = Path(base)
        if not self.base.is_dir():
            raise PackNotFoundError(f'registry directory not found: {self.base}')

    def _entries(self) -> dict[str, dict[str, Path]]:
        result: dict[str, dict[str, Path]] = {}
        for child in sorted(self.base.iterdir()):
            if child.is_dir():
                if _manifest_path_for_dir(child):
                    try:
                        info = load_pack_info(child)
                    except PackError:
                        continue
                    result.setdefault(info.name, {})[info.version] = child
                    continue
                for version_dir in sorted(child.iterdir()):
                    if not version_dir.is_dir() or not _manifest_path_for_dir(version_dir):
                        continue
                    try:
                        info = load_pack_info(version_dir)
                    except PackError:
                        continue
                    result.setdefault(info.name, {})[info.version] = version_dir
                    continue
                if child.is_dir():
                    for version_file in sorted(child.iterdir()):
                        if version_file.suffix not in ('.zip', '.gz', '.tgz'):
                            continue
                        match = re.match(r'^(.+?)-(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)'
                                         r'(?:\.tar\.gz|\.zip)$', version_file.name)
                        if match:
                            result.setdefault(match.group(1), {})[
                                match.group(2)] = version_file
            elif child.is_file():
                match = re.match(r'^(.+?)-(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)'
                                 r'(?:\.tar\.gz|\.tgz|\.zip)$', child.name)
                if match:
                    result.setdefault(match.group(1), {})[
                        match.group(2)] = child
        return result

    def list_packs(self) -> list[str]:
        return sorted(self._entries())

    def versions(self, name: str) -> list[str]:
        entries = self._entries().get(name, {})
        return sorted(entries, key=lambda value: parse_version(value), reverse=True)

    def fetch(self, name: str, version: str, destination: str | Path) -> Path:
        entries = self._entries().get(name, {})
        if version not in entries:
            raise PackNotFoundError(
                f'registry {self.base} has no {name} version {version}')
        source = entries[version]
        dest = Path(destination)
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            target = dest / source.name
            shutil.copytree(source, target,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            return target
        return unpack_pack(source, dest)


class GitHubReleaseRegistry(Registry):
    """GitHub releases adapter (``owner/repo``).

    Release assets are expected to be named ``<pack>-<version>.zip`` or
    ``<pack>-<version>.tar.gz``. No network call is made until the registry is
    queried; ``GITHUB_TOKEN`` is used only if present for private releases.
    """

    API_ROOT = 'https://api.github.com'

    def __init__(self, repo: str, *, api_root: str | None = None,
                 timeout: float = 30.0):
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo or ''):
            raise PackError(f'invalid GitHub repository {repo!r}')
        self.repo = repo
        self.api_root = (api_root or self.API_ROOT).rstrip('/')
        self.timeout = timeout

    def _request(self, url: str) -> bytes:
        headers = {'Accept': 'application/vnd.github+json',
                   'User-Agent': 'qf-pack-manager'}
        token = os.environ.get('GITHUB_TOKEN')
        if token:
            headers['Authorization'] = f'Bearer {token}'
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return response.read()

    def _releases(self) -> list[dict]:
        payload = json.loads(self._request(
            f'{self.api_root}/repos/{self.repo}/releases').decode('utf-8'))
        return payload if isinstance(payload, list) else []

    def _assets(self) -> dict[str, dict[str, dict]]:
        result: dict[str, dict[str, dict]] = {}
        for release in self._releases():
            tag_version = str(release.get('tag_name') or '').lstrip('v')
            for asset in release.get('assets') or []:
                name = str(asset.get('name') or '')
                match = re.match(r'^(.+?)-(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)'
                                 r'(?:\.tar\.gz|\.tgz|\.zip)$', name)
                if not match:
                    continue
                result.setdefault(match.group(1), {})[match.group(2)] = asset
                if re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', tag_version):
                    result[match.group(1)][tag_version] = asset
        return result

    def list_packs(self) -> list[str]:
        return sorted(self._assets())

    def versions(self, name: str) -> list[str]:
        return sorted(self._assets().get(name, {}),
                      key=lambda value: parse_version(value), reverse=True)

    def fetch(self, name: str, version: str, destination: str | Path) -> Path:
        asset = self._assets().get(name, {}).get(version)
        if not asset:
            raise PackNotFoundError(
                f'release registry {self.repo} has no {name} {version}')
        url = asset.get('browser_download_url')
        if not url:
            raise PackError(f'release asset {name} {version} has no download URL')
        dest = Path(destination)
        dest.mkdir(parents=True, exist_ok=True)
        filename = str(asset.get('name') or f'{name}-{version}.zip')
        archive = dest / filename
        request = urllib.request.Request(
            url, headers={'User-Agent': 'qf-pack-manager'})
        with urllib.request.urlopen(request, timeout=30) as response, \
                archive.open('wb') as sink:
            shutil.copyfileobj(response, sink, length=1024 * 1024)
        return unpack_pack(archive, dest)


class HttpRegistry(Registry):
    """Simple HTTP registry index.

    The index at ``<base>/index.json`` is a mapping::

        {"packs": {"name": {"versions": {"1.0.0": "name-1.0.0.zip"}}}}

    Relative asset URLs are resolved against the index URL.
    """

    def __init__(self, base_url: str, *, timeout: float = 30.0):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout

    def _index(self) -> dict:
        url = f'{self.base_url}/index.json'
        request = urllib.request.Request(url, headers={'User-Agent': 'qf-pack-manager'})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = json.loads(response.read().decode('utf-8'))
        return data if isinstance(data, dict) else {}

    def list_packs(self) -> list[str]:
        return sorted((self._index().get('packs') or {}).keys())

    def versions(self, name: str) -> list[str]:
        pack = (self._index().get('packs') or {}).get(name) or {}
        return sorted((pack.get('versions') or {}).keys(),
                      key=lambda value: parse_version(value), reverse=True)

    def fetch(self, name: str, version: str, destination: str | Path) -> Path:
        pack = (self._index().get('packs') or {}).get(name) or {}
        asset = (pack.get('versions') or {}).get(version)
        if not asset:
            raise PackNotFoundError(
                f'registry {self.base_url} has no {name} {version}')
        url = urllib.parse.urljoin(f'{self.base_url}/', str(asset))
        dest = Path(destination)
        dest.mkdir(parents=True, exist_ok=True)
        filename = Path(urllib.parse.urlparse(url).path).name or f'{name}-{version}.zip'
        archive = dest / filename
        request = urllib.request.Request(url, headers={'User-Agent': 'qf-pack-manager'})
        with urllib.request.urlopen(request, timeout=self.timeout) as response, \
                archive.open('wb') as sink:
            shutil.copyfileobj(response, sink, length=1024 * 1024)
        return unpack_pack(archive, dest)


def get_registry(kind_or_location: str | Registry | None) -> Registry | None:
    if kind_or_location is None:
        return None
    if isinstance(kind_or_location, Registry):
        return kind_or_location
    value = str(kind_or_location).strip()
    if not value:
        return None
    if value.startswith('github:'):
        return GitHubReleaseRegistry(value.split(':', 1)[1])
    if value.startswith(('http://', 'https://')):
        if value.endswith('/index.json'):
            return HttpRegistry(value[:-len('/index.json')])
        return HttpRegistry(value)
    return LocalRegistry(value)


# ---------------------------------------------------------------------------
# Lockfile
# ---------------------------------------------------------------------------

def lockfile_path(root: str | Path) -> Path:
    base = Path(root)
    for rel in (LOCKFILE_REL, LEGACY_LOCKFILE_REL):
        candidate = base / rel
        if candidate.is_file():
            return candidate
    return base / LOCKFILE_REL


def read_lockfile(root: str | Path) -> dict:
    path = lockfile_path(root)
    if not path.is_file():
        return {'lockfile_version': 1, 'qf_version': QF_VERSION,
                'packs': {}, 'retired': {}}
    try:
        data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
    except yaml.YAMLError as exc:
        raise PackError(f'{path}: invalid lockfile: {exc}') from exc
    if not isinstance(data, dict):
        raise PackError(f'{path}: lockfile must be a mapping')
    packs = data.get('packs') or {}
    if not isinstance(packs, dict):
        raise PackError(f'{path}: lockfile packs must be a mapping')
    normalised = {}
    for name, entry in packs.items():
        _validate_pack_name(name, where=f'{path}: lock pack name')
        if not isinstance(entry, dict):
            raise PackError(f'{path}: lock entry {name!r} must be a mapping')
        version = entry.get('version')
        if not version:
            raise PackError(f'{path}: lock entry {name!r} is missing version')
        parse_version(str(version))
        checksum = entry.get('checksum')
        if not checksum:
            raise PackIntegrityError(
                f'{path}: lock entry {name!r} has no checksum')
        if not str(checksum).startswith('sha256:'):
            checksum = _normalise_checksum(str(checksum))
        deps = _normalise_dependencies(
            entry.get('dependencies') or {}, f'{path}:{name}')
        normalised[name] = {
            'name': name,
            'version': str(version),
            'checksum': checksum,
            'enabled': bool(entry.get('enabled', True)),
            'dependencies': deps,
        }
    retired = data.get('retired') or {}
    if not isinstance(retired, dict):
        retired = {}
    return {
        'lockfile_version': int(data.get('lockfile_version', 1)),
        'qf_version': str(data.get('qf_version') or QF_VERSION),
        'packs': dict(sorted(normalised.items())),
        'retired': dict(sorted(retired.items())),
    }


def write_lockfile(root: str | Path, lock: dict) -> Path:
    path = lockfile_path(root)
    if 'packs' not in lock and 'lockfile_version' not in lock:
        raise PackError('invalid lockfile payload')
    packs = {}
    for name in sorted((lock.get('packs') or {})):
        entry = lock['packs'][name]
        _validate_pack_name(name, where='lockfile pack name')
        version = str(entry['version'])
        parse_version(version)
        checksum = entry.get('checksum')
        if not checksum:
            raise PackError(f'lockfile entry {name!r} is missing its checksum')
        packs[name] = {
            'name': name,
            'version': version,
            'checksum': _normalise_checksum(str(checksum)),
            'enabled': bool(entry.get('enabled', True)),
            'dependencies': _normalise_dependencies(
                entry.get('dependencies') or {}, f'lockfile {name}'),
        }
    retired = {}
    for name in sorted((lock.get('retired') or {})):
        entry = lock['retired'][name]
        _validate_pack_name(name, where='lockfile retired pack name')
        retired[name] = {
            'version': str(entry.get('version', '')),
            'checksum': _normalise_checksum(str(entry.get('checksum') or '')),
            'keep_data': bool(entry.get('keep_data', True)),
        }
    data = {
        'lockfile_version': int(lock.get('lockfile_version', 1)),
        'qf_version': str(lock.get('qf_version') or QF_VERSION),
        'packs': packs,
        'retired': retired,
    }
    # sort_keys ensures deterministic output regardless of insertion order.
    text = yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=True,
                     allow_unicode=True, default_flow_style=False,
                     width=1000)
    _write_text_atomic(path, text)
    return path


def _lock_entry(info: PackInfo, checksum: str, *, enabled: bool = True) -> dict:
    return {
        'name': info.name,
        'version': info.version,
        'checksum': checksum,
        'enabled': bool(enabled),
        'dependencies': dict(sorted(info.dependencies.items())),
    }


def _update_lock(root: Path, *, add: dict[str, dict] | None = None,
                 remove: Iterable[str] = (), retired: dict | None = None,
                 replace: dict | None = None) -> Path:
    if replace is not None:
        lock = replace
    else:
        lock = read_lockfile(root)
    if add:
        for name, entry in add.items():
            lock.setdefault('packs', {})[name] = entry
            lock.setdefault('retired', {}).pop(name, None)
    for name in remove:
        lock.get('packs', {}).pop(name, None)
    if retired:
        lock.setdefault('retired', {}).update(retired)
    return write_lockfile(root, lock)


def lock_packs(root: str | Path, *, pack_dirs: Iterable[str | Path] | None = None,
               database_url: str | None = None) -> Path:
    """Write a deterministic lockfile for every discovered/installed pack.

    Existing lock entries for packs that are not present in the scanned
    directories are preserved rather than silently dropped, so a partial scan
    or a temporarily missing pack directory can never erase locked versions or
    checksums.
    """
    root = Path(root).resolve()
    paths = ([Path(p) for p in pack_dirs] if pack_dirs is not None
             else discover_pack_paths(root / 'packs'))
    if not paths:
        raise PackNotFoundError(f'no packs found under {root / "packs"}')
    old = read_lockfile(root)
    entries = dict(old.get('packs', {}))
    for path in paths:
        info = load_pack_info(path)
        errors = validate_manifest(info)
        if errors:
            raise PackValidationError('; '.join(errors))
        checksum = checksum_dir(info.pack_dir)
        old_entry = old.get('packs', {}).get(info.name)
        if old_entry and old_entry.get('version') == info.version:
            if old_entry.get('checksum') and old_entry['checksum'] != checksum:
                raise PackIntegrityError(
                    f"{info.name}: installed files changed since the lockfile "
                    f"was written (expected {old_entry['checksum']}, got {checksum})")
        enabled = old_entry.get('enabled', True) if old_entry else True
        entries[info.name] = _lock_entry(info, checksum, enabled=enabled)
    lock = old
    lock['packs'] = entries
    return write_lockfile(root, lock)


pack_lock = lock_packs


# ---------------------------------------------------------------------------
# Pack resolution
# ---------------------------------------------------------------------------

@dataclass
class Candidate:
    info: PackInfo
    source: Path
    kind: str = 'local'   # local | archive | installed | registry
    checksum: str | None = None
    temp_dir: str | None = None

    @property
    def name(self) -> str:
        return self.info.name

    @property
    def version(self) -> str:
        return self.info.version

    def ensure_checksum(self) -> str:
        if self.checksum is None:
            self.checksum = checksum_dir(self.info.pack_dir)
        return self.checksum


def _safe_child(base: Path, name: str) -> Path:
    _validate_pack_name(name)
    root = base.resolve()
    child = (root / name).resolve()
    if child.parent != root:
        raise PackError(f'unsafe pack path for name {name!r}')
    return child


def _fetch_remote(source: str, dest: Path) -> Path:
    parsed = urllib.parse.urlparse(source)
    filename = Path(parsed.path).name or 'pack.zip'
    if not filename.endswith(('.zip', '.tar.gz', '.tgz', '.tar')):
        filename = 'pack.zip'
    archive = dest / filename
    request = urllib.request.Request(source, headers={'User-Agent': 'qf-pack-manager'})
    with urllib.request.urlopen(request, timeout=30) as response:
        if getattr(response, 'status', 200) >= 400:
            raise PackError(f'failed to download pack from {source}')
        with archive.open('wb') as sink:
            shutil.copyfileobj(response, sink, length=1024 * 1024)
    return archive


def _prepare_source(source: str | Path, temp_root: Path, *,
                    registry: Registry | None = None,
                    name: str | None = None,
                    version: str | None = None,
                    signing_key: str | None = None,
                    checksum: str | None = None) -> tuple[Candidate, Path | None]:
    """Resolve a local path, archive or URL into a Candidate.

    Returns ``(candidate, extraction_base)`` where extraction_base is a temp
    directory that must be cleaned by the caller.
    """
    text = str(source)
    reported_source = source
    # Registry lookup by name (when source is not an existing path).
    if not Path(text).exists() and registry is not None and not text.startswith(('http://', 'https://', 'file://', 'github:')):
        available = registry.versions(text)
        if not available:
            raise PackNotFoundError(f'pack {text!r} not found in registry')
        if version is None:
            resolved_version = available[0]
        elif version in available:
            resolved_version = version
        else:
            matching = [v for v in available if satisfies(v, str(version))]
            if not matching:
                raise PackNotFoundError(
                    f'pack {text!r} has no version matching {version!r} '
                    f'in registry (available: {", ".join(available)})')
            resolved_version = matching[0]
        fetched = registry.fetch(text, resolved_version, temp_root)
        candidate, base = _prepare_source(fetched, temp_root, registry=None,
                                          signing_key=signing_key,
                                          checksum=checksum)
        candidate.kind = 'registry'
        return candidate, base
    if text.startswith('github:'):
        registry = get_registry(text)
        if registry is None:
            raise PackNotFoundError(f'invalid github source {text!r}')
        pack_name = name or registry.list_packs()[0] if registry.list_packs() else None
        if not pack_name:
            raise PackNotFoundError(f'no packs in {text}')
        versions = registry.versions(pack_name)
        if not versions:
            raise PackNotFoundError(f'pack {pack_name!r} not in {text}')
        chosen = version or versions[0]
        fetched = registry.fetch(pack_name, chosen, temp_root)
        candidate, base = _prepare_source(fetched, temp_root, registry=None,
                                          signing_key=signing_key,
                                          checksum=checksum)
        candidate.kind = 'registry'
        return candidate, base
    if text.startswith(('http://', 'https://', 'file://')):
        if text.startswith('file://'):
            local = Path(urllib.parse.unquote(urllib.parse.urlparse(text).path))
            if local.is_dir():
                source = local
            else:
                source = local
        else:
            archive = _fetch_remote(text, temp_root)
            source = archive

    path = Path(source)
    if path.is_dir():
        info = load_pack_info(path)
        errors = validate_manifest(info)
        if errors:
            raise PackValidationError(
                f'{path}: ' + '; '.join(errors))
        candidate = Candidate(info=info, source=path.resolve(), kind='local')
        return candidate, None
    if path.is_file():
        if path.name.endswith(('.yaml', '.yml')):
            pack_dir = _pack_dir_for_manifest(path)
            info = parse_manifest(_read_yaml(path), pack_dir, path)
            errors = validate_manifest(info)
            if errors:
                raise PackValidationError(f'{path}: ' + '; '.join(errors))
            return Candidate(info=info, source=pack_dir.resolve(), kind='local'), None
        extract_dir = Path(tempfile.mkdtemp(prefix='unpack-', dir=str(temp_root)))
        pack_root = unpack_pack(path, extract_dir,
                                checksum=checksum, signing_key=signing_key)
        info = load_pack_info(pack_root)
        errors = validate_manifest(info)
        if errors:
            raise PackValidationError(f'{path}: ' + '; '.join(errors))
        return Candidate(info=info, source=pack_root, kind='archive',
                         temp_dir=str(extract_dir)), expanduser_temp(extract_dir)
    raise PackNotFoundError(f'pack source not found: {reported_source}')


def expanduser_temp(path: Path) -> Path:
    return path


class PackResolver:
    """Resolve a pack and its transitive dependencies before installation."""

    def __init__(self, root: str | Path, *,
                 registry: Registry | None = None,
                 installed: dict[str, PackInfo] | None = None):
        self.root = Path(root).resolve()
        self.registry = registry
        self.candidates: dict[str, dict[str, Candidate]] = {}
        self.preferred: dict[str, Candidate] = {}
        self.installed: dict[str, PackInfo] = installed if installed is not None else {
            info.name: info for info in _installed_infos(self.root)
        }
        for info in self.installed.values():
            self.add_candidate(Candidate(info=info, source=info.pack_dir,
                                         kind='installed'))
        # Bundled packs shipped with the QF distribution are available to
        # satisfy dependencies of imported/remote packs even when the target
        # is a fresh directory.
        repo_packs = Path(__file__).resolve().parents[2] / 'packs'
        if repo_packs.is_dir() and repo_packs.resolve() != (self.root / 'packs').resolve():
            for path in discover_pack_paths(repo_packs):
                try:
                    info = load_pack_info(path)
                except PackError:
                    continue
                if info.name not in self.candidates or info.version not in self.candidates[info.name]:
                    self.add_candidate(Candidate(info=info, source=path.resolve(),
                                                 kind='bundled'))

    def add_candidate(self, candidate: Candidate) -> None:
        self.candidates.setdefault(candidate.name, {})[candidate.version] = candidate

    def add_siblings(self, source_dir: Path) -> None:
        parent = source_dir.parent
        for path in discover_pack_paths(parent):
            if path.resolve() == source_dir.resolve():
                continue
            try:
                info = load_pack_info(path)
            except PackError:
                continue
            self.add_candidate(Candidate(info=info, source=path.resolve(),
                                         kind='sibling'))

    def add_registry(self, name: str, constraint: str) -> None:
        if self.registry is None:
            return
        for version in self.registry.versions(name):
            if not satisfies(version, constraint):
                continue
            if version in self.candidates.get(name, {}):
                continue
            # Fetch lazily into a private temp dir during resolution.
            temp = Path(tempfile.mkdtemp(prefix='qf-reg-'))
            try:
                fetched = self.registry.fetch(name, version, temp)
                self.add_candidate(Candidate(info=load_pack_info(fetched),
                                             source=fetched,
                                             kind='registry',
                                             temp_dir=str(temp)))
            except PackError:
                shutil.rmtree(temp, ignore_errors=True)
                raise

    def _versions(self, name: str) -> list[str]:
        return sorted(self.candidates.get(name, {}),
                      key=lambda value: parse_version(value), reverse=True)

    def resolve(self, roots: list[tuple[str, str, Candidate | None]],
                *, allow_missing_installed: bool = False) -> list[Candidate]:
        """Return selected candidates in dependencies-first order.

        Each root tuple is ``(name, constraint, preferred_candidate)``.
        """
        constraints: dict[str, list[tuple[str, str]]] = {}
        selected: dict[str, Candidate] = {}
        parents: dict[str, set[str]] = {}
        for name, constraint, _preferred in roots:
            constraints.setdefault(name, []).append((constraint, 'requested'))

        # Add registry candidates for any constraint not already resolvable.
        for name, constraint, preferred in roots:
            if self.registry is not None:
                if not any(satisfies(v, constraint)
                           for v in self.candidates.get(name, {})):
                    self.add_registry(name, '*')
            if name not in self.candidates and not allow_missing_installed:
                raise PackNotFoundError(f'pack {name!r} not found')

        # Track preferred explicit candidates.
        for name, _constraint, preferred in roots:
            if preferred is not None:
                self.add_candidate(preferred)
                self.preferred[name] = preferred

        processed_edges = set()
        max_iterations = 1000
        for _ in range(max_iterations):
            changed = False
            # Ensure every constrained pack has a selected candidate satisfying
            # all current constraints.
            for name in sorted(constraints):
                available = self.candidates.get(name, {})
                def _satisfies_all(version):
                    return all(satisfies(version, constraint)
                               for constraint, _parent in constraints[name])
                if self.registry is not None and not any(
                        _satisfies_all(version) for version in available):
                    self.add_registry(name, '*')
                    available = self.candidates.get(name, {})
                if not available:
                    details = ', '.join(
                        f'{constraint} (required by {parent})'
                        for constraint, parent in constraints[name])
                    raise PackDependencyError(
                        f'pack {name!r} is not available; requirements: {details}')
                preferred = self.preferred.get(name)
                valid = []
                for version, candidate in available.items():
                    if all(satisfies(version, constraint)
                           for constraint, _parent in constraints[name]):
                        valid.append(candidate)
                if preferred is not None:
                    preferred_valid = [
                        c for c in valid
                        if c.version == preferred.version and
                        c.source.resolve() == preferred.source.resolve()
                    ]
                    if not preferred_valid:
                        details = ', '.join(
                            f'{constraint} (required by {parent})'
                            for constraint, parent in constraints[name])
                        raise PackConflictError(
                            f'pack {name!r} {preferred.version} from '
                            f'{preferred.source} conflicts with requirements: {details}')
                    valid = preferred_valid
                if not valid:
                    details = ', '.join(
                        f'{constraint} (required by {parent})'
                        for constraint, parent in constraints[name])
                    versions = ', '.join(self._versions(name)) or 'none'
                    raise PackConflictError(
                        f'no version of pack {name!r} satisfies all requirements: '
                        f'{details}; available versions: {versions}')
                # Prefer an already-installed candidate if it satisfies unless
                # this pack was explicitly requested or preferred.
                installed = self.installed.get(name)
                chosen = None
                if installed is not None and name not in self.preferred:
                    for candidate in valid:
                        if (candidate.kind == 'installed' and
                                candidate.version == installed.version):
                            chosen = candidate
                            break
                if chosen is None:
                    chosen = max(valid, key=lambda c: parse_version(c.version))
                previous = selected.get(name)
                if previous is None or previous.version != chosen.version or previous.source != chosen.source:
                    selected[name] = chosen
                    changed = True
                    # Check self-dependency / cycles.
                    for dep, dep_constraint in chosen.info.dependencies.items():
                        if dep == name:
                            raise PackConflictError(
                                f'pack {name!r} depends on itself')
                        constraints.setdefault(dep, []).append((dep_constraint, name))
                        parents.setdefault(dep, set()).add(name)
                        if self.registry is not None:
                            dep_constraints = [c for c, _p in constraints[dep]]
                            if not any(
                                    all(satisfies(v, c) for c in dep_constraints)
                                    for v in self.candidates.get(dep, {})):
                                self.add_registry(dep, '*')
            # Check compatibility with QF version for all selected packs.
            for candidate in selected.values():
                if not satisfies(QF_VERSION, candidate.info.compat_qf):
                    raise PackConflictError(
                        f"pack {candidate.name!r} {candidate.version} requires "
                        f"QF {candidate.info.compat_qf}; this QF is {QF_VERSION}")
            if not changed:
                break
        else:
            raise PackConflictError('dependency resolution did not converge')

        # Cycle detection.
        def visit(name: str, stack: list[str]):
            if name in stack:
                cycle = ' -> '.join(stack + [name])
                raise PackConflictError(f'cyclic pack dependency: {cycle}')
            for dep in selected[name].info.dependencies:
                visit(dep, stack + [name])

        for name in sorted(selected):
            visit(name, [])

        # Topological order: dependencies before dependents.
        ordered: list[Candidate] = []
        seen = set()

        def emit(name: str):
            if name in seen:
                return
            for dep in sorted(selected[name].info.dependencies):
                emit(dep)
            seen.add(name)
            ordered.append(selected[name])

        for name in sorted(selected):
            emit(name)
        return ordered

# ---------------------------------------------------------------------------
# Installed pack discovery / runtime state
# ---------------------------------------------------------------------------

def _installed_infos(root: str | Path) -> list[PackInfo]:
    packs_dir = Path(root) / 'packs'
    if not packs_dir.is_dir():
        return []
    infos = []
    for child in sorted(packs_dir.iterdir()):
        if not child.is_dir() or child.name.startswith('.'):
            continue
        if _manifest_path_for_dir(child) is None:
            continue
        try:
            infos.append(load_pack_info(child))
        except PackError:
            continue
    return infos


def list_packs(root: str | Path) -> list[dict]:
    """List installed packs with lockfile state and validation summary."""
    root = Path(root).resolve()
    lock = read_lockfile(root)
    result = []
    for info in _installed_infos(root):
        entry = lock.get('packs', {}).get(info.name)
        checksum = checksum_dir(info.pack_dir)
        result.append({
            'name': info.name,
            'version': info.version,
            'description': info.description,
            'path': str(info.pack_dir),
            'checksum': checksum,
            'locked': bool(entry),
            'lock_version': entry.get('version') if entry else None,
            'lock_checksum': entry.get('checksum') if entry else None,
            'enabled': entry.get('enabled', True) if entry else True,
            'dependencies': dict(info.dependencies),
            'valid': not validate_manifest(info),
        })
    return result


def installed_pack(root: str | Path, name: str) -> PackInfo:
    _validate_pack_name(name)
    path = _safe_child(Path(root) / 'packs', name)
    if not path.is_dir() or _manifest_path_for_dir(path) is None:
        raise PackNotFoundError(f'pack {name!r} is not installed under {root}')
    return load_pack_info(path)


def is_pack_enabled(name: str, root: str | Path | None = None) -> bool:
    _validate_pack_name(name)
    base = Path(root).resolve() if root is not None else runtime_root()
    lock = read_lockfile(base)
    entry = lock.get('packs', {}).get(name)
    if entry is None:
        return True
    return bool(entry.get('enabled', True))


def runtime_root() -> Path:
    """Project root used for lockfile/runtime pack state.

    ``QF_ROOT`` wins. Otherwise derive candidate roots from the existing QF
    environment variables (``QF_APP_DIR``, ``QF_DB_DIR``, ``QF_PAGES_DIR``) and
    prefer one that actually contains a pack lockfile.
    """
    env = os.environ.get('QF_ROOT')
    if env:
        return Path(env).resolve()
    candidates: list[Path] = []
    for key in ('QF_APP_DIR', 'QF_DB_DIR', 'QF_PAGES_DIR'):
        value = os.environ.get(key)
        if not value:
            continue
        first = value.replace(os.pathsep, ',').split(',')[0].strip()
        if not first:
            continue
        path = Path(first).resolve()
        for candidate in (path, path.parent, path.parent.parent):
            if candidate not in candidates:
                candidates.append(candidate)
    for candidate in candidates:
        if ((candidate / LOCKFILE_REL).is_file()
                or (candidate / LEGACY_LOCKFILE_REL).is_file()):
            return candidate
    return Path.cwd().resolve()


def enabled_pack_names(root: str | Path | None = None) -> list[str]:
    base = Path(root).resolve() if root is not None else runtime_root()
    lock = read_lockfile(base)
    return sorted(name for name, entry in lock.get('packs', {}).items()
                  if entry.get('enabled', True))


def _locked_enabled_infos(root: Path) -> list[PackInfo]:
    """Installed packs explicitly enabled in the project's lockfile."""
    lock = read_lockfile(root)
    enabled_names = {name for name, entry in lock.get('packs', {}).items()
                     if entry.get('enabled', True)}
    if not enabled_names:
        return []
    return [info for info in _installed_infos(root)
            if info.name in enabled_names]


def enabled_pack_page_dirs(root: str | Path | None = None) -> list[Path]:
    base = Path(root).resolve() if root is not None else runtime_root()
    dirs: list[Path] = []
    for info in _locked_enabled_infos(base):
        for path in _resolve_asset_files(info.pack_dir, info, 'pages'):
            directory = path if path.is_dir() else path.parent
            if directory not in dirs:
                dirs.append(directory)
        # Conventional pages directory, even if pages were not listed in the
        # manifest explicitly.
        conventional = info.pack_dir / 'pages'
        if conventional.is_dir() and conventional not in dirs:
            dirs.append(conventional)
    return dirs


def disabled_pack_page_keys(root: str | Path | None = None) -> set[str]:
    """Page keys owned by installed packs disabled in the lockfile."""
    base = Path(root).resolve() if root is not None else runtime_root()
    lock = read_lockfile(base)
    disabled = {name for name, entry in lock.get('packs', {}).items()
                if not entry.get('enabled', True)}
    if not disabled:
        return set()
    keys: set[str] = set()
    for info in _installed_infos(base):
        if info.name not in disabled:
            continue
        keys.update(_owned_inventory(info)['pages'])
    return keys


def enabled_pack_table_files(root: str | Path | None = None) -> list[tuple[str, Path]]:
    base = Path(root).resolve() if root is not None else runtime_root()
    files: list[tuple[str, Path]] = []
    for info in _locked_enabled_infos(base):
        for path in _resolve_asset_files(info.pack_dir, info, 'tables'):
            files.append((info.name, path))
    return files


def enabled_pack_migrations(root: str | Path | None = None) -> list[tuple[str, Path]]:
    base = Path(root).resolve() if root is not None else runtime_root()
    files: list[tuple[str, Path]] = []
    for info in _locked_enabled_infos(base):
        for path in _resolve_asset_files(info.pack_dir, info, 'migrations'):
            files.append((info.name, path))
    return files


def apply_installed_packs(root: str | Path | None = None,
                          database_url: str | None = None,
                          *, allow_destructive: bool = False) -> dict:
    """Apply migrations and seeds for every enabled locked-in pack."""
    base = Path(root).resolve() if root is not None else runtime_root()
    url = database_url or _default_database_url(base)
    report = {}
    for info in _locked_enabled_infos(base):
        report[info.name] = _apply_pack_db(
            base, info, url, allow_destructive=allow_destructive)
    return report


# ---------------------------------------------------------------------------
# Database migration/seed application
# ---------------------------------------------------------------------------

def _sqlite_path(database_url: str) -> Path | None:
    if not database_url:
        return None
    if database_url.startswith('sqlite:////'):
        return Path('/' + database_url[len('sqlite:////'):].split('?', 1)[0])
    if database_url.startswith('sqlite:///'):
        return Path(database_url[len('sqlite:///'):].split('?', 1)[0])
    if database_url.startswith('sqlite://'):
        raw = database_url[len('sqlite://'):].split('?', 1)[0]
        return Path(raw) if raw else None
    return None


def _default_database_url(root: str | Path) -> str:
    """Choose the project database for pack migrations/seeds.

    Explicit ``database_url`` always wins. Ambient non-SQLite ``DATABASE_URL``
    values are ignored here so a pack command against a fresh project directory
    never mutates an unrelated service database; users with PostgreSQL pass
    ``--database-url`` explicitly.
    """
    env = os.environ.get('DATABASE_URL')
    if env and env.startswith('sqlite'):
        return env
    root = Path(root)
    if (root / 'app.db').is_file():
        return f'sqlite:///{root / "app.db"}'
    return f'sqlite:///{root / "instance" / "hms.db"}'


class _DbSnapshot:
    """Best-effort SQLite snapshot so failed installs leave no DB mutation."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        self.path = _sqlite_path(database_url)
        self.temp_dir: Path | None = None
        self.backup: Path | None = None
        self.existed = False

    def take(self) -> None:
        if not self.path:
            return
        self.existed = self.path.is_file()
        if self.existed:
            self.temp_dir = Path(tempfile.mkdtemp(prefix='qf-db-snap-'))
            self.backup = self.temp_dir / 'db.sqlite'
            shutil.copy2(self.path, self.backup)
            for suffix in ('-wal', '-shm'):
                side = Path(str(self.path) + suffix)
                if side.is_file():
                    shutil.copy2(side, self.temp_dir / f'db.sqlite{suffix}')

    def restore(self) -> None:
        if not self.path:
            return
        for side in [self.path, Path(str(self.path) + '-wal'),
                     Path(str(self.path) + '-shm')]:
            try:
                side.unlink(missing_ok=True)
            except OSError:
                pass
        if self.existed and self.backup and self.backup.is_file():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.backup, self.path)
            for suffix in ('-wal', '-shm'):
                side_backup = self.temp_dir / f'db.sqlite{suffix}' if self.temp_dir else None
                if side_backup and side_backup.is_file():
                    shutil.copy2(side_backup, Path(str(self.path) + suffix))
        # else: DB did not exist before; removing the file undoes creation.
        self.dispose()

    def dispose(self) -> None:
        if self.temp_dir:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
            self.temp_dir = None
            self.backup = None


def _pack_table_specs(info: PackInfo) -> dict:
    """Load table specs declared by a pack (local or bundled host assets)."""
    from hms.services import qf_schema
    files = _resolve_asset_files(info.pack_dir, info, 'tables')
    specs = {}
    for path in files:
        try:
            data = _read_yaml(path)
        except PackError:
            continue
        if not isinstance(data, dict):
            continue
        raw_tables = data.get('tables') or {}
        if not isinstance(raw_tables, dict):
            continue
        version = int(data.get('version', 1) or 1)
        for raw_name, raw_spec in raw_tables.items():
            name = str(raw_name)
            if not isinstance(raw_spec, dict):
                continue
            try:
                parsed = qf_schema._parse_table(name, raw_spec, str(path), version)
            except Exception as exc:
                raise PackManifestError(
                    f'{info.name}: invalid table {name!r} in {path}: {exc}') from exc
            if name in specs:
                raise PackManifestError(
                    f'{info.name}: duplicate table {name!r} in pack tables')
            specs[name] = parsed
    # A single pack may reference tables owned by dependencies or the host
    # application. Drop unresolved FK edges for standalone schema creation;
    # the runtime schema merge keeps them when the target table exists.
    known = set(specs)
    for spec in specs.values():
        spec.foreign_keys = [
            fk for fk in spec.foreign_keys if fk.target_table in known
        ]
    return specs


def _target_schema_for(root: Path, pack_schema: dict) -> dict:
    from hms.services import qf_schema
    # Existing target schema (qf/db or environment) if available; never fatal.
    working = {}
    try:
        db_dir = os.environ.get('QF_DB_DIR')
        manifest = None
        if db_dir and (Path(db_dir) / 'manifest.yaml').is_file():
            manifest = Path(db_dir) / 'manifest.yaml'
        elif (root / 'qf' / 'db' / 'manifest.yaml').is_file():
            manifest = root / 'qf' / 'db' / 'manifest.yaml'
        if manifest is not None:
            working = qf_schema.load_schema(manifest)
    except Exception:
        working = {}
    working = dict(working)
    working.update(pack_schema)
    return working


def _collect_migration_files(info: PackInfo) -> list[Path]:
    files = []
    for path in _resolve_asset_files(info.pack_dir, info, 'migrations'):
        if path.is_dir():
            files.extend(sorted(p for p in path.glob('*.yaml')))
        elif path.is_file():
            files.append(path)
    unique = []
    seen = set()
    for path in files:
        key = str(path.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _pack_migration_checksums(files: list[Path]) -> dict[str, str]:
    result = {}
    for path in files:
        try:
            data = _read_yaml(path)
            mid = data.get('id') if isinstance(data, dict) else None
        except PackError:
            mid = None
        if mid:
            result[str(mid)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _apply_pack_db(root: Path, info: PackInfo, database_url: str,
                   *, allow_destructive: bool = False) -> dict:
    result = {'migrations': [], 'seeds': []}
    table_specs = _pack_table_specs(info)
    migration_files = _collect_migration_files(info)
    seed_files = []
    for path in _resolve_asset_files(info.pack_dir, info, 'seeds'):
        if path.is_dir():
            seed_files.extend(sorted(p for p in path.rglob('*')
                                     if p.is_file() and p.suffix in ('.yaml', '.yml')))
        elif path.is_file():
            seed_files.append(path)
    if not table_specs and not migration_files and not seed_files:
        return result

    from sqlalchemy import create_engine, text
    from hms.services import qf_schema, qf_migrations

    sqlite_path = _sqlite_path(database_url)
    if sqlite_path is not None:
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(database_url, future=True)
    try:
        if table_specs:
            try:
                qf_schema.ensure_schema(engine, table_specs)
            except Exception as exc:
                raise PackError(
                    f'{info.name}: could not create pack tables: {exc}') from exc
        working = _target_schema_for(root, table_specs)

        # Ensure the pack migration ledger exists.
        with engine.begin() as connection:
            connection.execute(text(
                'CREATE TABLE IF NOT EXISTS qf_pack_migrations ('
                'pack VARCHAR(100) NOT NULL, '
                'migration_id VARCHAR(200) NOT NULL, '
                'checksum VARCHAR(100), '
                'applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
                'PRIMARY KEY (pack, migration_id))'))
        if migration_files:
            tmp_dir = Path(tempfile.mkdtemp(prefix='qf-pack-mig-'))
            try:
                # qf_migrations requires contiguous ids from 0001 per directory.
                for path in migration_files:
                    shutil.copyfile(path, tmp_dir / path.name)
                migrations = qf_migrations.load_migrations(tmp_dir)
            except Exception as exc:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                raise PackManifestError(
                    f'{info.name}: invalid pack migrations: {exc}') from exc
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            checksums = _pack_migration_checksums(migration_files)
            with engine.connect() as connection:
                applied_rows = connection.execute(text(
                    'SELECT migration_id, checksum FROM qf_pack_migrations '
                    'WHERE pack = :pack'), {'pack': info.name}).fetchall()
            applied = {row[0]: row[1] for row in applied_rows}
            registry = dict(working)
            for migration in migrations:
                stored = applied.get(migration.id)
                if stored is not None:
                    expected = checksums.get(migration.id)
                    if expected and stored and expected != stored:
                        raise PackIntegrityError(
                            f'{info.name}: applied migration {migration.id} '
                            'was modified; publish a new migration instead')
                    continue
                if migration.destructive and not allow_destructive:
                    raise PackError(
                        f'{info.name}: migration {migration.id} is destructive; '
                        'pass allow_destructive=True to apply it')
                try:
                    candidate = qf_migrations.target_schema(
                        working, migration, registry)
                    ensured = qf_schema.ensure_schema(engine, candidate)
                    migrated = qf_schema.auto_migrate(
                        engine, candidate, allow_destructive=allow_destructive)
                except Exception as exc:
                    raise PackError(
                        f'{info.name}: migration {migration.id} failed: {exc}') from exc
                with engine.begin() as connection:
                    connection.execute(text(
                        'INSERT INTO qf_pack_migrations (pack, migration_id, checksum) '
                        'VALUES (:pack, :mid, :checksum)'),
                        {'pack': info.name, 'mid': migration.id,
                         'checksum': checksums.get(migration.id)})
                working = candidate
                result['migrations'].append(migration.id)

        if seed_files:
            from sqlalchemy import inspect
            inspector = inspect(engine)
            existing_tables = set(inspector.get_table_names())
            # Let direct table references resolve model class names too.
            for path in seed_files:
                try:
                    data = _read_yaml(path)
                except PackError as exc:
                    raise PackManifestError(f'{path}: {exc}') from exc
                blocks = []
                if isinstance(data, dict):
                    if 'rows' in data:
                        blocks = [data]
                    elif isinstance(data.get('seeds'), list):
                        blocks = data['seeds']
                    elif isinstance(data.get('tables'), dict):
                        blocks = [{'table': table, 'rows': rows}
                                  for table, rows in data['tables'].items()]
                    else:
                        # Mapping table -> rows list.
                        blocks = [{'table': table, 'rows': rows}
                                  for table, rows in data.items()
                                  if isinstance(rows, list)]
                elif isinstance(data, list):
                    blocks = data
                if not blocks:
                    raise PackManifestError(f'{path}: seed file has no rows')
                for block in blocks:
                    if not isinstance(block, dict):
                        raise PackManifestError(f'{path}: invalid seed block')
                    table = (block.get('table') or block.get('model')
                             or block.get('entity'))
                    if not table:
                        raise PackManifestError(f'{path}: seed block needs table/model')
                    table = _resolve_seed_table(str(table), existing_tables)
                    if table not in existing_tables:
                        raise PackManifestError(
                            f'{path}: seed table {table!r} does not exist')
                    rows = block.get('rows')
                    if not isinstance(rows, list) or not rows:
                        raise PackManifestError(
                            f'{path}: seed table {table!r} needs a rows list')
                    columns = {col['name'] for col in inspector.get_columns(table)}
                    unique = block.get('unique') or block.get('keys')
                    inserted = _apply_seed_rows(
                        engine, table, columns, rows, unique)
                    result['seeds'].append({'table': table,
                                            'inserted': inserted,
                                            'source': path.name})
    finally:
        engine.dispose()
    return result


def _resolve_seed_table(name: str, existing: set[str]) -> str:
    if name in existing:
        return name
    # CamelCase -> snake_case fallback (Items -> items).
    snake = re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()
    if snake in existing:
        return snake
    return name


def _clean_sql_value(value):
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return value


def _apply_seed_rows(engine, table: str, columns: set[str], rows: list[dict],
                     unique=None) -> int:
    from sqlalchemy import text
    inserted = 0
    safe_table = table if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', table) else None
    if not safe_table:
        raise PackManifestError(f'invalid seed table name {table!r}')
    with engine.begin() as connection:
        for row in rows:
            if not isinstance(row, dict) or not row:
                raise PackManifestError(f'seed row for {table} must be a non-empty mapping')
            for key in row:
                if key not in columns:
                    raise PackManifestError(
                        f'seed row for {table} references unknown column {key!r}')
            match_keys = list(unique) if unique else [
                key for key in row if key != 'id']
            for key in match_keys:
                if key not in columns:
                    raise PackManifestError(
                        f'seed unique key {key!r} is not a column of {table}')
            where = ' AND '.join(f'"{key}" = :{key}' for key in match_keys)
            params = {key: _clean_sql_value(row[key]) for key in row}
            exists = connection.execute(
                text(f'SELECT 1 FROM "{safe_table}" WHERE {where} LIMIT 1'),
                {key: _clean_sql_value(row[key]) for key in match_keys}).first()
            if exists:
                continue
            columns_sql = ', '.join(f'"{key}"' for key in row)
            values_sql = ', '.join(f':{key}' for key in row)
            connection.execute(
                text(f'INSERT INTO "{safe_table}" ({columns_sql}) VALUES ({values_sql})'),
                params)
            inserted += 1
    return inserted


# ---------------------------------------------------------------------------
# Page/data reference scanning for safe disable/remove
# ---------------------------------------------------------------------------

def _owned_inventory(info: PackInfo) -> dict:
    tokens = {info.name, f'packs.{info.name}'}
    pages = []
    for path in _resolve_asset_files(info.pack_dir, info, 'pages'):
        try:
            data = _read_yaml(path)
        except PackError:
            continue
        if not isinstance(data, dict):
            continue
        if data.get('key'):
            pages.append(str(data['key']))
        for key in ('queries', 'commands', 'actions'):
            mapping = data.get(key)
            if isinstance(mapping, dict):
                for name in mapping:
                    tokens.add(str(name))
        for view_name, view in (data.get('views') or {}).items():
            tokens.add(str(view_name))
            if isinstance(view, dict):
                query = view.get('query')
                if isinstance(query, str):
                    tokens.add(query)
        for name in (data.get('queries') or {}):
            tokens.add(str(name))
        for name in (data.get('commands') or {}):
            tokens.add(str(name))
        for name in (data.get('actions') or {}):
            tokens.add(str(name))
    tables = []
    for path in _resolve_asset_files(info.pack_dir, info, 'tables'):
        try:
            data = _read_yaml(path)
        except PackError:
            continue
        if isinstance(data, dict):
            for name in (data.get('tables') or {}):
                table_name = str(name)
                tables.append(table_name)
                tokens.add(table_name)
                tokens.add(''.join(part.capitalize()
                                   for part in table_name.split('_') if part))
    for key in ('queries', 'commands', 'services'):
        for entry in getattr(info, key):
            name = _entry_name(entry)
            if name:
                tokens.add(name)
    for entry in info.pages:
        name = _entry_name(entry)
        if name and name.endswith(('.yaml', '.yml')):
            name = Path(name).stem
        if name:
            tokens.add(name)
    for key in pages:
        tokens.add(key)
    # Remove overly generic tokens.
    tokens.discard('')
    tokens.discard('.')
    return {'tokens': sorted(tokens), 'tables': sorted(set(tables)),
            'pages': sorted(set(pages))}


def _scan_scalar_refs(node, tokens: set[str], pack_name: str) -> bool:
    if isinstance(node, str):
        if node in tokens:
            return True
        if any(token and len(token) > 2 and token in node
               for token in tokens if token in (pack_name, f'packs.{pack_name}')):
            return True
        if f'packs.{pack_name}' in node or f'pack:{pack_name}' in node:
            return True
        if node.startswith('packs.') and node.split('.', 1)[1] == pack_name:
            return True
        return False
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str):
                # Bare structural keys such as ``items:`` are not references;
                # only dotted definition names (queries/commands/page keys) are.
                if key in tokens and '.' in key:
                    return True
                if key == pack_name or key == f'packs.{pack_name}':
                    return True
                if key == 'pack' and value == pack_name:
                    return True
            if _scan_scalar_refs(value, tokens, pack_name):
                return True
        return False
    if isinstance(node, list):
        return any(_scan_scalar_refs(item, tokens, pack_name) for item in node)
    return False


def scan_pack_references(root: str | Path, info: PackInfo) -> list[str]:
    """Return project files that still reference the pack or its definitions."""
    root = Path(root).resolve()
    inventory = _owned_inventory(info)
    tokens = set(inventory['tokens']) | {info.name, f'packs.{info.name}'}
    # Only explicit table/page names in pages/services can create false
    # positives for very short names; keep tokens that are reasonably specific.
    candidate_dirs = [root / 'pages', root / 'qf' / 'pages',
                      root / 'qf' / 'db',
                      root / 'packs' / info.name]
    # Scan pages of OTHER installed packs too (cross-pack references without a
    # declared dependency are still unsafe to break).
    for other in _installed_infos(root):
        if other.name != info.name:
            candidate_dirs.append(other.pack_dir / 'pages')
    if (root / 'hms' / 'pages' / 'definitions').is_dir() and root == Path(__file__).resolve().parents[2]:
        candidate_dirs.append(root / 'hms' / 'pages' / 'definitions')
    files: list[Path] = []
    for directory in candidate_dirs:
        if directory.is_dir():
            files.extend(sorted(p for p in directory.rglob('*')
                                if p.is_file() and p.suffix in ('.yaml', '.yml')))
    for single in (root / 'navigation.yaml', root / 'app.yaml',
                   root / 'qf' / 'navigation.yaml', root / 'qf' / 'app.yaml'):
        if single.is_file():
            files.append(single)
    services_dir = root / 'qf' / 'services'
    if services_dir.is_dir():
        files.extend(sorted(p for p in services_dir.rglob('*')
                            if p.is_file() and p.suffix in ('.yaml', '.yml')))
    pack_root = (root / 'packs' / info.name).resolve()
    references = []
    for path in files:
        try:
            resolved = path.resolve()
            if resolved == pack_root or pack_root in resolved.parents:
                continue
        except OSError:
            continue
        try:
            data = _read_yaml(path)
        except PackError:
            continue
        if _scan_scalar_refs(data, tokens, info.name):
            try:
                references.append(str(path.relative_to(root)))
            except ValueError:
                references.append(str(path))
    return sorted(set(references))


def _database_candidates(root: Path, database_url: str | None = None) -> list[tuple[str, Path]]:
    candidates: list[tuple[str, Path]] = []
    seen = set()
    if database_url:
        path = _sqlite_path(database_url)
        if path and path.is_file():
            candidates.append((database_url, path))
            seen.add(str(path.resolve()))
    for path in [root / 'app.db', root / 'hms.db',
                 root / 'instance' / 'hms.db', root / 'instance' / 'app.db']:
        if path.is_file():
            key = str(path.resolve())
            if key not in seen:
                seen.add(key)
                candidates.append((f'sqlite:///{path}', path))
    for directory in (root / 'instance', root):
        if directory.is_dir():
            for path in sorted(directory.glob('*.db')):
                key = str(path.resolve())
                if key not in seen and path.is_file():
                    seen.add(key)
                    candidates.append((f'sqlite:///{path}', path))
    return candidates


def scan_pack_data(root: str | Path, info: PackInfo, *,
                   database_url: str | None = None) -> list[dict]:
    """Find pack-owned tables containing data in the project's databases."""
    root = Path(root).resolve()
    inventory = _owned_inventory(info)
    tables = set(inventory['tables'])
    if not tables:
        return []
    found = []
    for url, path in _database_candidates(root, database_url):
        try:
            connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        try:
            present = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            for table in sorted(tables & present):
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', table):
                    continue
                count = connection.execute(
                    f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                if count:
                    found.append({'database': str(path),
                                  'table': table,
                                  'rows': int(count)})
        except sqlite3.Error:
            continue
        finally:
            connection.close()
    if database_url and _sqlite_path(database_url) is None:
        from sqlalchemy import create_engine, inspect, text
        engine = create_engine(database_url, future=True)
        try:
            inspector = inspect(engine)
            present = set(inspector.get_table_names())
            for table in sorted(tables & present):
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', table):
                    continue
                with engine.connect() as connection:
                    count = connection.execute(
                        text(f'SELECT COUNT(*) FROM "{table}"')).scalar() or 0
                if count:
                    found.append({'database': database_url,
                                  'table': table, 'rows': int(count)})
        except Exception:
            pass
        finally:
            engine.dispose()
    return found


def _dependent_packs(root: Path, name: str) -> list[str]:
    dependents = []
    for info in _installed_infos(root):
        if info.name == name:
            continue
        if name in info.dependencies:
            dependents.append(f'{info.name} (requires {name} {info.dependencies[name]})')
    return sorted(dependents)


# ---------------------------------------------------------------------------
# Install / upgrade / uninstall
# ---------------------------------------------------------------------------

def _copy_pack(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src, dest,
        ignore=shutil.ignore_patterns(
            '__pycache__', '*.pyc', '*.pyo', '.git', '.hg', '.svn',
            '.pytest_cache', '.DS_Store', '*.tmp'),
        symlinks=False,
        dirs_exist_ok=False,
    )


def _atomic_commit(root: Path, staged: dict[str, Path],
                   *, replace_names: set[str],
                   lock_add: dict[str, dict],
                   apply: bool, database_url: str,
                   allow_destructive: bool,
                   retired: dict | None = None,
                   apply_dirs: dict[str, Path] | None = None) -> dict:
    """Swap staged pack directories into place with backup/rollback."""
    root = Path(root).resolve()
    packs_dir = root / 'packs'
    packs_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    backups: dict[str, Path] = {}
    committed: list[str] = []
    old_lock_bytes = lockfile_path(root).read_bytes() if lockfile_path(root).is_file() else None
    snapshot = _DbSnapshot(database_url)
    migrations = {}
    seeds = {}
    try:
        if apply:
            snapshot.take()
            pending = dict(apply_dirs) if apply_dirs is not None else {}
            for name, stage_dir in staged.items():
                pending.setdefault(name, stage_dir)
            for name, pack_dir in pending.items():
                info = load_pack_info(pack_dir)
                db_result = _apply_pack_db(
                    root, info, database_url,
                    allow_destructive=allow_destructive)
                if db_result.get('migrations'):
                    migrations[name] = db_result['migrations']
                if db_result.get('seeds'):
                    seeds[name] = db_result['seeds']

        for name, stage_dir in sorted(staged.items()):
            target = _safe_child(packs_dir, name)
            if target.exists():
                backup = packs_dir / f'.backup-{token}-{name}'
                os.replace(target, backup)
                backups[name] = backup
            os.replace(stage_dir, target)
            committed.append(name)
        _update_lock(root, add=lock_add, retired=retired)
        # Remove backups only after lockfile commit succeeded.
        for backup in backups.values():
            shutil.rmtree(backup, ignore_errors=True)
        snapshot.dispose()
        return {'installed': committed, 'migrations': migrations, 'seeds': seeds}
    except BaseException:
        # Restore filesystem first.
        for name in reversed(committed):
            target = _safe_child(packs_dir, name)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
        for name, backup in backups.items():
            target = _safe_child(packs_dir, name)
            if backup.exists():
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                os.replace(backup, target)
        # Restore lockfile bytes.
        lock_path = lockfile_path(root)
        if old_lock_bytes is None:
            lock_path.unlink(missing_ok=True)
        else:
            _write_bytes_atomic(lock_path, old_lock_bytes)
        # Restore DB snapshot.
        snapshot.restore()
        raise
    finally:
        snapshot.dispose()


def _installed_checksum_map(root: Path) -> dict[str, str]:
    result = {}
    for info in _installed_infos(root):
        result[info.name] = checksum_dir(info.pack_dir)
    return result


def install_pack(source: str | Path, target: str | Path | None = None, *,
                 root: str | Path | None = None,
                 name: str | None = None,
                 version: str | None = None,
                 force: bool = False,
                 apply: bool = True,
                 database_url: str | None = None,
                 registry: str | Registry | None = None,
                 checksum: str | None = None,
                 signing_key: str | None = None,
                 allow_destructive: bool = False,
                 _temp_dirs: list | None = None) -> dict:
    """Install a pack and its transitive dependencies atomically.

    ``source`` may be a local pack directory, a local/URL zip/tar archive, or a
    pack name resolved through ``registry``. ``target``/``root`` is the project
    root (defaults to the current directory).
    """
    root_path = Path(root or target or os.getcwd()).resolve()
    root_existed = root_path.exists()
    reg = get_registry(registry)
    temp_dirs: list[Path] = _temp_dirs if _temp_dirs is not None else []
    cleanup_temps = _temp_dirs is None
    own_temp = Path(tempfile.mkdtemp(prefix='qf-install-'))
    try:
        candidate, _tmp = _prepare_source(source, own_temp, registry=reg,
                                          name=name, version=version,
                                          signing_key=signing_key,
                                          checksum=checksum)
        if checksum:
            actual = checksum_dir(candidate.info.pack_dir)
            if _normalise_checksum(checksum) != actual:
                raise PackIntegrityError(
                    f'pack {candidate.name} checksum mismatch: expected '
                    f'{checksum}, got {actual}')
        resolver = PackResolver(root_path, registry=reg)
        # Sibling packs next to the requested source provide dependency
        # candidates for local/bundled installs.
        if candidate.source.is_dir():
            resolver.add_siblings(candidate.source)
        resolver.add_candidate(candidate)
        resolver.preferred[candidate.name] = candidate
        selected = resolver.resolve([(candidate.name, '*', candidate)])

        installed = resolver.installed
        lock_before = read_lockfile(root_path)
        to_stage: dict[str, Candidate] = {}
        unchanged = []
        for item in selected:
            existing = installed.get(item.name)
            item.ensure_checksum()
            locked = lock_before.get('packs', {}).get(item.name)
            is_requested = item.name in resolver.preferred
            if locked and not force:
                if (locked.get('version') == item.version
                        and locked.get('checksum')
                        and item.checksum != locked['checksum']):
                    raise PackIntegrityError(
                        f'pack {item.name!r} {item.version} does not match the '
                        f"lockfile checksum ({item.checksum} != {locked['checksum']}); "
                        'use upgrade_pack() or --force to change it')
                if (locked.get('version') and item.version != locked['version']
                        and is_requested):
                    raise PackConflictError(
                        f'pack {item.name!r} is locked to version '
                        f"{locked['version']}; got {item.version} (use "
                        'upgrade_pack() or --force)')
            if existing is not None:
                existing_checksum = checksum_dir(existing.pack_dir)
                if existing.version == item.version and not force:
                    if existing_checksum == item.checksum:
                        unchanged.append(item.name)
                        continue
                    raise PackConflictError(
                        f'pack {item.name!r} {item.version} is already installed '
                        'with different contents; use --force to reinstall')
                if is_requested and not force:
                    raise PackConflictError(
                        f'pack {item.name!r} is already installed at '
                        f'{existing.version}; use upgrade_pack() or --force '
                        f'to replace it with {item.version}')
                # A dependency whose installed version is incompatible with the
                # new constraints is replaced atomically as part of this
                # operation (the resolver preferred the installed version when
                # it was still compatible).
            to_stage[item.name] = item

        staged: dict[str, Path] = {}
        packs_dir = root_path / 'packs'
        packs_existed = packs_dir.exists()
        stage_root = packs_dir / f'.stage-{uuid.uuid4().hex}'
        stage_root.mkdir(parents=True, exist_ok=True)
        try:
            for name_, item in sorted(to_stage.items()):
                dest = stage_root / name_
                _copy_pack(item.source, dest)
                info_copy = load_pack_info(dest)
                if checksum_dir(dest) != item.ensure_checksum():
                    raise PackIntegrityError(
                        f'pack {name_!r} changed while it was being staged')
                staged[name_] = dest
            lock_add = {}
            for name_, item in sorted(to_stage.items()):
                old_entry = lock_before.get('packs', {}).get(name_)
                enabled = old_entry.get('enabled', True) if old_entry else True
                if name_ != candidate.name:
                    # A required dependency must be enabled to be functional.
                    enabled = True
                lock_add[name_] = _lock_entry(
                    load_pack_info(staged[name_]), checksum_dir(staged[name_]),
                    enabled=enabled)
            for name_ in unchanged:
                old_entry = lock_before.get('packs', {}).get(name_)
                enabled = old_entry.get('enabled', True) if old_entry else True
                if name_ != candidate.name:
                    enabled = True
                info_existing = installed[name_]
                lock_add.setdefault(
                    name_, _lock_entry(info_existing,
                                       checksum_dir(info_existing.pack_dir),
                                       enabled=enabled))
            apply_dirs = {name_: installed[name_].pack_dir for name_ in unchanged
                          if name_ in installed}
            result = _atomic_commit(
                root_path, staged,
                replace_names=set(to_stage),
                lock_add=lock_add, apply=apply,
                database_url=database_url or _default_database_url(root_path),
                allow_destructive=allow_destructive,
                apply_dirs=apply_dirs)
            result['unchanged'] = unchanged
            result['installed'] = sorted(
                set(result.get('installed', [])) - set(unchanged))
            result['resolved'] = [
                {'name': item.name, 'version': item.version,
                 'checksum': item.ensure_checksum()}
                for item in selected
            ]
            result['lockfile'] = str(lockfile_path(root_path))
            return result
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
            if not packs_existed and packs_dir.is_dir() and not any(packs_dir.iterdir()):
                try:
                    packs_dir.rmdir()
                except OSError:
                    pass
    except BaseException:
        if not root_existed and root_path.exists():
            shutil.rmtree(root_path, ignore_errors=True)
        raise
    finally:
        if cleanup_temps:
            shutil.rmtree(own_temp, ignore_errors=True)
        for temp in temp_dirs:
            shutil.rmtree(Path(temp), ignore_errors=True)


def import_pack(archive: str | Path, target: str | Path | None = None, *,
                root: str | Path | None = None,
                force: bool = False,
                checksum: str | None = None,
                signing_key: str | None = None,
                database_url: str | None = None,
                apply: bool = True) -> dict:
    """Import a pack archive into a project (same guarantees as install)."""
    return install_pack(archive, target=target, root=root, force=force,
                        checksum=checksum, signing_key=signing_key,
                        apply=apply, database_url=database_url)


def upgrade_pack(name: str, source: str | Path | None = None,
                 target: str | Path | None = None, *,
                 root: str | Path | None = None,
                 force: bool = False,
                 version: str | None = None,
                 registry: str | Registry | None = None,
                 apply: bool = True,
                 database_url: str | None = None,
                 checksum: str | None = None,
                 signing_key: str | None = None,
                 allow_destructive: bool = False) -> dict:
    """Upgrade an installed pack transitively and atomically.

    The new source must have the same manifest name and must not be a
    downgrade unless ``force=True``. Failed migrations or copy/swap errors leave
    the previous version and lockfile untouched.
    """
    root_path = Path(root or target or os.getcwd()).resolve()
    _validate_pack_name(name)
    current = installed_pack(root_path, name)
    lock_entry = read_lockfile(root_path).get('packs', {}).get(name, {})
    current_version = str(lock_entry.get('version') or current.version)
    current_checksum = (lock_entry.get('checksum') or
                        checksum_dir(current.pack_dir))
    reg = get_registry(registry)
    source_value = source if source is not None else name
    probe_temp = Path(tempfile.mkdtemp(prefix='qf-upgrade-probe-'))
    try:
        candidate, _tmp = _prepare_source(
            source_value, probe_temp, registry=reg, name=name,
            version=version, signing_key=signing_key, checksum=checksum)
        if candidate.info.name != name:
            raise PackError(
                f"upgrade source is pack {candidate.info.name!r}, not {name!r}")
        if not force and parse_version(candidate.info.version) < parse_version(current_version):
            raise PackError(
                f'cannot downgrade {name} from {current_version} to '
                f'{candidate.info.version}; use --force to override')
        candidate_checksum = checksum_dir(candidate.info.pack_dir)
        if (not force and candidate.info.version == current_version
                and candidate_checksum == _normalise_checksum(current_checksum)):
            return {
                'installed': [], 'updated': [], 'unchanged': [name],
                'previous_version': current_version,
                'version': current_version,
                'lockfile': str(lockfile_path(root_path)),
            }
    finally:
        shutil.rmtree(probe_temp, ignore_errors=True)
    result = install_pack(
        source_value, root=root_path, name=name, version=version,
        force=True, apply=apply, database_url=database_url, registry=reg,
        checksum=checksum, signing_key=signing_key,
        allow_destructive=allow_destructive)
    new_info = installed_pack(root_path, name)
    result['previous_version'] = current_version
    result['version'] = new_info.version
    return result


def uninstall_pack(name: str, target: str | Path | None = None, *,
                   root: str | Path | None = None,
                   keep_data: bool = False,
                   force: bool = False,
                   drop_data: bool = False,
                   database_url: str | None = None) -> dict:
    """Safely remove an installed pack.

    Refuses while another pack depends on it or project pages/services still
    reference its definitions. If its tables contain data, ``keep_data=True``
    preserves the tables and records the retirement in the lockfile; otherwise
    the caller must explicitly ``drop_data=True``.
    """
    root_path = Path(root or target or os.getcwd()).resolve()
    _validate_pack_name(name)
    info = installed_pack(root_path, name)
    dependents = _dependent_packs(root_path, name)
    if dependents:
        raise PackInUseError(
            f'cannot remove pack {name!r}: required by {", ".join(dependents)}')
    refs = scan_pack_references(root_path, info)
    if refs:
        raise PackInUseError(
            f'cannot remove pack {name!r}: referenced by {", ".join(refs)}')
    policy_keep = info.uninstall_policy.get('keep_data')
    if keep_data is False and policy_keep is True:
        keep_data = True
    data = scan_pack_data(root_path, info, database_url=database_url)
    if data and not keep_data and not drop_data:
        tables = ', '.join(f"{row['table']} ({row['rows']} rows)" for row in data)
        raise PackInUseError(
            f'cannot remove pack {name!r}: it owns data in {tables}; '
            'pass keep_data=True to keep the data or drop_data=True to drop it')
    if data and keep_data and drop_data:
        raise PackError('keep_data and drop_data cannot both be true')

    packs_dir = root_path / 'packs'
    target_dir = _safe_child(packs_dir, name)
    if not target_dir.is_dir() and not force:
        raise PackNotFoundError(f'pack {name!r} is not installed')
    token = uuid.uuid4().hex
    trash = packs_dir / f'.removing-{token}-{name}'
    old_lock_bytes = lockfile_path(root_path).read_bytes() if lockfile_path(root_path).is_file() else None
    dropped = []
    removed_pages = []
    db_url = database_url or _default_database_url(root_path)
    snapshot = _DbSnapshot(db_url)
    try:
        snapshot.take()
        if drop_data:
            dropped = _drop_pack_tables(root_path, info, db_url)
        removed_pages = _remove_pack_page_rows(root_path, info, db_url)
        if target_dir.exists():
            os.replace(target_dir, trash)
        old_entry = read_lockfile(root_path).get('packs', {}).get(name, {})
        retired = {}
        if keep_data:
            retired[name] = {
                'version': info.version,
                'checksum': old_entry.get('checksum') or checksum_dir(trash),
                'keep_data': True,
            }
        _update_lock(root_path, remove=[name], retired=retired)
        if trash.exists():
            shutil.rmtree(trash, ignore_errors=True)
        snapshot.dispose()
        return {'removed': name, 'version': info.version,
                'kept_data': bool(keep_data),
                'dropped_tables': dropped,
                'removed_pages': removed_pages,
                'lockfile': str(lockfile_path(root_path))}
    except BaseException:
        if trash.exists():
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            os.replace(trash, target_dir)
        lock_path = lockfile_path(root_path)
        if old_lock_bytes is None:
            lock_path.unlink(missing_ok=True)
        else:
            _write_bytes_atomic(lock_path, old_lock_bytes)
        snapshot.restore()
        raise
    finally:
        snapshot.dispose()


def _remove_pack_page_rows(root: Path, info: PackInfo,
                           database_url: str) -> list[str]:
    """Delete synced QrokflowPage rows owned by an uninstalled pack."""
    pages = _owned_inventory(info)['pages']
    if not pages:
        return []
    sqlite_path = _sqlite_path(database_url)
    if sqlite_path is not None and not sqlite_path.is_file():
        return []
    from sqlalchemy import create_engine, text
    engine = create_engine(database_url, future=True)
    removed = []
    try:
        with engine.begin() as connection:
            try:
                rows = connection.execute(text(
                    'SELECT key FROM qrokflow_pages')).fetchall()
            except Exception:
                return []
            existing = {str(row[0]) for row in rows}
            for key in sorted(set(pages) & existing):
                connection.execute(
                    text('DELETE FROM qrokflow_pages WHERE key = :key'),
                    {'key': key})
                removed.append(key)
    finally:
        engine.dispose()
    return removed


def _drop_pack_tables(root: Path, info: PackInfo, database_url: str) -> list[str]:
    from sqlalchemy import create_engine, inspect, text
    specs = _pack_table_specs(info)
    owned_tables = set(specs)
    # Include tables created by the pack's declarative migrations.
    for path in _collect_migration_files(info):
        try:
            data = _read_yaml(path)
        except PackError:
            continue
        for op in (data.get('operations') or []) if isinstance(data, dict) else []:
            if isinstance(op, dict) and op.get('type') == 'create_table' and op.get('table'):
                owned_tables.add(str(op['table']))
    if not owned_tables:
        return []
    engine = create_engine(database_url, future=True)
    dropped = []
    try:
        with engine.begin() as connection:
            for table in sorted(owned_tables):
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', table):
                    continue
                connection.execute(text(f'DROP TABLE IF EXISTS "{table}"'))
                dropped.append(table)
        inspector = inspect(engine)
        if 'qf_pack_migrations' in inspector.get_table_names():
            with engine.begin() as connection:
                connection.execute(
                    text('DELETE FROM qf_pack_migrations WHERE pack = :pack'),
                    {'pack': info.name})
    finally:
        engine.dispose()
    return dropped


def enable_pack(name: str, target: str | Path | None = None, *,
                root: str | Path | None = None) -> dict:
    root_path = Path(root or target or os.getcwd()).resolve()
    _validate_pack_name(name)
    installed_pack(root_path, name)
    lock = read_lockfile(root_path)
    if name not in lock.get('packs', {}):
        raise PackNotFoundError(f'pack {name!r} is not in the lockfile')
    lock['packs'][name]['enabled'] = True
    write_lockfile(root_path, lock)
    return {'name': name, 'enabled': True}


def disable_pack(name: str, target: str | Path | None = None, *,
                 root: str | Path | None = None,
                 force: bool = False) -> dict:
    root_path = Path(root or target or os.getcwd()).resolve()
    _validate_pack_name(name)
    info = installed_pack(root_path, name)
    lock = read_lockfile(root_path)
    if name not in lock.get('packs', {}):
        raise PackNotFoundError(f'pack {name!r} is not in the lockfile')
    enabled_dependents = [
        dep for dep in _dependent_packs(root_path, name)
        if is_pack_enabled(dep.split(' ', 1)[0], root_path)
    ]
    if enabled_dependents and not force:
        raise PackInUseError(
            f'cannot disable pack {name!r}: required by {", ".join(enabled_dependents)}')
    refs = scan_pack_references(root_path, info)
    if refs and not force:
        raise PackInUseError(
            f'cannot disable pack {name!r}: referenced by {", ".join(refs)}')
    lock['packs'][name]['enabled'] = False
    write_lockfile(root_path, lock)
    return {'name': name, 'enabled': False}


def validate_pack(pack: str | Path, *, root: str | Path | None = None,
                  qf_version: str = QF_VERSION) -> dict:
    """Validate a pack by installed name or path, including lock/deps checks."""
    raw = str(pack)
    pack_dir = Path(raw)
    if not pack_dir.exists() and root is not None:
        candidate = Path(root) / 'packs' / raw
        if candidate.exists():
            pack_dir = candidate
    if not pack_dir.exists():
        raise PackNotFoundError(f'pack not found: {pack}')
    info = load_pack_info(pack_dir)
    errors = validate_manifest(info, qf_version=qf_version)
    warnings: list[str] = []
    # Dependencies must be installed and satisfy their constraints.
    root_path = Path(root).resolve() if root else (
        pack_dir.parent.parent if pack_dir.parent.name == 'packs' else None)
    if root_path is not None:
        installed = {p.name: p for p in _installed_infos(root_path)}
        for dep, constraint in info.dependencies.items():
            dep_info = installed.get(dep)
            if dep_info is None:
                errors.append(
                    f'dependency {dep!r} {constraint} is not installed')
            elif not satisfies(dep_info.version, constraint):
                errors.append(
                    f'dependency {dep!r} {dep_info.version} does not satisfy '
                    f'{constraint}')
            elif not is_pack_enabled(dep, root_path):
                errors.append(
                    f'dependency {dep!r} is installed but disabled')
        lock = read_lockfile(root_path)
        entry = lock.get('packs', {}).get(info.name)
        checksum = checksum_dir(pack_dir)
        if entry is not None:
            if str(entry.get('version')) != info.version:
                errors.append(
                    f"lockfile pins {info.name} {entry.get('version')}, "
                    f"installed {info.version}")
            if not entry.get('checksum'):
                errors.append(f"lockfile entry for {info.name} has no checksum")
            elif entry['checksum'] != checksum:
                errors.append(
                    f"installed files for {info.name} do not match lockfile "
                    f"checksum ({checksum} != {entry['checksum']})")
        elif (root_path / 'packs' / info.name).resolve() == pack_dir.resolve() and lockfile_path(root_path).is_file():
            warnings.append(f'{info.name} is installed but not present in the lockfile')
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'name': info.name,
        'version': info.version,
        'checksum': checksum_dir(pack_dir),
        'manifest': info.raw,
    }


def validate(pack: str | Path | None = None, *,
             root: str | Path | None = None,
             qf_version: str = QF_VERSION) -> dict:
    if pack is None:
        return validate_installation(root or os.getcwd())
    return validate_pack(pack, root=root, qf_version=qf_version)


def validate_installation(root: str | Path) -> dict:
    root_path = Path(root).resolve()
    reports = []
    errors = []
    lock = read_lockfile(root_path)
    for info in _installed_infos(root_path):
        report = validate_pack(info.name, root=root_path)
        reports.append(report)
        if not report['ok']:
            errors.extend(f"{info.name}: {e}" for e in report['errors'])
    installed_names = {info.name for info in _installed_infos(root_path)}
    for name, entry in sorted(lock.get('packs', {}).items()):
        if name not in installed_names:
            errors.append(f'lockfile lists {name!r} but it is not installed')
            continue
        for dep, constraint in entry.get('dependencies', {}).items():
            dep_entry = lock['packs'].get(dep)
            if dep_entry is None:
                errors.append(
                    f'{name} requires {dep} {constraint} but {dep} is not locked')
            elif not satisfies(dep_entry['version'], constraint):
                errors.append(
                    f"{name} requires {dep} {constraint}; locked version is "
                    f"{dep_entry['version']}")
    return {'ok': not errors, 'errors': errors, 'packs': reports,
            'lockfile': str(lockfile_path(root_path))}


def sync_from_lock(root: str | Path, *,
                   sources: Iterable[str | Path] = (),
                   registry: str | Registry | None = None,
                   database_url: str | None = None,
                   apply: bool = True) -> dict:
    """Reproduce the exact pack set recorded in the lockfile.

    Each locked pack is located in ``sources`` or the registry, verified
    against the exact version and checksum, and installed atomically. Packs
    installed but absent from the lockfile are removed.
    """
    root_path = Path(root).resolve()
    lock = read_lockfile(root_path)
    if not lock.get('packs'):
        raise PackError(f'lockfile has no packs: {lockfile_path(root_path)}')
    reg = get_registry(registry)
    source_paths = [Path(item).resolve() for item in sources]
    own_temp = Path(tempfile.mkdtemp(prefix='qf-sync-'))
    try:
        staged: dict[str, Path] = {}
        stage_root = root_path / 'packs' / f'.sync-{uuid.uuid4().hex}'
        stage_root.mkdir(parents=True, exist_ok=True)
        selected_checksums = {}
        try:
            for name, entry in sorted(lock['packs'].items()):
                target_version = str(entry['version'])
                expected_checksum = entry.get('checksum')
                found = None
                # Search explicit source directories/packs.
                for source in source_paths:
                    if source.is_dir():
                        if source.name == name and _manifest_path_for_dir(source):
                            candidate_path = source
                            try:
                                candidate_info = load_pack_info(candidate_path)
                            except PackError:
                                continue
                            if candidate_info.version == target_version:
                                found = candidate_path
                                break
                        for pack_dir in discover_pack_paths(source):
                            if pack_dir.name != name:
                                continue
                            try:
                                candidate_info = load_pack_info(pack_dir)
                            except PackError:
                                continue
                            if candidate_info.version == target_version:
                                found = pack_dir
                                break
                        if found:
                            break
                        # Local registry layout.
                        if (source / name).is_dir():
                            try:
                                candidate_info = load_pack_info(source / name)
                            except PackError:
                                candidate_info = None
                            if candidate_info and candidate_info.version == target_version:
                                found = source / name
                                break
                    elif source.is_file():
                        try:
                            extracted = unpack_pack(source, own_temp / uuid.uuid4().hex)
                            candidate_info = load_pack_info(extracted)
                            if (candidate_info.name == name and
                                    candidate_info.version == target_version):
                                found = extracted
                                break
                        except PackError:
                            continue
                if found is None and reg is not None:
                    if target_version in reg.versions(name):
                        found = reg.fetch(name, target_version,
                                          own_temp / uuid.uuid4().hex)
                if found is None:
                    # Maybe already installed with matching version/checksum;
                    # still restage to guarantee exact contents.
                    existing = root_path / 'packs' / name
                    if existing.is_dir():
                        try:
                            existing_info = load_pack_info(existing)
                            if existing_info.version == target_version:
                                found = existing
                        except PackError:
                            pass
                if found is None:
                    # Bundled packs shipped with QF are valid lock sources too.
                    repo_pack = (Path(__file__).resolve().parents[2] /
                                 'packs' / name)
                    if repo_pack.is_dir():
                        try:
                            repo_info = load_pack_info(repo_pack)
                            if repo_info.version == target_version:
                                found = repo_pack
                        except PackError:
                            pass
                if found is None:
                    raise PackNotFoundError(
                        f'cannot reproduce {name} {target_version}: not found '
                        'in sources or registry')
                dest = stage_root / name
                _copy_pack(found, dest)
                actual = checksum_dir(dest)
                if expected_checksum and actual != _normalise_checksum(expected_checksum):
                    raise PackIntegrityError(
                        f'{name} {target_version} checksum mismatch: lockfile '
                        f'{expected_checksum}, got {actual}')
                selected_checksums[name] = actual
                staged[name] = dest
            # Validate dependency constraints from the staged manifests
            # against the exact locked set (not only the lockfile's copy).
            for name in sorted(staged):
                info = load_pack_info(staged[name])
                for dep, constraint in info.dependencies.items():
                    dep_entry = lock['packs'].get(dep)
                    if dep_entry is None:
                        raise PackDependencyError(
                            f'{name} requires {dep} {constraint} which is not in lockfile')
                    if not satisfies(str(dep_entry['version']), constraint):
                        raise PackDependencyError(
                            f'{name} requires {dep} {constraint}, lockfile has '
                            f'{dep_entry["version"]}')
            # Determine extras to remove so the pack set is exact.
            extras = sorted(
                info.name for info in _installed_infos(root_path)
                if info.name not in lock['packs'])
            token = uuid.uuid4().hex
            packs_dir = root_path / 'packs'
            backups = {}
            snapshot = _DbSnapshot(database_url or _default_database_url(root_path))
            old_lock_bytes = lockfile_path(root_path).read_bytes() if lockfile_path(root_path).is_file() else None
            committed = []
            try:
                if apply:
                    snapshot.take()
                    for name in sorted(staged):
                        info = load_pack_info(staged[name])
                        _apply_pack_db(root_path, info,
                                       database_url or _default_database_url(root_path))
                for name in sorted(staged):
                    target = _safe_child(packs_dir, name)
                    if target.exists():
                        backup = packs_dir / f'.backup-{token}-{name}'
                        os.replace(target, backup)
                        backups[name] = backup
                    os.replace(staged[name], target)
                    committed.append(name)
                for name in extras:
                    target = _safe_child(packs_dir, name)
                    backup = packs_dir / f'.backup-{token}-{name}'
                    os.replace(target, backup)
                    backups[name] = backup
                retired = dict(lock.get('retired', {}))
                for name in lock['packs']:
                    retired.pop(name, None)
                lock_new = {'lockfile_version': 1, 'qf_version': lock.get('qf_version', QF_VERSION),
                            'packs': {}, 'retired': retired}
                for name, entry in sorted(lock['packs'].items()):
                    staged_info = load_pack_info(packs_dir / name)
                    lock_new['packs'][name] = {
                        'name': name,
                        'version': staged_info.version,
                        'checksum': selected_checksums[name],
                        'enabled': bool(entry.get('enabled', True)),
                        'dependencies': dict(sorted(staged_info.dependencies.items())),
                    }
                write_lockfile(root_path, lock_new)
                for backup in backups.values():
                    shutil.rmtree(backup, ignore_errors=True)
                snapshot.dispose()
                return {'ok': True, 'installed': sorted(staged),
                        'removed': extras, 'lockfile': str(lockfile_path(root_path))}
            except BaseException:
                for name in reversed(committed):
                    target = _safe_child(packs_dir, name)
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                for name, backup in backups.items():
                    target = _safe_child(packs_dir, name)
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                    if backup.exists():
                        os.replace(backup, target)
                lock_path = lockfile_path(root_path)
                if old_lock_bytes is None:
                    lock_path.unlink(missing_ok=True)
                else:
                    _write_bytes_atomic(lock_path, old_lock_bytes)
                snapshot.restore()
                raise
            finally:
                snapshot.dispose()
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
    finally:
        shutil.rmtree(own_temp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Convenience helpers used by CLI / builder
# ---------------------------------------------------------------------------

def pack_status(root: str | Path) -> dict:
    root_path = Path(root).resolve()
    return {
        'root': str(root_path),
        'lockfile': str(lockfile_path(root_path)),
        'packs': list_packs(root_path),
        'lock': read_lockfile(root_path),
    }
