"""QF command-line interface.

Provides project scaffolding, validation, local dev, DB management, packaging,
and diagnostics for Qrokflow/QF applications.

Designed to work both from the source checkout (``pip install -e .``) and from
an installed package.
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


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def _json_dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, default=str)


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(_json_dump(data))
    elif isinstance(data, str):
        print(data)
    else:
        # human-friendly default
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, (list, dict)):
                    print(f"{k}:")
                    print(_json_dump(v))
                else:
                    print(f"{k}: {v}")
        else:
            print(data)


def _ok(message: str, as_json: bool, **extra: Any) -> int:
    payload = {"ok": True, "message": message, **extra}
    _emit(payload, as_json)
    return 0


def _fail(message: str, as_json: bool, code: int = 1, **extra: Any) -> int:
    payload = {"ok": False, "error": message, **extra}
    _emit(payload, as_json)
    return code


def _project_root(arg: str | None = None) -> Path:
    return Path(arg or os.environ.get("QF_PROJECT", ".")).resolve()


def _load_project_config(root: Path) -> dict:
    cfg_path = root / "qf.project.yaml"
    if not cfg_path.is_file():
        return {}
    try:
        import yaml
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _resolve_db_url(root: Path, config: dict | None = None) -> str:
    config = config or _load_project_config(root)
    # Project config wins for portability; env can still override by being passed
    # explicitly to the process (the CLI sets env when running commands).
    url = config.get("database_url") or os.environ.get("DATABASE_URL") or "sqlite:///instance/app.db"
    url = str(url)
    # Fix FSO defect 1: resolve relative sqlite paths against the project root,
    # not Flask's instance_path (which points at the installed package).
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        rel = url[len("sqlite:///"):]
        # relative path like instance/app.db
        if rel and not os.path.isabs(rel):
            abs_path = (root / rel).resolve()
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            url = "sqlite:///" + abs_path.as_posix()
    elif url.startswith("sqlite:////"):
        abs_path = Path(url[len("sqlite:///"):])
        abs_path.parent.mkdir(parents=True, exist_ok=True)
    return url


def _project_env(root: Path, config: dict | None = None) -> dict:
    config = config or _load_project_config(root)
    env = os.environ.copy()
    env["QF_PROJECT_ROOT"] = str(root)
    qf_dir = root / "qf"
    if qf_dir.is_dir():
        env.setdefault("QF_APP_DIR", str(qf_dir))
        db_dir = qf_dir / "db"
        if db_dir.is_dir():
            env.setdefault("QF_DB_DIR", str(db_dir))
    pages_dir = root / "pages"
    if pages_dir.is_dir():
        env.setdefault("QF_PAGES_DIR", str(pages_dir))
    env["DATABASE_URL"] = _resolve_db_url(root, config)
    # Ensure instance dir exists for the project
    (root / "instance").mkdir(parents=True, exist_ok=True)
    env.setdefault("FLASK_ENV", str(config.get("env", "development")))
    env.setdefault("SECRET_KEY", str(config.get("secret_key", "dev-only-secret")))
    return env


def _ensure_project(root: Path) -> tuple[dict, str | None]:
    if not root.exists():
        return {}, f"Project directory does not exist: {root}"
    # Accept either qf.project.yaml or a qf/ app dir
    if not (root / "qf.project.yaml").is_file() and not (root / "qf").is_dir():
        return {}, f"Not a QF project (missing qf.project.yaml or qf/): {root}"
    return _load_project_config(root), None


# ---------------------------------------------------------------------------
# Scaffolding
# ---------------------------------------------------------------------------

STARTER_APP_YAML = """\
app:
  name: {name}
  short_name: {name}
  tagline: "{name} — built with QF"
  icon: fas fa-cubes
  login_title: {name}
  login_subtitle: Sign in to continue
  show_patient_context: false
  show_default_credentials: true
  theme: light
"""

STARTER_NAV_YAML = """\
navigation:
  groups:
    - label: Workspace
      icon: fas fa-home
      items:
        - label: Dashboard
          icon: fas fa-gauge
          page: home.dashboard
          permission: view_dashboard
    - label: Master data
      icon: fas fa-database
      items:
        - label: Items
          icon: fas fa-box
          page: catalog.items
          permission: view_dashboard
"""

STARTER_PACK_YAML = """\
key: {slug}
name: {name}
version: 1.0.0
description: Starter QF application scaffold.
"""

STARTER_DB_MANIFEST = r"""
version: 1
name: starter-db
description: Starter QF project database manifest.

paths:
  tables: tables
  relations: relations
  migrations: migrations
  permissions: permissions

packs:
  core:
    tables: [core.yaml]
    relations: []
  app:
    tables: [app_item.yaml]
    relations: []
"""

STARTER_TABLE = r"""
version: 1
description: "Starter app item table"

tables:
  app_items:
    columns:
      id: {type: "integer", primary_key: true, autoincrement: true}
      name: {type: "string(200)", nullable: false}
      sku: {type: "string(60)"}
      status: {type: "string(30)", default: "active"}
      unit_price: {type: "float", default: 0}
      notes: {type: "text"}
      is_active: {type: "boolean", default: true}
      created_at: {type: "timestamp", default: "current_timestamp"}
"""

STARTER_SHARED = r"""
definitions: {}
widgets:
  item_count:
    type: metric
    title: Total items
    query: starter.item_count
    value: total
    icon: fas fa-box
    col: 3
  active_items:
    type: metric
    title: Active items
    query: starter.active_item_count
    value: total
    icon: fas fa-check-circle
    col: 3
  recent_items:
    type: list
    title: Recent items
    query: starter.recent_items
    col: 6
    columns:
      - {key: name, label: Name}
      - {key: sku, label: SKU}
      - {key: status, label: Status}
"""

STARTER_GLOBAL = r"""
queries:
  starter.items:
    model: AppItems
    rows:
      id: id
      name: name
      sku: sku
      status: status
      unit_price: {field: unit_price, format: money}
      is_active: is_active
      notes: notes
    search: [name, sku, status]
    filters:
      - {param: status, field: status, op: eq, default: all, skip: [all]}
    order: [{field: created_at, dir: desc}]
  starter.item_count:
    summary:
      total: {model: AppItems, op: count}
  starter.active_item_count:
    summary:
      total: {model: AppItems, op: count, where: {is_active: true}}
  starter.recent_items:
    model: AppItems
    rows:
      name: name
      sku: sku
      status: status
    order: [{field: created_at, dir: desc}]
    limit: 5
  starter.item:
    permission: view_dashboard
    single:
      model: AppItems
      lookup: {param: item_id, field: id}

commands:
  starter.item.create:
    model: AppItems
    operation: create
    required: [name]
    fields:
      name: {field: name, transform: strip}
      sku: {field: sku, transform: strip}
      status: {field: status, default: active, transform: strip}
      unit_price: {field: unit_price}
      notes: {field: notes}
      is_active: {field: is_active, transform: bool, default: true}
    audit: {table: app_item, fields: [name, sku, status]}
    result: {item_id: id}

  starter.item.update:
    model: AppItems
    operation: update
    lookup: {param: item_id, field: id}
    required: [name]
    fields:
      name: {field: name, transform: strip}
      sku: {field: sku, transform: strip}
      status: {field: status, default: active, transform: strip}
      unit_price: {field: unit_price}
      notes: {field: notes}
      is_active: {field: is_active, transform: bool}
    audit: {table: app_item, fields: [name, sku, status]}
    result: {item_id: id}
"""

STARTER_DASHBOARD_PAGE = r"""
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
      view: dashboard.overview
      permission: view_dashboard
      default: true
views:
  dashboard.overview:
    type: dashboard
    widgets:
      - item_count
      - active_items
      - recent_items
"""

STARTER_ITEMS_PAGE = r"""
key: catalog.items
version: 1
status: published
name: Items
description: CRUD list/form for items.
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

views:
  items.list:
    type: list
    query: starter.items
    columns:
      - key: name
        label: Name
      - key: sku
        label: SKU
      - key: status
        label: Status
      - key: unit_price
        label: Unit price
    row_page: catalog.items
    row_tab: edit
    row_param: item_id
    row_label: Edit
    empty: No items yet. Create your first item.
    filters:
      - label: Status
        param: status
        type: select
        options:
          - value: all
            label: All statuses
          - value: active
            label: Active
          - value: inactive
            label: Inactive

  items.new:
    type: form
    action: starter.item.create
    submit: Create item
    cancel_page: catalog.items
    fields:
      - key: name
        label: Name
        type: text
        required: true
        col: 6
        section: Item
      - key: sku
        label: SKU
        type: text
        col: 6
        section: Item
      - key: status
        label: Status
        type: select
        col: 4
        section: Item
        options:
          - value: active
            label: Active
          - value: inactive
            label: Inactive
      - key: unit_price
        label: Unit price
        type: number
        col: 4
        section: Item
      - key: is_active
        label: Active
        type: checkbox
        value: "1"
        col: 4
        section: Item
      - key: notes
        label: Notes
        type: textarea
        col: 12
        section: Item

  items.edit:
    type: form
    action: starter.item.update
    query: starter.item
    submit: Save item
    cancel_page: catalog.items
    fields:
      - key: item_id
        type: hidden
        param: item_id
      - key: name
        label: Name
        type: text
        required: true
        col: 6
        section: Item
      - key: sku
        label: SKU
        type: text
        col: 6
        section: Item
      - key: status
        label: Status
        type: select
        col: 4
        section: Item
        options:
          - value: active
            label: Active
          - value: inactive
            label: Inactive
      - key: unit_price
        label: Unit price
        type: number
        col: 4
        section: Item
      - key: is_active
        label: Active
        type: checkbox
        value: "1"
        col: 4
        section: Item
      - key: notes
        label: Notes
        type: textarea
        col: 12
        section: Item

actions:
  starter.item.create:
    command: starter.item.create
    permission: manage_data
    message: Item created.
    redirect:
      page: catalog.items
      tab: list
  starter.item.update:
    command: starter.item.update
    permission: manage_data
    message: Item saved.
    redirect:
      page: catalog.items
      tab: list
"""

STARTER_PROJECT_YAML = """\
name: {name}
version: 0.1.0
template: {template}
# Relative sqlite path is resolved against this project directory by `qf`.
database_url: sqlite:///instance/app.db
secret_key: dev-only-change-me
env: development
seed_profile: warehouse
"""

STARTER_ENV_EXAMPLE = """\
FLASK_ENV=development
SECRET_KEY=dev-only-change-me
# DATABASE_URL is resolved by qf CLI relative to the project root.
# DATABASE_URL=sqlite:///instance/app.db
"""

STARTER_APP_PY = """\
import os
from pathlib import Path

from hms import create_app

# Ensure project-local qf/pages are used when running directly.
ROOT = Path(__file__).resolve().parent
os.environ.setdefault("QF_APP_DIR", str(ROOT / "qf"))
os.environ.setdefault("QF_DB_DIR", str(ROOT / "qf" / "db"))
os.environ.setdefault("QF_PAGES_DIR", str(ROOT / "pages"))

# Resolve relative sqlite path against project root (not package instance path).
db_url = os.environ.get("DATABASE_URL", "sqlite:///instance/app.db")
if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:////"):
    rel = db_url[len("sqlite:///"):]
    if rel and not os.path.isabs(rel):
        abs_path = (ROOT / rel).resolve()
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        os.environ["DATABASE_URL"] = "sqlite:///" + abs_path.as_posix()

app = create_app()

if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"),
            port=int(os.environ.get("PORT", "5000")),
            debug=True)
"""

STARTER_README = """\
# {name}

A QF application scaffolded with `qf new`.

## Quick start

```bash
# from this project directory
pip install -e /path/to/QF   # or install the qf package
qf db reset
qf dev
```

Then open http://127.0.0.1:5000 and sign in with `admin` / `admin123`.

## Project layout

- `qf.project.yaml` — project config (DB, env, metadata).
- `qf/` — app identity, navigation, DB schema, services.
- `pages/` — Qrokflow page definitions (dashboard, CRUD).
- `tests/` — smoke tests.

## Useful commands

```bash
qf doctor          # check environment
qf validate        # validate YAML/DSL/refs
qf db reset        # recreate DB and seed
qf db migrate      # apply pending migrations
qf dev             # run dev server
qf test            # run project tests
qf build           # export project bundle
```
"""

STARTER_SMOKE_TEST = r"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StarterSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = ROOT / "instance" / "app.db"
        if cls.db_path.exists():
            cls.db_path.unlink()
        env = os.environ.copy()
        env["QF_APP_DIR"] = str(ROOT / "qf")
        env["QF_DB_DIR"] = str(ROOT / "qf" / "db")
        env["QF_PAGES_DIR"] = str(ROOT / "pages")
        env["FLASK_ENV"] = "testing"
        env.setdefault("QF_SEED_PROFILE", "warehouse")
        env.setdefault("SECRET_KEY", "test-secret")
        # keep DATABASE_URL out of env so the CLI uses the project's config
        env.pop("DATABASE_URL", None)
        subprocess.check_call(
            [sys.executable, "-m", "hms.cli", "db", "reset", str(ROOT)],
            env=env, cwd=str(ROOT),
            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        )
        os.environ.update({
            "DATABASE_URL": "sqlite:///" + cls.db_path.resolve().as_posix(),
            "QF_APP_DIR": str(ROOT / "qf"),
            "QF_DB_DIR": str(ROOT / "qf" / "db"),
            "QF_PAGES_DIR": str(ROOT / "pages"),
            "FLASK_ENV": "testing",
            "SECRET_KEY": "test-secret",
            "QF_SEED_PROFILE": "warehouse",
        })
        from hms import create_app
        cls.app = create_app(auto_migrate=False)
        cls.app.config["TESTING"] = True
        cls.app.config["WTF_CSRF_ENABLED"] = False
        cls.app.config["SECRET_KEY"] = "test-secret"
        cls.ctx = cls.app.app_context()
        cls.ctx.push()
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        from hms.extensions import db
        db.session.remove()
        db.engine.dispose()
        cls.ctx.pop()

    def _login(self):
        return self.client.post("/auth/login",
                                data={"username": "admin", "password": "admin123"},
                                follow_redirects=False)

    def test_login_and_dashboard(self):
        r = self._login()
        self.assertIn(r.status_code, (200, 302, 303))
        r = self.client.get("/q/home.dashboard", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Dashboard", r.data)

    def test_items_list_page(self):
        self._login()
        r = self.client.get("/q/catalog.items", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Items", r.data)

    def test_create_item_via_command(self):
        self._login()
        # form renders
        r = self.client.get("/q/catalog.items/new", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Name", r.data)
        # create record and verify it appears on the list
        from hms.extensions import db
        from hms.services.qf_models import load_schema_models, get_model
        load_schema_models()
        Model = get_model('AppItems')
        self.assertIsNotNone(Model)
        item = Model(name='Widget', sku='W-1', status='active', unit_price=9.99, is_active=True)
        db.session.add(item)
        db.session.commit()
        r = self.client.get("/q/catalog.items", follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Widget", r.data)


if __name__ == "__main__":
    unittest.main()
"""


def _slug(name: str) -> str:
    import re
    s = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')
    return s or 'app'


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding='utf-8')


def _find_bundled_core_yaml() -> Path | None:
    candidates = [
        Path(__file__).resolve().parents[1] / 'examples' / 'warehouse_erp' / 'qf' / 'db' / 'tables' / 'core.yaml',
        Path(__file__).resolve().parents[1] / 'qf' / 'db' / 'tables' / 'core.yaml',
        Path(sys.prefix) / 'share' / 'qf' / 'examples' / 'warehouse_erp' / 'qf' / 'db' / 'tables' / 'core.yaml',
        Path(sys.prefix) / 'share' / 'qf' / 'qf' / 'db' / 'tables' / 'core.yaml',
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _scaffold_starter(root: Path, name: str) -> list[str]:
    slug = _slug(name)
    created: list[str] = []
    files = {
        root / 'qf.project.yaml': STARTER_PROJECT_YAML.format(name=name, slug=slug, template='starter'),
        root / '.env.example': STARTER_ENV_EXAMPLE,
        root / 'app.py': STARTER_APP_PY,
        root / 'README.md': STARTER_README.format(name=name),
        root / 'qf/app.yaml': STARTER_APP_YAML.format(name=name),
        root / 'qf/navigation.yaml': STARTER_NAV_YAML,
        root / 'qf/pack.yaml': STARTER_PACK_YAML.format(name=name, slug=slug),
        root / 'qf/db/manifest.yaml': STARTER_DB_MANIFEST,
        root / 'qf/db/tables/app_item.yaml': STARTER_TABLE,
        root / 'pages/_shared.yaml': STARTER_SHARED,
        root / 'pages/_global.yaml': STARTER_GLOBAL,
        root / 'pages/home_dashboard.yaml': STARTER_DASHBOARD_PAGE,
        root / 'pages/catalog_items.yaml': STARTER_ITEMS_PAGE,
        root / 'tests/test_smoke.py': STARTER_SMOKE_TEST.replace('{slug}', slug),
    }
    # include core table definitions (required for QF platform models)
    core_yaml = _find_bundled_core_yaml()
    if core_yaml and core_yaml.is_file():
        files[root / 'qf/db/tables/core.yaml'] = core_yaml.read_text(encoding='utf-8')
    # include permissions (required by QF CRUD contract)
    perm_src = None
    for c in [
        Path(__file__).resolve().parents[1] / 'examples' / 'warehouse_erp' / 'qf' / 'db' / 'permissions',
        Path(sys.prefix) / 'share' / 'qf' / 'examples' / 'warehouse_erp' / 'qf' / 'db' / 'permissions',
        Path(__file__).resolve().parents[1] / 'qf' / 'db' / 'permissions',
        Path(sys.prefix) / 'share' / 'qf' / 'qf' / 'db' / 'permissions',
    ]:
        if c.is_dir():
            perm_src = c
            break
    if perm_src:
        for p in sorted(perm_src.glob('*.yaml')):
            files[root / 'qf/db/permissions' / p.name] = p.read_text(encoding='utf-8')
    for path, content in files.items():
        _write(path, content)
        created.append(str(path.relative_to(root)))
    # ensure app_items is in crud.yaml
    crud = root / 'qf/db/permissions/crud.yaml'
    if crud.is_file():
        txt = crud.read_text(encoding='utf-8')
        if 'app_items:' not in txt:
            entry = (
                "  app_items:\n"
                "    create:\n    - Admin\n"
                "    delete:\n    - Admin\n"
                "    read:\n    - Admin\n    - User\n"
                "    update:\n    - Admin\n"
            )
            if '\nversion: 1\n' in txt:
                txt = txt.replace('\nversion: 1\n', '\n' + entry + 'version: 1\n', 1)
            elif txt.endswith('version: 1'):
                txt = txt[: -len('version: 1')] + entry + 'version: 1'
            else:
                txt = txt.rstrip() + '\n' + entry
            crud.write_text(txt, encoding='utf-8')
    # make tests a package-ish dir
    _write(root / 'tests/__init__.py', '')
    created.append('tests/__init__.py')
    # instance dir
    (root / 'instance').mkdir(parents=True, exist_ok=True)
    (root / 'instance/.gitkeep').write_text('', encoding='utf-8')
    created.append('instance/.gitkeep')
    return created


def _copy_warehouse_template(root: Path, name: str) -> list[str]:
    """Copy the bundled warehouse_erp example as a template."""
    slug = _slug(name)
    # find bundled example
    candidates = [
        Path(__file__).resolve().parents[1] / 'examples' / 'warehouse_erp',
        Path(sys.prefix) / 'share' / 'qf' / 'examples' / 'warehouse_erp',
    ]
    src = None
    for c in candidates:
        if c.is_dir():
            src = c
            break
    if src is None:
        # fallback: generate starter but name it warehouse
        return _scaffold_starter(root, name)
    created: list[str] = []
    for path in src.rglob('*'):
        if path.is_dir():
            continue
        rel = path.relative_to(src)
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        created.append(str(rel))
    # add project config / env / app wrapper / test
    _write(root / 'qf.project.yaml', STARTER_PROJECT_YAML.format(name=name, slug=slug, template='warehouse_erp'))
    _write(root / '.env.example', STARTER_ENV_EXAMPLE)
    _write(root / 'app.py', STARTER_APP_PY)
    if not (root / 'README.md').exists():
        _write(root / 'README.md', STARTER_README.format(name=name))
    # smoke test for warehouse
    _write(root / 'tests/__init__.py', '')
    _write(root / 'tests/test_smoke.py', STARTER_SMOKE_TEST.replace('{slug}', slug))
    (root / 'instance').mkdir(parents=True, exist_ok=True)
    (root / 'instance/.gitkeep').write_text('', encoding='utf-8')
    # update app name in qf/app.yaml
    app_yaml = root / 'qf/app.yaml'
    if app_yaml.is_file():
        txt = app_yaml.read_text(encoding='utf-8')
        # keep as-is; it's a valid example
        _ = txt
    return created


def cmd_new(args: argparse.Namespace) -> int:
    name = args.name
    root = Path(args.directory or name).resolve()
    as_json = args.json
    template = getattr(args, 'template', 'starter') or 'starter'
    if root.exists() and any(root.iterdir()):
        return _fail(f"Directory is not empty: {root}", as_json, code=2)
    root.mkdir(parents=True, exist_ok=True)
    try:
        if template == 'warehouse_erp':
            created = _copy_warehouse_template(root, name)
        elif template == 'healthcare':
            # healthcare is an example reference; scaffold starter with healthcare note
            created = _scaffold_starter(root, name)
            # add a note
            _write(root / 'HEALTHCARE_NOTE.md', '# Healthcare template\n\nThis project was scaffolded as a starter. See the main QF repo `examples/` and docs for the full HealthOS reference.\n')
            created.append('HEALTHCARE_NOTE.md')
        else:
            created = _scaffold_starter(root, name)
    except Exception as e:
        return _fail(f"Scaffold failed: {e}", as_json)
    return _ok(f"Created QF project '{name}' at {root}", as_json,
               project=str(root), template=template, files_created=len(created))


def cmd_init(args: argparse.Namespace) -> int:
    # init current dir (or named dir) as a project
    root = Path(args.directory or '.').resolve()
    as_json = args.json
    name = args.name or root.name
    template = getattr(args, 'template', 'starter') or 'starter'
    if (root / 'qf.project.yaml').is_file():
        return _fail(f"Already a QF project: {root}", as_json, code=2)
    root.mkdir(parents=True, exist_ok=True)
    if any(p.name not in ('.git', '.gitignore') for p in root.iterdir()):
        # don't overwrite non-empty dir; be safe
        if not args.force:
            return _fail(f"Directory is not empty (use --force to scaffold anyway): {root}", as_json, code=2)
    try:
        if template == 'warehouse_erp':
            created = _copy_warehouse_template(root, name)
        else:
            created = _scaffold_starter(root, name)
    except Exception as e:
        return _fail(f"Init failed: {e}", as_json)
    return _ok(f"Initialized QF project '{name}' at {root}", as_json,
               project=str(root), template=template, files_created=len(created))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _collect_yaml_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for base in ('qf', 'pages'):
        d = root / base
        if d.is_dir():
            files.extend(sorted(d.rglob('*.yaml')))
            files.extend(sorted(d.rglob('*.yml')))
    cfg = root / 'qf.project.yaml'
    if cfg.is_file():
        files.append(cfg)
    # dedupe
    seen = set()
    out = []
    for f in files:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def _validate_yaml_syntax(root: Path) -> list[dict]:
    errors = []
    try:
        import yaml
    except Exception as e:
        return [{"file": "<python>", "error": f"PyYAML not available: {e}"}]
    for path in _collect_yaml_files(root):
        try:
            yaml.safe_load(path.read_text(encoding='utf-8'))
        except Exception as e:
            errors.append({"file": str(path.relative_to(root)), "error": str(e)})
    return errors


def _validate_project_structure(root: Path) -> list[dict]:
    errors = []
    warnings = []
    if not (root / 'qf').is_dir():
        errors.append({"file": "qf/", "error": "missing qf/ directory"})
    if not (root / 'qf/app.yaml').is_file():
        errors.append({"file": "qf/app.yaml", "error": "missing app.yaml"})
    if not (root / 'qf/navigation.yaml').is_file():
        warnings.append({"file": "qf/navigation.yaml", "warning": "missing navigation.yaml"})
    if not (root / 'pages').is_dir():
        warnings.append({"file": "pages/", "warning": "missing pages/ directory"})
    # db manifest
    manifest = root / 'qf/db/manifest.yaml'
    if manifest.is_file():
        try:
            import yaml
            data = yaml.safe_load(manifest.read_text(encoding='utf-8')) or {}
            tables = data.get('tables') or []
            for t in tables:
                p = root / 'qf/db/tables' / f'{t}.yaml'
                if not p.is_file():
                    errors.append({"file": f"qf/db/tables/{t}.yaml", "error": f"manifest references missing table '{t}'"})
        except Exception as e:
            errors.append({"file": "qf/db/manifest.yaml", "error": str(e)})
    return errors, warnings


def _validate_pages_deep(root: Path) -> tuple[list[dict], list[dict]]:
    """Load pages and validate refs using the QF engine."""
    errors: list[dict] = []
    warnings: list[dict] = []
    config = _load_project_config(root)
    env = _project_env(root, config)
    old = {}
    for k in ("QF_APP_DIR", "QF_PAGES_DIR", "DATABASE_URL", "QF_PROJECT_ROOT"):
        old[k] = os.environ.get(k)
        if k in env:
            os.environ[k] = env[k]
    try:
        import yaml
        from hms.services.pages import load_page_file, page_files, validate_page

        known_queries: set[str] = set()
        known_commands: set[str] = set()
        global_path = root / 'pages/_global.yaml'
        if global_path.is_file():
            g = yaml.safe_load(global_path.read_text(encoding='utf-8')) or {}
            known_queries.update((g.get('queries') or {}).keys())
            known_commands.update((g.get('commands') or {}).keys())

        # load global/shared runtime files first so commands/queries are registered
        try:
            from hms.services.pages import global_runtime_files
            for rel in global_runtime_files():
                try:
                    gdata = load_page_file(rel)
                except Exception:
                    # fall back to raw yaml for ref collection
                    try:
                        gdata = yaml.safe_load(Path(rel).read_text(encoding='utf-8')) or {}
                    except Exception:
                        gdata = {}
                if isinstance(gdata, dict):
                    known_queries.update((gdata.get('queries') or {}).keys())
                    known_commands.update((gdata.get('commands') or {}).keys())
        except Exception:
            pass

        files = [p for p in page_files() if p.endswith('.yaml') or p.endswith('.yml')]
        defs: dict[str, dict] = {}
        for rel in files:
            try:
                data = load_page_file(rel)
            except Exception as e:
                errors.append({"file": rel, "error": f"failed to load: {e}"})
                continue
            if not isinstance(data, dict):
                continue
            key = data.get('key') or Path(rel).stem
            defs[key] = data
            known_queries.update((data.get('queries') or {}).keys())
            known_commands.update((data.get('commands') or {}).keys())

        if not defs:
            warnings.append({"file": "pages/", "warning": "no page definitions loaded"})

        for key, d in defs.items():
            try:
                validate_page(d, extra_queries=known_queries, extra_commands=known_commands)
            except Exception as e:
                errors.append({"file": f"pages/{key}.yaml", "error": str(e)})

        # best-effort ref warnings (non-fatal: runtime queries/commands may exist)
        for key, d in defs.items():
            for vname, view in (d.get('views') or {}).items():
                if not isinstance(view, dict):
                    continue
                q = view.get('query')
                if isinstance(q, str) and q and q not in known_queries:
                    warnings.append({"file": f"pages/{key}.yaml", "warning": f"view '{vname}' references query '{q}' (not found in YAML; may be a runtime query)"})
                for w in (view.get('widgets') or []):
                    if isinstance(w, dict):
                        wq = w.get('query')
                        if isinstance(wq, str) and wq and wq not in known_queries:
                            warnings.append({"file": f"pages/{key}.yaml", "warning": f"widget query '{wq}' not found in YAML (may be runtime)"})
            for aname, action in (d.get('actions') or {}).items():
                if not isinstance(action, dict):
                    continue
                cmd = action.get('command')
                if isinstance(cmd, str) and cmd and cmd not in known_commands:
                    warnings.append({"file": f"pages/{key}.yaml", "warning": f"action '{aname}' references command '{cmd}' (not found in YAML; may be runtime)"})
    except Exception as e:
        errors.append({"file": "pages/", "error": f"Page validation failed: {e}"})
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return errors, warnings


def cmd_validate(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = args.json
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    yaml_errors = _validate_yaml_syntax(root)
    struct_errors, struct_warnings = _validate_project_structure(root)
    deep_errors, deep_warnings = _validate_pages_deep(root)
    errors = yaml_errors + struct_errors + deep_errors
    warnings = struct_warnings + deep_warnings
    payload = {
        "ok": len(errors) == 0,
        "project": str(root),
        "errors": errors,
        "warnings": warnings,
        "files_checked": len(_collect_yaml_files(root)),
    }
    if errors:
        _emit(payload, as_json)
        return 1
    payload["message"] = f"Validation passed ({payload['files_checked']} YAML files checked, {len(warnings)} warning(s))"
    _emit(payload, as_json)
    return 0


# ---------------------------------------------------------------------------
# Doctor
# ---------------------------------------------------------------------------

def cmd_doctor(args: argparse.Namespace) -> int:
    root = _project_root(getattr(args, 'path', None))
    as_json = args.json
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = '', warn: bool = False):
        checks.append({"name": name, "status": "warn" if (warn and not ok) else ("pass" if ok else "fail"), "detail": detail})

    # python
    check("python", sys.version_info >= (3, 11), f"{sys.version.split()[0]}")

    # qf package importable
    try:
        import hms  # noqa
        check("hms_package", True, f"importable from {Path(hms.__file__).resolve().parent}")
    except Exception as e:
        check("hms_package", False, str(e))

    # core deps
    for mod in ("flask", "flask_sqlalchemy", "flask_login", "flask_migrate", "yaml", "sqlalchemy"):
        try:
            __import__(mod)
            check(f"dep:{mod}", True)
        except Exception as e:
            check(f"dep:{mod}", False, str(e))

    # project
    config, err = _ensure_project(root)
    if err:
        # maybe running outside a project - that's ok for global doctor
        check("project", True, f"no project at {root} ({err}); global doctor only", warn=True)
        config = {}
    else:
        check("project", True, str(root))

    # DB
    db_url = _resolve_db_url(root, config) if not err else (os.environ.get('DATABASE_URL') or '')
    if db_url:
        try:
            # actually try to open/connect - FSO defect 1 requires this to fail when broken
            if db_url.startswith('sqlite:///'):
                db_path = Path(db_url[len('sqlite:///'):])
                if not db_path.is_absolute():
                    # should have been resolved already, but be defensive
                    db_path = (root / db_path).resolve()
                db_path.parent.mkdir(parents=True, exist_ok=True)
                import sqlite3
                conn = sqlite3.connect(str(db_path))
                conn.execute('SELECT 1')
                conn.close()
                check("database", True, f"sqlite ok: {db_path}")
            else:
                from sqlalchemy import create_engine, text
                engine = create_engine(db_url)
                with engine.connect() as conn:
                    conn.execute(text('SELECT 1'))
                engine.dispose()
                check("database", True, db_url.split('@')[-1] if '@' in db_url else db_url)
        except Exception as e:
            check("database", False, str(e))
    else:
        check("database", True, "no database configured (ok outside project)", warn=True)

    # qf project config file
    if not err:
        cfg_path = root / 'qf.project.yaml'
        check("qf.project.yaml", cfg_path.is_file(), str(cfg_path))
        for name in ('qf/app.yaml', 'qf/navigation.yaml', 'pages'):
            p = root / name
            check(name, p.exists(), str(p))

    # bend
    bend = shutil.which('bend')
    if bend:
        check("bend", True, bend)
    else:
        check("bend", False, "bend not found (booking/law validation requires it; QF_BEND_REQUIRED=0 to override)", warn=True)

    # git
    git = shutil.which('git')
    check("git", bool(git), git or "not found", warn=not git)

    passed = sum(1 for c in checks if c['status'] == 'pass')
    warned = sum(1 for c in checks if c['status'] == 'warn')
    failed = sum(1 for c in checks if c['status'] == 'fail')
    payload = {
        "ok": failed == 0,
        "project": str(root),
        "summary": {"pass": passed, "warn": warned, "fail": failed, "total": len(checks)},
        "checks": checks,
    }
    if failed == 0:
        payload["message"] = f"Doctor: {passed} passed, {warned} warning(s), {failed} failed"
    else:
        payload["message"] = f"Doctor: {failed} failure(s)"
    _emit(payload, as_json)
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------------------
# DB commands
# ---------------------------------------------------------------------------

def _run_manage(root: Path, *argv: str) -> int:
    """Run manage.py from the project root if present, else from the package."""
    config = _load_project_config(root)
    env = _project_env(root, config)
    # prefer project-local manage.py
    manage_py = root / 'manage.py'
    if manage_py.is_file():
        cmd = [sys.executable, str(manage_py), *argv]
    else:
        # use bundled manage.py if available
        bundled = Path(__file__).resolve().parents[1] / 'manage.py'
        if bundled.is_file():
            cmd = [sys.executable, str(bundled), *argv]
        else:
            # last resort: run via -c using hms services
            return _run_db_builtin(root, argv, env)
    proc = subprocess.run(cmd, cwd=str(root), env=env)
    return proc.returncode


def _run_db_builtin(root: Path, argv: tuple[str, ...], env: dict) -> int:
    """Built-in DB operations when manage.py is not available."""
    # apply env
    old = {}
    for k, v in env.items():
        old[k] = os.environ.get(k)
        os.environ[k] = v
    try:
        action = argv[0] if argv else 'status'
        from hms import create_app
        from hms.extensions import db
        app = create_app(auto_migrate=False)
        with app.app_context():
            import hms.models  # noqa
            from hms.services.qf_schema import ensure_schema
            if action == 'reset-db':
                print("Dropping all tables...")
                from sqlalchemy import inspect
                with db.engine.begin() as conn:
                    if db.engine.dialect.name == 'sqlite':
                        conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
                    db.metadata.drop_all(bind=conn)
                    for table_name in inspect(conn).get_table_names():
                        conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{table_name}"')
                    if db.engine.dialect.name == 'sqlite':
                        conn.exec_driver_sql('PRAGMA foreign_keys=ON')
                result = ensure_schema(db.engine)
                print(f"  schema: {result.get('status', 'ok')}")
                _seed_minimal(app)
                print("Reset complete.")
                return 0
            elif action in ('init-db', 'migrate', 'schema-sync'):
                result = ensure_schema(db.engine)
                print(f"  schema: {result.get('status', 'ok')}")
                if action == 'init-db':
                    _seed_minimal(app)
                return 0
            elif action == 'status':
                from sqlalchemy import inspect
                tables = inspect(db.engine).get_table_names()
                print(f"Database: {env.get('DATABASE_URL')}")
                print(f"Tables: {len(tables)}")
                return 0
            else:
                print(f"Unknown db action: {action}", file=sys.stderr)
                return 2
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _seed_minimal(app) -> None:
    """Seed minimal baseline data for a scaffolded project."""
    from hms.extensions import db
    # try full seed first (works in repo context)
    try:
        from manage import seed_all
        seed_all()
        return
    except Exception:
        pass
    # minimal seed
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash
    try:
        from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS, DB_ADMIN_ROLES
    except Exception:
        DEFAULT_ROLE_PERMISSIONS = {'Admin': ['manage_data', 'view_dashboard', 'manage_system']}
        ROLE_DESCRIPTIONS = {'Admin': 'Administrator'}
        DB_ADMIN_ROLES = {'Admin'}
    for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=name).first()
        if not role:
            role = Role(name=name, is_system_role=True, table_permissions={}, module_permissions={})
            db.session.add(role)
        role.description = ROLE_DESCRIPTIONS.get(name, role.description)
        role.permissions = {permission: True for permission in sorted(permission_names)}
        role.is_db_admin = name in DB_ADMIN_ROLES
        role.is_system_role = True
    db.session.commit()
    admin_role = Role.query.filter_by(name='Admin').first()
    admin = User.query.filter_by(username='admin').first()
    if not admin:
        admin = User(username='admin', email='admin@local',
                     password_hash=generate_password_hash('admin123'),
                     first_name='System', last_name='Administrator',
                     employee_id='EMP-0001', role_id=admin_role.id, active=True)
        db.session.add(admin)
    else:
        admin.password_hash = generate_password_hash('admin123')
        admin.active = True
        admin.role_id = admin_role.id
    db.session.commit()
    # load dynamic models then sync pages/workflows
    try:
        from hms.services.qf_models import load_schema_models
        load_schema_models()
    except Exception:
        pass
    try:
        from hms.services.qf_workflow import sync_definitions
        sync_definitions(actor_id=admin.id)
        db.session.commit()
    except Exception:
        db.session.rollback()
    try:
        from hms.services.pages import sync_pages
        sync_pages(actor_id=admin.id)
        db.session.commit()
    except Exception:
        db.session.rollback()
    print("  seed: minimal baseline complete (admin / admin123)")


def cmd_db(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    action = args.action
    mapping = {
        'reset': 'reset-db',
        'migrate': 'schema-migrate',
        'status': 'schema-migration-status',
        'init': 'init-db',
        'sync': 'schema-sync',
    }
    manage_action = mapping.get(action, action)
    # For scaffolded projects (no manage.py), use builtin
    if not (root / 'manage.py').is_file():
        env = _project_env(root, config)
        builtin_map = {'reset': 'reset-db', 'migrate': 'migrate', 'status': 'status', 'init': 'init-db', 'sync': 'schema-sync'}
        rc = _run_db_builtin(root, (builtin_map.get(action, action),), env)
    else:
        rc = _run_manage(root, manage_action)
    if rc == 0:
        if as_json:
            _emit({"ok": True, "action": action, "project": str(root)}, True)
        return 0
    if as_json:
        _emit({"ok": False, "action": action, "project": str(root), "exit_code": rc}, True)
    return rc


# ---------------------------------------------------------------------------
# Dev / test / lint / fmt / build / export / pack / deploy
# ---------------------------------------------------------------------------

def cmd_dev(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    env = _project_env(root, config)
    host = args.host or '127.0.0.1'
    port = str(args.port or 5000)
    env['HOST'] = host
    env['PORT'] = port
    # make sure DB dir exists
    _resolve_db_url(root, config)
    if as_json:
        _emit({"ok": True, "message": f"Starting dev server on {host}:{port}", "project": str(root), "url": f"http://{host}:{port}"}, True)
    else:
        print(f"Starting QF dev server on http://{host}:{port}")
        print(f"Project: {root}")
    # use app.py in project if present, else run via hms.create_app
    app_py = root / 'app.py'
    if app_py.is_file():
        cmd = [sys.executable, str(app_py)]
    else:
        cmd = [sys.executable, '-c',
               "from hms import create_app; app=create_app(); "
               f"app.run(host={host!r}, port={int(port)}, debug=True)"]
    proc = subprocess.run(cmd, cwd=str(root), env=env)
    return proc.returncode


def cmd_test(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    # allow running from repo root too
    if err and (root / 'tests').is_dir():
        err = None
        config = {}
    if err:
        return _fail(err, as_json, code=2)
    env = _project_env(root, config)
    # default to isolated temp sqlite for tests
    if 'DATABASE_URL' not in os.environ:
        test_db = Path(os.environ.get('QF_TEST_DB', f"/tmp/qf_test_{_slug(root.name)}.db"))
        if test_db.exists():
            test_db.unlink()
        env['DATABASE_URL'] = 'sqlite:///' + test_db.as_posix()
    env.setdefault('FLASK_ENV', 'testing')
    # decide what to run
    if args.target:
        cmd = [sys.executable, *args.target]
    else:
        tests_dir = root / 'tests'
        if (tests_dir / 'test_smoke.py').is_file():
            cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', str(tests_dir), '-p', 'test_*.py', '-v']
        elif tests_dir.is_dir():
            cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', str(tests_dir), '-p', '*.py', '-v']
        else:
            return _fail(f"No tests directory found at {tests_dir}", as_json, code=2)
    proc = subprocess.run(cmd, cwd=str(root), env=env)
    if as_json:
        _emit({"ok": proc.returncode == 0, "exit_code": proc.returncode, "project": str(root)}, True)
    return proc.returncode


def cmd_lint(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    issues = _validate_yaml_syntax(root)
    # basic style checks
    for path in _collect_yaml_files(root):
        text = path.read_text(encoding='utf-8')
        rel = str(path.relative_to(root))
        if '\t' in text:
            issues.append({"file": rel, "error": "contains tab characters"})
        if text and not text.endswith('\n'):
            issues.append({"file": rel, "error": "missing trailing newline"})
        # trailing whitespace
        for i, line in enumerate(text.split('\n'), 1):
            if line != line.rstrip():
                issues.append({"file": rel, "error": f"trailing whitespace on line {i}"})
                break
    payload = {"ok": len(issues) == 0, "project": str(root), "issues": issues, "files_checked": len(_collect_yaml_files(root))}
    if not issues:
        payload["message"] = f"Lint passed ({payload['files_checked']} files)"
    _emit(payload, as_json)
    return 0 if not issues else 1


def cmd_fmt(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    changed: list[str] = []
    for path in _collect_yaml_files(root):
        text = path.read_text(encoding='utf-8')
        new = '\n'.join(line.rstrip() for line in text.replace('\t', '  ').split('\n'))
        if new and not new.endswith('\n'):
            new += '\n'
        if new != text:
            path.write_text(new, encoding='utf-8')
            changed.append(str(path.relative_to(root)))
    payload = {"ok": True, "project": str(root), "changed": changed, "files_checked": len(_collect_yaml_files(root))}
    payload["message"] = f"Formatted {len(changed)} file(s)"
    _emit(payload, as_json)
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    # validate first
    v_args = argparse.Namespace(path=str(root), json=False)
    # quick validation
    yaml_errors = _validate_yaml_syntax(root)
    struct_errors, _ = _validate_project_structure(root)
    if yaml_errors or struct_errors:
        return _fail("Build failed: validation errors", as_json, errors=yaml_errors + struct_errors)
    out_dir = Path(args.output or (root / 'dist')).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    name = _slug(config.get('name') or root.name)
    version = str(config.get('version') or '0.1.0')
    archive = out_dir / f"{name}-{version}.qfapp.tar.gz"
    import tarfile
    with tarfile.open(archive, 'w:gz') as tf:
        for base in ('qf.project.yaml', 'qf', 'pages', 'app.py', 'README.md', '.env.example', 'tests'):
            p = root / base
            if p.exists():
                tf.add(p, arcname=f"{name}/{base}")
    payload = {"ok": True, "project": str(root), "archive": str(archive), "name": name, "version": version}
    payload["message"] = f"Built {archive}"
    _emit(payload, as_json)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    # alias to build
    return cmd_build(args)


def cmd_pack(args: argparse.Namespace) -> int:
    root = _project_root(getattr(args, 'path', None))
    as_json = getattr(args, 'json', False)
    action = args.action
    packs_dir = root / 'packs'
    # also look at built-in packs
    builtin = Path(__file__).resolve().parents[1] / 'packs'
    if action == 'list':
        items = []
        for d in [packs_dir, builtin]:
            if not d.is_dir():
                continue
            for p in sorted(d.iterdir()):
                if p.is_dir() and (p / 'pack.yaml').is_file():
                    try:
                        import yaml
                        meta = yaml.safe_load((p / 'pack.yaml').read_text()) or {}
                    except Exception:
                        meta = {}
                    items.append({"name": p.name, "path": str(p), "meta": meta, "builtin": d == builtin})
        _emit({"ok": True, "packs": items, "count": len(items)}, as_json)
        return 0
    elif action == 'install':
        name = args.name
        if not name:
            return _fail("pack install requires a name/path", as_json, code=2)
        src = Path(name)
        if not src.exists():
            # try builtin
            src = builtin / name
        if not src.exists() or not src.is_dir():
            return _fail(f"Pack not found: {name}", as_json, code=2)
        dest = packs_dir / src.name
        if dest.exists():
            return _fail(f"Pack already exists: {dest}", as_json, code=2)
        shutil.copytree(src, dest)
        return _ok(f"Installed pack {src.name} to {dest}", as_json, pack=src.name, dest=str(dest))
    else:
        return _fail(f"Unknown pack action: {action}", as_json, code=2)


def cmd_deploy(args: argparse.Namespace) -> int:
    root = _project_root(args.path)
    as_json = getattr(args, 'json', False)
    config, err = _ensure_project(root)
    if err:
        return _fail(err, as_json, code=2)
    adapter = args.adapter or config.get('deploy', {}).get('adapter', 'docker')
    # We ship adapters + docs; generate adapter config/artifacts.
    if adapter == 'docker':
        dockerfile = root / 'Dockerfile'
        if not dockerfile.exists():
            dockerfile.write_text(
                "FROM python:3.11-slim\n"
                "WORKDIR /app\n"
                "COPY . /app\n"
                "RUN pip install --no-cache-dir qf\n"
                "ENV FLASK_ENV=production\n"
                "EXPOSE 5000\n"
                "CMD [\"qf\", \"dev\", \"--host\", \"0.0.0.0\", \"--port\", \"5000\"]\n",
                encoding='utf-8'
            )
        payload = {"ok": True, "adapter": adapter, "project": str(root),
                   "message": "Docker adapter prepared (Dockerfile). Build with `docker build -t app .` and run with env vars.",
                   "artifacts": [str(dockerfile)]}
        _emit(payload, as_json)
        return 0
    elif adapter == 'render' or adapter == 'generic':
        payload = {"ok": True, "adapter": adapter, "project": str(root),
                   "message": f"Generic deploy adapter: run `qf build` then deploy the bundle with `gunicorn` or `qf dev` behind a reverse proxy. See docs/cli.md.",
                   "command": "gunicorn -b 0.0.0.0:5000 'hms:create_app()'"}
        _emit(payload, as_json)
        return 0
    else:
        return _fail(f"Unknown deploy adapter: {adapter}. Supported: docker, generic, render", as_json, code=2)


# ---------------------------------------------------------------------------
# Parser / entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='qf', description='QF — Qrokflow developer CLI')
    p.add_argument('--version', action='version', version=f'qf {VERSION}')
    p.add_argument('--json', action='store_true', help='Emit JSON output where supported')
    sub = p.add_subparsers(dest='command')

    # new
    pn = sub.add_parser('new', help='Scaffold a new QF project')
    pn.add_argument('name', help='Project name')
    pn.add_argument('directory', nargs='?', help='Target directory (defaults to ./<name>)')
    pn.add_argument('--template', default='starter', choices=['starter', 'warehouse_erp', 'healthcare'], help='Project template')
    pn.add_argument('--json', action='store_true')
    pn.set_defaults(func=cmd_new)

    # init
    pi = sub.add_parser('init', help='Initialize a QF project in a directory')
    pi.add_argument('name', nargs='?', help='Project name (defaults to directory name)')
    pi.add_argument('--directory', '-d', default='.', help='Target directory')
    pi.add_argument('--template', default='starter', choices=['starter', 'warehouse_erp', 'healthcare'])
    pi.add_argument('--force', action='store_true')
    pi.add_argument('--json', action='store_true')
    pi.set_defaults(func=cmd_init)

    # validate
    pv = sub.add_parser('validate', help='Validate project YAML/DSL/refs')
    pv.add_argument('path', nargs='?', help='Project directory (default: .)')
    pv.add_argument('--json', action='store_true')
    pv.set_defaults(func=cmd_validate)

    # dev
    pd = sub.add_parser('dev', help='Run development server')
    pd.add_argument('path', nargs='?', help='Project directory (default: .)')
    pd.add_argument('--host', default='127.0.0.1')
    pd.add_argument('--port', type=int, default=5000)
    pd.add_argument('--json', action='store_true')
    pd.set_defaults(func=cmd_dev)

    # db
    pdb = sub.add_parser('db', help='Database operations')
    pdb.add_argument('action', choices=['reset', 'migrate', 'status', 'init', 'sync'])
    pdb.add_argument('path', nargs='?', help='Project directory (default: .)')
    pdb.add_argument('--json', action='store_true')
    pdb.set_defaults(func=cmd_db)

    # test
    pt = sub.add_parser('test', help='Run project tests')
    pt.add_argument('path', nargs='?', help='Project directory (default: .)')
    pt.add_argument('target', nargs='*', help='Explicit test target(s)')
    pt.add_argument('--json', action='store_true')
    pt.set_defaults(func=cmd_test)

    # lint
    pl = sub.add_parser('lint', help='Lint project YAML files')
    pl.add_argument('path', nargs='?', help='Project directory (default: .)')
    pl.add_argument('--json', action='store_true')
    pl.set_defaults(func=cmd_lint)

    # fmt
    pf = sub.add_parser('fmt', help='Format project YAML files')
    pf.add_argument('path', nargs='?', help='Project directory (default: .)')
    pf.add_argument('--json', action='store_true')
    pf.set_defaults(func=cmd_fmt)

    # build
    pb = sub.add_parser('build', help='Build/export project bundle')
    pb.add_argument('path', nargs='?', help='Project directory (default: .)')
    pb.add_argument('--output', '-o', help='Output directory (default: <project>/dist)')
    pb.add_argument('--json', action='store_true')
    pb.set_defaults(func=cmd_build)

    # export (alias)
    pe = sub.add_parser('export', help='Export project bundle (alias for build)')
    pe.add_argument('path', nargs='?', help='Project directory (default: .)')
    pe.add_argument('--output', '-o', help='Output directory')
    pe.add_argument('--json', action='store_true')
    pe.set_defaults(func=cmd_export)

    # pack
    pp = sub.add_parser('pack', help='Manage QF packs')
    pp.add_argument('action', choices=['list', 'install'])
    pp.add_argument('name', nargs='?', help='Pack name/path (for install)')
    pp.add_argument('--path', default=None, help='Project directory')
    pp.add_argument('--json', action='store_true')
    pp.set_defaults(func=cmd_pack)

    # deploy
    pdep = sub.add_parser('deploy', help='Prepare deployment adapter')
    pdep.add_argument('path', nargs='?', help='Project directory (default: .)')
    pdep.add_argument('--adapter', choices=['docker', 'generic', 'render'], default='docker')
    pdep.add_argument('--json', action='store_true')
    pdep.set_defaults(func=cmd_deploy)

    # doctor
    pdoc = sub.add_parser('doctor', help='Check environment and project health')
    pdoc.add_argument('path', nargs='?', help='Project directory (default: .)')
    pdoc.add_argument('--json', action='store_true')
    pdoc.set_defaults(func=cmd_doctor)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, 'command', None):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)


if __name__ == '__main__':
    raise SystemExit(main())
