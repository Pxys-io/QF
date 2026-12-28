"""QF developer CLI.

Commands are designed to work both in this repository and in scaffolded
projects. Project settings are loaded from ``qf.project.yaml`` (or
``qf.project.json``) in the current working directory unless overridden.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except Exception:  # pragma: no cover - PyYAML is a runtime dependency
    yaml = None


VERSION = "1.1.0"
PROJECT_FILES = ("qf.project.yaml", "qf.project.yml", "qf.project.json")
DEFAULT_PROFILE = "development"
DEFAULT_PACKS = ["core_platform"]
STARTER_TEMPLATES = ("starter", "warehouse_erp", "healthcare")


class CLIError(RuntimeError):
    """User-facing command failure."""


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def _json_out(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _load_yaml_file(path: Path) -> dict[str, Any]:
    if yaml is None:
        raise CLIError("PyYAML is required to read YAML files")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise CLIError(f"Expected mapping in {path}")
    return data


def _load_structured_file(path: Path) -> dict[str, Any]:
    if path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = _load_yaml_file(path)
    if not isinstance(data, dict):
        raise CLIError(f"Expected mapping in {path}")
    return data


def _dump_yaml_file(path: Path, data: dict[str, Any]) -> None:
    if yaml is None:
        raise CLIError("PyYAML is required to write YAML files")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=False), encoding="utf-8")


def _find_project_file(project_dir: Path) -> Path | None:
    for name in PROJECT_FILES:
        candidate = project_dir / name
        if candidate.is_file():
            return candidate
    return None


def _normalize_sqlite_url(url: str, project_dir: Path) -> str:
    """Resolve relative sqlite URLs to absolute project paths.

    Flask-SQLAlchemy resolves relative SQLite paths against the Flask
    instance_path. That breaks fresh scaffolds whose DB is meant to live in the
    project directory. We normalize to an absolute sqlite path instead.
    """
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    # sqlite:////abs/path is already absolute.
    if url.startswith("sqlite:////"):
        return url
    raw = url[len(prefix):]
    if not raw or raw == ":memory:":
        return url
    path = Path(raw)
    if path.is_absolute():
        return "sqlite:///" + path.as_posix()
    resolved = (project_dir / path).resolve()
    return "sqlite:////" + resolved.as_posix().lstrip("/")


def _project_defaults(project_dir: Path) -> dict[str, Any]:
    return {
        "version": 1,
        "name": project_dir.name,
        "template": "starter",
        "runtime": {
            "app_dir": "qf",
            "pages_dir": "pages",
            "db_dir": "qf/db",
            "packs": list(DEFAULT_PACKS),
            "seed_profile": "starter",
        },
        "database": {
            "url": f"sqlite:///{(project_dir / 'instance' / 'app.db').resolve().as_posix()}",
        },
        "profiles": {
            "development": {
                "database_url": f"sqlite:///{(project_dir / 'instance' / 'app.db').resolve().as_posix()}",
            },
            "test": {
                "database_url": f"sqlite:///{(project_dir / 'instance' / 'test.db').resolve().as_posix()}",
            },
        },
    }


def load_project(project_dir: Path, profile: str = DEFAULT_PROFILE) -> dict[str, Any]:
    project_dir = project_dir.resolve()
    config_path = _find_project_file(project_dir)
    config: dict[str, Any] = {}
    if config_path:
        config = _load_structured_file(config_path)
    defaults = _project_defaults(project_dir)
    runtime = defaults["runtime"] | (config.get("runtime") or {})
    database = defaults["database"] | (config.get("database") or {})
    profiles = defaults["profiles"] | (config.get("profiles") or {})
    profile_data = (profiles.get(profile) or {}) if isinstance(profiles, dict) else {}

    app_dir = (project_dir / runtime.get("app_dir", "qf")).resolve()
    pages_dir = (project_dir / runtime.get("pages_dir", "pages")).resolve()
    db_dir = (project_dir / runtime.get("db_dir", "qf/db")).resolve()

    db_url = (
        os.environ.get("DATABASE_URL")
        or profile_data.get("database_url")
        or database.get("url")
        or defaults["database"]["url"]
    )
    db_url = _normalize_sqlite_url(str(db_url), project_dir)

    packs = runtime.get("packs") or DEFAULT_PACKS
    if isinstance(packs, str):
        packs = [p.strip() for p in packs.split(",") if p.strip()]
    seed_profile = profile_data.get("seed_profile") or runtime.get("seed_profile") or "starter"

    return {
        "project_dir": project_dir,
        "config_path": config_path,
        "name": config.get("name") or defaults["name"],
        "version": config.get("version") or 1,
        "template": config.get("template") or "starter",
        "profile": profile,
        "app_dir": app_dir,
        "pages_dir": pages_dir,
        "db_dir": db_dir,
        "database_url": db_url,
        "packs": list(packs),
        "seed_profile": seed_profile,
        "runtime": runtime,
        "profiles": profiles,
    }


def project_env(project: dict[str, Any], *, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    project_dir = project["project_dir"]
    env.setdefault("FLASK_ENV", "development")
    env["DATABASE_URL"] = project["database_url"]
    env["QF_APP_DIR"] = str(project["app_dir"])
    env["QF_PAGES_DIR"] = str(project["pages_dir"])
    env["QF_DB_DIR"] = str(project["db_dir"])
    env["QF_DB_MANIFEST"] = str(project["db_dir"] / "manifest.yaml")
    env["QF_PACKS"] = ",".join(project.get("packs") or DEFAULT_PACKS)
    env["QF_SEED_PROFILE"] = str(project.get("seed_profile") or "starter")
    env["QF_PROJECT_DIR"] = str(project_dir)
    # Ensure local imports resolve when running from source checkout.
    src_root = str(Path(__file__).resolve().parents[1])
    pythonpath = env.get("PYTHONPATH", "")
    parts = [p for p in pythonpath.split(os.pathsep) if p]
    for p in (str(project_dir), src_root):
        if p not in parts:
            parts.insert(0, p)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    if extra:
        env.update(extra)
    return env


def ensure_project_layout(project: dict[str, Any]) -> None:
    project_dir: Path = project["project_dir"]
    (project_dir / "instance").mkdir(parents=True, exist_ok=True)
    # Also create parent dir for sqlite file if custom.
    url = project["database_url"]
    if url.startswith("sqlite:////"):
        db_path = Path("/" + url[len("sqlite:////"):])
        db_path.parent.mkdir(parents=True, exist_ok=True)


def _require_project(project_dir: Path, profile: str) -> dict[str, Any]:
    project = load_project(project_dir, profile=profile)
    if project["config_path"] is None:
        # Allow running inside the QF source repo (has app.py + qf/).
        if (project_dir / "app.py").exists() and (project_dir / "qf").exists():
            return project
        raise CLIError(
            f"No qf.project.yaml found in {project_dir}. Run 'qf new <name>' or 'qf init'."
        )
    return project


def _run(cmd: list[str], *, cwd: Path, env: dict[str, str], capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=capture,
    )


def _python_cmd(project: dict[str, Any], *args: str) -> list[str]:
    return [sys.executable, *args]


def _bootstrap_project_runtime(project: dict[str, Any]) -> None:
    ensure_project_layout(project)
    for key, value in project_env(project).items():
        os.environ[key] = value
    # Make project dir importable (for project-local app.py/tests).
    project_dir = str(project["project_dir"])
    src_root = str(Path(__file__).resolve().parents[1])
    for p in (project_dir, src_root):
        if p not in sys.path:
            sys.path.insert(0, p)


def _app_for_project(project: dict[str, Any]):
    _bootstrap_project_runtime(project)
    # Prefer project-local app.py if it exposes create_app.
    local_app = project["project_dir"] / "app.py"
    if local_app.exists():
        namespace: dict[str, Any] = {"__file__": str(local_app), "__name__": "qf_project_app"}
        code = compile(local_app.read_text(encoding="utf-8"), str(local_app), "exec")
        exec(code, namespace)
        create_app = namespace.get("create_app")
        if callable(create_app):
            return create_app()
    from hms import create_app  # type: ignore

    return create_app()


def _schema_status_payload(project: dict[str, Any]) -> dict[str, Any]:
    from hms.services.qf_schema import ensure_schema, load_schema, schema_status

    app = _app_for_project(project)
    with app.app_context():
        from hms.extensions import db

        schema = load_schema()
        ensure_schema(db.engine, schema)
        status = schema_status(db.engine)
    status["project"] = str(project["project_dir"])
    status["database_url"] = project["database_url"]
    return status


def _schema_migrate_payload(project: dict[str, Any], apply: bool = False) -> dict[str, Any]:
    from hms.services.qf_migrations import status, apply as apply_migrations
    from hms.services.qf_schema import ensure_schema, load_schema

    app = _app_for_project(project)
    with app.app_context():
        from hms.extensions import db

        ensure_schema(db.engine, load_schema())
        if apply:
            result = apply_migrations(db.engine)
        else:
            result = status(db.engine)
    result["project"] = str(project["project_dir"])
    result["database_url"] = project["database_url"]
    result["applied_mode"] = apply
    return result


def cmd_doctor(args: argparse.Namespace) -> int:
    project_dir = Path(args.project).resolve()
    project = load_project(project_dir, profile=args.profile)
    checks = []
    checks.append({"name": "python", "ok": sys.version_info >= (3, 11), "detail": sys.version.split()[0]})
    checks.append({"name": "project_dir", "ok": project_dir.exists(), "detail": str(project_dir)})
    checks.append({"name": "project_config", "ok": project["config_path"] is not None, "detail": str(project["config_path"]) if project["config_path"] else "missing (repo mode ok)"})
    checks.append({"name": "app_dir", "ok": project["app_dir"].exists(), "detail": str(project["app_dir"])})
    checks.append({"name": "pages_dir", "ok": project["pages_dir"].exists(), "detail": str(project["pages_dir"])})
    checks.append({"name": "db_dir", "ok": project["db_dir"].exists(), "detail": str(project["db_dir"])})
    for mod in ("flask", "sqlalchemy", "yaml"):
        try:
            __import__(mod)
            checks.append({"name": f"import:{mod}", "ok": True, "detail": "ok"})
        except Exception as exc:
            checks.append({"name": f"import:{mod}", "ok": False, "detail": str(exc)})
    # Optional bend binary (used by some QF bend checks)
    bend = shutil.which("bend")
    checks.append({"name": "bend", "ok": bool(bend), "detail": bend or "not found (optional)"})
    ok = all(c["ok"] for c in checks if c["name"] not in {"bend", "project_config"})
    payload = {"ok": ok, "checks": checks, "project": str(project_dir), "database_url": project["database_url"]}
    if args.json:
        _json_out(payload)
    else:
        for c in checks:
            mark = "OK" if c["ok"] else "FAIL"
            print(f"[{mark}] {c['name']}: {c['detail']}")
        print(f"RESULT: {'ok' if ok else 'failed'}")
    return 0 if ok else 1


def _validate_project(project: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    project_dir = project["project_dir"]
    for key in ("app_dir", "pages_dir", "db_dir"):
        p = project[key]
        if not p.exists():
            errors.append(f"Missing {key}: {p}")

    manifest = project["db_dir"] / "manifest.yaml"
    if project["db_dir"].exists() and not manifest.exists():
        errors.append(f"Missing manifest: {manifest}")

    # YAML syntax check for project yaml files.
    yaml_files: list[Path] = []
    for root in (project["app_dir"], project["pages_dir"]):
        if root.exists():
            yaml_files.extend(sorted(root.rglob("*.yaml")))
            yaml_files.extend(sorted(root.rglob("*.yml")))
    if yaml is not None:
        for path in yaml_files:
            try:
                yaml.safe_load(path.read_text(encoding="utf-8"))
            except Exception as exc:
                errors.append(f"YAML parse error: {path.relative_to(project_dir)}: {exc}")
    else:
        warnings.append("PyYAML not installed; YAML parse checks skipped")

    # Schema load / diff check.
    schema_info: dict[str, Any] = {}
    if project["db_dir"].exists() and manifest.exists():
        try:
            _bootstrap_project_runtime(project)
            from hms.services.qf_schema import load_schema

            schema = load_schema()
            schema_info["tables"] = len(schema)
            schema_info["table_names"] = sorted(schema.keys())[:50]
        except Exception as exc:
            errors.append(f"Schema load failed: {exc}")

    # Page definition validation.
    page_info: dict[str, Any] = {"files": 0, "validated": 0}
    if project["pages_dir"].exists():
        try:
            _bootstrap_project_runtime(project)
            from hms.services.pages import load_page_file, page_files

            files = page_files()
            page_info["files"] = len(files)
            # Register global runtime/shared defs first.
            from hms.services.pages import global_runtime_files, _merged_library, _register_document_runtime
            lib = _merged_library()
            for path in global_runtime_files():
                data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {} if yaml else {}
                if data.get("queries") or data.get("commands"):
                    _register_document_runtime(data)
            for path in files:
                load_page_file(path)
                page_info["validated"] += 1
        except Exception as exc:
            errors.append(f"Page validation failed: {exc}")

    # Build/import smoke: app factory + runtime registration.
    build_info: dict[str, Any] = {}
    try:
        app = _app_for_project(project)
        with app.app_context():
            from hms.services.pages import page_files

            build_info["registered_pages"] = len(page_files())
            build_info["app_name"] = app.name
    except Exception as exc:
        errors.append(f"App build failed: {exc}")

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "project": str(project_dir),
        "profile": project["profile"],
        "schema": schema_info,
        "pages": page_info,
        "build": build_info,
    }


def cmd_validate(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    ensure_project_layout(project)
    payload = _validate_project(project)
    if args.json:
        _json_out(payload)
    else:
        if payload["ok"]:
            print(f"OK: {project['name']} valid ({payload['pages'].get('validated', 0)} pages, {payload['schema'].get('tables', 0)} tables)")
        else:
            print(f"FAIL: {project['name']} has {len(payload['errors'])} error(s)")
        for w in payload["warnings"]:
            print(f"WARN: {w}")
        for e in payload["errors"]:
            print(f"ERROR: {e}")
    return 0 if payload["ok"] else 1


def _package_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _copy_if_exists(src: Path, dst: Path) -> bool:
    if not src.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _starter_domain_table() -> str:
    return """version: 1

description: "Starter CRUD domain (items)"

tables:
  starter_items:
    columns:
      id: {type: "integer", primary_key: true, autoincrement: true}
      name: {type: "string(200)", nullable: false}
      sku: {type: "string(80)"}
      description: {type: "text"}
      status: {type: "string(40)", default: "active"}
      unit_price: {type: "numeric(12,2)", default: 0}
      stock_qty: {type: "integer", default: 0}
      is_active: {type: "boolean", default: true}
      created_at: {type: "timestamp", default: "current_timestamp"}
      updated_at: {type: "timestamp"}
    indexes:
      - {name: "ix_starter_items_name", columns: ["name"]}
      - {name: "ix_starter_items_sku", columns: ["sku"]}
      - {name: "ix_starter_items_status", columns: ["status"]}
"""


def _starter_manifest() -> str:
    return """version: 1
name: starter
description: Starter QF project
paths:
  tables: tables
  relations: relations
  migrations: migrations
  permissions: permissions
packs:
  core:
    tables: [core.yaml]
    relations: []
  starter:
    tables: [starter.yaml]
    relations: [starter.yaml]
"""


def _starter_relations() -> str:
    return """version: 1
relations: []
"""


def _starter_permissions_crud() -> str:
    # Minimal permissions for core + starter table.
    return """tables:
  audit_logs:
    create: [Admin]
    delete: []
    read: [Admin, User]
    update: [Admin]
  catalogs:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  catalog_items:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  menu_items:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  modules:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  page_definitions:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  permissions:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  quick_actions:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  report_definitions:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  role_permissions:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  roles:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  settings:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  user_roles:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  users:
    create: [Admin]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin]
  starter_items:
    create: [Admin, User]
    delete: [Admin]
    read: [Admin, User]
    update: [Admin, User]
"""


def _starter_rules() -> str:
    return """version: 1
rules: []
"""


def _starter_app_yaml(name: str) -> str:
    return f"""app:
  name: {name}
  short_name: {name}
  tagline: Built with QF
  icon: fas fa-cubes
  login_title: {name}
  login_subtitle: Sign in to continue
  show_patient_context: false
  show_default_credentials: true
"""


def _starter_navigation() -> str:
    return """version: 1
navigation:
  - group: Workspace
    icon: fas fa-th-large
    items:
      - page: home.dashboard
        label: Dashboard
        icon: fas fa-home
      - page: starter.items
        label: Items
        icon: fas fa-boxes
"""


def _starter_pages_shared() -> str:
    return """version: 1
widgets:
  starter_metric_items:
    type: metric
    title: Items
    query: starter.dashboard
    value: total
    icon: fas fa-boxes
    col: 3
    link: starter.items
  starter_recent_items:
    type: list
    title: Recent items
    query: starter.items.recent
    columns:
      - {key: name, label: Name}
      - {key: status, label: Status}
      - {key: stock_qty, label: Stock}
    link: starter.items
    col: 9
"""


def _starter_pages_global() -> str:
    return """version: 1
queries:
  starter.dashboard:
    summary:
      total: {model: StarterItems}
      active: {model: StarterItems, where: {is_active: true}}
  starter.items.recent:
    model: StarterItems
    rows:
      id: id
      name: name
      sku: sku
      status: status
      stock_qty: stock_qty
      unit_price: {field: unit_price, format: money}
    order: [{field: id, dir: desc}]
    limit: 5
    paginate: false
  starter.items.list:
    model: StarterItems
    rows:
      id: id
      name: name
      sku: sku
      status: status
      unit_price: {field: unit_price, format: money}
      stock_qty: stock_qty
      is_active: is_active
    order: [{field: id, dir: desc}]
    paginate: false
  starter.item.get:
    single:
      model: StarterItems
      lookup: {param: item_id, field: id}
commands:
  starter.item.create:
    model: StarterItems
    required: [name]
    fields:
      name: {field: name, transform: strip}
      sku: {field: sku, transform: strip}
      description: {field: description}
      status: {field: status, default: active}
      unit_price: {field: unit_price, default: 0}
      stock_qty: {field: stock_qty, default: 0}
      is_active: {field: is_active, default: true}
  starter.item.update:
    model: StarterItems
    required: [item_id, name]
    lookup: {param: item_id, field: id}
    fields:
      name: {field: name, transform: strip}
      sku: {field: sku, transform: strip}
      description: {field: description}
      status: {field: status}
      unit_price: {field: unit_price}
      stock_qty: {field: stock_qty}
      is_active: {field: is_active}
  starter.item.delete:
    model: StarterItems
    required: [item_id]
    lookup: {param: item_id, field: id}
    delete: true
"""


def _starter_page_dashboard() -> str:
    return """key: home.dashboard
version: 1
status: published
name: Dashboard
description: Starter dashboard
page:
  title: Dashboard
  tabs:
    - key: overview
      label: Overview
      view: home.overview
      default: true
views:
  home.overview:
    type: dashboard
    widgets:
      - starter_metric_items
      - starter_recent_items
"""


def _starter_page_items() -> str:
    return """key: starter.items
version: 1
status: published
name: Items
description: Starter CRUD items
page:
  title: Items
  actions:
    - {type: link, label: New item, icon: 'fas fa-plus', page: starter.items, tab: new, variant: primary}
  tabs:
    - key: list
      label: Items
      view: items.list
      default: true
    - key: new
      label: New item
      view: items.new
      hidden: true
    - key: edit
      label: Edit item
      view: items.edit
      hidden: true
views:
  items.list:
    type: list
    query: starter.items.list
    columns:
      - {key: name, label: Name}
      - {key: sku, label: SKU}
      - {key: status, label: Status}
      - {key: unit_price, label: Price}
      - {key: stock_qty, label: Stock}
    row_page: starter.items
    row_tab: edit
    row_param: item_id
    row_label: Edit
    empty: No items yet.
  items.new:
    type: form
    action: starter.item.create
    submit: Create item
    cancel_page: starter.items
    fields:
      - {key: name, label: Name, type: text, required: true, col: 6, section: Item}
      - {key: sku, label: SKU, type: text, col: 6, section: Item}
      - {key: description, label: Description, type: textarea, col: 12, section: Item}
      - {key: status, label: Status, type: select, col: 4, section: Item, options: [{value: active, label: Active}, {value: inactive, label: Inactive}]}
      - {key: unit_price, label: Unit price, type: number, col: 4, section: Item}
      - {key: stock_qty, label: Stock qty, type: number, col: 4, section: Item}
  items.edit:
    type: form
    action: starter.item.update
    query: starter.item.get
    submit: Save item
    cancel_page: starter.items
    hidden: {item_id: item_id}
    fields:
      - {key: name, label: Name, type: text, required: true, col: 6, section: Item}
      - {key: sku, label: SKU, type: text, col: 6, section: Item}
      - {key: description, label: Description, type: textarea, col: 12, section: Item}
      - {key: status, label: Status, type: select, col: 4, section: Item, options: [{value: active, label: Active}, {value: inactive, label: Inactive}]}
      - {key: unit_price, label: Unit price, type: number, col: 4, section: Item}
      - {key: stock_qty, label: Stock qty, type: number, col: 4, section: Item}
actions:
  starter.item.create:
    command: starter.item.create
    redirect: {page: starter.items, tab: list}
  starter.item.update:
    command: starter.item.update
    redirect: {page: starter.items, tab: list}
"""


def _load_package_yaml(rel: str) -> dict[str, Any] | None:
    path = _package_root() / rel
    if not path.exists() or yaml is None:
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _scaffold_starter(target: Path, *, name: str, force: bool = False) -> dict[str, Any]:
    if target.exists() and any(target.iterdir()) and not force:
        raise CLIError(f"Target directory is not empty: {target} (use --force to scaffold into it)")

    target.mkdir(parents=True, exist_ok=True)
    (target / "instance").mkdir(parents=True, exist_ok=True)

    # Project config. Use an absolute sqlite path to avoid Flask-SQLAlchemy
    # resolving relative paths against the package instance directory.
    db_path = (target / "instance" / "app.db").resolve()
    test_db_path = (target / "instance" / "test.db").resolve()
    project_config = {
        "version": 1,
        "name": name,
        "template": "starter",
        "runtime": {
            "app_dir": "qf",
            "pages_dir": "pages",
            "db_dir": "qf/db",
            "packs": ["core_platform"],
            "seed_profile": "starter",
        },
        "database": {
            "url": f"sqlite:///{db_path.as_posix()}",
        },
        "profiles": {
            "development": {
                "database_url": f"sqlite:///{db_path.as_posix()}",
            },
            "test": {
                "database_url": f"sqlite:///{test_db_path.as_posix()}",
            },
        },
    }
    _dump_yaml_file(target / "qf.project.yaml", project_config)

    # App identity/navigation.
    _write_text(target / "qf" / "app.yaml", _starter_app_yaml(name))
    _write_text(target / "qf" / "navigation.yaml", _starter_navigation())

    # DB: copy the full package DB baseline so core table FKs are self-consistent.
    pkg_db = _package_root() / "qf" / "db"
    copied_tables: list[str] = []
    tables_src = pkg_db / "tables"
    if tables_src.exists():
        for src in sorted(tables_src.glob("*.yaml")):
            if _copy_if_exists(src, target / "qf" / "db" / "tables" / src.name):
                copied_tables.append(src.name)
    if not copied_tables:
        _write_text(target / "qf" / "db" / "tables" / "core.yaml", "version: 1\ntables: {}\n")
        copied_tables = ["core.yaml"]
    _write_text(target / "qf" / "db" / "tables" / "starter.yaml", _starter_domain_table())
    if "starter.yaml" not in copied_tables:
        copied_tables.append("starter.yaml")

    copied_relations: list[str] = []
    rel_src = pkg_db / "relations"
    if rel_src.exists():
        for src in sorted(rel_src.glob("*.yaml")):
            if _copy_if_exists(src, target / "qf" / "db" / "relations" / src.name):
                copied_relations.append(src.name)
    _write_text(target / "qf" / "db" / "relations" / "starter.yaml", _starter_relations())
    if "starter.yaml" not in copied_relations:
        copied_relations.append("starter.yaml")

    # Permissions: merge starter table into package crud if present.
    crud = _load_package_yaml("qf/db/permissions/crud.yaml") or {}
    tables = crud.get("tables")
    if not isinstance(tables, dict):
        crud = {"tables": {}}
        tables = crud["tables"]
    tables.setdefault("starter_items", {
        "create": ["Admin", "User"],
        "read": ["Admin", "User"],
        "update": ["Admin", "User"],
        "delete": ["Admin"],
    })
    _dump_yaml_file(target / "qf" / "db" / "permissions" / "crud.yaml", crud)

    rules = _load_package_yaml("qf/db/permissions/rules.yaml") or {"version": 1, "rules": []}
    _dump_yaml_file(target / "qf" / "db" / "permissions" / "rules.yaml", rules)

    manifest = {
        "version": 1,
        "name": name,
        "description": f"{name} QF project",
        "paths": {
            "tables": "tables",
            "relations": "relations",
            "migrations": "migrations",
            "permissions": "permissions",
        },
        "packs": {
            "core": {
                "tables": [f for f in copied_tables if f != "starter.yaml"],
                "relations": [f for f in copied_relations if f != "starter.yaml"],
            },
            "starter": {
                "tables": ["starter.yaml"],
                "relations": ["starter.yaml"],
            },
        },
    }
    _dump_yaml_file(target / "qf" / "db" / "manifest.yaml", manifest)
    (target / "qf" / "db" / "migrations").mkdir(parents=True, exist_ok=True)

    # Pages.
    _write_text(target / "pages" / "_shared.yaml", _starter_pages_shared())
    _write_text(target / "pages" / "_global.yaml", _starter_pages_global())
    _write_text(target / "pages" / "home_dashboard.yaml", _starter_page_dashboard())
    _write_text(target / "pages" / "items.yaml", _starter_page_items())

    # App entrypoint.
    _write_text(target / "app.py", _starter_app_py())
    _write_text(target / "tests" / "test_smoke.py", _starter_smoke_test())
    _write_text(target / "README.md", _starter_readme(name))
    _write_text(target / ".gitignore", "instance/\n__pycache__/\n*.pyc\n.qf/\n")
    _write_text(target / "qf" / "services" / ".gitkeep", "")

    return {"name": name, "path": str(target), "template": "starter"}


def _starter_app_py() -> str:
    return """import os
from pathlib import Path

from hms import create_app


def _load_project_env():
    # Minimal loader so `python app.py` works without the qf CLI.
    root = Path(__file__).resolve().parent
    config = root / "qf.project.yaml"
    if config.exists():
        try:
            import yaml
            data = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
        except Exception:
            data = {}
        runtime = (data.get("runtime") or {})
        db = (data.get("database") or {})
        os.environ.setdefault("QF_APP_DIR", str(root / runtime.get("app_dir", "qf")))
        os.environ.setdefault("QF_PAGES_DIR", str(root / runtime.get("pages_dir", "pages")))
        os.environ.setdefault("QF_DB_DIR", str(root / runtime.get("db_dir", "qf/db")))
        os.environ.setdefault("QF_DB_MANIFEST", str(root / runtime.get("db_dir", "qf/db") / "manifest.yaml"))
        packs = runtime.get("packs") or ["core_platform"]
        if isinstance(packs, list):
            packs = ",".join(packs)
        os.environ.setdefault("QF_PACKS", str(packs))
        os.environ.setdefault("QF_SEED_PROFILE", str(runtime.get("seed_profile", "starter")))
        db_url = db.get("url")
        if db_url:
            # Normalize relative sqlite path to absolute.
            if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:////"):
                raw = db_url[len("sqlite:///"):]
                if raw and raw != ":memory:" and not os.path.isabs(raw):
                    db_url = "sqlite:///" + str((root / raw).resolve().as_posix())
            # Prefer project config over ambient shell DATABASE_URL.
            os.environ["DATABASE_URL"] = db_url
    os.environ.setdefault("FLASK_ENV", "development")


_load_project_env()
app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=True)
"""


def _starter_smoke_test() -> str:
    return r"""import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_config():
    import yaml
    config = yaml.safe_load((ROOT / "qf.project.yaml").read_text(encoding="utf-8")) or {}
    return config


def _configure_env(db_path: Path):
    config = _load_config()
    runtime = config.get("runtime") or {}
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["QF_APP_DIR"] = str(ROOT / runtime.get("app_dir", "qf"))
    os.environ["QF_PAGES_DIR"] = str(ROOT / runtime.get("pages_dir", "pages"))
    os.environ["QF_DB_DIR"] = str(ROOT / runtime.get("db_dir", "qf/db"))
    os.environ["QF_DB_MANIFEST"] = str(ROOT / runtime.get("db_dir", "qf/db") / "manifest.yaml")
    packs = runtime.get("packs") or ["core_platform"]
    if isinstance(packs, list):
        packs = ",".join(packs)
    os.environ["QF_PACKS"] = packs
    os.environ["QF_SEED_PROFILE"] = str(runtime.get("seed_profile", "starter"))
    os.environ["FLASK_ENV"] = "development"
    # Ensure project root importable.
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


class StarterSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls._tmp.name) / "test.db"
        _configure_env(cls.db_path)
        from hms import create_app
        from hms.extensions import db
        from hms.services.qf_schema import load_schema, ensure_schema

        cls.app = create_app(auto_migrate=False)
        cls.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False, SECRET_KEY="test-secret")
        cls.ctx = cls.app.app_context()
        cls.ctx.push()
        ensure_schema(db.engine, load_schema())
        db.create_all()
        # seed minimal roles/user for login-less internal calls
        from hms.models import Role, User
        if not Role.query.filter_by(name="Admin").first():
            db.session.add(Role(name="Admin", description="Admin"))
        if not Role.query.filter_by(name="User").first():
            db.session.add(Role(name="User", description="User"))
        db.session.commit()
        from werkzeug.security import generate_password_hash
        admin = User.query.filter_by(username="admin").first()
        if not admin:
            admin = User(username="admin", email="admin@example.com",
                         first_name="Admin", last_name="User",
                         is_active=True,
                         password_hash=generate_password_hash("admin123"))
            db.session.add(admin)
            db.session.flush()
        admin_role = Role.query.filter_by(name="Admin").first()
        if admin_role and getattr(admin, "role_id", None) != admin_role.id:
            admin.role_id = admin_role.id
        db.session.commit()
        # Publish QF pages so /q routes work.
        from hms.services.pages import sync_pages
        sync_pages(actor_id=admin.id)
        db.session.commit()
        cls.client = cls.app.test_client()

    @classmethod
    def tearDownClass(cls):
        from hms.extensions import db
        db.session.remove()
        db.engine.dispose()
        cls.ctx.pop()
        cls._tmp.cleanup()

    def _login(self):
        from hms.models import User
        admin = User.query.filter_by(username="admin").first()
        with self.client.session_transaction() as sess:
            sess["_user_id"] = str(admin.id)
            sess["_fresh"] = True
        return admin

    def test_dashboard_and_items_render(self):
        self._login()
        dash = self.client.get("/q/page/home.dashboard", follow_redirects=True)
        self.assertEqual(dash.status_code, 200)
        self.assertIn(b"Dashboard", dash.data)

        items = self.client.get("/q/page/starter.items", follow_redirects=True)
        self.assertEqual(items.status_code, 200)
        self.assertIn(b"Items", items.data)

    def test_create_item_via_command(self):
        from hms.extensions import db
        from hms.services.qf_models import get_model
        StarterItems = get_model("StarterItems")
        item = StarterItems(name="Widget A", sku="W-001", description="Test item",
                            status="active", unit_price=9.99, stock_qty=5, is_active=True)
        db.session.add(item)
        db.session.commit()
        self.assertIsNotNone(item.id)

        self._login()
        items = self.client.get("/q/page/starter.items", follow_redirects=True)
        self.assertEqual(items.status_code, 200)
        self.assertIn(b"Widget A", items.data)


if __name__ == "__main__":
    unittest.main()
"""


def _starter_readme(name: str) -> str:
    return f"""# {name}

Starter QF project scaffold.

## Quick start

```bash
# from this project directory
qf validate
qf db reset
qf dev
```

Then open http://127.0.0.1:5000 and sign in with `admin` / `admin123`.

## Commands

- `qf validate` — validate project config, YAML, schema and page definitions
- `qf db reset` — recreate the local SQLite DB and seed baseline data
- `qf db migrate` — apply safe schema migrations
- `qf dev` — run the development server
- `qf test` — run project tests
- `qf doctor` — environment checks

## Project layout

- `qf.project.yaml` — project config and environment profiles
- `qf/` — app identity, navigation, db schema/permissions
- `pages/` — Qrokflow page definitions (dashboard + CRUD)
- `app.py` — local app entrypoint
- `tests/` — smoke tests
"""


def cmd_new(args: argparse.Namespace) -> int:
    target = Path(args.path).resolve()
    if target.exists() and not target.is_dir():
        raise CLIError(f"Target exists and is not a directory: {target}")
    name = args.name or target.name
    if args.template not in STARTER_TEMPLATES:
        raise CLIError(f"Unknown template {args.template!r}. Choose from: {', '.join(STARTER_TEMPLATES)}")
    if args.template == "starter":
        result = _scaffold_starter(target, name=name, force=args.force)
    elif args.template == "warehouse_erp":
        # Copy the built-in warehouse example as a starting point.
        src = _package_root() / "examples" / "warehouse_erp"
        if not src.exists():
            raise CLIError("warehouse_erp template is not available in this installation")
        if target.exists() and any(target.iterdir()) and not args.force:
            raise CLIError(f"Target directory is not empty: {target} (use --force)")
        shutil.copytree(src, target, dirs_exist_ok=args.force)
        # Write a project config for the copied example.
        db_path = (target / "instance" / "app.db").resolve()
        test_db_path = (target / "instance" / "test.db").resolve()
        config = {
            "version": 1,
            "name": name,
            "template": "warehouse_erp",
            "runtime": {
                "app_dir": "qf",
                "pages_dir": "pages",
                "db_dir": "qf/db",
                "packs": ["core_platform"],
                "seed_profile": "warehouse",
            },
            "database": {"url": f"sqlite:///{db_path.as_posix()}"},
            "profiles": {
                "development": {"database_url": f"sqlite:///{db_path.as_posix()}"},
                "test": {"database_url": f"sqlite:///{test_db_path.as_posix()}"},
            },
        }
        _dump_yaml_file(target / "qf.project.yaml", config)
        (target / "instance").mkdir(parents=True, exist_ok=True)
        result = {"name": name, "path": str(target), "template": "warehouse_erp"}
    else:
        # healthcare example: scaffold a starter-like project pointing at healthcare packs.
        result = _scaffold_starter(target, name=name, force=args.force)
        cfg_path = target / "qf.project.yaml"
        cfg = _load_structured_file(cfg_path)
        cfg["template"] = "healthcare"
        cfg["runtime"]["packs"] = ["core_platform", "healthcare"]
        cfg["runtime"]["seed_profile"] = "healthcare"
        _dump_yaml_file(cfg_path, cfg)
        result["template"] = "healthcare"

    if args.json:
        _json_out({"ok": True, **result})
    else:
        print(f"Created {result['template']} project at {result['path']}")
        print("Next:")
        print(f"  cd {result['path']}")
        print("  qf validate")
        print("  qf db reset")
        print("  qf dev")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    # init current (or target) directory as a project.
    target = Path(args.path).resolve()
    name = args.name or target.name
    existing = _find_project_file(target)
    if existing and not args.force:
        raise CLIError(f"Project config already exists: {existing} (use --force to overwrite)")
    args2 = argparse.Namespace(path=str(target), name=name, template=args.template, force=True, json=args.json, project=str(target), profile=args.profile)
    return cmd_new(args2)


def _ensure_db_schema(project: dict[str, Any]) -> dict[str, Any]:
    from hms.services.qf_schema import ensure_schema, load_schema

    app = _app_for_project(project)
    with app.app_context():
        from hms.extensions import db

        result = ensure_schema(db.engine, load_schema())
        return result


def _seed_baseline(project: dict[str, Any]) -> None:
    """Seed minimal baseline data (roles, admin user, modules/menu defaults)."""
    app = _app_for_project(project)
    with app.app_context():
        from hms.extensions import db
        from hms.models import Role, User
        # Roles
        for name, desc, db_admin in [("Admin", "System administrator", True), ("User", "Standard user", False)]:
            role = Role.query.filter_by(name=name).first()
            if not role:
                db.session.add(Role(name=name, description=desc, is_db_admin=db_admin))
            elif name == "Admin" and not getattr(role, 'is_db_admin', False):
                role.is_db_admin = True
        db.session.commit()
        # Admin user
        from werkzeug.security import generate_password_hash
        admin = User.query.filter_by(username="admin").first()
        if not admin:
            admin = User(username="admin", email="admin@example.com",
                         first_name="Admin", last_name="User",
                         is_active=True,
                         password_hash=generate_password_hash("admin123"))
            db.session.add(admin)
            db.session.flush()
        admin_role = Role.query.filter_by(name="Admin").first()
        if admin_role and getattr(admin, 'role_id', None) != admin_role.id:
            admin.role_id = admin_role.id
        db.session.commit()
        # Sync QF pages/commands into the DB so /q routes can render.
        try:
            from hms.services.pages import sync_pages
            admin = User.query.filter_by(username="admin").first()
            sync_pages(actor_id=admin.id if admin else None)
            db.session.commit()
        except Exception:
            db.session.rollback()
        # Optional: run project's manage.py seed hooks if present? no.
        # Also try to load default modules/menu from package manage module when in repo mode.
        try:
            from manage import seed_data
            seed_data()
        except Exception:
            pass


def cmd_db(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    ensure_project_layout(project)
    action = args.action
    if action == "reset":
        # Remove sqlite DB file for a clean reset.
        url = project["database_url"]
        if url.startswith("sqlite:////"):
            db_path = Path("/" + url[len("sqlite:////"):])
            if db_path.exists():
                db_path.unlink()
        elif url.startswith("sqlite:///") and url != "sqlite:///:memory:":
            raw = url[len("sqlite:///"):]
            p = Path(raw)
            if not p.is_absolute():
                p = (project["project_dir"] / p).resolve()
            if p.exists():
                p.unlink()
        result = _ensure_db_schema(project)
        _seed_baseline(project)
        payload = {"ok": True, "action": "reset", "project": str(project["project_dir"]), "database_url": project["database_url"], "schema": result}
    elif action == "migrate":
        result = _schema_migrate_payload(project, apply=True)
        payload = {"ok": True, "action": "migrate", **result}
    elif action == "status":
        result = _schema_status_payload(project)
        payload = {"ok": True, "action": "status", **result}
    else:
        raise CLIError(f"Unknown db action: {action}")
    if args.json:
        _json_out(payload)
    else:
        print(f"OK: db {action} for {project['name']}")
        if action in ("reset",):
            print(f"  database: {project['database_url']}")
    return 0


def cmd_dev(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    ensure_project_layout(project)
    env = project_env(project)
    # Ensure DB is ready for convenience.
    if not args.no_migrate:
        try:
            _ensure_db_schema(project)
        except Exception as exc:
            _eprint(f"Warning: schema ensure failed ({exc}); continuing to dev server")
    host = args.host
    port = str(args.port)
    cmd = [sys.executable, "-m", "flask", "--app", "app:create_app()", "run", "--host", host, "--port", port]
    if args.debug:
        cmd.append("--debug")
    print(f"Starting QF dev server on http://{host}:{port} (project {project['name']})")
    return subprocess.call(cmd, cwd=str(project["project_dir"]), env=env)


def cmd_test(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    ensure_project_layout(project)
    env = project_env(project, extra={"FLASK_ENV": "testing"})
    # Prefer pytest if available and tests look like pytest tests; fallback to unittest.
    test_dir = project["project_dir"] / "tests"
    if not test_dir.exists():
        raise CLIError(f"No tests directory found: {test_dir}")
    if args.runner == "pytest":
        cmd = [sys.executable, "-m", "pytest", "-q"]
    elif args.runner == "unittest":
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"]
    else:
        # auto
        try:
            import pytest  # noqa: F401
            cmd = [sys.executable, "-m", "pytest", "-q"]
        except Exception:
            cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"]
    if args.k:
        if "pytest" in cmd:
            cmd += ["-k", args.k]
    proc = _run(cmd, cwd=project["project_dir"], env=env, capture=args.json)
    if args.json:
        _json_out({
            "ok": proc.returncode == 0,
            "action": "test",
            "returncode": proc.returncode,
            "command": cmd,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
        })
    else:
        if proc.returncode == 0:
            print("OK: tests passed")
        else:
            print(f"FAIL: tests exited {proc.returncode}")
    return proc.returncode


def _iter_project_yaml_files(project: dict[str, Any]):
    for root_name in ("app_dir", "pages_dir", "db_dir"):
        root = project[root_name]
        if root.exists():
            for p in sorted(root.rglob("*.yaml")):
                yield p
            for p in sorted(root.rglob("*.yml")):
                yield p
    for name in PROJECT_FILES:
        p = project["project_dir"] / name
        if p.exists():
            yield p


def cmd_lint(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    errors = []
    warnings = []
    files = list(_iter_project_yaml_files(project))
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except Exception as exc:
            errors.append(f"{path}: cannot read ({exc})")
            continue
        if "\t" in text:
            errors.append(f"{path}: contains tab characters")
        if text and not text.endswith("\n"):
            warnings.append(f"{path}: missing trailing newline")
        if yaml is not None:
            try:
                yaml.safe_load(text)
            except Exception as exc:
                errors.append(f"{path}: YAML parse error: {exc}")
    payload = {"ok": not errors, "files": len(files), "errors": errors, "warnings": warnings}
    if args.json:
        _json_out(payload)
    else:
        print(f"{'OK' if payload['ok'] else 'FAIL'}: lint checked {len(files)} YAML files")
        for w in warnings[:20]:
            print(f"WARN: {w}")
        for e in errors[:50]:
            print(f"ERROR: {e}")
    return 0 if payload["ok"] else 1


def cmd_fmt(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    if yaml is None:
        raise CLIError("PyYAML is required for fmt")
    changed = []
    errors = []
    files = list(_iter_project_yaml_files(project))
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
            data = yaml.safe_load(text)
        except Exception as exc:
            errors.append(f"{path}: {exc}")
            continue
        # Only format mapping/list YAML documents; skip empty.
        if data is None:
            continue
        new = yaml.safe_dump(data, sort_keys=False, allow_unicode=False)
        if not new.endswith("\n"):
            new += "\n"
        if new != text:
            changed.append(str(path))
            if not args.check:
                path.write_text(new, encoding="utf-8")
    ok = not errors and (not args.check or not changed)
    payload = {"ok": ok, "files": len(files), "changed": changed, "errors": errors, "check": args.check}
    if args.json:
        _json_out(payload)
    else:
        mode = "would format" if args.check else "formatted"
        print(f"{'OK' if ok else 'FAIL'}: {mode} {len(changed)} / {len(files)} files")
        for p in changed[:50]:
            print(f"  {p}")
        for e in errors[:50]:
            print(f"ERROR: {e}")
    return 0 if ok else 1


def cmd_build(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    out_dir = Path(args.out).resolve() if args.out else (project["project_dir"] / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    name = project["name"].replace(" ", "-").lower()
    archive_base = out_dir / f"{name}-bundle"
    # Create a clean export dir.
    staging = out_dir / f".{name}-staging"
    if staging.exists():
        shutil.rmtree(staging)
    ignore = shutil.ignore_patterns("instance", "__pycache__", "*.pyc", ".git", "dist", ".qf", "*.db")
    shutil.copytree(project["project_dir"], staging / name, ignore=ignore)
    archive = shutil.make_archive(str(archive_base), "gztar", root_dir=str(staging), base_dir=name)
    shutil.rmtree(staging, ignore_errors=True)
    payload = {"ok": True, "action": "build", "archive": archive, "project": str(project["project_dir"])}
    if args.json:
        _json_out(payload)
    else:
        print(f"OK: built {archive}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    # Alias for build.
    return cmd_build(args)


def _available_packs() -> list[dict[str, Any]]:
    packs_dir = _package_root() / "packs"
    results = []
    if not packs_dir.exists():
        return results
    for path in sorted(packs_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        results.append({"name": path.stem, "path": str(path)})
    for path in sorted(packs_dir.iterdir()):
        if path.is_dir() and (path / "__init__.py").exists():
            results.append({"name": path.name, "path": str(path), "type": "package"})
    return results


def cmd_pack(args: argparse.Namespace) -> int:
    action = args.action
    if action == "list":
        packs = _available_packs()
        payload = {"ok": True, "action": "pack.list", "packs": packs}
        if args.json:
            _json_out(payload)
        else:
            print(f"Packs ({len(packs)}):")
            for p in packs:
                print(f"  - {p['name']}: {p['path']}")
        return 0
    if action == "install":
        name = args.name
        if not name:
            raise CLIError("pack install requires a pack name")
        packs = {p["name"]: p for p in _available_packs()}
        if name not in packs:
            raise CLIError(f"Unknown pack {name!r}. Available: {', '.join(sorted(packs))}")
        project = _require_project(Path(args.project).resolve(), args.profile)
        # "Install" by recording in project config packs list.
        config_path = project["config_path"] or (project["project_dir"] / "qf.project.yaml")
        if config_path.exists():
            config = _load_structured_file(config_path)
        else:
            config = {"version": 1, "name": project["name"], "runtime": {}}
        runtime = config.setdefault("runtime", {})
        current = runtime.get("packs") or []
        if isinstance(current, str):
            current = [p.strip() for p in current.split(",") if p.strip()]
        if name not in current:
            current.append(name)
        runtime["packs"] = current
        _dump_yaml_file(config_path, config)
        payload = {"ok": True, "action": "pack.install", "name": name, "packs": current, "config": str(config_path)}
        if args.json:
            _json_out(payload)
        else:
            print(f"OK: installed pack {name} into {config_path}")
        return 0
    raise CLIError(f"Unknown pack action: {action}")


def cmd_deploy(args: argparse.Namespace) -> int:
    project = _require_project(Path(args.project).resolve(), args.profile)
    config_path = project["config_path"]
    config = _load_structured_file(config_path) if config_path and config_path.exists() else {}
    deploy_cfg = (config.get("deploy") or {})
    adapter = args.adapter or deploy_cfg.get("adapter") or "command"
    plan = {
        "ok": True,
        "action": "deploy",
        "adapter": adapter,
        "project": str(project["project_dir"]),
        "database_url": project["database_url"],
    }
    if adapter == "command":
        command = args.command or deploy_cfg.get("command")
        if not command:
            plan["ok"] = False
            plan["error"] = "No deploy command configured. Set deploy.command in qf.project.yaml or pass --command."
            if args.json:
                _json_out(plan)
            else:
                print("FAIL: " + plan["error"])
            return 1
        plan["command"] = command
        if args.dry_run:
            plan["dry_run"] = True
            if args.json:
                _json_out(plan)
            else:
                print(f"DRY RUN: would execute: {command}")
            return 0
        env = project_env(project)
        proc = subprocess.run(command, shell=True, cwd=str(project["project_dir"]), env=env, text=True)
        plan["returncode"] = proc.returncode
        plan["ok"] = proc.returncode == 0
        if args.json:
            _json_out(plan)
        else:
            print(("OK" if plan["ok"] else "FAIL") + f": deploy command exited {proc.returncode}")
        return proc.returncode
    if adapter == "docker":
        # Emit a docker-compose based plan; don't require docker.
        plan["command"] = "docker compose up -d --build"
        if args.dry_run:
            plan["dry_run"] = True
        if args.json:
            _json_out(plan)
        else:
            if args.dry_run:
                print("DRY RUN: docker compose up -d --build")
            else:
                print("Docker adapter: run `docker compose up -d --build` in the project (not executed automatically).")
        return 0
    plan["ok"] = False
    plan["error"] = f"Unknown deploy adapter: {adapter}"
    if args.json:
        _json_out(plan)
    else:
        print("FAIL: " + plan["error"])
    return 1


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", default=argparse.SUPPRESS, help="Project directory (default: cwd)")
    common.add_argument("--profile", default=argparse.SUPPRESS, help="Project profile (default: development)")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit machine-readable JSON output")

    p = argparse.ArgumentParser(prog="qf", description="QF developer CLI")
    p.add_argument("--version", action="version", version=f"qf {VERSION}")
    p.add_argument("--project", default=os.environ.get("QF_PROJECT_DIR", "."), help="Project directory (default: cwd)")
    p.add_argument("--profile", default=os.environ.get("QF_PROFILE", DEFAULT_PROFILE), help="Project profile (default: development)")
    p.add_argument("--json", action="store_true", default=False, help="Emit machine-readable JSON output")
    sub = p.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="Create a new QF project", parents=[common])
    p_new.add_argument("path", help="Project directory/name")
    p_new.add_argument("--name", help="Project display name")
    p_new.add_argument("--template", default="starter", choices=list(STARTER_TEMPLATES))
    p_new.add_argument("--force", action="store_true")
    p_new.set_defaults(func=cmd_new)

    p_init = sub.add_parser("init", help="Initialize a QF project in a directory", parents=[common])
    p_init.add_argument("path", nargs="?", default=".")
    p_init.add_argument("--name")
    p_init.add_argument("--template", default="starter", choices=list(STARTER_TEMPLATES))
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_dev = sub.add_parser("dev", help="Run development server", parents=[common])
    p_dev.add_argument("--host", default="127.0.0.1")
    p_dev.add_argument("--port", type=int, default=5000)
    p_dev.add_argument("--debug", action="store_true")
    p_dev.add_argument("--no-migrate", action="store_true")
    p_dev.set_defaults(func=cmd_dev)

    p_validate = sub.add_parser("validate", help="Validate project YAML/DSL/refs/build", parents=[common])
    p_validate.set_defaults(func=cmd_validate)

    p_lint = sub.add_parser("lint", help="Lint project YAML files", parents=[common])
    p_lint.set_defaults(func=cmd_lint)

    p_fmt = sub.add_parser("fmt", help="Format project YAML files", parents=[common])
    p_fmt.add_argument("--check", action="store_true", help="Do not write changes; exit non-zero if formatting needed")
    p_fmt.set_defaults(func=cmd_fmt)

    p_test = sub.add_parser("test", help="Run project tests", parents=[common])
    p_test.add_argument("--runner", choices=["auto", "pytest", "unittest"], default="auto")
    p_test.add_argument("-k", help="Pytest -k expression")
    p_test.set_defaults(func=cmd_test)

    p_build = sub.add_parser("build", help="Build/export an app bundle", parents=[common])
    p_build.add_argument("--out", help="Output directory (default: <project>/dist)")
    p_build.set_defaults(func=cmd_build)

    p_export = sub.add_parser("export", help="Export an app bundle (alias of build)", parents=[common])
    p_export.add_argument("--out", help="Output directory (default: <project>/dist)")
    p_export.set_defaults(func=cmd_export)

    p_db = sub.add_parser("db", help="Database operations", parents=[common])
    p_db.add_argument("action", choices=["reset", "migrate", "status"])
    p_db.set_defaults(func=cmd_db)

    p_pack = sub.add_parser("pack", help="Pack operations", parents=[common])
    p_pack.add_argument("action", choices=["list", "install"])
    p_pack.add_argument("name", nargs="?")
    p_pack.set_defaults(func=cmd_pack)

    p_deploy = sub.add_parser("deploy", help="Deploy project (adapter/configurable)", parents=[common])
    p_deploy.add_argument("--adapter", choices=["command", "docker"], default=None)
    p_deploy.add_argument("--command", help="Deploy command (for command adapter)")
    p_deploy.add_argument("--dry-run", action="store_true")
    p_deploy.set_defaults(func=cmd_deploy)

    p_doctor = sub.add_parser("doctor", help="Check local environment and project", parents=[common])
    p_doctor.set_defaults(func=cmd_doctor)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except CLIError as exc:
        if getattr(args, "json", False):
            _json_out({"ok": False, "error": str(exc)})
        else:
            _eprint(f"Error: {exc}")
        return 2
    except KeyboardInterrupt:
        _eprint("Interrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
