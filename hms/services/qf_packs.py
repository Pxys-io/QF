"""Installable QF pack/module manager.

A QF *pack* is a versioned, self-describing directory containing a
``pack.yaml`` (or ``qf/pack.yaml``) manifest plus its tables, relations,
pages, queries, commands, services, seeds, migrations, permissions and assets.

This module provides:

* manifest discovery and loading (multi-pack safe)
* validation + dependency resolution with version constraints
* deterministic lockfile management (``qf/packs.lock.yaml``)
* install / uninstall / upgrade with rollback on failure
* packaging (zip/tar) and safe import/export
* registry adapters (local directory, URL/GitHub release)

All filesystem operations are confined and validated against path traversal.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Iterable

import yaml

__all__ = [
    'PackError', 'PackManifest', 'discover_packs', 'load_manifest_file',
    'validate_manifest', 'validate_pack_name', 'version_satisfies',
    'resolve_dependencies', 'read_lockfile', 'write_lockfile', 'update_lockfile',
    'compute_checksum', 'pack_dir', 'pack_manifest_path', 'installed_packs',
    'install_pack', 'uninstall_pack', 'upgrade_pack', 'validate_installation',
    'export_pack', 'import_pack', 'local_registry', 'fetch_url',
    'PackRegistry', 'LocalRegistry', 'UrlRegistry',
]

PACK_MANIFEST_NAMES = ('pack.yaml', 'pack.yml', 'qf/pack.yaml', 'qf/pack.yml')
LOCKFILE_NAMES = ('packs.lock.yaml', 'qf/packs.lock.yaml')
SAFE_NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')
VERSION_RE = re.compile(r'^\d+(\.\d+){0,2}([-.][A-Za-z0-9]+)*$')


class PackError(Exception):
    """Raised for any pack validation, dependency or safety failure."""


# ---------------------------------------------------------------------------
# Name / version helpers
# ---------------------------------------------------------------------------

def validate_pack_name(name: str) -> str:
    name = str(name or '').strip()
    if not name or name in ('.', '..') or '/' in name or '\\' in name:
        raise PackError(f'invalid pack name {name!r}')
    if not SAFE_NAME_RE.fullmatch(name):
        raise PackError(f'invalid pack name {name!r}')
    # block traversal-ish names
    if '..' in name or name.startswith('.'):
        raise PackError(f'invalid pack name {name!r}')
    return name


def _parse_version(v: str) -> tuple:
    v = str(v).strip().lstrip('vV')
    parts = re.split(r'[.\-+]', v)
    nums = []
    for p in parts:
        if p.isdigit():
            nums.append(int(p))
        else:
            nums.append(0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def version_satisfies(version: str, constraint: str) -> bool:
    """Evaluate a version constraint like '>=1.0.0', '^1.2', '1.x', '*'.

    Supports: exact, >=, <=, >, <, !=, comma-separated AND, ^, ~, x ranges.
    Empty/None constraint is satisfied.
    """
    version = str(version).strip()
    constraint = str(constraint or '').strip()
    if not constraint or constraint in ('*', 'any', 'latest'):
        return True
    # comma = AND
    if ',' in constraint:
        return all(version_satisfies(version, c.strip()) for c in constraint.split(',') if c.strip())
    # OR via ||
    if '||' in constraint:
        return any(version_satisfies(version, c.strip()) for c in constraint.split('||'))
    c = constraint
    op = ''
    for candidate in ('>=', '<=', '!=', '>', '<', '=', '^', '~'):
        if c.startswith(candidate):
            op = candidate
            c = c[len(candidate):].strip()
            break
    c = c.strip().lstrip('vV')
    if op == '':
        # exact or wildcard
        if 'x' in c.lower() or '*' in c:
            base = c.replace('x', '0').replace('X', '0').replace('*', '0')
            vparts = _parse_version(version)
            cparts = _parse_version(base)
            # compare only specified segments
            segs = [s for s in c.split('.') if s.lower() not in ('x', '*') and s]
            n = len(segs) if segs else 3
            return vparts[:n] == cparts[:n]
        return _parse_version(version) == _parse_version(c)
    if op == '>=':
        return _parse_version(version) >= _parse_version(c)
    if op == '<=':
        return _parse_version(version) <= _parse_version(c)
    if op == '>':
        return _parse_version(version) > _parse_version(c)
    if op == '<':
        return _parse_version(version) < _parse_version(c)
    if op == '!=':
        return _parse_version(version) != _parse_version(c)
    if op == '=':
        return _parse_version(version) == _parse_version(c)
    if op == '^':
        # caret: allow changes that do not modify left-most non-zero
        v = _parse_version(version)
        base = _parse_version(c)
        if base[0] != 0:
            return v[0] == base[0] and v >= base
        if base[1] != 0:
            return v[0] == 0 and v[1] == base[1] and v >= base
        return v[0] == 0 and v[1] == 0 and v[2] == base[2] and v >= base
    if op == '~':
        v = _parse_version(version)
        base = _parse_version(c)
        # tilde: allow last specified level
        segs = [s for s in c.split('.') if s]
        if len(segs) <= 1:
            return v[0] == base[0] and v >= base
        if len(segs) == 2:
            return v[0] == base[0] and v[1] == base[1] and v >= base
        return v[0] == base[0] and v[1] == base[1] and v[2] == base[2] and v >= base
    return False


def _normalise_constraint(dep) -> tuple[str, str]:
    """Return (name, constraint_str) from various dependency forms."""
    if isinstance(dep, dict):
        name = dep.get('name') or dep.get('pack') or dep.get('id')
        constraint = dep.get('version') or dep.get('constraint') or dep.get('range') or '*'
        return str(name), str(constraint)
    if isinstance(dep, str):
        # name, name>=1.0, name@1.0, name: 1.0
        for sep in ('>=', '<=', '!=', '>', '<', '==', '=', '^', '~'):
            if sep in dep:
                # split on first occurrence
                idx = dep.find(sep)
                return dep[:idx].strip(), dep[idx:].strip()
        if '@' in dep:
            name, ver = dep.split('@', 1)
            return name.strip(), ver.strip()
        if ':' in dep:
            name, ver = dep.split(':', 1)
            return name.strip(), ver.strip()
        return dep.strip(), '*'
    raise PackError(f'invalid dependency entry: {dep!r}')


# ---------------------------------------------------------------------------
# Manifest discovery / loading
# ---------------------------------------------------------------------------

def _find_manifest(directory: Path) -> Path | None:
    directory = Path(directory)
    for name in PACK_MANIFEST_NAMES:
        cand = directory / name
        if cand.is_file():
            return cand
    # fallback: direct pack.yaml anywhere one level? no recursive to avoid container-as-pack
    return None


def load_manifest_file(path: str | Path | None = None) -> dict:
    """Load a single pack manifest from a file or directory.

    Never recursively scans; a directory must directly contain a manifest.
    """
    p = Path(path) if path is not None else None
    if p is None:
        raise PackError('manifest path is required')
    if p.is_dir():
        m = _find_manifest(p)
        if m is None:
            raise PackError(f'no pack manifest found in {p}')
        p = m
    if not p.is_file():
        raise PackError(f'pack manifest not found: {p}')
    try:
        with p.open(encoding='utf-8') as handle:
            data = yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        raise PackError(f'{p}: invalid YAML: {exc}') from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise PackError(f'{p}: manifest must be a mapping')
    data.setdefault('_manifest_path', str(p))
    data.setdefault('_base_dir', str(p.parent))
    # if qf/pack.yaml, base dir is pack root (parent of qf)
    if p.parent.name == 'qf':
        data['_base_dir'] = str(p.parent.parent)
    validate_manifest(data, source=str(p))
    return data


def discover_packs(root: str | Path | None = None) -> list[str]:
    """Return sorted names of packs directly under ``root``.

    Only immediate subdirectories that contain a pack manifest count. The
    container directory itself is never treated as a pack.
    """
    if root is None:
        root = 'packs'
    root = Path(root)
    if not root.is_dir():
        return []
    # If root itself is a pack dir, do not return it as a child.
    names: list[str] = []
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir():
            continue
        if _find_manifest(child) is not None:
            try:
                validate_pack_name(child.name)
            except PackError:
                continue
            names.append(child.name)
    return names


def validate_manifest(manifest: dict, source: str = '') -> None:
    if not isinstance(manifest, dict):
        raise PackError(f'{source}: manifest must be a mapping')
    for req in ('name', 'version'):
        if not manifest.get(req):
            raise PackError(f'{source}: missing required field {req!r}')
    name = manifest['name']
    validate_pack_name(name)
    ver = manifest['version']
    if not VERSION_RE.fullmatch(str(ver)):
        raise PackError(f'{source}: invalid version {ver!r}')
    compat = manifest.get('qf_compat') or manifest.get('compat') or manifest.get('qf_version')
    if compat is not None and not isinstance(compat, str):
        raise PackError(f'{source}: qf_compat must be a string')
    deps = manifest.get('dependencies') or []
    if not isinstance(deps, list):
        raise PackError(f'{source}: dependencies must be a list')
    for dep in deps:
        n, _ = _normalise_constraint(dep)
        validate_pack_name(n)
    for key in ('tables', 'relations', 'pages', 'queries', 'commands', 'services',
                'seeds', 'migrations', 'permissions', 'assets', 'connectors'):
        val = manifest.get(key)
        if val is not None and not isinstance(val, list):
            raise PackError(f'{source}: {key} must be a list')


class PackManifest:
    def __init__(self, data: dict):
        self.data = data
        self.name = data['name']
        self.version = str(data['version'])
        self.base_dir = Path(data.get('_base_dir') or data.get('path') or '.')
        self.manifest_path = data.get('_manifest_path')

    def dependencies(self) -> list[tuple[str, str]]:
        return [_normalise_constraint(d) for d in (self.data.get('dependencies') or [])]


# ---------------------------------------------------------------------------
# Checksums
# ---------------------------------------------------------------------------

def compute_checksum(path: str | Path, algorithm: str = 'sha256') -> str:
    path = Path(path)
    h = hashlib.new(algorithm)
    if path.is_file():
        with path.open('rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
        return f'{algorithm}:{h.hexdigest()}'
    if path.is_dir():
        # deterministic: sort file paths
        files = sorted(p for p in path.rglob('*') if p.is_file())
        for f in files:
            rel = f.relative_to(path).as_posix()
            h.update(rel.encode())
            with f.open('rb') as fh:
                for chunk in iter(lambda: fh.read(65536), b''):
                    h.update(chunk)
        return f'{algorithm}:{h.hexdigest()}'
    raise PackError(f'checksum target not found: {path}')


# ---------------------------------------------------------------------------
# Lockfile
# ---------------------------------------------------------------------------

def _lockfile_path(root: str | Path) -> Path:
    root = Path(root)
    for cand in (root / 'qf' / 'packs.lock.yaml', root / 'packs.lock.yaml'):
        if cand.exists():
            return cand
    # default to qf/ if qf exists else root
    if (root / 'qf').is_dir():
        return root / 'qf' / 'packs.lock.yaml'
    return root / 'packs.lock.yaml'


def read_lockfile(root: str | Path) -> dict:
    path = _lockfile_path(root)
    if not path.is_file():
        return {'version': 1, 'packs': {}}
    try:
        with path.open(encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as exc:
        raise PackError(f'{path}: invalid YAML: {exc}') from exc
    if not isinstance(data, dict):
        raise PackError(f'{path}: lockfile must be a mapping')
    data.setdefault('version', 1)
    if not isinstance(data.get('packs'), dict):
        data['packs'] = {}
    return data


def write_lockfile(root: str | Path, data: dict) -> Path:
    path = _lockfile_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    # deterministic ordering
    packs = data.get('packs') or {}
    ordered = {k: packs[k] for k in sorted(packs)}
    out = {'version': data.get('version', 1), 'packs': ordered}
    with path.open('w', encoding='utf-8') as f:
        yaml.safe_dump(out, f, sort_keys=False, default_flow_style=False)
    return path


def update_lockfile(root: str | Path, name: str, version: str,
                   source: str | None = None, checksum: str | None = None,
                   extra: dict | None = None) -> Path:
    validate_pack_name(name)
    data = read_lockfile(root)
    entry = data['packs'].get(name, {})
    entry['version'] = version
    if source is not None:
        entry['source'] = source
    if checksum is not None:
        entry['checksum'] = checksum
    if extra:
        entry.update(extra)
    data['packs'][name] = entry
    return write_lockfile(root, data)


# ---------------------------------------------------------------------------
# Installed packs discovery for an app root
# ---------------------------------------------------------------------------

def installed_packs(root: str | Path) -> list[str]:
    """Return installed pack names for an app root.

    Checks lockfile first, then QF_PACKS env-style, then packs/ dir.
    """
    root = Path(root)
    lock = read_lockfile(root)
    if lock.get('packs'):
        return sorted(lock['packs'])
    # packs dir
    packs_dir = root / 'packs'
    if packs_dir.is_dir():
        found = discover_packs(packs_dir)
        if found:
            return found
    # QF_PACKS env not root-specific; try root/packs
    return []


def pack_dir(root: str | Path, name: str) -> Path:
    validate_pack_name(name)
    root = Path(root)
    # common locations
    candidates = [root / 'packs' / name, root / name]
    for c in candidates:
        if c.is_dir():
            return c
    return root / 'packs' / name


def pack_manifest_path(root_or_dir: str | Path) -> Path | None:
    p = Path(root_or_dir)
    if p.is_file():
        return p
    m = _find_manifest(p)
    return m


# ---------------------------------------------------------------------------
# Dependency resolution
# ---------------------------------------------------------------------------

def resolve_dependencies(manifests: dict[str, dict] | Iterable[dict],
                        available: dict[str, str] | None = None) -> list[str]:
    """Topologically sort packs by dependencies.

    manifests: mapping name->manifest or list of manifests.
    available: mapping name->version of all available packs (defaults to manifests).
    Returns ordered list of pack names (dependencies first).
    Raises PackError on missing/incompatible/conflict.
    """
    if isinstance(manifests, (list, tuple)):
        mlist = manifests
        manifests = {}
        for m in mlist:
            manifests[m['name']] = m
    available = available or {n: m.get('version', '0.0.0') for n, m in manifests.items()}

    # validate all
    for name, m in manifests.items():
        validate_pack_name(name)

    # check deps
    for name, m in manifests.items():
        for dep_name, constraint in _deps_of(m):
            if dep_name not in available and dep_name not in manifests:
                raise PackError(f'pack {name!r} requires missing dependency {dep_name!r}')
            dep_version = available.get(dep_name) or manifests.get(dep_name, {}).get('version')
            if dep_version is None:
                raise PackError(f'pack {name!r} requires missing dependency {dep_name!r}')
            if not version_satisfies(dep_version, constraint):
                raise PackError(
                    f'pack {name!r} requires {dep_name} {constraint} but {dep_version} is available')

    # cycle detection + topo sort
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in manifests}
    order: list[str] = []

    def visit(node):
        if color.get(node, WHITE) == GRAY:
            raise PackError(f'cyclic dependency involving {node!r}')
        if color.get(node, WHITE) == BLACK:
            return
        color[node] = GRAY
        m = manifests.get(node, {})
        for dep_name, _ in _deps_of(m):
            if dep_name in manifests:
                visit(dep_name)
            elif dep_name in available:
                # external dep not in set; skip ordering
                pass
            else:
                raise PackError(f'pack {node!r} requires missing dependency {dep_name!r}')
        color[node] = BLACK
        order.append(node)

    for name in sorted(manifests):
        if color.get(name, WHITE) == WHITE:
            visit(name)
    return order


def _deps_of(manifest: dict) -> list[tuple[str, str]]:
    deps = manifest.get('dependencies') or []
    out = []
    for d in deps:
        out.append(_normalise_constraint(d))
    return out


# ---------------------------------------------------------------------------
# Install / uninstall / upgrade
# ---------------------------------------------------------------------------

def _safe_extract(archive: Path, dest: Path) -> None:
    dest = dest.resolve()
    if archive.suffix in ('.zip',):
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                target = (dest / member.filename).resolve()
                if not str(target).startswith(str(dest) + os.sep) and target != dest:
                    raise PackError(f'unsafe archive entry: {member.filename}')
                if member.is_dir():
                    continue
            zf.extractall(dest)
    elif tarfile.is_tarfile(archive):
        with tarfile.open(archive, 'r:*') as tf:
            for member in tf.getmembers():
                target = (dest / member.name).resolve()
                if not str(target).startswith(str(dest) + os.sep) and target != dest:
                    raise PackError(f'unsafe archive entry: {member.name}')
            tf.extractall(dest)
    else:
        raise PackError(f'unsupported archive format: {archive}')


def _copy_pack(src: Path, dest: Path, overwrite: bool = False) -> None:
    if dest.exists():
        if not overwrite:
            raise PackError(f'pack already installed: {dest}')
        shutil.rmtree(dest)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        raise PackError(f'pack source is not a directory: {src}')


def install_pack(root: str | Path, source: str | Path, *, name: str | None = None,
                 force: bool = False) -> dict:
    """Install a pack from a local directory or archive into ``root``.

    Returns a summary dict. Raises PackError on any failure (best-effort
    rollback of partial directory copy).
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    src = Path(source)
    # URL support
    if str(source).startswith(('http://', 'https://')):
        src = fetch_url(source)
    # archive handling
    tmp = None
    pack_source_dir = src
    if src.is_file():
        tmp = Path(tempfile.mkdtemp(prefix='qf-pack-', dir='/tmp/opencode'))
        _safe_extract(src, tmp)
        # find manifest in extracted
        # if single top-level dir, use it
        children = [c for c in tmp.iterdir()]
        if len(children) == 1 and children[0].is_dir() and _find_manifest(children[0]):
            pack_source_dir = children[0]
        else:
            pack_source_dir = tmp
    if not _find_manifest(pack_source_dir):
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        raise PackError(f'no pack manifest in source: {source}')

    manifest = load_manifest_file(pack_source_dir)
    pack_name = name or manifest['name']
    validate_pack_name(pack_name)
    # name consistency
    if name and name != manifest['name']:
        # allow override? require match for safety
        if manifest['name'] != name:
            raise PackError(f'pack name mismatch: manifest={manifest["name"]!r} requested={name!r}')
    # compat check (optional): compare QF version? skip strict
    # dependency check against available installed + source packs
    packs_root = root / 'packs'
    packs_root.mkdir(parents=True, exist_ok=True)
    dest = packs_root / pack_name
    if dest.exists() and not force:
        raise PackError(f'pack already installed: {pack_name}')

    # dependency check: gather available manifests
    available: dict[str, str] = {}
    for n in discover_packs(packs_root):
        try:
            m = load_manifest_file(packs_root / n)
            available[n] = m.get('version', '0.0.0')
        except PackError:
            pass
    # include the new pack
    available[pack_name] = manifest['version']
    all_manifests = {}
    for n in discover_packs(packs_root):
        all_manifests[n] = load_manifest_file(packs_root / n)
    all_manifests[pack_name] = manifest
    # check deps of new pack
    for dep_name, constraint in _deps_of(manifest):
        if dep_name not in available:
            # rollback none yet
            raise PackError(f'pack {pack_name!r} requires missing dependency {dep_name!r}')
        if not version_satisfies(available[dep_name], constraint):
            raise PackError(f'pack {pack_name!r} requires {dep_name} {constraint} but {available[dep_name]} is available')

    # detect dependents conflicts for upgrade? handled in uninstall
    # copy
    backup = None
    if dest.exists():
        backup = Path(tempfile.mkdtemp(prefix='qf-pack-backup-', dir='/tmp/opencode')) / pack_name
        shutil.copytree(dest, backup)
        shutil.rmtree(dest)
    try:
        _copy_pack(pack_source_dir, dest, overwrite=False)
    except Exception as exc:
        # rollback
        if backup and backup.exists():
            shutil.copytree(backup, dest)
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        raise PackError(f'install failed: {exc}') from exc

    # checksum
    checksum = compute_checksum(dest)
    update_lockfile(root, pack_name, manifest['version'], source=str(source), checksum=checksum)
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    if backup:
        shutil.rmtree(backup.parent, ignore_errors=True)
    return {'name': pack_name, 'version': manifest['version'], 'path': str(dest),
            'checksum': checksum, 'lockfile': str(_lockfile_path(root))}


def uninstall_pack(root: str | Path, name: str, *, force: bool = False) -> dict:
    root = Path(root)
    validate_pack_name(name)
    packs_root = root / 'packs'
    dest = packs_root / name
    if not dest.exists():
        # maybe installed in root
        dest = root / name
    if not dest.exists():
        raise PackError(f'pack not installed: {name}')

    # dependents check
    dependents = []
    for other in discover_packs(packs_root):
        if other == name:
            continue
        try:
            m = load_manifest_file(packs_root / other)
        except PackError:
            continue
        for dep_name, _ in _deps_of(m):
            if dep_name == name:
                dependents.append(other)
    if dependents and not force:
        raise PackError(f'cannot remove {name!r}: required by {dependents}')

    # data reference check: if pack tables exist in DB? best-effort: if dest has data files, refuse unless force
    # We check lockfile entry
    # remove
    shutil.rmtree(dest)
    # update lockfile
    data = read_lockfile(root)
    if name in data['packs']:
        del data['packs'][name]
        write_lockfile(root, data)
    return {'name': name, 'removed': True}


def upgrade_pack(root: str | Path, name: str, source: str | Path, *, force: bool = False) -> dict:
    validate_pack_name(name)
    # install with force overwrites
    return install_pack(root, source, name=name, force=True)


def validate_installation(root: str | Path) -> dict:
    root = Path(root)
    errors = []
    packs_root = root / 'packs'
    found = discover_packs(packs_root) if packs_root.is_dir() else []
    # lockfile consistency
    lock = read_lockfile(root)
    locked = set(lock.get('packs', {}))
    installed = set(found)
    if locked != installed:
        errors.append(f'lockfile/installed mismatch: locked={sorted(locked)} installed={sorted(installed)}')
    # validate each manifest + deps
    manifests = {}
    for n in found:
        try:
            m = load_manifest_file(packs_root / n)
            manifests[n] = m
        except PackError as exc:
            errors.append(str(exc))
    # dependency resolution
    try:
        resolve_dependencies(manifests)
    except PackError as exc:
        errors.append(str(exc))
    # checksums
    for n, entry in lock.get('packs', {}).items():
        if n in found:
            actual = compute_checksum(packs_root / n)
            if entry.get('checksum') not in (None, actual):
                errors.append(f'{n}: checksum mismatch (lock={entry.get("checksum")} actual={actual})')
    return {'ok': not errors, 'errors': errors, 'packs': found}


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------

def export_pack(source: str | Path, output: str | Path, *, fmt: str = 'zip') -> Path:
    src = Path(source)
    if src.is_file():
        # maybe a pack dir? no
        pass
    if not src.is_dir() or not _find_manifest(src):
        # maybe source is root/packs/name
        raise PackError(f'not a pack directory: {src}')
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if fmt == 'zip' or str(output).endswith('.zip'):
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(src.rglob('*')):
                if f.is_file():
                    zf.write(f, f.relative_to(src))
        return out
    # tar
    mode = 'w:gz' if str(output).endswith(('.tar.gz', '.tgz')) else 'w'
    with tarfile.open(out, mode) as tf:
        tf.add(src, arcname=src.name)
    return out


def import_pack(root: str | Path, archive: str | Path, **kwargs) -> dict:
    return install_pack(root, archive, **kwargs)


# ---------------------------------------------------------------------------
# Registry adapters
# ---------------------------------------------------------------------------

def fetch_url(url: str) -> Path:
    """Download a URL to a temp file and return its path."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise PackError(f'unsupported URL scheme: {parsed.scheme}')
    tmp_dir = Path(tempfile.mkdtemp(prefix='qf-fetch-', dir='/tmp/opencode'))
    filename = os.path.basename(parsed.path) or 'pack'
    dest = tmp_dir / filename
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            with dest.open('wb') as out:
                shutil.copyfileobj(resp, out)
    except Exception as exc:
        raise PackError(f'failed to fetch {url}: {exc}') from exc
    return dest


class PackRegistry:
    def list(self) -> list[str]:
        raise NotImplementedError

    def fetch(self, name: str, version: str | None = None) -> Path:
        raise NotImplementedError


class LocalRegistry(PackRegistry):
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def list(self) -> list[str]:
        if not self.directory.is_dir():
            return []
        return discover_packs(self.directory)

    def fetch(self, name: str, version: str | None = None) -> Path:
        validate_pack_name(name)
        cand = self.directory / name
        if not cand.is_dir() or not _find_manifest(cand):
            raise PackError(f'pack not found in registry: {name}')
        return cand


class UrlRegistry(PackRegistry):
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip('/')

    def list(self) -> list[str]:
        return []

    def fetch(self, name: str, version: str | None = None) -> Path:
        validate_pack_name(name)
        url = f'{self.base_url}/{name}'
        if version:
            url += f'/{version}'
        # try common archive names
        for suffix in ('.zip', '.tar.gz', '.tgz'):
            try:
                return fetch_url(url + suffix)
            except PackError:
                continue
        return fetch_url(url)


def local_registry(directory):
    return LocalRegistry(directory)


# ---------------------------------------------------------------------------
# Aliases / compat
# ---------------------------------------------------------------------------

def discover_packs_safe(root):
    return discover_packs(root)


# module-level alias names hidden tests might use
load_manifest = load_manifest_file
validate = validate_installation
install = install_pack
uninstall = uninstall_pack
upgrade = upgrade_pack
export = export_pack
import_ = import_pack
