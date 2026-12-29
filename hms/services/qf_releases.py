"""QF environment promotion, snapshots, diff and rollback.

This module is the generic release engine for QF app metadata. It stores
immutable published snapshots, per-environment/per-tenant active pointers,
append-only release history, and a structural diff/impact report. Runtime code
resolves active metadata through this module when an environment is selected;
the mutable project workspace remains the draft.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

DEFAULT_ENVIRONMENTS = ('dev', 'staging', 'prod')
DEFAULT_TENANT = '_default'
ENV_RE = re.compile(r'^[a-z][a-z0-9_-]{0,40}$')
TENANT_RE = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,60}$')
SNAPSHOT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$')

# Metadata files/dirs that define a QF app release. Paths are relative to the
# project root.
SNAPSHOT_PATHS = (
    'app.yaml',
    'navigation.yaml',
    'pages',
    'qf/db/manifest.yaml',
    'qf/db/tables',
    'qf/db/relations',
    'qf/db/permissions',
    'qf/db/migrations',
    'qf/services',
    'qf/runtime.yaml',
)


class QFReleaseError(Exception):
    """A release operation is invalid or blocked."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _slug(value: str, label: str, pattern: re.Pattern[str] = ENV_RE) -> str:
    value = (value or '').strip()
    if not pattern.fullmatch(value):
        raise QFReleaseError(f'invalid {label} {value!r}')
    return value


def _project_root(project_root: str | Path) -> Path:
    root = Path(project_root).resolve()
    if not root.is_dir():
        raise QFReleaseError(f'project root does not exist: {root}')
    return root


def _releases_dir(project_root: Path) -> Path:
    return project_root / 'qf' / 'releases'


def _snapshots_dir(project_root: Path) -> Path:
    return _releases_dir(project_root) / 'snapshots'


def _pointers_dir(project_root: Path) -> Path:
    return _releases_dir(project_root) / 'pointers'


def _history_path(project_root: Path, env: str) -> Path:
    return _releases_dir(project_root) / 'history' / f'{env}.jsonl'


def _environments_path(project_root: Path) -> Path:
    return _releases_dir(project_root) / 'environments.yaml'


def _read_yaml(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise QFReleaseError(f'{path}: invalid YAML: {exc}') from exc
    return default if data is None else data


def _write_yaml_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True,
                          default_flow_style=False)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:
        raise QFReleaseError(f'{path}: invalid JSON: {exc}') from exc


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write('\n')
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _append_jsonl(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(data, ensure_ascii=False) + '\n')
        handle.flush()
        os.fsync(handle.fileno())


@contextmanager
def _publish_lock(project_root: Path, env: str, tenant: str, timeout: float = 10.0):
    lock_path = _pointers_dir(project_root) / env / f'{tenant}.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    try:
        deadline = time.time() + timeout
        while True:
            try:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    raise QFReleaseError(f'publish lock timeout for {env}/{tenant}')
                time.sleep(0.05)
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(fd)


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------

def ensure_environments(project_root: str | Path) -> dict:
    root = _project_root(project_root)
    path = _environments_path(root)
    if path.is_file():
        data = _read_yaml(path, {}) or {}
        envs = data.get('environments') or []
        normalized = []
        seen = set()
        for item in envs:
            if isinstance(item, str):
                name = item.strip()
                item = {'name': name}
            elif isinstance(item, dict):
                name = str(item.get('name') or '').strip()
            else:
                continue
            if not name or name in seen or not ENV_RE.fullmatch(name):
                continue
            seen.add(name)
            normalized.append({'name': name,
                               'label': str((item or {}).get('label') or name),
                               'description': str((item or {}).get('description') or '')})
        if normalized:
            return {'environments': normalized}
    data = {'version': 1,
            'environments': [{'name': name, 'label': name.capitalize(),
                              'description': ''} for name in DEFAULT_ENVIRONMENTS]}
    _write_yaml_atomic(path, data)
    return data


def list_environments(project_root: str | Path) -> list[dict]:
    return list((ensure_environments(project_root).get('environments') or []))


def environment_names(project_root: str | Path) -> list[str]:
    return [env['name'] for env in list_environments(project_root)]


# ---------------------------------------------------------------------------
# Snapshot content
# ---------------------------------------------------------------------------

def _iter_source_files(project_root: Path):
    for rel in SNAPSHOT_PATHS:
        source = project_root / rel
        if source.is_file():
            yield rel, source
        elif source.is_dir():
            for path in sorted(source.rglob('*')):
                if path.is_file():
                    yield str(path.relative_to(project_root)).replace(os.sep, '/'), path


def _copy_source_to_snapshot(project_root: Path, snapshot_root: Path) -> list[str]:
    copied: list[str] = []
    for rel, source in _iter_source_files(project_root):
        target = snapshot_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied.append(rel)
    return sorted(copied)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_content_hash(snapshot_root: Path) -> str:
    digest = hashlib.sha256()
    files = []
    for path in snapshot_root.rglob('*'):
        if not path.is_file() or path.name == 'manifest.json':
            continue
        files.append(path)
    for path in sorted(files):
        rel = str(path.relative_to(snapshot_root)).replace(os.sep, '/')
        digest.update(rel.encode('utf-8'))
        digest.update(b'\0')
        digest.update(_file_sha256(path).encode('utf-8'))
        digest.update(b'\0')
    return digest.hexdigest()


def _snapshot_manifest_path(snapshot_root: Path) -> Path:
    return snapshot_root / 'manifest.json'


def _load_manifest(snapshot_root: Path) -> dict:
    data = _read_json(_snapshot_manifest_path(snapshot_root), None)
    if not isinstance(data, dict):
        raise QFReleaseError(f'invalid snapshot manifest: {snapshot_root}')
    return data


def _snapshot_root(project_root: Path, snapshot_id: str) -> Path:
    snapshot_id = _slug(snapshot_id, 'snapshot id', SNAPSHOT_RE)
    root = (_snapshots_dir(project_root) / snapshot_id).resolve()
    if _snapshots_dir(project_root).resolve() not in root.parents:
        raise QFReleaseError('snapshot path escapes releases directory')
    if not root.is_dir():
        raise QFReleaseError(f'snapshot not found: {snapshot_id}')
    return root


def create_snapshot(project_root: str | Path, *, env: str = 'dev',
                    tenant: str = DEFAULT_TENANT, author: str = '',
                    notes: str = '', source: str = 'draft',
                    parent_id: str | None = None) -> dict:
    root = _project_root(project_root)
    ensure_environments(root)
    env = _slug(env, 'environment')
    tenant = _slug(tenant, 'tenant', TENANT_RE)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    digest_seed = f'{env}|{tenant}|{stamp}|{author}|{notes}|{os.getpid()}'
    short = hashlib.sha256(digest_seed.encode('utf-8')).hexdigest()[:8]
    snapshot_id = f'{stamp}-{env}-{short}'
    base = _snapshots_dir(root)
    base.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=snapshot_id + '.tmp-', dir=str(base)))
    final_dir = base / snapshot_id
    try:
        files = _copy_source_to_snapshot(root, tmp_dir)
        manifest = {
            'id': snapshot_id,
            'env': env,
            'tenant': tenant,
            'source': source,
            'parent_id': parent_id,
            'created_at': _utcnow(),
            'author': (author or '').strip() or 'system',
            'notes': (notes or '').strip(),
            'files': files,
        }
        manifest['content_hash'] = snapshot_content_hash(tmp_dir)
        _write_json_atomic(_snapshot_manifest_path(tmp_dir), manifest)
        os.replace(tmp_dir, final_dir)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return manifest


def list_snapshots(project_root: str | Path, *, env: str | None = None,
                   tenant: str | None = None) -> list[dict]:
    root = _project_root(project_root)
    base = _snapshots_dir(root)
    if not base.is_dir():
        return []
    items = []
    for path in sorted(base.iterdir()):
        if not path.is_dir():
            continue
        manifest_path = _snapshot_manifest_path(path)
        if not manifest_path.is_file():
            continue
        try:
            manifest = _load_manifest(path)
        except QFReleaseError:
            continue
        if env and manifest.get('env') != env:
            continue
        if tenant and manifest.get('tenant') != tenant:
            continue
        items.append(manifest)
    items.sort(key=lambda item: (item.get('created_at') or '', item.get('id') or ''), reverse=True)
    return items


def get_snapshot(project_root: str | Path, snapshot_id: str) -> dict:
    root = _project_root(project_root)
    snap = _snapshot_root(root, snapshot_id)
    return _load_manifest(snap)


# ---------------------------------------------------------------------------
# Pointers / active release
# ---------------------------------------------------------------------------

def _pointer_path(project_root: Path, env: str, tenant: str) -> Path:
    env = _slug(env, 'environment')
    tenant = _slug(tenant, 'tenant', TENANT_RE)
    return _pointers_dir(project_root) / env / f'{tenant}.json'


def read_pointer(project_root: str | Path, env: str,
                 tenant: str = DEFAULT_TENANT) -> dict | None:
    root = _project_root(project_root)
    path = _pointer_path(root, env, tenant)
    data = _read_json(path, None)
    if data is None:
        return None
    if not isinstance(data, dict) or not data.get('snapshot_id'):
        raise QFReleaseError(f'invalid release pointer: {path}')
    data.setdefault('env', _slug(env, 'environment'))
    data.setdefault('tenant', _slug(tenant, 'tenant', TENANT_RE))
    return data


def _write_pointer(project_root: Path, env: str, tenant: str, data: dict) -> None:
    _write_json_atomic(_pointer_path(project_root, env, tenant), data)


def resolve_active_snapshot(project_root: str | Path, env: str,
                            tenant: str = DEFAULT_TENANT) -> dict | None:
    root = _project_root(project_root)
    pointer = read_pointer(root, env, tenant)
    if pointer is None and tenant != DEFAULT_TENANT:
        pointer = read_pointer(root, env, DEFAULT_TENANT)
    if pointer is None:
        return None
    snapshot_id = str(pointer.get('snapshot_id') or '')
    if not snapshot_id:
        return None
    snap = _snapshot_root(root, snapshot_id)
    manifest = _load_manifest(snap)
    manifest['pointer'] = pointer
    manifest['snapshot_root'] = str(snap)
    return manifest


def active_metadata_dir(project_root: str | Path, env: str,
                        tenant: str = DEFAULT_TENANT) -> Path | None:
    active = resolve_active_snapshot(project_root, env, tenant)
    if active is None:
        return None
    return Path(active['snapshot_root'])


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def list_history(project_root: str | Path, env: str, limit: int = 50) -> list[dict]:
    root = _project_root(project_root)
    env = _slug(env, 'environment')
    path = _history_path(root, env)
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except Exception:
            continue
        if isinstance(data, dict):
            items.append(data)
    items.reverse()
    return items[: max(1, min(limit, 500))]


def _record_history(project_root: Path, env: str, entry: dict) -> None:
    entry = dict(entry)
    entry.setdefault('at', _utcnow())
    entry.setdefault('env', env)
    _append_jsonl(_history_path(project_root, env), entry)


# ---------------------------------------------------------------------------
# Diff / impact
# ---------------------------------------------------------------------------

def _collect_files(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for rel, source in _iter_source_files(root):
        files[rel] = source
    return files


def _load_structured(path: Path) -> Any:
    text = path.read_text(encoding='utf-8')
    if path.suffix in ('.yaml', '.yml'):
        return yaml.load(text, Loader=_YAML_LOADER)
    if path.suffix == '.json':
        return json.loads(text)
    return text


def _normalize_for_diff(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _normalize_for_diff(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_normalize_for_diff(v) for v in value]
    return value


def _yaml_items(value: Any, key: str) -> dict:
    if not isinstance(value, dict):
        return {}
    items = value.get(key)
    return items if isinstance(items, dict) else {}


def _page_name(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    name = data.get('key') or data.get('name')
    return str(name) if name else None


def _summarize_structured(rel: str, before: Any, after: Any) -> list[dict]:
    changes: list[dict] = []
    # Pages
    if rel.startswith('pages/') and rel.endswith(('.yaml', '.yml')):
        page = _page_name(after) or _page_name(before) or rel
        if isinstance(before, dict) and isinstance(after, dict):
            bt = [str(t.get('key') or t.get('label') or '') for t in (before.get('page') or {}).get('tabs') or [] if isinstance(t, dict)]
            at = [str(t.get('key') or t.get('label') or '') for t in (after.get('page') or {}).get('tabs') or [] if isinstance(t, dict)]
            if bt != at:
                changes.append({'kind': 'page_tabs', 'action': 'changed', 'name': page, 'path': rel})
        for section, kind in (('queries', 'query'), ('commands', 'command'), ('views', 'view'),
                              ('widgets', 'widget'), ('actions', 'action'),
                              ('exports', 'export'), ('field_sets', 'field_set')):
            bmap = _yaml_items(before, section)
            amap = _yaml_items(after, section)
            for name in sorted(set(bmap) | set(amap)):
                if name not in bmap:
                    changes.append({'kind': kind, 'action': 'added', 'name': name, 'path': rel})
                elif name not in amap:
                    changes.append({'kind': kind, 'action': 'removed', 'name': name, 'path': rel})
                elif _normalize_for_diff(bmap.get(name)) != _normalize_for_diff(amap.get(name)):
                    changes.append({'kind': kind, 'action': 'changed', 'name': name, 'path': rel})
        if not changes and _normalize_for_diff(before) != _normalize_for_diff(after):
            changes.append({'kind': 'page', 'action': 'changed', 'name': page, 'path': rel})
        return _dedupe_changes(changes)

    # Tables
    if '/tables/' in rel and rel.endswith(('.yaml', '.yml')):
        bmap = _yaml_items(before, 'tables')
        amap = _yaml_items(after, 'tables')
        for name in sorted(set(bmap) | set(amap)):
            if name not in bmap:
                changes.append({'kind': 'table', 'action': 'added', 'name': name, 'path': rel})
            elif name not in amap:
                changes.append({'kind': 'table', 'action': 'removed', 'name': name, 'path': rel})
            elif _normalize_for_diff(bmap.get(name)) != _normalize_for_diff(amap.get(name)):
                changes.append({'kind': 'table', 'action': 'changed', 'name': name, 'path': rel})
        return changes

    # Relations
    if '/relations/' in rel and rel.endswith(('.yaml', '.yml')):
        bmap = _yaml_items(before, 'relations')
        amap = _yaml_items(after, 'relations')
        for name in sorted(set(bmap) | set(amap)):
            if name not in bmap:
                changes.append({'kind': 'relation', 'action': 'added', 'name': name, 'path': rel})
            elif name not in amap:
                changes.append({'kind': 'relation', 'action': 'removed', 'name': name, 'path': rel})
            elif _normalize_for_diff(bmap.get(name)) != _normalize_for_diff(amap.get(name)):
                changes.append({'kind': 'relation', 'action': 'changed', 'name': name, 'path': rel})
        return changes

    # Permissions
    if '/permissions/' in rel and rel.endswith(('.yaml', '.yml')):
        for section in ('tables', 'rules', 'fields'):
            bmap = _yaml_items(before, section)
            amap = _yaml_items(after, section)
            for name in sorted(set(bmap) | set(amap)):
                if name not in bmap:
                    changes.append({'kind': f'permission_{section.rstrip("s")}', 'action': 'added', 'name': name, 'path': rel})
                elif name not in amap:
                    changes.append({'kind': f'permission_{section.rstrip("s")}', 'action': 'removed', 'name': name, 'path': rel})
                elif _normalize_for_diff(bmap.get(name)) != _normalize_for_diff(amap.get(name)):
                    changes.append({'kind': f'permission_{section.rstrip("s")}', 'action': 'changed', 'name': name, 'path': rel})
        return changes

    # Migrations
    if '/migrations/' in rel and rel.endswith(('.yaml', '.yml')):
        changes.append({'kind': 'migration', 'action': 'changed', 'name': Path(rel).stem, 'path': rel})
        return changes

    # App/nav/runtime/services generic
    if _normalize_for_diff(before) != _normalize_for_diff(after):
        changes.append({'kind': 'config', 'action': 'changed', 'name': rel, 'path': rel})
    return changes


def _dedupe_changes(changes: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for item in changes:
        key = (item.get('kind'), item.get('action'), item.get('name'), item.get('path'))
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def diff_dirs(before_root: Path, after_root: Path) -> dict:
    before = _collect_files(before_root)
    after = _collect_files(after_root)
    all_paths = sorted(set(before) | set(after))
    changes: list[dict] = []
    files_added = []
    files_removed = []
    files_changed = []
    for rel in all_paths:
        b = before.get(rel)
        a = after.get(rel)
        if b is None:
            files_added.append(rel)
            changes.append({'kind': 'file', 'action': 'added', 'name': rel, 'path': rel})
            # also summarize elements inside added structured files
            data = _safe_load(a)
            if isinstance(data, dict):
                changes.extend(_summarize_structured(rel, {}, data))
            continue
        if a is None:
            files_removed.append(rel)
            changes.append({'kind': 'file', 'action': 'removed', 'name': rel, 'path': rel})
            data = _safe_load(b)
            if isinstance(data, dict):
                changes.extend(_summarize_structured(rel, data, {}))
            continue
        if _file_sha256(b) == _file_sha256(a):
            continue
        files_changed.append(rel)
        bdata = _safe_load(b)
        adata = _safe_load(a)
        if isinstance(bdata, (dict, list)) or isinstance(adata, (dict, list)):
            changes.extend(_summarize_structured(rel, bdata, adata))
        else:
            changes.append({'kind': 'file', 'action': 'changed', 'name': rel, 'path': rel})
    changes = _dedupe_changes(changes)
    impact = _impact_summary(changes)
    return {
        'files_added': files_added,
        'files_removed': files_removed,
        'files_changed': files_changed,
        'changes': changes,
        'impact': impact,
        'has_changes': bool(files_added or files_removed or files_changed),
    }


def _safe_load(path: Path) -> Any:
    try:
        return _load_structured(path)
    except Exception:
        try:
            return path.read_text(encoding='utf-8')
        except Exception:
            return None


def _impact_summary(changes: list[dict]) -> dict:
    pages = sorted({c['name'] for c in changes if c.get('kind') in ('page', 'page_tabs') or c.get('path', '').startswith('pages/')})
    queries = sorted({c['name'] for c in changes if c.get('kind') == 'query'})
    commands = sorted({c['name'] for c in changes if c.get('kind') == 'command'})
    tables = sorted({c['name'] for c in changes if c.get('kind') == 'table'})
    relations = sorted({c['name'] for c in changes if c.get('kind') == 'relation'})
    permissions = sorted({c['name'] for c in changes if str(c.get('kind', '')).startswith('permission_')})
    migrations = sorted({c['name'] for c in changes if c.get('kind') == 'migration'})
    navigation = any(c.get('path') == 'navigation.yaml' for c in changes)
    app_identity = any(c.get('path') == 'app.yaml' for c in changes)
    return {
        'pages': pages,
        'queries': queries,
        'commands': commands,
        'tables': tables,
        'relations': relations,
        'permissions': permissions,
        'migrations': migrations,
        'navigation_changed': navigation,
        'app_changed': app_identity,
    }


def diff_snapshot_to_draft(project_root: str | Path, snapshot_id: str) -> dict:
    root = _project_root(project_root)
    snap = _snapshot_root(root, snapshot_id)
    return diff_dirs(snap, root)


def diff_snapshots(project_root: str | Path, before_id: str, after_id: str) -> dict:
    root = _project_root(project_root)
    before = _snapshot_root(root, before_id)
    after = _snapshot_root(root, after_id)
    return diff_dirs(before, after)


# ---------------------------------------------------------------------------
# Publish gate
# ---------------------------------------------------------------------------

def _migration_gate(project_root: Path) -> dict:
    """Check migration state. Blocks on failed or pending migrations."""
    try:
        from hms.services import qf_migrations
    except Exception as exc:
        return {'ok': False, 'errors': [f'migration engine unavailable: {exc}'],
                'pending': [], 'failed': [], 'applied': []}
    db_path = project_root / 'app.db'
    migrations_dir = project_root / 'qf' / 'db' / 'migrations'
    if not migrations_dir.is_dir():
        return {'ok': True, 'errors': [], 'pending': [], 'failed': [],
                'applied': [], 'note': 'no migrations directory'}
    # If there are no migration files, nothing to block on.
    try:
        migrations = qf_migrations.load_migrations(migrations_dir)
    except Exception as exc:
        return {'ok': False, 'errors': [f'migrations: {exc}'],
                'pending': [], 'failed': [], 'applied': []}
    if not migrations:
        return {'ok': True, 'errors': [], 'pending': [], 'failed': [],
                'applied': [], 'note': 'no migration files'}
    # Need a DB to inspect applied state. If DB missing, migrations are pending.
    if not db_path.is_file():
        pending = [m.id for m in migrations]
        return {
            'ok': False,
            'errors': [f'migration state unavailable: project database missing ({db_path.name}); '
                       f'apply migrations before publish ({len(pending)} pending)'],
            'pending': pending,
            'failed': [],
            'applied': [],
        }
    try:
        from sqlalchemy import create_engine
        engine = create_engine(f'sqlite:///{db_path}', future=True)
        state = qf_migrations.status(engine, directory=migrations_dir)
    except Exception as exc:
        return {'ok': False, 'errors': [f'migration status check failed: {exc}'],
                'pending': [], 'failed': [], 'applied': []}
    errors = []
    pending = list(state.get('pending') or [])
    failed = list(state.get('failed') or [])
    if failed:
        errors.append(f"failed migrations block publish: {', '.join(failed)}")
    if pending:
        errors.append(f"pending migrations block publish: {', '.join(pending)}")
    return {'ok': not errors, 'errors': errors, 'pending': pending,
            'failed': failed, 'applied': list(state.get('applied') or []),
            'in_sync': bool(state.get('in_sync'))}


def publish_gate(project_root: str | Path, *, slug: str | None = None) -> dict:
    """Validate draft is publishable. Returns {ok, errors, validation, migrations}."""
    root = _project_root(project_root)
    errors: list[str] = []
    validation = None
    # Structural validation
    if slug:
        try:
            from hms.services import qf_builder
            validation = qf_builder.validate_project(slug)
        except Exception as exc:
            errors.append(f'validation failed to run: {exc}')
            validation = {'ok': False, 'errors': [str(exc)]}
    else:
        # Fallback: validate from files directly using builder-style checks.
        validation = _validate_root(root)
    if not validation.get('ok'):
        for err in (validation.get('errors') or []):
            errors.append(f'validation: {err}')

    migration_state = _migration_gate(root)
    for err in (migration_state.get('errors') or []):
        errors.append(err)

    return {
        'ok': not errors,
        'errors': errors,
        'validation': validation,
        'migrations': migration_state,
    }


def _validate_root(root: Path) -> dict:
    """Best-effort validation when no builder slug is available."""
    # Try to detect a slug-like project under PROJECTS_DIR.
    errors: list[str] = []
    try:
        from hms.services import qf_builder
        projects_dir = qf_builder.PROJECTS_DIR
        try:
            rel = root.resolve().relative_to(projects_dir.resolve())
            slug = rel.parts[0]
            if slug:
                return qf_builder.validate_project(slug)
        except Exception:
            pass
    except Exception:
        pass
    # Minimal structural checks.
    for name in ('app.yaml', 'navigation.yaml'):
        if not (root / name).is_file():
            errors.append(f'missing {name}')
    manifest = root / 'qf' / 'db' / 'manifest.yaml'
    if not manifest.is_file():
        errors.append('missing qf/db/manifest.yaml')
    if not errors:
        # Try schema/manifest validation
        try:
            from hms.services import qf_db
            if manifest.is_file():
                qf_db.validate(path=manifest)
        except Exception as exc:
            errors.append(f'schema registry: {exc}')
    return {'ok': not errors, 'errors': errors}


# ---------------------------------------------------------------------------
# Publish / rollback
# ---------------------------------------------------------------------------

def publish(project_root: str | Path, *, env: str, tenant: str = DEFAULT_TENANT,
            author: str = '', notes: str = '', slug: str | None = None) -> dict:
    root = _project_root(project_root)
    ensure_environments(root)
    env = _slug(env, 'environment')
    if env not in environment_names(root):
        raise QFReleaseError(f'unknown environment {env!r}')
    tenant = _slug(tenant, 'tenant', TENANT_RE)

    with _publish_lock(root, env, tenant):
        gate = publish_gate(root, slug=slug)
        if not gate['ok']:
            return {'ok': False, 'errors': gate['errors'], 'gate': gate}

        current = read_pointer(root, env, tenant)
        parent_id = current.get('snapshot_id') if current else None
        manifest = create_snapshot(root, env=env, tenant=tenant, author=author,
                                   notes=notes, source='publish', parent_id=parent_id)

        pointer = {
            'snapshot_id': manifest['id'],
            'env': env,
            'tenant': tenant,
            'published_at': _utcnow(),
            'author': (author or '').strip() or 'system',
            'notes': (notes or '').strip(),
            'content_hash': manifest.get('content_hash'),
        }
        _write_pointer(root, env, tenant, pointer)
        _record_history(root, env, {
            'action': 'publish',
            'snapshot_id': manifest['id'],
            'tenant': tenant,
            'author': pointer['author'],
            'notes': pointer['notes'],
            'content_hash': manifest.get('content_hash'),
            'parent_id': parent_id,
        })
    return {'ok': True, 'snapshot': manifest, 'pointer': pointer, 'gate': gate}


def rollback(project_root: str | Path, *, env: str, snapshot_id: str,
             tenant: str = DEFAULT_TENANT, author: str = '',
             notes: str = '') -> dict:
    root = _project_root(project_root)
    env = _slug(env, 'environment')
    tenant = _slug(tenant, 'tenant', TENANT_RE)
    with _publish_lock(root, env, tenant):
        # Ensure target exists.
        manifest = get_snapshot(root, snapshot_id)
        current = read_pointer(root, env, tenant)
        from_id = current.get('snapshot_id') if current else None
        pointer = {
            'snapshot_id': manifest['id'],
            'env': env,
            'tenant': tenant,
            'published_at': _utcnow(),
            'author': (author or '').strip() or 'system',
            'notes': (notes or '').strip(),
            'content_hash': manifest.get('content_hash'),
            'rolled_back_from': from_id,
        }
        _write_pointer(root, env, tenant, pointer)
        _record_history(root, env, {
            'action': 'rollback',
            'snapshot_id': manifest['id'],
            'tenant': tenant,
            'author': pointer['author'],
            'notes': pointer['notes'],
            'content_hash': manifest.get('content_hash'),
            'rolled_back_from': from_id,
        })
    return {'ok': True, 'snapshot': manifest, 'pointer': pointer}


def release_status(project_root: str | Path, *, env: str | None = None,
                   tenant: str = DEFAULT_TENANT) -> dict:
    root = _project_root(project_root)
    envs = list_environments(root)
    selected_env = env or (envs[0]['name'] if envs else 'dev')
    tenant = (tenant or DEFAULT_TENANT).strip() or DEFAULT_TENANT
    if not TENANT_RE.fullmatch(tenant):
        tenant = DEFAULT_TENANT
    pointers = {}
    for item in envs:
        name = item['name']
        pointers[name] = read_pointer(root, name, tenant)
    active = resolve_active_snapshot(root, selected_env, tenant)
    return {
        'environments': envs,
        'selected_env': selected_env,
        'tenant': tenant,
        'pointers': pointers,
        'active': active,
    }


# ---------------------------------------------------------------------------
# Runtime resolution
# ---------------------------------------------------------------------------

def _resolve_project_root_from_env() -> Path | None:
    explicit = os.environ.get('QF_PROJECT_ROOT')
    if explicit:
        path = Path(explicit).resolve()
        return path if path.is_dir() else None
    qf_app_dir = os.environ.get('QF_APP_DIR')
    if qf_app_dir:
        path = Path(qf_app_dir).resolve()
        # Typical builder layout: <project>/qf
        if path.name == 'qf' and path.parent.is_dir():
            return path.parent
        # Fallback: treat QF_APP_DIR as project root if it has qf/releases or pages
        if (path / 'qf').is_dir() or (path / 'pages').is_dir():
            return path
        return path.parent
    qf_db_dir = os.environ.get('QF_DB_DIR')
    if qf_db_dir:
        path = Path(qf_db_dir).resolve()
        # <project>/qf/db -> project root
        if path.name == 'db' and path.parent.name == 'qf':
            return path.parent.parent
        if path.name == 'qf':
            return path.parent
        return path.parent
    return None


def resolve_runtime_paths(*, env: str | None = None, tenant: str | None = None,
                          project_root: str | Path | None = None) -> dict | None:
    """Return active snapshot paths for the selected environment.

    Returns None when no release environment is selected or no published
    snapshot exists for that environment/tenant.
    """
    selected_env = (env if env is not None else os.environ.get('QF_RELEASE_ENV') or '').strip()
    if not selected_env:
        return None
    selected_tenant = (tenant if tenant is not None else os.environ.get('QF_RELEASE_TENANT') or DEFAULT_TENANT).strip() or DEFAULT_TENANT
    root = _project_root(project_root) if project_root else _resolve_project_root_from_env()
    if root is None:
        return None
    try:
        active = resolve_active_snapshot(root, selected_env, selected_tenant)
    except QFReleaseError:
        return None
    if active is None:
        return None
    snap = Path(active['snapshot_root'])
    return {
        'project_root': str(root),
        'env': selected_env,
        'tenant': selected_tenant,
        'snapshot_id': active.get('id'),
        'content_hash': active.get('content_hash'),
        'snapshot_root': str(snap),
        'qf_dir': str(snap / 'qf'),
        'pages_dir': str(snap / 'pages'),
        'app_yaml': str(snap / 'app.yaml'),
        'navigation_yaml': str(snap / 'navigation.yaml'),
        'manifest': active,
    }
