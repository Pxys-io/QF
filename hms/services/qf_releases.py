"""QF environment promotion, snapshots, diff/rollback and publish history.

A *draft workspace* is the editable project/app metadata on disk. Publishing
creates an immutable snapshot and atomically moves an environment pointer to it.
Runtimes resolve metadata through the active pointer, so draft edits do not
affect a published environment until publish.

State lives under ``<root>/.qf-releases/``:
  environments.yaml            named environments
  snapshots/<id>/manifest.json snapshot metadata
  snapshots/<id>/files/...     immutable metadata copy
  pointers/<env>.json          active snapshot pointer (global)
  pointers/<env>__<tenant>.json active snapshot pointer (tenant override)
  history.jsonl                append-only audit/publish/rollback log
"""
from __future__ import annotations

import difflib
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

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

DEFAULT_ENVIRONMENTS = ('dev', 'staging', 'prod')
RELEASES_DIRNAME = '.qf-releases'
SNAPSHOT_PARTS = (
    'app.yaml',
    'navigation.yaml',
    'pages',
    'qf/db',
    'qf/services',
)

class ReleaseError(Exception):
    """A release operation is invalid or blocked."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _slug(value: str) -> str:
    value = re.sub(r'[^a-z0-9._-]+', '-', (value or '').strip().lower()).strip('-')
    if not value or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,80}', value):
        raise ReleaseError(f'invalid name {value!r}')
    return value


def _root(root: str | Path) -> Path:
    path = Path(root).resolve()
    if not path.is_dir():
        raise ReleaseError(f'release root does not exist: {path}')
    return path


def releases_dir(root: str | Path) -> Path:
    return _root(root) / RELEASES_DIRNAME


def _ensure_dirs(root: Path) -> Path:
    base = root / RELEASES_DIRNAME
    (base / 'snapshots').mkdir(parents=True, exist_ok=True)
    (base / 'pointers').mkdir(parents=True, exist_ok=True)
    (base / 'locks').mkdir(parents=True, exist_ok=True)
    return base


def _read_yaml(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    data = yaml.load(path.read_text(encoding='utf-8'), Loader=_YAML_LOADER)
    return default if data is None else data


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2, sort_keys=False, ensure_ascii=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:
        raise ReleaseError(f'invalid JSON {path}: {exc}') from exc


def _lock_path(root: Path, name: str) -> Path:
    _ensure_dirs(root)
    return root / RELEASES_DIRNAME / 'locks' / f'{_slug(name)}.lock'


@contextmanager
def _locked(root: Path, name: str):
    path = _lock_path(root, name)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o666)
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------

def list_environments(root: str | Path) -> list[dict]:
    root = _root(root)
    base = root / RELEASES_DIRNAME
    data = _read_yaml(base / 'environments.yaml', None)
    envs = (data or {}).get('environments') if isinstance(data, dict) else None
    if not isinstance(envs, list) or not envs:
        envs = [{'name': name} for name in DEFAULT_ENVIRONMENTS]
    result = []
    seen = set()
    for item in envs:
        if isinstance(item, str):
            item = {'name': item}
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()
        if not name:
            continue
        name = _slug(name)
        if name in seen:
            continue
        seen.add(name)
        result.append({'name': name, 'label': item.get('label') or name,
                       'description': item.get('description') or ''})
    return result


def ensure_environment(root: str | Path, name: str) -> dict:
    root = _root(root)
    env_name = _slug(name)
    with _locked(root, 'envs'):
        envs = list_environments(root)
        if not any(e['name'] == env_name for e in envs):
            envs.append({'name': env_name, 'label': env_name, 'description': ''})
            _write_json_atomic(root / RELEASES_DIRNAME / 'environments.yaml.tmp', {'environments': envs})
            # write as yaml-friendly json? easier use yaml
            _write_yaml_atomic(root / RELEASES_DIRNAME / 'environments.yaml', {'environments': envs})
        return next(e for e in list_environments(root) if e['name'] == env_name)


def _write_yaml_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '.', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True, default_flow_style=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Snapshot file collection
# ---------------------------------------------------------------------------

def _iter_source_files(root: Path):
    for part in SNAPSHOT_PARTS:
        source = root / part
        if source.is_file():
            yield source, Path(part)
        elif source.is_dir():
            for path in sorted(source.rglob('*')):
                if path.is_file() and not path.name.endswith('.tmp'):
                    yield path, path.relative_to(root)


def _copy_snapshot_files(root: Path, dest: Path) -> list[dict]:
    manifest_files = []
    for source, rel in _iter_source_files(root):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        data = source.read_bytes()
        manifest_files.append({
            'path': rel.as_posix(),
            'sha256': hashlib.sha256(data).hexdigest(),
            'size': len(data),
        })
    return manifest_files


def _snapshot_content_hash(files: list[dict]) -> str:
    h = hashlib.sha256()
    for item in sorted(files, key=lambda x: x['path']):
        h.update(item['path'].encode('utf-8'))
        h.update(b'\0')
        h.update(item['sha256'].encode('utf-8'))
        h.update(b'\0')
    return h.hexdigest()


def _snapshot_dir(root: Path, snapshot_id: str) -> Path:
    sid = _slug(snapshot_id)
    path = (root / RELEASES_DIRNAME / 'snapshots' / sid).resolve()
    base = (root / RELEASES_DIRNAME / 'snapshots').resolve()
    if base not in path.parents:
        raise ReleaseError('invalid snapshot id')
    return path


def _load_snapshot(root: Path, snapshot_id: str) -> dict:
    meta = _read_json(_snapshot_dir(root, snapshot_id) / 'manifest.json', None)
    if not isinstance(meta, dict):
        raise ReleaseError(f'snapshot not found: {snapshot_id}')
    return meta


def list_snapshots(root: str | Path, environment: str | None = None,
                   tenant: str | None = None, limit: int = 100) -> list[dict]:
    root = _root(root)
    base = root / RELEASES_DIRNAME / 'snapshots'
    if not base.is_dir():
        return []
    items = []
    for path in base.iterdir():
        if not path.is_dir():
            continue
        meta = _read_json(path / 'manifest.json', None)
        if not isinstance(meta, dict):
            continue
        if environment and meta.get('environment') != environment:
            continue
        if tenant is not None and str(meta.get('tenant') or '') != str(tenant):
            continue
        items.append(meta)
    items.sort(key=lambda x: x.get('created_at') or '', reverse=True)
    return items[:max(1, limit)]


# ---------------------------------------------------------------------------
# Pointers / active snapshot resolution
# ---------------------------------------------------------------------------

def _pointer_name(environment: str, tenant: str | None = None) -> str:
    env = _slug(environment)
    if tenant:
        return f'{env}__{_slug(str(tenant))}'
    return env


def _pointer_path(root: Path, environment: str, tenant: str | None = None) -> Path:
    return root / RELEASES_DIRNAME / 'pointers' / f'{_pointer_name(environment, tenant)}.json'


def read_pointer(root: str | Path, environment: str, tenant: str | None = None) -> dict | None:
    root = _root(root)
    ptr = _read_json(_pointer_path(root, environment, tenant), None)
    if isinstance(ptr, dict) and ptr.get('snapshot_id'):
        ptr = dict(ptr)
        ptr['environment'] = _slug(environment)
        ptr['tenant'] = tenant or None
        ptr['scope'] = 'tenant' if tenant else 'environment'
        return ptr
    return None


def active_snapshot(root: str | Path, environment: str, tenant: str | None = None) -> dict | None:
    root = _root(root)
    ptr = read_pointer(root, environment, tenant)
    if ptr is None and tenant:
        ptr = read_pointer(root, environment, None)
    if ptr is None:
        return None
    snap = _load_snapshot(root, str(ptr['snapshot_id']))
    snap = dict(snap)
    snap['pointer'] = ptr
    return snap


def active_snapshot_dir(root: str | Path, environment: str, tenant: str | None = None) -> Path | None:
    root = _root(root)
    snap = active_snapshot(root, environment, tenant)
    if not snap:
        return None
    files_dir = _snapshot_dir(root, str(snap['id'])) / 'files'
    return files_dir if files_dir.is_dir() else None


def resolve_root(root: str | Path, environment: str | None = None, tenant: str | None = None) -> Path:
    """Return the active snapshot files root for env/tenant, else the draft root."""
    base = _root(root)
    env = (environment or os.environ.get('QF_ENV') or '').strip()
    ten = (tenant if tenant is not None else os.environ.get('QF_TENANT')) or None
    if not env:
        return base
    snap_dir = active_snapshot_dir(base, env, ten)
    return snap_dir or base


def resolve_project_paths(project_root: str | Path, environment: str | None = None,
                          tenant: str | None = None) -> dict[str, Path]:
    """Resolve effective project paths for runtime/builder reads."""
    base = _root(project_root)
    effective = resolve_root(base, environment, tenant)
    # snapshot mirrors project root layout
    return {
        'root': effective,
        'app_dir': effective,
        'pages_dir': effective / 'pages',
        'db_dir': effective / 'qf' / 'db',
        'services_dir': effective / 'qf' / 'services',
        'draft_root': base,
        'is_snapshot': effective != base,
    }


# ---------------------------------------------------------------------------
# History / audit
# ---------------------------------------------------------------------------

def _history_path(root: Path) -> Path:
    return root / RELEASES_DIRNAME / 'history.jsonl'


def append_history(root: Path, event: dict) -> dict:
    _ensure_dirs(root)
    entry = {'ts': _utcnow(), **event}
    path = _history_path(root)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
    return entry


def list_history(root: str | Path, environment: str | None = None, limit: int = 100) -> list[dict]:
    root = _root(root)
    path = _history_path(root)
    if not path.is_file():
        return []
    lines = path.read_text(encoding='utf-8').splitlines()
    items = []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if environment and item.get('environment') != environment:
            continue
        items.append(item)
        if len(items) >= limit:
            break
    return items


# ---------------------------------------------------------------------------
# Diff / impact
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except Exception:
        return ''


def _yaml_data(path: Path) -> Any:
    return _read_yaml(path, None)


def _classify_path(rel: str) -> str:
    if rel.startswith('pages/'):
        return 'page'
    if rel.startswith('qf/db/tables/'):
        return 'table'
    if rel.startswith('qf/db/permissions/'):
        return 'permission'
    if rel.startswith('qf/db/migrations/'):
        return 'migration'
    if rel.startswith('qf/db/relations/'):
        return 'relation'
    if rel.startswith('qf/services/'):
        return 'service'
    if rel == 'navigation.yaml' or rel.endswith('/navigation.yaml'):
        return 'navigation'
    if rel == 'app.yaml' or rel.endswith('/app.yaml'):
        return 'app'
    if rel.startswith('qf/db/'):
        return 'schema'
    return 'other'


def _top_level_changes(old: Any, new: Any) -> dict:
    if isinstance(old, dict) and isinstance(new, dict):
        old_keys = set(old.keys())
        new_keys = set(new.keys())
        changed = sorted(k for k in (old_keys & new_keys) if old.get(k) != new.get(k))
        return {'added': sorted(new_keys - old_keys), 'removed': sorted(old_keys - new_keys),
                'changed': changed}
    return {'added': [], 'removed': [], 'changed': [] if old == new else ['value']}


def _semantic_details(kind: str, old: Any, new: Any) -> dict:
    details = {'kind': kind, **_top_level_changes(old, new)}
    if kind == 'page':
        for section in ('views', 'queries', 'commands', 'actions', 'exports'):
            o = (old or {}).get(section) or {}
            n = (new or {}).get(section) or {}
            if isinstance(o, dict) and isinstance(n, dict):
                details[section] = _top_level_changes(o, n)
        o_tabs = (((old or {}).get('page') or {}).get('tabs') or [])
        n_tabs = (((new or {}).get('page') or {}).get('tabs') or [])
        details['tabs_changed'] = o_tabs != n_tabs
    if kind == 'table':
        o = (old or {}).get('tables') or {}
        n = (new or {}).get('tables') or {}
        if isinstance(o, dict) and isinstance(n, dict):
            details['tables'] = _top_level_changes(o, n)
    if kind == 'permission':
        for section in ('tables', 'rules', 'fields'):
            o = (old or {}).get(section) or {}
            n = (new or {}).get(section) or {}
            if isinstance(o, dict) and isinstance(n, dict):
                details[section] = _top_level_changes(o, n)
    return details


def _collect_files(root: Path) -> dict[str, Path]:
    return {rel.as_posix(): src for src, rel in _iter_source_files(root)}


def diff_roots(old_root: str | Path | None, new_root: str | Path, *, context_lines: int = 3) -> dict:
    old_base = _root(old_root) if old_root else None
    new_base = _root(new_root)
    old_files = _collect_files(old_base) if old_base else {}
    new_files = _collect_files(new_base)
    all_paths = sorted(set(old_files) | set(new_files))
    changes = []
    summary = {'added': 0, 'removed': 0, 'modified': 0, 'unchanged': 0}
    impact = {'pages': [], 'tables': [], 'permissions': [], 'services': [], 'navigation': False,
              'app': False, 'migrations': [], 'other': []}
    for rel in all_paths:
        o = old_files.get(rel)
        n = new_files.get(rel)
        old_text = _read_text(o) if o else ''
        new_text = _read_text(n) if n else ''
        if o and not n:
            status = 'removed'
        elif n and not o:
            status = 'added'
        elif old_text == new_text:
            summary['unchanged'] += 1
            continue
        else:
            status = 'modified'
        summary[status] += 1
        kind = _classify_path(rel)
        old_data = _yaml_data(o) if o and rel.endswith(('.yaml', '.yml')) else None
        new_data = _yaml_data(n) if n and rel.endswith(('.yaml', '.yml')) else None
        text_diff = '\n'.join(difflib.unified_diff(
            old_text.splitlines(), new_text.splitlines(),
            fromfile=f'a/{rel}', tofile=f'b/{rel}', lineterm='', n=context_lines))
        entry = {
            'path': rel,
            'kind': kind,
            'status': status,
            'old_sha256': hashlib.sha256(old_text.encode('utf-8')).hexdigest() if o else None,
            'new_sha256': hashlib.sha256(new_text.encode('utf-8')).hexdigest() if n else None,
            'diff': text_diff,
            'semantic': _semantic_details(kind, old_data, new_data),
        }
        changes.append(entry)
        # impact
        name = Path(rel).name
        if kind == 'page':
            page_key = ((new_data or old_data) or {}).get('key') or name
            impact['pages'].append({'path': rel, 'page': page_key, 'status': status})
        elif kind == 'table':
            impact['tables'].append({'path': rel, 'status': status,
                                     'tables': entry['semantic'].get('tables', {})})
        elif kind == 'permission':
            impact['permissions'].append({'path': rel, 'status': status})
        elif kind == 'service':
            impact['services'].append({'path': rel, 'status': status})
        elif kind == 'navigation':
            impact['navigation'] = True
        elif kind == 'app':
            impact['app'] = True
        elif kind == 'migration':
            impact['migrations'].append({'path': rel, 'status': status})
        else:
            impact['other'].append({'path': rel, 'status': status})
    return {
        'old_root': str(old_base) if old_base else None,
        'new_root': str(new_base),
        'summary': summary,
        'impact': impact,
        'changes': changes,
        'has_changes': any(summary[k] for k in ('added', 'removed', 'modified')),
    }


# ---------------------------------------------------------------------------
# Validation / migration gate
# ---------------------------------------------------------------------------

def _migration_state(db_dir: Path, db_path: Path | None = None) -> dict:
    """Return migration status; never ignores failed migrations."""
    result = {'ok': True, 'applied': [], 'pending': [], 'failed': [], 'error': None}
    migrations_dir = db_dir / 'migrations' if (db_dir / 'migrations').is_dir() else db_dir
    if not migrations_dir.is_dir():
        return result
    # No migration specs at all is fine (nothing to gate).
    specs_files = list(migrations_dir.glob('*.yaml')) + list(migrations_dir.glob('*.yml'))
    if not specs_files:
        return result
    try:
        from hms.services.qf_migrations import load_migrations, status as migration_status
    except Exception as exc:
        result['ok'] = False
        result['error'] = f'migration engine unavailable: {exc}'
        return result
    # Always validate definitions (catches duplicate ids / bad specs)
    try:
        specs = load_migrations(migrations_dir)
    except Exception as exc:
        result['ok'] = False
        result['error'] = str(exc)
        return result
    if db_path is None or not Path(db_path).exists():
        # No DB to compare against: pending migrations cannot be proven applied.
        result['pending'] = [s.id for s in specs]
        result['pending_unchecked'] = True
        if result['pending']:
            result['ok'] = False
            result['error'] = f"pending migrations (no database to verify): {result['pending']}"
        return result
    try:
        from sqlalchemy import create_engine
        engine = create_engine(f'sqlite:///{Path(db_path)}')
        try:
            report = migration_status(engine, migrations_dir)
        finally:
            engine.dispose()
        applied = list(report.get('applied') or [])
        pending = list(report.get('pending') or [])
        failed = list(report.get('failed') or [])
        result['applied'] = applied
        result['pending'] = pending
        result['failed'] = failed
        if failed:
            result['ok'] = False
            result['error'] = f"failed migrations present: {failed}"
        elif pending:
            # pending migrations are a publish blocker unless explicitly approved
            result['ok'] = False
            result['error'] = f"pending migrations: {pending}"
        return result
    except Exception as exc:
        result['ok'] = False
        result['error'] = str(exc)
        return result


def validate_for_publish(root: str | Path, *, project_slug: str | None = None,
                         db_path: Path | None = None,
                         approve_migrations: bool = False) -> dict:
    root = _root(root)
    errors = []
    warnings = []
    details = {}

    # Structural/semantic validation
    if project_slug:
        try:
            from hms.services import qf_builder
            report = qf_builder.validate_project(project_slug)
            details['project_validation'] = report
            if not report.get('ok'):
                for err in report.get('errors') or []:
                    errors.append(f'validation: {err}')
            for warn in report.get('warnings') or []:
                warnings.append(f'validation: {warn}')
        except Exception as exc:
            errors.append(f'validation: {exc}')
    else:
        # Generic checks: YAML parse for known files
        for src, rel in _iter_source_files(root):
            if src.suffix in ('.yaml', '.yml'):
                try:
                    _read_yaml(src)
                except Exception as exc:
                    errors.append(f'{rel.as_posix()}: invalid YAML: {exc}')
        details['project_validation'] = {'ok': not errors, 'errors': list(errors), 'warnings': []}

    # Migration gate
    db_dir = root / 'qf' / 'db'
    mig = _migration_state(db_dir, db_path=db_path)
    details['migrations'] = mig
    if mig.get('error'):
        if approve_migrations and mig.get('pending') and not mig.get('failed') and not str(mig.get('error', '')).startswith('failed migrations'):
            # Only pending (no failures) can be approved through.
            warnings.append(f"migrations approved despite pending: {mig.get('pending')}")
        else:
            errors.append(f'migrations: {mig["error"]}')
    elif mig.get('pending') and not approve_migrations and not mig.get('pending_unchecked'):
        errors.append(f'migrations: pending migrations require approval: {mig["pending"]}')
    elif mig.get('pending') and mig.get('pending_unchecked'):
        warnings.append(f"migrations not checked against a database: {mig.get('pending')}")

    return {'ok': not errors, 'errors': errors, 'warnings': warnings, 'details': details}


def _next_snapshot_id(root: Path, environment: str) -> str:
    env = _slug(environment)
    ts = datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
    base = f'{env}-{ts}'
    candidate = base
    n = 1
    while (_snapshot_dir(root, candidate) / 'manifest.json').exists():
        n += 1
        candidate = f'{base}-{n}'
    return candidate


def publish(root: str | Path, *, environment: str, tenant: str | None = None,
            actor: str | None = None, release_notes: str = '',
            project_slug: str | None = None, db_path: Path | None = None,
            approve_migrations: bool = False) -> dict:
    root = _root(root)
    env = _slug(environment)
    tenant_slug = _slug(str(tenant)) if tenant else None
    with _locked(root, f'publish-{env}'):
        ensure_environment(root, env)
        validation = validate_for_publish(root, project_slug=project_slug, db_path=db_path,
                                          approve_migrations=approve_migrations)
        if not validation['ok']:
            append_history(root, {
                'action': 'publish_blocked',
                'environment': env,
                'tenant': tenant_slug,
                'actor': actor,
                'errors': validation['errors'],
            })
            raise ReleaseError('publish blocked: ' + '; '.join(validation['errors']))

        previous = active_snapshot(root, env, tenant_slug)
        snap_id = _next_snapshot_id(root, env)
        snap_dir = _snapshot_dir(root, snap_id)
        files_dir = snap_dir / 'files'
        files_dir.mkdir(parents=True, exist_ok=False)
        files = _copy_snapshot_files(root, files_dir)
        content_hash = _snapshot_content_hash(files)
        # diff vs previous
        if previous:
            prev_dir = _snapshot_dir(root, str(previous['id'])) / 'files'
            diff = diff_roots(prev_dir, files_dir)
        else:
            diff = diff_roots(None, files_dir)
        manifest = {
            'id': snap_id,
            'environment': env,
            'tenant': tenant_slug,
            'created_at': _utcnow(),
            'author': actor or os.environ.get('USER') or 'unknown',
            'parent_snapshot_id': (previous or {}).get('id'),
            'content_hash': content_hash,
            'release_notes': release_notes or '',
            'file_count': len(files),
            'files': files,
            'diff_summary': diff.get('summary'),
            'impact': diff.get('impact'),
            'validation': {'ok': True, 'warnings': validation.get('warnings', [])},
        }
        _write_json_atomic(snap_dir / 'manifest.json', manifest)

        pointer = {
            'environment': env,
            'tenant': tenant_slug,
            'snapshot_id': snap_id,
            'content_hash': content_hash,
            'published_at': manifest['created_at'],
            'author': manifest['author'],
            'release_notes': release_notes or '',
        }
        _write_json_atomic(_pointer_path(root, env, tenant_slug), pointer)

        append_history(root, {
            'action': 'publish',
            'environment': env,
            'tenant': tenant_slug,
            'actor': manifest['author'],
            'snapshot_id': snap_id,
            'parent_snapshot_id': manifest['parent_snapshot_id'],
            'content_hash': content_hash,
            'release_notes': release_notes or '',
            'diff_summary': diff.get('summary'),
        })
        return {'snapshot': manifest, 'pointer': pointer, 'diff': diff, 'validation': validation}


def rollback(root: str | Path, *, environment: str, snapshot_id: str,
             tenant: str | None = None, actor: str | None = None,
             release_notes: str = '') -> dict:
    root = _root(root)
    env = _slug(environment)
    tenant_slug = _slug(str(tenant)) if tenant else None
    with _locked(root, f'publish-{env}'):
        snap = _load_snapshot(root, snapshot_id)
        if snap.get('environment') != env:
            # Allow rollback to any snapshot from same env; be strict.
            raise ReleaseError(f'snapshot {snapshot_id} does not belong to environment {env}')
        if tenant_slug and snap.get('tenant') and snap.get('tenant') != tenant_slug:
            raise ReleaseError(f'snapshot {snapshot_id} is for tenant {snap.get("tenant")}, not {tenant_slug}')
        pointer = {
            'environment': env,
            'tenant': tenant_slug,
            'snapshot_id': snap['id'],
            'content_hash': snap.get('content_hash'),
            'published_at': _utcnow(),
            'author': actor or os.environ.get('USER') or 'unknown',
            'release_notes': release_notes or f'Rollback to {snap["id"]}',
            'rolled_back_from': (read_pointer(root, env, tenant_slug) or {}).get('snapshot_id'),
        }
        _write_json_atomic(_pointer_path(root, env, tenant_slug), pointer)
        append_history(root, {
            'action': 'rollback',
            'environment': env,
            'tenant': tenant_slug,
            'actor': pointer['author'],
            'snapshot_id': snap['id'],
            'rolled_back_from': pointer.get('rolled_back_from'),
            'release_notes': pointer['release_notes'],
        })
        return {'snapshot': snap, 'pointer': pointer}


def snapshot_diff(root: str | Path, *, environment: str, snapshot_id: str,
                  against: str | None = None, tenant: str | None = None) -> dict:
    root = _root(root)
    snap = _load_snapshot(root, snapshot_id)
    new_dir = _snapshot_dir(root, snap['id']) / 'files'
    if against:
        old_dir = _snapshot_dir(root, against) / 'files'
    elif snap.get('parent_snapshot_id'):
        old_dir = _snapshot_dir(root, str(snap['parent_snapshot_id'])) / 'files'
    else:
        old_dir = None
    return {'snapshot': snap, 'against': against or snap.get('parent_snapshot_id'),
            'diff': diff_roots(old_dir, new_dir)}


def draft_diff(root: str | Path, *, environment: str, tenant: str | None = None) -> dict:
    """Diff draft workspace against the active published snapshot for env/tenant."""
    root = _root(root)
    active = active_snapshot(root, environment, tenant)
    old_dir = _snapshot_dir(root, str(active['id'])) / 'files' if active else None
    return {'environment': _slug(environment), 'tenant': tenant,
            'active_snapshot': active,
            'diff': diff_roots(old_dir, root)}
