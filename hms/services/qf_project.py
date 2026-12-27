"""Project configuration, scaffolding and validation helpers for the QF CLI.

This module is engine/tooling code.  It never owns pages, routes or domain
behaviour: it reads ``qf.project.yaml``, validates the declarative project with
the same runtime validators used by the application/builder, and copies the
bundled starter templates.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
HMS_ROOT = Path(__file__).resolve().parents[1]
SCAFFOLD_DIR = HMS_ROOT / 'scaffold'
VERSION = '1.1.0'
TEMPLATES = ('starter', 'warehouse_erp')
SLUG_RE = re.compile(r'^[a-z][a-z0-9_-]{0,60}$')
MODULE_RE = re.compile(r'^[a-z][a-z0-9_]{1,50}$')
DEFAULT_PACKS = ['core_platform']
YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)


class QFProjectError(Exception):
    """A project config, scaffold or validation operation is invalid."""


# ---------------------------------------------------------------------------
# YAML helpers
# ---------------------------------------------------------------------------

def read_yaml(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        data = yaml.load(path.read_text(encoding='utf-8'), Loader=YAML_LOADER)
    except yaml.YAMLError as exc:
        raise QFProjectError(f'{path}: invalid YAML: {exc}') from exc
    return default if data is None else data


def dump_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=YAML_DUMPER, sort_keys=False,
                     allow_unicode=True, default_flow_style=False)


def write_yaml(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(dump_yaml(data), encoding='utf-8')
    tmp.replace(path)


def slugify(value: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', (value or '').lower()).strip('-')
    slug = slug[:60]
    if not slug or not SLUG_RE.fullmatch(slug):
        raise QFProjectError(
            f'invalid project name {value!r}: use letters, digits, "-" or "_"')
    return slug


def screen_name(value: str) -> str:
    """Human-friendly project title from a slug or display name."""
    words = re.split(r'[-_\s]+', value.strip())
    return ' '.join(word[:1].upper() + word[1:] for word in words if word) or value


# ---------------------------------------------------------------------------
# Project model
# ---------------------------------------------------------------------------

@dataclass
class Project:
    root: Path
    config_path: Path | None
    config: dict = field(default_factory=dict)
    legacy: bool = False

    @property
    def name(self) -> str:
        return str(self.config.get('name') or screen_name(self.root.name))

    @property
    def slug(self) -> str:
        return str(self.config.get('slug') or self.root.name)

    @property
    def version(self) -> str:
        return str(self.config.get('version') or '0.1.0')

    @property
    def template(self) -> str:
        return str(self.config.get('template') or 'custom')

    @property
    def packs(self) -> list[str]:
        value = self.config.get('packs')
        if isinstance(value, str):
            packs = [part.strip() for part in value.split(',') if part.strip()]
        elif isinstance(value, list):
            packs = [str(part).strip() for part in value if str(part).strip()]
        else:
            packs = []
        return packs or list(DEFAULT_PACKS)

    @property
    def seed_profile(self) -> str:
        return str(self.config.get('seed_profile') or 'starter')

    @property
    def paths(self) -> dict[str, Path]:
        configured = self.config.get('paths') if isinstance(
            self.config.get('paths'), dict) else {}

        def resolve(key: str, default: str) -> Path:
            raw = configured.get(key, default)
            path = Path(str(raw))
            return (self.root / path).resolve() if not path.is_absolute() else path

        return {
            'app': resolve('app', 'qf'),
            'db': resolve('db', 'qf/db'),
            'pages': resolve('pages', 'pages'),
            'services': resolve('services', 'qf/services'),
            'migrations': resolve('migrations', 'qf/db/migrations'),
            'tests': resolve('tests', 'tests'),
        }

    @property
    def db_dir(self) -> Path:
        return self.paths['db']

    @property
    def manifest(self) -> Path:
        return self.db_dir / 'manifest.yaml'

    @property
    def pages_dir(self) -> Path:
        return self.paths['pages']

    @property
    def services_dir(self) -> Path:
        return self.paths['services']

    @property
    def migrations_dir(self) -> Path:
        return self.paths['migrations']

    def raw_database_url(self) -> str:
        return str(self.config.get('database_url')
                   or 'sqlite:///instance/app.db')

    def database_url(self, override: str | None = None) -> str:
        return resolve_database_url(self.root, override or self.raw_database_url())

    def sqlite_path(self, override: str | None = None) -> Path | None:
        url = self.database_url(override)
        return sqlite_path_from_url(url)


def resolve_database_url(root: Path, url: str) -> str:
    """Resolve relative SQLite URLs against the project root.

    Flask-SQLAlchemy resolves relative SQLite paths against Flask's
    ``instance_path``, which for the packaged app is unrelated to the project
    directory.  Resolving here gives every CLI/dev/test command the same
    project-local absolute URL.
    """
    value = str(url or '').strip()
    if not value:
        value = 'sqlite:///instance/app.db'
    value = value.replace('${PROJECT_DIR}', str(root.resolve()))
    if value.startswith('postgres://'):
        return 'postgresql://' + value[len('postgres://'):]
    if value.startswith('sqlite:///'):
        raw = value[len('sqlite:///'):]
        raw_path, sep, query = raw.partition('?')
        if raw_path in (':memory:', '') or raw_path.startswith('file:'):
            return value
        if raw_path.startswith('/'):
            return value
        path = (root / raw_path).resolve()
        resolved = 'sqlite:///' + str(path)
        return resolved + ('?' + query if sep else '')
    return value


def sqlite_path_from_url(url: str) -> Path | None:
    if not str(url).startswith('sqlite:///'):
        return None
    raw = str(url)[len('sqlite:///'):].split('?', 1)[0]
    if raw.startswith('/'):
        return Path(raw)
    return None


def ensure_database_parent(project: Project, database_url: str | None = None) -> None:
    path = sqlite_path_from_url(project.database_url(database_url))
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)


def load_project(path: str | Path | None = None, require: bool = True) -> Project:
    target = Path(path).expanduser() if path else Path.cwd()
    target = target.resolve()
    if target.is_file():
        if target.name != 'qf.project.yaml':
            raise QFProjectError(f'{target}: expected qf.project.yaml')
        config_path = target
        root = target.parent
    else:
        config_path = target / 'qf.project.yaml'
        root = target
    if config_path.is_file():
        data = read_yaml(config_path, {}) or {}
        if not isinstance(data, dict):
            raise QFProjectError(f'{config_path}: top level must be a mapping')
        return Project(root=root, config_path=config_path, config=data)
    if (root / 'qf' / 'db' / 'manifest.yaml').is_file() or (
            root / 'qf' / 'db' / 'tables').is_dir():
        # Allow legacy/reference projects (such as examples/warehouse_erp) to
        # be validated before they gain a qf.project.yaml.
        return Project(root=root, config_path=None,
                       config={'name': screen_name(root.name),
                               'slug': root.name,
                               'template': 'custom'}, legacy=True)
    if require:
        raise QFProjectError(
            f'no qf.project.yaml found in {root}; run `qf new` first or pass '
            '--project PATH')
    return Project(root=root, config_path=None, config={})


def load_project_config(project: Project) -> dict:
    return dict(project.config or {})


# ---------------------------------------------------------------------------
# Environment + subprocess helpers
# ---------------------------------------------------------------------------

def profile_config(project: Project, profile: str = 'development') -> dict:
    profiles = project.config.get('profiles') or {}
    if not isinstance(profiles, dict):
        return {}
    value = profiles.get(profile) or {}
    return dict(value) if isinstance(value, dict) else {}


def project_env(project: Project, *, database_url: str | None = None,
                profile: str = 'development',
                auto_migrate: bool | None = None) -> dict[str, str]:
    env = os.environ.copy()
    profile_cfg = profile_config(project, profile)
    nested_env = profile_cfg.get('env')
    if isinstance(nested_env, dict):
        for key, value in nested_env.items():
            env[str(key)] = str(value)
    for key, value in profile_cfg.items():
        if key == 'env':
            continue
        if isinstance(value, bool):
            env[key] = '1' if value else '0'
        elif value is not None and not isinstance(value, (dict, list)):
            env[key] = str(value)
    qf_paths = project.paths
    env['QF_PROJECT_DIR'] = str(project.root)
    env['QF_APP_DIR'] = str(qf_paths['app'])
    env['QF_DB_DIR'] = str(qf_paths['db'])
    env['QF_DB_MANIFEST'] = str(project.manifest)
    env['QF_PAGES_DIR'] = str(qf_paths['pages'])
    env['QF_SERVICES_DIR'] = str(qf_paths['services'])
    env['QF_PACKS'] = ','.join(project.packs)
    env['QF_SEED_PROFILE'] = project.seed_profile
    env['QF_PROJECT_TEMPLATE'] = project.template
    env['DATABASE_URL'] = project.database_url(database_url)
    if profile == 'production':
        env.setdefault('FLASK_ENV', 'production')
    elif profile == 'test':
        env['FLASK_ENV'] = 'testing'
    else:
        env.setdefault('FLASK_ENV', 'development')
    if auto_migrate is not None:
        env['QF_AUTO_MIGRATE'] = '1' if auto_migrate else '0'
    elif 'QF_AUTO_MIGRATE' not in env:
        enabled = profile_cfg.get('auto_migrate', True)
        env['QF_AUTO_MIGRATE'] = '1' if enabled else '0'
    # Project-local packs win over globally installed packs, while the source
    # root makes `python -m hms.cli` work from a checkout before installation.
    pythonpath = [str(project.root), str(ROOT)]
    existing = env.get('PYTHONPATH')
    if existing:
        pythonpath.append(existing)
    env['PYTHONPATH'] = os.pathsep.join(
        dict.fromkeys(part for part in pythonpath if part))
    env.setdefault('SECRET_KEY', 'qf-project-dev-secret')
    return env


def run_cli_subprocess(args: list[str], env: dict[str, str],
                       cwd: Path, capture: bool = False) -> subprocess.CompletedProcess:
    command = [sys.executable, '-m', 'hms.cli'] + list(args)
    return subprocess.run(command, cwd=str(cwd), env=env,
                          capture_output=capture, text=True)


# ---------------------------------------------------------------------------
# Scaffolding
# ---------------------------------------------------------------------------

def _copy_template_tree(source: Path, target: Path) -> None:
    if not source.is_dir():
        raise QFProjectError(f'scaffold template not found: {source}')
    shutil.copytree(source, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc',
                                                  '*.db', '*.db-wal',
                                                  '*.db-shm', '.venv'))


def _replace_placeholders(root: Path, replacements: dict[str, str]) -> None:
    for path in root.rglob('*'):
        if not path.is_file():
            continue
        if path.suffix.lower() not in ('.yaml', '.yml', '.md', '.py', '.sh',
                                       '.txt', '.toml', '.json'):
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        updated = text
        for key, value in replacements.items():
            updated = updated.replace(key, value)
        if updated != text:
            path.write_text(updated, encoding='utf-8')


def _run_script() -> str:
    return '''#!/usr/bin/env bash
# Generated by `qf new`. Run `./run.sh validate`, `./run.sh test`, `./run.sh dev`
# or `./run.sh db reset` from this project directory.
set -euo pipefail
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT"
if [ "${1:-}" = "serve" ]; then
  shift
  set -- dev "$@"
fi
if command -v qf >/dev/null 2>&1; then
  exec qf "$@"
fi
exec "${PYTHON:-python3}" -m hms.cli "$@"
'''


def template_source(name: str) -> Path | None:
    """Return the bundled source directory for a scaffold template."""
    if name == 'starter':
        return SCAFFOLD_DIR / name
    if name == 'warehouse_erp':
        return ROOT / 'examples' / name
    return None


def _project_config(project: Project, target_name: str, template: str,
                    database_url: str | None = None) -> dict:
    # Store the URL as configured (the default is relative to the project
    # root).  ``Project.database_url``/``project_env`` resolve relative SQLite
    # paths to absolute project-local paths before Flask-SQLAlchemy sees them,
    # keeping the generated config portable if the project is moved.
    url = str(database_url or 'sqlite:///instance/app.db').strip()
    if url.startswith('postgres://'):
        url = 'postgresql://' + url[len('postgres://'):]
    return {
        'name': project.name,
        'slug': project.slug,
        'version': '0.1.0',
        'template': template,
        'description': f'{project.name} — QF {template} project',
        'qf_version': VERSION,
        'database_url': url,
        'packs': ['core_platform'],
        'seed_profile': 'warehouse' if template == 'warehouse_erp' else 'starter',
        'paths': {
            'app': 'qf',
            'db': 'qf/db',
            'pages': 'pages',
            'services': 'qf/services',
            'tests': 'tests',
        },
        'profiles': {
            'development': {
                'debug': True,
                'auto_migrate': True,
                'env': {
                    'FLASK_ENV': 'development',
                    'SECRET_KEY': 'qf-development-secret',
                    'QF_BEND_REQUIRED': '1',
                },
            },
            'production': {
                'debug': False,
                'auto_migrate': True,
                'env': {
                    'FLASK_ENV': 'production',
                    'SECRET_KEY': 'change-this-production-secret',
                },
            },
            'test': {
                'debug': False,
                'auto_migrate': False,
                'env': {
                    'FLASK_ENV': 'testing',
                    'QF_AUTO_MIGRATE': '0',
                },
            },
        },
    }


def _write_permissions_for_tables(db_dir: Path, table_names: list[str]) -> None:
    crud: dict[str, dict] = {}
    rules: dict[str, dict] = {}
    for table in sorted(table_names):
        crud[table] = {
            'read': ['Admin', 'User'],
            'create': ['Admin'],
            'update': ['Admin'],
            'delete': [] if table == 'audit_logs' else ['Admin'],
        }
        rules[table] = {
            'read': "actor.has('view_dashboard')",
            'create': "actor.has('manage_data')",
            'update': "actor.has('manage_data')",
            'delete': "actor.has('manage_data')",
        }
    write_yaml(db_dir / 'permissions' / 'crud.yaml',
               {'version': 1, 'tables': crud})
    write_yaml(db_dir / 'permissions' / 'rules.yaml', {
        'version': 1,
        'rules': rules,
        'fields': {
            'starter_items.unit_price': {
                'write': "actor.has('manage_data')",
            },
            'starter_items.quantity': {
                'write': "actor.has('manage_data')",
            },
        },
    })


def _refresh_schema_derived_files(project: Project) -> None:
    """Regenerate permissions and the baseline migration from the schema."""
    from hms.services.qf_db import load_tables

    tables = load_tables(path=project.manifest)
    names = list(tables)
    _write_permissions_for_tables(project.db_dir, names)
    migrations_dir = project.migrations_dir
    baseline = migrations_dir / '0001-baseline.yaml'
    write_yaml(baseline, {
        'id': '0001-baseline',
        'description': 'Initial project schema',
        'operations': [{'type': 'create_table', 'table': name}
                       for name in names],
    })


def create_project(name: str, *, directory: str | Path | None = None,
                   template: str = 'starter', force: bool = False,
                   database_url: str | None = None) -> dict:
    if template not in TEMPLATES:
        raise QFProjectError(
            f'unknown template {template!r}; available: {", ".join(TEMPLATES)}')
    if directory is None:
        slug = slugify(name)
        target = (Path.cwd() / slug).resolve()
    else:
        target = Path(directory).expanduser().resolve()
        slug = slugify(target.name) if target.name else slugify(name)
    if target.exists() and any(target.iterdir()):
        if not force:
            raise QFProjectError(
                f'destination already exists and is not empty: {target}')
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    display_name = name.strip() or screen_name(slug)
    project = Project(root=target, config_path=None, config={
        'name': display_name, 'slug': target.name,
    })
    project.config = _project_config(project, target.name, template, database_url)

    if template == 'starter':
        _copy_template_tree(template_source('starter'), target)
        core_source = ROOT / 'qf' / 'db' / 'tables' / 'core.yaml'
        if not core_source.is_file():
            raise QFProjectError(f'bundled core schema is missing: {core_source}')
        (target / 'qf' / 'db' / 'tables').mkdir(parents=True, exist_ok=True)
        core_data = read_yaml(core_source, {}) or {}
        app_data = read_yaml(target / 'qf' / 'db' / 'tables' / 'app.yaml',
                             {}) or {}
        known_tables = set((core_data.get('tables') or {})) | set(
            (app_data.get('tables') or {}))
        for table_spec in (core_data.get('tables') or {}).values():
            if not isinstance(table_spec, dict):
                continue
            table_spec['foreign_keys'] = [
                fk for fk in (table_spec.get('foreign_keys') or [])
                if str((fk or {}).get('target', '')).split('.')[0]
                in known_tables
            ]
        write_yaml(target / 'qf' / 'db' / 'tables' / 'core.yaml', core_data)
    else:
        example = template_source('warehouse_erp')
        _copy_template_tree(example, target)
        overlay = SCAFFOLD_DIR / 'warehouse_erp'
        if overlay.is_dir():
            _copy_template_tree(overlay, target)

    replacements = {
        '__PROJECT_NAME__': display_name,
        '__PROJECT_SLUG__': target.name,
        '__PROJECT_SHORT_NAME__': (display_name[:24] or target.name[:24]),
    }
    _replace_placeholders(target, replacements)
    (target / 'instance').mkdir(parents=True, exist_ok=True)
    # Make sure a clean checkout keeps the instance dir without a database.
    (target / 'instance' / '.gitkeep').touch()
    write_yaml(target / 'qf.project.yaml', project.config)
    run_script = target / 'run.sh'
    run_script.write_text(_run_script(), encoding='utf-8')
    os.chmod(run_script, 0o755)
    if template == 'starter':
        # The starter template gets a schema-derived permission contract for
        # every core + app table, so validators report zero errors.
        from hms.services.qf_db import load_tables
        from hms.services.qf_schema import load_schema
        try:
            tables = load_tables(path=project.manifest)
            load_schema(project.manifest)
        except Exception as exc:
            raise QFProjectError(f'starter schema is invalid: {exc}') from exc
        _write_permissions_for_tables(project.db_dir, list(tables))
        baseline = project.migrations_dir / '0001-baseline.yaml'
        write_yaml(baseline, {
            'id': '0001-baseline',
            'description': 'Initial starter project schema',
            'operations': [{'type': 'create_table', 'table': name}
                           for name in sorted(tables)],
        })
    # Canonicalise the copied template YAML so `qf fmt --check` is clean on a
    # brand-new project.
    format_project(project)
    ensure_database_parent(project)
    return project_summary(project)


def project_summary(project: Project) -> dict:
    return {
        'name': project.name,
        'slug': project.slug,
        'template': project.template,
        'version': project.version,
        'path': str(project.root),
        'database_url': project.database_url(),
        'packs': project.packs,
        'config': str(project.config_path or project.root / 'qf.project.yaml'),
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _class_name(table_name: str) -> str:
    return ''.join(part.capitalize() for part in table_name.split('_'))


def _known_models(schema: dict) -> set[str]:
    names: set[str] = set()
    for table in schema:
        names.add(table)
        names.add(_class_name(table))
        if table.endswith('s'):
            names.add(_class_name(table[:-1]))
        # Common explicit model aliases from the core platform.
    names.update({'User', 'Role', 'Catalog', 'CatalogItem', 'AuditLog',
                  'QrokflowPage', 'QrokflowWidget', 'FileUpload',
                  'SystemSetting', 'WorkflowDefinition', 'WorkflowInstance',
                  'WorkflowTask', 'WorkflowEvent', 'WorkflowAttachment'})
    return names


def _walk_models(value: Any, path: str, known: set[str], errors: list[str]) -> None:
    if isinstance(value, dict):
        model = value.get('model')
        if isinstance(model, str) and model.strip():
            if model not in known:
                errors.append(f'{path}: unknown model {model!r}')
        for key, child in value.items():
            _walk_models(child, f'{path}.{key}' if path else str(key),
                         known, errors)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_models(child, f'{path}[{index}]', known, errors)


def _validate_command_spec(name: str, spec: Any, known: set[str],
                           errors: list[str], source: str) -> None:
    where = f'{source} command {name}'
    if not isinstance(spec, dict):
        errors.append(f'{where}: must be a mapping')
        return
    if 'kind' in spec:
        errors.append(
            f"{where}: unsupported key 'kind'; use operation: create|update|"
            "delete|soft_delete|upsert")
    if 'input' in spec:
        errors.append(f"{where}: unsupported key 'input'; use fields mapping")
    operation = spec.get('operation')
    if operation is not None and operation not in (
            'create', 'update', 'upsert', 'delete', 'soft_delete',
            'settings', 'session'):
        errors.append(f'{where}: unsupported operation {operation!r}')
    if 'fields' in spec and not isinstance(spec['fields'], dict):
        errors.append(f'{where}: fields must be a mapping')
    if 'required' in spec and not isinstance(spec['required'], list):
        errors.append(f'{where}: required must be a list')
    _walk_models(spec, where, known, errors)


def _validate_query_spec(name: str, spec: Any, known: set[str],
                         errors: list[str], source: str) -> None:
    where = f'{source} query {name}'
    if not isinstance(spec, dict):
        errors.append(f'{where}: must be a mapping')
        return
    _walk_models(spec, where, known, errors)


def _validate_pages(project: Project, known_models: set[str],
                    errors: list[str], warnings: list[str]) -> int:
    from hms.services.pages import (
        load_library_definitions, resolve_document, validate_page,
    )

    pages_dir = project.pages_dir
    if not pages_dir.is_dir():
        errors.append(f'pages directory not found: {pages_dir}')
        return 0
    try:
        library = load_library_definitions(str(pages_dir))
    except Exception as exc:
        errors.append(f'pages library: {exc}')
        library = {}
    global_queries: dict = {}
    global_commands: dict = {}
    for path in sorted(pages_dir.glob('_*.yaml')) + sorted(pages_dir.glob('_*.yml')):
        try:
            payload = read_yaml(path, {})
        except QFProjectError as exc:
            errors.append(f'fragment {path.name}: {exc}')
            continue
        if not isinstance(payload, dict):
            errors.append(f'fragment {path.name}: must be a mapping')
            continue
        for key in ('definitions', 'queries', 'commands'):
            if key in payload and not isinstance(payload[key], dict):
                errors.append(f'fragment {path.name}: {key} must be a mapping')
        for key, spec in (payload.get('queries') or {}).items():
            global_queries[str(key)] = spec
            _validate_query_spec(str(key), spec, known_models, errors,
                                 f'fragment {path.name}')
        for key, spec in (payload.get('commands') or {}).items():
            global_commands[str(key)] = spec
            _validate_command_spec(str(key), spec, known_models, errors,
                                   f'fragment {path.name}')
    page_files = [path for path in sorted(pages_dir.glob('*.yaml'))
                  if not path.name.startswith('_')]
    page_files += [path for path in sorted(pages_dir.glob('*.yml'))
                   if not path.name.startswith('_')]
    valid_pages = 0
    for path in page_files:
        try:
            raw = read_yaml(path, {})
            if not isinstance(raw, dict):
                raise QFProjectError('top level must be a mapping')
            resolved = resolve_document(raw, library)
            queries = {**global_queries, **(resolved.get('queries') or {})}
            commands = {**global_commands, **(resolved.get('commands') or {})}
            validate_page(resolved, extra_queries=queries,
                          extra_commands=commands)
            for name, spec in (resolved.get('queries') or {}).items():
                _validate_query_spec(str(name), spec, known_models, errors,
                                     f'page {path.name}')
            for name, spec in (resolved.get('commands') or {}).items():
                _validate_command_spec(str(name), spec, known_models, errors,
                                       f'page {path.name}')
            for name, spec in (resolved.get('actions') or {}).items():
                if not isinstance(spec, dict):
                    continue
                inline = spec.get('command_spec')
                if isinstance(inline, dict):
                    _validate_command_spec(
                        f'{name}.command_spec', inline, known_models, errors,
                        f'page {path.name}')
            valid_pages += 1
        except Exception as exc:
            errors.append(f'page {path.name}: {exc}')
    return valid_pages


def _validate_navigation(project: Project, errors: list[str]) -> int:
    page_keys = set()
    if project.pages_dir.is_dir():
        for path in list(project.pages_dir.glob('*.yaml')) + list(
                project.pages_dir.glob('*.yml')):
            if path.name.startswith('_'):
                continue
            try:
                doc = read_yaml(path, {}) or {}
                if isinstance(doc, dict) and doc.get('key'):
                    page_keys.add(str(doc['key']))
            except QFProjectError:
                pass
    nav_path = project.paths['app'] / 'navigation.yaml'
    if not nav_path.is_file():
        errors.append(f'navigation file not found: {nav_path}')
        return 0
    try:
        data = read_yaml(nav_path, {}) or {}
    except QFProjectError as exc:
        errors.append(f'navigation: {exc}')
        return 0
    if not isinstance(data, dict):
        errors.append(f'{nav_path}: top level must be a mapping')
        return 0
    nav = data.get('navigation', data)
    groups = nav.get('groups') if isinstance(nav, dict) else None
    if not isinstance(groups, list):
        errors.append(f'{nav_path}: navigation.groups must be a list')
        return 0
    count = 0
    for group in groups:
        if not isinstance(group, dict):
            errors.append(f'{nav_path}: navigation group must be a mapping')
            continue
        for item in group.get('items') or []:
            count += 1
            if not isinstance(item, dict):
                errors.append(f'{nav_path}: navigation item must be a mapping')
                continue
            page = item.get('page')
            if page and page_keys and str(page) not in page_keys:
                errors.append(
                    f'{nav_path}: navigation item references unknown page {page!r}')
    return count


def validate_project(project: Project) -> dict:
    from hms.services import qf_crud, qf_db, qf_rules, qf_schema
    from hms.services.qf_services import load_services, validate as validate_services

    errors: list[str] = []
    warnings: list[str] = []
    checks: dict[str, dict] = {}
    counts: dict[str, int] = {}

    manifest = project.manifest
    db_dir = project.db_dir
    if not manifest.is_file():
        errors.append(f'manifest not found: {manifest}')
        checks['registry'] = {'ok': False}
        checks['schema'] = {'ok': False}
    else:
        try:
            registry = qf_db.validate(path=manifest)
            checks['registry'] = {
                'ok': True,
                'tables': registry['tables'],
                'relations': registry['relations'],
            }
            counts['tables'] = registry['tables']
            counts['relations'] = registry['relations']
        except Exception as exc:
            errors.append(f'schema registry: {exc}')
            checks['registry'] = {'ok': False}
        try:
            schema = qf_schema.load_schema(manifest)
            checks['schema'] = {'ok': True, 'tables': len(schema)}
            counts['tables'] = len(schema)
        except Exception as exc:
            errors.append(f'schema: {exc}')
            checks['schema'] = {'ok': False}
            # Keep validating page/service model references against the table
            # names we can still read from the registry, so one bad column type
            # does not hide unrelated problems or flood the report.
            try:
                schema = {name: {} for name in
                          qf_db.load_tables(path=manifest)}
            except Exception:
                schema = {}
    schema = schema if 'schema' in locals() else {}

    # Permissions
    try:
        permissions_dir = qf_crud.permissions_dir(db_dir)
    except Exception:
        permissions_dir = db_dir / 'permissions'
    crud_path = permissions_dir / 'crud.yaml'
    try:
        crud_errors = qf_crud.validate(path=crud_path, db_dir=db_dir)
    except Exception as exc:
        crud_errors = [str(exc)]
    errors.extend(f'crud: {error}' for error in crud_errors)
    checks['crud'] = {'ok': not crud_errors, 'errors': len(crud_errors)}
    rules_path = permissions_dir / 'rules.yaml'
    try:
        rules_errors = qf_rules.validate(path=rules_path, db_dir=db_dir)
    except Exception as exc:
        rules_errors = [str(exc)]
    errors.extend(f'rules: {error}' for error in rules_errors)
    checks['rules'] = {'ok': not rules_errors, 'errors': len(rules_errors)}

    # Services
    service_errors: list[str] = []
    services: dict = {}
    try:
        service_errors = validate_services(project.services_dir)
        services = load_services(project.services_dir)
    except Exception as exc:
        service_errors = [str(exc)]
    errors.extend(f'service: {error}' for error in service_errors)
    checks['services'] = {'ok': not service_errors,
                          'count': len(services)}
    counts['services'] = len(services)

    known_models = _known_models(schema)
    for name, entry in services.items():
        spec = entry.get('spec')
        entry_kind = entry.get('kind', 'query')
        if isinstance(spec, dict):
            _validate_query_spec(str(name), spec, known_models, errors,
                                 'service')
            if entry_kind in ('command', 'both') or 'kind' in spec or 'input' in spec:
                _validate_command_spec(str(name), spec, known_models, errors,
                                       'service')
        command_spec = entry.get('command_spec')
        if isinstance(command_spec, dict):
            _validate_command_spec(str(name), command_spec, known_models,
                                   errors, 'service')

    # Pages + fragments
    before = len(errors)
    page_count = _validate_pages(project, known_models, errors, warnings)
    checks['pages'] = {'ok': len(errors) == before, 'count': page_count}
    counts['pages'] = page_count

    nav_count = _validate_navigation(project, errors)
    counts['navigation_items'] = nav_count

    # Migrations (optional directory for legacy/reference projects)
    if project.migrations_dir.is_dir():
        try:
            from hms.services.qf_migrations import load_migrations
            migrations = load_migrations(project.migrations_dir)
            checks['migrations'] = {'ok': True, 'count': len(migrations)}
            counts['migrations'] = len(migrations)
        except Exception as exc:
            errors.append(f'migrations: {exc}')
            checks['migrations'] = {'ok': False}
    else:
        warnings.append(
            f'no migrations directory at {project.migrations_dir}; app schema '
            'autogeneration will still work')
        checks['migrations'] = {'ok': True, 'count': 0}
        counts['migrations'] = 0

    # App identity YAML
    app_path = project.paths['app'] / 'app.yaml'
    if not app_path.is_file():
        errors.append(f'app config not found: {app_path}')
        checks['app'] = {'ok': False}
    else:
        try:
            app_data = read_yaml(app_path, {}) or {}
            if not isinstance(app_data, dict):
                errors.append(f'{app_path}: top level must be a mapping')
                checks['app'] = {'ok': False}
            else:
                checks['app'] = {'ok': True}
        except QFProjectError as exc:
            errors.append(f'app config: {exc}')
            checks['app'] = {'ok': False}

    available = available_packs()
    missing_packs = [name for name in project.packs if name not in available]
    if missing_packs:
        errors.append(
            'packs: configured runtime pack(s) not available: '
            + ', '.join(missing_packs))
    checks['packs'] = {
        'ok': not missing_packs,
        'enabled': list(project.packs),
        'available': sorted(available),
    }

    model_errors = [error for error in errors if 'unknown model' in error]
    checks['models'] = {'ok': not model_errors, 'known': len(known_models),
                        'errors': len(model_errors)}
    counts['checks'] = len(checks)
    return {
        'ok': not errors,
        'errors': errors,
        'warnings': warnings,
        'counts': counts,
        'checks': checks,
    }


# ---------------------------------------------------------------------------
# Formatting / lint
# ---------------------------------------------------------------------------

def project_yaml_files(project: Project) -> list[Path]:
    paths: set[Path] = set()
    for folder in (project.paths['app'], project.db_dir, project.pages_dir,
                   project.services_dir):
        if folder.is_dir():
            paths.update(folder.rglob('*.yaml'))
            paths.update(folder.rglob('*.yml'))
    if project.config_path and project.config_path.is_file():
        paths.add(project.config_path)
    return sorted(paths)


def format_project(project: Project, check: bool = False) -> dict:
    changed: list[str] = []
    unchanged = 0
    for path in project_yaml_files(project):
        data = read_yaml(path, {})
        canonical = dump_yaml(data)
        current = path.read_text(encoding='utf-8')
        if canonical != current:
            changed.append(str(path.relative_to(project.root)))
            if not check:
                path.write_text(canonical, encoding='utf-8')
        else:
            unchanged += 1
    return {
        'ok': not (check and changed),
        'check': check,
        'changed': changed,
        'unchanged': unchanged,
        'files': len(changed) + unchanged,
    }


# ---------------------------------------------------------------------------
# Pack management
# ---------------------------------------------------------------------------

def runtime_packs_root() -> Path:
    """Directory that holds the runtime Python pack packages."""
    candidate = ROOT / 'packs'
    if candidate.is_dir():
        return candidate
    try:
        import packs as _packs  # noqa: F401
        for location in getattr(_packs, '__path__', []):
            path = Path(location)
            if path.is_dir():
                return path
    except Exception:
        pass
    return candidate


def _pack_info(folder: Path) -> dict:
    name = folder.name
    description = ''
    init = folder / '__init__.py'
    if init.is_file():
        try:
            text = init.read_text(encoding='utf-8')
            match = re.search(r'^\s*"""([^"\n]+)', text)
            if match:
                description = match.group(1).strip()
        except OSError:
            pass
    has_connectors = (folder / 'connectors' / '__init__.py').is_file()
    return {
        'name': name,
        'description': description or f'{name} QF runtime pack',
        'connectors': has_connectors,
        'services': (folder / 'services').is_dir(),
        'models': (folder / 'models.py').is_file(),
        'permissions': (folder / 'permissions.py').is_file(),
        'files': [str(path.relative_to(folder))
                  for path in sorted(folder.rglob('*')) if path.is_file()
                  and '__pycache__' not in path.parts and '.pyc' not in path.suffix],
    }


def available_packs() -> dict[str, Path]:
    """Discover bundled/importable runtime packs under ``packs/<name>``."""
    base = runtime_packs_root()
    result: dict[str, Path] = {}
    if base.is_dir():
        for path in sorted(base.iterdir()):
            if not path.is_dir() or path.name.startswith(('.', '_')):
                continue
            if path.name == '__pycache__':
                continue
            # Runtime loading imports ``packs.<name>.connectors`` and calls its
            # ``register()``; require that module so listing/install/validation
            # only treats loadable packs as available.
            if (path / 'connectors' / '__init__.py').is_file():
                result[path.name] = path
    return result


def validate_pack_names(names) -> None:
    """Raise QFProjectError unless every name is a valid available pack."""
    sources = available_packs()
    for name in names:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name or ''):
            raise QFProjectError(f'invalid pack name {name!r}')
        if name not in sources:
            raise QFProjectError(
                f'unknown runtime pack {name!r}; available: '
                f'{", ".join(sorted(sources)) or "none"}')


def list_packs(project: Project | None = None) -> list[dict]:
    """List runtime packs and whether each is enabled for *project*.

    Runtime packs are Python packages under ``packs/<name>`` loaded through
    ``QF_PACKS``.  They are not vendored into project directories; enabling a
    pack records it in ``qf.project.yaml``'s ``packs`` list.
    """
    runtime = available_packs()
    enabled = set(project.packs) if project else set()
    project_path = str(project.root) if project else None
    rows = []
    for name in sorted(runtime):
        source = runtime[name]
        info = _pack_info(source)
        rows.append({
            'name': name,
            'description': info['description'],
            'connectors': info['connectors'],
            'services': info['services'],
            'models': info['models'],
            'permissions': info['permissions'],
            'available': True,
            'installed': True,
            'enabled': name in enabled if project else False,
            'source': 'runtime',
            'path': str(source),
            'runtime_path': str(source),
            'project': project_path,
            'files': len(info['files']),
        })
    for name in sorted(enabled - set(runtime)):
        rows.append({
            'name': name,
            'description': '',
            'connectors': False,
            'services': False,
            'models': False,
            'permissions': False,
            'available': False,
            'installed': False,
            'enabled': True,
            'source': 'missing',
            'path': None,
            'runtime_path': None,
            'project': project_path,
            'files': 0,
        })
    return rows


def install_pack(project: Project, name: str) -> dict:
    """Enable a runtime pack for *project*.

    The pack's Python package stays in the QF runtime (``packs/<name>``); the
    command only records the pack in ``qf.project.yaml`` so ``QF_PACKS`` loads
    it for this project.  No project-local copy is created.
    """
    validate_pack_names([name])
    source = available_packs()[name]
    config = dict(project.config)
    packs = list(project.packs)
    already_enabled = name in packs
    if not already_enabled:
        packs.append(name)
    config['packs'] = packs
    config_path = project.config_path or (project.root / 'qf.project.yaml')
    if not config_path.exists() or project.config_path is None:
        config.setdefault('name', project.name)
        config.setdefault('slug', project.slug)
        config.setdefault('template', project.template)
    write_yaml(config_path, config)
    project.config = config
    project.config_path = config_path
    return {
        'name': name,
        'installed': True,
        'enabled': True,
        'already_enabled': already_enabled,
        'source': str(source),
        'runtime_path': str(source),
        'packs': packs,
        'config': str(config_path),
    }


# ---------------------------------------------------------------------------
# Archive export
# ---------------------------------------------------------------------------

def export_project(project: Project, output: str | Path | None = None,
                   fmt: str = 'zip') -> dict:
    import zipfile
    fmt = (fmt or 'zip').lower()
    if fmt not in ('zip',):
        if fmt in ('tar', 'tar.gz', 'tgz'):
            raise QFProjectError(
                'tar archives are not supported yet; use --format zip')
        raise QFProjectError(f'unsupported archive format {fmt!r}')
    if output is None:
        target = project.root.parent / f'{project.slug}-{project.version}.zip'
    else:
        target = Path(output).expanduser()
        if not target.is_absolute():
            target = (Path.cwd() / target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    excluded = {'.git', '.venv', '__pycache__', 'dist', 'node_modules'}
    files = []
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(project.root.rglob('*')):
            if not path.is_file():
                continue
            rel = path.relative_to(project.root)
            if any(part in excluded for part in rel.parts):
                continue
            if path.suffix in ('.db', '.sqlite') or path.name.endswith(
                    ('-wal', '-shm')):
                continue
            archive.write(path, rel.as_posix())
            files.append(rel.as_posix())
    return {
        'ok': True,
        'path': str(target),
        'files': len(files),
        'bytes': target.stat().st_size,
    }


# ---------------------------------------------------------------------------
# Deploy adapters
# ---------------------------------------------------------------------------

DEPLOY_ADAPTERS = ('local', 'docker', 'systemd')


def deploy_project(project: Project, adapter: str | None = None,
                   dry_run: bool = False, host: str = '127.0.0.1',
                   port: int = 5000) -> dict:
    config = project.config.get('deploy') if isinstance(
        project.config.get('deploy'), dict) else {}
    chosen = (adapter or config.get('adapter') or 'local').lower()
    if chosen not in DEPLOY_ADAPTERS:
        raise QFProjectError(
            f'unknown deploy adapter {chosen!r}; available: '
            f'{", ".join(DEPLOY_ADAPTERS)}')
    deploy_dir = project.root / 'deploy'
    files: dict[str, str] = {}
    commands: list[str] = []
    if chosen == 'local':
        files['run.sh'] = (
            '#!/usr/bin/env bash\n'
            'set -euo pipefail\n'
            f'cd "{project.root}"\n'
            'exec qf dev --host "${QF_HOST:-' + host + '}" '
            '--port "${QF_PORT:-' + str(port) + '}"\n'
        )
        commands.append(f'QF_HOST={host} QF_PORT={port} ./deploy/run.sh')
    elif chosen == 'docker':
        files['Dockerfile'] = (
            'FROM python:3.12-slim\n'
            'WORKDIR /app\n'
            'COPY . /app\n'
            'RUN pip install --no-cache-dir qf\n'
            'ENV QF_HOST=0.0.0.0 QF_PORT=5000\n'
            'EXPOSE 5000\n'
            f'CMD ["qf", "dev", "--host", "0.0.0.0", "--port", "{port}"]\n'
        )
        files['docker-compose.yml'] = (
            'services:\n'
            '  app:\n'
            '    build:\n'
            '      context: ..\n'
            '      dockerfile: deploy/Dockerfile\n'
            '    environment:\n'
            '      QF_HOST: 0.0.0.0\n'
            f'      QF_PORT: "{port}"\n'
            '    ports:\n'
            f'      - "{port}:{port}"\n'
            '    volumes:\n'
            '      - ../instance:/app/instance\n'
        )
        commands.append('docker compose -f deploy/docker-compose.yml up --build')
    else:
        unit = project.slug.replace('_', '-')
        files[f'{unit}.service'] = (
            '[Unit]\n'
            f'Description={project.name} (QF)\n'
            'After=network.target\n\n'
            '[Service]\n'
            f'WorkingDirectory={project.root}\n'
            f'Environment=QF_HOST={host}\n'
            f'Environment=QF_PORT={port}\n'
            f'ExecStart=/usr/bin/env qf dev --host {host} --port {port}\n'
            'Restart=on-failure\n\n'
            '[Install]\n'
            'WantedBy=multi-user.target\n'
        )
        commands.append(f'sudo cp deploy/{unit}.service /etc/systemd/system/ && '
                        f'sudo systemctl enable --now {unit}.service')
    written = []
    if not dry_run:
        deploy_dir.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            path = deploy_dir / name
            path.write_text(content, encoding='utf-8')
            if name.endswith('.sh'):
                os.chmod(path, 0o755)
            written.append(str(path.relative_to(project.root)))
    return {
        'ok': True,
        'adapter': chosen,
        'dry_run': dry_run,
        'files': written if not dry_run else [f'deploy/{name}' for name in files],
        'commands': commands,
        'config': config,
    }


# ---------------------------------------------------------------------------
# Doctor
# ---------------------------------------------------------------------------

def doctor_project(project: Project, profile: str = 'development') -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail,
                       'required': bool(required)})

    add('python', sys.version_info >= (3, 11),
        f'Python {sys.version.split()[0]} (requires >=3.11)')
    add('qf_version', True, f'qf {VERSION}')
    add('project_config', project.config_path is not None or project.legacy,
        str(project.config_path or 'legacy project layout (no qf.project.yaml)'))
    app_cfg = project.paths['app'] / 'app.yaml'
    add('app_config', app_cfg.is_file(), str(app_cfg))
    nav = project.paths['app'] / 'navigation.yaml'
    add('navigation', nav.is_file(), str(nav))
    add('manifest', project.manifest.is_file(), str(project.manifest))
    add('pages_dir', project.pages_dir.is_dir(), str(project.pages_dir))
    add('services_dir', project.services_dir.is_dir(),
        str(project.services_dir), required=False)
    validation = validate_project(project)
    add('validate', validation['ok'],
        f"{len(validation['errors'])} error(s)")
    url = project.database_url()
    add('database_url', bool(url), url)
    parent_ok = True
    parent_detail = 'non-SQLite database'
    sqlite_path = project.sqlite_path()
    if sqlite_path is not None:
        parent = sqlite_path.parent
        if not parent.is_dir():
            parent_ok = False
            parent_detail = (f'{parent} does not exist '
                             '(run `qf db reset` to initialise)')
        else:
            try:
                probe = parent / f'.qf-write-{os.getpid()}'
                probe.write_text('ok', encoding='utf-8')
                probe.unlink()
            except OSError as exc:
                parent_ok = False
                parent_detail = f'{parent}: {exc}'
            else:
                parent_detail = f'{parent} is writable'
    add('database_dir', parent_ok, parent_detail)
    db_ok = True
    db_detail = 'database connection available'
    if sqlite_path is not None and not sqlite_path.exists():
        db_detail = f'{sqlite_path} not initialised (run `qf db reset`)'
    else:
        try:
            from sqlalchemy import create_engine, text
            engine = create_engine(url, future=True)
            with engine.connect() as conn:
                conn.execute(text('SELECT 1'))
            engine.dispose()
        except Exception as exc:
            db_ok = False
            db_detail = str(exc)
    add('database', db_ok, db_detail)
    available = available_packs()
    missing_packs = [name for name in project.packs if name not in available]
    packs_detail = (f"enabled: {', '.join(project.packs)}; "
                    f"runtime: {', '.join(sorted(available))}")
    if missing_packs:
        packs_detail += f"; missing: {', '.join(missing_packs)}"
    add('packs', not missing_packs, packs_detail)
    template_dirs = {name: template_source(name) for name in TEMPLATES}
    templates_ok = all(source is not None and source.is_dir()
                       for source in template_dirs.values())
    add('templates', templates_ok,
        ', '.join(name for name, source in template_dirs.items()
                  if source is not None and source.is_dir()))
    add('migrations', project.migrations_dir.is_dir(),
        str(project.migrations_dir), required=False)
    failed = [item for item in checks if item['required'] and not item['ok']]
    return {
        'ok': not failed,
        'project': project_summary(project),
        'checks': checks,
        'passed': len(checks) - len(failed),
        'total': len(checks),
        'failed': [item['name'] for item in failed],
    }


# ---------------------------------------------------------------------------
# Database actions (run in a fresh subprocess)
# ---------------------------------------------------------------------------

def _seed_project(actor_id: int | None = None) -> dict:
    from hms.extensions import db
    from hms.models import Role, User
    from hms.services.qf_permission_catalog import (
        DB_ADMIN_ROLES, DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS,
    )
    from hms.services.pages import sync_pages
    from werkzeug.security import generate_password_hash

    created_roles = 0
    for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=name).first()
        if role is None:
            role = Role(name=name, is_system_role=True,
                        table_permissions={}, module_permissions={})
            db.session.add(role)
            created_roles += 1
        role.description = ROLE_DESCRIPTIONS.get(name, role.description)
        role.permissions = {permission: True
                            for permission in sorted(permission_names)}
        role.is_db_admin = name in DB_ADMIN_ROLES
        role.is_system_role = True
    db.session.flush()
    admin_role = Role.query.filter_by(name='Admin').first()
    username = os.environ.get('ADMIN_USERNAME', 'admin')
    password = os.environ.get('ADMIN_PASSWORD', 'admin123')
    email = os.environ.get('ADMIN_EMAIL', 'admin@qf.local')
    user = User.query.filter_by(username=username).first()
    created_admin = user is None
    if user is None:
        user = User(
            username=username, email=email,
            password_hash=generate_password_hash(password),
            first_name='System', last_name='Administrator',
            employee_id='EMP-0001', role_id=admin_role.id, active=True,
        )
        db.session.add(user)
    else:
        user.password_hash = generate_password_hash(password)
        user.active = True
        user.role_id = admin_role.id
    db.session.flush()
    pages = sync_pages(actor_id=user.id)
    db.session.commit()
    return {
        'roles': created_roles,
        'admin': username,
        'admin_created': created_admin,
        'pages': len(pages),
    }


def internal_db_action(action: str, project: Project, *,
                       database_url: str | None = None,
                       destructive: bool = False) -> dict:
    """Execute db reset/migrate/status with env already configured."""
    from sqlalchemy import create_engine, inspect
    from hms.services import qf_migrations, qf_schema

    url = (project.database_url(database_url) if database_url
           else os.environ.get('DATABASE_URL') or project.database_url())
    url = resolve_database_url(project.root, url)
    os.environ['DATABASE_URL'] = url
    sqlite_path = sqlite_path_from_url(url)
    if action != 'status' and sqlite_path is not None:
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    if action == 'status':
        schema = qf_schema.load_schema(project.manifest)
        if sqlite_path is not None and not sqlite_path.exists():
            pending_specs = []
            if project.migrations_dir.is_dir():
                try:
                    pending_specs = [item.id for item in
                                     qf_migrations.load_migrations(
                                         project.migrations_dir)]
                except Exception:
                    pending_specs = []
            return {
                'action': 'status',
                'database': url,
                'exists': False,
                'in_sync': False,
                'tables': {'expected': len(schema), 'live': 0,
                           'missing': len(schema)},
                'missing_tables': sorted(schema),
                'migrations': {'total': len(pending_specs),
                               'applied': [], 'pending': pending_specs,
                               'failed': [], 'in_sync': len(pending_specs) == 0},
            }
        engine = create_engine(url, future=True)
        try:
            diff = qf_schema.diff_schema(engine, schema)
            migration_report = (
                qf_migrations.status(engine, directory=project.migrations_dir)
                if project.migrations_dir.is_dir()
                else {'migrations': [], 'applied': [], 'pending': [],
                      'failed': [], 'total': 0, 'in_sync': True})
            live_tables = len(inspect(engine).get_table_names())
        finally:
            engine.dispose()
        dirty = any((diff['missing_tables'], diff['missing_columns'],
                     diff['missing_indexes'],
                     diff['missing_unique_constraints'],
                     diff['type_mismatches'],
                     diff['nullability_mismatches']))
        return {
            'action': 'status',
            'database': url,
            'exists': True,
            'in_sync': not dirty and migration_report.get('in_sync', True),
            'tables': {'expected': len(schema), 'live': live_tables,
                       'missing': len(diff['missing_tables'])},
            'missing_tables': diff['missing_tables'],
            'missing_columns': diff['missing_columns'],
            'migrations': migration_report,
        }

    if action == 'reset' and sqlite_path is not None:
        for suffix in ('', '-wal', '-shm'):
            Path(str(sqlite_path) + suffix).unlink(missing_ok=True)

    # Import the runtime after the environment is configured.
    from hms import create_app
    from hms.extensions import db

    app = create_app(auto_migrate=False)
    result: dict[str, Any] = {'action': action, 'database': url}
    with app.app_context():
        schema = qf_schema.load_schema(project.manifest)
        if action == 'reset':
            if db.engine.dialect.name == 'sqlite':
                with db.engine.begin() as conn:
                    conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
                    db.metadata.drop_all(bind=conn)
                    remaining = inspect(conn).get_table_names()
                    for table_name in remaining:
                        conn.exec_driver_sql(
                            f'DROP TABLE IF EXISTS "{table_name}"')
                    conn.exec_driver_sql('PRAGMA foreign_keys=ON')
            else:
                db.metadata.drop_all(bind=db.engine)
            ensured = qf_schema.ensure_schema(db.engine, schema)
            result['schema'] = {
                'tables_created': len(ensured['tables_created']),
                'indexes_created': len(ensured['indexes_created']),
                'skipped': len(ensured['skipped']),
            }
            if project.migrations_dir.is_dir():
                applied = qf_migrations.apply(
                    db.engine, schema=schema,
                    directory=project.migrations_dir,
                    allow_destructive=destructive)
                result['migrations'] = applied
                if applied.get('failed'):
                    return result
            result['seed'] = _seed_project()
        elif action == 'migrate':
            ensured = qf_schema.auto_migrate(
                db.engine, schema, allow_destructive=destructive)
            result['schema'] = {
                'applied': ensured['applied'],
                'changes': ensured['changes'],
                'skipped': ensured['skipped'],
            }
            if project.migrations_dir.is_dir():
                applied = qf_migrations.apply(
                    db.engine, schema=schema,
                    directory=project.migrations_dir,
                    allow_destructive=destructive)
                result['migrations'] = applied
                if applied.get('failed'):
                    return result
            result['seed'] = _seed_project()
        else:
            raise QFProjectError(f'unknown db action {action!r}')
    return result


def run_db_subprocess(action: str, project: Project, *,
                      database_url: str | None = None,
                      profile: str = 'development',
                      destructive: bool = False) -> dict:
    env = project_env(project, database_url=database_url,
                      profile=profile, auto_migrate=False)
    args = ['_internal-db', '--action', action, '--project', str(project.root)]
    if database_url:
        args += ['--database', database_url]
    if destructive:
        args.append('--destructive')
    proc = run_cli_subprocess(args, env, project.root, capture=True)
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout or '').strip()
        for line in reversed((proc.stdout or '').splitlines()):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get('error'):
                message = str(payload['error'])
                break
        raise QFProjectError(message or f'db {action} failed')
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return {'ok': True, 'output': proc.stdout}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def run_project_tests(project: Project, *, profile: str = 'development',
                      json_output: bool = False) -> dict:
    tests_dir = project.paths['tests']
    candidates: list[Path] = []
    if tests_dir.is_dir():
        for name in ('smoke.py', 'test_smoke.py'):
            path = tests_dir / name
            if path.is_file() and path not in candidates:
                candidates.append(path)
        for path in sorted(tests_dir.glob('test_*.py')):
            if path not in candidates:
                candidates.append(path)
        for path in sorted(tests_dir.glob('*_test.py')):
            if path not in candidates:
                candidates.append(path)
    temp_root = Path(tempfile.mkdtemp(prefix='qf-test-'))
    db_path = temp_root / 'test.db'
    database_url = f'sqlite:///{db_path}'
    env = project_env(project, database_url=database_url, profile=profile,
                      auto_migrate=True)
    env['QF_AUTO_MIGRATE'] = '1'
    results = []
    try:
        # Reset/migrate the isolated database (never the project app.db).
        reset = run_cli_subprocess(
            ['_internal-db', '--action', 'reset', '--project',
             str(project.root)], env, project.root, capture=True)
        if reset.returncode != 0:
            return {
                'ok': False,
                'tests': [],
                'error': (reset.stderr or reset.stdout).strip(),
                'database': database_url,
            }
        if not candidates:
            # Generic fallback: log in and open every declared page.
            from hms.services.pages import (  # noqa: F401
                load_library_definitions, resolve_document,
            )
            page_files = [p for p in sorted(project.pages_dir.glob('*.yaml'))
                          if not p.name.startswith('_')]
            keys = []
            library = load_library_definitions(str(project.pages_dir))
            for path in page_files:
                raw = read_yaml(path, {}) or {}
                resolved = resolve_document(raw, library)
                if resolved.get('key'):
                    keys.append((str(resolved['key']), path.name))
            script = temp_root / 'builtin_smoke.py'
            lines = [
                'from hms import create_app',
                'app = create_app()',
                "app.config['WTF_CSRF_ENABLED'] = False",
                'client = app.test_client()',
                "assert client.get('/auth/login').status_code == 200",
                "r = client.post('/auth/login', data={'username':'admin','password':'admin123'}, follow_redirects=False)",
                "assert r.status_code == 302, r.status_code",
            ]
            for key, filename in keys:
                lines.append(
                    f"r = client.get('/q/{key}')\n"
                    f"assert r.status_code == 200, ({filename!r}, r.status_code)")
            lines.append(
                f"print('OK builtin smoke rendered {len(keys)} pages')")
            script.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            candidates = [script]
        for path in candidates:
            proc = subprocess.run(
                [sys.executable, str(path)],
                cwd=str(project.root), env=env, capture_output=True, text=True)
            results.append({
                'test': str(path.relative_to(project.root))
                if path.is_relative_to(project.root) else path.name,
                'ok': proc.returncode == 0,
                'returncode': proc.returncode,
                'output': (proc.stdout or '').strip(),
                'error': (proc.stderr or '').strip(),
            })
            if proc.returncode != 0:
                break
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    report = {
        'ok': bool(results) and all(item['ok'] for item in results),
        'tests': results,
        'database': database_url,
        'isolated': True,
    }
    if not report['ok']:
        report['error'] = next(
            (item.get('error') or item.get('output') for item in results
             if not item['ok']), 'test failed')
    return report


# ---------------------------------------------------------------------------
# Module generator
# ---------------------------------------------------------------------------

def generate_module(project: Project, name: str,
                    label: str | None = None) -> dict:
    module = (name or '').strip().lower()
    if not MODULE_RE.fullmatch(module):
        raise QFProjectError(
            f'invalid module name {name!r}; use lower_snake_case')
    if module in ('core', 'app'):
        raise QFProjectError(f'module name {module!r} is reserved')
    manifest = read_yaml(project.manifest, {}) or {}
    if not isinstance(manifest, dict):
        raise QFProjectError(f'{project.manifest}: invalid manifest')
    packs = manifest.setdefault('packs', {})
    if module in packs:
        raise QFProjectError(f'module {module!r} already exists')
    title = label or screen_name(module)
    tables_path = project.db_dir / 'tables' / f'{module}.yaml'
    if tables_path.exists():
        raise QFProjectError(f'table file already exists: {tables_path}')
    try:
        from hms.services.qf_db import load_tables
        existing_tables = set(load_tables(path=project.manifest))
    except Exception:
        existing_tables = set()
    if module in existing_tables:
        raise QFProjectError(
            f'module {module!r} collides with existing table {module!r}')
    write_yaml(tables_path, {
        'version': 1,
        'description': f'{title} module tables',
        'tables': {
            module: {
                'columns': {
                    'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True},
                    'code': {'type': 'string(60)', 'nullable': False},
                    'name': {'type': 'string(200)', 'nullable': False},
                    'description': {'type': 'text'},
                    'quantity': {'type': 'integer', 'default': 0},
                    'unit_price': {'type': 'float', 'default': 0},
                    'is_active': {'type': 'boolean', 'default': True},
                    'created_at': {'type': 'timestamp',
                                   'default': 'current_timestamp'},
                },
                'unique_constraints': [
                    {'name': f'uq_{module}_code', 'columns': ['code']},
                ],
            },
        },
    })
    relations_path = project.db_dir / 'relations' / f'{module}.yaml'
    if not relations_path.exists():
        write_yaml(relations_path, {'version': 1, 'relations': {}})
    packs[module] = {
        'tables': [f'{module}.yaml'],
        'relations': [f'{module}.yaml'],
    }
    write_yaml(project.manifest, manifest)

    plural = module if module.endswith('s') else f'{module}s'
    model = _class_name(module)
    page_key = f'{module}.records'
    query_base = f'{module}'
    fields = [
        {'key': 'name', 'label': 'Name', 'type': 'text', 'required': True,
         'col': 6, 'section': title, 'icon': 'fas fa-tag'},
        {'key': 'code', 'label': 'Code', 'type': 'text', 'required': True,
         'col': 3, 'section': title, 'icon': 'fas fa-barcode'},
        {'key': 'quantity', 'label': 'Quantity', 'type': 'number', 'col': 3,
         'value': 0, 'section': title, 'icon': 'fas fa-layer-group'},
        {'key': 'unit_price', 'label': 'Unit price', 'type': 'number',
         'col': 3, 'value': 0, 'step': '0.01', 'section': title,
         'icon': 'fas fa-tag'},
        {'key': 'description', 'label': 'Description', 'type': 'textarea',
         'rows': 2, 'col': 12, 'section': title,
         'icon': 'fas fa-note-sticky'},
        {'key': 'is_active', 'label': 'Active', 'type': 'checkbox',
         'value': '1', 'section': title, 'icon': 'fas fa-circle-check'},
    ]
    page = {
        'key': page_key,
        'version': 1,
        'status': 'published',
        'name': title,
        'description': f'Generated CRUD page for {title}.',
        'page': {
            'title': title,
            'actions': [
                {'type': 'link', 'label': f'New {title.lower()}',
                 'icon': 'fas fa-plus', 'page': page_key, 'tab': 'new',
                 'variant': 'primary', 'permission': 'manage_data'},
            ],
            'tabs': [
                {'key': 'list', 'label': title, 'view': 'records.list',
                 'permission': 'view_dashboard', 'default': True},
                {'key': 'new', 'label': f'New {title.lower()}',
                 'view': 'records.new', 'permission': 'manage_data',
                 'hidden': True},
                {'key': 'edit', 'label': f'Edit {title.lower()}',
                 'view': 'records.edit', 'permission': 'manage_data',
                 'hidden': True},
            ],
        },
        'views': {
            'records.list': {
                'type': 'list',
                'query': f'{query_base}.records',
                'search': {'param': 'q', 'label': f'Search {title.lower()}',
                           'placeholder': 'Code or name'},
                'expandable': False,
                'columns': [
                    {'key': 'code', 'label': 'Code'},
                    {'key': 'name', 'label': 'Name'},
                    {'key': 'quantity', 'label': 'Qty'},
                    {'key': 'unit_price', 'label': 'Unit price',
                     'format': 'money'},
                    {'key': 'active', 'label': 'Active'},
                ],
                'row_page': page_key,
                'row_tab': 'edit',
                'row_param': f'{module}_id',
                'row_key': 'id',
                'row_label': 'Edit',
                'empty': f'No {title.lower()} records yet.',
            },
            'records.new': {
                'type': 'form',
                'action': f'{module}.create',
                'submit': f'Create {title.lower()}',
                'cancel_page': page_key,
                'fields': fields,
            },
            'records.edit': {
                'type': 'form',
                'query': f'{query_base}.record',
                'action': f'{module}.update',
                'submit': 'Save changes',
                'cancel_page': page_key,
                'hidden': {f'{module}_id': f'{module}_id'},
                'fields': fields,
            },
        },
        'queries': {
            f'{query_base}.count': {
                'permission': 'view_dashboard',
                'summary': {'records': {'model': model}},
            },
            f'{query_base}.records': {
                'permission': 'view_dashboard',
                'model': model,
                'rows': {
                    'id': 'id',
                    'code': 'code',
                    'name': 'name',
                    'quantity': 'quantity',
                    'unit_price': {'field': 'unit_price', 'format': 'money'},
                    'active': {'field': 'is_active', 'format': 'bool'},
                },
                'search': ['code', 'name'],
                'order': [{'field': 'name'}],
                'paginate': False,
            },
            f'{query_base}.record': {
                'permission': 'view_dashboard',
                'single': {
                    'model': model,
                    'lookup': {'param': f'{module}_id', 'field': 'id'},
                },
                'rows': {
                    'id': 'id',
                    'code': 'code',
                    'name': 'name',
                    'description': 'description',
                    'quantity': 'quantity',
                    'unit_price': 'unit_price',
                    'is_active': 'is_active',
                },
            },
        },
        'commands': {
            f'{module}.create': {
                'model': model,
                'operation': 'create',
                'permission': 'manage_data',
                'required': ['code', 'name'],
                'unique': {'code': {'field': 'code', 'transform': 'strip'}},
                'fields': {
                    'code': {'field': 'code', 'transform': 'strip'},
                    'name': {'field': 'name', 'transform': 'strip'},
                    'description': {'field': 'description'},
                    'quantity': {'field': 'quantity', 'transform': 'int',
                                 'default': 0},
                    'unit_price': {'field': 'unit_price', 'transform': 'float',
                                   'default': 0},
                    'is_active': {'expr': "bool(data.get('is_active'))"},
                },
                'result': {f'{module}_id': 'id'},
            },
            f'{module}.update': {
                'model': model,
                'operation': 'update',
                'permission': 'manage_data',
                'lookup': {'param': f'{module}_id', 'field': 'id'},
                'required': ['code', 'name'],
                'unique': {'code': {'field': 'code', 'transform': 'strip'}},
                'fields': {
                    'code': {'field': 'code', 'transform': 'strip'},
                    'name': {'field': 'name', 'transform': 'strip'},
                    'description': {'field': 'description'},
                    'quantity': {'field': 'quantity', 'transform': 'int'},
                    'unit_price': {'field': 'unit_price', 'transform': 'float'},
                    'is_active': {'expr': "bool(data.get('is_active'))"},
                },
                'result': {f'{module}_id': 'id'},
            },
        },
        'actions': {
            f'{module}.create': {
                'command': f'{module}.create',
                'permission': 'manage_data',
                'redirect': {'page': page_key},
            },
            f'{module}.update': {
                'command': f'{module}.update',
                'permission': 'manage_data',
                'required': [f'{module}_id'],
                'redirect': {'page': page_key},
            },
        },
        'widgets': {
            f'kpi_{module}': {
                'type': 'metric', 'title': f'{title} records',
                'col': 3, 'permission': 'view_dashboard',
                'query': f'{query_base}.count', 'value': 'records',
                'format': 'number', 'link': page_key,
            },
        },
    }
    page_path = project.pages_dir / f'{module}.yaml'
    write_yaml(page_path, page)
    service_path = project.services_dir / f'{module}.yaml'
    if not service_path.exists():
        write_yaml(service_path, {
            'version': 1,
            'services': {
                f'{module}.count': {
                    'kind': 'query',
                    'provider': 'qf',
                    'permission': 'view_dashboard',
                    'spec': {'summary': {'records': {'model': model}}},
                    'result': {'records': 'records'},
                },
            },
        })
    # Ensure permissions + baseline migration cover the new table.
    _refresh_project_permissions_and_migrations(project)
    # Add a navigation item to the first group.
    nav_path = project.paths['app'] / 'navigation.yaml'
    if nav_path.is_file():
        nav_data = read_yaml(nav_path, {}) or {}
        nav = nav_data.setdefault('navigation', {})
        groups = nav.setdefault('groups', [])
        if groups and isinstance(groups[0], dict):
            groups[0].setdefault('items', []).append({
                'label': title, 'icon': 'fas fa-table',
                'page': page_key, 'permission': 'view_dashboard',
            })
            write_yaml(nav_path, nav_data)
    return {
        'ok': True,
        'module': module,
        'plural': plural,
        'model': model,
        'page': page_key,
        'table': str(tables_path.relative_to(project.root)),
        'page_file': str(page_path.relative_to(project.root)),
        'service_file': str(service_path.relative_to(project.root)),
    }


def _refresh_project_permissions_and_migrations(project: Project) -> None:
    from hms.services.qf_db import load_tables
    from hms.services import qf_rules, qf_crud

    tables = load_tables(path=project.manifest)
    names = list(tables)
    crud_path = project.db_dir / 'permissions' / 'crud.yaml'
    rules_path = project.db_dir / 'permissions' / 'rules.yaml'
    crud = read_yaml(crud_path, {}) or {}
    rules = read_yaml(rules_path, {}) or {}
    for table in names:
        crud.setdefault('tables', {}).setdefault(table, {
            'read': ['Admin', 'User'],
            'create': ['Admin'],
            'update': ['Admin'],
            'delete': [] if table == 'audit_logs' else ['Admin'],
        })
        rules.setdefault('rules', {}).setdefault(table, {
            'read': "actor.has('view_dashboard')",
            'create': "actor.has('manage_data')",
            'update': "actor.has('manage_data')",
            'delete': "actor.has('manage_data')",
        })
    rules.setdefault('fields', {})
    write_yaml(crud_path, crud)
    write_yaml(rules_path, rules)
    baseline = project.migrations_dir / '0001-baseline.yaml'
    if baseline.is_file():
        data = read_yaml(baseline, {}) or {}
        operations = data.get('operations') or []
        existing = {item.get('table') for item in operations
                    if isinstance(item, dict)
                    and item.get('type') == 'create_table'}
        for table in sorted(set(names) - existing):
            operations.append({'type': 'create_table', 'table': table})
        data['operations'] = operations
        write_yaml(baseline, data)
