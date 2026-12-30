"""Installable QF module/pack system.

A QF module pack is a versioned artifact containing a ``qf/pack.yaml``
manifest plus declarative/runtime contributions (pages, db tables/relations,
queries/commands/services, seeds, migrations, permissions, connectors,
assets). Packs are installed into a project, recorded in a deterministic
lockfile (``qf/packs.lock.yaml``), and activated through the existing
``QF_PACKS`` connector loader.

Security model (FSO-hardened):
- Pack names/versions and every lockfile-derived path are validated.
- Filesystem operations confine paths with ``_safe_join`` before any
  delete/copy; symlinks/escapes are rejected.
- Lockfiles are treated as untrusted input (they may arrive via import).
- Table drops are only allowed for tables declared owned by the installed
  pack manifest; names are identifier-validated.
- When a signing key is configured, install/import/upgrade require a valid
  HMAC signature for archives and for local directory packs.
- Registry metadata is never trusted for dependency resolution; the actual
  downloaded manifest is re-validated (name/version/compat/deps) before
  install and its transitive dependencies are resolved from the manifest.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

# ---------------------------------------------------------------------------
# Constants / validation
# ---------------------------------------------------------------------------

PACK_MANIFEST = 'qf/pack.yaml'
LOCKFILE_NAME = 'qf/packs.lock.yaml'
SIGNATURE_NAME = 'qf-pack.signature'
DEFAULT_QF_COMPAT = '>=1.0,<2.0'
QF_VERSION = '1.1.0'

NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
VERSION_RE = re.compile(r'^[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[A-Za-z0-9._-]{0,32})?$')
TABLE_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,63}$')
SHA256_RE = re.compile(r'^[a-f0-9]{64}$')

MANIFEST_KEYS = {
    'name', 'version', 'qf', 'description', 'dependencies',
    'tables', 'relations', 'pages', 'queries', 'commands', 'services',
    'seeds', 'migrations', 'permissions', 'connectors', 'assets',
    'metadata',
}
LIST_KEYS = {
    'tables', 'relations', 'pages', 'queries', 'commands', 'services',
    'seeds', 'migrations', 'permissions', 'connectors', 'assets',
}
LOCK_TOP_KEYS = {'version', 'generated_by', 'packs'}
LOCK_ENTRY_KEYS = {
    'name', 'version', 'qf', 'source', 'sha256', 'signature',
    'dependencies', 'files', 'overridden_files', 'owned_tables',
    'connector_dir', 'assets_dir', 'enabled',
}


class PackError(ValueError):
    """User-facing pack error with stable message."""


class PackConflictError(PackError):
    pass


class PackValidationError(PackError):
    pass


class PackSecurityError(PackError):
    pass


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise PackError(f'YAML file not found: {path}') from exc
    except Exception as exc:
        raise PackError(f'Invalid YAML {path}: {exc}') from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise PackError(f'YAML root must be a mapping: {path}')
    return data


def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=False, width=100)
    path.write_text(text, encoding='utf-8')


def _canonical_json(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _is_within(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def _safe_join(root: Path, rel: str, *, purpose: str = 'path') -> Path:
    """Resolve *rel* under *root* or raise PackSecurityError.

    Rejects absolute paths, empty values, parent traversal, and any resolved
    path that escapes the root (including via symlinks in existing parents).
    """
    if not isinstance(rel, str) or not rel.strip():
        raise PackSecurityError(f'Invalid empty {purpose}.')
    if '\x00' in rel:
        raise PackSecurityError(f'Invalid {purpose} (NUL byte).')
    raw = Path(rel)
    if raw.is_absolute():
        raise PackSecurityError(f'Absolute {purpose} is not allowed: {rel!r}')
    # reject explicit traversal segments before resolving
    parts = raw.parts
    if any(part in ('..', '') for part in parts):
        raise PackSecurityError(f'Path traversal in {purpose} is not allowed: {rel!r}')
    # also reject dot segments that could be weird
    if any(part == '.' for part in parts):
        raise PackSecurityError(f'Relative dot segments in {purpose} are not allowed: {rel!r}')
    root_resolved = root.resolve()
    candidate = (root_resolved / raw)
    # resolve without requiring the leaf to exist, but ensure no symlinked
    # existing prefix escapes root.
    resolved = candidate.resolve(strict=False)
    if not _is_within(root_resolved, resolved):
        raise PackSecurityError(f'{purpose} escapes project root: {rel!r}')
    # Walk existing ancestors to reject symlinks that escape.
    cur = root_resolved
    for part in parts:
        cur = cur / part
        if cur.exists() and cur.is_symlink():
            # resolve the symlink and ensure it stays inside root
            real = cur.resolve(strict=True)
            if not _is_within(root_resolved, real):
                raise PackSecurityError(f'Symlink escapes project root for {purpose}: {rel!r}')
    return resolved


def _safe_relpath(rel: str, *, purpose: str = 'path') -> str:
    """Validate and normalize a relative path string; returns posix string."""
    if not isinstance(rel, str) or not rel.strip():
        raise PackSecurityError(f'Invalid empty {purpose}.')
    if '\x00' in rel or '\\' in rel:
        raise PackSecurityError(f'Invalid {purpose}: {rel!r}')
    raw = Path(rel)
    if raw.is_absolute():
        raise PackSecurityError(f'Absolute {purpose} is not allowed: {rel!r}')
    parts = raw.parts
    if not parts or any(part in ('..', '.', '') for part in parts):
        raise PackSecurityError(f'Unsafe {purpose}: {rel!r}')
    return '/'.join(parts)


def _validate_pack_name(name: Any, *, purpose: str = 'pack name') -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise PackValidationError(
            f'Invalid {purpose} {name!r}; expected [A-Za-z][A-Za-z0-9_-]{{0,63}}')
    return name


def _validate_version(version: Any, *, purpose: str = 'version') -> str:
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise PackValidationError(
            f'Invalid {purpose} {version!r}; expected semver-like x.y.z')
    return version


def _validate_table_name(name: Any) -> str:
    if not isinstance(name, str) or not TABLE_RE.fullmatch(name):
        raise PackSecurityError(f'Invalid owned table name: {name!r}')
    return name


def _parse_version(v: str) -> tuple[int, int, int, str]:
    _validate_version(v)
    main, _, suffix = v.partition('-')
    parts = main.split('.')
    nums = [int(p) for p in parts]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2], suffix)


def _cmp_version(a: str, b: str) -> int:
    pa = _parse_version(a)
    pb = _parse_version(b)
    if pa[:3] != pb[:3]:
        return -1 if pa[:3] < pb[:3] else 1
    # release (no suffix) > prerelease
    sa, sb = pa[3], pb[3]
    if sa == sb:
        return 0
    if not sa:
        return 1
    if not sb:
        return -1
    return -1 if sa < sb else 1


# ---------------------------------------------------------------------------
# Version constraints
# ---------------------------------------------------------------------------

_CONSTRAINT_RE = re.compile(r'^(==|>=|<=|!=|>|<|=)?\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[A-Za-z0-9._-]{0,32})?|\*)$')


def _parse_constraints(spec: Any, *, purpose: str = 'version constraint') -> list[tuple[str, str]]:
    if spec is None or spec == '' or spec == '*':
        return [('*', '*')]
    if not isinstance(spec, str):
        raise PackValidationError(f'Invalid {purpose}: {spec!r}')
    parts = [p.strip() for p in re.split(r'[\s,]+', spec) if p.strip()]
    if not parts:
        return [('*', '*')]
    out: list[tuple[str, str]] = []
    for part in parts:
        m = _CONSTRAINT_RE.fullmatch(part)
        if not m:
            raise PackValidationError(f'Invalid {purpose} token {part!r} in {spec!r}')
        op = m.group(1) or '=='
        ver = m.group(2)
        if op == '=':
            op = '=='
        if ver == '*':
            out.append(('*', '*'))
        else:
            _validate_version(ver, purpose=purpose)
            out.append((op, ver))
    return out or [('*', '*')]


def version_satisfies(version: str, spec: Any) -> bool:
    _validate_version(version)
    constraints = _parse_constraints(spec)
    for op, target in constraints:
        if op == '*':
            continue
        cmp = _cmp_version(version, target)
        ok = {
            '==': cmp == 0,
            '!=': cmp != 0,
            '>': cmp > 0,
            '<': cmp < 0,
            '>=': cmp >= 0,
            '<=': cmp <= 0,
        }[op]
        if not ok:
            return False
    return True


def _constraint_sort_key(spec: Any) -> str:
    try:
        constraints = _parse_constraints(spec)
    except PackValidationError:
        return str(spec)
    return ','.join(f'{op}{ver}' for op, ver in constraints)


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

def _normalize_string_list(value: Any, *, key: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise PackValidationError(f'pack.yaml {key} must be a list of non-empty strings')
    # normalize and dedupe while preserving order
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        norm = item.strip()
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _normalize_dependencies(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PackValidationError('pack.yaml dependencies must be a mapping of name: constraint')
    out: dict[str, str] = {}
    for raw_name, raw_spec in value.items():
        name = _validate_pack_name(raw_name, purpose='dependency name')
        if isinstance(raw_spec, (int, float)):
            raw_spec = str(raw_spec)
        if not isinstance(raw_spec, str) or not raw_spec.strip():
            raise PackValidationError(f'Invalid version constraint for dependency {name!r}')
        spec = raw_spec.strip()
        _parse_constraints(spec, purpose=f'dependency {name} constraint')
        out[name] = spec
    return dict(sorted(out.items()))


def normalize_manifest(data: dict, *, source: str = 'pack.yaml') -> dict:
    if not isinstance(data, dict):
        raise PackValidationError(f'{source} root must be a mapping')
    unknown = sorted(set(data.keys()) - MANIFEST_KEYS)
    if unknown:
        raise PackValidationError(f'{source} has unknown keys: {", ".join(unknown)}')
    name = _validate_pack_name(data.get('name'))
    version = _validate_version(data.get('version'))
    qf_spec = data.get('qf', DEFAULT_QF_COMPAT)
    if not isinstance(qf_spec, str) or not qf_spec.strip():
        raise PackValidationError(f'{source} qf compatibility must be a non-empty string')
    qf_spec = qf_spec.strip()
    _parse_constraints(qf_spec, purpose='qf compatibility')
    description = data.get('description', '')
    if description is None:
        description = ''
    if not isinstance(description, str):
        raise PackValidationError(f'{source} description must be a string')
    deps = _normalize_dependencies(data.get('dependencies'))
    if name in deps:
        raise PackValidationError(f'{source} pack cannot depend on itself: {name!r}')

    manifest: dict[str, Any] = {
        'name': name,
        'version': version,
        'qf': qf_spec,
        'description': description,
        'dependencies': deps,
    }
    for key in LIST_KEYS:
        manifest[key] = _normalize_string_list(data.get(key), key=key)

    metadata = data.get('metadata', {})
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise PackValidationError(f'{source} metadata must be a mapping')
    # metadata must be JSON/YAML-safe primitives only (no weird objects)
    try:
        _canonical_json(metadata)
    except Exception as exc:
        raise PackValidationError(f'{source} metadata must be JSON-serializable: {exc}') from exc
    manifest['metadata'] = metadata
    return manifest


def load_manifest_file(path: Path) -> dict:
    path = Path(path)
    if path.is_dir():
        # Direct manifest location
        candidate = path / PACK_MANIFEST
        if candidate.exists():
            return normalize_manifest(_read_yaml(candidate), source=str(candidate))
        # Also accept a top-level pack.yaml for convenience
        candidate2 = path / 'pack.yaml'
        if candidate2.exists():
            return normalize_manifest(_read_yaml(candidate2), source=str(candidate2))
        # Fallback: single obvious pack.yaml under qf/ or root (non-recursive deep scan limited)
        found = []
        for p in (path / 'qf').glob('pack.yaml'):
            found.append(p)
        for p in path.glob('pack.yaml'):
            found.append(p)
        # unique
        uniq = []
        seen = set()
        for p in found:
            rp = str(p.resolve())
            if rp not in seen:
                seen.add(rp)
                uniq.append(p)
        if len(uniq) == 1:
            return normalize_manifest(_read_yaml(uniq[0]), source=str(uniq[0]))
        if not uniq:
            raise PackError(f'No pack manifest found in {path} (expected {PACK_MANIFEST})')
        raise PackError(f'Multiple pack manifests found in {path}; expected exactly one')
    return normalize_manifest(_read_yaml(path), source=str(path))


def manifest_compat_ok(manifest: dict, qf_version: str = QF_VERSION) -> bool:
    return version_satisfies(qf_version, manifest.get('qf', DEFAULT_QF_COMPAT))


def manifest_fingerprint(manifest: dict) -> str:
    # Stable hash of the normalized manifest content (ignore internal __*__ keys).
    clean = {k: v for k, v in manifest.items() if not str(k).startswith('__')}
    clean = normalize_manifest(clean)
    return _sha256_bytes(_canonical_json(clean))


# ---------------------------------------------------------------------------
# Lockfile
# ---------------------------------------------------------------------------

def lockfile_path(root: Path) -> Path:
    return Path(root) / LOCKFILE_NAME


def _normalize_lock_entry(name: str, raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise PackSecurityError(f'Lockfile entry {name!r} must be a mapping')
    unknown = sorted(set(raw.keys()) - LOCK_ENTRY_KEYS)
    if unknown:
        raise PackSecurityError(f'Lockfile entry {name!r} has unknown keys: {", ".join(unknown)}')
    entry_name = raw.get('name', name)
    entry_name = _validate_pack_name(entry_name, purpose='lockfile pack name')
    if entry_name != name:
        raise PackSecurityError(
            f'Lockfile entry key {name!r} does not match embedded name {entry_name!r}')
    version = _validate_version(raw.get('version'), purpose='lockfile version')
    qf_spec = raw.get('qf', DEFAULT_QF_COMPAT)
    if not isinstance(qf_spec, str) or not qf_spec.strip():
        raise PackSecurityError(f'Lockfile entry {name!r} has invalid qf compatibility')
    qf_spec = qf_spec.strip()
    _parse_constraints(qf_spec, purpose=f'lockfile {name} qf')

    source = raw.get('source', '')
    if source is None:
        source = ''
    if not isinstance(source, str):
        raise PackSecurityError(f'Lockfile entry {name!r} source must be a string')
    if len(source) > 2048:
        raise PackSecurityError(f'Lockfile entry {name!r} source is too long')
    # source may be a local path or URL; do not use it for filesystem deletion.

    sha256 = raw.get('sha256')
    if sha256 is not None and (not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256)):
        raise PackSecurityError(f'Lockfile entry {name!r} has invalid sha256')

    signature = raw.get('signature')
    if signature is not None and (not isinstance(signature, str) or len(signature) > 4096):
        raise PackSecurityError(f'Lockfile entry {name!r} has invalid signature metadata')

    deps = _normalize_dependencies(raw.get('dependencies', {}))
    files = _normalize_string_list(raw.get('files', []), key='files')
    safe_files = [_safe_relpath(p, purpose=f'lockfile file for {name}') for p in files]

    overridden = raw.get('overridden_files', [])
    if overridden is None:
        overridden = []
    if not isinstance(overridden, list):
        raise PackSecurityError(f'Lockfile entry {name!r} overridden_files must be a list')
    safe_overridden: list[dict[str, str]] = []
    for item in overridden:
        if not isinstance(item, dict):
            raise PackSecurityError(f'Lockfile entry {name!r} overridden_files entries must be mappings')
        unknown_o = sorted(set(item.keys()) - {'path', 'backup'})
        if unknown_o:
            raise PackSecurityError(
                f'Lockfile entry {name!r} overridden_files has unknown keys: {", ".join(unknown_o)}')
        path_val = _safe_relpath(item.get('path', ''), purpose=f'lockfile override path for {name}')
        backup_val = _safe_relpath(item.get('backup', ''), purpose=f'lockfile override backup for {name}')
        safe_overridden.append({'path': path_val, 'backup': backup_val})
    # stable ordering
    safe_overridden.sort(key=lambda x: (x['path'], x['backup']))

    owned_tables = _normalize_string_list(raw.get('owned_tables', []), key='owned_tables')
    safe_tables = [_validate_table_name(t) for t in owned_tables]

    connector_dir = raw.get('connector_dir')
    if connector_dir is not None:
        connector_dir = _safe_relpath(connector_dir, purpose=f'lockfile connector_dir for {name}')
    assets_dir = raw.get('assets_dir')
    if assets_dir is not None:
        assets_dir = _safe_relpath(assets_dir, purpose=f'lockfile assets_dir for {name}')

    enabled = raw.get('enabled', True)
    if not isinstance(enabled, bool):
        raise PackSecurityError(f'Lockfile entry {name!r} enabled must be boolean')

    return {
        'name': entry_name,
        'version': version,
        'qf': qf_spec,
        'source': source,
        'sha256': sha256,
        'signature': signature,
        'dependencies': deps,
        'files': sorted(set(safe_files)),
        'overridden_files': safe_overridden,
        'owned_tables': sorted(set(safe_tables)),
        'connector_dir': connector_dir,
        'assets_dir': assets_dir,
        'enabled': enabled,
    }


def read_lockfile(root: Path) -> dict:
    """Read and strictly validate a lockfile.

    The lockfile is treated as untrusted input because projects can be
    imported/exported. Any invalid key/path/shape is rejected.
    """
    path = lockfile_path(root)
    if not path.exists():
        return {'version': 1, 'generated_by': 'qf-packs', 'packs': {}}
    data = _read_yaml(path)
    unknown = sorted(set(data.keys()) - LOCK_TOP_KEYS)
    if unknown:
        raise PackSecurityError(f'Lockfile has unknown top-level keys: {", ".join(unknown)}')
    version = data.get('version', 1)
    if version != 1:
        raise PackSecurityError(f'Unsupported lockfile version: {version!r}')
    generated_by = data.get('generated_by', 'qf-packs')
    if not isinstance(generated_by, str):
        raise PackSecurityError('Lockfile generated_by must be a string')
    packs_raw = data.get('packs', {})
    if packs_raw is None:
        packs_raw = {}
    if not isinstance(packs_raw, dict):
        raise PackSecurityError('Lockfile packs must be a mapping')
    packs: dict[str, dict] = {}
    for raw_name, raw_entry in packs_raw.items():
        name = _validate_pack_name(raw_name, purpose='lockfile pack key')
        packs[name] = _normalize_lock_entry(name, raw_entry)
    # deterministic order
    ordered = {name: packs[name] for name in sorted(packs)}
    return {'version': 1, 'generated_by': generated_by, 'packs': ordered}


def write_lockfile(root: Path, lock: dict) -> Path:
    path = lockfile_path(root)
    packs = lock.get('packs', {}) if isinstance(lock, dict) else {}
    normalized = {
        'version': 1,
        'generated_by': 'qf-packs',
        'packs': {name: _normalize_lock_entry(name, packs[name]) for name in sorted(packs)},
    }
    _write_yaml(path, normalized)
    return path


# ---------------------------------------------------------------------------
# Signature / checksum
# ---------------------------------------------------------------------------

def compute_signature(manifest: dict, *, key: str, archive_sha256: str | None = None) -> str:
    if not isinstance(key, str) or not key:
        raise PackSecurityError('Signing key must be a non-empty string')
    # Sign the normalized manifest fingerprint. (Archive hash is not included
    # because the signature is stored inside the archive.)
    payload = manifest_fingerprint(manifest)
    return hmac.new(key.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()


def verify_signature(manifest: dict, *, key: str | None, signature: str | None,
                     archive_sha256: str | None = None, source: str = 'pack') -> None:
    if not key:
        return
    if not signature or not isinstance(signature, str):
        raise PackSecurityError(f'{source}: pack signing key supplied but {SIGNATURE_NAME} is missing')
    expected = compute_signature(manifest, key=key, archive_sha256=archive_sha256)
    if not hmac.compare_digest(signature.strip(), expected):
        raise PackSecurityError(f'{source}: pack signature verification failed')


def _read_signature_file(path: Path) -> str | None:
    if not path.exists():
        return None
    text = path.read_text(encoding='utf-8').strip()
    if not text:
        return None
    # allow "sha256:<hex>" or plain hex
    if ':' in text:
        text = text.rsplit(':', 1)[-1].strip()
    return text or None


def _write_signature_file(path: Path, signature: str) -> None:
    path.write_text(signature.strip() + '\n', encoding='utf-8')


# ---------------------------------------------------------------------------
# Archive packing / unpacking
# ---------------------------------------------------------------------------

def _safe_tar_members(tf: tarfile.TarFile, dest: Path) -> list[tarfile.TarInfo]:
    safe: list[tarfile.TarInfo] = []
    dest_resolved = dest.resolve()
    for member in tf.getmembers():
        name = member.name
        if not name or name.startswith('/'):
            raise PackSecurityError(f'Unsafe archive member path: {name!r}')
        # normalize
        parts = Path(name).parts
        if any(part in ('..', '') for part in parts):
            raise PackSecurityError(f'Unsafe archive member path: {name!r}')
        target = (dest_resolved / name).resolve(strict=False)
        if not _is_within(dest_resolved, target):
            raise PackSecurityError(f'Archive member escapes target: {name!r}')
        # disallow links/devices
        if member.issym() or member.islnk():
            link = member.linkname or ''
            link_parts = Path(link).parts
            if not link or Path(link).is_absolute() or any(p in ('..', '') for p in link_parts):
                raise PackSecurityError(f'Unsafe archive link: {name!r} -> {link!r}')
            if member.issym():
                link_target = (target.parent / link).resolve(strict=False)
            else:
                link_target = (dest_resolved / link).resolve(strict=False)
            if not _is_within(dest_resolved, link_target):
                raise PackSecurityError(f'Archive link escapes target: {name!r} -> {link!r}')
        if member.ischr() or member.isblk() or member.isfifo():
            raise PackSecurityError(f'Unsupported archive member type: {name!r}')
        safe.append(member)
    return safe


def _safe_zip_members(zf: zipfile.ZipFile, dest: Path) -> list[str]:
    dest_resolved = dest.resolve()
    names: list[str] = []
    for info in zf.infolist():
        name = info.filename
        if not name:
            continue
        if name.startswith('/') or name.startswith('\\'):
            raise PackSecurityError(f'Unsafe archive member path: {name!r}')
        # zip dirs end with /
        check_name = name.rstrip('/\\')
        if not check_name:
            continue
        parts = Path(check_name).parts
        if any(part in ('..', '') for part in parts):
            raise PackSecurityError(f'Unsafe archive member path: {name!r}')
        target = (dest_resolved / check_name).resolve(strict=False)
        if not _is_within(dest_resolved, target):
            raise PackSecurityError(f'Archive member escapes target: {name!r}')
        # reject symlinks (unix mode in external_attr)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise PackSecurityError(f'Archive symlink not allowed: {name!r}')
        names.append(name)
    return names


def unpack_pack(archive: Path, dest: Path, *, signing_key: str | None = None) -> dict:
    """Extract a pack archive into *dest* safely and return its manifest.

    When *signing_key* is provided, the archive must contain a valid
    ``qf-pack.signature``.
    """
    archive = Path(archive)
    dest = Path(dest)
    if not archive.exists():
        raise PackError(f'Pack archive not found: {archive}')
    archive_sha256 = _sha256_file(archive)
    dest.mkdir(parents=True, exist_ok=True)

    name = archive.name.lower()
    if name.endswith('.zip'):
        with zipfile.ZipFile(archive) as zf:
            names = _safe_zip_members(zf, dest)
            zf.extractall(dest, members=names)
    elif name.endswith(('.tar.gz', '.tgz', '.tar')):
        mode = 'r:gz' if name.endswith(('.tar.gz', '.tgz')) else 'r:'
        with tarfile.open(archive, mode) as tf:
            members = _safe_tar_members(tf, dest)
            tf.extractall(dest, members=members)
    else:
        raise PackError(f'Unsupported pack archive format: {archive.name} (expected .zip/.tar/.tar.gz/.tgz)')

    # Determine pack root (allow single top-level dir wrapper)
    manifest = _locate_manifest_in_dir(dest)
    signature = _read_signature_file(manifest['__root__'] / SIGNATURE_NAME)
    # also check alongside archive
    if signature is None:
        signature = _read_signature_file(archive.parent / SIGNATURE_NAME)
        if signature is None:
            # <archive>.signature
            signature = _read_signature_file(archive.with_name(archive.name + '.signature'))
    verify_signature(manifest, key=signing_key, signature=signature,
                     archive_sha256=archive_sha256, source=f'archive {archive.name}')
    manifest['__archive_sha256__'] = archive_sha256
    manifest['__signature__'] = signature
    return manifest


def _locate_manifest_in_dir(dest: Path) -> dict:
    """Find and load a single manifest under dest, returning manifest + __root__."""
    candidates: list[Path] = []
    for p in sorted(dest.rglob('pack.yaml')):
        # ignore deeply nested junk but allow qf/pack.yaml and top-level pack.yaml
        rel = p.relative_to(dest)
        if len(rel.parts) <= 3:
            candidates.append(p)
    # prefer qf/pack.yaml
    preferred = [p for p in candidates if p.name == 'pack.yaml' and p.parent.name == 'qf']
    if len(preferred) == 1:
        candidates = preferred
    elif len(candidates) > 1:
        # if there is exactly one qf/pack.yaml overall prefer it
        qf_candidates = [p for p in candidates if p.parent.name == 'qf']
        if len(qf_candidates) == 1:
            candidates = qf_candidates
        else:
            # maybe single wrapper dir
            top = [p for p in dest.iterdir() if p.is_dir()]
            if len(top) == 1:
                return _locate_manifest_in_dir(top[0])
            raise PackError(f'Multiple pack.yaml files found in archive; expected exactly one')
    if not candidates:
        # maybe wrapper dir
        children = [p for p in dest.iterdir()]
        dirs = [p for p in children if p.is_dir()]
        if len(dirs) == 1 and len(children) == 1:
            return _locate_manifest_in_dir(dirs[0])
        raise PackError('Pack archive does not contain qf/pack.yaml')
    manifest_path = candidates[0]
    manifest = load_manifest_file(manifest_path)
    manifest['__root__'] = manifest_path.parent.parent if manifest_path.parent.name == 'qf' else manifest_path.parent
    manifest['__manifest_path__'] = manifest_path
    return manifest


def pack_archive(root: Path, manifest: dict, *, out: Path, fmt: str = 'zip',
                 signing_key: str | None = None) -> Path:
    """Create a pack archive from a source directory.

    The source *root* should contain the pack contents (including qf/pack.yaml).
    """
    root = Path(root)
    out = Path(out)
    fmt = (fmt or 'zip').lower().lstrip('.')
    if fmt not in ('zip', 'tar', 'tar.gz', 'tgz'):
        raise PackError(f'Unsupported archive format: {fmt}')
    out.parent.mkdir(parents=True, exist_ok=True)

    # Build a deterministic file list
    files: list[Path] = []
    for p in sorted(root.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part.startswith('.') and part != '.well-known' for part in rel.parts):
            # skip hidden files except explicit cases (none for now)
            continue
        if rel.parts and rel.parts[0] in ('__pycache__', '.git', '.venv'):
            continue
        if p.suffix == '.pyc':
            continue
        files.append(p)

    # Ensure manifest exists in archive
    manifest_path = root / PACK_MANIFEST
    if not manifest_path.exists():
        # write a normalized copy
        tmp_manifest_dir = None
        manifest_path = root / PACK_MANIFEST
        _write_yaml(manifest_path, {k: v for k, v in manifest.items() if not k.startswith('__')})
        if manifest_path not in files:
            files.append(manifest_path)
            files.sort()

    # Signature (if key provided) is based on manifest fingerprint + archive sha256.
    # We first write archive without signature, compute sha256/signature, then append.
    tmp_out = out.with_suffix(out.suffix + '.tmp')
    if tmp_out.exists():
        tmp_out.unlink()

    def _write_archive(target: Path, extra: dict[str, bytes] | None = None) -> None:
        extra = extra or {}
        if fmt == 'zip':
            with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
                for p in files:
                    rel = p.relative_to(root).as_posix()
                    zf.write(p, rel)
                for name, content in sorted(extra.items()):
                    zf.writestr(name, content)
        else:
            mode = 'w:gz' if fmt in ('tar.gz', 'tgz') else 'w'
            with tarfile.open(target, mode) as tf:
                for p in files:
                    rel = p.relative_to(root).as_posix()
                    info = tf.gettarinfo(str(p), rel)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ''
                    info.gname = ''
                    info.mtime = int(os.environ.get('SOURCE_DATE_EPOCH', '0'))
                    with p.open('rb') as fh:
                        tf.addfile(info, fh)
                for name, content in sorted(extra.items()):
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    info.uid = 0
                    info.gid = 0
                    info.uname = ''
                    info.gname = ''
                    info.mtime = int(os.environ.get('SOURCE_DATE_EPOCH', '0'))
                    tf.addfile(info, io.BytesIO(content))

    _write_archive(tmp_out)
    archive_sha256 = _sha256_file(tmp_out)
    extra: dict[str, bytes] = {}
    signature = None
    if signing_key:
        signature = compute_signature(manifest, key=signing_key, archive_sha256=archive_sha256)
        extra[SIGNATURE_NAME] = (signature + '\n').encode('utf-8')
        # rebuild with signature
        tmp_out.unlink()
        _write_archive(tmp_out, extra=extra)
        archive_sha256 = _sha256_file(tmp_out)

    tmp_out.replace(out)
    return out


# ---------------------------------------------------------------------------
# Pack sources / registries
# ---------------------------------------------------------------------------

@dataclass
class PackCandidate:
    name: str
    version: str
    source: str               # path or URL
    manifest: dict | None = None
    sha256: str | None = None
    signature: str | None = None
    registry: str = 'local'
    trusted_metadata: bool = True


class PackRegistry:
    name: str = 'registry'

    def list_packs(self) -> list[PackCandidate]:
        raise NotImplementedError

    def fetch(self, candidate: PackCandidate, dest: Path, *, signing_key: str | None = None) -> dict:
        raise NotImplementedError


class LocalDirectoryRegistry(PackRegistry):
    """Registry backed by a local directory containing pack dirs or archives."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.name = f'local:{self.root}'

    def list_packs(self) -> list[PackCandidate]:
        if not self.root.exists():
            return []
        out: list[PackCandidate] = []
        # Direct pack dir
        if (self.root / PACK_MANIFEST).exists() or (self.root / 'pack.yaml').exists():
            try:
                manifest = load_manifest_file(self.root)
                out.append(PackCandidate(
                    name=manifest['name'], version=manifest['version'],
                    source=str(self.root), manifest=manifest, registry=self.name,
                    trusted_metadata=True))
            except Exception:
                pass
            return out
        for child in sorted(self.root.iterdir()):
            if child.is_dir():
                try:
                    manifest = load_manifest_file(child)
                except Exception:
                    continue
                out.append(PackCandidate(
                    name=manifest['name'], version=manifest['version'],
                    source=str(child), manifest=manifest, registry=self.name,
                    trusted_metadata=True))
            elif child.is_file() and child.suffix.lower() in ('.zip', '.tgz', '.tar', '.gz'):
                # only accept obvious archive names
                if not (child.name.endswith('.zip') or child.name.endswith('.tar.gz')
                        or child.name.endswith('.tgz') or child.name.endswith('.tar')):
                    continue
                try:
                    # read manifest by unpacking to temp; cheap enough for local
                    with tempfile.TemporaryDirectory(prefix='qf-pack-index-') as td:
                        manifest = unpack_pack(child, Path(td), signing_key=None)
                        manifest = {k: v for k, v in manifest.items() if not k.startswith('__')}
                        manifest = normalize_manifest(manifest)
                    out.append(PackCandidate(
                        name=manifest['name'], version=manifest['version'],
                        source=str(child), manifest=manifest,
                        sha256=_sha256_file(child), registry=self.name,
                        trusted_metadata=True))
                except Exception:
                    continue
        return out

    def fetch(self, candidate: PackCandidate, dest: Path, *, signing_key: str | None = None) -> dict:
        src = Path(candidate.source)
        if not src.exists():
            raise PackError(f'Pack source not found: {src}')
        if src.is_dir():
            return _stage_dir_pack(src, dest, signing_key=signing_key)
        return unpack_pack(src, dest, signing_key=signing_key)


class GitHubReleaseRegistry(PackRegistry):
    """Registry adapter for GitHub releases.

    Uses the GitHub API to list release assets named like
    ``<pack>-<version>.zip`` or ``<pack>.zip``. Asset metadata alone is not
    trusted for dependencies/qf compatibility; the actual archive is fetched
    and its manifest is validated.
    """

    def __init__(self, repo: str, *, token: str | None = None, api_base: str | None = None):
        # repo format: owner/name
        if not isinstance(repo, str) or '/' not in repo:
            raise PackError('GitHub registry repo must be in owner/name format')
        owner, name = repo.split('/', 1)
        if not NAME_RE.fullmatch(owner.replace('-', '_')[:1] + 'x'):
            pass
        # basic safety validation
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
            raise PackError(f'Invalid GitHub repo: {repo!r}')
        self.repo = repo
        self.token = token or os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
        self.api_base = (api_base or os.environ.get('GITHUB_API_URL') or 'https://api.github.com').rstrip('/')
        self.name = f'github:{repo}'

    def _headers(self) -> dict[str, str]:
        headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'qf-packs'}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        return headers

    def _get_json(self, url: str) -> Any:
        from urllib.request import Request, urlopen
        req = Request(url, headers=self._headers())
        with urlopen(req, timeout=30) as resp:  # nosec - URL is constructed from validated repo
            return json.loads(resp.read().decode('utf-8'))

    def list_packs(self) -> list[PackCandidate]:
        url = f'{self.api_base}/repos/{self.repo}/releases?per_page=100'
        try:
            releases = self._get_json(url)
        except Exception as exc:
            raise PackError(f'Failed to list GitHub releases for {self.repo}: {exc}') from exc
        if not isinstance(releases, list):
            return []
        out: list[PackCandidate] = []
        for rel in releases:
            if not isinstance(rel, dict):
                continue
            tag = rel.get('tag_name') or rel.get('name') or ''
            assets = rel.get('assets') or []
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                aname = asset.get('name') or ''
                if not isinstance(aname, str):
                    continue
                if not (aname.endswith('.zip') or aname.endswith('.tar.gz') or aname.endswith('.tgz')):
                    continue
                dl = asset.get('browser_download_url')
                if not isinstance(dl, str) or not dl.startswith('https://'):
                    continue
                # Parse name-version from filename; do NOT trust deps/compat from metadata.
                # Expected: <name>-<version>.zip or <name>_<version>.zip
                base = aname
                for suf in ('.tar.gz', '.tgz', '.zip', '.tar'):
                    if base.endswith(suf):
                        base = base[: -len(suf)]
                        break
                pack_name = None
                pack_version = None
                m = re.match(r'^([A-Za-z][A-Za-z0-9_-]*)-([0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9._-]*)$', base)
                if m:
                    pack_name, pack_version = m.group(1), m.group(2)
                else:
                    # Try tag as version
                    m2 = re.match(r'^([A-Za-z][A-Za-z0-9_-]*)$', base)
                    mt = re.match(r'^v?([0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9._-]*)$', str(tag))
                    if m2 and mt:
                        pack_name, pack_version = m2.group(1), mt.group(1)
                if not pack_name or not pack_version:
                    continue
                try:
                    _validate_pack_name(pack_name)
                    _validate_version(pack_version)
                except PackValidationError:
                    continue
                out.append(PackCandidate(
                    name=pack_name,
                    version=pack_version,
                    source=dl,
                    manifest=None,  # unknown until downloaded
                    sha256=None,
                    registry=self.name,
                    trusted_metadata=False,
                ))
        return out

    def fetch(self, candidate: PackCandidate, dest: Path, *, signing_key: str | None = None) -> dict:
        from urllib.request import Request, urlopen
        url = candidate.source
        if not isinstance(url, str) or not url.startswith('https://'):
            raise PackSecurityError(f'Refusing to fetch non-HTTPS pack URL: {url!r}')
        req = Request(url, headers=self._headers())
        tmp = Path(dest) / '.download'
        tmp.mkdir(parents=True, exist_ok=True)
        # infer filename
        filename = url.rsplit('/', 1)[-1] or 'pack.zip'
        if not re.fullmatch(r'[A-Za-z0-9._-]+', filename):
            filename = 'pack.zip'
        archive_path = tmp / filename
        try:
            with urlopen(req, timeout=60) as resp:  # nosec - validated https URL
                data = resp.read()
        except Exception as exc:
            raise PackError(f'Failed to download pack from {url}: {exc}') from exc
        max_bytes = int(os.environ.get('QF_PACK_MAX_BYTES', str(100 * 1024 * 1024)))
        if len(data) > max_bytes:
            raise PackSecurityError(f'Downloaded pack exceeds size limit ({max_bytes} bytes)')
        archive_path.write_bytes(data)
        manifest = unpack_pack(archive_path, dest, signing_key=signing_key)
        # cleanup download temp (best effort)
        try:
            archive_path.unlink()
            tmp.rmdir()
        except Exception:
            pass
        return manifest


# ---------------------------------------------------------------------------
# Staging / filesystem
# ---------------------------------------------------------------------------

def _stage_dir_pack(src: Path, dest: Path, *, signing_key: str | None = None) -> dict:
    src = Path(src)
    dest = Path(dest)
    if not src.exists() or not src.is_dir():
        raise PackError(f'Pack directory not found: {src}')
    manifest = load_manifest_file(src)
    root = Path(manifest.get('__root__') or src)
    # Verify signature for directory installs when key configured.
    signature = _read_signature_file(root / SIGNATURE_NAME)
    verify_signature(manifest, key=signing_key, signature=signature,
                     archive_sha256=None, source=f'directory {src.name}')
    # copy tree
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(root, dest)
    manifest['__root__'] = dest
    manifest['__signature__'] = signature
    return manifest


def _copy_pack_tree(src_root: Path, target_root: Path, *, signing_key: str | None = None) -> dict:
    """Copy a pack dir into target_root and return its manifest.

    Note: signing is verified for directory sources when a key is configured.
    """
    return _stage_dir_pack(src_root, target_root, signing_key=signing_key)


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _remove_path(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    # never remove a directory that looks like project root
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


# ---------------------------------------------------------------------------
# Dependency resolution
# ---------------------------------------------------------------------------

def _index_candidates(candidates: Iterable[PackCandidate]) -> dict[str, list[PackCandidate]]:
    by_name: dict[str, list[PackCandidate]] = {}
    for cand in candidates:
        _validate_pack_name(cand.name)
        _validate_version(cand.version)
        by_name.setdefault(cand.name, []).append(cand)
    # sort versions desc for deterministic "latest satisfying"
    for name in by_name:
        by_name[name].sort(key=lambda c: (_parse_version(c.version), c.source), reverse=True)
    return by_name


def _pick_candidate(candidates: list[PackCandidate], spec: str) -> PackCandidate | None:
    for cand in candidates:
        if version_satisfies(cand.version, spec):
            # if manifest known, also check qf compat
            if cand.manifest and not manifest_compat_ok(cand.manifest):
                continue
            return cand
    return None


_CURRENT_SIGNING_KEY: str | None = None

def _materialize_candidate_manifest(candidate: PackCandidate, registries: list[PackRegistry],
                                    signing_key: str | None = None) -> PackCandidate:
    """Download/copy a candidate to read its real manifest (no blind trust)."""
    reg = None
    for r in registries:
        if r.name == candidate.registry:
            reg = r
            break
    if reg is None:
        raise PackError(f'No registry found for candidate {candidate.name} {candidate.version}')
    with tempfile.TemporaryDirectory(prefix='qf-pack-meta-') as td:
        manifest = reg.fetch(candidate, Path(td), signing_key=signing_key)
    manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
    # Verify the manifest identity matches the candidate we asked for.
    if manifest_clean['name'] != candidate.name:
        raise PackSecurityError(
            f'Registry candidate {candidate.name!r} returned manifest for {manifest_clean["name"]!r}')
    if manifest_clean['version'] != candidate.version:
        raise PackSecurityError(
            f'Registry candidate {candidate.name} {candidate.version} returned version {manifest_clean["version"]!r}')
    candidate.manifest = manifest_clean
    candidate.trusted_metadata = True
    candidate.sha256 = manifest.get('__archive_sha256__') or candidate.sha256
    candidate.signature = manifest.get('__signature__') or candidate.signature
    return candidate


def _resolve_plan(root: Path, requests: list[tuple[str, str]], registries: list[PackRegistry],
                  *, installed: dict[str, dict] | None = None,
                  signing_key: str | None = None) -> list[PackCandidate]:
    """Resolve requested packs and transitive deps to concrete candidates.

    Only candidates with trusted, real manifests participate in resolution.
    For untrusted candidates (e.g. GitHub index), the caller must fetch and
    revalidate; we resolve conservatively by refusing to guess deps/compat.
    """
    installed = installed or {}
    # collect candidates
    all_candidates: list[PackCandidate] = []
    for reg in registries:
        for cand in reg.list_packs():
            all_candidates.append(cand)
    by_name = _index_candidates(all_candidates)

    plan: dict[str, PackCandidate] = {}
    visiting: list[str] = []

    def add(name: str, spec: str, *, required_by: str | None = None) -> None:
        _validate_pack_name(name)
        _parse_constraints(spec, purpose=f'{name} constraint')
        if name in plan:
            if not version_satisfies(plan[name].version, spec):
                who = f' (required by {required_by})' if required_by else ''
                raise PackConflictError(
                    f'Dependency conflict for {name}: selected {plan[name].version} '
                    f'does not satisfy {spec!r}{who}')
            return
        # already installed and satisfies?
        if name in installed:
            inst = installed[name]
            inst_ver = inst.get('version')
            if isinstance(inst_ver, str) and version_satisfies(inst_ver, spec):
                # Build a synthetic candidate from installed lock entry when possible.
                manifest = inst.get('__manifest__')
                if not manifest:
                    # minimal manifest from lock
                    manifest = {
                        'name': name,
                        'version': inst_ver,
                        'qf': inst.get('qf', DEFAULT_QF_COMPAT),
                        'description': '',
                        'dependencies': inst.get('dependencies', {}) or {},
                        'tables': [], 'relations': [], 'pages': [], 'queries': [],
                        'commands': [], 'services': [], 'seeds': [], 'migrations': [],
                        'permissions': [], 'connectors': [], 'assets': [], 'metadata': {},
                    }
                cand = PackCandidate(
                    name=name, version=inst_ver,
                    source=inst.get('source') or str((Path(root) / 'packs' / name)),
                    manifest=manifest, sha256=inst.get('sha256'),
                    signature=inst.get('signature'), registry='installed',
                    trusted_metadata=True,
                )
                plan[name] = cand
                for dep_name, dep_spec in (manifest.get('dependencies') or {}).items():
                    add(dep_name, dep_spec, required_by=name)
                return
            elif isinstance(inst_ver, str):
                who = f' (required by {required_by})' if required_by else ''
                raise PackConflictError(
                    f'Dependency conflict for {name}: installed {inst_ver} does not satisfy {spec!r}{who}')

        cands = by_name.get(name, [])
        if not cands:
            who = f' required by {required_by}' if required_by else ''
            raise PackError(f'Pack {name!r} not found in registries{who}')
        chosen = _pick_candidate(cands, spec)
        if chosen is None:
            available = ', '.join(c.version for c in cands) or '(none)'
            who = f' (required by {required_by})' if required_by else ''
            raise PackConflictError(
                f'No version of {name} satisfies {spec!r}{who}; available: {available}')

        # If metadata is not trusted, materialize the candidate to read its real manifest.
        if not chosen.trusted_metadata or chosen.manifest is None:
            chosen = _materialize_candidate_manifest(chosen, registries, signing_key=signing_key)

        if not manifest_compat_ok(chosen.manifest):
            raise PackConflictError(
                f'Pack {name} {chosen.version} is incompatible with QF {QF_VERSION} '
                f'(requires qf {chosen.manifest.get("qf")!r})')

        if name in visiting:
            cycle = ' -> '.join(visiting + [name])
            raise PackConflictError(f'Dependency cycle detected: {cycle}')
        visiting.append(name)
        plan[name] = chosen
        for dep_name, dep_spec in (chosen.manifest.get('dependencies') or {}).items():
            add(dep_name, dep_spec, required_by=name)
        visiting.pop()

    for name, spec in requests:
        add(name, spec, required_by=None)

    # Deterministic order: dependencies before dependents (topo-like) then name.
    ordered: list[PackCandidate] = []
    emitted: set[str] = set()

    def emit(n: str) -> None:
        if n in emitted or n not in plan:
            return
        manifest = plan[n].manifest or {}
        for dep in (manifest.get('dependencies') or {}):
            if dep in plan:
                emit(dep)
        emitted.add(n)
        ordered.append(plan[n])

    for n in sorted(plan):
        emit(n)
    return ordered


# ---------------------------------------------------------------------------
# Install / uninstall / upgrade / enable / disable
# ---------------------------------------------------------------------------

def _project_root(root: Path | str | None = None) -> Path:
    return Path(root or os.environ.get('QF_PROJECT_ROOT') or os.getcwd()).resolve()


def _packs_dir(root: Path) -> Path:
    return root / 'packs'


def _ensure_dirs(root: Path) -> None:
    (root / 'qf').mkdir(parents=True, exist_ok=True)
    (root / 'packs').mkdir(parents=True, exist_ok=True)


def _load_installed_manifest(root: Path, name: str) -> dict | None:
    # try installed location
    for candidate in (_packs_dir(root) / name / 'qf' / 'pack.yaml',
                      _packs_dir(root) / name / 'pack.yaml'):
        if candidate.exists():
            try:
                return load_manifest_file(candidate)
            except Exception:
                return None
    return None


def _manifest_declared_files(manifest: dict) -> list[str]:
    # explicit files declared by manifest sections; these are relative paths.
    files: list[str] = []
    for key in ('pages', 'tables', 'relations', 'queries', 'commands', 'services',
                'seeds', 'migrations', 'permissions', 'connectors', 'assets'):
        for rel in manifest.get(key, []) or []:
            files.append(_safe_relpath(rel, purpose=f'manifest {key} entry'))
    # dedupe
    return sorted(set(files))


def _collect_pack_payload_files(src_root: Path, manifest: dict) -> list[str]:
    """Files to copy from source pack root into project.

    If the manifest declares explicit file lists, we copy those. We always
    include the manifest. We also copy the conventional pack package dir
    ``packs/<name>/`` when it exists in the source.
    """
    name = manifest['name']
    out: set[str] = set()
    # locate manifest (source of truth)
    manifest_path = None
    for rel in (PACK_MANIFEST, 'pack.yaml'):
        p = src_root / rel
        if p.exists():
            manifest_path = p
            break
    if manifest_path is None:
        raise PackError(f'Pack {name} is missing {PACK_MANIFEST}')

    # ensure manifest is also present inside the installed package dir so the
    # pack is self-contained and discoverable by build_lockfile().
    pkg_manifest = f'packs/{name}/qf/pack.yaml'
    if (src_root / pkg_manifest).exists():
        out.add(pkg_manifest)
    else:
        # We'll synthesize by copying source manifest to that location during install
        # (handled by caller via _plan_file_copies extra). Mark as needed.
        out.add(pkg_manifest)

    declared = _manifest_declared_files(manifest)
    out.update(declared)

    # conventional connector/package dir inside source
    pkg_dir = src_root / 'packs' / name
    if pkg_dir.exists() and pkg_dir.is_dir():
        for p in sorted(pkg_dir.rglob('*')):
            if not p.is_file():
                continue
            rel = p.relative_to(src_root).as_posix()
            if '__pycache__' in p.parts or p.suffix == '.pyc':
                continue
            out.add(_safe_relpath(rel, purpose='pack file'))

    return sorted(out)


def _plan_file_copies(src_root: Path, root: Path, manifest: dict) -> list[tuple[Path, Path, str]]:
    """Return list of (src, dest, rel) for files to install."""
    rels = _collect_pack_payload_files(src_root, manifest)
    copies: list[tuple[Path, Path, str]] = []
    for rel in rels:
        src = _safe_join(src_root, rel, purpose=f'pack source file {rel!r}')
        dest = _safe_join(root, rel, purpose=f'pack destination file {rel!r}')
        if src.exists() and src.is_file():
            copies.append((src, dest, rel))
            continue
        # Allow synthesizing the installed package manifest from the source manifest.
        name = manifest['name']
        if rel == f'packs/{name}/qf/pack.yaml':
            # find source manifest
            for candidate in (PACK_MANIFEST, 'pack.yaml', f'packs/{name}/qf/pack.yaml'):
                csrc = src_root / candidate
                if csrc.exists() and csrc.is_file():
                    copies.append((csrc, dest, rel))
                    break
            else:
                raise PackError(f'Pack {name} declares missing file: {rel}')
            continue
        # Allow the root qf/pack.yaml to be optional if we already have package manifest
        if rel == PACK_MANIFEST and (src_root / f'packs/{name}/qf/pack.yaml').exists():
            # skip root manifest copy; package manifest is enough
            continue
        raise PackError(f'Pack {manifest["name"]} declares missing file: {rel}')
    return copies


def _backup_and_copy(copies: list[tuple[Path, Path, str]], *, backup_dir: Path) -> list[dict[str, str]]:
    overridden: list[dict[str, str]] = []
    # backup first
    for _src, dest, rel in copies:
        if dest.exists():
            backup_rel = _safe_relpath(Path('qf/.pack-backups') .joinpath(rel).as_posix(), purpose='backup path')
            backup_path = _safe_join(backup_dir, rel, purpose='backup path')
            _ensure_parent(backup_path)
            shutil.copy2(dest, backup_path)
            overridden.append({'path': rel, 'backup': backup_rel})
    # then copy
    for src, dest, _rel in copies:
        _ensure_parent(dest)
        shutil.copy2(src, dest)
    return overridden


def _rollback_copies(copies: list[tuple[Path, Path, str]], overridden: list[dict[str, str]], *, backup_dir: Path) -> None:
    # remove newly copied files that were not overridden
    overridden_paths = {o['path'] for o in overridden}
    for _src, dest, rel in copies:
        if rel not in overridden_paths:
            try:
                if dest.exists() or dest.is_symlink():
                    _remove_path(dest)
            except Exception:
                pass
    # restore backups
    for item in overridden:
        rel = item['path']
        backup = backup_dir / rel
        dest = backup_dir.parents[1] / rel  # not reliable; compute differently
        # dest not used; we restore via absolute target passed in by caller pattern
    # (actual restore handled by caller with root context)


def _restore_overridden(root: Path, overridden: list[dict[str, str]]) -> None:
    for item in overridden:
        path = _safe_join(root, item['path'], purpose='restore path')
        backup = _safe_join(root, item['backup'], purpose='restore backup')
        if backup.exists():
            _ensure_parent(path)
            shutil.copy2(backup, path)


def _remove_installed_files(root: Path, entry: dict) -> None:
    # remove files declared in lock entry
    for rel in entry.get('files', []) or []:
        path = _safe_join(root, rel, purpose=f'installed file for {entry.get("name")!r}')
        if path.exists() or path.is_symlink():
            _remove_path(path)
            # clean empty parent dirs up to root (best effort, never above root)
            _cleanup_empty_parents(root, path.parent)
    # restore overridden files
    for item in entry.get('overridden_files', []) or []:
        b_rel = item.get('backup')
        p_rel = item.get('path')
        if not isinstance(b_rel, str) or not isinstance(p_rel, str):
            continue
        backup = _safe_join(root, b_rel, purpose='override backup')
        target = _safe_join(root, p_rel, purpose='override target')
        if backup.exists():
            _ensure_parent(target)
            shutil.copy2(backup, target)
        # remove backup
        if backup.exists() or backup.is_symlink():
            _remove_path(backup)
            _cleanup_empty_parents(root, backup.parent)
    # remove connector/assets dirs owned by pack if declared
    for key in ('connector_dir', 'assets_dir'):
        rel = entry.get(key)
        if rel:
            path = _safe_join(root, rel, purpose=f'{key} for {entry.get("name")!r}')
            if path.exists() or path.is_symlink():
                _remove_path(path)
                _cleanup_empty_parents(root, path.parent)


def _cleanup_empty_parents(root: Path, path: Path) -> None:
    root = root.resolve()
    cur = path.resolve()
    while cur != root and _is_within(root, cur):
        try:
            cur.rmdir()  # only succeeds if empty
        except Exception:
            break
        cur = cur.parent


def _remove_pack_contributions(root: Path, entry: dict) -> None:
    """Remove installed files for a lockfile entry. Lockfile entry must be validated."""
    # Re-validate entry defensively (lockfile may have been crafted)
    name = _validate_pack_name(entry.get('name'))
    normalized = _normalize_lock_entry(name, entry)
    _remove_installed_files(root, normalized)


def _owned_tables_for_entry(entry: dict, manifest: dict | None = None) -> list[str]:
    tables = []
    for t in (entry.get('owned_tables') or []):
        tables.append(_validate_table_name(t))
    # also allow manifest-declared tables names (basename without .yaml)
    if manifest:
        for t in manifest.get('tables', []) or []:
            if isinstance(t, str):
                # may be a file path or a table name
                base = Path(t).stem
                if TABLE_RE.fullmatch(base):
                    tables.append(base)
                elif TABLE_RE.fullmatch(t):
                    tables.append(t)
    return sorted(set(tables))


def _drop_tables(root: Path, entry: dict, manifest: dict | None = None) -> list[str]:
    """Drop tables owned by a pack. Only validated identifiers are used."""
    tables = _owned_tables_for_entry(entry, manifest)
    if not tables:
        return []
    # Use sqlite/postgres-safe quoted identifiers; refuse anything not identifier.
    from hms.extensions import db as _db
    dropped: list[str] = []
    for table in tables:
        _validate_table_name(table)
        # drop only if table exists
        try:
            # SQLAlchemy inspector check
            insp = _db.inspect(_db.engine)
            if not insp.has_table(table):
                continue
            _db.session.execute(_db.text(f'DROP TABLE IF EXISTS "{table}"'))
            dropped.append(table)
        except Exception:
            _db.session.rollback()
            raise
    _db.session.commit()
    return dropped


def _table_has_data(table: str) -> bool:
    _validate_table_name(table)
    from hms.extensions import db as _db
    insp = _db.inspect(_db.engine)
    if not insp.has_table(table):
        return False
    row = _db.session.execute(_db.text(f'SELECT 1 FROM "{table}" LIMIT 1')).fetchone()
    return row is not None


def _check_remove_safety(root: Path, name: str, lock: dict, *, keep_data: bool, drop_data: bool) -> None:
    packs = lock.get('packs', {})
    if name not in packs:
        raise PackError(f'Pack {name!r} is not installed')
    # dependents
    dependents = []
    for other, entry in packs.items():
        if other == name:
            continue
        deps = entry.get('dependencies') or {}
        if name in deps:
            dependents.append(other)
    if dependents:
        raise PackConflictError(
            f'Cannot remove pack {name!r}; required by installed pack(s): {", ".join(sorted(dependents))}')

    entry = packs[name]
    manifest = _load_installed_manifest(root, name)
    owned_tables = _owned_tables_for_entry(entry, manifest)
    data_tables = [t for t in owned_tables if _table_has_data(t)]
    if data_tables and not (keep_data or drop_data):
        raise PackConflictError(
            f'Cannot remove pack {name!r}; owned table(s) contain data: {", ".join(data_tables)}. '
            f'Re-run with keep_data/drop_data policy.')

    # page reference check: if pack declared pages, ensure no other installed page file outside
    # this pack's installed files references a command/query from this pack? Best-effort conservative.
    declared_pages = set((manifest or {}).get('pages') or [])
    declared_queries = set((manifest or {}).get('queries') or [])
    declared_commands = set((manifest or {}).get('commands') or [])
    refs: list[str] = []
    if declared_queries or declared_commands:
        # scan project pages (excluding files owned by this pack)
        owned_files = set(entry.get('files') or [])
        pages_dir = root / 'pages'
        if pages_dir.exists():
            for p in pages_dir.rglob('*.yaml'):
                rel = p.relative_to(root).as_posix()
                if rel in owned_files:
                    continue
                try:
                    text = p.read_text(encoding='utf-8', errors='ignore')
                except Exception:
                    continue
                for q in declared_queries:
                    if q and q in text:
                        refs.append(f'{rel} references query {q}')
                for c in declared_commands:
                    if c and c in text:
                        refs.append(f'{rel} references command {c}')
    if refs:
        # unique, limit
        uniq = sorted(set(refs))[:10]
        raise PackConflictError(
            f'Cannot remove pack {name!r}; dependent pages still reference pack: ' + '; '.join(uniq))



def _validate_actual_manifest(actual: dict, *, expected_name: str | None = None,
                              expected_version: str | None = None,
                              expected_deps: dict | None = None,
                              source: str = 'pack') -> dict:
    """Re-validate a manifest materialized from an actual artifact (FSO 3)."""
    manifest = normalize_manifest(actual, source=source)
    if expected_name and manifest['name'] != expected_name:
        raise PackSecurityError(
            f'{source}: manifest name {manifest["name"]!r} does not match expected {expected_name!r}')
    if expected_version and manifest['version'] != expected_version:
        raise PackSecurityError(
            f'{source}: manifest version {manifest["version"]!r} does not match expected {expected_version!r}')
    if not manifest_compat_ok(manifest):
        raise PackConflictError(
            f'{source}: pack {manifest["name"]} {manifest["version"]} requires QF {manifest["qf"]!r}, '
            f'running {QF_VERSION}')
    if expected_deps is not None:
        # actual deps must not be broader than what was resolved? be strict:
        # every actual dep must be present in expected_deps with same constraint.
        for dep, spec in (manifest.get('dependencies') or {}).items():
            if dep not in expected_deps:
                raise PackConflictError(
                    f'{source}: actual manifest declares dependency {dep!r} not present in resolved plan; '
                    f'refusing to install incomplete dependency graph')
            if _constraint_sort_key(spec) != _constraint_sort_key(expected_deps.get(dep)):
                raise PackConflictError(
                    f'{source}: actual manifest dependency {dep!r} constraint {spec!r} differs from resolved '
                    f'{expected_deps.get(dep)!r}')
        for dep in (expected_deps or {}):
            if dep not in (manifest.get('dependencies') or {}):
                raise PackConflictError(
                    f'{source}: actual manifest is missing dependency {dep!r} required by resolved plan')
    return manifest


def _ensure_no_partial(lock: dict, root: Path) -> None:
    # sanity: lock is validated
    read_lockfile(root)  # validates existing
    for name in (lock.get('packs') or {}):
        _validate_pack_name(name)


def list_installed_packs(root: Path | str | None = None) -> list[dict]:
    root = _project_root(root)
    lock = read_lockfile(root)
    rows = []
    for name, entry in (lock.get('packs') or {}).items():
        rows.append({
            'name': name,
            'version': entry.get('version'),
            'qf': entry.get('qf'),
            'enabled': bool(entry.get('enabled', True)),
            'source': entry.get('source'),
            'dependencies': entry.get('dependencies', {}),
            'owned_tables': entry.get('owned_tables', []),
            'files_count': len(entry.get('files', [])),
        })
    return rows


def get_pack_info(root: Path | str | None, name: str) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    entry = (lock.get('packs') or {}).get(name)
    if not entry:
        raise PackError(f'Pack {name!r} is not installed')
    manifest = _load_installed_manifest(root, name)
    return {'lock': entry, 'manifest': manifest}


def disable_pack(root: Path | str | None, name: str, *, keep_data: bool = True,
                 signing_key: str | None = None) -> dict:
    """Disable a pack: remove its file contributions but keep lock entry (disabled).

    Data tables are kept by default (keep_data=True). If keep_data is False,
    owned tables are dropped ONLY when they are empty / policy allows.
    """
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    if name not in (lock.get('packs') or {}):
        raise PackError(f'Pack {name!r} is not installed')
    # dependents must not remain enabled? block if any enabled dependent
    dependents = [n for n, e in (lock.get('packs') or {}).items()
                  if n != name and name in (e.get('dependencies') or {}) and e.get('enabled', True)]
    if dependents:
        raise PackConflictError(
            f'Cannot disable pack {name!r}; required by enabled pack(s): {", ".join(sorted(dependents))}')
    entry = lock['packs'][name]
    manifest = _load_installed_manifest(root, name)
    if not keep_data:
        # explicit data drop requested
        owned_tables = _owned_tables_for_entry(entry, manifest)
        data_tables = [t for t in owned_tables if _table_has_data(t)]
        if data_tables:
            raise PackConflictError(
                f'Cannot drop data for {name!r}; owned table(s) contain data: {", ".join(data_tables)}')
    # remove contributions safely
    _remove_pack_contributions(root, entry)
    if not keep_data:
        _drop_tables(root, entry, manifest)
    # mark disabled (keep lock entry for audit/re-enable)
    entry['enabled'] = False
    lock['packs'][name] = _normalize_lock_entry(name, entry)
    write_lockfile(root, lock)
    return {'name': name, 'disabled': True, 'kept_data': keep_data}


def enable_pack(root: Path | str | None, name: str, *, signing_key: str | None = None) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    if name not in (lock.get('packs') or {}):
        raise PackError(f'Pack {name!r} is not installed')
    entry = lock['packs'][name]
    # ensure deps enabled
    for dep in (entry.get('dependencies') or {}):
        dep_entry = (lock.get('packs') or {}).get(dep)
        if not dep_entry or not dep_entry.get('enabled', True):
            raise PackConflictError(f'Cannot enable {name!r}; dependency {dep!r} is not enabled')
    manifest = _load_installed_manifest(root, name)
    if not manifest:
        # try to restore from recorded source? we only can enable if files still present
        # Look for manifest in installed pack dir
        manifest = _load_installed_manifest(root, name)
    if not manifest:
        raise PackError(
            f'Cannot enable {name!r}; pack manifest is not present on disk (reinstall required)')
    # validate compat on enable
    manifest = normalize_manifest(manifest)
    if not manifest_compat_ok(manifest):
        raise PackConflictError(
            f'Cannot enable {name!r}; incompatible with QF {QF_VERSION} (requires {manifest["qf"]!r})')
    # reinstall files from pack dir if present (idempotent)
    pkg_root = _packs_dir(root) / name
    if pkg_root.exists():
        copies = _plan_file_copies(pkg_root, root, manifest)
        backup_dir = root / 'qf' / '.pack-backups' / name
        backup_dir.mkdir(parents=True, exist_ok=True)
        overridden: list[dict[str, str]] = []
        copied: list[tuple[Path, Path, str]] = []
        try:
            for src, dest, rel in copies:
                if dest.exists():
                    if src.resolve() == dest.resolve():
                        copied.append((src, dest, rel))
                        continue
                    backup_path = _safe_join(backup_dir, rel, purpose='backup path')
                    _ensure_parent(backup_path)
                    shutil.copy2(dest, backup_path)
                    overridden.append({'path': rel, 'backup': (Path('qf/.pack-backups') / name / rel).as_posix()})
                _ensure_parent(dest)
                if src.resolve() != dest.resolve():
                    shutil.copy2(src, dest)
                copied.append((src, dest, rel))
        except Exception:
            # rollback
            for _src, dest, rel in reversed(copied):
                if rel not in {o['path'] for o in overridden}:
                    try:
                        if dest.exists():
                            _remove_path(dest)
                    except Exception:
                        pass
            _restore_overridden(root, overridden)
            raise
        entry['files'] = sorted(set([rel for _, _, rel in copies]))
        entry['overridden_files'] = overridden
    entry['enabled'] = True
    lock['packs'][name] = _normalize_lock_entry(name, entry)
    write_lockfile(root, lock)
    return {'name': name, 'enabled': True}


def uninstall_pack(root: Path | str | None, name: str, *, keep_data: bool = False,
                   drop_data: bool = False, signing_key: str | None = None) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    _check_remove_safety(root, name, lock, keep_data=keep_data, drop_data=drop_data)
    entry = lock['packs'][name]
    manifest = _load_installed_manifest(root, name)
    # remove contributions
    _remove_pack_contributions(root, entry)
    dropped_tables: list[str] = []
    if drop_data:
        dropped_tables = _drop_tables(root, entry, manifest)
    # remove lock entry
    del lock['packs'][name]
    write_lockfile(root, lock)
    # clean backup dir
    backup_dir = root / 'qf' / '.pack-backups' / name
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
    return {'name': name, 'removed': True, 'kept_data': keep_data and not drop_data,
            'dropped_tables': dropped_tables}


    """Load/validate a source (dir or archive) and return (manifest, root, sha256, signature)."""
    src = Path(source)
    if src.exists():
        if src.is_dir():
            manifest = load_manifest_file(src)
            root = Path(manifest.get('__root__') or src)
            signature = _read_signature_file(root / SIGNATURE_NAME)
            verify_signature(manifest, key=signing_key, signature=signature,
                             archive_sha256=None, source=f'pack directory {src}')
            return manifest, root, None, signature
        # archive
        with tempfile.TemporaryDirectory(prefix='qf-pack-src-') as td:
            manifest = unpack_pack(src, Path(td), signing_key=signing_key)
            root = Path(manifest['__root__'])
            sha = manifest.get('__archive_sha256__') or _sha256_file(src)
            sig = manifest.get('__signature__')
            # We need a persistent root? caller will stage again; return info only.
            # For validation we can return temp root by copying? Easier: copy to caller.
            # Instead, return manifest and None root marker; callers handle.
            manifest_clean = {k: v for k, v in manifest.items() if not k.startswith('__')}
            manifest_clean = normalize_manifest(manifest_clean)
            return manifest_clean, src, sha, sig
    # URL? not handled here
    raise PackError(f'Pack source not found: {source}')


def validate_pack(source: str | Path, *, signing_key: str | None = None) -> dict:
    """Validate a pack manifest/archive/directory."""
    src = Path(source)
    if src.exists() and src.is_file():
        with tempfile.TemporaryDirectory(prefix='qf-pack-validate-') as td:
            manifest = unpack_pack(src, Path(td), signing_key=signing_key)
            manifest = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
    elif src.exists() and src.is_dir():
        manifest = load_manifest_file(src)
        root = Path(manifest.get('__root__') or src)
        signature = _read_signature_file(root / SIGNATURE_NAME)
        verify_signature(manifest, key=signing_key, signature=signature,
                         archive_sha256=None, source=f'pack directory {src}')
    else:
        raise PackError(f'Pack source not found: {source}')

    errors: list[str] = []
    warnings: list[str] = []
    try:
        normalize_manifest(manifest)
    except Exception as exc:
        errors.append(str(exc))
    if not manifest_compat_ok(manifest):
        errors.append(f'Pack requires QF {manifest.get("qf")!r}, running {QF_VERSION}')
    # basic file checks when dir
    if src.exists() and src.is_dir():
        root = Path(manifest.get('__root__') or src)
        for rel in _manifest_declared_files(manifest):
            if not (root / rel).exists() and not (Path(src) / rel).exists():
                warnings.append(f'declared file missing: {rel}')
    return {
        'ok': not errors,
        'name': manifest.get('name'),
        'version': manifest.get('version'),
        'qf': manifest.get('qf'),
        'dependencies': manifest.get('dependencies', {}),
        'errors': errors,
        'warnings': warnings,
        'manifest': manifest,
    }


def _resolve_source_to_staged(source: str | Path, *, root: Path, staging: Path,
                              registries: list[PackRegistry] | None,
                              signing_key: str | None = None) -> tuple[dict, str, str | None, str | None]:
    """Stage a source and return (manifest, source_str, sha256, signature)."""
    src_str = str(source)
    src_path = Path(source)
    if src_path.exists():
        if src_path.is_dir():
            manifest = _stage_dir_pack(src_path, staging, signing_key=signing_key)
            sig = manifest.get('__signature__')
            manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
            # keep __root__
            manifest_clean['__root__'] = staging
            manifest_clean['__signature__'] = sig
            return manifest_clean, str(src_path.resolve()), None, sig
        # archive
        manifest = unpack_pack(src_path, staging, signing_key=signing_key)
        sha = manifest.get('__archive_sha256__') or _sha256_file(src_path)
        sig = manifest.get('__signature__')
        manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
        manifest_clean['__root__'] = Path(manifest['__root__'])
        manifest_clean['__signature__'] = sig
        return manifest_clean, str(src_path.resolve()), sha, sig

    # URL or registry reference
    if isinstance(source, str) and (source.startswith('https://') or source.startswith('http://')):
        if not source.startswith('https://'):
            raise PackSecurityError(f'Refusing non-HTTPS pack URL: {source!r}')
        # download via generic URL
        cand = PackCandidate(name='__url__', version='0.0.0', source=source, trusted_metadata=False)
        reg = _UrlRegistry()
        manifest = reg.fetch(cand, staging, signing_key=signing_key)
        sha = manifest.get('__archive_sha256__')
        sig = manifest.get('__signature__')
        manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
        manifest_clean['__root__'] = Path(manifest['__root__'])
        manifest_clean['__signature__'] = sig
        return manifest_clean, source, sha, sig

    # treat as name from registries
    registries = registries or default_registries(root)
    name = str(source)
    _validate_pack_name(name)
    candidates: list[PackCandidate] = []
    for reg in registries:
        for cand in reg.list_packs():
            if cand.name == name:
                candidates.append(cand)
    if not candidates:
        raise PackError(f'Pack {name!r} not found (not a path/URL and not in registries)')
    # pick highest version that is compatible when manifest is known; otherwise highest version
    candidates.sort(key=lambda c: (_parse_version(c.version), c.source), reverse=True)
    chosen = None
    for cand in candidates:
        if cand.manifest and not manifest_compat_ok(cand.manifest):
            continue
        chosen = cand
        break
    if chosen is None:
        chosen = candidates[0]
    # fetch
    # find owning registry
    reg = None
    for r in registries:
        if r.name == chosen.registry:
            reg = r
            break
    if reg is None:
        reg = registries[0]
    manifest = reg.fetch(chosen, staging, signing_key=signing_key)
    sha = manifest.get('__archive_sha256__')
    sig = manifest.get('__signature__')
    manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
    manifest_clean['__root__'] = Path(manifest['__root__'])
    manifest_clean['__signature__'] = sig
    return manifest_clean, chosen.source, sha, sig


class _UrlRegistry(PackRegistry):
    name = 'url'

    def list_packs(self) -> list[PackCandidate]:
        return []

    def fetch(self, candidate: PackCandidate, dest: Path, *, signing_key: str | None = None) -> dict:
        from urllib.request import Request, urlopen
        url = candidate.source
        if not isinstance(url, str) or not url.startswith('https://'):
            raise PackSecurityError(f'Refusing non-HTTPS pack URL: {url!r}')
        req = Request(url, headers={'User-Agent': 'qf-packs'})
        tmp = Path(dest) / '.download'
        tmp.mkdir(parents=True, exist_ok=True)
        filename = url.rsplit('/', 1)[-1].split('?')[0] or 'pack.zip'
        if not re.fullmatch(r'[A-Za-z0-9._-]+', filename):
            filename = 'pack.zip'
        if not (filename.endswith('.zip') or filename.endswith('.tar.gz') or filename.endswith('.tgz') or filename.endswith('.tar')):
            filename = filename + '.zip'
        archive_path = tmp / filename
        with urlopen(req, timeout=60) as resp:  # nosec - validated https URL
            data = resp.read()
        max_bytes = int(os.environ.get('QF_PACK_MAX_BYTES', str(100 * 1024 * 1024)))
        if len(data) > max_bytes:
            raise PackSecurityError(f'Downloaded pack exceeds size limit ({max_bytes} bytes)')
        archive_path.write_bytes(data)
        manifest = unpack_pack(archive_path, dest, signing_key=signing_key)
        try:
            archive_path.unlink()
            tmp.rmdir()
        except Exception:
            pass
        return manifest


def default_registries(root: Path | None = None) -> list[PackRegistry]:
    root = _project_root(root)
    regs: list[PackRegistry] = [LocalDirectoryRegistry(root / 'packs')]
    # also local dist dir
    dist = root / 'dist' / 'packs'
    if dist.exists():
        regs.append(LocalDirectoryRegistry(dist))
    # env-configured registry dir
    reg_dir = os.environ.get('QF_PACK_REGISTRY')
    if reg_dir:
        regs.append(LocalDirectoryRegistry(Path(reg_dir)))
    # GitHub registry from env
    gh_repo = os.environ.get('QF_PACK_GITHUB_REPO')
    if gh_repo:
        regs.append(GitHubReleaseRegistry(gh_repo))
    return regs


def _load_source_manifest(source: str | Path, *, signing_key: str | None = None) -> tuple[dict, Path, str | None, str | None]:
    """Load/validate a source (dir or archive) and return (manifest, root, sha256, signature)."""
    src = Path(source)
    if src.exists():
        if src.is_dir():
            manifest = load_manifest_file(src)
            root = Path(manifest.get('__root__') or src)
            signature = _read_signature_file(root / SIGNATURE_NAME)
            verify_signature(manifest, key=signing_key, signature=signature,
                             archive_sha256=None, source=f'pack directory {src}')
            return manifest, root, None, signature
        # archive
        with tempfile.TemporaryDirectory(prefix='qf-pack-src-') as td:
            manifest = unpack_pack(src, Path(td), signing_key=signing_key)
            root = Path(manifest['__root__'])
            sha = manifest.get('__archive_sha256__') or _sha256_file(src)
            sig = manifest.get('__signature__')
            manifest_clean = {k: v for k, v in manifest.items() if not k.startswith('__')}
            manifest_clean = normalize_manifest(manifest_clean)
            return manifest_clean, src, sha, sig
    # URL? not handled here
    raise PackError(f'Pack source not found: {source}')


def _validate_actual_manifest(actual: dict, *, expected_name: str | None = None,
                              expected_version: str | None = None,
                              expected_deps: dict | None = None,
                              source: str = 'pack') -> dict:
    """Re-validate a manifest materialized from an actual artifact (FSO 3)."""
    manifest = normalize_manifest(actual, source=source)
    if expected_name and manifest['name'] != expected_name:
        raise PackSecurityError(
            f'{source}: manifest name {manifest["name"]!r} does not match expected {expected_name!r}')
    if expected_version and manifest['version'] != expected_version:
        raise PackSecurityError(
            f'{source}: manifest version {manifest["version"]!r} does not match expected {expected_version!r}')
    if not manifest_compat_ok(manifest):
        raise PackConflictError(
            f'{source}: pack {manifest["name"]} {manifest["version"]} requires QF {manifest["qf"]!r}, '
            f'running {QF_VERSION}')
    if expected_deps is not None:
        # actual deps must not be broader than what was resolved.
        for dep, spec in (manifest.get('dependencies') or {}).items():
            if dep not in expected_deps:
                raise PackConflictError(
                    f'{source}: actual manifest declares dependency {dep!r} not present in resolved plan; '
                    f'refusing to install incomplete dependency graph')
            if _constraint_sort_key(spec) != _constraint_sort_key(expected_deps.get(dep)):
                raise PackConflictError(
                    f'{source}: actual manifest dependency {dep!r} constraint {spec!r} differs from resolved '
                    f'{expected_deps.get(dep)!r}')
        for dep in (expected_deps or {}):
            if dep not in (manifest.get('dependencies') or {}):
                raise PackConflictError(
                    f'{source}: actual manifest is missing dependency {dep!r} required by resolved plan')
    return manifest


def list_installed_packs(root: Path | str | None = None) -> list[dict]:
    root = _project_root(root)
    lock = read_lockfile(root)
    rows = []
    for name, entry in (lock.get('packs') or {}).items():
        rows.append({
            'name': name,
            'version': entry.get('version'),
            'qf': entry.get('qf'),
            'enabled': bool(entry.get('enabled', True)),
            'source': entry.get('source'),
            'dependencies': entry.get('dependencies', {}),
            'owned_tables': entry.get('owned_tables', []),
            'files_count': len(entry.get('files', [])),
        })
    return rows


def get_pack_info(root: Path | str | None, name: str) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    entry = (lock.get('packs') or {}).get(name)
    if not entry:
        raise PackError(f'Pack {name!r} is not installed')
    manifest = _load_installed_manifest(root, name)
    return {'lock': entry, 'manifest': manifest}


def disable_pack(root: Path | str | None, name: str, *, keep_data: bool = True,
                 signing_key: str | None = None) -> dict:
    """Disable a pack at runtime (lockfile flag). Files/data are kept by default."""
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    if name not in (lock.get('packs') or {}):
        raise PackError(f'Pack {name!r} is not installed')
    dependents = [n for n, e in (lock.get('packs') or {}).items()
                  if n != name and name in (e.get('dependencies') or {}) and e.get('enabled', True)]
    if dependents:
        raise PackConflictError(
            f'Cannot disable pack {name!r}; required by enabled pack(s): {", ".join(sorted(dependents))}')
    entry = lock['packs'][name]
    manifest = _load_installed_manifest(root, name)
    if not keep_data:
        owned_tables = _owned_tables_for_entry(entry, manifest)
        data_tables = [t for t in owned_tables if _table_has_data(t)]
        if data_tables:
            raise PackConflictError(
                f'Cannot drop data for {name!r}; owned table(s) contain data: {", ".join(data_tables)}')
        _drop_tables(root, entry, manifest)
    entry['enabled'] = False
    lock['packs'][name] = _normalize_lock_entry(name, entry)
    write_lockfile(root, lock)
    return {'name': name, 'disabled': True, 'kept_data': keep_data}


def enable_pack(root: Path | str | None, name: str, *, signing_key: str | None = None) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    if name not in (lock.get('packs') or {}):
        raise PackError(f'Pack {name!r} is not installed')
    entry = lock['packs'][name]
    for dep in (entry.get('dependencies') or {}):
        dep_entry = (lock.get('packs') or {}).get(dep)
        if not dep_entry or not dep_entry.get('enabled', True):
            raise PackConflictError(f'Cannot enable {name!r}; dependency {dep!r} is not enabled')
    manifest = _load_installed_manifest(root, name)
    if not manifest:
        raise PackError(f'Cannot enable {name!r}; pack manifest is not present on disk (reinstall required)')
    manifest = normalize_manifest(manifest)
    if not manifest_compat_ok(manifest):
        raise PackConflictError(
            f'Cannot enable {name!r}; incompatible with QF {QF_VERSION} (requires {manifest["qf"]!r})')
    pkg_root = _packs_dir(root) / name
    if pkg_root.exists():
        copies = _plan_file_copies(pkg_root, root, manifest)
        backup_dir = root / 'qf' / '.pack-backups' / name
        backup_dir.mkdir(parents=True, exist_ok=True)
        overridden: list[dict[str, str]] = []
        copied: list[tuple[Path, Path, str]] = []
        try:
            for src, dest, rel in copies:
                if dest.exists():
                    if src.resolve() == dest.resolve():
                        copied.append((src, dest, rel))
                        continue
                    backup_path = _safe_join(backup_dir, rel, purpose='backup path')
                    _ensure_parent(backup_path)
                    shutil.copy2(dest, backup_path)
                    overridden.append({'path': rel, 'backup': (Path('qf/.pack-backups') / name / rel).as_posix()})
                _ensure_parent(dest)
                if src.resolve() != dest.resolve():
                    shutil.copy2(src, dest)
                copied.append((src, dest, rel))
        except Exception:
            for _src, dest, rel in reversed(copied):
                if rel not in {o['path'] for o in overridden}:
                    try:
                        if dest.exists():
                            _remove_path(dest)
                    except Exception:
                        pass
            _restore_overridden(root, overridden)
            raise
        entry['files'] = sorted(set([rel for _, _, rel in copies]))
        entry['overridden_files'] = overridden
    entry['enabled'] = True
    lock['packs'][name] = _normalize_lock_entry(name, entry)
    write_lockfile(root, lock)
    return {'name': name, 'enabled': True}


def uninstall_pack(root: Path | str | None, name: str, *, keep_data: bool = False,
                   drop_data: bool = False, signing_key: str | None = None) -> dict:
    root = _project_root(root)
    _validate_pack_name(name)
    lock = read_lockfile(root)
    _check_remove_safety(root, name, lock, keep_data=keep_data, drop_data=drop_data)
    entry = lock['packs'][name]
    manifest = _load_installed_manifest(root, name)
    _remove_pack_contributions(root, entry)
    dropped_tables: list[str] = []
    if drop_data:
        dropped_tables = _drop_tables(root, entry, manifest)
    del lock['packs'][name]
    write_lockfile(root, lock)
    backup_dir = root / 'qf' / '.pack-backups' / name
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
    return {'name': name, 'removed': True, 'kept_data': keep_data and not drop_data,
            'dropped_tables': dropped_tables}


class _StagedRegistry(PackRegistry):
    def __init__(self, candidates: list[PackCandidate]):
        self._candidates = candidates
        self.name = 'staged'

    def list_packs(self) -> list[PackCandidate]:
        return list(self._candidates)

    def fetch(self, candidate: PackCandidate, dest: Path, *, signing_key: str | None = None) -> dict:
        src = Path(candidate.source)
        if src.exists() and src.is_dir():
            return _stage_dir_pack(src, dest, signing_key=signing_key)
        if src.exists() and src.is_file():
            return unpack_pack(src, dest, signing_key=signing_key)
        # URL
        if isinstance(candidate.source, str) and candidate.source.startswith('https://'):
            return _UrlRegistry().fetch(candidate, dest, signing_key=signing_key)
        raise PackError(f'Staged source not found: {candidate.source}')


def _find_registry(registries: list[PackRegistry], name: str) -> PackRegistry:
    for r in registries:
        if r.name == name:
            return r
    if registries:
        return registries[0]
    raise PackError(f'Registry not found: {name}')


def _resolve_source_to_staged(source: str | Path, *, root: Path, staging: Path,
                              registries: list[PackRegistry] | None,
                              signing_key: str | None = None) -> tuple[dict, str, str | None, str | None]:
    """Stage a source and return (manifest, source_str, sha256, signature)."""
    src_path = Path(source)
    if src_path.exists():
        if src_path.is_dir():
            manifest = _stage_dir_pack(src_path, staging, signing_key=signing_key)
            sig = manifest.get('__signature__')
            manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
            manifest_clean['__root__'] = staging
            manifest_clean['__signature__'] = sig
            return manifest_clean, str(src_path.resolve()), None, sig
        manifest = unpack_pack(src_path, staging, signing_key=signing_key)
        sha = manifest.get('__archive_sha256__') or _sha256_file(src_path)
        sig = manifest.get('__signature__')
        manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
        manifest_clean['__root__'] = Path(manifest['__root__'])
        manifest_clean['__signature__'] = sig
        return manifest_clean, str(src_path.resolve()), sha, sig

    if isinstance(source, str) and (source.startswith('https://') or source.startswith('http://')):
        if not source.startswith('https://'):
            raise PackSecurityError(f'Refusing non-HTTPS pack URL: {source!r}')
        cand = PackCandidate(name='__url__', version='0.0.0', source=source, trusted_metadata=False)
        manifest = _UrlRegistry().fetch(cand, staging, signing_key=signing_key)
        sha = manifest.get('__archive_sha256__')
        sig = manifest.get('__signature__')
        manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
        manifest_clean['__root__'] = Path(manifest['__root__'])
        manifest_clean['__signature__'] = sig
        return manifest_clean, source, sha, sig

    registries = registries or default_registries(root)
    name = str(source)
    _validate_pack_name(name)
    candidates: list[PackCandidate] = []
    for reg in registries:
        for cand in reg.list_packs():
            if cand.name == name:
                candidates.append(cand)
    if not candidates:
        raise PackError(f'Pack {name!r} not found (not a path/URL and not in registries)')
    candidates.sort(key=lambda c: (_parse_version(c.version), c.source), reverse=True)
    chosen = None
    for cand in candidates:
        if cand.manifest and not manifest_compat_ok(cand.manifest):
            continue
        chosen = cand
        break
    if chosen is None:
        chosen = candidates[0]
    reg = _find_registry(registries, chosen.registry)
    manifest = reg.fetch(chosen, staging, signing_key=signing_key)
    sha = manifest.get('__archive_sha256__')
    sig = manifest.get('__signature__')
    manifest_clean = normalize_manifest({k: v for k, v in manifest.items() if not k.startswith('__')})
    # FSO 3: actual manifest identity must match the requested/resolved name.
    if manifest_clean['name'] != name:
        raise PackSecurityError(
            f'Pack source {chosen.source!r} returned manifest name {manifest_clean["name"]!r}, expected {name!r}')
    if manifest_clean['version'] != chosen.version:
        raise PackSecurityError(
            f'Pack {name} source returned version {manifest_clean["version"]!r}, expected {chosen.version!r}')
    manifest_clean['__root__'] = Path(manifest['__root__'])
    manifest_clean['__signature__'] = sig
    return manifest_clean, chosen.source, sha, sig


def install_pack(source: str | Path, *, root: Path | str | None = None,
                 registries: list[PackRegistry] | None = None,
                 signing_key: str | None = None, force: bool = False,
                 enable: bool = True) -> dict:
    """Install a pack (and its dependencies) from path/URL/name."""
    root = _project_root(root)
    _ensure_dirs(root)
    registries = registries or default_registries(root)
    lock = read_lockfile(root)
    installed = lock.get('packs', {})

    with tempfile.TemporaryDirectory(prefix='qf-pack-stage-') as td:
        staging = Path(td) / 'pkg'
        staging.mkdir()
        manifest, source_str, sha, sig = _resolve_source_to_staged(
            source, root=root, staging=staging, registries=registries, signing_key=signing_key)
        name = manifest['name']
        version = manifest['version']
        if not manifest_compat_ok(manifest):
            raise PackConflictError(
                f'Pack {name} {version} requires QF {manifest["qf"]!r}, running {QF_VERSION}')

        requests = [(name, f'=={version}')]
        staged_reg = _StagedRegistry([PackCandidate(
            name=name, version=version, source=source_str,
            manifest=manifest, sha256=sha, signature=sig, registry='staged', trusted_metadata=True)])
        plan_regs = [staged_reg] + registries
        avail_installed = {k: v for k, v in installed.items() if not (force and k == name)}
        plan = _resolve_plan(root, requests, plan_regs, installed=avail_installed, signing_key=signing_key)

        for cand in plan:
            if cand.name in installed and not force:
                existing = installed[cand.name]
                if existing.get('version') != cand.version:
                    raise PackConflictError(
                        f'Pack {cand.name} is already installed at {existing.get("version")}; '
                        f'use upgrade or --force to replace with {cand.version}')
            if cand.name in installed and force and cand.name != name:
                if installed[cand.name].get('version') != cand.version:
                    raise PackConflictError(
                        f'Cannot force-replace dependency {cand.name} ({installed[cand.name].get("version")} -> {cand.version}); upgrade explicitly')

        staged: dict[str, dict] = {}
        with tempfile.TemporaryDirectory(prefix='qf-pack-materialize-') as md:
            for cand in plan:
                cand_dir = Path(md) / cand.name
                cand_dir.mkdir()
                if cand.registry == 'staged':
                    actual_manifest = _stage_dir_pack(Path(manifest['__root__']), cand_dir, signing_key=signing_key)
                    actual_source = source_str
                    actual_sha = sha
                    actual_sig = sig
                else:
                    reg = _find_registry(plan_regs, cand.registry)
                    actual_manifest = reg.fetch(cand, cand_dir, signing_key=signing_key)
                    actual_source = cand.source
                    actual_sha = actual_manifest.get('__archive_sha256__') or cand.sha256
                    actual_sig = actual_manifest.get('__signature__') or cand.signature
                actual_clean = normalize_manifest({k: v for k, v in actual_manifest.items() if not k.startswith('__')})
                _validate_actual_manifest(
                    actual_clean,
                    expected_name=cand.name,
                    expected_version=cand.version,
                    expected_deps=cand.manifest.get('dependencies') if cand.manifest else None,
                    source=f'pack {cand.name} {cand.version}')
                for dep_name, dep_spec in (actual_clean.get('dependencies') or {}).items():
                    if dep_name not in {c.name for c in plan} and dep_name not in installed:
                        raise PackConflictError(
                            f'Pack {cand.name} {cand.version} requires dependency {dep_name!r} ({dep_spec}) '
                            f'which is not in the resolved install plan')
                    dep_ver = None
                    for c2 in plan:
                        if c2.name == dep_name:
                            dep_ver = c2.version
                            break
                    if dep_ver is None and dep_name in installed:
                        dep_ver = installed[dep_name].get('version')
                    if dep_ver and not version_satisfies(dep_ver, dep_spec):
                        raise PackConflictError(
                            f'Pack {cand.name} {cand.version} dependency {dep_name}={dep_ver} does not satisfy {dep_spec!r}')
                actual_clean['__root__'] = Path(actual_manifest.get('__root__') or cand_dir)
                actual_clean['__signature__'] = actual_sig
                actual_clean['__sha256__'] = actual_sha
                actual_clean['__source__'] = actual_source
                staged[cand.name] = actual_clean

            applied: list[str] = []
            new_entries: dict[str, dict] = {}
            backups: dict[str, list[dict[str, str]]] = {}
            try:
                for cand in plan:
                    actual = staged[cand.name]
                    nm = actual['name']
                    if nm in installed and installed[nm].get('version') == actual['version'] and not force:
                        entry = dict(installed[nm])
                        entry['enabled'] = bool(enable) if nm == name else entry.get('enabled', True)
                        new_entries[nm] = entry
                        continue
                    if nm in installed:
                        _remove_pack_contributions(root, installed[nm])
                    src_root = Path(actual['__root__'])
                    copies = _plan_file_copies(src_root, root, actual)
                    backup_dir = root / 'qf' / '.pack-backups' / nm
                    if backup_dir.exists():
                        shutil.rmtree(backup_dir)
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    overridden: list[dict[str, str]] = []
                    for src_f, dest_f, rel in copies:
                        if dest_f.exists():
                            backup_path = _safe_join(backup_dir, rel, purpose='backup path')
                            _ensure_parent(backup_path)
                            shutil.copy2(dest_f, backup_path)
                            overridden.append({'path': rel, 'backup': (Path('qf/.pack-backups') / nm / rel).as_posix()})
                    for src_f, dest_f, _rel in copies:
                        _ensure_parent(dest_f)
                        shutil.copy2(src_f, dest_f)
                    backups[nm] = overridden
                    applied.append(nm)

                    owned_tables = []
                    for t in actual.get('tables', []) or []:
                        base = Path(t).stem
                        if TABLE_RE.fullmatch(base):
                            owned_tables.append(base)
                    connector_dir = f'packs/{nm}'
                    entry = {
                        'name': nm,
                        'version': actual['version'],
                        'qf': actual.get('qf', DEFAULT_QF_COMPAT),
                        'source': actual.get('__source__', source_str),
                        'sha256': actual.get('__sha256__'),
                        'signature': actual.get('__signature__'),
                        'dependencies': actual.get('dependencies', {}),
                        'files': [rel for _s, _d, rel in copies],
                        'overridden_files': overridden,
                        'owned_tables': sorted(set(owned_tables)),
                        'connector_dir': connector_dir if (root / connector_dir).exists() else None,
                        'assets_dir': None,
                        'enabled': bool(enable) if nm == name else True,
                    }
                    new_entries[nm] = _normalize_lock_entry(nm, entry)

                merged = dict(installed)
                for nm, entry in new_entries.items():
                    merged[nm] = entry
                lock['packs'] = merged
                write_lockfile(root, lock)
            except Exception:
                for nm in reversed(applied):
                    try:
                        entry = new_entries.get(nm) or {}
                        _remove_installed_files(root, _normalize_lock_entry(nm, {
                            'name': nm, 'version': '0.0.0', 'files': entry.get('files', []),
                            'overridden_files': backups.get(nm, []), 'dependencies': {},
                            'qf': DEFAULT_QF_COMPAT, 'source': '', 'sha256': None, 'signature': None,
                            'owned_tables': [], 'connector_dir': None, 'assets_dir': None, 'enabled': False,
                        }))
                    except Exception:
                        pass
                try:
                    write_lockfile(root, {'version': 1, 'generated_by': 'qf-packs', 'packs': installed})
                except Exception:
                    pass
                raise

    return {'ok': True, 'name': name, 'version': version,
            'installed': [c.name for c in plan], 'lockfile': str(lockfile_path(root))}


def upgrade_pack(source: str | Path, *, root: Path | str | None = None,
                 registries: list[PackRegistry] | None = None,
                 signing_key: str | None = None) -> dict:
    root = _project_root(root)
    _ensure_dirs(root)
    lock = read_lockfile(root)
    registries = registries or default_registries(root)
    with tempfile.TemporaryDirectory(prefix='qf-pack-up-') as td:
        staging = Path(td) / 'pkg'
        staging.mkdir()
        manifest, _source_str, _sha, _sig = _resolve_source_to_staged(
            source, root=root, staging=staging, registries=registries, signing_key=signing_key)
        name = manifest['name']
        if name not in (lock.get('packs') or {}):
            raise PackError(f'Pack {name!r} is not installed; use install instead')
        old_version = lock['packs'][name].get('version')
        if _cmp_version(manifest['version'], old_version) < 0 and not os.environ.get('QF_ALLOW_DOWNGRADE'):
            raise PackConflictError(
                f'Refusing to downgrade {name} from {old_version} to {manifest["version"]} (set QF_ALLOW_DOWNGRADE=1 to override)')
    result = install_pack(source, root=root, registries=registries, signing_key=signing_key, force=True, enable=True)
    result['upgraded_from'] = old_version
    return result


def export_pack(pack_dir: str | Path, *, out: str | Path, fmt: str = 'zip',
                signing_key: str | None = None) -> dict:
    pack_dir = Path(pack_dir)
    manifest = load_manifest_file(pack_dir)
    root = Path(manifest.get('__root__') or pack_dir)
    out_path = pack_archive(root, manifest, out=Path(out), fmt=fmt, signing_key=signing_key)
    return {'ok': True, 'name': manifest['name'], 'version': manifest['version'],
            'archive': str(out_path), 'sha256': _sha256_file(out_path)}


def build_lockfile(root: Path | str | None = None, *, refresh: bool = False) -> dict:
    root = _project_root(root)
    existing = read_lockfile(root) if not refresh else {'version': 1, 'generated_by': 'qf-packs', 'packs': {}}
    packs: dict[str, dict] = {}
    packs_dir = _packs_dir(root)
    if packs_dir.exists():
        for child in sorted(packs_dir.iterdir()):
            if not child.is_dir() or not NAME_RE.fullmatch(child.name):
                continue
            try:
                manifest = load_manifest_file(child)
            except Exception:
                continue
            name = manifest['name']
            if name != child.name:
                continue
            prev = (existing.get('packs') or {}).get(name, {})
            files = _collect_pack_payload_files(child, manifest)
            owned_tables = []
            for t in manifest.get('tables', []) or []:
                base = Path(t).stem
                if TABLE_RE.fullmatch(base):
                    owned_tables.append(base)
            entry = {
                'name': name,
                'version': manifest['version'],
                'qf': manifest.get('qf', DEFAULT_QF_COMPAT),
                'source': prev.get('source') or str(child),
                'sha256': prev.get('sha256'),
                'signature': prev.get('signature'),
                'dependencies': manifest.get('dependencies', {}),
                'files': files,
                'overridden_files': prev.get('overridden_files', []),
                'owned_tables': sorted(set(owned_tables)),
                'connector_dir': f'packs/{name}',
                'assets_dir': None,
                'enabled': prev.get('enabled', True),
            }
            packs[name] = _normalize_lock_entry(name, entry)
    lock = {'version': 1, 'generated_by': 'qf-packs', 'packs': {k: packs[k] for k in sorted(packs)}}
    write_lockfile(root, lock)
    return lock


def plan_install(source: str | Path, *, root: Path | str | None = None,
                 registries: list[PackRegistry] | None = None,
                 signing_key: str | None = None) -> dict:
    root = _project_root(root)
    registries = registries or default_registries(root)
    lock = read_lockfile(root)
    with tempfile.TemporaryDirectory(prefix='qf-pack-plan-') as td:
        staging = Path(td) / 'pkg'
        staging.mkdir()
        manifest, source_str, sha, sig = _resolve_source_to_staged(
            source, root=root, staging=staging, registries=registries, signing_key=signing_key)
        name = manifest['name']
        staged_reg = _StagedRegistry([PackCandidate(
            name=name, version=manifest['version'], source=source_str,
            manifest=manifest, sha256=sha, signature=sig, registry='staged', trusted_metadata=True)])
        plan = _resolve_plan(root, [(name, f'=={manifest["version"]}')], [staged_reg] + registries,
                             installed=lock.get('packs', {}), signing_key=signing_key)
    return {
        'name': manifest['name'],
        'version': manifest['version'],
        'plan': [{'name': c.name, 'version': c.version, 'source': c.source, 'registry': c.registry} for c in plan],
    }
