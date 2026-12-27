"""Environment promotion, immutable releases, diff/rollback and tenant publishing.

The builder project on disk is the *draft workspace*.  Publishing validates the
draft and writes an immutable metadata snapshot under::

    projects/<slug>/releases/
      environments.yaml             environment policy configuration
      snapshots/<release-id>/       immutable copy of app metadata files
      records/<release-id>.json     release metadata (hash, author, diff ...)
      active/<environment>/<tenant>.json
      audit.jsonl                   append-only release audit trail
      .locks/                       concurrent publish / audit locks

Active pointers are swapped atomically with ``os.replace`` so readers either
see the previous release or the complete new release, never a partial copy.
Runtime startup (``hms.create_app``) activates the active snapshot when
``QF_ENVIRONMENT`` is a published environment; the working draft remains the
``dev`` workspace and cannot leak into ``staging``/``prod`` until published.

Release ownership is strict: every release belongs to exactly one tenant (or
the global ``''`` tenant).  Listing, history, diff, rollback and promotion all
verify tenant ownership and never cross tenant boundaries.
"""
from __future__ import annotations

import contextlib
import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

ROOT = Path(__file__).resolve().parents[2]

ENV_RE = re.compile(r'^[a-z][a-z0-9_-]{0,40}$')
TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
RELEASE_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,90}$')
GLOBAL_TENANT = ''

DEFAULT_ENVIRONMENTS: dict[str, dict[str, Any]] = {
    'dev': {
        'label': 'Development',
        'description': 'Draft workspace; edits are live here until published.',
        'requires_migration_approval': False,
    },
    'staging': {
        'label': 'Staging',
        'description': 'Published snapshots for pre-production verification.',
        'requires_migration_approval': False,
    },
    'prod': {
        'label': 'Production',
        'description': 'Published production snapshots.',
        'requires_migration_approval': False,
    },
}

# Files that are runtime state / governance rather than application metadata.
_IGNORED_TOP_LEVEL = {'releases', '.runtime', '__pycache__', '.git',
                      'instance', 'logs'}
_IGNORED_FILES = {'app.db', 'environments.yaml'}
_IGNORED_REL = {'qf/environments.yaml'}
_LOCK_TIMEOUT = float(os.environ.get('QF_RELEASE_LOCK_TIMEOUT', '45'))


class QFReleaseError(Exception):
    """An environment, release, publish gate or tenant operation is invalid."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _normalise_environment(name: Any, *, default: str = 'staging') -> str:
    value = str(name).strip() if name is not None else ''
    if not value:
        value = default
    # Allow 'production'/'development' shorthand while keeping stable keys.
    alias = {'production': 'prod', 'development': 'dev', 'draft': 'dev'}
    value = alias.get(value, value)
    if not ENV_RE.fullmatch(value):
        raise QFReleaseError(f'invalid environment name {name!r}')
    return value


def _normalise_tenant(tenant: Any) -> str:
    if tenant is None:
        return GLOBAL_TENANT
    if isinstance(tenant, bool):
        raise QFReleaseError(f'invalid tenant {tenant!r}')
    value = str(tenant).strip()
    if value.lower() in ('global', '*', 'all'):
        return GLOBAL_TENANT
    if not value:
        return GLOBAL_TENANT
    if not TENANT_RE.fullmatch(value):
        raise QFReleaseError(f'invalid tenant name {tenant!r}')
    return value


def _tenant_token(tenant: str) -> str:
    return '_global' if not tenant else tenant


def _actor_name(actor: Any) -> str:
    if actor is None:
        return os.environ.get('QF_RELEASE_AUTHOR') or 'system'
    if isinstance(actor, str):
        return actor
    if isinstance(actor, dict):
        for key in ('username', 'name', 'id', 'email'):
            if actor.get(key) not in (None, ''):
                return str(actor[key])
        return 'system'
    for attr in ('username', 'name', 'id', 'email'):
        value = getattr(actor, attr, None)
        if value not in (None, ''):
            return str(value)
    return str(actor)


def _project_path(slug: str) -> Path:
    from hms.services import qf_builder
    return qf_builder._project_path(slug)


def _releases_dir(project: Path) -> Path:
    return project / 'releases'


def _ensure_dir(path: Path, mode: int | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:  # pragma: no cover - filesystem dependent
            pass
    return path


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp'
    try:
        with tmp.open('wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()


def _atomic_write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, indent=2, sort_keys=False, default=str) + '\n'
    _atomic_write_bytes(path, text.encode('utf-8'))


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _read_yaml_file(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
    except (OSError, yaml.YAMLError):
        return None


# ---------------------------------------------------------------------------
# Concurrency locks
# ---------------------------------------------------------------------------

_LOCK_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_HELD_LOCKS = threading.local()


@contextlib.contextmanager
def _file_lock(path: Path, timeout: float | None = None):
    if timeout is None:
        timeout = float(os.environ.get('QF_RELEASE_LOCK_TIMEOUT',
                                       _LOCK_TIMEOUT))
    timeout = max(0.0, float(timeout))
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.resolve())
    held = getattr(_HELD_LOCKS, 'counts', None)
    if held is None:
        held = {}
        _HELD_LOCKS.counts = held
    if held.get(key, 0) > 0:
        # Re-entrant same-thread acquisition (e.g. a publish helper called
        # inside an explicit lock context) must not deadlock on flock.
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
            if held[key] <= 0:
                held.pop(key, None)
        return
    with _LOCK_GUARD:
        local = _THREAD_LOCKS.setdefault(key, threading.RLock())
    deadline = time.monotonic() + timeout
    acquired_local = False
    while not acquired_local:
        if local.acquire(timeout=max(0.01, deadline - time.monotonic())):
            acquired_local = True
        elif time.monotonic() >= deadline:
            raise QFReleaseError(
                f'timed out waiting for release lock {path.name}')
    handle = None
    try:
        handle = path.open('a+b')
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise QFReleaseError(
                        f'timed out waiting for release lock {path.name}')
                time.sleep(0.02)
        held[key] = 1
        yield
    finally:
        held.pop(key, None)
        if handle is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()
        local.release()


def _lock_path(project: Path, name: str) -> Path:
    return _releases_dir(project) / '.locks' / f'{name}.lock'


@contextlib.contextmanager
def publish_lock(slug: str, environment: str = 'staging',
                 tenant: str = '', timeout: float | None = None):
    """Serialise publish/rollback/promote mutations for one environment.

    Both a process-local ``RLock`` and an advisory ``flock`` are taken so
    concurrent threads and concurrent processes cannot interleave snapshot and
    pointer writes.
    """
    project = _project_path(slug)
    environment = _normalise_environment(environment, default='staging')
    _normalise_tenant(tenant)
    lock_file = _lock_path(project, f'env-{environment}')
    with _file_lock(lock_file, timeout=timeout):
        yield lock_file


@contextlib.contextmanager
def _audit_lock(project: Path):
    lock_file = _lock_path(project, 'audit')
    with _file_lock(lock_file):
        yield lock_file


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------

def _coerce_env_config(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {'requires_migration_approval': value}
    if isinstance(value, dict):
        config = dict(value)
        config['requires_migration_approval'] = bool(
            config.get('requires_migration_approval', False))
        return config
    if value is None:
        return {'requires_migration_approval': False}
    raise QFReleaseError(f'invalid environment configuration {value!r}')


def _environment_files(project: Path) -> list[Path]:
    return [
        _releases_dir(project) / 'environments.yaml',
        project / 'environments.yaml',
        project / 'qf' / 'environments.yaml',
    ]


def environments(slug: str, include_defaults: bool = True) -> dict[str, dict]:
    """Return every configured environment with effective policy fields."""
    project = _project_path(slug)
    result: dict[str, dict] = copy.deepcopy(DEFAULT_ENVIRONMENTS) \
        if include_defaults else {}
    # Lowest priority first; releases/environments.yaml wins.
    for path in reversed(_environment_files(project)):
        data = _read_yaml_file(path)
        if data is None:
            continue
        if isinstance(data, dict) and isinstance(data.get('environments'), dict):
            raw = data['environments']
        elif isinstance(data, dict):
            raw = {key: value for key, value in data.items()
                   if key not in ('version', 'name', 'description')}
        else:
            raise QFReleaseError(f'{path}: environment config must be a mapping')
        for name, value in raw.items():
            name = str(name).strip()
            if not ENV_RE.fullmatch(name):
                raise QFReleaseError(f'{path}: invalid environment {name!r}')
            current = result.get(name) or {}
            merged = {**current, **_coerce_env_config(value)}
            merged['name'] = name
            merged.setdefault('label', name.replace('_', ' ').title())
            merged.setdefault('description', '')
            result[name] = merged
    for name, config in list(result.items()):
        config['name'] = name
        config.setdefault('label', name.replace('_', ' ').title())
        config.setdefault('description', '')
        config['requires_migration_approval'] = bool(
            config.get('requires_migration_approval', False))
    return result


def environment_names(slug: str) -> list[str]:
    envs = environments(slug)
    for rec in _all_release_records(slug):
        name = rec.get('environment')
        if name and name not in envs:
            envs[name] = {
                'name': name,
                'label': str(name).replace('_', ' ').title(),
                'description': '',
                'requires_migration_approval': False,
            }
    return list(envs)


def list_environments(slug: str) -> list[dict]:
    envs = environments(slug)
    for rec in _all_release_records(slug):
        name = rec.get('environment')
        if name and name not in envs:
            envs[name] = {
                'name': name,
                'label': str(name).replace('_', ' ').title(),
                'description': '',
                'requires_migration_approval': False,
            }
    rows = []
    for name in sorted(envs, key=lambda item: (
            0 if item == 'dev' else 1 if item == 'staging' else
            2 if item == 'prod' else 3, item)):
        config = dict(envs[name])
        config['name'] = name
        rows.append(config)
    return rows


def get_environment(slug: str, name: str) -> dict:
    name = _normalise_environment(name)
    envs = environments(slug)
    config = dict(envs.get(name) or {
        'name': name,
        'label': name.replace('_', ' ').title(),
        'description': '',
        'requires_migration_approval': False,
    })
    config['name'] = name
    config.setdefault('requires_migration_approval', False)
    return config


def save_environments(slug: str, data: dict) -> dict:
    project = _project_path(slug)
    if not isinstance(data, dict):
        raise QFReleaseError('environment config must be a mapping')
    raw = data.get('environments') if isinstance(data.get('environments'), dict) \
        else data
    cleaned: dict[str, dict] = {}
    for name, value in raw.items():
        name = str(name).strip()
        if not ENV_RE.fullmatch(name):
            raise QFReleaseError(f'invalid environment name {name!r}')
        cleaned[name] = _coerce_env_config(value)
    path = _releases_dir(project) / 'environments.yaml'
    _atomic_write_bytes(path, yaml.safe_dump(
        {'version': 1, 'environments': cleaned}, sort_keys=False,
        allow_unicode=True).encode('utf-8'))
    return environments(slug)


def save_environment(slug: str, name: str, **config) -> dict:
    project = _project_path(slug)
    name = _normalise_environment(name)
    current = {}
    path = _releases_dir(project) / 'environments.yaml'
    existing = _read_yaml_file(path)
    if isinstance(existing, dict):
        raw = existing.get('environments') if isinstance(
            existing.get('environments'), dict) else existing
        if isinstance(raw, dict):
            current = {str(key): _coerce_env_config(value)
                       for key, value in raw.items()
                       if key not in ('version', 'name', 'description')}
    entry = current.get(name, {})
    entry.update({key: value for key, value in config.items()
                  if key in ('requires_migration_approval', 'label',
                             'description')})
    if 'requires_migration_approval' in entry:
        entry['requires_migration_approval'] = bool(
            entry['requires_migration_approval'])
    current[name] = entry
    _atomic_write_bytes(path, yaml.safe_dump(
        {'version': 1, 'environments': current}, sort_keys=False,
        allow_unicode=True).encode('utf-8'))
    return get_environment(slug, name)


configure_environment = save_environment


# ---------------------------------------------------------------------------
# File maps, snapshots and hashing
# ---------------------------------------------------------------------------

def _ignored_rel(rel: str) -> bool:
    parts = Path(rel).parts
    if not parts:
        return True
    if parts[0] in _IGNORED_TOP_LEVEL:
        return True
    if any(part == '__pycache__' or part.startswith('.') and part not in ('.', '..')
           for part in parts):
        return True
    if rel in _IGNORED_FILES or rel in _IGNORED_REL:
        return True
    name = parts[-1]
    if name.endswith(('.tmp', '.pyc')):
        return True
    if name == 'app.db' or name.startswith('app.db-'):
        return True
    return False


def _file_map(root: Path, *, include_all: bool = False) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not root.is_dir():
        return files
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        rel_dir = current.relative_to(root)
        if rel_dir == Path('.'):
            dirnames[:] = sorted(
                name for name in dirnames
                if not (name in _IGNORED_TOP_LEVEL or name.startswith('.')))
        else:
            dirnames[:] = sorted(name for name in dirnames
                                 if name != '__pycache__' and not name.startswith('.'))
        for filename in sorted(filenames):
            path = current / filename
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            if not include_all and _ignored_rel(rel):
                continue
            try:
                files[rel] = path.read_bytes()
            except OSError:
                continue
    return files


def _hash_file_map(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for rel in sorted(files):
        digest.update(rel.encode('utf-8'))
        digest.update(b'\0')
        content = files[rel]
        digest.update(str(len(content)).encode('ascii'))
        digest.update(b'\0')
        digest.update(content)
        digest.update(b'\0')
    return digest.hexdigest()


def compute_content_hash_from_files(files: dict[str, bytes]) -> str:
    return _hash_file_map(files)


def compute_content_hash(slug: str) -> str:
    """Content hash of the current draft app metadata."""
    return _hash_file_map(_file_map(_project_path(slug)))


def _snapshots_dir(project: Path) -> Path:
    return _releases_dir(project) / 'snapshots'


def _records_dir(project: Path) -> Path:
    return _releases_dir(project) / 'records'


def _snapshot_path(project: Path, release_id: str) -> Path:
    if not RELEASE_RE.fullmatch(str(release_id or '')):
        raise QFReleaseError(f'invalid release id {release_id!r}')
    return _snapshots_dir(project) / str(release_id)


def _record_path(project: Path, release_id: str) -> Path:
    if not RELEASE_RE.fullmatch(str(release_id or '')):
        raise QFReleaseError(f'invalid release id {release_id!r}')
    return _records_dir(project) / f'{release_id}.json'


def _write_snapshot(project: Path, release_id: str,
                    files: dict[str, bytes]) -> Path:
    final = _snapshot_path(project, release_id)
    if final.exists():
        raise QFReleaseError(f'snapshot {release_id!r} already exists')
    tmp_root = _releases_dir(project) / '.tmp'
    _ensure_dir(tmp_root)
    tmp = tmp_root / f'{release_id}.{os.getpid()}.{uuid.uuid4().hex}'
    try:
        _ensure_dir(tmp)
        for rel, content in sorted(files.items()):
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tmp, final)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
    return final


def _new_release_id(files: dict[str, bytes]) -> str:
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')
    digest = _hash_file_map(files)[:8]
    return f'rel-{stamp}-{digest}-{uuid.uuid4().hex[:6]}'


# ---------------------------------------------------------------------------
# Release records / pointers / audit
# ---------------------------------------------------------------------------

def _all_release_records(slug: str) -> list[dict]:
    project = _project_path(slug)
    folder = _records_dir(project)
    if not folder.is_dir():
        return []
    records = []
    for path in sorted(folder.glob('*.json')):
        data = _read_json(path, None)
        if isinstance(data, dict) and data.get('id'):
            records.append(data)
    records.sort(key=lambda rec: (str(rec.get('created_at') or ''),
                                  str(rec.get('id') or '')))
    return records


def _get_release_record(slug: str, release_id: str) -> dict | None:
    project = _project_path(slug)
    if not release_id or not RELEASE_RE.fullmatch(str(release_id)):
        return None
    data = _read_json(_record_path(project, str(release_id)), None)
    return data if isinstance(data, dict) else None


def _require_release(slug: str, release_id: str, tenant: str) -> dict:
    record = _get_release_record(slug, release_id)
    if record is None:
        raise QFReleaseError(f'release {release_id!r} not found')
    record_tenant = _normalise_tenant(record.get('tenant'))
    if record_tenant != tenant:
        raise QFReleaseError(
            f'release {release_id!r} belongs to tenant '
            f'{record_tenant or "(global)"}, not {tenant or "(global)"}')
    return record


def get_release(slug: str, release_id: str, tenant: str = '') -> dict | None:
    """Return a release record only when it belongs to *tenant*."""
    tenant = _normalise_tenant(tenant)
    record = _get_release_record(slug, release_id)
    if record is None:
        return None
    if _normalise_tenant(record.get('tenant')) != tenant:
        return None
    result = _record_for_return(record)
    result['tenant'] = tenant
    return result


def _pointer_path(project: Path, environment: str, tenant: str) -> Path:
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    return (_releases_dir(project) / 'active' / environment /
            f'{_tenant_token(tenant)}.json')


def active_pointer(slug: str, environment: str, tenant: str = '') -> dict | None:
    project = _project_path(slug)
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    data = _read_json(_pointer_path(project, environment, tenant), None)
    return data if isinstance(data, dict) else None


def _set_active_pointer(project: Path, environment: str, tenant: str,
                        record: dict, *, action: str, actor: str,
                        previous_id: str | None = None) -> dict:
    pointer = {
        'environment': environment,
        'tenant': tenant,
        'release_id': record['id'],
        'content_hash': record.get('content_hash'),
        'updated_at': _now(),
        'updated_by': actor,
        'previous_release_id': previous_id,
        'action': action,
    }
    _atomic_write_json(_pointer_path(project, environment, tenant), pointer)
    return pointer


def active_release(slug: str, environment: str, tenant: str = '',
                   fallback_global: bool = False) -> dict | None:
    project = _project_path(slug)
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    pointer = active_pointer(slug, environment, tenant)
    if pointer is None and fallback_global and tenant:
        pointer = active_pointer(slug, environment, GLOBAL_TENANT)
    if not pointer:
        return None
    record = _get_release_record(slug, pointer.get('release_id'))
    if record is None:
        return None
    expected_tenant = _normalise_tenant(pointer.get('tenant'))
    if _normalise_tenant(record.get('tenant')) != expected_tenant:
        # A pointer must never resolve to another tenant's metadata.
        raise QFReleaseError(
            f'active pointer for tenant {expected_tenant or "(global)"} '
            f'references a release owned by another tenant')
    return record


get_active_release = active_release


def resolve_active_release(slug: str, environment: str, tenant: str = '') -> dict | None:
    return active_release(slug, environment, tenant, fallback_global=True)


def _append_audit(project: Path, event: dict) -> None:
    payload = {'timestamp': _now(), **event}
    with _audit_lock(project):
        path = _releases_dir(project) / 'audit.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(payload, default=str, sort_keys=False) + '\n')
            handle.flush()
            os.fsync(handle.fileno())


def _audit_events(slug: str) -> list[dict]:
    project = _project_path(slug)
    path = _releases_dir(project) / 'audit.jsonl'
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            events.append(data)
    return events


# ---------------------------------------------------------------------------
# Diff engine
# ---------------------------------------------------------------------------

def _kind_for_path(path: str) -> str:
    rel = path.replace('\\', '/')
    name = Path(rel).name
    if rel == 'app.yaml' or rel == 'qf/app.yaml':
        return 'app'
    if name == 'navigation.yaml':
        return 'navigation'
    if rel.startswith('pages/'):
        if name.startswith('_'):
            return 'fragment'
        return 'page'
    if rel.startswith('qf/services/'):
        return 'services'
    if '/db/tables/' in f'/{rel}':
        return 'tables'
    if '/db/relations/' in f'/{rel}':
        return 'relations'
    if '/db/permissions/' in f'/{rel}':
        return 'permissions'
    if '/db/migrations/' in f'/{rel}':
        return 'migrations'
    if rel == 'qf/db/manifest.yaml' or rel.endswith('/manifest.yaml'):
        return 'manifest'
    if rel.endswith(('.yaml', '.yml')):
        return 'yaml'
    return 'file'


def _label_for_kind(kind: str) -> str:
    return {
        'page': 'page', 'fragment': 'fragment', 'services': 'services',
        'tables': 'tables', 'relations': 'relations',
        'permissions': 'permissions', 'migrations': 'migrations',
        'navigation': 'navigation', 'app': 'app', 'manifest': 'manifest',
        'yaml': 'YAML file', 'file': 'file',
    }.get(kind, kind)


def _set_elements(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {str(key) for key in value}
    return set()


def _element_snapshot(path: str, data: Any) -> dict[str, dict[str, Any]]:
    """Map category -> {element key: value} for meaningful impact analysis."""
    result: dict[str, dict[str, Any]] = {}

    def put(category: str, key: Any, value: Any) -> None:
        if key in (None, ''):
            return
        result.setdefault(category, {})[str(key)] = value

    if not isinstance(data, dict):
        return result
    kind = _kind_for_path(path)
    if kind == 'page':
        if data.get('key'):
            put('pages', data.get('key'), data)
        for section, category in (('queries', 'queries'),
                                  ('commands', 'commands'),
                                  ('views', 'views'),
                                  ('widgets', 'widgets')):
            for key, value in (data.get(section) or {}).items():
                put(category, key, value)
    elif kind == 'fragment':
        for section, category in (('queries', 'queries'),
                                  ('commands', 'commands'),
                                  ('definitions', 'definitions'),
                                  ('widgets', 'widgets')):
            for key, value in (data.get(section) or {}).items():
                put(category, key, value)
    elif kind == 'services':
        for key, value in (data.get('services') or {}).items():
            put('services', key, value)
    elif kind == 'tables':
        for key, value in (data.get('tables') or {}).items():
            put('tables', key, value)
    elif kind == 'relations':
        for key, value in (data.get('relations') or {}).items():
            put('relations', key, value)
    elif kind == 'permissions':
        for key, value in (data.get('tables') or {}).items():
            put('permissions', key, value)
        for key, value in (data.get('rules') or {}).items():
            put('permissions', f'rules.{key}', value)
        for key, value in (data.get('fields') or {}).items():
            put('permissions', f'fields.{key}', value)
    elif kind == 'migrations':
        key = data.get('id') or path
        put('migrations', key, data)
    elif kind == 'navigation':
        nav = data.get('navigation') if isinstance(
            data.get('navigation'), dict) else data
        groups = (nav or {}).get('groups') or []
        if isinstance(groups, list):
            for group in groups:
                if not isinstance(group, dict):
                    continue
                label = group.get('label') or ''
                put('navigation', label, group)
                for item in group.get('items') or []:
                    if isinstance(item, dict):
                        put('navigation',
                            f"{label}/{item.get('label') or item.get('page') or ''}",
                            item)
    elif kind == 'app':
        app = data.get('app') if isinstance(data.get('app'), dict) else data
        if isinstance(app, dict):
            for key, value in app.items():
                put('app', key, value)
    return result


def _display_keys(data: Any) -> str:
    if isinstance(data, dict):
        bits: list[str] = []
        key = data.get('key')
        if key:
            bits.append(str(key))
        name = data.get('name')
        if name and str(name) != str(key):
            bits.append(str(name))
        for section in ('tables', 'services', 'queries', 'commands', 'views',
                        'relations', 'definitions', 'widgets'):
            value = data.get(section)
            if isinstance(value, dict) and value:
                keys = list(value)[:8]
                more = '…' if len(value) > len(keys) else ''
                bits.append(f"{section}: {', '.join(map(str, keys))}{more}")
        if bits:
            return ' (' + '; '.join(bits) + ')'
    elif data is not None:
        text = str(data)
        if len(text) > 80:
            text = text[:77] + '...'
        return f' ({text})'
    return ''


def _scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list, tuple, set))


def _collect_field_changes(old: Any, new: Any, prefix: str = '') -> list[str]:
    changes: list[str] = []
    if type(old) is not type(new):
        changes.append(prefix or '<root>')
        return changes
    if isinstance(old, dict):
        for key in sorted(set(old) | set(new), key=str):
            path = f'{prefix}.{key}' if prefix else str(key)
            if key not in old:
                changes.append(f'{path} (added)')
            elif key not in new:
                changes.append(f'{path} (removed)')
            elif old[key] != new[key]:
                if isinstance(old[key], (dict, list)) and \
                        isinstance(new[key], (dict, list)):
                    nested = _collect_field_changes(old[key], new[key], path)
                    changes.extend(nested or [path])
                else:
                    changes.append(path)
    elif isinstance(old, list):
        if old != new:
            changes.append(prefix or '<root>')
    elif old != new:
        changes.append(prefix or '<root>')
    return changes


def _summarize_yaml_changes(old_data: Any, new_data: Any,
                            path: str | None = None) -> list[str]:
    """Summarise a YAML file change, including added and removed files.

    ``old_data``/``new_data`` may be ``None`` (file added/removed) or any YAML
    value.  The previous implementation required both to be mappings, which
    misclassified newly added page/table files; this handles both correctly.
    """
    if old_data is None and new_data is None:
        return []
    kind = _kind_for_path(path or '')
    label = _label_for_kind(kind)
    where = f' {path}' if path else ''
    if old_data is None:
        summary = _display_keys(new_data)
        return [f'Added {label}{where}{summary}']
    if new_data is None:
        summary = _display_keys(old_data)
        return [f'Removed {label}{where}{summary}']
    if old_data == new_data:
        return []
    if _scalar(old_data) or _scalar(new_data):
        return [f'Modified {label}{where}: {old_data!r} -> {new_data!r}']
    if not isinstance(old_data, dict) or not isinstance(new_data, dict):
        return [f'Modified {label}{where}']
    field_changes = _collect_field_changes(old_data, new_data)
    summary = ', '.join(field_changes[:12])
    if len(field_changes) > 12:
        summary += f' (+{len(field_changes) - 12} more)'
    return [f'Modified {label}{where}: {summary or "content changed"}']


def _diff_impact(old_elements: dict[str, dict[str, Any]],
                 new_elements: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    impact: dict[str, list[str]] = {}
    for category in sorted(set(old_elements) | set(new_elements)):
        old_map = old_elements.get(category) or {}
        new_map = new_elements.get(category) or {}
        changed = sorted(
            key for key in set(old_map) | set(new_map)
            if old_map.get(key) != new_map.get(key)
        )
        if changed:
            impact[category] = changed
    return impact


def diff_file_maps(old_files: dict[str, bytes],
                   new_files: dict[str, bytes], *,
                   old_label: str = 'previous',
                   new_label: str = 'current') -> dict:
    """Structured diff between two metadata file maps."""
    paths = sorted(set(old_files) | set(new_files))
    added: list[str] = []
    removed: list[str] = []
    modified: list[str] = []
    unchanged: list[str] = []
    changes: list[str] = []
    file_changes: dict[str, dict] = {}
    impact: dict[str, set[str]] = {}

    for path in paths:
        in_old = path in old_files
        in_new = path in new_files
        kind = _kind_for_path(path)
        old_bytes = old_files.get(path)
        new_bytes = new_files.get(path)
        if in_old and in_new and old_bytes == new_bytes:
            unchanged.append(path)
            continue
        old_data = None
        new_data = None
        if in_old:
            old_data = _load_yaml_bytes(path, old_bytes)
        if in_new:
            new_data = _load_yaml_bytes(path, new_bytes)
        if not in_old:
            status = 'added'
            added.append(path)
            messages = _summarize_yaml_changes(None, new_data, path)
            old_elements: dict = {}
            new_elements = _element_snapshot(path, new_data)
        elif not in_new:
            status = 'removed'
            removed.append(path)
            messages = _summarize_yaml_changes(old_data, None, path)
            old_elements = _element_snapshot(path, old_data)
            new_elements = {}
        else:
            status = 'modified'
            modified.append(path)
            if old_data is None and new_data is None:
                messages = [f'Modified {_label_for_kind(kind)} {path}: binary content changed']
            else:
                messages = _summarize_yaml_changes(old_data, new_data, path)
            old_elements = _element_snapshot(path, old_data)
            new_elements = _element_snapshot(path, new_data)
        changes.extend(messages)
        file_impact = _diff_impact(old_elements, new_elements)
        for category, keys in file_impact.items():
            impact.setdefault(category, set()).update(keys)
        file_changes[path] = {
            'status': status,
            'kind': kind,
            'changes': messages,
            'impact': file_impact,
            'old_hash': hashlib.sha256(old_bytes).hexdigest() if old_bytes is not None else None,
            'new_hash': hashlib.sha256(new_bytes).hexdigest() if new_bytes is not None else None,
        }

    return {
        'status': {
            'added': added,
            'removed': removed,
            'modified': modified,
            'unchanged': unchanged,
        },
        'added': added,
        'removed': removed,
        'modified': modified,
        'unchanged': unchanged,
        'changes': changes,
        'file_changes': file_changes,
        'impact': {key: sorted(values) for key, values in sorted(impact.items())},
        'old_label': old_label,
        'new_label': new_label,
        'old_hash': _hash_file_map(old_files),
        'new_hash': _hash_file_map(new_files),
    }


def _load_yaml_bytes(path: str, content: bytes | None) -> Any:
    if content is None:
        return None
    if not path.endswith(('.yaml', '.yml')):
        return content.decode('utf-8', errors='replace')
    try:
        return yaml.load(content.decode('utf-8'), Loader=_YAML_LOADER)
    except (UnicodeDecodeError, yaml.YAMLError):
        return content.decode('utf-8', errors='replace')


def diff_snapshots(slug: str, old_files_or_id: Any,
                   new_files_or_id: Any, *,
                   tenant: str = '') -> dict:
    """Diff two release ids or two file maps."""
    project = _project_path(slug)
    tenant = _normalise_tenant(tenant)

    def resolve(value: Any) -> dict[str, bytes]:
        if isinstance(value, dict):
            return value
        if value is None:
            return {}
        rid = str(value)
        if tenant:
            _require_release(slug, rid, tenant)
        else:
            record = _get_release_record(slug, rid)
            if record is None:
                raise QFReleaseError(f'release {rid!r} not found')
            if _normalise_tenant(record.get('tenant')):
                raise QFReleaseError(
                    f'release {rid!r} belongs to another tenant')
        snapshot = _snapshot_path(project, rid)
        if not snapshot.is_dir():
            raise QFReleaseError(f'snapshot for release {rid!r} not found')
        return _file_map(snapshot, include_all=True)

    old_files = resolve(old_files_or_id)
    new_files = resolve(new_files_or_id)
    return diff_file_maps(old_files, new_files)


def diff_draft(slug: str, environment: str = 'staging', tenant: str = '',
               base_release_id: str | None = None) -> dict:
    project = _project_path(slug)
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    base_record = None
    if base_release_id:
        base_record = _require_release(slug, base_release_id, tenant)
    else:
        base_record = active_release(slug, environment, tenant) or None
        if base_record is None:
            records = [rec for rec in _all_release_records(slug)
                       if rec.get('environment') == environment
                       and _normalise_tenant(rec.get('tenant')) == tenant]
            base_record = records[-1] if records else None
    if base_record is not None:
        snapshot = _snapshot_path(project, base_record['id'])
        old_files = _file_map(snapshot, include_all=True)
        old_label = base_record['id']
    else:
        old_files = {}
        old_label = 'empty'
    new_files = _file_map(project)
    result = diff_file_maps(old_files, new_files,
                            old_label=old_label, new_label='draft')
    result.update({
        'environment': environment,
        'tenant': tenant,
        'base_release_id': base_record['id'] if base_record else None,
        'draft_hash': _hash_file_map(new_files),
    })
    return result


def diff_release(slug: str, release_id: str | None = None,
                 environment: str | None = None, tenant: str = '',
                 base_release_id: str | None = None, **kwargs) -> dict:
    if release_id is None:
        release_id = kwargs.pop('release', None) or kwargs.pop('id', None)
    if base_release_id is None:
        base_release_id = kwargs.pop('base', None) or kwargs.pop(
            'compare_to', None) or kwargs.pop('previous', None)
    tenant = _normalise_tenant(tenant)
    if release_id is None:
        return diff_draft(slug, environment or 'staging', tenant,
                          base_release_id)
    record = _require_release(slug, release_id, tenant)
    if base_release_id:
        base = _require_release(slug, base_release_id, tenant)
        old_files = _file_map(_snapshot_path(_project_path(slug), base['id']),
                              include_all=True)
        old_label = base['id']
    else:
        previous_id = record.get('previous_release')
        if previous_id and _get_release_record(slug, previous_id) is not None:
            base = _require_release(slug, previous_id, tenant)
            old_files = _file_map(_snapshot_path(_project_path(slug), base['id']),
                                  include_all=True)
            old_label = base['id']
        elif record.get('diff'):
            # Older release without previous snapshot: stored diff summary.
            old_files = {}
            old_label = 'empty'
        else:
            old_files = {}
            old_label = 'empty'
    new_files = _file_map(_snapshot_path(_project_path(slug), record['id']),
                          include_all=True)
    result = diff_file_maps(old_files, new_files,
                            old_label=old_label, new_label=record['id'])
    result.update({
        'environment': record.get('environment'),
        'tenant': _normalise_tenant(record.get('tenant')),
        'release_id': record['id'],
        'base_release_id': old_label if old_label != 'empty' else None,
    })
    return result


def diff(slug: str, *args, **kwargs) -> dict:
    """Flexible diff entry point used by the builder and CLI."""
    release_id = kwargs.pop('release_id', None) or kwargs.pop('release', None)
    environment = kwargs.pop('environment', None) or kwargs.pop('env', None)
    tenant = kwargs.pop('tenant', '')
    base_release_id = kwargs.pop('base_release_id', None) or kwargs.pop(
        'base', None)
    if args:
        if release_id is None and isinstance(args[0], str) and \
                (_get_release_record(slug, args[0]) is not None):
            release_id = args[0]
            if len(args) > 1 and environment is None:
                environment = args[1]
        elif environment is None:
            environment = args[0]
        if len(args) > 1 and base_release_id is None:
            base_release_id = args[1]
    return diff_release(slug, release_id, environment, tenant, base_release_id,
                        **kwargs)


# Alias used by some callers/docs.
release_diff = diff_release


# ---------------------------------------------------------------------------
# Validation / migration gates
# ---------------------------------------------------------------------------

def _pending_coverage(slug: str, pending_ids: Iterable[str]) -> dict:
    """What schema drift do the pending migrations cover?"""
    from hms.services import qf_migrations
    pending_ids = list(pending_ids)
    coverage = {
        'tables': set(),
        'columns': set(),
        'indexes': set(),
        'rebuilt': set(),
        'complete': set(),  # tables where all columns/indexes are covered
    }
    if not pending_ids:
        return coverage
    try:
        migrations = qf_migrations.load_migrations(
            _project_path(slug) / 'qf' / 'db' / 'migrations')
    except Exception:
        return coverage
    by_id = {migration.id: migration for migration in migrations}
    for migration_id in pending_ids:
        migration = by_id.get(migration_id)
        if migration is None:
            continue
        for op in migration.operations:
            op_type = op.get('type')
            table = op.get('table')
            if op_type == 'create_table':
                coverage['tables'].add(table)
                coverage['complete'].add(table)
            elif op_type == 'rebuild_table':
                coverage['rebuilt'].add(table)
                coverage['tables'].add(table)
                coverage['complete'].add(table)
            elif op_type == 'add_column':
                raw = op.get('column')
                name = raw.get('name') if isinstance(raw, dict) else raw
                if name:
                    coverage['columns'].add((table, str(name)))
            elif op_type == 'create_index':
                index = op.get('index') or {}
                if index.get('name'):
                    coverage['indexes'].add((table, str(index['name'])))
    return coverage


def _collect_drift(diff: dict | None) -> dict[str, list]:
    diff = diff or {}
    return {
        'missing_tables': list(diff.get('missing_tables') or []),
        'missing_columns': {str(k): list(v) for k, v in
                            (diff.get('missing_columns') or {}).items()},
        'missing_indexes': list(diff.get('missing_indexes') or []),
        'missing_unique_constraints': list(
            diff.get('missing_unique_constraints') or []),
        'type_mismatches': dict(diff.get('type_mismatches') or {}),
        'nullability_mismatches': dict(diff.get('nullability_mismatches') or {}),
    }


def _has_drift(drift: dict) -> bool:
    return bool(drift['missing_tables'] or drift['missing_columns']
                or drift['missing_indexes']
                or drift['missing_unique_constraints']
                or drift['type_mismatches']
                or drift['nullability_mismatches'])


def _uncovered_drift(slug: str, drift: dict, pending: Iterable[str]) -> dict:
    coverage = _pending_coverage(slug, pending)
    uncovered = {
        'missing_tables': [],
        'missing_columns': {},
        'missing_indexes': [],
        'missing_unique_constraints': [],
        'type_mismatches': {},
        'nullability_mismatches': {},
    }
    for table in drift['missing_tables']:
        if table not in coverage['complete'] and table not in coverage['tables']:
            uncovered['missing_tables'].append(table)
    for table, columns in drift['missing_columns'].items():
        missing = []
        for column in columns:
            if table in coverage['complete']:
                continue
            if (table, column) not in coverage['columns']:
                missing.append(column)
        if missing:
            uncovered['missing_columns'][table] = missing
    for index in drift['missing_indexes']:
        table = index.get('table') if isinstance(index, dict) else None
        name = index.get('name') if isinstance(index, dict) else None
        if table in coverage['complete']:
            continue
        if (table, str(name)) not in coverage['indexes']:
            uncovered['missing_indexes'].append(index)
    for unique in drift['missing_unique_constraints']:
        table = unique.get('table') if isinstance(unique, dict) else None
        if table not in coverage['complete']:
            uncovered['missing_unique_constraints'].append(unique)
    for table, columns in drift['type_mismatches'].items():
        if table not in coverage['rebuilt']:
            uncovered['type_mismatches'][table] = columns
    for table, columns in drift['nullability_mismatches'].items():
        if table not in coverage['rebuilt']:
            uncovered['nullability_mismatches'][table] = columns
    return uncovered


def _migration_state(slug: str) -> dict:
    """Inspect migration status and schema drift for publish gating."""
    from hms.services import qf_builder
    state: dict[str, Any] = {
        'ok': True,
        'available': True,
        'missing_files': False,
        'blocked': False,
        'blockers': [],
        'errors': [],
        'warnings': [],
        'status': None,
        'pending': [],
        'failed': [],
        'applied': [],
        'schema_diff': None,
        'schema_drift': False,
        'uncovered_drift': None,
    }
    project = _project_path(slug)
    migrations_dir = project / 'qf' / 'db' / 'migrations'
    try:
        status = qf_builder.migration_status(slug)
        state['status'] = status
        state['pending'] = list(status.get('pending') or [])
        state['failed'] = list(status.get('failed') or [])
        state['applied'] = list(status.get('applied') or [])
    except Exception as exc:
        message = str(exc)
        state['available'] = False
        state['missing_files'] = bool(
            not migrations_dir.is_dir()
            or 'not found' in message.lower()
            or 'no migration specs' in message.lower()
            or 'migration directory not found' in message.lower())
        error = f'migration status unavailable: {message}'
        state['errors'].append(error)
        state['blockers'].append(error)
        state['blocked'] = True
        state['ok'] = False
    if state['failed']:
        failed = ', '.join(map(str, state['failed']))
        error = f'failed migrations must be fixed before publish: {failed}'
        state['errors'].append(error)
        state['blockers'].append(error)
        state['blocked'] = True
        state['ok'] = False

    try:
        diff = qf_builder.schema_diff(slug)
        state['schema_diff'] = diff
    except Exception as exc:
        error = f'schema diff unavailable: {exc}'
        state['errors'].append(error)
        state['blockers'].append(error)
        state['blocked'] = True
        state['ok'] = False
        return state

    drift = _collect_drift(diff)
    state['schema_drift'] = _has_drift(drift)
    if state['schema_drift']:
        uncovered = _uncovered_drift(slug, drift, state['pending'])
        state['uncovered_drift'] = uncovered
        if _has_drift(uncovered):
            details = []
            if uncovered['missing_tables']:
                details.append('missing tables: ' +
                               ', '.join(uncovered['missing_tables']))
            if uncovered['missing_columns']:
                details.append('missing columns: ' + ', '.join(
                    f'{table}.{column}'
                    for table, columns in uncovered['missing_columns'].items()
                    for column in columns))
            if uncovered['missing_indexes']:
                details.append('missing indexes: ' + ', '.join(
                    str(item.get('name', item)) if isinstance(item, dict)
                    else str(item) for item in uncovered['missing_indexes']))
            if uncovered['missing_unique_constraints']:
                details.append('missing unique constraints: ' + ', '.join(
                    str(item.get('table', item)) if isinstance(item, dict)
                    else str(item)
                    for item in uncovered['missing_unique_constraints']))
            if uncovered['type_mismatches']:
                details.append('type mismatches: ' +
                               ', '.join(sorted(uncovered['type_mismatches'])))
            if uncovered['nullability_mismatches']:
                details.append('nullability mismatches: ' + ', '.join(
                    sorted(uncovered['nullability_mismatches'])))
            error = ('schema changes are not covered by an applied or pending '
                     'migration: ' + '; '.join(details))
            state['errors'].append(error)
            state['blockers'].append(error)
            state['blocked'] = True
            state['ok'] = False
    return state


# ---------------------------------------------------------------------------
# Publish plan / publish
# ---------------------------------------------------------------------------

def _plan_blockers_text(plan: dict) -> str:
    parts = []
    for blocker in plan.get('blockers') or []:
        parts.append(str(blocker))
    return '; '.join(parts) or 'publish is blocked'


def build_publish_plan(slug: str, environment: str = 'staging',
                       tenant: str = '', **kwargs) -> dict:
    """Build a validation/migration/diff preview for publishing the draft."""
    from hms.services import qf_builder
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(kwargs.pop('tenant', tenant))
    env_config = get_environment(slug, environment)
    blockers: list[str] = []
    warnings: list[str] = []

    try:
        validation = qf_builder.validate_project(slug)
    except Exception as exc:
        validation = {'ok': False, 'errors': [f'validation unavailable: {exc}'],
                      'warnings': [], 'counts': {}}
    if not validation.get('ok'):
        errors = validation.get('errors') or ['validation failed']
        blockers.extend(f'validation: {error}' for error in errors)
        if not errors:
            blockers.append('validation failed')
    warnings.extend(f'validation: {item}'
                    for item in (validation.get('warnings') or []))

    migration = _migration_state(slug)
    blockers.extend(migration.get('blockers') or [])
    warnings.extend(migration.get('warnings') or [])

    approval_reasons: list[str] = []
    pending = list(migration.get('pending') or [])
    if pending:
        approval_reasons.append(
            'Pending migrations require explicit approval before publish: '
            + ', '.join(map(str, pending)))
    if env_config.get('requires_migration_approval'):
        approval_reasons.append(
            f"Environment {environment!r} requires migration approval")

    try:
        diff_preview = diff_draft(slug, environment, tenant)
    except Exception as exc:
        diff_preview = {'changes': [], 'impact': {}, 'error': str(exc),
                        'added': [], 'removed': [], 'modified': [],
                        'status': {}, 'file_changes': {}}
        warnings.append(f'diff unavailable: {exc}')

    deduped_blockers = list(dict.fromkeys(blockers))
    ok = not deduped_blockers
    plan = {
        'ok': ok,
        'can_publish': ok,
        'environment': environment,
        'tenant': tenant,
        'environment_config': env_config,
        'blockers': deduped_blockers,
        'errors': list(deduped_blockers),
        'warnings': list(dict.fromkeys(warnings)),
        'requires_approval': bool(approval_reasons),
        'approval_required': bool(approval_reasons),
        'approval_reasons': approval_reasons,
        'validation': validation,
        'validation_ok': bool(validation.get('ok')),
        'migration': migration,
        'pending_migrations': pending,
        'failed_migrations': list(migration.get('failed') or []),
        'migration_blocked': bool(migration.get('blocked')),
        'schema_diff': migration.get('schema_diff'),
        'diff': diff_preview,
        'changes': diff_preview.get('changes') or [],
        'impact': diff_preview.get('impact') or {},
        'content_hash': compute_content_hash(slug),
        'previous_release': diff_preview.get('base_release_id'),
    }
    return plan


def _approved_flag(approve_migrations: bool, kwargs: dict) -> bool:
    if approve_migrations:
        return True
    for key in ('approved', 'approve', 'approve_migration',
                'migration_approval', 'approved_migrations'):
        value = kwargs.pop(key, None)
        if isinstance(value, bool) and value:
            return True
        if isinstance(value, str) and value.lower() in ('1', 'true', 'yes', 'on'):
            return True
    return False


def _record_for_return(record: dict) -> dict:
    result = copy.deepcopy(record)
    result['release_id'] = result['id']
    return result


def publish(slug: str, environment: str = 'staging', tenant: str = '', *,
            tenants: list[str] | None = None,
            approve_migrations: bool = False,
            notes: str = '', release_notes: str | None = None,
            actor: Any = None, author: Any = None, **kwargs) -> Any:
    """Validate the draft and atomically publish an immutable release."""
    from hms.services import qf_builder
    environment = _normalise_environment(environment)
    approved = _approved_flag(approve_migrations, kwargs)
    notes = str(release_notes if release_notes is not None else notes or '')
    actor_name = _actor_name(author if author is not None else actor)

    if tenants is None:
        if isinstance(tenant, (list, tuple, set)):
            tenants = list(tenant)
            tenant = ''
        else:
            tenants = [tenant]
    target_tenants = []
    for item in tenants or ['']:
        normalised = _normalise_tenant(item)
        if normalised not in target_tenants:
            target_tenants.append(normalised)
    if not target_tenants:
        target_tenants = [GLOBAL_TENANT]

    project = _project_path(slug)
    outputs = []
    with publish_lock(slug, environment):
        # Re-read the validation/config snapshot under the lock.
        env_config = get_environment(slug, environment)
        # Validate once for all tenants; tenant-specific plans only differ in
        # previous release/diff.
        base_plan = build_publish_plan(slug, environment, target_tenants[0])
        validation = base_plan['validation']
        migration = _migration_state(slug)
        blockers = list(base_plan['blockers'])
        if not base_plan['validation_ok'] and blockers:
            # blockers already contains validation errors
            pass
        if blockers:
            raise QFReleaseError(
                f'Publish blocked for {environment}: ' +
                '; '.join(map(str, blockers)))
        pending = list(migration.get('pending') or [])
        requires = bool(pending) or bool(
            env_config.get('requires_migration_approval'))
        if requires and not approved:
            reasons = []
            if pending:
                reasons.append(
                    'Pending migrations require explicit approval before '
                    'publish: ' + ', '.join(map(str, pending)))
            if env_config.get('requires_migration_approval'):
                reasons.append(
                    f"Environment {environment!r} requires migration approval")
            raise QFReleaseError(
                f'Publish requires migration approval for {environment}: ' +
                '; '.join(reasons))

        # Capture the draft files once while holding the lock.
        files = _file_map(project)
        content_hash = _hash_file_map(files)
        now = _now()
        for target_tenant in target_tenants:
            plan = build_publish_plan(slug, environment, target_tenant)
            if not plan['ok'] or plan.get('blockers'):
                raise QFReleaseError(
                    f'Publish blocked for {environment}: ' +
                    '; '.join(map(str, plan.get('blockers') or [])))
            if (plan.get('requires_approval') and not approved):
                raise QFReleaseError(
                    f'Publish requires migration approval for {environment}: ' +
                    '; '.join(plan.get('approval_reasons') or []))
            previous = (active_release(slug, environment, target_tenant)
                        or None)
            release_id = _new_release_id(files)
            snapshot = _write_snapshot(project, release_id, files)
            diff_result = diff_file_maps(
                _file_map(_snapshot_path(project, previous['id']),
                          include_all=True) if previous else {},
                files,
                old_label=previous['id'] if previous else 'empty',
                new_label=release_id)
            record = {
                'id': release_id,
                'release_id': release_id,
                'environment': environment,
                'tenant': target_tenant,
                'content_hash': content_hash,
                'hash': content_hash,
                'hash_algorithm': 'sha256',
                'created_at': now,
                'timestamp': now,
                'author': actor_name,
                'notes': notes,
                'release_notes': notes,
                'validation': {
                    'ok': bool(validation.get('ok')),
                    'errors': list(validation.get('errors') or []),
                    'warnings': list(validation.get('warnings') or []),
                    'counts': validation.get('counts') or {},
                },
                'migration': {
                    'pending': list(migration.get('pending') or []),
                    'failed': list(migration.get('failed') or []),
                    'applied': list(migration.get('applied') or []),
                    'approved': bool(approved),
                    'requires_approval': bool(requires),
                    'approval_reasons': list(plan.get('approval_reasons') or []),
                },
                'diff': {
                    'changes': diff_result.get('changes') or [],
                    'impact': diff_result.get('impact') or {},
                    'status': diff_result.get('status') or {},
                    'added': diff_result.get('added') or [],
                    'removed': diff_result.get('removed') or [],
                    'modified': diff_result.get('modified') or [],
                    'old_hash': diff_result.get('old_hash'),
                    'new_hash': diff_result.get('new_hash'),
                },
                'previous_release': previous['id'] if previous else None,
                'snapshot': f'releases/snapshots/{release_id}',
                'source_release': None,
                'source_environment': None,
                'promoted_from': None,
            }
            try:
                _atomic_write_json(_record_path(project, release_id), record)
                pointer = _set_active_pointer(
                    project, environment, target_tenant, record,
                    action='publish', actor=actor_name,
                    previous_id=previous['id'] if previous else None)
                _append_audit(project, {
                    'action': 'publish',
                    'environment': environment,
                    'tenant': target_tenant,
                    'release_id': release_id,
                    'content_hash': content_hash,
                    'previous_release_id': previous['id'] if previous else None,
                    'author': actor_name,
                    'actor': actor_name,
                    'notes': notes,
                    'approved_migrations': bool(approved),
                    'pending_migrations': list(migration.get('pending') or []),
                    'changes': diff_result.get('changes') or [],
                })
            except Exception:
                # Keep the previous pointer intact; clean half-written objects.
                with contextlib.suppress(OSError):
                    _record_path(project, release_id).unlink()
                with contextlib.suppress(OSError):
                    if snapshot.exists():
                        shutil.rmtree(snapshot, ignore_errors=True)
                raise
            record['pointer'] = pointer
            outputs.append(_record_for_return(record))

    if len(outputs) == 1:
        return outputs[0]
    return outputs


# ---------------------------------------------------------------------------
# Rollback / promote
# ---------------------------------------------------------------------------

def _previous_release(slug: str, environment: str, tenant: str,
                      exclude_id: str | None = None) -> dict | None:
    records = [rec for rec in _all_release_records(slug)
               if rec.get('environment') == environment
               and _normalise_tenant(rec.get('tenant')) == tenant
               and rec.get('id') != exclude_id]
    return records[-1] if records else None


def rollback(slug: str, environment: str | None = None, tenant: str = '',
             release_id: str | None = None, *,
             target_environment: str | None = None,
             actor: Any = None, author: Any = None,
             notes: str = '', **kwargs) -> dict:
    """Atomically point an environment/tenant back at an earlier release."""
    from hms.services import qf_releases as _self  # pragma: no cover
    target = target_environment or environment or kwargs.pop('env', None)
    # Support rollback(slug, release_id, environment='prod', tenant=...)
    if release_id is None and environment and _get_release_record(
            slug, str(environment)) is not None:
        release_id = environment
        target = target_environment or kwargs.pop('environment', None)
    tenant = _normalise_tenant(tenant)
    actor_name = _actor_name(author if author is not None else actor)

    if release_id is None:
        if not target:
            raise QFReleaseError('rollback requires an environment or release id')
        target_env = _normalise_environment(target)
        current = active_release(slug, target_env, tenant)
        record = _previous_release(slug, target_env, tenant,
                                   exclude_id=current['id'] if current else None)
        if record is None:
            raise QFReleaseError(
                f'no earlier release to roll back to for {target_env}'
                f'{"/" + tenant if tenant else ""}')
        release_id = record['id']
    else:
        release_id = str(release_id)
        record = _require_release(slug, release_id, tenant)
        target_env = _normalise_environment(
            target or record.get('environment') or 'prod')
        if record.get('environment') != target_env:
            raise QFReleaseError(
                f'release {release_id!r} belongs to environment '
                f'{record.get("environment")!r}, not {target_env!r}')

    project = _project_path(slug)
    with publish_lock(slug, target_env):
        # Re-check ownership and existence under the lock.
        record = _require_release(slug, release_id, tenant)
        if record.get('environment') != target_env:
            raise QFReleaseError(
                f'release {release_id!r} belongs to environment '
                f'{record.get("environment")!r}, not {target_env!r}')
        snapshot = _snapshot_path(project, release_id)
        if not snapshot.is_dir():
            raise QFReleaseError(
                f'snapshot for release {release_id!r} is missing')
        current_pointer = active_pointer(slug, target_env, tenant) or {}
        previous_id = current_pointer.get('release_id')
        pointer = _set_active_pointer(
            project, target_env, tenant, record, action='rollback',
            actor=actor_name, previous_id=previous_id)
        _append_audit(project, {
            'action': 'rollback',
            'environment': target_env,
            'tenant': tenant,
            'release_id': release_id,
            'content_hash': record.get('content_hash'),
            'previous_release_id': previous_id,
            'from_release_id': previous_id,
            'to_release_id': release_id,
            'author': actor_name,
            'actor': actor_name,
            'notes': notes,
        })
    result = _record_for_return(record)
    result['rolled_back_from'] = previous_id
    result['pointer'] = pointer
    return result


# ---------------------------------------------------------------------------
# Listing / history
# ---------------------------------------------------------------------------

def list_releases(slug: str, environment: str | None = None,
                  tenant: str = '', *, all_tenants: bool = False,
                  limit: int | None = None) -> list[dict]:
    """List releases owned by *tenant* (strict tenant isolation)."""
    tenant = _normalise_tenant(tenant)
    env = _normalise_environment(environment) if environment else None
    active_ids: dict[str, str] = {}
    if env:
        pointer_tenant = active_pointer(slug, env, tenant) or {}
        active_ids[tenant] = pointer_tenant.get('release_id')
    records = []
    for record in _all_release_records(slug):
        rec_tenant = _normalise_tenant(record.get('tenant'))
        if not all_tenants and rec_tenant != tenant:
            continue
        if env and record.get('environment') != env:
            continue
        item = copy.deepcopy(record)
        item['release_id'] = item['id']
        item['tenant'] = rec_tenant
        item['active'] = bool(
            env and active_ids.get(rec_tenant) == item['id'])
        records.append(item)
    if limit is not None:
        records = records[-max(0, int(limit)):]
    return records


def release_history(slug: str, environment: str | None = None,
                    tenant: str = '', *, all_tenants: bool = False,
                    limit: int | None = None) -> list[dict]:
    """Audit/history events filtered to one tenant and optional environment."""
    tenant = _normalise_tenant(tenant)
    env = _normalise_environment(environment) if environment else None
    events = []
    for event in _audit_events(slug):
        event_tenant = _normalise_tenant(event.get('tenant'))
        if not all_tenants and event_tenant != tenant:
            continue
        if env and event.get('environment') != env:
            continue
        events.append(event)
    if limit is not None:
        events = events[-max(0, int(limit)):]
    return events


def audit_log(slug: str, *, all_tenants: bool = False) -> list[dict]:
    return release_history(slug, all_tenants=all_tenants)


def active_pointer_history(slug: str, environment: str, tenant: str = '') -> list[dict]:
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    return [event for event in release_history(slug, environment, tenant)
            if event.get('action') in ('publish', 'rollback', 'promote')]


# ---------------------------------------------------------------------------
# Verification and snapshot page reads
# ---------------------------------------------------------------------------

def verify_release(slug: str, release_id: str, tenant: str | None = None) -> dict:
    project = _project_path(slug)
    record = _get_release_record(slug, release_id)
    if record is None:
        raise QFReleaseError(f'release {release_id!r} not found')
    if tenant is not None:
        tenant = _normalise_tenant(tenant)
        if _normalise_tenant(record.get('tenant')) != tenant:
            raise QFReleaseError(
                f'release {release_id!r} belongs to another tenant')
    snapshot = _snapshot_path(project, release_id)
    if not snapshot.is_dir():
        return {'ok': False, 'release_id': release_id,
                'expected': record.get('content_hash'),
                'actual': None,
                'errors': ['snapshot directory is missing']}
    actual = _hash_file_map(_file_map(snapshot, include_all=True))
    expected = record.get('content_hash')
    return {
        'ok': actual == expected,
        'release_id': release_id,
        'environment': record.get('environment'),
        'tenant': _normalise_tenant(record.get('tenant')),
        'expected': expected,
        'actual': actual,
        'errors': [] if actual == expected else ['content hash mismatch'],
    }


def release_snapshot_path(slug: str, release_id: str) -> Path:
    return _snapshot_path(_project_path(slug), release_id)


def active_snapshot_path(slug: str, environment: str = 'prod',
                         tenant: str = '') -> Path:
    record = active_release(slug, environment, tenant, fallback_global=True)
    if record is None:
        raise QFReleaseError(
            f'no active release for {environment}'
            f'{"/" + tenant if tenant else ""}')
    return _snapshot_path(_project_path(slug), record['id'])


def _parse_page_request(environment: Any, tenant: Any, filename: Any):
    env = environment
    ten = tenant
    name = filename
    if isinstance(ten, str) and ten.endswith(('.yaml', '.yml')) and name is None:
        name, ten = ten, ''
    if isinstance(env, str) and env.endswith(('.yaml', '.yml')) and name is None:
        name, env = env, None
    if name is None:
        raise QFReleaseError('a page filename is required')
    return env, _normalise_tenant(ten), str(name)


def _snapshot_read_text(project: Path, snapshot: Path, filename: str) -> str:
    rel = str(filename).replace('\\', '/').lstrip('/')
    candidates = [snapshot / rel]
    if not rel.startswith('pages/'):
        candidates.append(snapshot / 'pages' / rel)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            root = snapshot.resolve()
            if root not in resolved.parents and resolved != root:
                continue
        except OSError:
            continue
        if resolved.is_file():
            return resolved.read_text(encoding='utf-8')
    raise QFReleaseError(f'page {filename!r} not found in active snapshot')


def read_active_snapshot_page(slug: str, environment: str = 'prod',
                              tenant: str = '', filename: str | None = None,
                              **kwargs) -> str:
    """Return the exact text of a page from the active release snapshot.

    The resolution falls back to the global active release for a tenant when
    no tenant-specific override exists, but never to the working draft.
    """
    if filename is None:
        filename = kwargs.pop('page', None) or kwargs.pop('path', None)
    env, ten, name = _parse_page_request(environment, tenant, filename)
    env = _normalise_environment(env or 'prod')
    record = active_release(slug, env, ten, fallback_global=True)
    if record is None:
        raise QFReleaseError(
            f'no active release for {env}{"/" + ten if ten else ""}')
    snapshot = _snapshot_path(_project_path(slug), record['id'])
    if not snapshot.is_dir():
        raise QFReleaseError(f'snapshot for release {record["id"]!r} is missing')
    return _snapshot_read_text(_project_path(slug), snapshot, name)


def load_active_snapshot_page(slug: str, environment: str = 'prod',
                              tenant: str = '', filename: str | None = None,
                              **kwargs) -> dict:
    text = read_active_snapshot_page(slug, environment, tenant, filename,
                                     **kwargs)
    data = yaml.load(text, Loader=_YAML_LOADER)
    if not isinstance(data, dict):
        raise QFReleaseError('snapshot page is not a mapping')
    return data


# ---------------------------------------------------------------------------
# Promotion
# ---------------------------------------------------------------------------

def _find_release_by_id(slug: str, release_id: str) -> dict | None:
    return _get_release_record(slug, release_id)


def _resolve_promote_source(slug: str, source: Any, from_env: str | None,
                            release_id: str | None, tenant: str) -> tuple[dict, str]:
    src_env = _normalise_environment(from_env) if from_env else None
    if isinstance(source, dict):
        record = source
        if not record.get('id'):
            raise QFReleaseError('source release is missing an id')
        return record, str(record.get('environment') or src_env or '')
    if release_id:
        record = _get_release_record(slug, str(release_id))
        if record is None:
            raise QFReleaseError(f'release {release_id!r} not found')
        if src_env and record.get('environment') != src_env:
            raise QFReleaseError(
                f'release {release_id!r} is not in environment {src_env!r}')
        return record, str(record.get('environment') or src_env or '')
    if not source:
        if not src_env:
            raise QFReleaseError('promotion requires a source release or environment')
        record = active_release(slug, src_env, tenant)
        if record is None:
            raise QFReleaseError(
                f'no active release in {src_env} for tenant '
                f'{tenant or "(global)"}')
        return record, src_env
    text = str(source).strip()
    if '/' in text:
        first, second = text.split('/', 1)
        # Prefer an actual release-id match first (environment/release-id).
        record = _get_release_record(slug, second)
        if record is not None:
            rec_env = str(record.get('environment') or first)
            if rec_env != first:
                raise QFReleaseError(
                    f'release {second!r} is in {rec_env!r}, not {first!r}')
            return record, rec_env
        # Otherwise treat it as environment/tenant and select that active
        # release; ownership is enforced by the caller.
        env = _normalise_environment(first)
        source_tenant = _normalise_tenant(second)
        record = active_release(slug, env, source_tenant)
        if record is None:
            # A source 'env/tenant' may also name a release id in that env.
            candidates = [rec for rec in _all_release_records(slug)
                          if rec.get('environment') == env
                          and rec.get('id') == second]
            if candidates:
                return candidates[-1], env
            raise QFReleaseError(
                f'no source release found for {text!r} in tenant '
                f'{source_tenant or "(global)"}')
        return record, env
    record = _get_release_record(slug, text)
    if record is not None:
        return record, str(record.get('environment') or src_env or '')
    if ENV_RE.fullmatch(text):
        env = _normalise_environment(text)
        record = active_release(slug, env, tenant)
        if record is None:
            raise QFReleaseError(
                f'no active release in {env} for tenant '
                f'{tenant or "(global)"}')
        return record, env
    raise QFReleaseError(f'source release {source!r} not found')


def promote_release(slug: str, *args, **kwargs) -> dict:
    """Promote a published release (same tenant) to another environment.

    Accepts keyword form ``promote_release(slug, environment='staging',
    tenant='acme', source='prod/<release-id-or-tenant>')`` as well as
    positional ``(release_id, from_environment, to_environment)``.
    """
    environment = (kwargs.pop('environment', None)
                   or kwargs.pop('target_environment', None)
                   or kwargs.pop('to_environment', None)
                   or kwargs.pop('target', None))
    from_env = (kwargs.pop('from_environment', None)
                or kwargs.pop('source_environment', None)
                or kwargs.pop('from', None))
    source = kwargs.pop('source', None)
    release_id = (kwargs.pop('release_id', None)
                  or kwargs.pop('release', None)
                  or kwargs.pop('id', None))
    tenant = kwargs.pop('tenant', '')
    actor = kwargs.pop('actor', None)
    author = kwargs.pop('author', None)
    notes = kwargs.pop('notes', '') or kwargs.pop('release_notes', '') or ''
    approved = _approved_flag(kwargs.pop('approve_migrations', False), kwargs)

    if args:
        if len(args) >= 3:
            first = str(args[0])
            if '/' in first and release_id is None:
                source, from_env, environment = args[0], args[1], args[2]
            elif release_id is None and environment is None:
                release_id, from_env, environment = args[0], args[1], args[2]
            elif from_env is None:
                from_env, environment = args[1], args[2]
        elif len(args) == 2:
            first, second = str(args[0]), str(args[1])
            if release_id is None and from_env is None and environment is None \
                    and source is None:
                if '/' in first:
                    source, environment = first, second
                elif (first.startswith('rel-')
                      or _get_release_record(slug, first) is not None):
                    release_id, environment = first, second
                elif (second.startswith('rel-')
                      or _get_release_record(slug, second) is not None):
                    release_id, from_env = second, first
                else:
                    from_env, environment = first, second
            elif environment is None and source is None:
                environment, source = args[0], args[1]
            elif from_env is None and environment is None:
                from_env, environment = args[0], args[1]
            elif release_id is None and from_env is None:
                release_id, from_env = args[0], args[1]
            else:
                environment, source = args[0], args[1]
        elif len(args) == 1:
            if environment is None and release_id is None and from_env is None:
                value = str(args[0])
                if '/' in value:
                    source = value
                elif value.startswith('rel-'):
                    release_id = value
                else:
                    environment = value
            elif environment is None:
                environment = args[0]
            elif source is None:
                source = args[0]

    tenant = _normalise_tenant(tenant)
    actor_name = _actor_name(author if author is not None else actor)
    record, src_env = _resolve_promote_source(
        slug, source, from_env, release_id, tenant)
    record_tenant = _normalise_tenant(record.get('tenant'))
    if record_tenant != tenant:
        raise QFReleaseError(
            f'Cannot promote release {record.get("id")!r} owned by tenant '
            f'{record_tenant or "(global)"} to tenant '
            f'{tenant or "(global)"}: tenant ownership mismatch')
    if src_env and record.get('environment') != src_env:
        raise QFReleaseError(
            f'Cannot promote release {record.get("id")!r} from '
            f'{record.get("environment")!r}: source environment mismatch')
    if environment is None:
        raise QFReleaseError('promotion requires a target environment')
    target_env = _normalise_environment(environment)
    if target_env == record.get('environment'):
        raise QFReleaseError(
            f'release {record.get("id")!r} is already in {target_env!r}')
    get_environment(slug, target_env)
    project = _project_path(slug)
    source_snapshot = _snapshot_path(project, record['id'])
    if not source_snapshot.is_dir():
        raise QFReleaseError(
            f'snapshot for release {record["id"]!r} is missing')
    verification = verify_release(slug, record['id'])
    if not verification.get('ok'):
        raise QFReleaseError(
            f'source release {record["id"]!r} failed integrity check: '
            + '; '.join(verification.get('errors') or []))

    with publish_lock(slug, target_env):
        files = _file_map(source_snapshot, include_all=True)
        content_hash = _hash_file_map(files)
        previous = active_release(slug, target_env, tenant)
        new_id = _new_release_id(files)
        snapshot = _write_snapshot(project, new_id, files)
        diff_result = diff_file_maps(
            _file_map(_snapshot_path(project, previous['id']),
                      include_all=True) if previous else {},
            files,
            old_label=previous['id'] if previous else 'empty',
            new_label=new_id)
        now = _now()
        new_record = {
            'id': new_id,
            'release_id': new_id,
            'environment': target_env,
            'tenant': tenant,
            'content_hash': content_hash,
            'hash': content_hash,
            'hash_algorithm': 'sha256',
            'created_at': now,
            'timestamp': now,
            'author': actor_name,
            'notes': notes,
            'release_notes': notes,
            'validation': copy.deepcopy(record.get('validation') or {}),
            'migration': copy.deepcopy(record.get('migration') or {}),
            'diff': {
                'changes': diff_result.get('changes') or [],
                'impact': diff_result.get('impact') or {},
                'status': diff_result.get('status') or {},
                'added': diff_result.get('added') or [],
                'removed': diff_result.get('removed') or [],
                'modified': diff_result.get('modified') or [],
                'old_hash': diff_result.get('old_hash'),
                'new_hash': diff_result.get('new_hash'),
            },
            'previous_release': previous['id'] if previous else None,
            'snapshot': f'releases/snapshots/{new_id}',
            'source_release': record['id'],
            'source_environment': record.get('environment'),
            'promoted_from': f'{record.get("environment")}/{record["id"]}',
        }
        try:
            _atomic_write_json(_record_path(project, new_id), new_record)
            pointer = _set_active_pointer(
                project, target_env, tenant, new_record, action='promote',
                actor=actor_name, previous_id=previous['id'] if previous else None)
            _append_audit(project, {
                'action': 'promote',
                'environment': target_env,
                'source_environment': record.get('environment'),
                'tenant': tenant,
                'release_id': new_id,
                'source_release_id': record['id'],
                'content_hash': content_hash,
                'previous_release_id': previous['id'] if previous else None,
                'author': actor_name,
                'actor': actor_name,
                'notes': notes,
                'promoted': True,
            })
        except Exception:
            with contextlib.suppress(OSError):
                _record_path(project, new_id).unlink()
            with contextlib.suppress(OSError):
                if snapshot.exists():
                    shutil.rmtree(snapshot, ignore_errors=True)
            raise
    result = _record_for_return(new_record)
    result['pointer'] = pointer
    return result


# ---------------------------------------------------------------------------
# Runtime activation (serves published snapshots, never draft for non-dev)
# ---------------------------------------------------------------------------

def _infer_project_dir(environ: dict[str, str]) -> Path | None:
    explicit = environ.get('QF_PROJECT_DIR') or environ.get(
        'QF_RELEASES_PROJECT_DIR')
    if explicit:
        return Path(explicit).resolve()
    if environ.get('QF_RUNTIME_SNAPSHOT') and explicit:
        return Path(explicit).resolve()
    # Infer from conventional builder-project env vars.
    pages = environ.get('QF_PAGES_DIR')
    if pages:
        p = Path(pages).expanduser().resolve()
        candidate = p.parent if p.name == 'pages' else p
        if (candidate / 'releases').is_dir() or (candidate / 'qf').is_dir():
            return candidate
    app_dir = environ.get('QF_APP_DIR')
    if app_dir:
        p = Path(app_dir).expanduser().resolve()
        for candidate in (p, p.parent):
            if candidate.name == 'qf':
                candidate = candidate.parent
            if (candidate / 'releases').is_dir() or (candidate / 'qf' / 'db').is_dir():
                return candidate
    db_dir = environ.get('QF_DB_DIR')
    if db_dir:
        p = Path(db_dir).expanduser().resolve()
        if p.name == 'db' and p.parent.name == 'qf':
            return p.parent.parent
        if p.name == 'qf':
            return p.parent
    manifest = environ.get('QF_DB_MANIFEST')
    if manifest:
        p = Path(manifest).expanduser().resolve()
        if p.parent.name == 'db' and p.parent.parent.name == 'qf':
            return p.parent.parent.parent
    return None


def _environment_runtime_layout(project: Path, environment: str,
                                tenant: str = '') -> dict:
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    if environment in ('dev',):
        return {
            'environment': 'dev',
            'tenant': tenant,
            'project_dir': str(project),
            'app_dir': str(project),
            'db_dir': str(project / 'qf' / 'db'),
            'manifest': str(project / 'qf' / 'db' / 'manifest.yaml'),
            'pages_dir': str(project / 'pages'),
            'services_dir': str(project / 'qf' / 'services'),
            'snapshot': None,
            'release_id': None,
            'content_hash': None,
            'draft': True,
        }
    # Strict tenant pointer first, then documented global fallback.
    pointer = active_pointer_project(project, environment, tenant)
    record = None
    if pointer:
        record = _record_from_project(project, pointer.get('release_id'))
    if record is None and tenant:
        pointer = active_pointer_project(project, environment, GLOBAL_TENANT)
        if pointer:
            record = _record_from_project(project, pointer.get('release_id'))
    if record is None:
        raise QFReleaseError(
            f'No published release is active for environment {environment!r}'
            f'{"/" + tenant if tenant else ""}; publish first')
    snapshot = _snapshot_path(project, record['id'])
    if not snapshot.is_dir():
        raise QFReleaseError(
            f'Active release {record["id"]!r} snapshot is missing')
    actual = _hash_file_map(_file_map(snapshot, include_all=True))
    if record.get('content_hash') and actual != record.get('content_hash'):
        raise QFReleaseError(
            f'Active release {record["id"]!r} failed its content hash check')
    return {
        'environment': environment,
        'tenant': tenant,
        'project_dir': str(project),
        'app_dir': str(snapshot),
        'db_dir': str(snapshot / 'qf' / 'db'),
        'manifest': str(snapshot / 'qf' / 'db' / 'manifest.yaml'),
        'pages_dir': str(snapshot / 'pages'),
        'services_dir': str(snapshot / 'qf' / 'services'),
        'snapshot': str(snapshot),
        'release_id': record['id'],
        'content_hash': record.get('content_hash'),
        'draft': False,
    }


def active_pointer_project(project: Path, environment: str,
                           tenant: str) -> dict | None:
    environment = _normalise_environment(environment)
    tenant = _normalise_tenant(tenant)
    data = _read_json(_pointer_path(project, environment, tenant), None)
    return data if isinstance(data, dict) else None


def _record_from_project(project: Path, release_id: Any) -> dict | None:
    if not release_id or not RELEASE_RE.fullmatch(str(release_id)):
        return None
    data = _read_json(_record_path(project, str(release_id)), None)
    return data if isinstance(data, dict) else None


def runtime_layout(project_dir: str | Path, environment: str | None = None,
                   tenant: str | None = None) -> dict:
    """Resolve paths for serving an environment from its active snapshot."""
    project = Path(project_dir).expanduser().resolve()
    environment = environment or os.environ.get('QF_ENVIRONMENT') or 'dev'
    environment = _normalise_environment(environment, default='dev')
    tenant = _normalise_tenant(tenant if tenant is not None
                               else os.environ.get('QF_TENANT', ''))
    return _environment_runtime_layout(project, environment, tenant)


def runtime_env_for(project_dir: str | Path, environment: str | None = None,
                    tenant: str | None = None,
                    base_environ: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment mapping that serves the selected release."""
    env = dict(os.environ if base_environ is None else base_environ)
    layout = runtime_layout(project_dir, environment, tenant)
    env.update({
        'QF_PROJECT_DIR': layout['project_dir'],
        'QF_ENVIRONMENT': layout['environment'],
        'QF_TENANT': layout['tenant'],
        'QF_APP_DIR': layout['app_dir'],
        'QF_DB_DIR': layout['db_dir'],
        'QF_DB_MANIFEST': layout['manifest'],
        'QF_PAGES_DIR': layout['pages_dir'],
        'QF_SERVICES_DIR': layout['services_dir'],
        'QF_RUNTIME_SNAPSHOT': layout['snapshot'] or '',
        'QF_RELEASE_ID': layout['release_id'] or '',
        'QF_RELEASE_CONTENT_HASH': layout['content_hash'] or '',
        'QF_SERVE_DRAFT': '1' if layout.get('draft') else '0',
    })
    return env


def active_runtime_paths(environ: dict[str, str] | None = None) -> dict | None:
    """Return active snapshot paths when a non-dev environment is configured.

    Returns ``None`` for the dev draft workspace or when no project context is
    configured, so existing runtime/test setups that set paths directly are
    untouched.
    """
    env = os.environ if environ is None else environ
    snapshot = env.get('QF_RUNTIME_SNAPSHOT')
    if snapshot:
        return {
            'environment': env.get('QF_ENVIRONMENT', ''),
            'tenant': _normalise_tenant(env.get('QF_TENANT', '')),
            'project_dir': env.get('QF_PROJECT_DIR', ''),
            'app_dir': env.get('QF_APP_DIR', snapshot),
            'db_dir': env.get('QF_DB_DIR', str(Path(snapshot) / 'qf' / 'db')),
            'manifest': env.get('QF_DB_MANIFEST',
                                str(Path(snapshot) / 'qf' / 'db' / 'manifest.yaml')),
            'pages_dir': env.get('QF_PAGES_DIR', str(Path(snapshot) / 'pages')),
            'services_dir': env.get('QF_SERVICES_DIR',
                                    str(Path(snapshot) / 'qf' / 'services')),
            'snapshot': snapshot,
            'release_id': env.get('QF_RELEASE_ID') or None,
            'content_hash': env.get('QF_RELEASE_CONTENT_HASH') or None,
            'draft': False,
        }
    raw_env = env.get('QF_ENVIRONMENT') or env.get('QF_ENV') or ''
    if not raw_env:
        return None
    try:
        environment = _normalise_environment(raw_env, default='dev')
    except QFReleaseError:
        raise
    if environment == 'dev':
        return None
    project = _infer_project_dir(env)
    if project is None:
        raise QFReleaseError(
            f'QF_ENVIRONMENT={raw_env!r} requires QF_PROJECT_DIR pointing to '
            'the builder project; refusing to serve the working draft')
    tenant = env.get('QF_TENANT') or env.get('QF_TENANT_ID') or ''
    return runtime_layout(project, environment, tenant)


def activate_runtime(environ: dict[str, str] | None = None) -> dict | None:
    """Activate the active release snapshot into the process environment.

    Called by ``hms.create_app`` before QF page/schema modules are imported.
    For ``dev`` (or no configured environment) this is a no-op.  For published
    environments the snapshot paths replace the working draft paths.
    """
    target = os.environ if environ is None else environ
    raw_env = target.get('QF_ENVIRONMENT') or target.get('QF_ENV') or ''
    explicit_project = target.get('QF_PROJECT_DIR') or target.get(
        'QF_RELEASES_PROJECT_DIR')
    layout = None
    if raw_env and explicit_project:
        environment = _normalise_environment(raw_env, default='dev')
        tenant = target.get('QF_TENANT') or target.get('QF_TENANT_ID') or ''
        # Always resolve the pointer fresh at startup so a rollback or new
        # publish is honoured when an app is created again in-process.
        layout = runtime_layout(explicit_project, environment, tenant)
    if layout is None:
        layout = active_runtime_paths(target)
    if layout is None:
        return None
    updates = {
        'QF_PROJECT_DIR': layout['project_dir'],
        'QF_ENVIRONMENT': layout['environment'],
        'QF_TENANT': layout['tenant'],
        'QF_APP_DIR': layout['app_dir'],
        'QF_DB_DIR': layout['db_dir'],
        'QF_DB_MANIFEST': layout['manifest'],
        'QF_PAGES_DIR': layout['pages_dir'],
        'QF_SERVICES_DIR': layout['services_dir'],
        'QF_RUNTIME_SNAPSHOT': layout['snapshot'] or '',
        'QF_RELEASE_ID': layout['release_id'] or '',
        'QF_RELEASE_CONTENT_HASH': layout['content_hash'] or '',
        'QF_SERVE_DRAFT': '1' if layout.get('draft') else '0',
    }
    target.update(updates)
    if target is not os.environ:
        # Keep process helpers consistent too.
        os.environ.update(updates)
    return layout


activate_runtime_if_configured = activate_runtime

# Common aliases for callers and CLI/plugin integrations.
publish_release = publish
rollback_release = rollback
promote = promote_release
get_environments = environments
set_environment = save_environment
get_active_snapshot = active_snapshot_path
