"""QF visual builder engine.

A project is a self-contained QF application:

    projects/<slug>/
      app.yaml
      navigation.yaml
      qf/locales/<locale>.yaml
      run.sh
      qf/db/manifest.yaml
      qf/db/tables/{core,app}.yaml
      qf/db/relations/app.yaml
      qf/db/migrations/0001-baseline.yaml
      qf/db/permissions/{crud,rules}.yaml
      pages/*.yaml
      app.db

The builder edits these files atomically, validates them with the same QF
engines the runtime uses, and can apply the schema/migrations to the project's
own SQLite database. It is engine code, not a vertical feature.
"""
from __future__ import annotations

import copy
import io
import os
import re
import shutil
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import create_engine, delete, func, insert, select, update

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)

ROOT = Path(__file__).resolve().parents[2]
PROJECTS_DIR = Path(os.environ.get('QF_PROJECTS_DIR', ROOT / 'projects')).resolve()
SLUG_RE = re.compile(r'^[a-z][a-z0-9_-]{1,60}$')
DEFAULT_ROLES = ('Admin', 'Doctor', 'Nurse', 'Receptionist',
                 'Lab Technician', 'Blood Bank Doctor', 'Pharmacist', 'User')
WRITE_ROLES = ('Admin',)


class QFBuilderError(Exception):
    """A project, file or schema operation is invalid."""


# ---------------------------------------------------------------------------
# In-process read cache
# ---------------------------------------------------------------------------
# Page Studio is read-heavy: one element editor request used to re-parse every
# page and re-resolve/validate the whole document. Cache YAML by file mtime and
# size so a large 34-page app opens instantly while edits invalidate naturally.
_CACHE: dict[Any, tuple[Any, Any]] = {}
_CACHE_LOCK = threading.Lock()


def _files_signature(paths) -> tuple:
    signature = []
    for path in sorted(Path(item) for item in paths):
        try:
            stat = path.stat()
            signature.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((str(path), 0, 0))
    return tuple(signature)


def _dir_signature(folder: Path, pattern: str = '*.yaml') -> tuple:
    if not folder.is_dir():
        return ()
    return _files_signature(folder.glob(pattern))


def _cached(key, signature, builder):
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is not None and entry[0] == signature:
            return entry[1]
    value = builder()
    with _CACHE_LOCK:
        _CACHE[key] = (signature, value)
    return value


def _read_yaml_cached(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    return _cached(('yaml', str(path)), _files_signature([path]),
                   lambda: _read_yaml(path, default))


# ---------------------------------------------------------------------------
# YAML / file helpers
# ---------------------------------------------------------------------------

def _read_yaml(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        data = yaml.load(path.read_text(encoding='utf-8'),
                             Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise QFBuilderError(f'{path}: invalid YAML: {exc}') from exc
    return default if data is None else data


def _write_yaml(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=False,
                     allow_unicode=True, default_flow_style=False)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _slug(name: str) -> str:
    value = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')
    value = value[:60] or 'project'
    if not SLUG_RE.fullmatch(value):
        value = f'p-{value}'[:60]
    return value


def _project_path(slug: str) -> Path:
    if not SLUG_RE.fullmatch(slug or ''):
        raise QFBuilderError(f'invalid project slug {slug!r}')
    path = (PROJECTS_DIR / slug).resolve()
    if PROJECTS_DIR not in path.parents and path != PROJECTS_DIR:
        raise QFBuilderError('project path escapes the projects directory')
    return path


def _db_dir(slug: str) -> Path:
    return _project_path(slug) / 'qf' / 'db'


def _manifest(slug: str) -> Path:
    return _db_dir(slug) / 'manifest.yaml'


def _pages_dir(slug: str) -> Path:
    return _project_path(slug) / 'pages'


def _migrations_dir(slug: str) -> Path:
    return _db_dir(slug) / 'migrations'


def _locales_dir(slug: str) -> Path:
    return _project_path(slug) / 'qf' / 'locales'


def _project_default_locale(slug: str) -> str:
    from hms.services.qf_i18n import normalize_locale
    app_data = _read_yaml(_project_path(slug) / 'app.yaml', {}) or {}
    app = app_data.get('app', app_data) if isinstance(app_data, dict) else {}
    return normalize_locale((app or {}).get('default_locale')) or 'en'


def _catalog_file(slug: str, locale: str) -> Path:
    from hms.services.qf_i18n import catalog_path
    return catalog_path(locale, _locales_dir(slug))


# ---------------------------------------------------------------------------
# Project listing / lifecycle
# ---------------------------------------------------------------------------

def list_projects() -> list[dict]:
    if not PROJECTS_DIR.is_dir():
        return []
    projects = []
    for path in sorted(PROJECTS_DIR.iterdir()):
        if not path.is_dir() or not SLUG_RE.fullmatch(path.name):
            continue
        app = _read_yaml(path / 'app.yaml', {}) or {}
        app = app.get('app', app) if isinstance(app, dict) else {}
        tables = _read_yaml(_db_dir(path.name) / 'tables' / 'app.yaml', {}) or {}
        pages = [p for p in (path / 'pages').glob('*.yaml')
                 if not p.name.startswith('_')] if (path / 'pages').is_dir() else []
        projects.append({
            'slug': path.name,
            'name': app.get('name') or path.name,
            'tagline': app.get('tagline', ''),
            'icon': app.get('icon', 'fas fa-cube'),
            'tables': len((tables.get('tables') or {})),
            'pages': len(pages),
        })
    return projects


def _copy_core_tables(source: Path, target: Path) -> None:
    """Copy core tables, dropping FKs to vertical tables absent from a new project."""
    data = _read_yaml(source, {'version': 1, 'tables': {}}) or {}
    tables = data.get('tables') or {}
    known = set(tables)
    for spec in tables.values():
        if not isinstance(spec, dict):
            continue
        spec['foreign_keys'] = [
            fk for fk in (spec.get('foreign_keys') or [])
            if str(fk.get('target', '')).split('.')[0] in known
        ]
    _write_yaml(target, {'version': data.get('version', 1), 'tables': tables})


def create_project(name: str, slug: str | None = None,
                   template: str = 'blank') -> dict:
    slug = _slug(slug or name)
    path = _project_path(slug)
    if path.exists():
        raise QFBuilderError(f'project {slug!r} already exists')
    path.mkdir(parents=True)
    for sub in ('qf/db/tables', 'qf/db/relations', 'qf/db/migrations',
                'qf/db/permissions', 'qf/services', 'qf/locales', 'pages'):
        (path / sub).mkdir(parents=True, exist_ok=True)

    app = {
        'app': {
            'name': name,
            'short_name': name[:24],
            'tagline': 'A Qrokflow application',
            'icon': 'fas fa-cube',
            'login_title': name,
            'login_subtitle': f'Sign in to {name}',
            'show_patient_context': False,
            'show_default_credentials': True,
            'default_locale': 'en',
            'locales': ['en'],
        }
    }
    _write_yaml(path / 'app.yaml', app)
    _write_yaml(path / 'qf' / 'locales' / 'en.yaml', {
        'locale': 'en', 'name': 'English', 'native_name': 'English',
        'direction': 'ltr', 'fallback': None, 'messages': {},
    })
    _write_yaml(path / 'navigation.yaml', {
        'navigation': {'groups': [{
            'label': 'Workspace',
            'icon': 'fas fa-house',
            'items': [{'label': 'Home', 'icon': 'fas fa-gauge-high',
                       'page': 'home.dashboard'}],
        }]}
    })
    _write_yaml(path / 'qf/db/manifest.yaml', {
        'version': 1,
        'name': slug,
        'description': name,
        'paths': {'tables': 'tables', 'relations': 'relations',
                  'migrations': 'migrations', 'permissions': 'permissions'},
        'packs': {
            'core': {'tables': ['core.yaml'], 'relations': []},
            'app': {'tables': ['app.yaml'], 'relations': ['app.yaml']},
        },
    })
    core_source = ROOT / 'qf' / 'db' / 'tables' / 'core.yaml'
    if core_source.is_file():
        _copy_core_tables(core_source, path / 'qf/db/tables/core.yaml')
    else:
        _write_yaml(path / 'qf/db/tables/core.yaml', {'version': 1, 'tables': {}})
    _write_yaml(path / 'qf/db/tables/app.yaml', {'version': 1, 'tables': {}})
    _write_yaml(path / 'qf/db/relations/app.yaml', {'version': 1, 'relations': {}})
    _write_yaml(path / 'qf/db/permissions/crud.yaml', {'version': 1, 'tables': {}})
    _write_yaml(path / 'qf/db/permissions/rules.yaml', {'version': 1,
                                                        'rules': {}, 'fields': {}})
    _write_yaml(path / 'qf/db/migrations/0001-baseline.yaml', {
        'id': '0001-baseline',
        'description': 'Initial project schema',
        'operations': [],
    })
    _write_yaml(path / 'pages/home_dashboard.yaml', {
        'key': 'home.dashboard', 'version': 1, 'status': 'published',
        'name': f'{name} home', 'description': 'Project home dashboard.',
        'page': {'title': name, 'tabs': [{
            'key': 'overview', 'label': 'Overview', 'view': 'home.overview',
            'default': True,
        }]},
        'views': {'home.overview': {'type': 'dashboard', 'query': 'app.summary'}},
        'queries': {'app.summary': {'summary': {
            'users': {'model': 'User'}}}},
    })
    _write_text(path / 'run.sh', _run_script())
    os.chmod(path / 'run.sh', 0o755)
    generate_permissions(slug)
    generate_baseline_migration(slug)
    return project_summary(slug)


def _run_script(seed_profile: str = 'warehouse',
                packs: str = 'core_platform') -> str:
    return f'''#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")/../.." && pwd)"
PROJECT="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
export QF_APP_DIR="$PROJECT"
export QF_DB_DIR="$PROJECT/qf/db"
export QF_DB_MANIFEST="$QF_DB_DIR/manifest.yaml"
export QF_PAGES_DIR="$PROJECT/pages"
export QF_SERVICES_DIR="$PROJECT/qf/services"
export QF_PACKS="${{QF_PACKS:-{packs}}}"
export QF_SEED_PROFILE="${{QF_SEED_PROFILE:-{seed_profile}}}"
export DATABASE_URL="${{DATABASE_URL:-sqlite:///$PROJECT/app.db}}"
cd "$ROOT"
exec .venv/bin/python manage.py "$@"
'''


def import_qf_app(source_root: str | Path, name: str | None = None,
                  slug: str | None = None, overwrite: bool = False) -> dict:
    """Import an existing QF application (qf/ + pages/) as a builder project.

    The source is the repository root of a QF app: it must contain ``qf/db``,
    ``qf/app.yaml``, ``qf/navigation.yaml`` and a page directory. For the HMS
    app the page directory is ``hms/pages/definitions``.
    """
    source = Path(source_root).resolve()
    qf_source = source / 'qf'
    page_candidates = [source / 'pages', source / 'hms' / 'pages' / 'definitions']
    pages_source = next((path for path in page_candidates if path.is_dir()), None)
    if not (qf_source / 'db').is_dir():
        raise QFBuilderError(f'{source}: qf/db is missing')
    if pages_source is None:
        raise QFBuilderError(f'{source}: no pages directory found')
    runtime = runtime_capabilities()
    app_data = _read_yaml(qf_source / 'app.yaml', {}) or {}
    app = app_data.get('app', app_data) if isinstance(app_data, dict) else {}
    project_name = (name or app.get('name') or 'Imported QF app').strip()
    slug = _slug(slug or project_name)
    target = _project_path(slug)
    saved_db = None
    if target.exists():
        if not overwrite:
            raise QFBuilderError(f'project {slug!r} already exists')
        db_path = target / 'app.db'
        if db_path.is_file():
            saved_db = target.parent / f'.{slug}.app.db.preserve'
            shutil.copy2(db_path, saved_db)
        shutil.rmtree(target)
    target.mkdir(parents=True)
    if saved_db is not None:
        shutil.move(saved_db, target / 'app.db')
    (target / 'qf').mkdir(parents=True, exist_ok=True)
    shutil.copytree(qf_source / 'db', target / 'qf' / 'db')
    for filename in ('app.yaml', 'navigation.yaml'):
        if (qf_source / filename).is_file():
            shutil.copyfile(qf_source / filename, target / 'qf' / filename)
    (target / 'pages').mkdir(parents=True, exist_ok=True)
    for path in sorted(pages_source.glob('*.yaml')):
        shutil.copyfile(path, target / 'pages' / path.name)
    (target / 'qf' / 'services').mkdir(parents=True, exist_ok=True)
    if (qf_source / 'services').is_dir():
        for path in sorted((qf_source / 'services').glob('*.yaml')):
            shutil.copyfile(path, target / 'qf' / 'services' / path.name)
    (target / 'qf' / 'locales').mkdir(parents=True, exist_ok=True)
    if (qf_source / 'locales').is_dir():
        for path in sorted((qf_source / 'locales').glob('*.yaml')):
            shutil.copyfile(path, target / 'qf' / 'locales' / path.name)
    # Materialise every runtime connector capability as a project service
    # definition. This makes the service surface visible/editable in the
    # builder instead of hiding it in Python.
    from hms.services.qf_domain import domain_for
    from hms.services.qf_services import load_services
    existing_services = load_services(target / 'qf' / 'services')
    connectors = {}
    for kind, names in (('query', runtime.get('queries') or []),
                        ('command', runtime.get('commands') or [])):
        for name in names:
            if name in existing_services:
                continue
            from hms.services.qf_services import EXTERNAL_SERVICES
            entry = {
                'kind': kind,
                'provider': 'connector',
                'service': domain_for(kind, name) or (
                    'domain.system' if kind == 'query' else 'domain.system'),
                'description': 'Connector-backed; migrate to a declarative spec.',
            }
            if name in EXTERNAL_SERVICES:
                entry['external'] = True
            connectors[name] = entry
    if connectors:
        _write_yaml(target / 'qf' / 'services' / '_connectors.yaml',
                    {'version': 1, 'services': connectors})
    manifest = _read_yaml(qf_source / 'db' / 'manifest.yaml', {}) or {}
    connector_names = {'core': 'core_platform', 'healthcare': 'healthcare'}
    packs = ','.join(sorted(connector_names.get(name, name)
                            for name in (manifest.get('packs') or
                                         {'core': {}})))
    _write_yaml(target / 'qf' / 'runtime.yaml', runtime)
    _write_text(target / 'run.sh', _run_script('healthcare', packs))
    os.chmod(target / 'run.sh', 0o755)
    service_build = build_services(slug)
    validation = validate_project(slug)
    return {'summary': project_summary(slug), 'validation': validation,
            'services': service_build}


def delete_project(slug: str) -> None:
    path = _project_path(slug)
    if not path.is_dir():
        raise QFBuilderError(f'project {slug!r} does not exist')
    shutil.rmtree(path)


def project_summary(slug: str) -> dict:
    path = _project_path(slug)
    if not path.is_dir():
        raise QFBuilderError(f'project {slug!r} does not exist')
    tables = table_names(slug)
    pages = list_pages(slug)
    return {
        'slug': slug,
        'path': str(path),
        'name': (_read_yaml(path / 'app.yaml', {}).get('app') or {}).get('name', slug),
        'tables': len(tables),
        'pages': len(pages),
        'relations': len(load_relations(slug)),
        'services': len(list_services(slug)),
        'locales': len(list_translation_catalogs(slug)),
        'has_db': (path / 'app.db').is_file(),
    }


def load_project(slug: str) -> dict:
    path = _project_path(slug)
    return {
        'slug': slug,
        'path': path,
        'app': _read_yaml(path / 'app.yaml', {}),
        'navigation': _read_yaml(path / 'navigation.yaml', {}),
        'tables': tables_by_pack(slug),
        'relations': relations_by_pack(slug),
        'crud': _read_yaml(_db_dir(slug) / 'permissions' / 'crud.yaml', {}),
        'rules': _read_yaml(_db_dir(slug) / 'permissions' / 'rules.yaml', {}),
        'services': list_services(slug),
        'pages': list_pages(slug),
        'migrations': list_migrations(slug),
        'locales': list_translation_catalogs(slug),
        'summary': project_summary(slug),
    }


# ---------------------------------------------------------------------------
# Identity / navigation / permissions
# ---------------------------------------------------------------------------

def save_app(slug: str, app: dict) -> dict:
    _project_path(slug)
    if not isinstance(app, dict):
        raise QFBuilderError('app must be a mapping')
    _write_yaml(_project_path(slug) / 'app.yaml', {'app': app})
    return {'app': app}


def save_navigation(slug: str, navigation: dict) -> dict:
    if not isinstance(navigation, dict):
        raise QFBuilderError('navigation must be a mapping')
    _write_yaml(_project_path(slug) / 'navigation.yaml',
                {'navigation': navigation})
    return {'navigation': navigation}


def load_permissions(slug: str) -> dict:
    return {
        'crud': _read_yaml(_db_dir(slug) / 'permissions' / 'crud.yaml', {}),
        'rules': _read_yaml(_db_dir(slug) / 'permissions' / 'rules.yaml', {}),
    }


def save_permissions(slug: str, crud: dict | None = None,
                     rules: dict | None = None) -> dict:
    base = _db_dir(slug) / 'permissions'
    if crud is not None:
        _write_yaml(base / 'crud.yaml', {'version': 1, 'tables': crud})
    if rules is not None:
        _write_yaml(base / 'rules.yaml', {'version': 1, **rules})
    return load_permissions(slug)


def generate_permissions(slug: str) -> dict:
    """Regenerate a safe baseline CRUD + rule contract for every table."""
    tables = table_names(slug)
    crud = {}
    rules = {}
    for table in tables:
        crud[table] = {
            'read': ['Admin', 'User'],
            'create': ['Admin'],
            'update': ['Admin'],
            'delete': [] if table in ('audit_logs',) else ['Admin'],
        }
        rules[table] = {
            'read': "actor.has('view_dashboard')",
            'create': "actor.has('manage_data')",
            'update': "actor.has('manage_data')",
            'delete': "actor.has('manage_data')",
        }
    _write_yaml(_db_dir(slug) / 'permissions' / 'crud.yaml',
                {'version': 1, 'tables': crud})
    _write_yaml(_db_dir(slug) / 'permissions' / 'rules.yaml',
                {'version': 1, 'rules': rules, 'fields': {}})
    return {'crud': crud, 'rules': {'rules': rules, 'fields': {}}}


# ---------------------------------------------------------------------------
# Tables / relations
# ---------------------------------------------------------------------------

def _pack_tables_path(slug: str, pack: str) -> Path:
    if not re.fullmatch(r'[a-z][a-z0-9_-]*', pack or ''):
        raise QFBuilderError(f'invalid pack {pack!r}')
    return _db_dir(slug) / 'tables' / f'{pack}.yaml'


def _pack_relations_path(slug: str, pack: str) -> Path:
    if not re.fullmatch(r'[a-z][a-z0-9_-]*', pack or ''):
        raise QFBuilderError(f'invalid pack {pack!r}')
    return _db_dir(slug) / 'relations' / f'{pack}.yaml'


def load_manifest(slug: str) -> dict:
    return _read_yaml(_manifest(slug), {}) or {}


def save_manifest(slug: str, data: dict) -> dict:
    from hms.services import qf_db
    if not isinstance(data, dict):
        raise QFBuilderError('manifest must be a mapping')
    path = _manifest(slug)
    previous = path.read_bytes() if path.is_file() else None
    _write_yaml(path, data)
    try:
        qf_db.validate(path=path)
    except Exception as exc:
        if previous is not None:
            path.write_bytes(previous)
        else:
            path.unlink(missing_ok=True)
        raise QFBuilderError(str(exc)) from exc
    return data


def tables_by_pack(slug: str) -> dict[str, dict]:
    folder = _db_dir(slug) / 'tables'
    signature = _dir_signature(folder)
    return _cached(('tables', slug), signature,
                   lambda: _tables_by_pack_uncached(folder))


def _tables_by_pack_uncached(folder: Path) -> dict[str, dict]:
    result = {}
    for path in sorted(folder.glob('*.yaml')):
        data = _read_yaml(path, {}) or {}
        result[path.stem] = data.get('tables') or {}
    return result


def table_names(slug: str) -> list[str]:
    names = []
    for pack in tables_by_pack(slug).values():
        names.extend(pack.keys())
    return sorted(set(names))


def load_table(slug: str, table: str) -> dict | None:
    for pack, tables in tables_by_pack(slug).items():
        if table in tables:
            return {'pack': pack, 'table': table, 'spec': tables[table]}
    return None


def save_table(slug: str, pack: str, table: str, spec: dict,
               original: str | None = None) -> dict:
    if not re.fullmatch(r'[a-z][a-z0-9_]*', table or ''):
        raise QFBuilderError(f'invalid table name {table!r}')
    if not isinstance(spec, dict) or not isinstance(spec.get('columns'), dict):
        raise QFBuilderError('table spec needs a columns mapping')
    path = _pack_tables_path(slug, pack)
    data = _read_yaml(path, {'version': 1, 'tables': {}}) or {}
    tables = data.setdefault('tables', {})
    if original and original != table:
        tables.pop(original, None)
    tables[table] = spec
    _write_yaml(path, {'version': data.get('version', 1), 'tables': tables})
    return {'pack': pack, 'table': table, 'spec': spec}


def delete_table(slug: str, pack: str, table: str) -> None:
    path = _pack_tables_path(slug, pack)
    data = _read_yaml(path, {}) or {}
    tables = data.get('tables') or {}
    if table not in tables:
        raise QFBuilderError(f'table {table!r} not found in pack {pack!r}')
    tables.pop(table)
    _write_yaml(path, {'version': data.get('version', 1), 'tables': tables})


def relations_by_pack(slug: str) -> dict[str, dict]:
    folder = _db_dir(slug) / 'relations'
    signature = _dir_signature(folder)
    return _cached(('relations', slug), signature,
                   lambda: _relations_by_pack_uncached(folder))


def _relations_by_pack_uncached(folder: Path) -> dict[str, dict]:
    result = {}
    for path in sorted(folder.glob('*.yaml')):
        data = _read_yaml(path, {}) or {}
        result[path.stem] = data.get('relations') or {}
    return result


def load_relations(slug: str) -> dict[str, dict]:
    merged = {}
    for relations in relations_by_pack(slug).values():
        merged.update(relations)
    return merged


def save_relation(slug: str, pack: str, name: str, spec: dict,
                  original: str | None = None) -> dict:
    if not re.fullmatch(r'[a-z][a-z0-9_]*', name or ''):
        raise QFBuilderError(f'invalid relation name {name!r}')
    if not isinstance(spec, dict):
        raise QFBuilderError('relation spec must be a mapping')
    path = _pack_relations_path(slug, pack)
    data = _read_yaml(path, {'version': 1, 'relations': {}}) or {}
    relations = data.setdefault('relations', {})
    if original and original != name:
        relations.pop(original, None)
    relations[name] = spec
    _write_yaml(path, {'version': data.get('version', 1),
                       'relations': relations})
    return {'pack': pack, 'relation': name, 'spec': spec}


def delete_relation(slug: str, pack: str, name: str) -> None:
    path = _pack_relations_path(slug, pack)
    data = _read_yaml(path, {}) or {}
    relations = data.get('relations') or {}
    if name not in relations:
        raise QFBuilderError(f'relation {name!r} not found in pack {pack!r}')
    relations.pop(name)
    _write_yaml(path, {'version': data.get('version', 1),
                       'relations': relations})


# ---------------------------------------------------------------------------
# Pages / migrations
# ---------------------------------------------------------------------------

def list_pages(slug: str) -> list[dict]:
    folder = _pages_dir(slug)
    if not folder.is_dir():
        return []
    signature = _dir_signature(folder)
    return _cached(('pages', slug), signature,
                   lambda: _list_pages_uncached(folder))


def _list_pages_uncached(folder: Path) -> list[dict]:
    pages = []
    for path in sorted(folder.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        data = _read_yaml(path, {}) or {}
        pages.append({
            'filename': path.name,
            'key': data.get('key', ''),
            'name': data.get('name', ''),
            'title': (data.get('page') or {}).get('title', ''),
            'tabs': len((data.get('page') or {}).get('tabs') or []),
            'views': len(data.get('views') or {}),
            'actions': len(data.get('actions') or {}),
            'queries': len(data.get('queries') or {}),
            'commands': len(data.get('commands') or {}),
            'exports': len(data.get('exports') or {}),
            'status': data.get('status', 'draft'),
            'data': data,
        })
    return pages


# ---------------------------------------------------------------------------
# QF language vocabulary and structured page design
# ---------------------------------------------------------------------------
# These lists are the editable surface of the language. ``language_manifest``
# cross-checks them against the runtime engines so the builder cannot silently
# fall behind a language feature.

VIEW_TYPES = (
    'dashboard', 'list', 'detail', 'timeline', 'board', 'report', 'custom',
    'workflow', 'form', 'related', 'print', 'widget', 'chart', 'thread',
    'patient_chart', 'grouped',
    'page_index',
)
FIELD_TYPES = (
    'text', 'textarea', 'number', 'email', 'tel', 'url', 'password',
    'date', 'time', 'datetime-local', 'select', 'multiselect',
    'autocomplete', 'checkbox', 'checkbox_group', 'radio', 'file',
    'repeater', 'selection_rows', 'static', 'hidden',
)
QUERY_MODES = (
    'rows', 'single', 'summary', 'compose', 'switch', 'series', 'union',
    'board', 'expand', 'aggregate', 'context', 'constant', 'service',
    'dynamic_fields',
)
FILTER_OPS = (
    'eq', 'ne', 'like', 'in', 'gte', 'lte', 'gt', 'lt', 'period',
    'in_query', 'exists', 'empty',
)
COMMAND_OPERATIONS = (
    'create', 'update', 'upsert', 'delete', 'soft_delete', 'settings',
    'service', 'notify',
)
PAGE_STATUSES = ('draft', 'published', 'archived')
ACTION_TYPES = ('command', 'link', 'route', 'endpoint', 'menu', 'modal')

_LOCAL_WIDGET_TYPES = (
    'metric', 'list', 'chart', 'detail', 'quick_actions', 'custom',
)
try:  # Runtime is the source of truth once the widget runtime lands.
    from hms.services.qf_language import WIDGET_TYPES as _runtime_widget_types
    WIDGET_TYPES = tuple(_runtime_widget_types)
except (ImportError, AttributeError):
    WIDGET_TYPES = _LOCAL_WIDGET_TYPES

WIDGET_COMMON_KEYS = (
    'type', 'title', 'subtitle', 'description', 'icon', 'col', 'permission',
    'params', 'link', 'url',
)
WIDGET_TYPE_KEYS = {
    'metric': ('query', 'value', 'expr', 'format', 'variant', 'empty'),
    'list': ('query', 'columns', 'limit', 'row_page', 'row_tab', 'row_param',
             'row_key', 'empty'),
    'chart': ('query', 'x', 'y'),
    'detail': ('query', 'fields', 'empty'),
    'quick_actions': ('actions',),
    'custom': ('key', 'query'),
}
# Every documented display-widget key (common keys plus every type-specific key).
WIDGET_KEYS = tuple(dict.fromkeys(
    WIDGET_COMMON_KEYS + tuple(
        name for names in WIDGET_TYPE_KEYS.values() for name in names)))
# Keys the structured widget form edits; the rest are preserved on edit.
WIDGET_MANAGED_KEYS = (
    'type', 'title', 'subtitle', 'description', 'icon', 'col', 'permission',
    'query', 'value', 'expr', 'format', 'variant', 'empty', 'link', 'url',
    'key',
)
TABLE_COLUMN_TYPES = (
    'integer', 'bigint', 'string', 'string(40)', 'string(80)', 'string(120)',
    'string(255)', 'text', 'boolean', 'date', 'time', 'timestamp',
    'datetime', 'float', 'numeric', 'numeric(12,2)', 'json', 'blob',
)
TAB_KEYS = ('key', 'label', 'icon', 'view', 'permission', 'default',
            'hidden', 'subtabs', 'params', 'badge', 'description')
VIEW_KEYS = (
    'type', 'query', 'action', 'start_action', 'permission', 'title',
    'layout', 'group_by', 'group_unit', 'summary_query', 'summary_layout',
    'search', 'filters', 'columns', 'fields', 'details', 'card',
    'row_page', 'row_endpoint', 'row_tab', 'row_param', 'row_key',
    'row_label', 'row_actions', 'row_links', 'empty', 'submit',
    'cancel_page', 'hidden', 'context', 'context_values', 'charts',
    'series', 'lanes', 'sections', 'tabs', 'permission_message',
    'actions', 'options', 'banner', 'description', 'expandable',
    'metrics', 'back_page', 'action_url', 'item_label', 'item_page',
    'item_param', 'summary', 'chart', 'table', 'widgets', 'widget',
)

# Keys the structured view form manages. Unknown keys are preserved on edit.
VIEW_MANAGED_KEYS = (
    'type', 'query', 'action', 'start_action', 'permission', 'title',
    'layout', 'group_by', 'summary_query', 'summary_layout', 'row_page',
    'row_tab', 'row_param', 'row_key', 'row_label', 'empty', 'submit',
    'cancel_page', 'permission_message', 'search', 'filters', 'details',
    'card', 'charts', 'sections', 'tabs', 'row_actions', 'row_links',
    'hidden', 'context', 'context_values', 'options', 'fields', 'columns',
    'widgets', 'widget',
)
QUERY_KEYS = (
    'permission', 'model', 'service', 'service_name', 'rows', 'single',
    'summary', 'compose', 'switch', 'series', 'union', 'board', 'expand',
    'aggregate', 'context', 'constant', 'filters', 'search',
    'search_param', 'search_from', 'order', 'limit', 'offset', 'paginate',
    'rows_only', 'distinct', 'lookups', 'relations', 'counts',
    'relation_aggregates', 'computed', 'chips', 'dynamic', 'row_class',
    'prepend_rows', 'extra_rows', 'post_filters', 'fallback',
    'fallback_when', 'ensure', 'group_by', 'key', 'index',
    'dynamic_fields',
)
QUERY_MANAGED_KEYS = (
    'model', 'permission', 'service', 'service_name', 'search_param',
    'search', 'limit', 'paginate', 'rows_only', 'distinct', 'rows',
    'filters', 'order', 'single', 'summary', 'compose', 'switch', 'series',
    'union', 'board', 'expand', 'aggregate', 'context', 'constant',
    'dynamic_fields',
)

COMMAND_KEYS = (
    'operation', 'model', 'service', 'service_name', 'permission',
    'all_permissions', 'any_permissions', 'fields', 'set', 'defaults',
    'required', 'validate', 'validate_fields', 'key', 'unique',
    'unique_error', 'upsert', 'upsert_key', 'lookup', 'related', 'children',
    'audit', 'events', 'session', 'result', 'settings', 'not_found',
    'active_field', 'expression_fields',
)
COMMAND_MANAGED_KEYS = (
    'operation', 'model', 'permission', 'service', 'service_name',
    'all_permissions', 'any_permissions', 'required', 'fields', 'defaults',
    'set', 'validate', 'key', 'unique', 'audit', 'related', 'children',
    'events', 'session', 'result', 'settings', 'lookup', 'upsert',
)

ACTION_KEYS = (
    'command', 'command_spec', 'permission', 'all_permissions',
    'any_permissions', 'required', 'message', 'redirect', 'type', 'label',
    'icon', 'variant', 'page', 'tab', 'params', 'url', 'endpoint',
    'confirm', 'success_url', 'hidden', 'context', 'method', 'style',
)
ACTION_MANAGED_KEYS = (
    'command', 'command_spec', 'permission', 'all_permissions',
    'any_permissions', 'required', 'message', 'redirect', 'method',
)

PAGE_ACTION_MANAGED_KEYS = (
    'label', 'type', 'icon', 'page', 'tab', 'url', 'endpoint', 'variant',
    'permission', 'confirm', 'target_page', 'target_endpoint', 'params',
)

EXPORT_KEYS = ('query', 'format', 'filename', 'permission', 'title', 'columns')
EXPORT_MANAGED_KEYS = EXPORT_KEYS
FIELD_KEYS = (
    'key', 'label', 'type', 'required', 'col', 'section', 'icon', 'help',
    'value', 'placeholder', 'rows', 'options', 'options_query',
    'options_value', 'options_label', 'options_params', 'depends_on',
    'free_text', 'live', 'fill', 'permission', 'edit_permission',
    'required_permission', 'fixed_by_permission', 'readonly_by_permission',
    'required_by_permission', 'options_by_permission', 'options_permission',
    'field_rules', 'access', 'hidden', 'readonly', 'multiple', 'size',
    'name', 'name_prefix', 'fields', 'row_inputs', 'label_column',
    'search_placeholder', 'format', 'width', 'align', 'sortable',
    'default', 'filter', 'empty', 'banner', 'expandable', 'group_unit',
    'metrics', 'back_page', 'action_url', 'item_label', 'item_page',
    'item_param', 'summary_layout', 'chart', 'table', 'row_endpoint',
)


TAB_MANAGED_KEYS = (
    'key', 'label', 'icon', 'view', 'permission', 'description', 'default',
    'hidden', 'params', 'subtabs',
)

FIELD_MANAGED_KEYS = (
    'key', 'type', 'label', 'section', 'icon', 'help', 'placeholder', 'value',
    'name', 'name_prefix', 'label_column', 'search_placeholder', 'format',
    'align', 'width', 'col', 'rows', 'size', 'required', 'readonly', 'hidden',
    'free_text', 'live', 'multiple', 'sortable', 'options', 'options_query',
    'options_value', 'options_label', 'options_params', 'fill', 'depends_on',
    'permission', 'edit_permission', 'required_permission',
    'fixed_by_permission', 'readonly_by_permission', 'required_by_permission',
    'options_by_permission', 'options_permission', 'access', 'field_rules',
    'default', 'filter', 'empty', 'use', 'with',
)


def _page_path(slug: str, filename: str) -> Path:
    if not filename or Path(filename).name != filename:
        raise QFBuilderError('invalid page filename')
    if not filename.endswith(('.yaml', '.yml')):
        filename += '.yaml'
    return _pages_dir(slug) / filename


def _page_doc(slug: str, filename: str) -> dict:
    data = load_page(slug, filename)
    if not isinstance(data, dict):
        raise QFBuilderError('page must be a mapping')
    return data


def _save_page_doc(slug: str, filename: str, data: dict,
                   validate: bool = False) -> dict:
    from hms.services.pages import (
        load_library_definitions, resolve_document, validate_page,
    )
    if validate:
        library = load_library_definitions(str(_pages_dir(slug)))
        resolved = resolve_document(data, library)
        project_q, project_c = _project_page_runtime(slug)
        validate_page(resolved,
                      extra_queries={**project_q, **(data.get('queries') or {})},
                      extra_commands={**project_c, **(data.get('commands') or {})})
    _write_yaml(_page_path(slug, filename), data)
    return data


def runtime_capabilities() -> dict:
    """Python connector query/command names available to imported projects."""
    from hms.services.qf_connectors import load_packs
    from hms.capabilities.registry import PYTHON_COMMANDS
    from hms.services.qf_queries import PYTHON_QUERIES
    load_packs()
    return {'queries': sorted(PYTHON_QUERIES),
            'commands': sorted(PYTHON_COMMANDS)}


def _runtime_names(slug: str) -> tuple[set, set]:
    data = _read_yaml(_project_path(slug) / 'qf' / 'runtime.yaml', {}) or {}
    return (set(data.get('queries') or []), set(data.get('commands') or []))


def global_runtime(slug: str) -> tuple[dict, dict]:
    """Public wrapper for shared fragment queries and commands."""
    queries, commands = _global_runtime(slug)
    runtime_queries, runtime_commands = _runtime_names(slug)
    for name in runtime_queries:
        queries.setdefault(name, {'external': True})
    for name in runtime_commands:
        commands.setdefault(name, {'external': True})
    return queries, commands


def _project_page_runtime(slug: str) -> tuple[dict, dict]:
    """Global + every project page's queries/commands.

    QF registers all pages' document-local functions on application start, so a
    page may reference a query or command declared by another page. Validation
    must use the same aggregate or it reports false missing names.
    """
    queries, commands = global_runtime(slug)
    for item in list_pages(slug):
        data = item.get('data') or {}
        queries.update(data.get('queries') or {})
        commands.update(data.get('commands') or {})
    return queries, commands


def _global_runtime(slug: str) -> tuple[dict, dict]:
    """Queries and commands declared by shared ``_*.yaml`` fragments."""
    folder = _pages_dir(slug)
    if not folder.is_dir():
        return {}, {}
    signature = _dir_signature(folder)
    return _cached(('global_runtime', slug), signature,
                   lambda: _global_runtime_uncached(folder))


def _global_runtime_uncached(folder: Path) -> tuple[dict, dict]:
    queries, commands = {}, {}
    for path in sorted(folder.glob('_*.yaml')) + sorted(folder.glob('_*.yml')):
        data = _read_yaml(path, {}) or {}
        if isinstance(data, dict):
            queries.update(data.get('queries') or {})
            commands.update(data.get('commands') or {})
    return queries, commands


def save_page_meta(slug: str, filename: str, meta: dict,
                   validate: bool = False) -> dict:
    data = _page_doc(slug, filename)
    page = data.setdefault('page', {})
    for key in ('key', 'name', 'description', 'icon', 'status'):
        if key in meta:
            data[key] = meta[key]
    if 'version' in meta:
        data['version'] = int(meta['version'] or 1)
    for key in ('title', 'subtitle'):
        if key in meta:
            page[key] = meta[key]
    return _save_page_doc(slug, filename, data, validate=validate)


def save_page_header_widgets(slug: str, filename: str, refs) -> dict:
    """Set or clear ``page.header_widgets`` (widget grid above the tab bar)."""
    data = _page_doc(slug, filename)
    page = data.setdefault('page', {})
    page.pop('header_widget', None)
    if refs in (None, '', []):
        page.pop('header_widgets', None)
    else:
        if not isinstance(refs, list):
            refs = [refs]
        page['header_widgets'] = refs
    return _save_page_doc(slug, filename, data)


def _upsert_list(items: list, spec: dict, original: str | None,
                 key: str = 'key') -> list:
    identity = spec.get(key) or original
    if not identity:
        raise QFBuilderError(f'element needs a {key}')
    index = None
    for position, item in enumerate(items):
        if item.get(key) == (original or identity):
            index = position
            break
    if index is None:
        items.append(spec)
    else:
        items[index] = spec
    return items


def save_tab(slug: str, filename: str, tab: dict,
             original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    tabs = data.setdefault('page', {}).setdefault('tabs', [])
    if not isinstance(tabs, list):
        raise QFBuilderError('page.tabs must be a list')
    _upsert_list(tabs, tab, original)
    return _save_page_doc(slug, filename, data)


def delete_tab(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    tabs = data.setdefault('page', {}).setdefault('tabs', [])
    data['page']['tabs'] = [tab for tab in tabs if tab.get('key') != key]
    return _save_page_doc(slug, filename, data)


def save_page_action(slug: str, filename: str, action: dict,
                     original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    actions = data.setdefault('page', {}).setdefault('actions', [])
    if not isinstance(actions, list):
        raise QFBuilderError('page.actions must be a list')
    _upsert_list(actions, action, original, key='label')
    return _save_page_doc(slug, filename, data)


def delete_page_action(slug: str, filename: str, label: str) -> dict:
    data = _page_doc(slug, filename)
    data.setdefault('page', {})['actions'] = [
        item for item in (data['page'].get('actions') or [])
        if item.get('label') != label]
    return _save_page_doc(slug, filename, data)


def save_view(slug: str, filename: str, key: str, spec: dict,
              original: str | None = None) -> dict:
    if not isinstance(spec, dict):
        raise QFBuilderError('view must be a mapping')
    data = _page_doc(slug, filename)
    views = data.setdefault('views', {})
    if original and original != key:
        views.pop(original, None)
        for tab in (data.get('page') or {}).get('tabs') or []:
            if tab.get('view') == original:
                tab['view'] = key
            for sub in tab.get('subtabs') or []:
                if sub.get('view') == original:
                    sub['view'] = key
    views[key] = spec
    return _save_page_doc(slug, filename, data)


def delete_view(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    views = data.setdefault('views', {})
    if key not in views:
        raise QFBuilderError(f'view {key!r} not found')
    views.pop(key)
    data['page']['tabs'] = [
        tab for tab in (data['page'].get('tabs') or [])
        if tab.get('view') != key]
    return _save_page_doc(slug, filename, data)


def save_view_field(slug: str, filename: str, view_key: str, field: dict,
                    index: int | None = None,
                    list_key: str = 'fields') -> dict:
    if not isinstance(field, dict) or not (field.get('key') or field.get('use')):
        raise QFBuilderError('field needs a key or a reusable definition')
    data = _page_doc(slug, filename)
    view = (data.get('views') or {}).get(view_key)
    if view is None:
        raise QFBuilderError(f'view {view_key!r} not found')
    items = view.setdefault(list_key, [])
    if not isinstance(items, list):
        raise QFBuilderError(f'view {view_key}.{list_key} must be a list')
    if index is not None:
        if index < 0 or index >= len(items):
            raise QFBuilderError('field index out of range')
        items[index] = field
    else:
        items.append(field)
    return _save_page_doc(slug, filename, data)


def delete_view_field(slug: str, filename: str, view_key: str,
                      index: int, list_key: str = 'fields') -> dict:
    data = _page_doc(slug, filename)
    view = (data.get('views') or {}).get(view_key)
    if view is None:
        raise QFBuilderError(f'view {view_key!r} not found')
    items = view.get(list_key) or []
    if index < 0 or index >= len(items):
        raise QFBuilderError('field index out of range')
    items.pop(index)
    return _save_page_doc(slug, filename, data)


def save_action(slug: str, filename: str, key: str, spec: dict,
                original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    actions = data.setdefault('actions', {})
    if original and original != key:
        actions.pop(original, None)
        for view in (data.get('views') or {}).values():
            for field_name in ('action', 'start_action'):
                if view.get(field_name) == original:
                    view[field_name] = key
    actions[key] = spec
    return _save_page_doc(slug, filename, data)


def delete_action(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    actions = data.setdefault('actions', {})
    actions.pop(key, None)
    return _save_page_doc(slug, filename, data)


def save_query(slug: str, filename: str, key: str, spec: dict,
               original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    queries = data.setdefault('queries', {})
    if original and original != key:
        queries.pop(original, None)
        data['views'] = {
            name: ({**view, 'query': key} if view.get('query') == original
                   else view)
            for name, view in (data.get('views') or {}).items()}
    queries[key] = spec
    return _save_page_doc(slug, filename, data)


def delete_query(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    queries = data.setdefault('queries', {})
    if key not in queries:
        raise QFBuilderError(f'query {key!r} not found')
    queries.pop(key)
    for view in (data.get('views') or {}).values():
        if view.get('query') == key:
            view.pop('query', None)
        if view.get('summary_query') == key:
            view.pop('summary_query', None)
    return _save_page_doc(slug, filename, data)


def save_command(slug: str, filename: str, key: str, spec: dict,
                 original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    commands = data.setdefault('commands', {})
    if original and original != key:
        commands.pop(original, None)
        for action in (data.get('actions') or {}).values():
            if action.get('command') == original:
                action['command'] = key
    commands[key] = spec
    return _save_page_doc(slug, filename, data)


def delete_command(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    data.setdefault('commands', {}).pop(key, None)
    return _save_page_doc(slug, filename, data)


def save_export(slug: str, filename: str, key: str, spec: dict,
                original: str | None = None) -> dict:
    data = _page_doc(slug, filename)
    exports = data.setdefault('exports', {})
    if original and original != key:
        exports.pop(original, None)
    exports[key] = spec
    return _save_page_doc(slug, filename, data)


def delete_export(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    data.setdefault('exports', {}).pop(key, None)
    return _save_page_doc(slug, filename, data)


def save_field_set(slug: str, filename: str, key: str, fields: list,
                   original: str | None = None) -> dict:
    if not isinstance(fields, list):
        raise QFBuilderError('field set must be a list of fields')
    data = _page_doc(slug, filename)
    sets = data.setdefault('field_sets', {})
    if original and original != key:
        sets.pop(original, None)
    sets[key] = fields
    return _save_page_doc(slug, filename, data)


WIDGET_KEY_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')


def _clean_widget_col(spec: dict) -> int:
    raw = spec.get('col', 4)
    if raw in (None, ''):
        raw = 4
    if isinstance(raw, bool):
        raise QFBuilderError('widget col must be a whole number from 1 to 12')
    try:
        col = int(raw)
    except (TypeError, ValueError) as exc:
        raise QFBuilderError(
            'widget col must be a whole number from 1 to 12') from exc
    if col < 1 or col > 12:
        raise QFBuilderError('widget col must be between 1 and 12')
    return col


def _rename_widget_refs(data: dict, old: str, new: str) -> None:
    """Keep view widget bindings pointing at a renamed widget."""
    for view in (data.get('views') or {}).values():
        if not isinstance(view, dict):
            continue
        if view.get('widget') == old:
            view['widget'] = new
        widgets = view.get('widgets')
        if isinstance(widgets, list):
            updated = []
            for item in widgets:
                if item == old:
                    updated.append(new)
                elif isinstance(item, dict) and item.get('widget') == old:
                    updated.append({**item, 'widget': new})
                else:
                    updated.append(item)
            view['widgets'] = updated


def _drop_widget_refs(data: dict, key: str) -> None:
    for view in (data.get('views') or {}).values():
        if not isinstance(view, dict):
            continue
        if view.get('widget') == key:
            view.pop('widget', None)
        widgets = view.get('widgets')
        if isinstance(widgets, list):
            view['widgets'] = [
                item for item in widgets
                if item != key
                and not (isinstance(item, dict) and item.get('widget') == key)]


def save_widget(slug: str, filename: str, widget: dict,
                original: str | None = None, *, key: str | None = None) -> dict:
    """Save a display widget under the page document's top-level ``widgets``.

    Widget definitions live in ``widgets: {name: {...}}``. The map name is
    passed as ``key`` (or derived from the widget for direct calls); the
    definition keeps type-specific keys such as ``columns``, ``actions``,
    ``fields`` and the custom widget's ``key`` untouched.
    """
    if not isinstance(widget, dict):
        raise QFBuilderError('widget must be a mapping')
    spec = copy.deepcopy(widget)
    kind = spec.get('type')
    explicit = (key or '').strip() if key is not None else ''
    if explicit:
        widget_key = explicit
    elif isinstance(spec.get('name'), str) and spec.get('name').strip():
        widget_key = spec.pop('name').strip()
    elif original:
        if kind != 'custom' and spec.get('key') \
                and str(spec.get('key')).strip() != original:
            widget_key = str(spec.pop('key')).strip()
        else:
            widget_key = original
    elif spec.get('key') and kind != 'custom':
        widget_key = str(spec.pop('key')).strip()
    elif spec.get('key') and kind == 'custom':
        widget_key = str(spec.get('key')).strip()
    else:
        widget_key = ''
    if not widget_key or not WIDGET_KEY_RE.match(widget_key):
        raise QFBuilderError(
            'widget needs a key (letters, numbers, dots, underscores, hyphens)')
    if kind not in WIDGET_TYPES:
        raise QFBuilderError(
            f'widget type must be one of {", ".join(WIDGET_TYPES)}')
    spec['col'] = _clean_widget_col(spec)
    data = _page_doc(slug, filename)
    widgets = data.setdefault('widgets', {})
    if not isinstance(widgets, dict):
        raise QFBuilderError('page.widgets must be a mapping')
    existing = widgets.get(original or widget_key)
    if original and original != widget_key:
        widgets.pop(original, None)
        _rename_widget_refs(data, original, widget_key)
    if isinstance(existing, dict):
        for existing_key, value in existing.items():
            if existing_key not in WIDGET_KEYS and existing_key not in spec:
                spec[existing_key] = value
    widgets[widget_key] = spec
    return _save_page_doc(slug, filename, data)


def delete_widget(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    widgets = data.setdefault('widgets', {})
    if not isinstance(widgets, dict):
        raise QFBuilderError('page.widgets must be a mapping')
    widgets.pop(key, None)
    _drop_widget_refs(data, key)
    return _save_page_doc(slug, filename, data)


def delete_field_set(slug: str, filename: str, key: str) -> dict:
    data = _page_doc(slug, filename)
    data.setdefault('field_sets', {}).pop(key, None)
    return _save_page_doc(slug, filename, data)


# ---------------------------------------------------------------------------
# Shared fragments (``_*.yaml`` libraries)
# ---------------------------------------------------------------------------

def list_fragments(slug: str) -> list[dict]:
    folder = _pages_dir(slug)
    if not folder.is_dir():
        return []
    signature = _dir_signature(folder)
    return _cached(('fragments', slug), signature,
                   lambda: _list_fragments_uncached(folder))


def _list_fragments_uncached(folder: Path) -> list[dict]:
    fragments = []
    for path in sorted(folder.glob('_*.yaml')):
        data = _read_yaml(path, {}) or {}
        fragments.append({
            'filename': path.name,
            'description': data.get('description', ''),
            'definitions': len(data.get('definitions') or {}),
            'queries': len(data.get('queries') or {}),
            'commands': len(data.get('commands') or {}),
            'widgets': len(data.get('widgets') or {}),
            'data': data,
        })
    return fragments


def load_fragment(slug: str, filename: str) -> dict:
    if not filename.startswith('_') or Path(filename).name != filename:
        raise QFBuilderError('fragments must be _*.yaml files')
    path = _pages_dir(slug) / filename
    data = _read_yaml(path, None)
    if data is None:
        raise QFBuilderError(f'fragment {filename!r} not found')
    return data


def save_fragment(slug: str, filename: str, data: dict) -> dict:
    if not filename.startswith('_') or not filename.endswith(('.yaml', '.yml')):
        raise QFBuilderError('fragments must be _*.yaml files')
    if Path(filename).name != filename:
        raise QFBuilderError('invalid fragment filename')
    if not isinstance(data, dict):
        raise QFBuilderError('fragment must be a mapping')
    for key in ('definitions', 'queries', 'commands', 'widgets'):
        if key in data and not isinstance(data[key], dict):
            raise QFBuilderError(f'fragment {key} must be a mapping')
    _write_yaml(_pages_dir(slug) / filename, data)
    return data


def delete_fragment(slug: str, filename: str) -> None:
    if not filename.startswith('_') or Path(filename).name != filename:
        raise QFBuilderError('fragments must be _*.yaml files')
    path = _pages_dir(slug) / filename
    if not path.is_file():
        raise QFBuilderError(f'fragment {filename!r} not found')
    path.unlink()


# ---------------------------------------------------------------------------
# Translation catalogs (qf/locales/<locale>.yaml)
# ---------------------------------------------------------------------------

def list_translation_catalogs(slug: str) -> list[dict]:
    """Metadata for every locale catalog in the project."""
    from hms.services.qf_i18n import catalog_metadata, list_catalog_locales, missing_key_report
    folder = _locales_dir(slug)
    if not folder.is_dir():
        return []
    source = _project_default_locale(slug)
    rows = []
    for locale in list_catalog_locales(folder):
        meta = catalog_metadata(locale, folder)
        report = missing_key_report(locale, source_locale=source, directory=folder)
        rows.append({
            'locale': locale,
            'name': meta['name'],
            'native_name': meta['native_name'],
            'direction': meta['direction'],
            'rtl': meta['rtl'],
            'fallback': meta['fallback'] or '',
            'messages': len(meta['messages']),
            'emails': len(meta['emails']),
            'notifications': len(meta['notifications']),
            'missing': report['missing_count'],
            'complete': report['complete'],
            'is_default': locale == source,
        })
    return rows


def load_translation_catalog(slug: str, locale: str) -> dict:
    from hms.services.qf_i18n import load_catalog_raw, validate_locale
    code = validate_locale(locale)
    data = load_catalog_raw(code, _locales_dir(slug))
    if data is None:
        raise QFBuilderError(f'locale catalog {code!r} not found')
    return copy.deepcopy(data)


def save_translation_catalog(slug: str, locale: str, data: dict) -> dict:
    from hms.services.qf_i18n import (
        clear_cache, validate_catalog_data, validate_locale,
    )
    code = validate_locale(locale)
    if not isinstance(data, dict):
        raise QFBuilderError('translation catalog must be a mapping')
    payload = copy.deepcopy(data)
    payload.setdefault('locale', code)
    errors = validate_catalog_data(payload, locale=code,
                                   directory=_locales_dir(slug))
    if errors:
        raise QFBuilderError('; '.join(errors))
    _write_yaml(_catalog_file(slug, code), payload)
    clear_cache()
    return copy.deepcopy(payload)


def create_translation_catalog(slug: str, locale: str, name: str | None = None,
                               native_name: str | None = None,
                               direction: str | None = None,
                               fallback: str | None = None) -> dict:
    from hms.services.qf_i18n import validate_locale
    code = validate_locale(locale)
    path = _catalog_file(slug, code)
    if path.is_file():
        raise QFBuilderError(f'locale catalog {code!r} already exists')
    if direction not in (None, 'ltr', 'rtl'):
        raise QFBuilderError('direction must be "ltr" or "rtl"')
    data = {
        'locale': code,
        'name': (name or code.upper()).strip(),
        'native_name': (native_name or name or code.upper()).strip(),
        'direction': direction or 'ltr',
        'rtl': direction == 'rtl',
        'fallback': fallback or None,
        'messages': {},
    }
    return save_translation_catalog(slug, code, data)


def save_translation_messages(slug: str, locale: str, messages: dict,
                              **metadata) -> dict:
    """Save the side-by-side messages table while preserving templates/extra."""
    from hms.services.qf_i18n import validate_locale
    code = validate_locale(locale)
    try:
        data = load_translation_catalog(slug, code)
    except QFBuilderError:
        data = {'locale': code, 'messages': {}}
    existing = data.get('messages') if isinstance(data.get('messages'), dict) else {}
    cleaned = {}
    for key, value in (messages or {}).items():
        key = str(key or '').strip()
        if not key:
            continue
        if value is None or str(value) == '':
            # Preserve structured plural mappings that the side-by-side table
            # displays read-only and edits through YAML.
            if isinstance(existing.get(key), dict):
                cleaned[key] = existing[key]
            continue
        cleaned[key] = str(value)
    for key, value in existing.items():
        if key not in cleaned and isinstance(value, dict):
            cleaned[key] = value
    data['messages'] = cleaned
    for field in ('name', 'native_name', 'direction', 'fallback'):
        if field in metadata:
            value = (metadata.get(field) or '').strip()
            if field == 'fallback':
                data['fallback'] = value or None
            elif field == 'direction':
                data['direction'] = value or 'ltr'
                data['rtl'] = data['direction'] == 'rtl'
            elif value:
                data[field] = value
    return save_translation_catalog(slug, code, data)


def delete_translation_catalog(slug: str, locale: str) -> None:
    from hms.services.qf_i18n import clear_cache, validate_locale
    code = validate_locale(locale)
    if code == _project_default_locale(slug):
        raise QFBuilderError('cannot delete the default project locale')
    path = _catalog_file(slug, code)
    if not path.is_file():
        raise QFBuilderError(f'locale catalog {code!r} not found')
    path.unlink()
    clear_cache()


def export_translation_catalog(slug: str, locale: str) -> bytes:
    from hms.services.qf_i18n import validate_locale
    code = validate_locale(locale)
    path = _catalog_file(slug, code)
    if not path.is_file():
        raise QFBuilderError(f'locale catalog {code!r} not found')
    return path.read_bytes()


def import_translation_catalog(slug: str, payload, locale: str | None = None,
                               overwrite: bool = True) -> dict:
    from hms.services.qf_i18n import validate_catalog_data, validate_locale
    if isinstance(payload, bytes):
        try:
            text = payload.decode('utf-8')
        except UnicodeDecodeError as exc:
            raise QFBuilderError('catalog file must be UTF-8 YAML') from exc
    else:
        text = str(payload or '')
    try:
        data = yaml.load(text, Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise QFBuilderError(f'Invalid YAML: {exc}') from exc
    if not isinstance(data, dict):
        raise QFBuilderError('translation catalog must be a YAML mapping')
    code = validate_locale(locale or data.get('locale'))
    path = _catalog_file(slug, code)
    if path.exists() and not overwrite:
        raise QFBuilderError(f'locale catalog {code!r} already exists')
    data.setdefault('locale', code)
    errors = validate_catalog_data(data, locale=code,
                                   directory=_locales_dir(slug))
    if errors:
        raise QFBuilderError('; '.join(errors))
    return save_translation_catalog(slug, code, data)


# ---------------------------------------------------------------------------
# Language manifest / parity
# ---------------------------------------------------------------------------

def language_manifest() -> dict:
    """Every QF language vocabulary plus its builder coverage.

    The runtime sets are the source of truth. A builder vocabulary that misses
    one of them is reported as a parity error instead of silently drifting.
    """
    from hms.services.pages import VIEW_TYPES as runtime_views
    from hms.services.qf_schema import COLUMN_KEYS, TYPE_NAMES

    parity: list[str] = []
    for view in sorted(runtime_views):
        if view not in VIEW_TYPES:
            parity.append(f'view type {view!r} is missing from the builder')
    for name in sorted(TYPE_NAMES):
        if not any(column.split('(')[0] == name for column in TABLE_COLUMN_TYPES):
            parity.append(f'column type {name!r} is missing from the builder')
    try:
        from hms.services.qf_language import WIDGET_TYPES as runtime_widgets
    except (ImportError, AttributeError):
        runtime_widgets = _LOCAL_WIDGET_TYPES
    for widget_type in sorted(runtime_widgets):
        if widget_type not in WIDGET_TYPES:
            parity.append(f'widget type {widget_type!r} is missing from the builder')
    try:
        from hms.services.qf_i18n import DISPLAY_FIELDS, list_catalog_locales
        localization = {
            'directory': 'qf/locales',
            'file_pattern': '<locale>.yaml',
            'catalog_keys': [
                'locale', 'name', 'native_name', 'direction', 'rtl',
                'fallback', 'digits', 'currency_symbol', 'currency_position',
                'date_format', 'datetime_format', 'months', 'messages',
                'emails', 'notifications'],
            'display_fields': sorted(DISPLAY_FIELDS),
            'key_suffix': '_key',
            'plural_forms': ['zero', 'one', 'two', 'few', 'many', 'other'],
            'expression_helpers': [
                't', 'translate', 'pluralize', 'ngettext', 'format_number',
                'format_money', 'format_date', 'format_datetime'],
            'locales': list_catalog_locales(),
        }
        localization_keys = list(localization['catalog_keys'])
    except Exception as exc:  # pragma: no cover - defensive import guard
        parity.append(f'localization runtime unavailable: {exc}')
        localization = {}
        localization_keys = []
    return {
        'view_types': list(VIEW_TYPES),
        'field_types': list(FIELD_TYPES),
        'query_modes': list(QUERY_MODES),
        'filter_ops': list(FILTER_OPS),
        'command_operations': list(COMMAND_OPERATIONS),
        'column_types': list(TABLE_COLUMN_TYPES),
        'page_statuses': list(PAGE_STATUSES),
        'action_types': list(ACTION_TYPES),
        'widget_types': list(WIDGET_TYPES),
        'widget_keys': list(WIDGET_KEYS),
        'widget_type_keys': {key: list(value)
                             for key, value in WIDGET_TYPE_KEYS.items()},
        'tab_keys': list(TAB_KEYS),
        'view_keys': list(VIEW_KEYS),
        'query_keys': list(QUERY_KEYS),
        'command_keys': list(COMMAND_KEYS),
        'action_keys': list(ACTION_KEYS),
        'export_keys': list(EXPORT_KEYS),
        'field_keys': list(FIELD_KEYS),
        'column_keys': sorted(COLUMN_KEYS),
        'localization': localization,
        'localization_keys': localization_keys,
        'parity_errors': parity,
        'coverage': [
            {'language': 'Page metadata', 'builder': 'Pages → Overview'},
            {'language': 'Tabs and subtabs', 'builder': 'Pages → Tabs'},
            {'language': 'Page header actions', 'builder': 'Pages → Tabs → Header actions'},
            {'language': 'View types and keys (15)', 'builder': 'Pages → Views'},
            {'language': 'Form/list/detail fields', 'builder': 'Pages → Views → Fields'},
            {'language': 'Actions (command specs, links)', 'builder': 'Pages → Actions'},
            {'language': 'Queries (all 14 modes)', 'builder': 'Pages → Queries'},
            {'language': 'Commands (all 8 operations)', 'builder': 'Pages → Commands'},
            {'language': 'Translation catalogs (qf/locales)', 'builder': 'Languages'},
            {'language': 'Localized labels (label_key / locale maps)', 'builder': 'Pages → Fields/Labels'},
            {'language': 'Email and notification templates', 'builder': 'Languages → YAML'},
            {'language': 'Exports', 'builder': 'Pages → Exports'},
            {'language': 'Reusable field sets', 'builder': 'Pages → Field sets'},
            {'language': 'Page widgets', 'builder': 'Page Studio → Widgets'},
            {'language': 'Services (qf or connector)', 'builder': 'Services'},
            {'language': 'Library fragments (_*.yaml)', 'builder': 'Fragments'},
            {'language': 'Raw YAML escape hatch', 'builder': 'Pages → Raw YAML'},
            {'language': 'Tables, columns, indexes, FKs', 'builder': 'Schema'},
            {'language': 'DB manifest (packs/files)', 'builder': 'Schema → Manifest'},
            {'language': 'Relations', 'builder': 'Relations'},
            {'language': 'CRUD + row/field rules', 'builder': 'Permissions'},
            {'language': 'Migrations and apply', 'builder': 'Migrations'},
        ],
    }


def load_page(slug: str, filename: str) -> dict:
    path = _pages_dir(slug) / filename
    if path.parent != _pages_dir(slug) or path.suffix not in ('.yaml', '.yml'):
        raise QFBuilderError('invalid page filename')
    data = _read_yaml_cached(path, None)
    if data is None:
        raise QFBuilderError(f'page {filename!r} not found')
    return copy.deepcopy(data)


def save_page(slug: str, filename: str, data: dict,
              validate: bool = True) -> dict:
    if not filename.endswith(('.yaml', '.yml')):
        filename += '.yaml'
    if Path(filename).name != filename or filename.startswith('_'):
        raise QFBuilderError('invalid page filename')
    if not isinstance(data, dict):
        raise QFBuilderError('page must be a mapping')
    _save_page_doc(slug, filename, data, validate=validate)
    return {'filename': filename, 'page': data}


def delete_page(slug: str, filename: str) -> None:
    path = _pages_dir(slug) / filename
    if path.parent != _pages_dir(slug) or path.name.startswith('_'):
        raise QFBuilderError('invalid page filename')
    if not path.is_file():
        raise QFBuilderError(f'page {filename!r} not found')
    path.unlink()


def _services_dir(slug: str) -> Path:
    return _project_path(slug) / 'qf' / 'services'


def list_services(slug: str) -> dict[str, dict]:
    from hms.services.qf_services import load_services
    return load_services(_services_dir(slug))


def load_service(slug: str, name: str) -> dict | None:
    return list_services(slug).get(name)


def save_service(slug: str, name: str, entry: dict,
                 original: str | None = None) -> dict:
    from hms.services.qf_services import QFServiceError, validate_definition
    name = (name or '').strip()
    if not name:
        raise QFBuilderError('service needs a key')
    errors = validate_definition(name, entry)
    if errors:
        raise QFBuilderError('; '.join(errors))
    folder = _services_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / '_services.yaml'
    data = _read_yaml(path, {'version': 1, 'services': {}}) or {}
    services = data.setdefault('services', {})
    keys = {key for key in (name, original) if key}
    services = {key: value for key, value in services.items()
                if key not in keys}
    for other_path in folder.glob('*.yaml'):
        if other_path == path:
            continue
        other = _read_yaml(other_path, None)
        if not isinstance(other, dict) or not isinstance(other.get('services'), dict):
            continue
        removed = False
        for key in keys:
            if key in other['services']:
                other['services'].pop(key)
                removed = True
        if removed:
            _write_yaml(other_path, other)
    services[name] = entry
    _write_yaml(path, {'version': data.get('version', 1),
                       'services': services})
    return entry


def delete_service(slug: str, name: str) -> None:
    folder = _services_dir(slug)
    found = False
    for path in sorted(folder.glob('*.yaml')):
        data = _read_yaml(path, {}) or {}
        services = data.get('services') or {}
        if name in services:
            services.pop(name)
            _write_yaml(path, {'version': data.get('version', 1),
                               'services': services})
            found = True
    if not found:
        raise QFBuilderError(f'service {name!r} not found')


def build_services(slug: str) -> dict:
    from hms.services.qf_services import load_services, validate_definition
    services = list_services(slug)
    errors = []
    for name, entry in services.items():
        errors.extend(validate_definition(name, entry))
    # Every page service reference must have a project definition.
    for item in list_pages(slug):
        data = item.get('data') or {}
        for section in ('queries', 'commands'):
            for name, spec in (data.get(section) or {}).items():
                if not isinstance(spec, dict) or not spec.get('service_name'):
                    continue
                if spec['service_name'] not in services:
                    errors.append(
                        f"{item['filename']}:{name}: service "
                        f"{spec['service_name']!r} has no project definition")
    from hms.services.qf_services import internal_connectors, is_external
    from hms.services.qf_bend import law_for
    internal = internal_connectors(services)
    bend_commands = {name: law_for(name) for name, entry in services.items()
                     if entry.get('provider', 'qf') == 'qf'
                     and entry.get('kind') in ('command', 'both')}
    lock = {
        'bend_validated_commands': len(bend_commands),
        'bend_laws': bend_commands,
        'version': 1,
        'service_count': len(services),
        'internal_connectors': len(internal),
        'external_connectors': sum(
            1 for name, entry in services.items()
            if entry.get('provider') == 'connector'
            and is_external(name, entry)),
        'internal_connector_names': internal,
        'query_services': sum(1 for entry in services.values()
                              if entry.get('kind', 'query') in ('query', 'both')),
        'command_services': sum(1 for entry in services.values()
                                if entry.get('kind') in ('command', 'both')),
        'declarative': sum(1 for entry in services.values()
                           if entry.get('provider', 'qf') == 'qf'),
        'connector': sum(1 for entry in services.values()
                         if entry.get('provider') == 'connector'),
        'services': {name: {'kind': entry.get('kind', 'query'),
                            'provider': entry.get('provider', 'qf')}
                     for name, entry in sorted(services.items())},
        'errors': errors,
    }
    _write_yaml(_project_path(slug) / 'qf' / 'services.lock.yaml', lock)
    return lock


def list_migrations(slug: str) -> list[dict]:
    from hms.services.qf_migrations import load_migrations
    folder = _migrations_dir(slug)
    try:
        migrations = load_migrations(folder)
    except Exception as exc:
        # A draft migration may still be mid-edit. Keep every file visible so
        # the author can open and fix it instead of losing the editor.
        result = []
        for path in sorted(folder.glob('*.yaml')):
            data = _read_yaml(path, {}) or {}
            try:
                operations = data.get('operations') or []
                count = len(operations) if isinstance(operations, list) else 0
            except Exception:
                count = 0
            result.append({'id': data.get('id', path.stem),
                           'description': data.get('description', ''),
                           'operations': count, 'filename': path.name,
                           'error': str(exc)})
        return result
    result = []
    for item in migrations:
        files = list(folder.glob(f'{item.id}*.yaml'))
        result.append({'id': item.id, 'description': item.description,
                       'operations': len(item.operations),
                       'filename': files[0].name if files else f'{item.id}.yaml'})
    return result


def load_migration(slug: str, filename: str) -> dict:
    path = _migrations_dir(slug) / filename
    if path.parent != _migrations_dir(slug):
        raise QFBuilderError('invalid migration filename')
    data = _read_yaml(path, None)
    if data is None:
        raise QFBuilderError(f'migration {filename!r} not found')
    return data


def _migration_name(slug: str, base: str) -> str:
    existing = list(_migrations_dir(slug).glob('*.yaml'))
    numbers = []
    for path in existing:
        match = re.match(r'^(\d{4})-', path.name)
        if match:
            numbers.append(int(match.group(1)))
    number = (max(numbers) + 1) if numbers else 1
    slug_part = _slug(base or 'migration').replace('_', '-')[:40]
    return f'{number:04d}-{slug_part}.yaml'


def create_migration(slug: str, name: str = '') -> dict:
    filename = _migration_name(slug, name)
    migration_id = filename[:-5]
    data = {'id': migration_id,
            'description': name or 'New migration',
            'operations': []}
    # A new migration starts as a draft so the author can open the editor
    # before it has operations. Saving it validates id, order and operations.
    _write_yaml(_migrations_dir(slug) / filename, data)
    return {'filename': filename, 'migration': data}


def save_migration(slug: str, filename: str, data: dict) -> dict:
    from hms.services.qf_migrations import QFMigrationError, load_migrations
    if Path(filename).name != filename or not filename.endswith('.yaml'):
        raise QFBuilderError('invalid migration filename')
    if not isinstance(data, dict):
        raise QFBuilderError('migration must be a mapping')
    folder = _migrations_dir(slug)
    path = folder / filename
    previous = path.read_bytes() if path.is_file() else None
    _write_yaml(path, data)
    try:
        load_migrations(folder)
    except QFMigrationError as exc:
        if previous is not None:
            path.write_bytes(previous)
        else:
            path.unlink(missing_ok=True)
        raise QFBuilderError(str(exc)) from exc
    return data


def delete_migration(slug: str, filename: str) -> None:
    from hms.services.qf_migrations import QFMigrationError, load_migrations
    folder = _migrations_dir(slug)
    path = folder / filename
    if Path(filename).name != filename or not path.is_file():
        raise QFBuilderError(f'migration {filename!r} not found')
    previous = path.read_bytes()
    path.unlink()
    try:
        load_migrations(folder)
    except QFMigrationError as exc:
        path.write_bytes(previous)
        raise QFBuilderError(str(exc)) from exc


def generate_baseline_migration(slug: str) -> dict:
    path = _migrations_dir(slug) / '0001-baseline.yaml'
    operations = [{'type': 'create_table', 'table': table}
                  for table in table_names(slug)]
    _write_yaml(path, {'id': '0001-baseline',
                       'description': 'Initial project schema',
                       'operations': operations})
    return {'id': '0001-baseline', 'operations': len(operations)}


# ---------------------------------------------------------------------------
# Validation / apply
# ---------------------------------------------------------------------------

def validate_page_definition(slug: str, filename: str) -> dict:
    """Validate one page against its project-local and runtime functions."""
    page_path = _pages_dir(slug) / filename
    signature = (_dir_signature(_pages_dir(slug)),
                 _files_signature([page_path]),
                 _files_signature([_project_path(slug) / 'qf' / 'runtime.yaml']))
    return _cached(('validate_page', slug, filename), signature,
                   lambda: _validate_page_definition_uncached(slug, filename))


def _validate_page_definition_uncached(slug: str, filename: str) -> dict:
    from hms.services.pages import (
        load_library_definitions, resolve_document, validate_page,
    )
    try:
        data = load_page(slug, filename)
        library = load_library_definitions(str(_pages_dir(slug)))
        resolved = resolve_document(data, library)
        queries, commands = _project_page_runtime(slug)
        validate_page(resolved,
                      extra_queries={**queries, **(data.get('queries') or {})},
                      extra_commands={**commands,
                                      **(data.get('commands') or {})})
        return {'ok': True, 'errors': [], 'warnings': [],
                'counts': {'tables': len(table_names(slug)),
                           'pages': 1, 'relations': len(load_relations(slug))}}
    except Exception as exc:
        return {'ok': False, 'errors': [str(exc)], 'warnings': [],
                'counts': {'tables': len(table_names(slug)), 'pages': 1,
                           'relations': len(load_relations(slug))}}


def validate_project(slug: str) -> dict:
    signature = (_dir_signature(_pages_dir(slug)),
                 _files_signature((_db_dir(slug)).rglob('*.yaml')),
                 _dir_signature(_locales_dir(slug)),
                 _files_signature([_project_path(slug) / 'app.yaml',
                                   _project_path(slug) / 'navigation.yaml',
                                   _project_path(slug) / 'qf' / 'runtime.yaml']))
    return _cached(('validate_project', slug), signature,
                   lambda: _validate_project_uncached(slug))


def _validate_project_uncached(slug: str) -> dict:
    from hms.services import qf_crud, qf_db, qf_rules, qf_schema
    from hms.services.pages import (
        load_library_definitions, resolve_document, validate_page,
    )
    errors: list[str] = []
    warnings: list[str] = []
    manifest = _manifest(slug)
    db_dir = _db_dir(slug)
    tables = table_names(slug)
    pages = []
    try:
        qf_db.validate(path=manifest)
    except Exception as exc:
        errors.append(f'schema registry: {exc}')
    try:
        qf_schema.load_schema(manifest)
    except Exception as exc:
        errors.append(f'schema: {exc}')
    try:
        errors.extend(qf_crud.validate(path=db_dir / 'permissions' / 'crud.yaml',
                                       db_dir=db_dir))
    except Exception as exc:
        errors.append(f'crud: {exc}')
    try:
        errors.extend(qf_rules.validate(path=db_dir / 'permissions' / 'rules.yaml',
                                        db_dir=db_dir))
    except Exception as exc:
        errors.append(f'rules: {exc}')
    library = load_library_definitions(str(_pages_dir(slug)))
    global_queries, global_commands = _project_page_runtime(slug)
    for item in list_pages(slug):
        try:
            resolved = resolve_document(item['data'], library)
            validate_page(
                resolved,
                extra_queries={**global_queries,
                               **(resolved.get('queries') or {})},
                extra_commands={**global_commands,
                                **(resolved.get('commands') or {})})
            pages.append(item['key'])
        except Exception as exc:
            errors.append(f"page {item['filename']}: {exc}")
    try:
        from hms.services.qf_services import validate as validate_services
        errors.extend(f'service: {error}'
                      for error in validate_services(_services_dir(slug)))
    except Exception as exc:
        errors.append(f'services: {exc}')
    for fragment in list_fragments(slug):
        payload = fragment['data']
        if not isinstance(payload, dict):
            errors.append(f"fragment {fragment['filename']}: must be a mapping")
            continue
        for key in ('definitions', 'queries', 'commands'):
            if key in payload and not isinstance(payload[key], dict):
                errors.append(
                    f"fragment {fragment['filename']}: {key} must be a mapping")
    try:
        from hms.services.qf_i18n import validate_catalog_data, list_catalog_locales, load_catalog_raw
        folder = _locales_dir(slug)
        for locale in list_catalog_locales(folder):
            catalog = load_catalog_raw(locale, folder) or {}
            for error in validate_catalog_data(catalog, locale=locale,
                                               directory=folder):
                errors.append(f'locales/{locale}: {error}')
    except Exception as exc:
        errors.append(f'locales: {exc}')
    try:
        from hms.services.qf_migrations import load_migrations
        load_migrations(_migrations_dir(slug))
    except Exception as exc:
        errors.append(f'migrations: {exc}')
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'counts': {'tables': len(tables), 'pages': len(pages),
                   'relations': len(load_relations(slug))},
    }


def _engine(slug: str):
    return create_engine(f'sqlite:///{_project_path(slug) / "app.db"}',
                         future=True)


def schema_diff(slug: str) -> dict:
    from hms.services import qf_schema
    schema = qf_schema.load_schema(_manifest(slug))
    diff = qf_schema.diff_schema(_engine(slug), schema)
    return {key: value for key, value in diff.items()}


def apply_schema(slug: str, allow_destructive: bool = False) -> dict:
    from hms.services import qf_migrations, qf_schema
    validation = validate_project(slug)
    if not validation['ok']:
        return {'ok': False, 'validation': validation}
    schema = qf_schema.load_schema(_manifest(slug))
    engine = _engine(slug)
    ensured = qf_schema.auto_migrate(engine, schema,
                                     allow_destructive=allow_destructive)
    migrations = qf_migrations.apply(
        engine, allow_destructive=allow_destructive, schema=schema,
        directory=_migrations_dir(slug))
    return {'ok': True, 'schema': ensured, 'migrations': migrations}


def migration_status(slug: str) -> dict:
    from hms.services import qf_migrations
    return qf_migrations.status(_engine(slug), directory=_migrations_dir(slug))


# ---------------------------------------------------------------------------
# Data explorer
# ---------------------------------------------------------------------------

def _table_meta(slug: str, table: str):
    from hms.services import qf_schema
    schema = qf_schema.load_schema(_manifest(slug))
    if table not in schema:
        raise QFBuilderError(f'unknown table {table!r}')
    return qf_schema.build_metadata(schema).tables[table]


def list_rows(slug: str, table: str, limit: int = 50,
              offset: int = 0) -> dict:
    meta = _table_meta(slug, table)
    engine = _engine(slug)
    with engine.connect() as conn:
        rows = conn.execute(select(meta).limit(max(1, min(limit, 200)))
                            .offset(max(0, offset))).mappings().all()
        total = conn.execute(select(func.count()).select_from(meta)).scalar() or 0
    return {'table': table, 'columns': list(meta.c.keys()),
            'rows': [dict(row) for row in rows], 'total': total}


def insert_row(slug: str, table: str, data: dict) -> dict:
    meta = _table_meta(slug, table)
    values = {key: value for key, value in data.items() if key in meta.c}
    if not values:
        raise QFBuilderError('no valid columns supplied')
    engine = _engine(slug)
    with engine.begin() as conn:
        result = conn.execute(insert(meta).values(**values))
    return {'inserted': result.inserted_primary_key[0]
            if result.inserted_primary_key else None}


def update_row(slug: str, table: str, row_id: int, data: dict) -> dict:
    meta = _table_meta(slug, table)
    values = {key: value for key, value in data.items() if key in meta.c}
    if not values:
        raise QFBuilderError('no valid columns supplied')
    engine = _engine(slug)
    with engine.begin() as conn:
        result = conn.execute(update(meta).where(meta.c.id == row_id)
                              .values(**values))
    return {'updated': result.rowcount}


def delete_row(slug: str, table: str, row_id: int) -> dict:
    meta = _table_meta(slug, table)
    engine = _engine(slug)
    with engine.begin() as conn:
        result = conn.execute(delete(meta).where(meta.c.id == row_id))
    return {'deleted': result.rowcount}


# ---------------------------------------------------------------------------
# Export / import
# ---------------------------------------------------------------------------

def export_project(slug: str) -> bytes:
    path = _project_path(slug)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for item in path.rglob('*'):
            if item.is_file() and item.name != 'app.db':
                archive.write(item, item.relative_to(path))
    return buffer.getvalue()


def import_project(data: bytes, name: str | None = None) -> dict:
    import tempfile
    with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
        archive = Path(tmp) / 'project.zip'
        archive.write_bytes(data)
        base = Path(tmp).resolve()
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                target = (base / member.filename).resolve()
                if target != base and base not in target.parents:
                    raise QFBuilderError(
                        f'archive entry escapes the project: {member.filename}')
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as source, target.open('wb') as sink:
                    shutil.copyfileobj(source, sink)
        app = _read_yaml(Path(tmp) / 'app.yaml', {}) or {}
        app = app.get('app', app) if isinstance(app, dict) else {}
        slug = _slug(name or app.get('name') or 'imported')
        target = _project_path(slug)
        if target.exists():
            raise QFBuilderError(f'project {slug!r} already exists')
        shutil.copytree(tmp, target, ignore=shutil.ignore_patterns('project.zip'))
    return project_summary(slug)
