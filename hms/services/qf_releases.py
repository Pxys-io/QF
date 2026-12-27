"""QF release / environment promotion service.

Keeps project metadata publishable as immutable snapshots per environment and
optionally per tenant. The working project files are the draft workspace;
publishing copies them into a release snapshot and atomically switches the
environment (or tenant) active pointer. Rollback switches the pointer back.

No page-specific logic lives here: the service operates on generic QF project
metadata (app, navigation, pages, qf/db, qf/services, qf/runtime).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from hms.services import qf_builder

RELEASES_DIRNAME = 'releases'
ENV_FILE = 'qf/environments.yaml'
SNAPSHOT_DIRNAME = 'snapshots'
GLOBAL_TENANT = '__global__'
TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
ENV_RE = re.compile(r'^[a-z][a-z0-9_-]{0,39}$')
DEFAULT_ENVIRONMENTS = [
    {'name': 'dev', 'label': 'Development', 'color': '#6c757d',
     'description': 'Draft workspace. Edits happen here.'},
    {'name': 'staging', 'label': 'Staging', 'color': '#fd7e14',
     'description': 'Pre-production validation environment.'},
    {'name': 'prod', 'label': 'Production', 'color': '#198754',
     'description': 'Live published environment.'},
]

# Files/dirs that are never part of a metadata snapshot.
EXCLUDED_TOP = {RELEASES_DIRNAME, 'app.db', '__pycache__', '.pytest_cache'}
EXCLUDED_NAMES = {'.DS_Store'}


class QFReleaseError(Exception):
    """A release/environment operation is invalid."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().strftime('%Y-%m-%dT%H:%M:%SZ')


def _release_id() -> str:
    stamp = _now().strftime('%Y%m%dT%H%M%S%fZ')
    rand = os.urandom(3).hex()
    return f'r-{stamp}-{rand}'


def _project(slug: str) -> Path:
    path = qf_builder._project_path(slug)
    if not path.is_dir():
        raise QFReleaseError(f'project {slug!r} does not exist')
    return path


def _releases_root(slug: str) -> Path:
    return _project(slug) / RELEASES_DIRNAME


def _envs_path(slug: str) -> Path:
    return _project(slug) / ENV_FILE


def _audit_path(slug: str) -> Path:
    return _releases_root(slug) / 'audit.jsonl'


def _read_yaml(path: Path, default: Any = None) -> Any:
    return qf_builder._read_yaml(path, default)


def _write_yaml(path: Path, data: Any) -> None:
    qf_builder._write_yaml(path, data)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise QFReleaseError(f'{path}: invalid JSON: {exc}') from exc


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2, sort_keys=False, ensure_ascii=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _norm_tenant(tenant: str | None) -> str:
    value = (tenant or '').strip()
    if not value or value == GLOBAL_TENANT:
        return GLOBAL_TENANT
    if not TENANT_RE.match(value):
        raise QFReleaseError(
            f'invalid tenant {tenant!r}; use letters/numbers/._-')
    return value


def _norm_env(name: str) -> str:
    value = (name or '').strip().lower()
    if not ENV_RE.match(value):
        raise QFReleaseError(f'invalid environment {name!r}')
    return value


def _env_dir(slug: str, env: str) -> Path:
    return _releases_root(slug) / _norm_env(env)


def _snapshots_dir(slug: str, env: str) -> Path:
    return _env_dir(slug, env) / SNAPSHOT_DIRNAME


def _active_pointer_path(slug: str, env: str, tenant: str | None = None) -> Path:
    tenant = _norm_tenant(tenant)
    base = _env_dir(slug, env)
    if tenant == GLOBAL_TENANT:
        return base / 'active.json'
    return base / 'tenants' / tenant / 'active.json'


@contextmanager
def _env_lock(slug: str, env: str):
    root = _releases_root(slug)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / f'.{_norm_env(env)}.publish.lock'
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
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

def list_environments(slug: str) -> list[dict]:
    _project(slug)
    data = _read_yaml(_envs_path(slug), None)
    if not isinstance(data, dict):
        return copy.deepcopy(DEFAULT_ENVIRONMENTS)
    envs = data.get('environments')
    if not isinstance(envs, list) or not envs:
        return copy.deepcopy(DEFAULT_ENVIRONMENTS)
    result = []
    seen = set()
    for item in envs:
        if not isinstance(item, dict):
            continue
        name = _norm_env(str(item.get('name') or ''))
        if name in seen:
            continue
        seen.add(name)
        result.append({
            'name': name,
            'label': str(item.get('label') or name).strip() or name,
            'color': str(item.get('color') or '#6c757d'),
            'description': str(item.get('description') or ''),
            'requires_migration_approval': bool(
                item.get('requires_migration_approval')),
        })
    return result or copy.deepcopy(DEFAULT_ENVIRONMENTS)


def save_environments(slug: str, environments: list[dict]) -> list[dict]:
    if not isinstance(environments, list) or not environments:
        raise QFReleaseError('environments must be a non-empty list')
    cleaned = []
    seen = set()
    for item in environments:
        if not isinstance(item, dict):
            raise QFReleaseError('each environment must be a mapping')
        name = _norm_env(str(item.get('name') or ''))
        if name in seen:
            raise QFReleaseError(f'duplicate environment {name!r}')
        seen.add(name)
        cleaned.append({
            'name': name,
            'label': str(item.get('label') or name).strip() or name,
            'color': str(item.get('color') or '#6c757d').strip() or '#6c757d',
            'description': str(item.get('description') or '').strip(),
            'requires_migration_approval': bool(
                item.get('requires_migration_approval')),
        })
    _write_yaml(_envs_path(slug), {'version': 1, 'environments': cleaned})
    return cleaned


def ensure_default_environments(slug: str) -> list[dict]:
    path = _envs_path(slug)
    if path.is_file():
        return list_environments(slug)
    return save_environments(slug, copy.deepcopy(DEFAULT_ENVIRONMENTS))


def get_environment(slug: str, env: str) -> dict:
    name = _norm_env(env)
    for item in list_environments(slug):
        if item['name'] == name:
            return item
    raise QFReleaseError(f'unknown environment {name!r}')

# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------

def _append_audit(slug: str, entry: dict) -> dict:
    path = _audit_path(slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {'at': _now_iso(), **entry}
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(payload, sort_keys=False, ensure_ascii=False))
        handle.write('\n')
    return payload


def list_audit(slug: str, env: str | None = None, limit: int = 100) -> list[dict]:
    path = _audit_path(slug)
    if not path.is_file():
        return []
    items = []
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if env and item.get('env') != env:
            continue
        items.append(item)
    items.reverse()
    return items[:max(1, min(limit, 500))]


# ---------------------------------------------------------------------------
# Snapshot capture / hashing
# ---------------------------------------------------------------------------

def _should_include(rel: Path) -> bool:
    parts = rel.parts
    if not parts:
        return False
    if parts[0] in EXCLUDED_TOP:
        return False
    if any(part in EXCLUDED_NAMES or part == '__pycache__' for part in parts):
        return False
    # skip hidden VCS/internal files except none expected
    if any(part.startswith('.git') for part in parts):
        return False
    return True


def _collect_project_files(slug: str) -> list[Path]:
    root = _project(slug)
    files = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if _should_include(rel):
            files.append(rel)
    return files


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(65536), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_hash(manifest_files: list[dict]) -> str:
    digest = hashlib.sha256()
    for item in manifest_files:
        digest.update(item['path'].encode('utf-8'))
        digest.update(b'\0')
        digest.update(item['sha256'].encode('utf-8'))
        digest.update(b'\n')
    return digest.hexdigest()


def build_snapshot_manifest(slug: str) -> dict:
    root = _project(slug)
    files = []
    for rel in _collect_project_files(slug):
        path = root / rel
        files.append({
            'path': rel.as_posix(),
            'sha256': _file_sha256(path),
            'bytes': path.stat().st_size,
        })
    return {
        'version': 1,
        'project': slug,
        'generated_at': _now_iso(),
        'file_count': len(files),
        'content_hash': _snapshot_hash(files),
        'files': files,
    }


def _copy_snapshot_tree(slug: str, destination: Path) -> dict:
    root = _project(slug)
    manifest = build_snapshot_manifest(slug)
    if destination.exists():
        raise QFReleaseError(f'snapshot destination already exists: {destination}')
    tmp = destination.parent / (destination.name + '.tmp')
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True, exist_ok=False)
    try:
        for item in manifest['files']:
            rel = Path(item['path'])
            src = root / rel
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        os.replace(tmp, destination)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return manifest


# ---------------------------------------------------------------------------
# Snapshot / release records
# ---------------------------------------------------------------------------

def _snapshot_dir(slug: str, env: str, release_id: str) -> Path:
    rid = str(release_id or '').strip()
    if not rid or '/' in rid or '\\' in rid or rid in {'.', '..'}:
        raise QFReleaseError('invalid release id')
    return _snapshots_dir(slug, env) / rid


def _manifest_path(slug: str, env: str, release_id: str) -> Path:
    return _snapshot_dir(slug, env, release_id) / 'manifest.json'


def load_release(slug: str, env: str, release_id: str) -> dict:
    path = _manifest_path(slug, env, release_id)
    data = _read_json(path, None)
    if not isinstance(data, dict):
        raise QFReleaseError(f'release {release_id!r} not found in {env!r}')
    return data


def list_releases(slug: str, env: str, tenant: str | None = None,
                  limit: int = 50) -> list[dict]:
    _norm_env(env)
    folder = _snapshots_dir(slug, env)
    if not folder.is_dir():
        return []
    wanted_tenant = _norm_tenant(tenant) if tenant else None
    items = []
    for child in sorted(folder.iterdir(), reverse=True):
        manifest = child / 'manifest.json'
        if not manifest.is_file():
            continue
        data = _read_json(manifest, None)
        if not isinstance(data, dict):
            continue
        if wanted_tenant and data.get('tenant') != wanted_tenant:
            continue
        items.append(_release_summary(data))
        if len(items) >= max(1, min(limit, 200)):
            break
    return items


def _release_summary(data: dict) -> dict:
    return {
        'id': data.get('id'),
        'env': data.get('env'),
        'tenant': data.get('tenant', GLOBAL_TENANT),
        'created_at': data.get('created_at'),
        'author': data.get('author'),
        'parent_id': data.get('parent_id'),
        'content_hash': data.get('content_hash'),
        'file_count': data.get('file_count'),
        'notes': data.get('notes', ''),
        'validation_ok': ((data.get('validation') or {}).get('ok')),
        'diff_summary': data.get('diff_summary') or {},
        'migration_approval': data.get('migration_approval'),
    }


def get_active_release(slug: str, env: str, tenant: str | None = None) -> dict | None:
    pointer = _active_pointer_path(slug, env, tenant)
    data = _read_json(pointer, None)
    if not isinstance(data, dict) or not data.get('release_id'):
        return None
    try:
        release = load_release(slug, env, data['release_id'])
    except QFReleaseError:
        return {
            'id': data.get('release_id'),
            'env': _norm_env(env),
            'tenant': _norm_tenant(tenant),
            'missing': True,
            'pointer': data,
        }
    summary = _release_summary(release)
    summary['pointer'] = data
    return summary


def resolve_active_release(slug: str, env: str, tenant: str | None = None) -> dict | None:
    """Resolve tenant-specific active release, falling back to global."""
    tenant = _norm_tenant(tenant)
    if tenant != GLOBAL_TENANT:
        specific = get_active_release(slug, env, tenant)
        if specific:
            specific['resolved_from'] = 'tenant'
            return specific
    global_release = get_active_release(slug, env, GLOBAL_TENANT)
    if global_release:
        global_release['resolved_from'] = 'global'
    return global_release


def _set_active_pointer(slug: str, env: str, tenant: str | None,
                        release_id: str, *, author: str, action: str,
                        notes: str = '') -> dict:
    pointer = _active_pointer_path(slug, env, tenant)
    payload = {
        'version': 1,
        'env': _norm_env(env),
        'tenant': _norm_tenant(tenant),
        'release_id': release_id,
        'updated_at': _now_iso(),
        'updated_by': author,
        'action': action,
        'notes': notes,
    }
    _atomic_write_json(pointer, payload)
    return payload

# ---------------------------------------------------------------------------
# Diff / impact
# ---------------------------------------------------------------------------

def _load_snapshot_file_map(slug: str, env: str, release_id: str) -> dict[str, bytes]:
    snap = _snapshot_dir(slug, env, release_id)
    if not snap.is_dir():
        raise QFReleaseError(f'snapshot {release_id!r} not found in {env!r}')
    files = {}
    for path in sorted(snap.rglob('*')):
        if not path.is_file() or path.name == 'manifest.json':
            continue
        rel = path.relative_to(snap).as_posix()
        files[rel] = path.read_bytes()
    return files


def _load_draft_file_map(slug: str) -> dict[str, bytes]:
    root = _project(slug)
    files = {}
    for rel in _collect_project_files(slug):
        files[rel.as_posix()] = (root / rel).read_bytes()
    return files


def _yaml_text_diff(old: Any, new: Any, prefix: str = '') -> list[str]:
    changes = []
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(set(old) | set(new))
        for key in keys:
            path = f'{prefix}.{key}' if prefix else str(key)
            if key not in old:
                changes.append(f'added:{path}')
            elif key not in new:
                changes.append(f'removed:{path}')
            else:
                changes.extend(_yaml_text_diff(old[key], new[key], path))
        return changes
    if isinstance(old, list) and isinstance(new, list):
        if old == new:
            return []
        # summarize list changes by index/key where possible
        if len(old) == len(new):
            for index, (left, right) in enumerate(zip(old, new)):
                changes.extend(_yaml_text_diff(left, right, f'{prefix}[{index}]'))
        else:
            changes.append(f'changed:{prefix} (list length {len(old)} -> {len(new)})')
        return changes
    if old != new:
        changes.append(f'changed:{prefix}')
    return changes


def _safe_yaml_load(content: bytes) -> Any:
    try:
        return qf_builder._read_yaml_text(content.decode('utf-8'))
    except Exception:
        try:
            import yaml
            loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
            return yaml.load(content.decode('utf-8'), Loader=loader)
        except Exception:
            return None


def _read_yaml_text(text: str) -> Any:
    import yaml
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    return yaml.load(text, Loader=loader)


# Monkey-free helper: add to qf_builder? no, keep local.
try:
    qf_builder._read_yaml_text  # type: ignore[attr-defined]
except AttributeError:
    def _builder_read_yaml_text(text: str) -> Any:
        import yaml
        loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
        return yaml.load(text, Loader=loader)
    qf_builder._read_yaml_text = _builder_read_yaml_text  # type: ignore[attr-defined]


def _categorize_path(path: str) -> str:
    if path == 'app.yaml':
        return 'app'
    if path == 'navigation.yaml':
        return 'navigation'
    if path.startswith('pages/'):
        return 'pages'
    if path.startswith('qf/db/tables/'):
        return 'tables'
    if path.startswith('qf/db/relations/'):
        return 'relations'
    if path.startswith('qf/db/permissions/'):
        return 'permissions'
    if path.startswith('qf/services/'):
        return 'services'
    if path.startswith('qf/db/migrations/'):
        return 'migrations'
    if path.startswith('qf/'):
        return 'qf'
    return 'other'


def _page_name_from_path(path: str, content: bytes | None) -> str:
    if content:
        data = _safe_yaml_load(content)
        if isinstance(data, dict):
            return str(data.get('key') or data.get('name') or path)
    return Path(path).stem


def _summarize_yaml_changes(path: str, old: bytes | None, new: bytes | None) -> dict:
    category = _categorize_path(path)
    entry = {
        'path': path,
        'category': category,
        'kind': 'changed',
    }
    if old is None:
        entry['kind'] = 'added'
    elif new is None:
        entry['kind'] = 'removed'
    old_data = _safe_yaml_load(old) if old is not None else None
    new_data = _safe_yaml_load(new) if new is not None else None
    if isinstance(old_data, dict) and isinstance(new_data, dict):
        entry['changes'] = _yaml_text_diff(old_data, new_data)[:200]
        # page impact
        if category == 'pages':
            entry['page_key'] = str((new_data or old_data).get('key') or Path(path).stem)
            entry['impact'] = _page_impact(old_data, new_data)
        elif category == 'tables':
            entry['table_keys'] = sorted(set((old_data.get('tables') or {})) | set((new_data.get('tables') or {})))
        elif category == 'permissions':
            entry['permission_scope'] = 'crud' if path.endswith('crud.yaml') else ('rules' if path.endswith('rules.yaml') else 'other')
    elif old != new:
        entry['changes'] = ['changed:(binary-or-non-yaml)']
    else:
        entry['changes'] = []
    return entry


def _page_impact(old: dict, new: dict) -> dict:
    old = old or {}
    new = new or {}
    old_views = set((old.get('views') or {}).keys())
    new_views = set((new.get('views') or {}).keys())
    old_queries = set((old.get('queries') or {}).keys())
    new_queries = set((new.get('queries') or {}).keys())
    old_commands = set((old.get('commands') or {}).keys())
    new_commands = set((new.get('commands') or {}).keys())
    old_actions = set((old.get('actions') or {}).keys())
    new_actions = set((new.get('actions') or {}).keys())
    old_tabs = [t.get('key') for t in ((old.get('page') or {}).get('tabs') or []) if isinstance(t, dict)]
    new_tabs = [t.get('key') for t in ((new.get('page') or {}).get('tabs') or []) if isinstance(t, dict)]
    return {
        'views_added': sorted(new_views - old_views),
        'views_removed': sorted(old_views - new_views),
        'queries_added': sorted(new_queries - old_queries),
        'queries_removed': sorted(old_queries - new_queries),
        'commands_added': sorted(new_commands - old_commands),
        'commands_removed': sorted(old_commands - new_commands),
        'actions_added': sorted(new_actions - old_actions),
        'actions_removed': sorted(old_actions - new_actions),
        'tabs_before': old_tabs,
        'tabs_after': new_tabs,
        'status_before': old.get('status'),
        'status_after': new.get('status'),
        'version_before': old.get('version'),
        'version_after': new.get('version'),
    }


def diff_file_maps(old_map: dict[str, bytes], new_map: dict[str, bytes],
                   *, source_label: str = 'draft', target_label: str = 'snapshot') -> dict:
    old_keys = set(old_map)
    new_keys = set(new_map)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    common = sorted(old_keys & new_keys)
    changed = [path for path in common if old_map[path] != new_map[path]]
    unchanged = [path for path in common if old_map[path] == new_map[path]]

    entries = []
    for path in added:
        entries.append(_summarize_yaml_changes(path, None, new_map[path]))
    for path in removed:
        entries.append(_summarize_yaml_changes(path, old_map[path], None))
    for path in changed:
        entries.append(_summarize_yaml_changes(path, old_map[path], new_map[path]))

    by_category: dict[str, dict[str, int]] = {}
    for entry in entries:
        cat = entry.get('category', 'other')
        bucket = by_category.setdefault(cat, {'added': 0, 'removed': 0, 'changed': 0})
        bucket[entry['kind']] = bucket.get(entry['kind'], 0) + 1

    page_impacts = [e for e in entries if e.get('category') == 'pages']
    table_changes = [e for e in entries if e.get('category') == 'tables']
    permission_changes = [e for e in entries if e.get('category') == 'permissions']
    service_changes = [e for e in entries if e.get('category') == 'services']
    nav_changes = [e for e in entries if e.get('category') == 'navigation']

    return {
        'source': source_label,
        'target': target_label,
        'has_changes': bool(entries),
        'totals': {
            'added': len(added),
            'removed': len(removed),
            'changed': len(changed),
            'unchanged': len(unchanged),
        },
        'by_category': by_category,
        'pages': page_impacts,
        'tables': table_changes,
        'permissions': permission_changes,
        'services': service_changes,
        'navigation': nav_changes,
        'entries': entries,
    }

def diff_draft_against_release(slug: str, env: str, release_id: str) -> dict:
    old_map = _load_snapshot_file_map(slug, env, release_id)
    new_map = _load_draft_file_map(slug)
    diff = diff_file_maps(old_map, new_map,
                          source_label=f'release:{env}/{release_id}',
                          target_label='draft')
    diff['release_id'] = release_id
    diff['env'] = _norm_env(env)
    return diff


def diff_release_against_release(slug: str, env: str, old_release_id: str,
                                 new_release_id: str) -> dict:
    old_map = _load_snapshot_file_map(slug, env, old_release_id)
    new_map = _load_snapshot_file_map(slug, env, new_release_id)
    diff = diff_file_maps(old_map, new_map,
                          source_label=f'release:{env}/{old_release_id}',
                          target_label=f'release:{env}/{new_release_id}')
    diff['env'] = _norm_env(env)
    diff['old_release_id'] = old_release_id
    diff['new_release_id'] = new_release_id
    return diff


def diff_draft_against_active(slug: str, env: str, tenant: str | None = None) -> dict:
    active = resolve_active_release(slug, env, tenant)
    if not active or active.get('missing'):
        draft = _load_draft_file_map(slug)
        diff = diff_file_maps({}, draft,
                              source_label='active:<none>',
                              target_label='draft')
        diff['env'] = _norm_env(env)
        diff['tenant'] = _norm_tenant(tenant)
        diff['active_release_id'] = None
        return diff
    diff = diff_draft_against_release(slug, env, active['id'])
    diff['tenant'] = _norm_tenant(tenant)
    diff['active_release_id'] = active['id']
    return diff


# ---------------------------------------------------------------------------
# Validation / publish gate
# ---------------------------------------------------------------------------

def _migration_state(slug: str) -> dict:
    state = {'ok': True, 'errors': [], 'pending': [], 'applied': [],
             'missing_files': False}
    try:
        status = qf_builder.migration_status(slug)
    except Exception as exc:
        # No DB or migration status unavailable - treat as a gate signal.
        state['ok'] = False
        state['errors'].append(f'migration status unavailable: {exc}')
        state['status_error'] = str(exc)
        return state
    pending = status.get('pending') or []
    state['pending'] = pending
    state['applied'] = status.get('applied') or []
    if pending:
        state['ok'] = False
        state['errors'].append(
            f'{len(pending)} pending migration(s): {", ".join(pending[:5])}')
    # Detect migration files that cannot be loaded (list_migrations shows error)
    try:
        migrations = qf_builder.list_migrations(slug)
        broken = [m.get('filename') for m in migrations if m.get('error')]
        if broken:
            state['ok'] = False
            state['missing_files'] = True
            state['errors'].append(
                f'broken migration file(s): {", ".join(broken[:5])}')
    except Exception as exc:
        state['ok'] = False
        state['errors'].append(f'migration load error: {exc}')
    return state


def build_publish_plan(slug: str, env: str, tenant: str | None = None,
                       *, author: str = '', notes: str = '',
                       require_migration_approval: bool = False) -> dict:
    env_name = _norm_env(env)
    tenant_name = _norm_tenant(tenant)
    ensure_default_environments(slug)
    env_config = get_environment(slug, env_name)
    validation = qf_builder.validate_project(slug)
    migration_state = _migration_state(slug)
    active = resolve_active_release(slug, env_name, tenant_name)
    diff = diff_draft_against_active(slug, env_name, tenant_name)
    schema_diff = None
    try:
        schema_diff = qf_builder.schema_diff(slug)
    except Exception as exc:
        schema_diff = {'error': str(exc)}

    requires_migration_approval = bool(
        require_migration_approval
        or env_config.get('requires_migration_approval')
        or migration_state['pending'])
    blockers = []
    if not validation.get('ok'):
        blockers.append('Project validation failed.')
    if migration_state.get('errors'):
        blockers.extend(migration_state['errors'])
    if isinstance(schema_diff, dict) and schema_diff.get('error'):
        # schema diff may fail when DB not initialized; not a publish blocker by itself
        pass

    migration_blocked = bool(migration_state['pending']) or bool(
        migration_state.get('missing_files'))

    impact = {
        'pages_changed': [e['path'] for e in diff.get('pages', [])],
        'tables_changed': [e['path'] for e in diff.get('tables', [])],
        'permissions_changed': [e['path'] for e in diff.get('permissions', [])],
        'services_changed': [e['path'] for e in diff.get('services', [])],
        'navigation_changed': [e['path'] for e in diff.get('navigation', [])],
        'migrations_changed': [e['path'] for e in diff.get('entries', [])
                               if e.get('category') == 'migrations'],
        'queries_changed': sorted({
            name
            for e in diff.get('pages', [])
            for name in ((e.get('impact') or {}).get('queries_added') or [])
            + ((e.get('impact') or {}).get('queries_removed') or [])
        }),
        'commands_changed': sorted({
            name
            for e in diff.get('pages', [])
            for name in ((e.get('impact') or {}).get('commands_added') or [])
            + ((e.get('impact') or {}).get('commands_removed') or [])
        }),
        'has_changes': diff.get('has_changes', False),
    }

    plan = {
        'ok': len(blockers) == 0,
        'env': env_name,
        'tenant': tenant_name,
        'author': author,
        'notes': notes,
        'active_release': active,
        'validation': validation,
        'migration_state': migration_state,
        'schema_diff': schema_diff,
        'migration_blocked': migration_blocked,
        'requires_migration_approval': requires_migration_approval,
        'migration_approved': False,
        'diff': diff,
        'impact': impact,
        'blockers': blockers,
    }
    return plan

def publish(slug: str, env: str, *, tenant: str | None = None,
            author: str = '', notes: str = '',
            approve_migrations: bool = False,
            allow_empty: bool = False) -> dict:
    env_name = _norm_env(env)
    tenant_name = _norm_tenant(tenant)
    author_name = (author or 'builder').strip() or 'builder'
    ensure_default_environments(slug)
    get_environment(slug, env_name)  # validates

    with _env_lock(slug, env_name):
        plan = build_publish_plan(slug, env_name, tenant_name,
                                  author=author_name, notes=notes)
        if not plan['validation'].get('ok'):
            raise QFReleaseError(
                'Publish blocked: project validation failed: '
                + '; '.join(plan['validation'].get('errors') or ['unknown error']))
        if plan['migration_blocked'] and not approve_migrations:
            raise QFReleaseError(
                'Publish blocked: migration approval required: '
                + '; '.join(plan['migration_state'].get('errors') or ['pending migrations']))
        if not allow_empty and not plan['diff'].get('has_changes') and plan.get('active_release'):
            raise QFReleaseError(
                'No draft changes to publish for this environment/tenant.')

        release_id = _release_id()
        snap_dir = _snapshot_dir(slug, env_name, release_id)
        snapshot_manifest = _copy_snapshot_tree(slug, snap_dir)

        active = plan.get('active_release')
        parent_id = active.get('id') if isinstance(active, dict) else None
        manifest = {
            'id': release_id,
            'env': env_name,
            'tenant': tenant_name,
            'project': slug,
            'created_at': _now_iso(),
            'author': author_name,
            'notes': (notes or '').strip(),
            'parent_id': parent_id,
            'content_hash': snapshot_manifest['content_hash'],
            'file_count': snapshot_manifest['file_count'],
            'files': snapshot_manifest['files'],
            'validation': {
                'ok': bool(plan['validation'].get('ok')),
                'errors': plan['validation'].get('errors') or [],
                'warnings': plan['validation'].get('warnings') or [],
                'counts': plan['validation'].get('counts') or {},
            },
            'migration_state': plan['migration_state'],
            'migration_approval': {
                'required': bool(plan['requires_migration_approval']),
                'approved': bool(approve_migrations),
            },
            'diff_summary': {
                'totals': plan['diff'].get('totals') or {},
                'by_category': plan['diff'].get('by_category') or {},
                'has_changes': bool(plan['diff'].get('has_changes')),
            },
            'impact': plan['impact'],
        }
        _atomic_write_json(snap_dir / 'manifest.json', manifest)
        pointer = _set_active_pointer(slug, env_name, tenant_name, release_id,
                                      author=author_name, action='publish',
                                      notes=(notes or '').strip())
        audit = _append_audit(slug, {
            'action': 'publish',
            'env': env_name,
            'tenant': tenant_name,
            'release_id': release_id,
            'parent_id': parent_id,
            'author': author_name,
            'content_hash': manifest['content_hash'],
            'notes': (notes or '').strip(),
        })
        return {
            'ok': True,
            'release': _release_summary(manifest),
            'pointer': pointer,
            'audit': audit,
            'diff': plan['diff'],
        }


def rollback(slug: str, env: str, release_id: str, *, tenant: str | None = None,
             author: str = '', notes: str = '') -> dict:
    env_name = _norm_env(env)
    tenant_name = _norm_tenant(tenant)
    author_name = (author or 'builder').strip() or 'builder'
    ensure_default_environments(slug)
    get_environment(slug, env_name)

    with _env_lock(slug, env_name):
        target = load_release(slug, env_name, release_id)  # validates exists
        active = get_active_release(slug, env_name, tenant_name)
        pointer = _set_active_pointer(slug, env_name, tenant_name, release_id,
                                      author=author_name, action='rollback',
                                      notes=(notes or '').strip())
        audit = _append_audit(slug, {
            'action': 'rollback',
            'env': env_name,
            'tenant': tenant_name,
            'release_id': release_id,
            'previous_release_id': (active or {}).get('id'),
            'author': author_name,
            'content_hash': target.get('content_hash'),
            'notes': (notes or '').strip(),
        })
        return {
            'ok': True,
            'release': _release_summary(target),
            'previous_release_id': (active or {}).get('id'),
            'pointer': pointer,
            'audit': audit,
        }


def release_history(slug: str, env: str | None = None,
                    tenant: str | None = None) -> dict:
    ensure_default_environments(slug)
    envs = [get_environment(slug, env)] if env else list_environments(slug)
    history = []
    for item in envs:
        env_name = item['name']
        releases = list_releases(slug, env_name, tenant=tenant, limit=100)
        active = get_active_release(slug, env_name, tenant)
        resolved = resolve_active_release(slug, env_name, tenant)
        history.append({
            'environment': item,
            'active': active,
            'resolved_active': resolved,
            'releases': releases,
        })
    return {
        'project': slug,
        'tenant': _norm_tenant(tenant) if tenant else None,
        'environments': history,
        'audit': list_audit(slug, env=env, limit=50),
    }

def list_tenants(slug: str, env: str | None = None) -> list[str]:
    ensure_default_environments(slug)
    envs = [get_environment(slug, env)['name']] if env else [e['name'] for e in list_environments(slug)]
    tenants = set()
    for env_name in envs:
        base = _env_dir(slug, env_name) / 'tenants'
        if base.is_dir():
            for child in base.iterdir():
                if child.is_dir():
                    tenants.add(child.name)
        # also scan releases
        snap_dir = _snapshots_dir(slug, env_name)
        if snap_dir.is_dir():
            for child in snap_dir.iterdir():
                manifest = child / 'manifest.json'
                data = _read_json(manifest, None)
                if isinstance(data, dict):
                    tenant = data.get('tenant')
                    if tenant and tenant != GLOBAL_TENANT:
                        tenants.add(str(tenant))
    return sorted(tenants)


def promote_release(slug: str, source_env: str, release_id: str, target_env: str,
                    *, tenant: str | None = None, author: str = '',
                    notes: str = '', approve_migrations: bool = False) -> dict:
    """Promote an existing immutable release snapshot into another environment.

    Creates a new release record in the target environment with copied snapshot
    content (same content hash) and switches the target active pointer.
    """
    src_env = _norm_env(source_env)
    dst_env = _norm_env(target_env)
    tenant_name = _norm_tenant(tenant)
    author_name = (author or 'builder').strip() or 'builder'
    ensure_default_environments(slug)
    get_environment(slug, src_env)
    get_environment(slug, dst_env)
    if src_env == dst_env:
        raise QFReleaseError('source and target environments must differ')

    source = load_release(slug, src_env, release_id)
    source_snapshot = _snapshot_dir(slug, src_env, release_id)
    if not source_snapshot.is_dir():
        raise QFReleaseError(f'source snapshot {release_id!r} not found')

    with _env_lock(slug, dst_env):
        active = resolve_active_release(slug, dst_env, tenant_name)
        # Validate target environment state using the snapshot content by
        # checking the recorded validation from source manifest; target may
        # still block on its own pending migrations.
        target_migration_state = _migration_state(slug)
        if target_migration_state.get('pending') and not approve_migrations:
            raise QFReleaseError(
                'Publish blocked: migration approval required: '
                + '; '.join(target_migration_state.get('errors') or ['pending migrations']))

        new_id = _release_id()
        dest = _snapshot_dir(slug, dst_env, new_id)
        shutil.copytree(source_snapshot, dest)
        # remove copied manifest, write new one
        copied_manifest = dest / 'manifest.json'
        if copied_manifest.exists():
            copied_manifest.unlink()

        # compute diff against active target
        if active and not active.get('missing'):
            old_map = _load_snapshot_file_map(slug, dst_env, active['id'])
        else:
            old_map = {}
        new_map = _load_snapshot_file_map(slug, dst_env, new_id)
        diff = diff_file_maps(old_map, new_map,
                              source_label=f'active:{dst_env}/{(active or {}).get("id")}',
                              target_label=f'promoted:{src_env}/{release_id}')

        manifest = {
            'id': new_id,
            'env': dst_env,
            'tenant': tenant_name,
            'project': slug,
            'created_at': _now_iso(),
            'author': author_name,
            'notes': (notes or '').strip(),
            'parent_id': (active or {}).get('id'),
            'source_env': src_env,
            'source_release_id': release_id,
            'content_hash': source.get('content_hash'),
            'file_count': source.get('file_count'),
            'files': source.get('files') or [],
            'validation': source.get('validation') or {},
            'migration_state': target_migration_state,
            'migration_approval': {
                'required': bool(target_migration_state.get('pending')),
                'approved': bool(approve_migrations),
            },
            'diff_summary': {
                'totals': diff.get('totals') or {},
                'by_category': diff.get('by_category') or {},
                'has_changes': bool(diff.get('has_changes')),
            },
            'impact': {
                'pages_changed': [e['path'] for e in diff.get('pages', [])],
                'tables_changed': [e['path'] for e in diff.get('tables', [])],
                'permissions_changed': [e['path'] for e in diff.get('permissions', [])],
                'services_changed': [e['path'] for e in diff.get('services', [])],
                'navigation_changed': [e['path'] for e in diff.get('navigation', [])],
                'migrations_changed': [e['path'] for e in diff.get('entries', [])
                                       if e.get('category') == 'migrations'],
                'has_changes': diff.get('has_changes', False),
            },
        }
        _atomic_write_json(dest / 'manifest.json', manifest)
        pointer = _set_active_pointer(slug, dst_env, tenant_name, new_id,
                                      author=author_name, action='promote',
                                      notes=(notes or '').strip())
        audit = _append_audit(slug, {
            'action': 'promote',
            'source_env': src_env,
            'source_release_id': release_id,
            'env': dst_env,
            'tenant': tenant_name,
            'release_id': new_id,
            'parent_id': (active or {}).get('id'),
            'author': author_name,
            'content_hash': manifest.get('content_hash'),
            'notes': (notes or '').strip(),
        })
        return {
            'ok': True,
            'release': _release_summary(manifest),
            'pointer': pointer,
            'audit': audit,
            'diff': diff,
        }
