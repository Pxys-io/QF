"""QF command-line interface.

Provides project scaffolding, validation, dev server, tests, DB management,
build/export and diagnostics for Qrokflow applications.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Any

VERSION = "1.1.0"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _out(data: Any, as_json: bool = False, ok: bool = True) -> int:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    else:
        if isinstance(data, str):
            print(data)
        elif isinstance(data, (list, tuple)):
            for item in data:
                print(item)
        elif isinstance(data, dict):
            for k, v in data.items():
                print(f"{k}: {v}")
        else:
            print(data)
    return 0 if ok else 1


def _err(message: str, as_json: bool = False, code: int = 1) -> int:
    if as_json:
        print(json.dumps({"ok": False, "error": message}, indent=2))
    else:
        print(f"error: {message}", file=sys.stderr)
    return code


def _load_yaml(path: Path):
    import yaml
    with open(path, 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def _project_root(start: str | Path | None = None) -> Path:
    """Find project root by looking for qf.project.yaml upward."""
    cur = Path(start or os.getcwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / 'qf.project.yaml').is_file():
            return candidate
    # fallback: current dir if it looks like a qf project
    if (cur / 'qf' / 'app.yaml').is_file() or (cur / 'pages').is_dir():
        return cur
    return cur


def _project_config(root: Path) -> dict:
    cfg_path = root / 'qf.project.yaml'
    if cfg_path.is_file():
        data = _load_yaml(cfg_path) or {}
        return data if isinstance(data, dict) else {}
    # infer minimal config
    return {
        'name': root.name,
        'database_url': f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}",
        'packs': ['core_platform'],
        'seed_profile': 'default',
    }


def _abs_db_url(db_url: str, root: Path) -> str:
    """Resolve relative sqlite URLs against project root; ensure dir exists."""
    prefix = 'sqlite:///'
    if db_url.startswith(prefix):
        path_part = db_url[len(prefix):]
        # keep :memory: and empty
        if path_part in (':memory:', ''):
            return db_url
        p = Path(path_part)
        if not p.is_absolute():
            p = (root / p).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return prefix + p.as_posix()
    # sqlite:////absolute or other URLs - return as-is
    if db_url.startswith('sqlite:////'):
        p = Path('/' + db_url[len('sqlite:////'):])
        p.parent.mkdir(parents=True, exist_ok=True)
        return db_url
    return db_url


def _project_env(root: Path, config: dict | None = None, *, db_url: str | None = None) -> dict:
    config = config or _project_config(root)
    env = dict(os.environ)
    qf_dir = root / config.get('qf_dir', 'qf')
    pages_dir = root / config.get('pages_dir', 'pages')
    db_dir = qf_dir / 'db'
    manifest = db_dir / 'manifest.yaml'
    resolved_db = _abs_db_url(db_url or config.get('database_url') or f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}", root)
    env.update({
        'QF_PROJECT_DIR': str(root),
        'QF_APP_DIR': str(qf_dir),
        'QF_DB_DIR': str(db_dir),
        'QF_DB_MANIFEST': str(manifest),
        'QF_PAGES_DIR': str(pages_dir),
        'QF_PACKS': ','.join(config.get('packs') or ['core_platform']),
        'QF_SEED_PROFILE': str(config.get('seed_profile') or 'default'),
        'DATABASE_URL': resolved_db,
        'QF_AUTO_MIGRATE': '0',
    })
    # preserve any explicit env overrides from config
    for k, v in (config.get('env') or {}).items():
        env[str(k)] = str(v)
    return env


def _ensure_instance(root: Path, config: dict | None = None) -> Path:
    config = config or _project_config(root)
    inst = root / 'instance'
    inst.mkdir(parents=True, exist_ok=True)
    # also ensure DB parent dir from configured URL
    _abs_db_url(config.get('database_url') or f"sqlite:///{(inst / 'app.db').as_posix()}", root)
    return inst


def _import_app(root: Path, config: dict | None = None, *, db_url: str | None = None):
    """Import the QF/HMS Flask app configured for a project."""
    config = config or _project_config(root)
    env = _project_env(root, config, db_url=db_url)
    os.environ.update(env)
    # ensure repo/package root is importable
    root_str = str(root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    # Also make sure the installed package location is importable (it is).
    from hms import create_app
    app = create_app(auto_migrate=False)
    return app



# ---------------------------------------------------------------------------
# Scaffolding
# ---------------------------------------------------------------------------

def _template_root() -> Path:
    return Path(__file__).resolve().parent / 'scaffold_templates'


def _render_placeholders(text: str, *, slug: str, title: str) -> str:
    return (text
            .replace('__QF_SLUG__', slug)
            .replace('__QF_TITLE__', title)
            .replace('__QF_NAME__', slug))


def _copy_template(template: str, dest: Path, *, slug: str, title: str) -> list[str]:
    src = _template_root() / template
    if not src.is_dir():
        raise FileNotFoundError(f"Unknown template {template!r} ({src})")
    created: list[str] = []
    for path in sorted(src.rglob('*')):
        rel = path.relative_to(src)
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        # replace placeholders in text files
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            target.write_bytes(data)
        else:
            target.write_text(_render_placeholders(text, slug=slug, title=title), encoding='utf-8')
        created.append(str(rel))
    # write qf.project.yaml with actual name
    proj = dest / 'qf.project.yaml'
    proj.write_text(textwrap.dedent(f"""\
        name: {slug}
        version: 0.1.0
        title: {title}
        packs:
          - core_platform
        seed_profile: default
        database_url: sqlite:///instance/app.db
        qf_dir: qf
        pages_dir: pages
    """), encoding='utf-8')
    if 'qf.project.yaml' not in created:
        created.append('qf.project.yaml')
    return created


def cmd_new(args: argparse.Namespace) -> int:
    name = args.name
    dest = Path(args.directory or name).resolve()
    template = args.template or 'starter'
    as_json = bool(getattr(args, 'json', False))
    force = bool(getattr(args, 'force', False))

    if dest.exists() and any(dest.iterdir()) and not force:
        return _err(f"Destination {dest} is not empty (use --force to scaffold into it)", as_json)
    dest.mkdir(parents=True, exist_ok=True)
    slug = name.strip().lower().replace(' ', '_').replace('-', '_') or 'qf_app'
    title = name.strip().replace('_', ' ').replace('-', ' ').title() or 'QF App'

    try:
        created = _copy_template(template, dest, slug=slug, title=title)
    except Exception as exc:
        return _err(str(exc), as_json)

    # ensure instance dir exists
    (dest / 'instance').mkdir(exist_ok=True)

    payload = {
        'ok': True,
        'name': slug,
        'title': title,
        'template': template,
        'path': str(dest),
        'files': created,
        'next': ['qf validate', 'qf db reset', 'qf dev'],
    }
    if as_json:
        return _out(payload, as_json=True)
    print(f"Created QF project {title!r} in {dest}")
    print(f"  template: {template}")
    print(f"  files:    {len(created)}")
    print()
    print("Next steps:")
    print(f"  cd {dest}")
    print("  qf validate")
    print("  qf db reset")
    print("  qf dev")
    return 0


# ---------------------------------------------------------------------------
# DB / seed helpers
# ---------------------------------------------------------------------------

def _seed_baseline(app) -> dict:
    """Seed minimal roles/admin for a QF project."""
    from hms.extensions import db
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash
    from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS, DB_ADMIN_ROLES

    created_roles = 0
    for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=name).first()
        if not role:
            role = Role(name=name, is_system_role=True, table_permissions={}, module_permissions={})
            db.session.add(role)
            created_roles += 1
        role.description = ROLE_DESCRIPTIONS.get(name, role.description)
        role.permissions = {permission: True for permission in sorted(permission_names)}
        role.is_db_admin = name in DB_ADMIN_ROLES
        role.is_system_role = True
    db.session.commit()

    admin_role = Role.query.filter_by(name='Admin').first()
    admin = User.query.filter_by(username='admin').first()
    created_admin = False
    if not admin:
        admin = User(username='admin', email='admin@example.com',
                     password_hash=generate_password_hash('admin123'),
                     first_name='System', last_name='Administrator',
                     role_id=admin_role.id if admin_role else None, is_active=True)
        db.session.add(admin)
        db.session.commit()
        created_admin = True
    return {'roles': len(DEFAULT_ROLE_PERMISSIONS), 'roles_created': created_roles, 'admin_created': created_admin}


def _open_project(args) -> tuple[Path, dict]:
    root = Path(args.project).resolve() if getattr(args, 'project', None) else _project_root(getattr(args, 'path', None))
    config = _project_config(root)
    return root, config


def cmd_db(args: argparse.Namespace) -> int:
    action = args.db_action
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    _ensure_instance(root, config)
    env = _project_env(root, config)
    os.environ.update(env)

    if action == 'reset':
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
        with app.app_context():
            db.drop_all()
            from hms.services.qf_schema import ensure_schema
            result = ensure_schema(db.engine)
            # ensure_schema has no 'ok' key; treat as success if no exception
            if isinstance(result, dict) and result.get('ok') is False:
                return _err(f"schema ensure failed: {result}", as_json)
            seed = _seed_baseline(app)
            # sync pages to DB
            import hms.services.pages as pages_mod
            pages_mod.PAGE_DIRS[:] = [str(root / config.get('pages_dir', 'pages'))]
            from hms.services.pages import sync_pages
            synced = sync_pages()
            db.session.commit()
        return _out({'ok': True, 'action': 'reset', 'db': env['DATABASE_URL'], 'pages_synced': len(synced), **seed}, as_json)

    if action == 'migrate':
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
        with app.app_context():
            from hms.services.qf_schema import auto_migrate
            result = auto_migrate(db.engine)
            # sync pages
            import hms.services.pages as pages_mod
            pages_mod.PAGE_DIRS[:] = [str(root / config.get('pages_dir', 'pages'))]
            from hms.services.pages import sync_pages
            synced = sync_pages()
            db.session.commit()
            result['pages_synced'] = len(synced)
        return _out({'ok': True, 'action': 'migrate', 'db': env['DATABASE_URL'], **result}, as_json)

    if action == 'status':
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
        with app.app_context():
            from hms.services.qf_schema import schema_status
            result = schema_status(db.engine)
        return _out({'ok': True, 'action': 'status', 'db': env['DATABASE_URL'], **result}, as_json)

    return _err(f"Unknown db action: {action}", as_json)


# ---------------------------------------------------------------------------
# Validate
# ---------------------------------------------------------------------------

def _validate_project(root: Path, config: dict) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    checks: list[dict] = []

    def ok(name: str, detail: str = ''):
        checks.append({'name': name, 'ok': True, 'detail': detail})

    def bad(name: str, detail: str):
        checks.append({'name': name, 'ok': False, 'detail': detail})
        errors.append(f"{name}: {detail}")

    # config
    cfg_path = root / 'qf.project.yaml'
    if cfg_path.is_file():
        ok('project_config', str(cfg_path))
    else:
        bad('project_config', 'qf.project.yaml not found')

    qf_dir = root / config.get('qf_dir', 'qf')
    pages_dir = root / config.get('pages_dir', 'pages')
    db_dir = qf_dir / 'db'
    manifest = db_dir / 'manifest.yaml'

    for name, path in [('qf_dir', qf_dir), ('pages_dir', pages_dir), ('db_dir', db_dir), ('manifest', manifest)]:
        if path.exists():
            ok(name, str(path))
        else:
            bad(name, f'missing: {path}')

    # YAML parse
    yaml_files = list(qf_dir.rglob('*.yaml')) + list(pages_dir.rglob('*.yaml'))
    for yf in yaml_files:
        try:
            _load_yaml(yf)
            checks.append({'name': 'yaml_parse', 'ok': True, 'detail': str(yf.relative_to(root))})
        except Exception as exc:
            bad('yaml_parse', f'{yf.relative_to(root)}: {exc}')

    # schema load
    try:
        from hms.services.qf_schema import load_schema
        schema = load_schema(db_dir / 'manifest.yaml')
        ok('schema_load', f'{len(schema)} tables')
    except Exception as exc:
        bad('schema_load', str(exc))
        schema = {}

    # page load
    try:
        env = _project_env(root, config)
        os.environ.update(env)
        import hms.services.pages as pages_mod
        # point page loader at this project
        pages_mod.PAGE_DIRS[:] = [str(pages_dir)]
        # load globals first, then pages (mirrors register_page_runtime)
        library = pages_mod._merged_library()
        for yf in sorted(pages_dir.glob('_*.yaml')):
            with open(yf, encoding='utf-8') as fh:
                shared = pages_mod.yaml.load(fh, Loader=pages_mod._YAML_LOADER) or {}
            if shared.get('queries') or shared.get('commands') or shared.get('widgets') or shared.get('definitions'):
                pages_mod._register_document_runtime(shared)
        pages = {}
        page_files = [yf for yf in sorted(pages_dir.rglob('*.yaml')) if not yf.name.startswith('_')]
        documents = []
        for yf in page_files:
            try:
                with open(yf, encoding='utf-8') as fh:
                    raw = pages_mod.yaml.load(fh, Loader=pages_mod._YAML_LOADER) or {}
                doc = pages_mod.resolve_document(raw, library)
                documents.append((yf, doc))
                pages_mod._register_document_runtime(doc)
            except Exception as exc:
                bad('page_parse', f'{yf.relative_to(root)}: {exc}')
        for yf, doc in documents:
            try:
                pages_mod.validate_page(doc)
                key = doc.get('key') or yf.stem
                pages[key] = doc
            except Exception as exc:
                bad('page_validate', f'{yf.relative_to(root)}: {exc}')
        ok('pages_load', f'{len(pages)} pages')
        # basic ref checks
        for key, page in pages.items():
            page_def = page.get('page') or {}
            views = page.get('views') or {}
            for tab in page_def.get('tabs') or []:
                v = tab.get('view')
                if v and v not in views:
                    bad('page_ref', f'{key}: tab {tab.get("key")!r} references missing view {v!r}')
    except Exception as exc:
        bad('pages_load', str(exc))

    # db URL resolvable
    try:
        resolved = _abs_db_url(config.get('database_url') or 'sqlite:///instance/app.db', root)
        ok('database_url', resolved)
    except Exception as exc:
        bad('database_url', str(exc))

    return {
        'ok': len(errors) == 0,
        'errors': errors,
        'warnings': warnings,
        'checks': checks,
        'error_count': len(errors),
        'warning_count': len(warnings),
    }


def cmd_validate(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    result = _validate_project(root, config)
    if as_json:
        return _out(result, as_json=True, ok=result['ok'])
    # human output
    for c in result['checks']:
        if c['ok']:
            if getattr(args, 'verbose', False):
                print(f"  OK  {c['name']}: {c['detail']}")
        else:
            print(f"  FAIL {c['name']}: {c['detail']}")
    status = 'PASS' if result['ok'] else 'FAIL'
    print(f"{status}: {len(result['checks']) - result['error_count']}/{len(result['checks'])} checks passed, {result['error_count']} errors")
    return 0 if result['ok'] else 1


# ---------------------------------------------------------------------------
# Test / dev / build / doctor / pack / deploy / lint / fmt
# ---------------------------------------------------------------------------

def cmd_test(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    _ensure_instance(root, config)
    test_dir = root / 'tests'
    if not test_dir.is_dir():
        return _err(f"No tests directory found at {test_dir}", as_json)

    # collect test files
    tests = sorted(test_dir.glob('test_*.py'))
    if not tests:
        return _err(f"No test_*.py files found in {test_dir}", as_json)

    # run each in a subprocess with isolated temp DB
    results = []
    all_ok = True
    for t in tests:
        with tempfile.TemporaryDirectory(prefix='qf-test-') as td:
            db_path = Path(td) / 'test.db'
            env = _project_env(root, config, db_url=f"sqlite:///{db_path.as_posix()}")
            env['QF_AUTO_MIGRATE'] = '0'
            # make sure project root is on PYTHONPATH
            pp = env.get('PYTHONPATH', '')
            env['PYTHONPATH'] = str(root) + (os.pathsep + pp if pp else '')
            proc = subprocess.run([sys.executable, str(t)], cwd=str(root), env=env,
                                  capture_output=True, text=True, timeout=getattr(args, 'timeout', 120))
        item = {
            'test': str(t.relative_to(root)),
            'ok': proc.returncode == 0,
            'returncode': proc.returncode,
            'stdout': proc.stdout[-4000:] if proc.stdout else '',
            'stderr': proc.stderr[-4000:] if proc.stderr else '',
        }
        results.append(item)
        if proc.returncode != 0:
            all_ok = False
        if not as_json:
            status = 'PASS' if item['ok'] else 'FAIL'
            print(f"[{status}] {item['test']}")
            if not item['ok']:
                if proc.stdout:
                    print(proc.stdout.rstrip()[-2000:])
                if proc.stderr:
                    print(proc.stderr.rstrip()[-2000:])

    payload = {'ok': all_ok, 'total': len(results), 'passed': sum(1 for r in results if r['ok']),
               'failed': sum(1 for r in results if not r['ok']), 'results': results}
    if as_json:
        return _out(payload, as_json=True, ok=all_ok)
    print(f"{'PASS' if all_ok else 'FAIL'}: {payload['passed']}/{payload['total']} test files passed")
    return 0 if all_ok else 1


def cmd_dev(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    _ensure_instance(root, config)
    env = _project_env(root, config)
    os.environ.update(env)

    host = getattr(args, 'host', None) or '127.0.0.1'
    port = str(getattr(args, 'port', None) or 5000)

    # auto-ensure schema + seed if DB missing/empty
    from hms import create_app
    from hms.extensions import db
    import hms.services.pages as pages_mod
    pages_mod.PAGE_DIRS[:] = [str(root / config.get('pages_dir', 'pages'))]
    app = create_app(auto_migrate=False)
    with app.app_context():
        from hms.services.qf_schema import ensure_schema
        result = ensure_schema(db.engine)
        if isinstance(result, dict) and result.get('ok') is False:
            return _err(f"schema ensure failed: {result}", as_json)
        # seed if no admin user exists
        try:
            from hms.models import User
            if not User.query.filter_by(username='admin').first():
                _seed_baseline(app)
        except Exception:
            _seed_baseline(app)
        # sync pages
        from hms.services.pages import sync_pages
        sync_pages()
        db.session.commit()

    if as_json:
        _out({'ok': True, 'action': 'dev', 'host': host, 'port': port, 'db': env['DATABASE_URL']}, as_json=True)
    else:
        print(f"Starting QF dev server on http://{host}:{port}")
        print(f"  project: {root}")
        print(f"  db:      {env['DATABASE_URL']}")

    # Run dev server (werkzeug) for portability.
    from hms import create_app as _ca
    app2 = _ca(auto_migrate=False)
    app2.run(host=host, port=int(port), debug=bool(getattr(args, 'debug', True)))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    checks = []
    errors = 0

    def check(name, ok, detail=""):
        nonlocal errors
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})
        if not ok:
            errors += 1

    # python
    check('python', sys.version_info >= (3, 11), sys.version.split()[0])
    # package import
    try:
        import hms  # noqa
        check('hms_import', True, getattr(hms, '__version__', 'imported'))
    except Exception as exc:
        check('hms_import', False, str(exc))
    # qf version
    check('qf_cli', True, VERSION)
    # project config
    cfg = root / 'qf.project.yaml'
    check('project_config', cfg.is_file(), str(cfg))
    # dirs
    qf_dir = root / config.get('qf_dir', 'qf')
    pages_dir = root / config.get('pages_dir', 'pages')
    check('qf_dir', qf_dir.is_dir(), str(qf_dir))
    check('pages_dir', pages_dir.is_dir(), str(pages_dir))
    # manifest
    manifest = qf_dir / 'db' / 'manifest.yaml'
    check('db_manifest', manifest.is_file(), str(manifest))
    # db url resolvable and parent writable / openable
    try:
        resolved = _abs_db_url(config.get('database_url') or 'sqlite:///instance/app.db', root)
        parent = None
        db_file = None
        if resolved.startswith('sqlite:////'):
            db_file = Path('/' + resolved[len('sqlite:////'):])
            parent = db_file.parent
        elif resolved.startswith('sqlite:///'):
            path_part = resolved[len('sqlite:///'):]
            if path_part != ':memory:':
                db_file = Path(path_part)
                parent = db_file.parent
        if db_file is not None:
            parent_exists = parent.exists()
            parent_writable = os.access(str(parent), os.W_OK) if parent_exists else False
            check('database_path', parent_exists and parent_writable, f"{resolved} (dir exists={parent_exists} writable={parent_writable})")
            # actually verify sqlite can open/create at this path
            if parent_exists and parent_writable:
                import sqlite3
                conn = sqlite3.connect(str(db_file))
                conn.execute('SELECT 1')
                conn.close()
                check('database_open', True, str(db_file))
            else:
                check('database_open', False, f'parent directory not writable: {parent}')
        else:
            check('database_url', True, resolved)
    except Exception as exc:
        check('database_url', False, str(exc))
    # schema load
    try:
        from hms.services.qf_schema import load_schema
        schema = load_schema(qf_dir / 'db' / 'manifest.yaml')
        check('schema_load', True, f'{len(schema)} tables')
    except Exception as exc:
        check('schema_load', False, str(exc))
    # pages load
    try:
        env = _project_env(root, config)
        os.environ.update(env)
        import hms.services.pages as pages_mod
        pages_mod.PAGE_DIRS[:] = [str(pages_dir)]
        library = pages_mod._merged_library()
        for yf in sorted(pages_dir.glob('_*.yaml')):
            with open(yf, encoding='utf-8') as fh:
                shared = pages_mod.yaml.load(fh, Loader=pages_mod._YAML_LOADER) or {}
            if shared.get('queries') or shared.get('commands') or shared.get('widgets') or shared.get('definitions'):
                pages_mod._register_document_runtime(shared)
        count = 0
        for yf in sorted(pages_dir.rglob('*.yaml')):
            if yf.name.startswith('_'):
                continue
            with open(yf, encoding='utf-8') as fh:
                raw = pages_mod.yaml.load(fh, Loader=pages_mod._YAML_LOADER) or {}
            doc = pages_mod.resolve_document(raw, library)
            pages_mod._register_document_runtime(doc)
            pages_mod.validate_page(doc)
            count += 1
        check('pages_load', True, f'{count} pages')
    except Exception as exc:
        check('pages_load', False, str(exc))
    # deps
    for mod in ['flask', 'sqlalchemy', 'yaml', 'flask_login', 'flask_wtf']:
        try:
            __import__(mod)
            check(f'dep:{mod}', True)
        except Exception as exc:
            check(f'dep:{mod}', False, str(exc))
    # templates/static present (package data)
    try:
        from hms import create_app
        check('create_app_import', True)
    except Exception as exc:
        check('create_app_import', False, str(exc))

    payload = {'ok': errors == 0, 'errors': errors, 'checks': checks}
    if as_json:
        return _out(payload, as_json=True, ok=errors == 0)
    for c in checks:
        mark = 'PASS' if c['ok'] else 'FAIL'
        detail = f" - {c['detail']}" if c['detail'] else ''
        print(f"  [{mark}] {c['name']}{detail}")
    print(f"{'PASS' if errors == 0 else 'FAIL'}: {len(checks)-errors}/{len(checks)} checks passed")
    return 0 if errors == 0 else 1


def cmd_build(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    out_dir = Path(args.output).resolve() if getattr(args, 'output', None) else (root / 'dist')
    out_dir.mkdir(parents=True, exist_ok=True)
    name = config.get('name') or root.name
    version = config.get('version') or '0.0.0'
    archive_base = out_dir / f"{name}-{version}"
    # create zip archive of project (excluding instance, db files, caches, dist)
    import zipfile
    archive = str(archive_base) + '.zip'
    exclude = {'instance', '__pycache__', '.git', '.venv', 'dist', 'build', '.pytest_cache'}
    exclude_suffixes = {'.db', '.db-wal', '.db-shm', '.pyc'}
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob('*')):
            if any(part in exclude for part in path.parts):
                continue
            if path.suffix in exclude_suffixes:
                continue
            if path.is_file():
                zf.write(path, path.relative_to(root))
    payload = {'ok': True, 'action': 'build', 'archive': archive, 'name': name, 'version': version}
    if as_json:
        return _out(payload, as_json=True)
    print(f"Built {archive}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    # alias to build
    return cmd_build(args)


def cmd_pack(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    action = args.pack_action
    if action == 'list':
        packs_dir = Path(__file__).resolve().parents[1] / 'packs'
        items = []
        if packs_dir.is_dir():
            for p in sorted(packs_dir.iterdir()):
                if p.is_dir() and not p.name.startswith('_'):
                    items.append({'name': p.name, 'path': str(p)})
        return _out({'ok': True, 'packs': items} if as_json else [f"{i['name']}\t{i['path']}" for i in items], as_json)
    if action == 'install':
        name = getattr(args, 'name', None)
        if not name:
            return _err('pack install requires a pack name', as_json)
        # for local packs, "install" means ensure it's in project config
        root, config = _open_project(args)
        packs = list(config.get('packs') or [])
        if name not in packs:
            packs.append(name)
            cfg_path = root / 'qf.project.yaml'
            if cfg_path.is_file():
                import yaml
                data = _load_yaml(cfg_path) or {}
                data['packs'] = packs
                cfg_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding='utf-8')
        return _out({'ok': True, 'action': 'install', 'pack': name, 'packs': packs}, as_json)
    return _err(f"Unknown pack action: {action}", as_json)


def cmd_lint(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    # Lint = validate + basic style checks on yaml
    result = _validate_project(root, config)
    # extra: check for tabs / trailing whitespace in yaml
    issues = list(result['errors'])
    qf_dir = root / config.get('qf_dir', 'qf')
    pages_dir = root / config.get('pages_dir', 'pages')
    for yf in sorted(list(qf_dir.rglob('*.yaml')) + list(pages_dir.rglob('*.yaml'))):
        text = yf.read_text(encoding='utf-8')
        for i, line in enumerate(text.splitlines(), 1):
            if line != line.rstrip():
                issues.append(f"{yf.relative_to(root)}:{i}: trailing whitespace")
            if '\t' in line:
                issues.append(f"{yf.relative_to(root)}:{i}: tab character")
    payload = {'ok': len(issues) == 0, 'issues': issues, 'issue_count': len(issues)}
    if as_json:
        return _out(payload, as_json=True, ok=payload['ok'])
    for issue in issues:
        print(f"  FAIL {issue}")
    if not issues:
        print("PASS: no lint issues")
    else:
        print(f"FAIL: {len(issues)} issue(s)")
    return 0 if not issues else 1


def cmd_fmt(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    qf_dir = root / config.get('qf_dir', 'qf')
    pages_dir = root / config.get('pages_dir', 'pages')
    fixed = []
    for yf in sorted(list(qf_dir.rglob('*.yaml')) + list(pages_dir.rglob('*.yaml')) + list(root.glob('qf.project.yaml'))):
        if not yf.is_file():
            continue
        text = yf.read_text(encoding='utf-8')
        new = '\n'.join(line.rstrip() for line in text.splitlines())
        if text.endswith('\n'):
            new += '\n'
        if new != text:
            yf.write_text(new, encoding='utf-8')
            fixed.append(str(yf.relative_to(root)))
    payload = {'ok': True, 'fixed': fixed, 'fixed_count': len(fixed)}
    if as_json:
        return _out(payload, as_json=True)
    if fixed:
        for f in fixed:
            print(f"  fixed {f}")
        print(f"Formatted {len(fixed)} file(s)")
    else:
        print("No formatting changes needed")
    return 0


def cmd_deploy(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, 'json', False))
    root, config = _open_project(args)
    # Configurable/adapter deploy: generate a deploy plan/artifacts.
    target = getattr(args, 'target', None) or 'docker'
    plan = {
        'ok': True,
        'action': 'deploy',
        'target': target,
        'project': str(root),
        'name': config.get('name') or root.name,
        'notes': [],
    }
    if target == 'docker':
        plan['notes'] = [
            'Use the repo Dockerfile/docker-compose.yml as a base.',
            'Set QF_APP_DIR, QF_DB_DIR, QF_DB_MANIFEST, QF_PAGES_DIR, QF_PACKS, DATABASE_URL.',
            f"Example: DATABASE_URL={config.get('database_url','sqlite:///instance/app.db')}",
        ]
        plan['command'] = 'docker compose up --build'
    elif target == 'gunicorn':
        plan['command'] = 'gunicorn --bind 0.0.0.0:8000 "hms:create_app()"'
        plan['notes'] = ['Set project env vars before starting gunicorn.']
    else:
        plan['notes'] = [f'No built-in adapter for target {target!r}; use generated project config/env vars with your platform.']
    if as_json:
        return _out(plan, as_json=True)
    print(f"Deploy target: {target}")
    for n in plan['notes']:
        print(f"  - {n}")
    if 'command' in plan:
        print(f"  command: {plan['command']}")
    return 0


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='qf', description='QF (Qrokflow) developer CLI')
    p.add_argument('--version', action='version', version=f'qf {VERSION}')
    p.add_argument('--json', action='store_true', help='JSON output where supported')
    sub = p.add_subparsers(dest='command', required=True)

    # new/init
    for name in ('new', 'init'):
        sp = sub.add_parser(name, help='Scaffold a new QF project')
        sp.add_argument('name', help='Project name')
        sp.add_argument('--directory', '-d', help='Target directory (defaults to ./<name>)')
        sp.add_argument('--template', '-t', default='starter', choices=['starter'], help='Project template')
        sp.add_argument('--force', action='store_true', help='Allow scaffolding into a non-empty directory')
        sp.add_argument('--json', action='store_true', help='JSON output')
        sp.set_defaults(func=cmd_new)

    # validate
    sp = sub.add_parser('validate', help='Validate project YAML/DSL/schema refs')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--verbose', '-v', action='store_true')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_validate)

    # dev
    sp = sub.add_parser('dev', help='Run development server')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--host', default='127.0.0.1')
    sp.add_argument('--port', type=int, default=5000)
    sp.add_argument('--no-gunicorn', action='store_true')
    sp.add_argument('--debug', action='store_true', default=True)
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_dev)

    # test
    sp = sub.add_parser('test', help='Run project tests against isolated temp DB')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--timeout', type=int, default=120)
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_test)

    # build/export
    for name in ('build', 'export'):
        sp = sub.add_parser(name, help='Export project bundle/archive')
        sp.add_argument('--project', '-p', help='Project directory')
        sp.add_argument('--output', '-o', help='Output directory (default: <project>/dist)')
        sp.add_argument('--json', action='store_true')
        sp.set_defaults(func=cmd_build)

    # lint
    sp = sub.add_parser('lint', help='Lint project YAML/DSL files')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_lint)

    # fmt
    sp = sub.add_parser('fmt', help='Format project YAML files (whitespace normalization)')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_fmt)

    # doctor
    sp = sub.add_parser('doctor', help='Check environment and project health')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_doctor)

    # deploy
    sp = sub.add_parser('deploy', help='Show/generate deploy plan for a target')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--target', default='docker', choices=['docker', 'gunicorn', 'generic'])
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_deploy)

    # db
    sp = sub.add_parser('db', help='Database operations')
    sp.add_argument('db_action', choices=['reset', 'migrate', 'status'])
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_db)

    # pack
    sp = sub.add_parser('pack', help='Manage packs')
    sp.add_argument('pack_action', choices=['list', 'install'])
    sp.add_argument('name', nargs='?', help='Pack name (for install)')
    sp.add_argument('--project', '-p', help='Project directory')
    sp.add_argument('--json', action='store_true')
    sp.set_defaults(func=cmd_pack)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # propagate global --json
    if getattr(args, 'json', False) is False:
        # check if --json was passed before subcommand (not parsed by subparser)
        pass
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1
    except Exception as exc:
        as_json = bool(getattr(args, 'json', False))
        if as_json:
            print(json.dumps({'ok': False, 'error': str(exc), 'type': type(exc).__name__}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
