"""QF release / environment promotion engine.

Stores immutable metadata snapshots per named environment (and optional tenant),
computes diffs, validates publish gates, and swaps active pointers atomically.
Runtime loaders resolve the active snapshot through this module so published
environments serve released metadata while draft workspaces remain editable.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

DEFAULT_ENVIRONMENTS = ('dev', 'staging', 'prod')
RELEASES_DIRNAME = 'releases'
SNAPSHOTS_DIRNAME = 'snapshots'
POINTERS_FILE = 'pointers.json'
ENVS_FILE = 'environments.json'
AUDIT_FILE = 'audit.jsonl'
LOCK_FILE = '.publish.lock'

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class ReleaseError(Exception):
    """A release operation is invalid or blocked."""


def _utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _root(path: str | Path) -> Path:
    return Path(path).resolve()


def _releases_dir(root: Path) -> Path:
    return root / RELEASES_DIRNAME


def _snapshots_dir(root: Path) -> Path:
    return _releases_dir(root) / SNAPSHOTS_DIRNAME


def _pointers_path(root: Path) -> Path:
    return _releases_dir(root) / POINTERS_FILE


def _envs_path(root: Path) -> Path:
    return _releases_dir(root) / ENVS_FILE


def _audit_path(root: Path) -> Path:
    return _releases_dir(root) / AUDIT_FILE


def _lock_path(root: Path) -> Path:
    return _releases_dir(root) / LOCK_FILE


def _process_lock(root: Path) -> threading.Lock:
    key = str(root)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


@contextmanager
def _publish_lock(root: Path, timeout: float = 10.0):
    lock = _process_lock(root)
    acquired = lock.acquire(timeout=timeout)
    if not acquired:
        raise ReleaseError('Another publish/rollback is in progress for this project.')
    path = _lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = None
    deadline = time.time() + timeout
    try:
        import fcntl
        fd = open(path, 'a+', encoding='utf-8')
        while True:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    raise ReleaseError('Another publish/rollback is in progress for this project.')
                time.sleep(0.05)
        yield
    finally:
        try:
            if fd is not None:
                import fcntl
                fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
                fd.close()
        finally:
            lock.release()


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return copy.deepcopy(default)
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseError(f'{path.name}: invalid JSON: {exc}') from exc


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n',
                   encoding='utf-8')
    tmp.replace(path)


def _append_audit(root: Path, record: dict) -> None:
    path = _audit_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + '\n')


# ---------------------------------------------------------------------------
# Environments and pointers
# ---------------------------------------------------------------------------

def ensure_environments(root: str | Path) -> list[dict]:
    root = _root(root)
    path = _envs_path(root)
    data = _read_json(path, None)
    if not isinstance(data, dict) or not isinstance(data.get('environments'), list):
        data = {'environments': [
            {'name': name, 'description': f'{name.title()} environment',
             'protected': name == 'prod'}
            for name in DEFAULT_ENVIRONMENTS
        ]}
        _write_json_atomic(path, data)
    envs = []
    seen = set()
    for item in data.get('environments') or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        envs.append({
            'name': name,
            'description': str(item.get('description') or ''),
            'protected': bool(item.get('protected', name == 'prod')),
        })
    if not envs:
        envs = [{'name': n, 'description': f'{n.title()} environment',
                 'protected': n == 'prod'} for n in DEFAULT_ENVIRONMENTS]
        _write_json_atomic(path, {'environments': envs})
    return envs


def list_environments(root: str | Path) -> list[dict]:
    return ensure_environments(root)


def environment_names(root: str | Path) -> set[str]:
    return {env['name'] for env in ensure_environments(root)}


def add_environment(root: str | Path, name: str, description: str = '',
                    protected: bool = False) -> dict:
    root = _root(root)
    name = str(name or '').strip().lower()
    if not name or not name.replace('-', '').replace('_', '').isalnum():
        raise ReleaseError(f'invalid environment name {name!r}')
    envs = ensure_environments(root)
    if any(env['name'] == name for env in envs):
        raise ReleaseError(f'environment {name!r} already exists')
    record = {'name': name, 'description': description.strip(), 'protected': bool(protected)}
    envs.append(record)
    _write_json_atomic(_envs_path(root), {'environments': envs})
    _append_audit(root, {'ts': _utcnow(), 'action': 'environment.create',
                         'environment': name, 'description': record['description']})
    return record


def _load_pointers(root: Path) -> dict:
    data = _read_json(_pointers_path(root), {'version': 1, 'environments': {}})
    if not isinstance(data, dict):
        data = {'version': 1, 'environments': {}}
    envs = data.get('environments')
    if not isinstance(envs, dict):
        envs = {}
    data['version'] = 1
    data['environments'] = envs
    return data


def _save_pointers(root: Path, data: dict) -> None:
    _write_json_atomic(_pointers_path(root), data)


def _norm_tenant(tenant: str | None) -> str:
    value = str(tenant or '*').strip()
    return value or '*'


def get_pointer(root: str | Path, env: str, tenant: str | None = '*') -> dict | None:
    root = _root(root)
    env = str(env or '').strip().lower()
    tenant = _norm_tenant(tenant)
    pointers = _load_pointers(root)
    env_map = pointers['environments'].get(env)
    if not isinstance(env_map, dict):
        return None
    value = env_map.get(tenant)
    if isinstance(value, dict) and value.get('release_id'):
        return dict(value)
    # tenant fallback to wildcard
    if tenant != '*':
        wildcard = env_map.get('*')
        if isinstance(wildcard, dict) and wildcard.get('release_id'):
            result = dict(wildcard)
            result['inherited_from'] = '*'
            return result
    return None


def set_pointer(root: str | Path, env: str, release_id: str, *,
                tenant: str | None = '*', author: str = '',
                action: str = 'publish', note: str = '') -> dict:
    root = _root(root)
    env = str(env or '').strip().lower()
    if env not in environment_names(root):
        raise ReleaseError(f'unknown environment {env!r}')
    tenant = _norm_tenant(tenant)
    pointers = _load_pointers(root)
    env_map = pointers['environments'].setdefault(env, {})
    if not isinstance(env_map, dict):
        env_map = {}
        pointers['environments'][env] = env_map
    record = {
        'release_id': release_id,
        'tenant': tenant,
        'updated_at': _utcnow(),
        'updated_by': author or '',
        'action': action,
        'note': note or '',
    }
    env_map[tenant] = record
    _save_pointers(root, pointers)
    return record


# ---------------------------------------------------------------------------
# Snapshot capture / metadata
# ---------------------------------------------------------------------------

def _governed_files(root: Path) -> list[Path]:
    """Files that form a publishable QF metadata snapshot."""
    files: list[Path] = []
    # Builder project layout
    pages = root / 'pages'
    if pages.is_dir():
        files.extend(p for p in pages.rglob('*') if p.is_file())
    # Main app layout
    hms_pages = root / 'hms' / 'pages' / 'definitions'
    if hms_pages.is_dir():
        files.extend(p for p in hms_pages.rglob('*') if p.is_file())
    for name in ('app.yaml', 'navigation.yaml'):
        p = root / name
        if p.is_file():
            files.append(p)
    qf = root / 'qf'
    if qf.is_dir():
        for p in qf.rglob('*'):
            if not p.is_file():
                continue
            # Never snapshot runtime DBs/caches/releases themselves.
            rel = p.relative_to(root).as_posix()
            if rel.startswith('releases/'):
                continue
            if p.suffix in ('.db', '.sqlite', '.sqlite3', '.pyc'):
                continue
            if '__pycache__' in p.parts:
                continue
            files.append(p)
    # dedupe while preserving stable ordering
    seen = set()
    result = []
    for p in sorted(files):
        rp = p.resolve()
        if rp in seen:
            continue
        seen.add(rp)
        result.append(p)
    return result


def _snapshot_relpath(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _hash_files(root: Path, files: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in files:
        rel = _snapshot_relpath(root, path).encode('utf-8')
        digest.update(rel)
        digest.update(b'\0')
        digest.update(path.read_bytes())
        digest.update(b'\0')
    return digest.hexdigest()


def _release_id(env: str, content_hash: str) -> str:
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return f'{env}-{stamp}-{content_hash[:10]}'


def _manifest_path(snapshot_dir: Path) -> Path:
    return snapshot_dir / 'release.json'


def _load_manifest(snapshot_dir: Path) -> dict:
    data = _read_json(_manifest_path(snapshot_dir), {})
    if not isinstance(data, dict):
        raise ReleaseError(f'Invalid release manifest: {snapshot_dir}')
    return data


def _snapshot_files(snapshot_dir: Path) -> list[Path]:
    manifest = _load_manifest(snapshot_dir)
    files = manifest.get('files')
    if isinstance(files, list) and files:
        result = []
        for rel in files:
            p = snapshot_dir / str(rel)
            if p.is_file():
                result.append(p)
        return result
    # fallback: scan
    result = []
    for p in sorted(snapshot_dir.rglob('*')):
        if p.is_file() and p.name != 'release.json':
            result.append(p)
    return result


def capture_snapshot(root: str | Path, env: str, *, tenant: str | None = '*',
                     author: str = '', note: str = '', parent_id: str | None = None,
                     source: str = 'workspace') -> dict:
    root = _root(root)
    env = str(env or '').strip().lower()
    if env not in environment_names(root):
        raise ReleaseError(f'unknown environment {env!r}')
    tenant = _norm_tenant(tenant)
    files = _governed_files(root)
    content_hash = _hash_files(root, files)
    release_id = _release_id(env, content_hash)
    snap_dir = _snapshots_dir(root) / release_id
    if snap_dir.exists():
        # identical timestamp collision extremely unlikely; make unique
        release_id = release_id + '-' + os.urandom(2).hex()
        snap_dir = _snapshots_dir(root) / release_id
    snap_dir.mkdir(parents=True, exist_ok=False)

    copied = []
    for src in files:
        rel = _snapshot_relpath(root, src)
        dest = snap_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(rel)

    manifest = {
        'id': release_id,
        'env': env,
        'tenant': tenant,
        'content_hash': content_hash,
        'author': author or '',
        'note': note or '',
        'created_at': _utcnow(),
        'parent_id': parent_id,
        'source': source,
        'file_count': len(copied),
        'files': copied,
    }
    _write_json_atomic(_manifest_path(snap_dir), manifest)
    _append_audit(root, {
        'ts': manifest['created_at'], 'action': 'snapshot.capture',
        'release_id': release_id, 'env': env, 'tenant': tenant,
        'author': author or '', 'content_hash': content_hash,
        'file_count': len(copied), 'parent_id': parent_id, 'note': note or '',
    })
    return manifest


def list_snapshots(root: str | Path, env: str | None = None,
                   tenant: str | None = None) -> list[dict]:
    root = _root(root)
    snaps = _snapshots_dir(root)
    if not snaps.is_dir():
        return []
    items = []
    for child in sorted(snaps.iterdir()):
        if not child.is_dir():
            continue
        manifest = _load_manifest(child)
        if env and manifest.get('env') != env:
            continue
        if tenant is not None and manifest.get('tenant') != _norm_tenant(tenant):
            continue
        items.append(manifest)
    items.sort(key=lambda item: item.get('created_at') or '', reverse=True)
    return items


def get_snapshot(root: str | Path, release_id: str) -> dict:
    root = _root(root)
    snap_dir = _snapshots_dir(root) / release_id
    if not snap_dir.is_dir():
        raise ReleaseError(f'unknown release {release_id!r}')
    return _load_manifest(snap_dir)


def snapshot_dir(root: str | Path, release_id: str) -> Path:
    root = _root(root)
    snap = _snapshots_dir(root) / release_id
    if not snap.is_dir():
        raise ReleaseError(f'unknown release {release_id!r}')
    return snap


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------

def _load_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except OSError:
        return ''


def _yaml_docs(path: Path) -> Any:
    text = _load_text(path)
    if not text.strip():
        return None
    try:
        return yaml.load(text, Loader=_YAML_LOADER)
    except Exception:
        return text


def _summarize_yaml_change(rel: str, before: Any, after: Any) -> list[str]:
    changes: list[str] = []
    if not rel.endswith(('.yaml', '.yml')):
        return changes
    if isinstance(before, dict) and isinstance(after, dict):
        # page-level summary
        if 'page' in after or 'page' in before:
            btabs = {t.get('key') for t in ((before.get('page') or {}).get('tabs') or []) if isinstance(t, dict)}
            atabs = {t.get('key') for t in ((after.get('page') or {}).get('tabs') or []) if isinstance(t, dict)}
            for k in sorted(atabs - btabs):
                changes.append(f'page tab added: {k}')
            for k in sorted(btabs - atabs):
                changes.append(f'page tab removed: {k}')
            bviews = set((before.get('views') or {}).keys())
            aviews = set((after.get('views') or {}).keys())
            for k in sorted(aviews - bviews):
                changes.append(f'view added: {k}')
            for k in sorted(bviews - aviews):
                changes.append(f'view removed: {k}')
            bq = set((before.get('queries') or {}).keys())
            aq = set((after.get('queries') or {}).keys())
            for k in sorted(aq - bq):
                changes.append(f'query added: {k}')
            for k in sorted(bq - aq):
                changes.append(f'query removed: {k}')
            bc = set((before.get('commands') or {}).keys())
            ac = set((after.get('commands') or {}).keys())
            for k in sorted(ac - bc):
                changes.append(f'command added: {k}')
            for k in sorted(bc - ac):
                changes.append(f'command removed: {k}')
        # db tables
        if 'tables' in after or 'tables' in before:
            bt = set((before.get('tables') or {}).keys())
            at = set((after.get('tables') or {}).keys())
            for k in sorted(at - bt):
                changes.append(f'table added: {k}')
            for k in sorted(bt - at):
                changes.append(f'table removed: {k}')
        # navigation
        if 'navigation' in after or 'navigation' in before:
            changes.append('navigation changed')
        # permissions
        if 'crud' in after or 'crud' in before or 'rules' in after or 'rules' in before:
            changes.append('permissions/rules changed')
    return changes


def _collect_snapshot_map(root: Path, files: list[Path]) -> dict[str, Path]:
    return {_snapshot_relpath(root, p): p for p in files}


def diff_snapshot_maps(before: dict[str, str], after: dict[str, str],
                       *, before_label: str = 'before', after_label: str = 'after',
                       before_docs: dict[str, Any] | None = None,
                       after_docs: dict[str, Any] | None = None) -> dict:
    before_docs = before_docs or {}
    after_docs = after_docs or {}
    before_keys = set(before.keys())
    after_keys = set(after.keys())
    added = sorted(after_keys - before_keys)
    removed = sorted(before_keys - after_keys)
    changed = []
    unchanged = []
    for rel in sorted(before_keys & after_keys):
        if before[rel] != after[rel]:
            detail = {
                'path': rel,
                'kind': 'changed',
            }
            bdoc = before_docs.get(rel)
            adoc = after_docs.get(rel)
            summary = _summarize_yaml_change(rel, bdoc, adoc)
            if summary:
                detail['summary'] = summary
            changed.append(detail)
        else:
            unchanged.append(rel)
    return {
        'before': before_label,
        'after': after_label,
        'added': added,
        'removed': removed,
        'changed': changed,
        'unchanged_count': len(unchanged),
        'has_changes': bool(added or removed or changed),
        'counts': {
            'added': len(added),
            'removed': len(removed),
            'changed': len(changed),
            'unchanged': len(unchanged),
        },
    }


def _read_snapshot_texts(root: Path, files: list[Path]) -> dict[str, str]:
    return {_snapshot_relpath(root, p): _load_text(p) for p in files}


def _read_snapshot_docs(root: Path, files: list[Path]) -> dict[str, Any]:
    docs = {}
    for p in files:
        rel = _snapshot_relpath(root, p)
        if rel.endswith(('.yaml', '.yml')):
            docs[rel] = _yaml_docs(p)
    return docs


def diff_workspace_against_release(root: str | Path, release_id: str | None = None) -> dict:
    root = _root(root)
    current_files = _governed_files(root)
    current_texts = _read_snapshot_texts(root, current_files)
    current_docs = _read_snapshot_docs(root, current_files)
    if release_id:
        snap = snapshot_dir(root, release_id)
        snap_files = [p for p in snap.rglob('*') if p.is_file() and p.name != 'release.json']
        before_texts = {_snapshot_relpath(snap, p): _load_text(p) for p in snap_files}
        before_docs = {}
        for p in snap_files:
            rel = _snapshot_relpath(snap, p)
            if rel.endswith(('.yaml', '.yml')):
                before_docs[rel] = _yaml_docs(p)
        label = release_id
    else:
        before_texts = {}
        before_docs = {}
        label = '<empty>'
    report = diff_snapshot_maps(before_texts, current_texts,
                                before_label=label, after_label='workspace',
                                before_docs=before_docs, after_docs=current_docs)
    report['impact'] = _impact_from_diff(report)
    return report


def diff_releases(root: str | Path, before_id: str, after_id: str) -> dict:
    root = _root(root)
    before_dir = snapshot_dir(root, before_id)
    after_dir = snapshot_dir(root, after_id)
    before_files = [p for p in before_dir.rglob('*') if p.is_file() and p.name != 'release.json']
    after_files = [p for p in after_dir.rglob('*') if p.is_file() and p.name != 'release.json']
    before_texts = {_snapshot_relpath(before_dir, p): _load_text(p) for p in before_files}
    after_texts = {_snapshot_relpath(after_dir, p): _load_text(p) for p in after_files}
    before_docs = {rel: _yaml_docs(before_dir / rel) for rel in before_texts if rel.endswith(('.yaml', '.yml'))}
    after_docs = {rel: _yaml_docs(after_dir / rel) for rel in after_texts if rel.endswith(('.yaml', '.yml'))}
    report = diff_snapshot_maps(before_texts, after_texts,
                                before_label=before_id, after_label=after_id,
                                before_docs=before_docs, after_docs=after_docs)
    report['impact'] = _impact_from_diff(report)
    return report


def _impact_from_diff(report: dict) -> dict:
    touched = list(report.get('added') or []) + list(report.get('removed') or []) + [
        item['path'] for item in (report.get('changed') or []) if isinstance(item, dict)]
    pages = sorted({p for p in touched if p.startswith('pages/') and not Path(p).name.startswith('_')})
    fragments = sorted({p for p in touched if p.startswith('pages/') and Path(p).name.startswith('_')})
    tables = sorted({p for p in touched if '/db/tables/' in p or p.startswith('qf/db/tables/')})
    permissions = sorted({p for p in touched if '/db/permissions/' in p})
    relations = sorted({p for p in touched if '/db/relations/' in p})
    migrations = sorted({p for p in touched if '/db/migrations/' in p})
    services = sorted({p for p in touched if p.startswith('qf/services/')})
    navigation = sorted({p for p in touched if p.endswith('navigation.yaml')})
    app = sorted({p for p in touched if p.endswith('app.yaml')})
    return {
        'pages': pages,
        'fragments': fragments,
        'tables': tables,
        'permissions': permissions,
        'relations': relations,
        'migrations': migrations,
        'services': services,
        'navigation': navigation,
        'app': app,
        'total_files': len(touched),
    }


# ---------------------------------------------------------------------------
# Validation / gates
# ---------------------------------------------------------------------------

def _builder_slug_for_root(root: Path) -> str | None:
    """Return the builder project slug if root looks like a builder project."""
    # root is .../projects/<slug>
    if root.parent.name == 'projects' and (root / 'qf' / 'db' / 'manifest.yaml').is_file():
        return root.name
    return None


def validate_workspace(root: str | Path) -> dict:
    """Validate the draft workspace before publish.

    Uses builder validation for project roots; falls back to page validation.
    """
    root = _root(root)
    slug = _builder_slug_for_root(root)
    errors: list[str] = []
    warnings: list[str] = []
    details: dict[str, Any] = {}

    if slug:
        try:
            from hms.services import qf_builder
            report = qf_builder.validate_project(slug)
            errors.extend(report.get('errors') or [])
            warnings.extend(report.get('warnings') or [])
            details['builder'] = report
        except Exception as exc:
            errors.append(f'builder validation failed: {exc}')

    # Always validate page YAMLs parse + basic structure.
    page_errors = []
    for p in sorted((root / 'pages').glob('*.yaml')) if (root / 'pages').is_dir() else []:
        try:
            data = yaml.load(p.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
            if not isinstance(data, dict):
                page_errors.append(f'{p.name}: page must be a mapping')
            elif not data.get('key'):
                page_errors.append(f'{p.name}: missing key')
        except Exception as exc:
            page_errors.append(f'{p.name}: invalid YAML: {exc}')
    # main app layout
    main_pages = root / 'hms' / 'pages' / 'definitions'
    if main_pages.is_dir():
        for p in sorted(main_pages.glob('*.yaml')):
            if p.name.startswith('_'):
                continue
            try:
                data = yaml.load(p.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
                if not isinstance(data, dict):
                    page_errors.append(f'{p.relative_to(root)}: page must be a mapping')
                elif not data.get('key'):
                    page_errors.append(f'{p.relative_to(root)}: missing key')
            except Exception as exc:
                page_errors.append(f'{p.relative_to(root)}: invalid YAML: {exc}')
    errors.extend(page_errors)
    if page_errors:
        details['page_yaml_errors'] = page_errors

    # Migration sanity: every migration file must parse.
    mig_dir = root / 'qf' / 'db' / 'migrations'
    if mig_dir.is_dir():
        mig_errors = []
        for p in sorted(mig_dir.glob('*.yaml')):
            try:
                data = yaml.load(p.read_text(encoding='utf-8'), Loader=_YAML_LOADER) or {}
                if not isinstance(data, dict) or not data.get('id'):
                    mig_errors.append(f'{p.name}: migration needs an id')
            except Exception as exc:
                mig_errors.append(f'{p.name}: invalid YAML: {exc}')
        errors.extend(mig_errors)
        if mig_errors:
            details['migration_errors'] = mig_errors

    return {
        'ok': len(errors) == 0,
        'errors': errors,
        'warnings': warnings,
        'details': details,
    }


def _migration_approval_required(diff: dict, release: dict | None) -> list[str]:
    """Return reasons that migration approval is required."""
    impact = diff.get('impact') or {}
    reasons = []
    changed_migrations = impact.get('migrations') or []
    changed_tables = impact.get('tables') or []
    if changed_migrations:
        reasons.append('migration files changed: ' + ', '.join(changed_migrations))
    if changed_tables and not changed_migrations:
        reasons.append('table definitions changed without migration change: ' + ', '.join(changed_tables))
    # if there are new migration files not present in release
    for name in (diff.get('added') or []):
        if '/db/migrations/' in name and name not in reasons:
            reasons.append(f'new migration added: {name}')
    return reasons


def publish(root: str | Path, env: str, *, tenant: str | None = '*',
            author: str = '', note: str = '',
            allow_migrations: bool = False,
            skip_validation: bool = False) -> dict:
    root = _root(root)
    env = str(env or '').strip().lower()
    if env not in environment_names(root):
        raise ReleaseError(f'unknown environment {env!r}')
    tenant = _norm_tenant(tenant)

    with _publish_lock(root):
        ensure_environments(root)
        current = get_pointer(root, env, tenant)
        current_release_id = (current or {}).get('release_id')
        diff = diff_workspace_against_release(root, current_release_id)

        if not diff.get('has_changes') and current_release_id:
            return {
                'ok': True,
                'noop': True,
                'message': 'No changes to publish.',
                'release': get_snapshot(root, current_release_id),
                'diff': diff,
                'env': env,
                'tenant': tenant,
            }

        validation = {'ok': True, 'errors': [], 'warnings': []}
        if not skip_validation:
            validation = validate_workspace(root)
        if not validation.get('ok'):
            _append_audit(root, {
                'ts': _utcnow(), 'action': 'publish.blocked',
                'env': env, 'tenant': tenant, 'author': author or '',
                'reason': 'validation_failed',
                'errors': validation.get('errors') or [],
            })
            raise ReleaseError('Publish blocked by validation errors: '
                               + '; '.join(validation.get('errors') or []))

        migration_reasons = []
        if current_release_id:
            migration_reasons = _migration_approval_required(
                diff, get_snapshot(root, current_release_id))
        if migration_reasons and not allow_migrations:
            _append_audit(root, {
                'ts': _utcnow(), 'action': 'publish.blocked',
                'env': env, 'tenant': tenant, 'author': author or '',
                'reason': 'migration_approval_required',
                'errors': migration_reasons,
            })
            raise ReleaseError('Publish blocked: migration approval required: '
                               + '; '.join(migration_reasons))

        manifest = capture_snapshot(root, env, tenant=tenant, author=author,
                                    note=note, parent_id=current_release_id,
                                    source='workspace')
        pointer = set_pointer(root, env, manifest['id'], tenant=tenant,
                              author=author, action='publish', note=note)
        _append_audit(root, {
            'ts': _utcnow(), 'action': 'publish',
            'env': env, 'tenant': tenant, 'author': author or '',
            'release_id': manifest['id'], 'parent_id': current_release_id,
            'content_hash': manifest.get('content_hash'),
            'note': note or '',
            'diff_counts': (diff.get('counts') or {}),
        })
        return {
            'ok': True,
            'noop': False,
            'release': manifest,
            'pointer': pointer,
            'diff': diff,
            'validation': validation,
            'migration_reasons': migration_reasons,
            'env': env,
            'tenant': tenant,
        }


def rollback(root: str | Path, env: str, *, release_id: str,
             tenant: str | None = '*', author: str = '', note: str = '') -> dict:
    root = _root(root)
    env = str(env or '').strip().lower()
    if env not in environment_names(root):
        raise ReleaseError(f'unknown environment {env!r}')
    tenant = _norm_tenant(tenant)
    with _publish_lock(root):
        target = get_snapshot(root, release_id)
        if target.get('env') != env:
            # Allow rollback only within same env to avoid accidental cross-env promotion.
            raise ReleaseError(
                f'release {release_id!r} belongs to env {target.get("env")!r}, not {env!r}')
        current = get_pointer(root, env, tenant)
        current_release_id = (current or {}).get('release_id')
        if current_release_id == release_id:
            return {
                'ok': True,
                'noop': True,
                'message': 'Environment already points to this release.',
                'release': target,
                'env': env,
                'tenant': tenant,
            }
        pointer = set_pointer(root, env, release_id, tenant=tenant,
                              author=author, action='rollback', note=note)
        _append_audit(root, {
            'ts': _utcnow(), 'action': 'rollback',
            'env': env, 'tenant': tenant, 'author': author or '',
            'release_id': release_id,
            'previous_release_id': current_release_id,
            'note': note or '',
        })
        diff = diff_releases(root, current_release_id, release_id) if current_release_id else None
        return {
            'ok': True,
            'noop': False,
            'release': target,
            'pointer': pointer,
            'previous_release_id': current_release_id,
            'diff': diff,
            'env': env,
            'tenant': tenant,
        }


# ---------------------------------------------------------------------------
# Runtime resolution
# ---------------------------------------------------------------------------

def active_env() -> str:
    return str(os.environ.get('QF_RELEASE_ENV') or os.environ.get('QF_ENV') or '').strip().lower()


def active_tenant() -> str:
    return _norm_tenant(os.environ.get('QF_RELEASE_TENANT') or os.environ.get('QF_TENANT') or '*')


def release_env_active(*, env: str | None = None) -> bool:
    """True when a non-dev release environment is explicitly selected."""
    env_name = str(env or os.environ.get('QF_RELEASE_ENV') or os.environ.get('QF_ENV') or '').strip().lower()
    return bool(env_name and env_name != 'dev')


def resolve_release_root(root: str | Path, *, env: str | None = None,
                         tenant: str | None = None) -> Path | None:
    """Return the snapshot root for the active env/tenant pointer, or None.

    None means "use the workspace draft files" (dev/default behavior).
    """
    root = _root(root)
    env_name = str(env or active_env()).strip().lower()
    if not env_name or env_name == 'dev':
        explicit = str(os.environ.get('QF_RELEASE_ENV') or os.environ.get('QF_ENV') or '').strip().lower()
        if explicit != 'dev':
            return None
    tenant = _norm_tenant(tenant or active_tenant())
    try:
        pointer = get_pointer(root, env_name, tenant)
    except Exception:
        return None
    if not pointer or not pointer.get('release_id'):
        return None
    snap = _snapshots_dir(root) / str(pointer['release_id'])
    if not snap.is_dir():
        return None
    return snap


def resolve_page_dirs(workspace_dirs: list[str], *, env: str | None = None,
                      tenant: str | None = None) -> list[str]:
    """Resolve effective page directories for runtime loading.

    If a release snapshot is active for the configured env/tenant, return page
    dirs from the snapshot. Otherwise return the workspace dirs.
    """
    env_name = str(env or active_env()).strip().lower()
    active = release_env_active(env=env_name)
    if not active:
        return workspace_dirs
    tenant_name = _norm_tenant(tenant or active_tenant())
    # Determine root from workspace dirs.
    for raw in workspace_dirs:
        p = Path(raw)
        # builder project layout: <root>/pages
        if p.name == 'pages' and (p.parent / 'qf').is_dir():
            snap = resolve_release_root(p.parent, env=env_name, tenant=tenant_name)
            if snap is not None:
                candidate = snap / 'pages'
                if candidate.is_dir():
                    return [str(candidate)]
            # fail closed: active release env but no valid snapshot
            missing = p.parent / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name / 'pages'
            return [str(missing)]
        # main app layout: <repo>/hms/pages/definitions
        if p.name == 'definitions' and p.parent.name == 'pages':
            repo = p.parent.parent.parent
            snap = resolve_release_root(repo, env=env_name, tenant=tenant_name)
            if snap is not None:
                candidate = snap / 'hms' / 'pages' / 'definitions'
                if candidate.is_dir():
                    return [str(candidate)]
            missing = repo / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name / 'hms' / 'pages' / 'definitions'
            return [str(missing)]
    # Unknown layout but release env is active: fail closed.
    return [str(Path(workspace_dirs[0]).parent / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name / 'pages')] if workspace_dirs else workspace_dirs


def resolve_qf_dir(workspace_qf_dir: str | Path, *, env: str | None = None,
                   tenant: str | None = None) -> Path:
    """Resolve effective QF app dir (app.yaml/navigation.yaml owner)."""
    env_name = str(env or active_env()).strip().lower()
    qf_dir = Path(workspace_qf_dir)
    if not release_env_active(env=env_name):
        return qf_dir
    tenant_name = _norm_tenant(tenant or active_tenant())

    # builder project layout where QF_APP_DIR is project root (<root> has pages/ and qf/)
    if (qf_dir / 'pages').is_dir() and (qf_dir / 'qf').is_dir():
        snap = resolve_release_root(qf_dir, env=env_name, tenant=tenant_name)
        if snap is not None:
            return snap
        return qf_dir / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name

    # builder/main layout where qf_dir is <root>/qf
    if qf_dir.name == 'qf' and (qf_dir.parent / 'pages').is_dir():
        snap = resolve_release_root(qf_dir.parent, env=env_name, tenant=tenant_name)
        if snap is not None:
            # builder project stores app.yaml at project root
            if (snap / 'app.yaml').is_file() or (snap / 'navigation.yaml').is_file():
                return snap
            if (snap / 'qf').is_dir():
                return snap / 'qf'
            return snap
        return qf_dir.parent / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name

    # main app layout: <repo>/qf
    if qf_dir.name == 'qf':
        repo = qf_dir.parent
        snap = resolve_release_root(repo, env=env_name, tenant=tenant_name)
        if snap is not None and (snap / 'qf').is_dir():
            return snap / 'qf'
        if snap is not None:
            return snap
        return repo / RELEASES_DIRNAME / '_missing_snapshot' / env_name / tenant_name

    return qf_dir


def status(root: str | Path, *, env: str | None = None, tenant: str | None = None) -> dict:
    root = _root(root)
    envs = ensure_environments(root)
    current_env = (env or active_env() or 'dev').strip().lower()
    tenant = _norm_tenant(tenant or active_tenant())
    pointers = _load_pointers(root)
    releases = list_snapshots(root)
    current = get_pointer(root, current_env, tenant)
    return {
        'root': str(root),
        'active_env': current_env,
        'active_tenant': tenant,
        'environments': envs,
        'pointers': pointers.get('environments') or {},
        'current_pointer': current,
        'release_count': len(releases),
        'releases': releases[:20],
    }
