"""QF command-line interface.

Provides project scaffolding, validation, local dev/test/db workflows and
packaging helpers for Qrokflow applications.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

VERSION = "1.1.0"


def _echo(data: Any, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    elif isinstance(data, str):
        print(data)
    else:
        print(json.dumps(data, indent=2, default=str))


def _ok(message: str, as_json: bool = False, **extra: Any) -> int:
    payload = {"ok": True, "message": message, **extra}
    _echo(payload if as_json else message, as_json=as_json)
    return 0


def _err(message: str, as_json: bool = False, **extra: Any) -> int:
    payload = {"ok": False, "error": message, **extra}
    _echo(payload if as_json else f"Error: {message}", as_json=as_json)
    return 1


def _find_project_root(start: Path | None = None) -> Path:
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / "qf.project.yaml").is_file() or (candidate / "qf" / "app.yaml").is_file():
            return candidate
    # Convenience: if cwd has a single child project (common after `qf new demo`), use it.
    if start is None:
        children = [p for p in cur.iterdir() if p.is_dir() and ((p / "qf.project.yaml").is_file() or (p / "qf" / "app.yaml").is_file())]
        if len(children) == 1:
            return children[0]
    return cur


def _load_project_config(root: Path) -> dict:
    config_path = root / "qf.project.yaml"
    if not config_path.is_file():
        # sensible defaults for an in-repo/example layout
        return {
            "name": root.name,
            "version": "0.1.0",
            "qf_dir": "qf",
            "pages_dir": "pages",
            "database_url": f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}",
            "secret_key": "dev-secret-change-me",
            "host": "127.0.0.1",
            "port": 5000,
        }
    import yaml

    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return {}
    return data


def _resolve_project_paths(root: Path, config: dict) -> dict:
    qf_dir = root / str(config.get("qf_dir") or "qf")
    pages_dir = root / str(config.get("pages_dir") or "pages")
    db_url = str(config.get("database_url") or f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}")
    # Resolve relative sqlite paths against project root.
    if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:////"):
        sqlite_path = db_url[len("sqlite:///"):]
        # leave :memory: alone
        if sqlite_path and sqlite_path != ":memory:":
            p = Path(sqlite_path)
            if not p.is_absolute():
                p = (root / p).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            db_url = "sqlite:///" + p.as_posix()
    elif db_url.startswith("sqlite:////"):
        p = Path(db_url[len("sqlite:///"):])
        p.parent.mkdir(parents=True, exist_ok=True)
    return {
        "root": root,
        "qf_dir": qf_dir,
        "pages_dir": pages_dir,
        "db_dir": qf_dir / "db",
        "database_url": db_url,
        "config": config,
    }


def _project_context(start: Path | None = None) -> dict:
    root = _find_project_root(start)
    config = _load_project_config(root)
    return _resolve_project_paths(root, config)


def _iter_yaml_files(*dirs: Path) -> list[Path]:
    files: list[Path] = []
    for d in dirs:
        if d.is_dir():
            files.extend(sorted(p for p in d.rglob("*") if p.suffix in (".yaml", ".yml")))
    return files


def _load_yaml(path: Path) -> Any:
    import yaml

    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def validate_project(root: Path | None = None) -> dict:
    ctx = _project_context(root)
    root = ctx["root"]
    qf_dir = ctx["qf_dir"]
    pages_dir = ctx["pages_dir"]
    db_dir = ctx["db_dir"]
    errors: list[str] = []
    warnings: list[str] = []
    checked = 0

    required = [qf_dir / "app.yaml", qf_dir / "navigation.yaml", db_dir / "manifest.yaml"]
    for path in required:
        if not path.is_file():
            errors.append(f"missing required file: {path.relative_to(root)}")

    yaml_files = _iter_yaml_files(qf_dir, pages_dir)
    docs: list[tuple[Path, Any]] = []
    for path in yaml_files:
        checked += 1
        try:
            data = _load_yaml(path)
        except Exception as exc:
            errors.append(f"invalid YAML {path.relative_to(root)}: {exc}")
            continue
        docs.append((path, data))
        if data is None:
            warnings.append(f"empty YAML document: {path.relative_to(root)}")
        elif not isinstance(data, (dict, list)):
            errors.append(f"top-level YAML must be mapping or list: {path.relative_to(root)}")

    # DB manifest checks
    manifest_path = db_dir / "manifest.yaml"
    manifest = {}
    if manifest_path.is_file():
        try:
            manifest = _load_yaml(manifest_path) or {}
        except Exception:
            manifest = {}
    if isinstance(manifest, dict):
        for section in ("tables", "relations"):
            for rel in (manifest.get(section) or []):
                p = db_dir / str(rel)
                if not p.is_file():
                    errors.append(f"manifest references missing {section} file: {rel}")
        # basic crud/rules presence
        for rel in ("permissions/crud.yaml", "permissions/rules.yaml"):
            if not (db_dir / rel).is_file():
                warnings.append(f"missing recommended permissions file: qf/db/{rel}")

    # Page cross-reference checks (lightweight)
    queries: set[str] = set()
    commands: set[str] = set()
    views: set[str] = set()
    page_docs: list[dict] = []
    for path, data in docs:
        if not isinstance(data, dict):
            continue
        if pages_dir in path.parents or path.parent == pages_dir:
            page_docs.append(data)
        if path.name == "_global.yaml" or pages_dir in path.parents or path.parent == pages_dir:
            for name in (data.get("queries") or {}):
                queries.add(str(name))
            for name in (data.get("commands") or {}):
                commands.add(str(name))
            for name in (data.get("views") or {}):
                views.add(str(name))

    for data in page_docs:
        page = data.get("page") or {}
        tabs = page.get("tabs") or []
        if isinstance(tabs, list):
            for tab in tabs:
                if isinstance(tab, dict):
                    v = tab.get("view")
                    if v and str(v) not in views:
                        # view may be local-only name but we collected all; warn not error
                        warnings.append(f"tab references unknown view '{v}' in page {data.get('key', '<unknown>')}")
        # actions referencing commands
        for name, action in (data.get("actions") or {}).items():
            if isinstance(action, dict):
                cmd = action.get("command")
                if cmd and str(cmd) not in commands:
                    warnings.append(f"action '{name}' references unknown command '{cmd}' in page {data.get('key', '<unknown>')}")
        # form views referencing actions/queries
        for vname, view in (data.get("views") or {}).items():
            if not isinstance(view, dict):
                continue
            action = view.get("action")
            if action and str(action) not in (data.get("actions") or {}) and "." not in str(action):
                # allow local action names; dotted global actions may be elsewhere
                pass
            query = view.get("query")
            if query and str(query) not in queries:
                # query may be python/service-provided; warn only
                warnings.append(f"view '{vname}' references unknown query '{query}' in page {data.get('key', '<unknown>')}")

    # db table yaml basic shape
    tables_dir = db_dir / "tables"
    if tables_dir.is_dir():
        for path in sorted(tables_dir.glob("*.yaml")):
            try:
                data = _load_yaml(path) or {}
            except Exception:
                continue
            if not isinstance(data, dict) or "tables" not in data:
                errors.append(f"table file missing 'tables' mapping: {path.relative_to(root)}")
                continue
            tables = data.get("tables") or {}
            if not isinstance(tables, dict):
                errors.append(f"'tables' must be a mapping: {path.relative_to(root)}")
                continue
            for tname, spec in tables.items():
                if not isinstance(spec, dict):
                    errors.append(f"table '{tname}' spec must be a mapping: {path.relative_to(root)}")
                    continue
                columns = spec.get("columns") or spec.get("fields") or {}
                if not isinstance(columns, dict) or not columns:
                    errors.append(f"table '{tname}' has no columns: {path.relative_to(root)}")

    # permissions crud.yaml shape check
    crud_path = db_dir / "permissions" / "crud.yaml"
    if crud_path.is_file():
        try:
            crud = _load_yaml(crud_path) or {}
            if isinstance(crud, dict):
                tables = crud.get("tables")
                if tables is None:
                    errors.append("permissions/crud.yaml missing 'tables' mapping")
                elif not isinstance(tables, dict):
                    errors.append("permissions/crud.yaml 'tables' must be a mapping")
                else:
                    # check for malformed entries (FSO bug class: bad indentation/structure)
                    for tname, spec in tables.items():
                        if not isinstance(spec, dict):
                            errors.append(f"permissions/crud.yaml table '{tname}' must be a mapping")
                            continue
                        for op in ("read", "create", "update", "delete"):
                            if op in spec and not isinstance(spec[op], list):
                                errors.append(f"permissions/crud.yaml {tname}.{op} must be a list")
            else:
                errors.append("permissions/crud.yaml must be a YAML mapping")
        except Exception as exc:
            errors.append(f"invalid permissions/crud.yaml: {exc}")

    return {
        "ok": len(errors) == 0,
        "root": str(root),
        "checked_files": checked,
        "errors": errors,
        "warnings": warnings,
    }


def _package_root() -> Path:
    # hms/cli.py -> hms/ -> repo root (source) or site-packages/hms
    return Path(__file__).resolve().parent


def _bundled_resource(*parts: str) -> Path | None:
    """Find a bundled resource in source checkout or installed package."""
    candidates: list[Path] = []
    # source checkout: repo root
    repo_root = _package_root().parent
    candidates.append(repo_root.joinpath(*parts))
    # installed: sys.prefix/share/qf/<parts>
    candidates.append(Path(sys.prefix).joinpath("share", "qf", *parts))
    # installed alongside package (e.g. site-packages/qf/...)
    candidates.append(_package_root().joinpath(*parts))
    # some installs place data under <sys.prefix>/qf
    candidates.append(Path(sys.prefix).joinpath(*parts))
    for c in candidates:
        if c.exists():
            return c
    return None


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _starter_files(project_name: str) -> dict[str, str]:
    slug = project_name.strip().lower().replace(" ", "_").replace("-", "_") or "demo"
    title = project_name.strip() or "Demo"
    return {
        "qf.project.yaml": textwrap.dedent(f"""\
            name: {slug}
            version: 0.1.0
            template: starter
            qf_dir: qf
            pages_dir: pages
            database_url: sqlite:///instance/app.db
            secret_key: dev-secret-change-me
            host: 127.0.0.1
            port: 5000
        """),
        "README.md": textwrap.dedent(f"""\
            # {title}

            A starter Qrokflow (QF) app scaffolded by `qf new`.

            ## Quick start

            ```bash
            qf validate
            qf db reset
            qf dev
            ```

            Default dev server: http://127.0.0.1:5000

            ## Project layout

            - `qf.project.yaml` — project config (DB, paths, server)
            - `qf/app.yaml` — app identity/branding
            - `qf/navigation.yaml` — sidebar navigation
            - `qf/db/` — declarative tables, relations, permissions
            - `pages/` — Qrokflow page definitions (views, widgets, queries, commands)
            - `tests/` — smoke tests

            ## Commands

            ```bash
            qf validate        # validate YAML/refs
            qf test            # run tests against temp SQLite
            qf db reset        # recreate DB schema
            qf db migrate      # apply safe schema changes
            qf dev             # run local dev server
            ```
        """),
        ".env.example": textwrap.dedent("""\
            FLASK_ENV=development
            SECRET_KEY=dev-secret-change-me
            DATABASE_URL=sqlite:///instance/app.db
        """),
        "qf/app.yaml": textwrap.dedent(f"""\
            app:
              name: {title}
              short_name: {title[:12]}
              tagline: A Qrokflow starter app
              icon: fas fa-cubes
              login_title: {title}
              login_subtitle: Sign in to continue
              show_patient_context: false
              show_default_credentials: true
        """),
        "qf/navigation.yaml": textwrap.dedent("""\
            navigation:
              groups:
                - label: Main
                  icon: fas fa-home
                  items:
                    - label: Dashboard
                      icon: fas fa-chart-pie
                      page: home.dashboard
                    - label: Items
                      icon: fas fa-box
                      page: catalog.items
        """),
        "qf/db/manifest.yaml": textwrap.dedent("""\
            version: 1
            name: starter
            description: Starter QF project schema
            paths:
              tables: tables
              relations: relations
              migrations: migrations
              permissions: permissions
            packs:
              core:
                tables: [core.yaml]
                relations: []
        """),
        "qf/db/tables/core.yaml": textwrap.dedent("""\
            version: 1
            tables:
              app_items:
                columns:
                  id: {type: "integer", primary_key: true, autoincrement: true}
                  name: {type: "string(200)", nullable: false}
                  sku: {type: "string(80)"}
                  description: {type: "text"}
                  category: {type: "string(120)"}
                  unit_price: {type: "numeric(12,2)", default: 0}
                  is_active: {type: "boolean", default: true}
                  created_at: {type: "timestamp", default: "current_timestamp"}
                indexes:
                  - {name: "ix_app_items_sku", columns: ["sku"]}
                  - {name: "ix_app_items_name", columns: ["name"]}
        """),
        "qf/db/permissions/crud.yaml": textwrap.dedent("""\
            version: 1
            tables:
              app_items:
                create:
                  - Admin
                  - User
                delete:
                  - Admin
                read:
                  - Admin
                  - User
                update:
                  - Admin
                  - User
        """),
        "qf/db/permissions/rules.yaml": textwrap.dedent("""\
            version: 1
            rules: []
        """),
        "pages/_global.yaml": textwrap.dedent("""\
            queries: {}
            commands: {}
        """),
        "pages/_shared.yaml": textwrap.dedent("""\
            widgets:
              quick_actions:
                type: quick_actions
                title: Quick actions
                col: 12
                actions:
                  - label: New item
                    icon: fas fa-plus
                    page: catalog.items
                    tab: new
                    variant: primary
                    permission: manage_data
                  - label: View items
                    icon: fas fa-box
                    page: catalog.items
                    variant: secondary
                    permission: view_dashboard
        """),
        "pages/home_dashboard.yaml": textwrap.dedent("""\
            key: home.dashboard
            version: 1
            status: published
            name: Dashboard
            description: Starter dashboard with widgets.
            page:
              title: Dashboard
              tabs:
                - key: overview
                  label: Overview
                  view: home.overview
                  permission: view_dashboard
                  default: true
            queries:
              dashboard.summary:
                permission: view_dashboard
                summary:
                  items: {model: AppItems}
                  active_items: {model: AppItems, where: {is_active: true}}
              dashboard.recent_items:
                permission: view_dashboard
                model: AppItems
                rows:
                  id: id
                  name: name
                  sku: sku
                  category: category
                order: [{field: id, dir: desc}]
                limit: 5
                paginate: false
            views:
              home.overview:
                type: dashboard
                query: dashboard.summary
                widgets:
                  - kpi_items
                  - kpi_active
                  - recent_items
                  - quick_actions
            widgets:
              kpi_items:
                type: metric
                title: Total items
                icon: fas fa-box
                col: 3
                variant: primary
                permission: view_dashboard
                query: dashboard.summary
                value: items
                format: number
                link: catalog.items
              kpi_active:
                type: metric
                title: Active items
                icon: fas fa-check-circle
                col: 3
                variant: success
                permission: view_dashboard
                query: dashboard.summary
                value: active_items
                format: number
                link: catalog.items
              recent_items:
                type: list
                title: Recent items
                col: 6
                query: dashboard.recent_items
                columns:
                  - {key: name, label: Name}
                  - {key: sku, label: SKU}
                  - {key: category, label: Category}
                limit: 5
                row_page: catalog.items
                row_tab: edit
                row_param: item_id
                row_key: id
                empty: No items yet.
        """),
        "pages/items.yaml": textwrap.dedent("""\
            key: catalog.items
            version: 1
            status: published
            name: Items
            description: Manage catalog items.
            page:
              title: Items
              actions:
                - type: link
                  label: New item
                  icon: fas fa-plus
                  page: catalog.items
                  tab: new
                  variant: primary
                  permission: manage_data
              tabs:
                - key: list
                  label: Items
                  view: items.list
                  permission: view_dashboard
                  default: true
                - key: new
                  label: New item
                  view: items.new
                  permission: manage_data
                  hidden: true
                - key: edit
                  label: Edit item
                  view: items.edit
                  permission: manage_data
                  hidden: true
            queries:
              catalog.items:
                permission: view_dashboard
                model: AppItems
                rows:
                  id: id
                  name: name
                  sku: sku
                  description: description
                  category: category
                  unit_price: unit_price
                  is_active: is_active
                search: [name, sku, category]
                order: [{field: id, dir: desc}]
                paginate: false
              catalog.item:
                permission: view_dashboard
                single:
                  model: AppItems
                  lookup: {param: item_id, field: id}
            commands:
              catalog.item.create:
                permission: manage_data
                model: AppItems
                operation: create
                required: [name]
                fields:
                  name: {param: name}
                  sku: {param: sku}
                  description: {param: description}
                  category: {param: category}
                  unit_price: {param: unit_price}
                  is_active: {param: is_active}
                result: {item_id: id}
              catalog.item.update:
                permission: manage_data
                model: AppItems
                operation: update
                lookup: {param: item_id, field: id}
                required: [name]
                fields:
                  name: {param: name}
                  sku: {param: sku}
                  description: {param: description}
                  category: {param: category}
                  unit_price: {param: unit_price}
                  is_active: {param: is_active}
                result: {item_id: id}
            actions:
              catalog.item.create:
                command: catalog.item.create
                permission: manage_data
                redirect:
                  page: catalog.items
                  tab: edit
                  params: {item_id: $result.item_id}
              catalog.item.update:
                command: catalog.item.update
                permission: manage_data
                redirect:
                  page: catalog.items
                  tab: edit
                  params: {item_id: $result.item_id}
            views:
              items.list:
                type: list
                query: catalog.items
                columns:
                  - {key: name, label: Name}
                  - {key: sku, label: SKU}
                  - {key: category, label: Category}
                  - {key: unit_price, label: Unit price, format: money}
                row_page: catalog.items
                row_tab: edit
                row_param: item_id
                row_label: Edit
                empty: No items yet.
              items.new:
                type: form
                action: catalog.item.create
                submit: Create item
                cancel_page: catalog.items
                fields:
                  - {key: name, label: Name, type: text, required: true, col: 6, section: Item}
                  - {key: sku, label: SKU, type: text, col: 3, section: Item}
                  - {key: category, label: Category, type: text, col: 3, section: Item}
                  - {key: unit_price, label: Unit price, type: number, col: 4, section: Item}
                  - {key: description, label: Description, type: textarea, col: 8, section: Item}
                  - {key: is_active, label: Active, type: checkbox, value: '1', section: Item}
              items.edit:
                type: form
                action: catalog.item.update
                query: catalog.item
                submit: Save item
                cancel_page: catalog.items
                fields:
                  - {key: name, label: Name, type: text, required: true, col: 6, section: Item}
                  - {key: sku, label: SKU, type: text, col: 3, section: Item}
                  - {key: category, label: Category, type: text, col: 3, section: Item}
                  - {key: unit_price, label: Unit price, type: number, col: 4, section: Item}
                  - {key: description, label: Description, type: textarea, col: 8, section: Item}
                  - {key: is_active, label: Active, type: checkbox, value: '1', section: Item}
        """),
        "tests/test_smoke.py": _starter_smoke_test(slug),
    }


def _starter_smoke_test(project_name: str) -> str:
    return textwrap.dedent(f"""\
        import os
        import sys
        import unittest
        from pathlib import Path

        ROOT = Path(__file__).resolve().parents[1]


        def _make_app():
            # Isolated DB per test run.
            db_path = ROOT / 'instance' / 'test_smoke.db'
            db_path.parent.mkdir(parents=True, exist_ok=True)
            if db_path.exists():
                db_path.unlink()
            os.environ['DATABASE_URL'] = 'sqlite:///' + db_path.as_posix()
            os.environ['QF_APP_DIR'] = str(ROOT / 'qf')
            os.environ['QF_DB_DIR'] = str(ROOT / 'qf' / 'db')
            os.environ['QF_PAGES_DIR'] = str(ROOT / 'pages')
            os.environ.setdefault('FLASK_ENV', 'testing')
            # Ensure project pages are discoverable.
            sys.path.insert(0, str(ROOT))
            from hms import create_app
            app = create_app('testing')
            app.config['TESTING'] = True
            app.config['WTF_CSRF_ENABLED'] = False
            return app


        class StarterSmokeTest(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                cls.app = _make_app()
                cls.ctx = cls.app.app_context()
                cls.ctx.push()
                from hms.extensions import db
                db.create_all()
                cls.db = db
                # seed minimal roles/permissions used by QF page checks
                from hms.models import Role, User
                from werkzeug.security import generate_password_hash
                role = Role.query.filter_by(name='Admin').first()
                if not role:
                    role = Role(name='Admin', description='Admin', is_system_role=True,
                                permissions={{'manage_system': True, 'view_dashboard': True,
                                             'manage_data': True, 'view_data': True}})
                    cls.db.session.add(role)
                    cls.db.session.flush()
                user = User.query.filter_by(username='admin').first()
                if not user:
                    user = User(username='admin', email='admin@example.com',
                                first_name='Admin', last_name='User',
                                password_hash=generate_password_hash('admin123'),
                                role_id=role.id, is_active=True)
                    cls.db.session.add(user)
                cls.db.session.commit()
                # Register runtime and publish pages after models exist.
                from hms.services.pages import sync_pages
                from hms.services.qf_models import load_schema_models
                load_schema_models()
                sync_pages()
                cls.db.session.commit()

            @classmethod
            def tearDownClass(cls):
                try:
                    cls.db.session.remove()
                    cls.db.drop_all()
                except Exception:
                    try:
                        cls.db.session.rollback()
                    except Exception:
                        pass
                try:
                    cls.db.engine.dispose()
                except Exception:
                    pass
                try:
                    cls.ctx.pop()
                except Exception:
                    pass

            def login(self):
                client = self.app.test_client()
                resp = client.post('/auth/login', data={{'username': 'admin', 'password': 'admin123'}}, follow_redirects=False)
                self.assertIn(resp.status_code, (302, 303))
                return client

            def test_dashboard_renders(self):
                client = self.login()
                resp = client.get('/q/home.dashboard')
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn('Dashboard', body)

            def test_items_list_renders(self):
                client = self.login()
                resp = client.get('/q/catalog.items')
                self.assertEqual(resp.status_code, 200)
                self.assertIn('Items', resp.get_data(as_text=True))

            def test_create_item(self):
                client = self.login()
                resp = client.post('/q/catalog.items/action/catalog.item.create', data={{
                    'name': 'Sample item',
                    'sku': 'SKU-1',
                    'category': 'General',
                    'unit_price': '9.99',
                    'is_active': '1',
                }}, follow_redirects=True)
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn('Sample item', body)


        if __name__ == '__main__':
            unittest.main()
    """)


def _warehouse_smoke_test() -> str:
    return textwrap.dedent("""\
        import os
        import sys
        import unittest
        from pathlib import Path

        ROOT = Path(__file__).resolve().parents[1]


        def _make_app():
            db_path = ROOT / 'instance' / 'test_smoke.db'
            db_path.parent.mkdir(parents=True, exist_ok=True)
            if db_path.exists():
                db_path.unlink()
            os.environ['DATABASE_URL'] = 'sqlite:///' + db_path.as_posix()
            os.environ['QF_APP_DIR'] = str(ROOT / 'qf')
            os.environ['QF_DB_DIR'] = str(ROOT / 'qf' / 'db')
            os.environ['QF_PAGES_DIR'] = str(ROOT / 'pages')
            os.environ.setdefault('FLASK_ENV', 'testing')
            sys.path.insert(0, str(ROOT))
            from hms import create_app
            app = create_app('testing')
            app.config['TESTING'] = True
            app.config['WTF_CSRF_ENABLED'] = False
            return app


        class WarehouseSmokeTest(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                cls.app = _make_app()
                cls.ctx = cls.app.app_context()
                cls.ctx.push()
                from hms.extensions import db
                db.create_all()
                cls.db = db
                from hms.models import Role, User
                from werkzeug.security import generate_password_hash
                role = Role.query.filter_by(name='Admin').first()
                if not role:
                    role = Role(name='Admin', description='Admin', is_system_role=True,
                                permissions={'manage_system': True, 'view_dashboard': True,
                                             'manage_data': True, 'view_data': True})
                    cls.db.session.add(role)
                    cls.db.session.flush()
                user = User.query.filter_by(username='admin').first()
                if not user:
                    user = User(username='admin', email='admin@example.com',
                                first_name='Admin', last_name='User',
                                password_hash=generate_password_hash('admin123'),
                                role_id=role.id, is_active=True)
                    cls.db.session.add(user)
                cls.db.session.commit()
                from hms.services.pages import register_page_runtime, sync_pages
                from hms.services.qf_models import load_schema_models
                load_schema_models()
                register_page_runtime()
                sync_pages()
                cls.db.session.commit()

            @classmethod
            def tearDownClass(cls):
                try:
                    cls.db.session.remove()
                    cls.db.drop_all()
                except Exception:
                    try:
                        cls.db.session.rollback()
                    except Exception:
                        pass
                try:
                    cls.db.engine.dispose()
                except Exception:
                    pass
                try:
                    cls.ctx.pop()
                except Exception:
                    pass

            def login(self):
                client = self.app.test_client()
                resp = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
                self.assertIn(resp.status_code, (302, 303))
                return client

            def test_dashboard_renders(self):
                client = self.login()
                resp = client.get('/q/home.dashboard')
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn('Warehouse', body)

            def test_items_list_renders(self):
                client = self.login()
                resp = client.get('/q/warehouse.items')
                self.assertEqual(resp.status_code, 200)
                self.assertIn('Items', resp.get_data(as_text=True))

            def test_create_item(self):
                client = self.login()
                resp = client.post('/q/warehouse.items/action/warehouse.item.create', data={
                    'sku': 'SKU-100',
                    'name': 'Test Widget',
                    'uom': 'unit',
                    'unit_cost': '5',
                    'sale_price': '10',
                    'reorder_level': '1',
                    'is_active': '1',
                }, follow_redirects=True)
                self.assertEqual(resp.status_code, 200)
                body = resp.get_data(as_text=True)
                self.assertIn('Test Widget', body)


        if __name__ == '__main__':
            unittest.main()
    """)


def _warehouse_project_yaml(project_name: str) -> str:
    slug = project_name.strip().lower().replace(" ", "_").replace("-", "_") or "warehouse"
    return textwrap.dedent(f"""\
        name: {slug}
        version: 0.1.0
        template: warehouse_erp
        qf_dir: qf
        pages_dir: pages
        database_url: sqlite:///instance/app.db
        secret_key: dev-secret-change-me
        host: 127.0.0.1
        port: 5000
    """)


def _scaffold_starter(target: Path, project_name: str) -> None:
    # Start from bundled QF db schema so platform/auth tables exist.
    bundled_db = _bundled_resource('qf', 'db')
    if bundled_db and bundled_db.is_dir():
        _copy_tree(bundled_db, target / 'qf' / 'db')
    # Write starter app/pages/config (overlays app identity, nav, pages, project config).
    for rel, content in _starter_files(project_name).items():
        # Don't clobber the bundled db schema; we merge app_items below.
        if rel.startswith('qf/db/'):
            continue
        _write(target / rel, content)
    # Ensure app_items table exists in the DB schema.
    _ensure_app_items_schema(target / 'qf' / 'db')


def _ensure_crud_table(crud_path: Path, table_name: str, spec: dict) -> None:
    """Insert/merge a table entry into crud.yaml without relying on line anchors.

    This is position-independent and safe when version: is at top or bottom.
    """
    import yaml

    if crud_path.is_file():
        data = yaml.safe_load(crud_path.read_text(encoding="utf-8")) or {}
    else:
        data = {}
    if not isinstance(data, dict):
        data = {}
    tables = data.get("tables")
    if not isinstance(tables, dict):
        tables = {}
        data["tables"] = tables
    if table_name not in tables:
        tables[table_name] = spec
    data.setdefault("version", 1)
    crud_path.parent.mkdir(parents=True, exist_ok=True)
    crud_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=False), encoding="utf-8")


def _ensure_app_items_schema(db_dir: Path) -> None:
    """Ensure starter app_items table/manifest/crud exist on top of base schema."""
    import yaml

    tables_dir = db_dir / "tables"
    tables_dir.mkdir(parents=True, exist_ok=True)
    app_items_path = tables_dir / "app_items.yaml"
    if not app_items_path.exists():
        _write(app_items_path, textwrap.dedent("""\
            version: 1
            tables:
              app_items:
                columns:
                  id: {type: "integer", primary_key: true, autoincrement: true}
                  name: {type: "string(200)", nullable: false}
                  sku: {type: "string(80)"}
                  description: {type: "text"}
                  category: {type: "string(120)"}
                  unit_price: {type: "numeric(12,2)", default: 0}
                  is_active: {type: "boolean", default: true}
                  created_at: {type: "timestamp", default: "current_timestamp"}
                indexes:
                  - {name: "ix_app_items_sku", columns: ["sku"]}
                  - {name: "ix_app_items_name", columns: ["name"]}
        """))

    manifest_path = db_dir / "manifest.yaml"
    manifest = {}
    if manifest_path.is_file():
        try:
            loaded = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                manifest = loaded
        except Exception:
            manifest = {}
    manifest.setdefault("version", 1)
    manifest.setdefault("name", manifest.get("name") or "starter")
    manifest.setdefault("paths", {"tables": "tables", "relations": "relations", "migrations": "migrations", "permissions": "permissions"})
    packs = manifest.get("packs")
    if not isinstance(packs, dict):
        packs = {}
        manifest["packs"] = packs
    starter_pack = packs.get("starter")
    if not isinstance(starter_pack, dict):
        starter_pack = {"tables": [], "relations": []}
        packs["starter"] = starter_pack
    tables = starter_pack.get("tables")
    if not isinstance(tables, list):
        tables = []
        starter_pack["tables"] = tables
    if "app_items.yaml" not in tables:
        tables.append("app_items.yaml")
    # Ensure relations dir/list exists
    rels = starter_pack.get("relations")
    if not isinstance(rels, list):
        starter_pack["relations"] = []
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=False), encoding="utf-8")

    crud_path = db_dir / "permissions" / "crud.yaml"
    _ensure_crud_table(crud_path, "app_items", {
        "create": ["Admin", "User"],
        "delete": ["Admin"],
        "read": ["Admin", "User"],
        "update": ["Admin", "User"],
    })


def _scaffold_warehouse(target: Path, project_name: str) -> None:
    # Prefer bundled example (source checkout or installed share/qf/examples).
    example = _bundled_resource("examples", "warehouse_erp")
    used_example = bool(example and example.is_dir())
    if used_example:
        # Copy example contents into target.
        for child in example.iterdir():  # type: ignore[union-attr]
            dest = target / child.name
            if child.is_dir():
                _copy_tree(child, dest)
            else:
                shutil.copy2(child, dest)
    else:
        # Fallback: generate a minimal warehouse-shaped project from starter + note.
        _scaffold_starter(target, project_name)
        # Adjust identity but keep starter pages/schema so the smoke test matches.
        _write(target / "qf" / "app.yaml", textwrap.dedent("""\
            app:
              name: Warehouse ERP
              short_name: WMS
              tagline: Inventory, purchasing and fulfilment
              icon: fas fa-warehouse
              login_title: Warehouse ERP
              login_subtitle: Sign in to manage inventory and orders
              show_patient_context: false
              show_default_credentials: true
        """))
        _write(target / "qf" / "navigation.yaml", textwrap.dedent("""\
            navigation:
              groups:
                - label: Main
                  icon: fas fa-home
                  items:
                    - label: Dashboard
                      icon: fas fa-chart-pie
                      page: home.dashboard
                    - label: Items
                      icon: fas fa-box
                      page: catalog.items
        """))
    # Add/overwrite project config.
    _write(target / "qf.project.yaml", _warehouse_project_yaml(project_name))
    # Use the smoke test that matches the actual scaffold shape.
    if used_example:
        _write(target / "tests" / "test_smoke.py", _warehouse_smoke_test())
    else:
        _write(target / "tests" / "test_smoke.py", _starter_smoke_test(project_name))
    # Ensure instance dir exists for relative sqlite path.
    (target / "instance").mkdir(parents=True, exist_ok=True)
    # Ensure crud.yaml has version key and is normalized (position-independent).
    crud = target / "qf" / "db" / "permissions" / "crud.yaml"
    if crud.is_file():
        try:
            import yaml
            data = yaml.safe_load(crud.read_text(encoding="utf-8")) or {}
            if isinstance(data, dict):
                data.setdefault("version", 1)
                crud.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=False), encoding="utf-8")
        except Exception:
            pass
    # Make sure README exists / is sensible.
    readme = target / "README.md"
    if not readme.exists():
        _write(readme, "# Warehouse ERP\n\nScaffolded by `qf new --template warehouse_erp`.\n")


def scaffold_project(name: str, template: str = "starter", root: Path | None = None, force: bool = False) -> Path:
    root = Path(root) if root else Path.cwd()
    target = (root / name).resolve()
    if target.exists() and any(target.iterdir()) and not force:
        raise FileExistsError(f"Target directory is not empty: {target}")
    target.mkdir(parents=True, exist_ok=True)

    template = (template or "starter").lower().strip()
    if template in ("starter", "demo", "basic"):
        _scaffold_starter(target, name)
    elif template in ("warehouse", "warehouse_erp", "erp"):
        _scaffold_warehouse(target, name)
    else:
        raise ValueError(f"Unknown template '{template}'. Available: starter, warehouse_erp")

    # Ensure standard dirs exist.
    (target / "instance").mkdir(parents=True, exist_ok=True)
    (target / "qf" / "db" / "relations").mkdir(parents=True, exist_ok=True)
    (target / "qf" / "db" / "migrations").mkdir(parents=True, exist_ok=True)
    (target / "qf" / "db" / "permissions").mkdir(parents=True, exist_ok=True)
    (target / "pages").mkdir(parents=True, exist_ok=True)
    (target / "tests").mkdir(parents=True, exist_ok=True)
    # gitignore
    gi = target / ".gitignore"
    if not gi.exists():
        _write(gi, "instance/\n__pycache__/\n*.pyc\n.env\n.qf/\n")
    return target


def _env_for_project(ctx: dict) -> dict:
    env = os.environ.copy()
    env["QF_APP_DIR"] = str(ctx["qf_dir"])
    env["QF_DB_DIR"] = str(ctx["db_dir"])
    env["QF_PAGES_DIR"] = str(ctx["pages_dir"])
    env["DATABASE_URL"] = str(ctx["database_url"])
    env.setdefault("FLASK_ENV", "development")
    # Make sure repo/package is importable
    root = str(ctx["root"])
    pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root + (os.pathsep + pp if pp else "")
    return env


def _run(cmd: list[str], *, cwd: Path, env: dict, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), env=env, text=True,
                          capture_output=capture)


def cmd_new(args: argparse.Namespace) -> int:
    name = args.name
    template = args.template
    target_root = Path(args.dir).resolve() if args.dir else Path.cwd()
    as_json = args.json
    try:
        target = scaffold_project(name, template=template, root=target_root, force=args.force)
    except FileExistsError as exc:
        return _err(str(exc), as_json)
    except Exception as exc:
        return _err(f"scaffold failed: {exc}", as_json)
    return _ok(f"Created {template} project at {target}", as_json,
               project=str(target), template=template)


def cmd_init(args: argparse.Namespace) -> int:
    # init is an alias-like command: scaffold into current directory or named dir
    if args.name:
        return cmd_new(args)
    # initialize current directory as a project if empty-ish
    root = Path.cwd().resolve()
    as_json = args.json
    marker = root / "qf.project.yaml"
    if marker.exists() and not args.force:
        return _err(f"Project already initialized: {marker}", as_json)
    name = root.name
    template = getattr(args, "template", "starter") or "starter"
    try:
        # scaffold into a temp then copy? easier: scaffold into dir by using its name under parent when empty
        if any(root.iterdir()) and not args.force:
            # create files in place without overwriting existing
            files = _starter_files(name) if template in ("starter", "demo", "basic") else None
            if template in ("warehouse", "warehouse_erp", "erp"):
                _scaffold_warehouse(root, name)
            else:
                for rel, content in _starter_files(name).items():
                    p = root / rel
                    if not p.exists():
                        _write(p, content)
                (root / "instance").mkdir(parents=True, exist_ok=True)
        else:
            for rel, content in _starter_files(name).items():
                _write(root / rel, content)
            (root / "instance").mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return _err(f"init failed: {exc}", as_json)
    return _ok(f"Initialized QF project in {root}", as_json, project=str(root), template=template)


def cmd_validate(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    result = validate_project(ctx["root"])
    as_json = args.json
    if as_json:
        _echo(result, as_json=True)
    else:
        status = "OK" if result["ok"] else "FAILED"
        print(f"Validation {status}: {result['checked_files']} YAML files checked")
        for e in result["errors"]:
            print(f"  ERROR: {e}")
        for w in result["warnings"]:
            print(f"  WARN:  {w}")
    return 0 if result["ok"] else 2


def cmd_test(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    env = _env_for_project(ctx)
    # Ensure isolated DB if not already set by tests themselves.
    env.setdefault("FLASK_ENV", "testing")
    as_json = args.json
    test_dir = ctx["root"] / "tests"
    if not test_dir.is_dir():
        return _err(f"No tests directory found at {test_dir}", as_json)

    # Prefer pytest, fall back to unittest.
    cmd = [sys.executable, "-m", "pytest", "-q"] if _module_available("pytest") else [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test*.py"]
    if args.verbose and "-q" in cmd:
        cmd.remove("-q")
        cmd.append("-v")
    proc = _run(cmd, cwd=ctx["root"], env=env)
    if as_json:
        _echo({"ok": proc.returncode == 0, "exit_code": proc.returncode, "command": cmd, "cwd": str(ctx["root"])}, True)
    return proc.returncode


def _module_available(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


def _bootstrap_app(ctx: dict):
    env = _env_for_project(ctx)
    os.environ.update(env)
    # Ensure qf dir is discoverable
    from hms import create_app
    app = create_app(auto_migrate=False)
    return app


def _ensure_db_dirs(ctx: dict) -> None:
    db_url = ctx["database_url"]
    if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:////"):
        p = Path(db_url[len("sqlite:///"):])
        if str(p) != ":memory:":
            p.parent.mkdir(parents=True, exist_ok=True)
    if db_url.startswith("sqlite:////"):
        p = Path(db_url[len("sqlite:///"):])
        p.parent.mkdir(parents=True, exist_ok=True)
    (ctx["root"] / "instance").mkdir(parents=True, exist_ok=True)


def _seed_minimal_auth() -> None:
    "Seed baseline roles/admin for a standalone project."
    from hms.extensions import db
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash

    # Try to use the full manage seeder if available (HealthOS repo context).
    try:
        from manage import seed_roles, seed_admin
        seed_roles()
        seed_admin()
        return
    except Exception:
        pass

    admin = Role.query.filter_by(name='Admin').first()
    if not admin:
        admin = Role(name='Admin', description='Administrator', is_system_role=True,
                     permissions={'manage_system': True, 'view_dashboard': True,
                                  'manage_data': True, 'view_data': True,
                                  'manage_users': True})
        db.session.add(admin)
        db.session.flush()
    user_role = Role.query.filter_by(name='User').first()
    if not user_role:
        user_role = Role(name='User', description='User', is_system_role=True,
                         permissions={'view_dashboard': True, 'view_data': True})
        db.session.add(user_role)
        db.session.flush()
    if not User.query.filter_by(username='admin').first():
        db.session.add(User(username='admin', email='admin@example.com',
                            first_name='Admin', last_name='User',
                            password_hash=generate_password_hash('admin123'),
                            role_id=admin.id, is_active=True))
    db.session.commit()


def cmd_db(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    as_json = args.json
    action = args.db_action
    _ensure_db_dirs(ctx)
    db_url = ctx["database_url"]

    env = _env_for_project(ctx)
    os.environ.update(env)

    try:
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
    except Exception as exc:
        return _err(f"failed to load app: {exc}", as_json)

    with app.app_context():
        from sqlalchemy import inspect
        if action == "reset":
            try:
                # Drop everything (including non-metadata tables).
                with db.engine.begin() as conn:
                    if db.engine.dialect.name == 'sqlite':
                        conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
                    db.metadata.drop_all(bind=conn)
                    for table_name in inspect(conn).get_table_names():
                        conn.exec_driver_sql(f'DROP TABLE IF EXISTS "' + table_name + '"')
                    if db.engine.dialect.name == 'sqlite':
                        conn.exec_driver_sql('PRAGMA foreign_keys=ON')

                db.create_all()

                schema_result = None
                try:
                    from hms.services.qf_schema import ensure_schema
                    schema_result = ensure_schema(db.engine)
                except Exception:
                    schema_result = None

                try:
                    from hms.services.qf_models import load_schema_models
                    load_schema_models()
                except Exception:
                    pass

                _seed_minimal_auth()
                details = {"database_url": db_url}
                if schema_result:
                    details["tables_created"] = len(schema_result.get("tables_created", []))
                    details["indexes_created"] = len(schema_result.get("indexes_created", []))
                return _ok("Database reset complete", as_json, **details)
            except Exception as exc:
                return _err(f"db reset failed: {exc}", as_json)
        elif action == "migrate":
            try:
                db.create_all()
                schema_result = None
                try:
                    from hms.services.qf_schema import ensure_schema, auto_migrate
                    try:
                        schema_result = auto_migrate(db.engine)
                    except Exception:
                        schema_result = ensure_schema(db.engine)
                except Exception:
                    schema_result = None
                try:
                    from hms.services.qf_models import load_schema_models
                    load_schema_models()
                except Exception:
                    pass
                details = {"database_url": db_url}
                if schema_result:
                    details["schema"] = schema_result
                return _ok("Database migration complete", as_json, **details)
            except Exception as exc:
                return _err(f"db migrate failed: {exc}", as_json)
        elif action == "status":
            try:
                inspector = inspect(db.engine)
                tables = sorted(inspector.get_table_names())
                return _ok("Database status", as_json, database_url=db_url, tables=tables, table_count=len(tables))
            except Exception as exc:
                return _err(f"db status failed: {exc}", as_json)
        else:
            return _err(f"Unknown db action: {action}", as_json)


def cmd_dev(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    as_json = args.json
    _ensure_db_dirs(ctx)
    env = _env_for_project(ctx)
    os.environ.update(env)
    host = args.host or ctx["config"].get("host", "127.0.0.1")
    port = str(args.port or ctx["config"].get("port", 5000))
    debug = not args.no_debug

    if as_json:
        _echo({"ok": True, "message": "starting dev server", "host": host, "port": port, "database_url": ctx["database_url"]}, True)
    else:
        print(f"Starting QF dev server on http://{host}:{port}")
        print(f"  project: {ctx['root']}")
        print(f"  db:      {ctx['database_url']}")

    # Run via python -m flask or directly with app.py-like entry.
    # Use create_app directly for portability.
    try:
        from hms import create_app
        app = create_app(auto_migrate=True)
        app.run(host=host, port=int(port), debug=debug)
        return 0
    except Exception as exc:
        return _err(f"dev server failed: {exc}", as_json)


def cmd_doctor(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    as_json = args.json
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "", warn: bool = False):
        checks.append({"name": name, "ok": ok, "warn": warn and not ok, "detail": detail})

    check("python", sys.version_info >= (3, 11), sys.version.split()[0])
    for mod in ("flask", "flask_sqlalchemy", "flask_login", "flask_migrate", "yaml", "sqlalchemy"):
        try:
            __import__(mod)
            check(f"import:{mod}", True, "available")
        except Exception as exc:
            check(f"import:{mod}", False, str(exc))

    check("project_root", ctx["root"].exists(), str(ctx["root"]))
    check("qf_dir", ctx["qf_dir"].is_dir(), str(ctx["qf_dir"]))
    check("pages_dir", ctx["pages_dir"].is_dir(), str(ctx["pages_dir"]), warn=True)
    check("qf.app_yaml", (ctx["qf_dir"] / "app.yaml").is_file(), str(ctx["qf_dir"] / "app.yaml"))
    check("qf.navigation", (ctx["qf_dir"] / "navigation.yaml").is_file(), str(ctx["qf_dir"] / "navigation.yaml"))
    check("qf.db_manifest", (ctx["db_dir"] / "manifest.yaml").is_file(), str(ctx["db_dir"] / "manifest.yaml"))
    check("database_url", bool(ctx["database_url"]), ctx["database_url"])

    # DB connectivity
    db_ok = False
    db_detail = ""
    try:
        _ensure_db_dirs(ctx)
        env = _env_for_project(ctx)
        os.environ.update(env)
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
        with app.app_context():
            db.session.execute(db.text("SELECT 1"))
            db_ok = True
            db_detail = "connect ok"
    except Exception as exc:
        db_detail = str(exc)
    check("database_connect", db_ok, db_detail, warn=True)

    # config file
    cfg = ctx["root"] / "qf.project.yaml"
    check("qf.project.yaml", cfg.is_file(), str(cfg), warn=True)

    passed = sum(1 for c in checks if c["ok"])
    failed = [c for c in checks if not c["ok"] and not c["warn"]]
    warns = [c for c in checks if not c["ok"] and c["warn"]]
    ok = len(failed) == 0
    payload = {"ok": ok, "passed": passed, "failed": len(failed), "warnings": len(warns), "checks": checks}
    if as_json:
        _echo(payload, True)
    else:
        for c in checks:
            mark = "PASS" if c["ok"] else ("WARN" if c["warn"] else "FAIL")
            print(f"[{mark}] {c['name']}: {c['detail']}")
        print(f"\n{passed} passed, {len(failed)} failed, {len(warns)} warnings")
    return 0 if ok else 1


def cmd_lint(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    as_json = args.json
    # Basic lint: validate + optional ruff
    result = validate_project(ctx["root"])
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    if _module_available("ruff"):
        proc = subprocess.run([sys.executable, "-m", "ruff", "check", str(ctx["root"] / "pages"), str(ctx["root"] / "qf")],
                              cwd=str(ctx["root"]), text=True, capture_output=True)
        if proc.returncode != 0:
            errors.append("ruff check reported issues")
    payload = {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}
    if as_json:
        _echo(payload, True)
    else:
        print("Lint OK" if payload["ok"] else "Lint FAILED")
        for e in errors:
            print(f"  ERROR: {e}")
        for w in warnings:
            print(f"  WARN: {w}")
    return 0 if payload["ok"] else 2


def cmd_fmt(args: argparse.Namespace) -> int:
    as_json = args.json
    # No-op formatter for YAML projects (keeps command contract); report clearly.
    msg = "No YAML formatter configured; files left unchanged. Use an external formatter if desired."
    return _ok(msg, as_json, changed=False)


def cmd_build(args: argparse.Namespace) -> int:
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    as_json = args.json
    out_dir = Path(args.output).resolve() if args.output else (ctx["root"] / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    name = ctx["config"].get("name", ctx["root"].name)
    version = ctx["config"].get("version", "0.1.0")
    archive_base = out_dir / f"{name}-{version}"
    # Create zip
    archive = shutil.make_archive(str(archive_base), "zip", root_dir=str(ctx["root"]))
    return _ok(f"Built {archive}", as_json, archive=archive)


def cmd_export(args: argparse.Namespace) -> int:
    # Alias for build
    return cmd_build(args)


def cmd_pack(args: argparse.Namespace) -> int:
    as_json = args.json
    action = args.pack_action
    if action == "list":
        packs_dir = _bundled_resource("packs")
        items = []
        if packs_dir and packs_dir.is_dir():
            for p in sorted(packs_dir.glob("*.yaml")):
                items.append(p.stem)
        return _ok("Packs listed", as_json, packs=items)
    elif action == "install":
        name = args.name
        if not name:
            return _err("pack name required", as_json)
        src = _bundled_resource("packs", f"{name}.yaml")
        if not src:
            return _err(f"Pack not found: {name}", as_json)
        ctx = _project_context(Path(args.path).resolve() if args.path else None)
        dest = ctx["root"] / "packs" / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return _ok(f"Installed pack {name}", as_json, dest=str(dest))
    return _err(f"Unknown pack action: {action}", as_json)


def cmd_deploy(args: argparse.Namespace) -> int:
    as_json = args.json
    ctx = _project_context(Path(args.path).resolve() if args.path else None)
    adapter = args.adapter or ctx["config"].get("deploy", {}).get("adapter", "docker")
    # Configurable/adapter-based: we don't run a hosted deploy; we emit a plan/command.
    plan = {
        "adapter": adapter,
        "project": str(ctx["root"]),
        "next_steps": [],
    }
    if adapter == "docker":
        plan["next_steps"] = [
            "docker build -t <image> .",
            "docker run -p 5000:5000 -e DATABASE_URL=... <image>",
        ]
    elif adapter == "gunicorn":
        plan["next_steps"] = [
            "pip install .",
            "gunicorn -c gunicorn.conf.py 'hms:create_app()'",
        ]
    else:
        plan["next_steps"] = [f"No built-in adapter for '{adapter}'. Configure deploy.adapter and command in qf.project.yaml."]
    return _ok(f"Deploy plan ({adapter})", as_json, plan=plan)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qf", description="QF (Qrokflow) developer CLI")
    parser.add_argument("--version", action="version", version=f"qf {VERSION}")
    parser.add_argument("--json", action="store_true", help="Emit JSON output where supported")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--json", action="store_true", help="Emit JSON output")

    p_new = sub.add_parser("new", help="Create a new QF project scaffold")
    p_new.add_argument("name", help="Project name/directory")
    p_new.add_argument("--template", default="starter", choices=["starter", "warehouse_erp"], help="Project template")
    p_new.add_argument("--dir", help="Parent directory (default: cwd)")
    p_new.add_argument("--force", action="store_true", help="Scaffold into non-empty directory")
    add_common(p_new)
    p_new.set_defaults(func=cmd_new)

    p_init = sub.add_parser("init", help="Initialize a QF project in the current or named directory")
    p_init.add_argument("name", nargs="?", help="Optional project name/directory")
    p_init.add_argument("--template", default="starter", choices=["starter", "warehouse_erp"])
    p_init.add_argument("--dir", help="Parent directory (default: cwd)")
    p_init.add_argument("--force", action="store_true")
    add_common(p_init)
    p_init.set_defaults(func=cmd_init)

    p_val = sub.add_parser("validate", help="Validate project YAML/DSL references")
    p_val.add_argument("path", nargs="?", help="Project path (default: auto-detect)")
    add_common(p_val)
    p_val.set_defaults(func=cmd_validate)

    p_dev = sub.add_parser("dev", help="Run development server")
    p_dev.add_argument("path", nargs="?", help="Project path")
    p_dev.add_argument("--host", default=None)
    p_dev.add_argument("--port", type=int, default=None)
    p_dev.add_argument("--no-debug", action="store_true")
    add_common(p_dev)
    p_dev.set_defaults(func=cmd_dev)

    p_test = sub.add_parser("test", help="Run project tests")
    p_test.add_argument("path", nargs="?", help="Project path")
    p_test.add_argument("-v", "--verbose", action="store_true")
    add_common(p_test)
    p_test.set_defaults(func=cmd_test)

    p_db = sub.add_parser("db", help="Database operations")
    p_db.add_argument("db_action", choices=["reset", "migrate", "status"])
    p_db.add_argument("path", nargs="?", help="Project path")
    add_common(p_db)
    p_db.set_defaults(func=cmd_db)

    p_build = sub.add_parser("build", help="Build/export project bundle")
    p_build.add_argument("path", nargs="?", help="Project path")
    p_build.add_argument("--output", "-o", help="Output directory")
    add_common(p_build)
    p_build.set_defaults(func=cmd_build)

    p_export = sub.add_parser("export", help="Export project bundle (alias for build)")
    p_export.add_argument("path", nargs="?", help="Project path")
    p_export.add_argument("--output", "-o", help="Output directory")
    add_common(p_export)
    p_export.set_defaults(func=cmd_export)

    p_pack = sub.add_parser("pack", help="Manage QF packs")
    p_pack.add_argument("pack_action", choices=["list", "install"])
    p_pack.add_argument("name", nargs="?", help="Pack name (for install)")
    p_pack.add_argument("path", nargs="?", help="Project path")
    add_common(p_pack)
    p_pack.set_defaults(func=cmd_pack)

    p_doctor = sub.add_parser("doctor", help="Check environment and project health")
    p_doctor.add_argument("path", nargs="?", help="Project path")
    add_common(p_doctor)
    p_doctor.set_defaults(func=cmd_doctor)

    p_lint = sub.add_parser("lint", help="Lint/validate project files")
    p_lint.add_argument("path", nargs="?", help="Project path")
    add_common(p_lint)
    p_lint.set_defaults(func=cmd_lint)

    p_fmt = sub.add_parser("fmt", help="Format project files (no-op placeholder)")
    p_fmt.add_argument("path", nargs="?", help="Project path")
    add_common(p_fmt)
    p_fmt.set_defaults(func=cmd_fmt)

    p_deploy = sub.add_parser("deploy", help="Show/run deployment adapter plan")
    p_deploy.add_argument("path", nargs="?", help="Project path")
    p_deploy.add_argument("--adapter", choices=["docker", "gunicorn", "custom"], default=None)
    add_common(p_deploy)
    p_deploy.set_defaults(func=cmd_deploy)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # normalize --json from top-level
    if getattr(args, "json", False) is False:
        # argparse gives the subparser's json; keep as is
        pass
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if getattr(args, "json", False):
            _echo({"ok": False, "error": str(exc)}, True)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
