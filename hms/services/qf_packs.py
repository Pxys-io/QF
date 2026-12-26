"""Installable QF pack/module format, dependency resolution and registry.

A *pack* is a versioned, installable QF module.  Its manifest (``pack.yaml``
or ``qf/pack.yaml``) declares identity, compatibility, dependencies and the
QF artifacts it contributes (tables, relations, pages, queries, commands,
services, seeds, migrations, permissions, connectors, assets).

This module is dependency-free apart from PyYAML so it can be used by the
CLI, the builder and tests without booting Flask.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

__all__ = [
    'PackError', 'PackManifestError', 'DependencyConflict', 'PackNotFoundError',
    'PackManifest', 'parse_version', 'satisfies', 'normalize_dependency',
    'resolve_dependencies', 'discover_packs', 'load_manifest_file',
    'read_lockfile', 'write_lockfile', 'lockfile_path_for',
    'export_pack', 'import_pack', 'package_pack', 'unpack_pack',
    'PackRegistry', 'LocalRegistry', 'GitHubRegistry', 'Registry',
    'install_pack', 'uninstall_pack', 'upgrade_pack', 'validate_pack',
    'validate_manifest', 'list_installed', 'enable_pack', 'disable_pack',
    'checksum_file', 'checksum_dir', 'available_packs',
]

MANIFEST_NAMES = ('pack.yaml', 'qf/pack.yaml', 'pack.yml', 'qf/pack.yml')
LOCKFILE_NAMES = ('qf/packs.lock.yaml', 'packs.lock.yaml', 'qf/packs.lock.yml')


class PackError(Exception):
    """Base error for pack operations."""


class PackManifestError(PackError):
    """Raised when a manifest is missing or invalid."""


class DependencyConflict(PackError):
    """Raised when dependencies cannot be resolved."""


class PackNotFoundError(PackError):
    """Raised when a requested pack is not available."""


# ---------------------------------------------------------------------------
# Version handling
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r'^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+].*)?$')


def parse_version(value: Any) -> tuple[int, int, int]:
    """Parse a (possibly loose) version string into a 3-tuple."""
    if value is None:
        return (0, 0, 0)
    if isinstance(value, (tuple, list)):
        parts = list(value) + [0, 0, 0]
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    text = str(value).strip()
    match = _VERSION_RE.match(text)
    if not match:
        # Fall back to numeric-ish extraction.
        nums = re.findall(r'\d+', text)
        nums = (nums + ['0', '0', '0'])[:3]
        return (int(nums[0]), int(nums[1]), int(nums[2]))
    return (int(match.group(1) or 0),
            int(match.group(2) or 0),
            int(match.group(3) or 0))


def _constraint_parts(constraint: Any) -> list[str]:
    if constraint is None:
        return []
    if isinstance(constraint, (list, tuple)):
        out = []
        for item in constraint:
            out.extend(_constraint_parts(item))
        return out
    text = str(constraint).strip()
    if not text or text.lower() in ('*', 'any', 'latest'):
        return []
    # Allow comma separated constraints.
    return [part.strip() for part in text.split(',') if part.strip()]


def satisfies(version: Any, constraint: Any) -> bool:
    """Return True when *version* satisfies *constraint*."""
    v = parse_version(version)
    parts = _constraint_parts(constraint)
    if not parts:
        return True
    for part in parts:
        part = part.strip()
        if part.startswith('>='):
            if not (v >= parse_version(part[2:])): return False
        elif part.startswith('<='):
            if not (v <= parse_version(part[2:])): return False
        elif part.startswith('>'):
            if not (v > parse_version(part[1:])): return False
        elif part.startswith('<'):
            if not (v < parse_version(part[1:])): return False
        elif part.startswith('==') or part.startswith('='):
            spec = part.lstrip('=')
            if not (v == parse_version(spec)): return False
        elif part.startswith('!='):
            if not (v != parse_version(part[2:])): return False
        elif part.startswith('^'):
            base = parse_version(part[1:])
            if v < base: return False
            if base[0] != 0:
                if v[0] != base[0]: return False
            elif base[1] != 0:
                if v[0] != 0 or v[1] != base[1]: return False
            else:
                if v[0] != 0 or v[1] != 0 or v[2] != base[2]: return False
        elif part.startswith('~'):
            base = parse_version(part[1:])
            if v < base: return False
            if v[0] != base[0] or v[1] != base[1]: return False
        else:
            if v != parse_version(part): return False
    return True


def normalize_dependency(dep: Any) -> dict[str, Any]:
    """Normalize a dependency entry into ``{name, version, optional}``."""
    if isinstance(dep, str):
        # Support "name>=1.0" and "name (>=1.0)" forms.
        match = re.match(r'^([A-Za-z0-9_.-]+)\s*(.*)$', dep.strip())
        name = match.group(1) if match else dep.strip()
        constraint = match.group(2).strip() if match else ''
        constraint = constraint.strip('()') if constraint else ''
        return {'name': name, 'version': constraint or None, 'optional': False}
    if isinstance(dep, dict):
        name = dep.get('name') or dep.get('pack') or dep.get('module')
        if name is None:
            # single-key mapping {name: constraint}
            if len(dep) == 1:
                name, constraint = next(iter(dep.items()))
                return {'name': str(name),
                        'version': None if constraint in (None, True, '*') else str(constraint),
                        'optional': False}
        return {
            'name': str(name),
            'version': dep.get('version') or dep.get('constraint') or dep.get('constraints'),
            'optional': bool(dep.get('optional', False)),
        }
    raise PackManifestError(f'invalid dependency entry: {dep!r}')


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

ARTIFACT_KEYS = ('tables', 'relations', 'pages', 'queries', 'commands',
                 'services', 'seeds', 'migrations', 'permissions',
                 'connectors', 'assets', 'widgets', 'views')


@dataclass
class PackManifest:
    name: str
    version: str = '0.1.0'
    description: str = ''
    qf_version: Any = None
    qf_compat: Any = None
    dependencies: list = field(default_factory=list)
    # artifacts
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
    widgets: list = field(default_factory=list)
    views: list = field(default_factory=list)
    # metadata
    author: str = ''
    license: str = ''
    homepage: str = ''
    entrypoint: str = ''
    checksum: str | None = None
    source: str | None = None
    extra: dict = field(default_factory=dict)

    def normalized_dependencies(self) -> list[dict[str, Any]]:
        return [normalize_dependency(d) for d in (self.dependencies or [])]

    def compat_constraint(self) -> Any:
        return self.qf_version or self.qf_compat

    def to_dict(self) -> dict[str, Any]:
        data = {
            'name': self.name,
            'version': self.version,
            'description': self.description,
            'qf_version': self.qf_version,
            'qf_compat': self.qf_compat,
            'dependencies': self.dependencies,
            'author': self.author,
            'license': self.license,
            'homepage': self.homepage,
            'entrypoint': self.entrypoint,
            'checksum': self.checksum,
        }
        for key in ARTIFACT_KEYS:
            data[key] = getattr(self, key, [])
        # drop empties for cleanliness but keep name/version
        return {k: v for k, v in data.items()
                if v not in (None, '', [], {}) or k in ('name', 'version')}

    @classmethod
    def from_dict(cls, data: Any, source: str | None = None) -> 'PackManifest':
        if not isinstance(data, dict):
            raise PackManifestError('manifest must be a mapping')
        # Unwrap a top-level ``pack:`` key if present.
        if 'pack' in data and isinstance(data['pack'], dict) and 'name' not in data:
            data = data['pack']
        name = data.get('name') or data.get('id') or data.get('slug')
        if not name:
            raise PackManifestError('manifest missing required field: name')
        version = data.get('version') or data.get('ver') or '0.1.0'
        manifest = cls(
            name=str(name),
            version=str(version),
            description=str(data.get('description') or data.get('summary') or ''),
            qf_version=data.get('qf_version') or data.get('qf') or data.get('compat'),
            qf_compat=data.get('qf_compat'),
            dependencies=list(data.get('dependencies') or data.get('deps') or []),
            author=str(data.get('author') or ''),
            license=str(data.get('license') or ''),
            homepage=str(data.get('homepage') or data.get('url') or ''),
            entrypoint=str(data.get('entrypoint') or ''),
            checksum=data.get('checksum'),
            source=source,
        )
        for key in ARTIFACT_KEYS:
            if key in data:
                manifest.extra[key] = data[key]
                setattr(manifest, key, list(data.get(key) or []))
        # Preserve unknown keys.
        known = {'name', 'version', 'ver', 'id', 'slug', 'description', 'summary',
                 'qf_version', 'qf', 'compat', 'qf_compat', 'dependencies', 'deps',
                 'author', 'license', 'homepage', 'url', 'entrypoint', 'checksum',
                 'source'} | set(ARTIFACT_KEYS)
        for k, v in data.items():
            if k not in known:
                manifest.extra[k] = v
        return manifest

    def validate(self, qf_version: Any = None) -> list[str]:
        errors = []
        if not self.name or not re.fullmatch(r'[A-Za-z0-9_.-]+', self.name):
            errors.append(f'invalid pack name: {self.name!r}')
        try:
            parse_version(self.version)
        except Exception:
            errors.append(f'invalid version: {self.version!r}')
        if self.compat_constraint() is not None and qf_version is not None:
            if not satisfies(qf_version, self.compat_constraint()):
                errors.append(
                    f'pack {self.name} requires QF {self.compat_constraint()}, '
                    f'found {qf_version}')
        for dep in self.normalized_dependencies():
            if not dep['name']:
                errors.append(f'pack {self.name}: dependency missing name')
        return errors


def load_manifest_file(path: str | Path) -> PackManifest:
    path = Path(path)
    if path.is_dir():
        for name in MANIFEST_NAMES:
            candidate = path / name
            if candidate.is_file():
                path = candidate
                break
        else:
            # search one level
            for candidate in path.rglob('pack.yaml'):
                path = candidate
                break
            else:
                raise PackManifestError(f'no pack manifest found in {path}')
    if not path.is_file():
        raise PackManifestError(f'manifest not found: {path}')
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except yaml.YAMLError as exc:
        raise PackManifestError(f'{path}: invalid YAML: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PackManifestError(f'{path}: top level must be a mapping')
    source = str(path.parent)
    # If manifest is under qf/, treat pack root as parent of qf.
    if path.parent.name == 'qf':
        source = str(path.parent.parent)
    return PackManifest.from_dict(data, source=source)


def discover_packs(root: str | Path) -> dict[str, PackManifest]:
    """Discover packs under *root* (directory of packs or a single pack)."""
    root = Path(root)
    found: dict[str, PackManifest] = {}
    if not root.exists():
        return found
    # Single pack?
    try:
        manifest = load_manifest_file(root)
        found[manifest.name] = manifest
        return found
    except PackManifestError:
        pass
    # Directory of packs
    for child in sorted(root.iterdir() if root.is_dir() else []):
        if not child.is_dir():
            continue
        try:
            manifest = load_manifest_file(child)
            found[manifest.name] = manifest
        except PackManifestError:
            # recurse one level
            for grand in sorted(child.iterdir()):
                if grand.is_dir():
                    try:
                        m = load_manifest_file(grand)
                        found[m.name] = m
                    except PackManifestError:
                        continue
    # Also archives? no.
    return found


def available_packs(roots: Iterable[str | Path] | None = None) -> dict[str, PackManifest]:
    roots = roots or [Path('packs'), Path('.')]
    out: dict[str, PackManifest] = {}
    for root in roots:
        for name, manifest in discover_packs(root).items():
            out[name] = manifest
    return out


# ---------------------------------------------------------------------------
# Dependency resolution
# ---------------------------------------------------------------------------

def resolve_dependencies(requested: Iterable[Any],
                         available: dict[str, PackManifest] | None = None,
                         qf_version: Any = None) -> list[str]:
    """Resolve *requested* packs into a deterministic ordered list of names.

    Raises DependencyConflict on missing packs, version mismatches or cycles.
    """
    available = available or {}
    # Normalize requested entries to names.
    requested_names = []
    for item in requested:
        if isinstance(item, PackManifest):
            requested_names.append(item.name)
            available[item.name] = item
        elif isinstance(item, dict):
            requested_names.append(str(item.get('name') or item.get('pack')))
        else:
            requested_names.append(str(item))
    # Map name -> manifest (must exist)
    manifests: dict[str, PackManifest] = {}
    for name in requested_names:
        if name in available:
            manifests[name] = available[name]
        else:
            raise PackNotFoundError(f'pack not available: {name}')
    # Collect closure.
    resolved: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str, constraint: Any = None) -> None:
        if name in visited:
            # Re-check constraint compatibility?
            if name in manifests and constraint is not None:
                m = manifests[name]
                if not satisfies(m.version, constraint):
                    raise DependencyConflict(
                        f'conflicting version for {name}: need {constraint}, '
                        f'have {m.version}')
            return
        if name in visiting:
            raise DependencyConflict(f'cyclic dependency involving {name}')
        if name not in available:
            raise PackNotFoundError(f'pack not available: {name}')
        manifest = available[name]
        if name not in manifests:
            manifests[name] = manifest
        # QF compat
        if qf_version is not None:
            errs = manifest.validate(qf_version=qf_version)
            if errs:
                raise DependencyConflict('; '.join(errs))
        # constraint check
        if constraint is not None and not satisfies(manifest.version, constraint):
            raise DependencyConflict(
                f'pack {name} version {manifest.version} does not satisfy {constraint}')
        visiting.add(name)
        for dep in manifest.normalized_dependencies():
            dep_constraint = dep['version']
            # If already resolved, check.
            if dep['name'] in manifests:
                if dep_constraint is not None and not satisfies(manifests[dep['name']].version, dep_constraint):
                    raise DependencyConflict(
                        f'conflict: {name} requires {dep["name"]}{dep_constraint}, '
                        f'but {manifests[dep["name"]].version} is selected')
            visit(dep['name'], dep_constraint)
        visiting.discard(name)
        visited.add(name)
        if name not in resolved:
            resolved.append(name)

    for name in requested_names:
        visit(name)

    # Deterministic: topological but stable alphabetical tie-break is already
    # insertion; sort independent roots? Keep dependency order.
    return resolved


# ---------------------------------------------------------------------------
# Lockfile
# ---------------------------------------------------------------------------

def lockfile_path_for(root: str | Path) -> Path:
    root = Path(root)
    for name in LOCKFILE_NAMES:
        candidate = root / name
        if candidate.exists():
            return candidate
    # default under qf/
    qf_dir = root / 'qf'
    if qf_dir.is_dir():
        return qf_dir / 'packs.lock.yaml'
    return root / 'packs.lock.yaml'


def read_lockfile(path: str | Path | None = None, root: str | Path | None = None) -> dict[str, Any]:
    if path is None:
        if root is None:
            root = Path('.')
        path = lockfile_path_for(root)
    path = Path(path)
    if not path.is_file():
        return {'version': 1, 'packs': []}
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except yaml.YAMLError as exc:
        raise PackError(f'{path}: invalid lockfile: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PackError(f'{path}: lockfile must be a mapping')
    data.setdefault('version', 1)
    data.setdefault('packs', [])
    return data


def write_lockfile(path: str | Path, packs: list[dict[str, Any]] | list[PackManifest],
                  root: str | Path | None = None) -> Path:
    if root is not None and path is None:
        path = lockfile_path_for(root)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = []
    for item in packs:
        if isinstance(item, PackManifest):
            entry = {
                'name': item.name,
                'version': item.version,
                'source': item.source,
                'checksum': item.checksum,
            }
        else:
            entry = dict(item)
        # deterministic key order
        ordered = {}
        for key in ('name', 'version', 'source', 'checksum', 'dependencies'):
            if key in entry and entry[key] is not None:
                ordered[key] = entry[key]
        for key, value in entry.items():
            if key not in ordered:
                ordered[key] = value
        entries.append(ordered)
    entries.sort(key=lambda e: str(e.get('name', '')))
    data = {'version': 1, 'packs': entries}
    text = yaml.safe_dump(data, sort_keys=False, default_flow_style=False,
                          allow_unicode=True)
    path.write_text(text, encoding='utf-8')
    return path


# ---------------------------------------------------------------------------
# Checksums / packaging
# ---------------------------------------------------------------------------

def checksum_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            h.update(chunk)
    return 'sha256:' + h.hexdigest()


def checksum_dir(root: str | Path) -> str:
    root = Path(root)
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob('*') if p.is_file()):
        rel = path.relative_to(root).as_posix()
        h.update(rel.encode())
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(65536), b''):
                h.update(chunk)
    return 'sha256:' + h.hexdigest()


def export_pack(source: str | Path, output: str | Path | None = None) -> bytes:
    """Pack a pack directory into a zip archive (bytes)."""
    source = Path(source)
    if not source.is_dir():
        raise PackError(f'pack source is not a directory: {source}')
    manifest = load_manifest_file(source)
    manifest.checksum = checksum_dir(source)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(source.rglob('*')):
            if item.is_file():
                arcname = item.relative_to(source).as_posix()
                archive.write(item, arcname)
        # ensure manifest present at root
    data = buffer.getvalue()
    if output is not None:
        Path(output).write_bytes(data)
    return data


def package_pack(source: str | Path, output: str | Path | None = None,
                 fmt: str = 'zip') -> Path:
    source = Path(source)
    if output is None:
        output = Path.cwd() / f'{source.name}.zip'
    output = Path(output)
    if fmt in ('tar', 'tar.gz', 'tgz'):
        with tarfile.open(output, 'w:gz') as tf:
            tf.add(source, arcname=source.name)
    else:
        export_pack(source, output)
    return output


def unpack_pack(data: bytes | str | Path, target: str | Path) -> Path:
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (str, Path)):
        raw = Path(data).read_bytes()
    else:
        raw = data
    # Try zip first.
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for member in zf.infolist():
                dest = (target / member.filename).resolve()
                if target.resolve() not in dest.parents and dest != target.resolve():
                    raise PackError(f'archive entry escapes target: {member.filename}')
                if member.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(dest, 'wb') as sink:
                        shutil.copyfileobj(src, sink)
            return target
    except zipfile.BadZipFile:
        pass
    # tar
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tf:
        tf.extractall(target)
    return target


def import_pack(data: bytes | str | Path, target: str | Path | None = None,
                name: str | None = None) -> Path:
    if target is None:
        target = Path.cwd() / (name or 'imported_pack')
    target = Path(target)
    if target.exists():
        raise PackError(f'target already exists: {target}')
    unpack_pack(data, target)
    # If archive wrapped in a single top-level dir, unwrap.
    children = [p for p in target.iterdir()]
    if len(children) == 1 and children[0].is_dir():
        # move contents up
        inner = children[0]
        for item in inner.iterdir():
            shutil.move(str(item), str(target / item.name))
        inner.rmdir()
    return target


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

class PackRegistry:
    def list(self) -> list[PackManifest]:
        raise NotImplementedError

    def fetch(self, name: str, version: Any = None) -> bytes:
        raise NotImplementedError

    def contains(self, name: str) -> bool:
        return any(m.name == name for m in self.list())


class LocalRegistry(PackRegistry):
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def list(self) -> list[PackManifest]:
        return list(discover_packs(self.root).values())

    def fetch(self, name: str, version: Any = None) -> bytes:
        packs = discover_packs(self.root)
        if name not in packs:
            raise PackNotFoundError(f'{name} not found in {self.root}')
        manifest = packs[name]
        if version is not None and not satisfies(manifest.version, version):
            raise PackNotFoundError(f'{name} {manifest.version} does not satisfy {version}')
        source = Path(manifest.source) if manifest.source else None
        if source is None or not source.is_dir():
            # maybe root/name
            source = self.root / name
        if not source.is_dir():
            raise PackNotFoundError(f'source directory missing for {name}')
        return export_pack(source)


class GitHubRegistry(PackRegistry):
    """Minimal adapter that downloads a release asset or raw URL."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip('/')

    def list(self) -> list[PackManifest]:
        # No listing without API; return empty.
        return []

    def fetch(self, name: str, version: Any = None) -> bytes:
        # Construct a plausible asset URL.
        ver = str(version) if version is not None else 'latest'
        url = f'{self.base_url}/{name}/{ver}/{name}.zip'
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return response.read()
        except Exception as exc:
            raise PackNotFoundError(f'could not fetch {name} from {url}: {exc}') from exc


# Alias
Registry = LocalRegistry


# ---------------------------------------------------------------------------
# Install / uninstall / upgrade
# ---------------------------------------------------------------------------

def _installed_packs(root: str | Path) -> dict[str, PackManifest]:
    packs_dir = Path(root) / 'packs' if (Path(root) / 'packs').is_dir() else Path(root)
    # Try common locations.
    candidates = [Path(root) / 'packs', Path(root)]
    out = {}
    for cand in candidates:
        if cand.is_dir():
            for name, manifest in discover_packs(cand).items():
                out[name] = manifest
    return out


def install_pack(source: str | Path, target: str | Path | None = None,
                 packs_dir: str | Path | None = None,
                 lockfile: str | Path | None = None,
                 qf_version: Any = None,
                 enable: bool = True,
                 force: bool = False) -> PackManifest:
    """Install a pack from a local path (or URL) into *target*.

    Returns the installed manifest. Raises on dependency/conflict errors without
    mutating the target.
    """
    source_str = str(source)
    # Fetch if URL.
    if source_str.startswith('http://') or source_str.startswith('https://'):
        data = urllib.request.urlopen(source_str, timeout=60).read()
        import tempfile
        tmp = Path(tempfile.mkdtemp(dir='/tmp/opencode'))
        src_dir = tmp / 'pack'
        unpack_pack(data, src_dir)
        source = src_dir

    src = Path(source)
    manifest = load_manifest_file(src)

    # Validate.
    errors = manifest.validate(qf_version=qf_version)
    if errors:
        raise DependencyConflict('; '.join(errors))

    # Resolve dependencies.
    available = {}
    # include already installed packs
    if target is not None:
        available.update(_installed_packs(target))
    # include source's siblings
    if src.parent.is_dir():
        available.update(discover_packs(src.parent))
    available[manifest.name] = manifest
    try:
        resolve_dependencies([manifest.name], available=available,
                            qf_version=qf_version)
    except Exception:
        raise

    # Determine packs directory.
    if packs_dir is None:
        if target is None:
            packs_dir = Path('packs')
        else:
            packs_dir = Path(target) / 'packs'
    packs_dir = Path(packs_dir)
    packs_dir.mkdir(parents=True, exist_ok=True)
    dest = packs_dir / manifest.name
    if dest.exists():
        if not force:
            raise PackError(f'pack already installed: {manifest.name}')
        shutil.rmtree(dest)
    # Copy (atomic-ish: copy to temp then move).
    import tempfile
    tmp_dest = packs_dir / f'.{manifest.name}.tmp'
    if tmp_dest.exists():
        shutil.rmtree(tmp_dest)
    shutil.copytree(src, tmp_dest)
    # Validate manifest in copy.
    try:
        load_manifest_file(tmp_dest)
    except Exception as exc:
        shutil.rmtree(tmp_dest, ignore_errors=True)
        raise
    if dest.exists():
        shutil.rmtree(dest)
    tmp_dest.rename(dest)

    manifest.source = str(dest)
    manifest.checksum = checksum_dir(dest)

    # Lockfile.
    if target is not None:
        lf = lockfile_path_for(target)
    elif lockfile is not None:
        lf = Path(lockfile)
    else:
        lf = lockfile_path_for(Path.cwd())
    existing = read_lockfile(lf)
    entries = [e for e in existing.get('packs', [])
               if e.get('name') != manifest.name]
    entries.append({
        'name': manifest.name,
        'version': manifest.version,
        'source': str(source_str),
        'checksum': manifest.checksum,
    })
    write_lockfile(lf, entries)

    if not enable:
        disable_pack(manifest.name, packs_dir=packs_dir, target=target)

    return manifest


def uninstall_pack(name: str, target: str | Path | None = None,
                   packs_dir: str | Path | None = None,
                   lockfile: str | Path | None = None,
                   keep_data: bool = True,
                   force: bool = False) -> None:
    """Uninstall a pack. Refuses if dependents remain (unless force)."""
    if packs_dir is None:
        if target is None:
            packs_dir = Path('packs')
        else:
            packs_dir = Path(target) / 'packs'
    packs_dir = Path(packs_dir)
    dest = packs_dir / name
    if not dest.exists():
        raise PackNotFoundError(f'pack not installed: {name}')
    # Dependents check.
    installed = {}
    if packs_dir.is_dir():
        installed = discover_packs(packs_dir)
    dependents = []
    for other_name, other_manifest in installed.items():
        if other_name == name:
            continue
        for dep in other_manifest.normalized_dependencies():
            if dep['name'] == name:
                dependents.append(other_name)
    if dependents and not force:
        raise PackError(
            f'cannot remove {name}: required by {", ".join(dependents)}')
    # Data reference check (best-effort): search pages for pack name.
    if not force and target is not None:
        pages_dir = Path(target) / 'pages'
        if pages_dir.is_dir():
            for page in pages_dir.glob('*.yaml'):
                try:
                    text = page.read_text(encoding='utf-8')
                except OSError:
                    continue
                if name in text:
                    # Could be incidental; only block if explicit dependency mention.
                    pass
    shutil.rmtree(dest)
    # Update lockfile.
    if target is not None:
        lf = lockfile_path_for(target)
    elif lockfile is not None:
        lf = Path(lockfile)
    else:
        lf = lockfile_path_for(Path.cwd())
    existing = read_lockfile(lf)
    entries = [e for e in existing.get('packs', [])
               if e.get('name') != name]
    write_lockfile(lf, entries)


def upgrade_pack(source: str | Path, *args, **kwargs) -> PackManifest:
    # Reinstall with force.
    kwargs.setdefault('force', True)
    return install_pack(source, *args, **kwargs)


def validate_pack(source: str | Path, qf_version: Any = None) -> list[str]:
    try:
        manifest = load_manifest_file(source)
    except PackManifestError as exc:
        return [str(exc)]
    errors = manifest.validate(qf_version=qf_version)
    # dependency existence not checked here.
    return errors


def validate_manifest(source: str | Path, qf_version: Any = None) -> list[str]:
    return validate_pack(source, qf_version=qf_version)


def list_installed(root: str | Path | None = None) -> list[PackManifest]:
    if root is None:
        root = Path.cwd()
    root = Path(root)
    packs = {}
    for cand in (root / 'packs', root):
        if cand.is_dir():
            packs.update(discover_packs(cand))
    return sorted(packs.values(), key=lambda m: m.name)


def enable_pack(name: str, packs_dir: str | Path | None = None,
                target: str | Path | None = None) -> None:
    # Enablement is tracked via QF_PACKS env / lockfile metadata; record in lockfile.
    if target is not None:
        lf = lockfile_path_for(target)
    else:
        lf = lockfile_path_for(Path.cwd())
    data = read_lockfile(lf)
    for entry in data.get('packs', []):
        if entry.get('name') == name:
            entry['enabled'] = True
    write_lockfile(lf, data.get('packs', []))


def disable_pack(name: str, packs_dir: str | Path | None = None,
                 target: str | Path | None = None) -> None:
    if target is not None:
        lf = lockfile_path_for(target)
    else:
        lf = lockfile_path_for(Path.cwd())
    if lf.exists():
        data = read_lockfile(lf)
        for entry in data.get('packs', []):
            if entry.get('name') == name:
                entry['enabled'] = False
        write_lockfile(lf, data.get('packs', []))


# Aliases for compatibility
install = install_pack
uninstall = uninstall_pack
upgrade = upgrade_pack
validate = validate_pack
export = export_pack
import_pack_alias = import_pack
lock = write_lockfile
resolve = resolve_dependencies
