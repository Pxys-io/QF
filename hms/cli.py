"""QF command-line interface.

Provides project scaffolding, validation, dev server, tests, build/export,
pack management and deployment helpers for QF projects.

The CLI is intentionally dependency-light (argparse only) so it works in
minimal environments. Commands emit JSON when --json is passed and use
stable exit codes (0 success, 1 failure, 2 usage/config error).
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

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


def _version() -> str:
    try:
        from hms._version import __version__
        return __version__
    except Exception:
        return "0.0.0"


def _emit(data: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    else:
        for key, value in data.items():
            if key == "ok":
                continue
            if isinstance(value, (list, dict)):
                print(f"{key}: {json.dumps(value, default=str)}")
            else:
                print(f"{key}: {value}")


def _ok(msg: str, *, as_json: bool, **extra: Any) -> int:
    payload = {"ok": True, "message": msg, **extra}
    _emit(payload, as_json=as_json)
    return EXIT_OK


def _fail(msg: str, *, as_json: bool, code: int = EXIT_FAIL, **extra: Any) -> int:
    payload = {"ok": False, "error": msg, **extra}
    _emit(payload, as_json=as_json)
    return code


def _find_project_root(start: str | Path | None = None) -> Path:
    path = Path(start or os.getcwd()).resolve()
    for candidate in [path, *path.parents]:
        if (candidate / "qf.project.yaml").is_file():
            return candidate
        if (candidate / "qf" / "app.yaml").is_file() and (candidate / "pages").is_dir():
            return candidate
        # repo root / installed source checkout
        if (candidate / "manage.py").is_file() and (candidate / "hms").is_dir() and (candidate / "qf" / "app.yaml").is_file():
            return candidate
    # convenience: if cwd is not a project, accept a single obvious child project
    children = []
    if path.is_dir():
        for child in sorted(path.iterdir()):
            if not child.is_dir():
                continue
            if (child / "qf.project.yaml").is_file() or ((child / "qf" / "app.yaml").is_file() and (child / "pages").is_dir()):
                children.append(child)
    if len(children) == 1:
        return children[0]
    return path


def _load_project_config(root: Path) -> dict[str, Any]:
    config_path = root / "qf.project.yaml"
    data: dict[str, Any] = {}
    if config_path.is_file():
        import yaml
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            data = loaded
    data.setdefault("name", root.name)
    data.setdefault("qf_dir", "qf")
    data.setdefault("pages_dir", "pages")
    data.setdefault("database_url", f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}")
    data.setdefault("packs", "core_platform")
    data.setdefault("seed_profile", "")
    data.setdefault("tests_dir", "tests")
    return data


def _project_env(root: Path, config: dict[str, Any], *, database_url: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    qf_dir = (root / str(config.get("qf_dir", "qf"))).resolve()
    pages_dir = (root / str(config.get("pages_dir", "pages"))).resolve()
    db_dir = qf_dir / "db"
    env["QF_APP_DIR"] = str(qf_dir)
    env["QF_DB_DIR"] = str(db_dir)
    env["QF_DB_MANIFEST"] = str(db_dir / "manifest.yaml")
    env["QF_PAGES_DIR"] = str(pages_dir)
    env["QF_PACKS"] = str(config.get("packs", "core_platform"))
    if config.get("seed_profile"):
        env["QF_SEED_PROFILE"] = str(config["seed_profile"])
    env["DATABASE_URL"] = database_url or str(config.get("database_url") or f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}")
    # Ensure the project and the runtime package are importable.
    repo_root = Path(__file__).resolve().parents[1]
    python_path = [str(root), str(repo_root)]
    existing = env.get("PYTHONPATH")
    if existing:
        python_path.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(python_path)
    return env

def _iter_yaml_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for base in [root / "qf", root / "pages"]:
        if base.is_dir():
            files.extend(sorted(base.rglob("*.yaml")))
            files.extend(sorted(base.rglob("*.yml")))
    # de-dupe
    seen: set[Path] = set()
    out: list[Path] = []
    for path in files:
        if path not in seen:
            seen.add(path)
            out.append(path)
    return out


def _load_yaml(path: Path) -> Any:
    import yaml
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _collect_project_symbols(root: Path, config: dict[str, Any]) -> tuple[set[str], set[str], list[str]]:
    """Collect query/command names and static issues from pages/_*.yaml and pages."""
    pages_dir = (root / str(config.get("pages_dir", "pages"))).resolve()
    queries: set[str] = set()
    commands: set[str] = set()
    errors: list[str] = []
    if not pages_dir.is_dir():
        return queries, commands, [f"pages directory missing: {pages_dir}"]
    for path in sorted(pages_dir.glob("*.yaml")):
        try:
            data = _load_yaml(path) or {}
        except Exception as exc:
            errors.append(f"{path.relative_to(root)}: YAML parse error: {exc}")
            continue
        if not isinstance(data, dict):
            continue
        # shared/global fragments
        if path.name.startswith("_"):
            if isinstance(data.get("queries"), dict):
                queries.update(str(k) for k in data["queries"].keys())
            if isinstance(data.get("commands"), dict):
                commands.update(str(k) for k in data["commands"].keys())
        # page defs also may declare local queries/commands
        if isinstance(data.get("queries"), dict):
            queries.update(str(k) for k in data["queries"].keys())
        if isinstance(data.get("commands"), dict):
            commands.update(str(k) for k in data["commands"].keys())
        if isinstance(data.get("actions"), dict):
            for action_name, action in data["actions"].items():
                if isinstance(action, dict):
                    cmd = action.get("command")
                    if cmd:
                        commands.add(str(cmd))
    return queries, commands, errors


def _validate_project(root: Path, config: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    checked: list[str] = []

    qf_dir = (root / str(config.get("qf_dir", "qf"))).resolve()
    pages_dir = (root / str(config.get("pages_dir", "pages"))).resolve()

    # YAML parse check
    for path in _iter_yaml_files(root):
        rel = str(path.relative_to(root))
        try:
            data = _load_yaml(path)
        except Exception as exc:
            errors.append(f"{rel}: YAML parse error: {exc}")
            continue
        checked.append(rel)
        if data is None:
            warnings.append(f"{rel}: empty YAML document")

    # required structure
    app_yaml = qf_dir / "app.yaml"
    nav_yaml = qf_dir / "navigation.yaml"
    manifest = qf_dir / "db" / "manifest.yaml"
    for required in [app_yaml, nav_yaml, manifest]:
        if not required.is_file():
            errors.append(f"missing required file: {required.relative_to(root)}")

    # manifest sanity
    if manifest.is_file():
        try:
            m = _load_yaml(manifest) or {}
            if not isinstance(m, dict):
                errors.append("qf/db/manifest.yaml: manifest must be a mapping")
            else:
                # Support both formats: packs-based (current) and top-level lists.
                if "packs" in m:
                    packs = m.get("packs") or {}
                    if not isinstance(packs, dict):
                        errors.append("qf/db/manifest.yaml: 'packs' must be a mapping")
                    else:
                        for pack_name, pack in packs.items():
                            if not isinstance(pack, dict):
                                errors.append(f"qf/db/manifest.yaml: pack {pack_name!r} must be a mapping")
                                continue
                            for section in ("tables", "relations"):
                                for item in (pack.get(section) or []):
                                    if isinstance(item, str):
                                        p = qf_dir / "db" / section / item
                                        if not p.is_file():
                                            errors.append(f"qf/db/manifest.yaml: referenced file missing: qf/db/{section}/{item}")
                            perms = pack.get("permissions") or {}
                            if isinstance(perms, dict):
                                for section, items in perms.items():
                                    for item in (items or []):
                                        if isinstance(item, str):
                                            p = qf_dir / "db" / "permissions" / item
                                            if not p.is_file():
                                                errors.append(f"qf/db/manifest.yaml: referenced file missing: qf/db/permissions/{item}")
                else:
                    for section in ("tables", "relations", "permissions"):
                        val = m.get(section)
                        if val is None:
                            warnings.append(f"qf/db/manifest.yaml: missing '{section}' section")
                        elif not isinstance(val, list):
                            errors.append(f"qf/db/manifest.yaml: '{section}' must be a list")
                        else:
                            for item in val:
                                if isinstance(item, str):
                                    p = qf_dir / "db" / item
                                    if not p.is_file():
                                        errors.append(f"qf/db/manifest.yaml: referenced file missing: qf/db/{item}")
        except Exception as exc:
            errors.append(f"qf/db/manifest.yaml: {exc}")

    # pages validation
    known_queries, known_commands, sym_errors = _collect_project_symbols(root, config)
    errors.extend(sym_errors)

    # load built-in known names from runtime if available
    try:
        from hms.services.pages import QUERIES as BUILTIN_QUERIES, COMMANDS as BUILTIN_COMMANDS
        known_queries |= set(BUILTIN_QUERIES.keys())
        known_commands |= set(BUILTIN_COMMANDS.keys())
    except Exception:
        # allow validation without full runtime deps when checking structure
        pass

    page_files = sorted(pages_dir.glob("*.yaml")) if pages_dir.is_dir() else []
    # collect shared widgets from _shared.yaml fragments
    shared_widgets: dict[str, Any] = {}
    for path in page_files:
        if path.name.startswith("_"):
            try:
                data = _load_yaml(path) or {}
            except Exception:
                continue
            if isinstance(data, dict) and isinstance(data.get("widgets"), dict):
                shared_widgets.update(data["widgets"])

    page_keys: set[str] = set()
    for path in page_files:
        rel = str(path.relative_to(root))
        try:
            data = _load_yaml(path) or {}
        except Exception:
            continue
        if not isinstance(data, dict):
            errors.append(f"{rel}: page document must be a mapping")
            continue
        if path.name.startswith("_"):
            # shared fragment: validate lightweightly
            if "widgets" in data and not isinstance(data.get("widgets"), dict):
                errors.append(f"{rel}: widgets must be a map")
            continue
        # full page
        key = data.get("key")
        if not key:
            errors.append(f"{rel}: missing 'key'")
        elif key in page_keys:
            errors.append(f"{rel}: duplicate page key {key!r}")
        else:
            page_keys.add(str(key))

        # local symbols
        local_queries = set(known_queries)
        local_commands = set(known_commands)
        if isinstance(data.get("queries"), dict):
            local_queries |= set(data["queries"].keys())
        if isinstance(data.get("commands"), dict):
            local_commands |= set(data["commands"].keys())
        if isinstance(data.get("actions"), dict):
            for action in data["actions"].values():
                if isinstance(action, dict) and action.get("command"):
                    local_commands.add(str(action["command"]))

        try:
            from hms.services.pages import validate_page
            validation_data = dict(data)
            # merge shared widgets so refs resolve
            merged_widgets = dict(shared_widgets)
            if isinstance(data.get('widgets'), dict):
                merged_widgets.update(data['widgets'])
            validation_data['widgets'] = merged_widgets
            validate_page(validation_data, extra_queries=local_queries, extra_commands=local_commands)
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
            continue

        # extra ref checks: view query/action refs
        views = data.get("views") or {}
        actions = data.get("actions") or {}
        if isinstance(views, dict):
            for vname, view in views.items():
                if not isinstance(view, dict):
                    errors.append(f"{rel}: view {vname!r} must be a mapping")
                    continue
                q = view.get("query")
                if q and q not in local_queries:
                    # some views use inline/implicit names; warn not fail
                    warnings.append(f"{rel}: view {vname!r} references query {q!r} not found in project/runtime")
                action = view.get("action")
                if action and action not in actions:
                    errors.append(f"{rel}: view {vname!r} references unknown action {action!r}")
                for w in (view.get("widgets") or []):
                    if isinstance(w, str):
                        # name ref, checked below loosely
                        pass
                    elif isinstance(w, dict):
                        wq = w.get("query")
                        if wq and wq not in local_queries:
                            warnings.append(f"{rel}: view {vname!r} widget references query {wq!r} not found in project/runtime")
        if isinstance(actions, dict):
            for aname, action in actions.items():
                if not isinstance(action, dict):
                    errors.append(f"{rel}: action {aname!r} must be a mapping")
                    continue
                cmd = action.get("command")
                if cmd and cmd not in local_commands:
                    warnings.append(f"{rel}: action {aname!r} references command {cmd!r} not found in project/runtime")

        # tab view refs
        page = data.get("page") or {}
        for tab in (page.get("tabs") or []):
            if isinstance(tab, dict):
                view_name = tab.get("view")
                if view_name and isinstance(views, dict) and view_name not in views:
                    errors.append(f"{rel}: tab {tab.get('key')!r} references unknown view {view_name!r}")

    # navigation refs
    if nav_yaml.is_file():
        try:
            nav = _load_yaml(nav_yaml) or {}
            nav = nav.get("navigation") or nav
            groups = nav.get("groups") or [] if isinstance(nav, dict) else []
            for group in groups:
                for item in (group.get("items") or []):
                    if isinstance(item, dict):
                        page = item.get("page")
                        if page and page_keys and page not in page_keys:
                            # may be provided by runtime/builtin; warn
                            warnings.append(f"qf/navigation.yaml: references page {page!r} not found in project pages")
        except Exception as exc:
            errors.append(f"qf/navigation.yaml: {exc}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "checked_files": len(checked),
        "pages": len(page_keys),
        "queries": len(known_queries),
        "commands": len(known_commands),
    }

def cmd_new(args: argparse.Namespace) -> int:
    name = args.name
    template = args.template
    target = Path(args.path or ".").resolve() / name
    if target.exists() and any(target.iterdir()):
        return _fail(f"target directory is not empty: {target}", as_json=args.json, code=EXIT_USAGE)
    target.mkdir(parents=True, exist_ok=True)
    try:
        _scaffold_project(target, name=name, template=template)
    except Exception as exc:
        return _fail(f"scaffold failed: {exc}", as_json=args.json)
    return _ok(f"created QF project at {target}", as_json=args.json, project=str(target), template=template)


def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.path or ".").resolve()
    if (root / "qf.project.yaml").exists():
        return _fail(f"project already initialized: {root}", as_json=args.json, code=EXIT_USAGE)
    # scaffold into current dir (non-destructive: only create missing)
    _scaffold_project(root, name=args.name or root.name, template=args.template, force=False)
    return _ok(f"initialized QF project in {root}", as_json=args.json, project=str(root), template=args.template)


def cmd_validate(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    result = _validate_project(root, config)
    result["project"] = str(root)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        status = "OK" if result["ok"] else "FAILED"
        print(f"{status} qf validate: {result['checked_files']} files checked, {result['pages']} pages")
        for warning in result["warnings"]:
            print(f"WARN: {warning}")
        for error in result["errors"]:
            print(f"ERROR: {error}")
    return EXIT_OK if result["ok"] else EXIT_FAIL


def cmd_lint(args: argparse.Namespace) -> int:
    # lint = validate + basic hygiene checks
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    result = _validate_project(root, config)
    # extra lint: tabs/keys naming, missing descriptions
    pages_dir = (root / str(config.get("pages_dir", "pages"))).resolve()
    for path in sorted(pages_dir.glob("*.yaml")) if pages_dir.is_dir() else []:
        if path.name.startswith("_"):
            continue
        try:
            data = _load_yaml(path) or {}
        except Exception:
            continue
        if isinstance(data, dict):
            if not data.get("description"):
                result["warnings"].append(f"{path.relative_to(root)}: missing description")
            if not data.get("version"):
                result["warnings"].append(f"{path.relative_to(root)}: missing version")
    result["ok"] = len(result["errors"]) == 0
    result["project"] = str(root)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        status = "OK" if result["ok"] else "FAILED"
        print(f"{status} qf lint: {len(result['errors'])} errors, {len(result['warnings'])} warnings")
        for warning in result["warnings"]:
            print(f"WARN: {warning}")
        for error in result["errors"]:
            print(f"ERROR: {error}")
    return EXIT_OK if result["ok"] else EXIT_FAIL


def cmd_fmt(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    changed: list[str] = []
    errors: list[str] = []
    try:
        import yaml
    except Exception as exc:
        return _fail(f"PyYAML required for fmt: {exc}", as_json=args.json)

    for path in _iter_yaml_files(root):
        rel = str(path.relative_to(root))
        try:
            original = path.read_text(encoding="utf-8")
            data = yaml.safe_load(original)
            formatted = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
            if formatted != original:
                if not args.check:
                    path.write_text(formatted, encoding="utf-8")
                changed.append(rel)
        except Exception as exc:
            errors.append(f"{rel}: {exc}")

    ok = len(errors) == 0 and (not args.check or len(changed) == 0)
    payload = {"ok": ok, "changed": changed, "errors": errors, "check": bool(args.check), "project": str(root)}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        mode = "would format" if args.check else "formatted"
        print(f"{'OK' if ok else 'FAILED'} qf fmt: {len(changed)} files {mode}, {len(errors)} errors")
        for name in changed:
            print(f"  {mode}: {name}")
        for err in errors:
            print(f"  ERROR: {err}")
    return EXIT_OK if ok else EXIT_FAIL


def _run(cmd: list[str], *, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, cwd=str(cwd), text=True, capture_output=True)


def cmd_test(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    db_url = args.database_url or f"sqlite:///{Path(tempfile.mkdtemp(prefix='qf-test-')) / 'test.db'}"
    env = _project_env(root, config, database_url=db_url)
    # ensure instance dir exists
    if db_url.startswith("sqlite:///"):
        db_path = Path(db_url.replace("sqlite:///", "", 1))
        db_path.parent.mkdir(parents=True, exist_ok=True)

    # reset db first
    reset = _run([sys.executable, "-c", _BOOTSTRAP_CODE], env=env, cwd=root)
    if reset.returncode != 0:
        payload = {"ok": False, "error": "db reset failed", "stdout": reset.stdout[-2000:], "stderr": reset.stderr[-2000:]}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print("FAILED qf test: db reset failed")
            if reset.stdout:
                print(reset.stdout[-2000:])
            if reset.stderr:
                print(reset.stderr[-2000:])
        return EXIT_FAIL

    tests_dir = (root / str(config.get("tests_dir", "tests")))
    test_files: list[Path] = []
    if args.path:
        p = Path(args.path)
        test_files = [p if p.is_absolute() else (root / p)]
    elif tests_dir.is_dir():
        test_files = sorted(tests_dir.glob("test_*.py")) + sorted(tests_dir.glob("*_test.py")) + sorted(tests_dir.glob("smoke*.py"))
        # also allow a single tests/smoke.py
        if not test_files:
            test_files = sorted(tests_dir.glob("*.py"))
        # de-dupe while preserving order
        seen = set()
        deduped = []
        for p in test_files:
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                deduped.append(p)
        test_files = deduped

    if not test_files:
        return _fail("no tests found (expected tests/test_*.py or tests/smoke.py)", as_json=args.json, code=EXIT_USAGE, project=str(root))

    results = []
    all_ok = True
    for test_file in test_files:
        proc = _run([sys.executable, str(test_file)], env=env, cwd=root)
        ok = proc.returncode == 0
        all_ok = all_ok and ok
        results.append({
            "test": str(test_file.relative_to(root)) if test_file.is_absolute() else str(test_file),
            "ok": ok,
            "returncode": proc.returncode,
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-4000:],
        })
        if not args.json:
            status = "PASS" if ok else "FAIL"
            print(f"{status} {test_file.name}")
            if not ok:
                if proc.stdout:
                    print(proc.stdout[-2000:])
                if proc.stderr:
                    print(proc.stderr[-2000:])

    payload = {"ok": all_ok, "project": str(root), "database_url": db_url, "results": results}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(f"{'OK' if all_ok else 'FAILED'} qf test: {sum(1 for r in results if r['ok'])}/{len(results)} passed")
    return EXIT_OK if all_ok else EXIT_FAIL

_BOOTSTRAP_CODE = r'''
import os
from hms import create_app
from hms.extensions import db
from hms.services.qf_schema import auto_migrate
app = create_app(auto_migrate=False)
with app.app_context():
    # drop all
    db.drop_all()
    try:
        if db.engine.dialect.name == "sqlite":
            db.session.execute(db.text("DROP TABLE IF EXISTS alembic_version"))
            db.session.commit()
    except Exception:
        db.session.rollback()
    auto_migrate(db.engine)

    # seed baseline (prefer manage.py when available, else minimal)
    seeded = False
    try:
        from manage import (seed_roles, seed_admin, seed_modules, seed_menu, seed_quick_actions,
                            seed_clinics, seed_blood_catalog, seed_financial_catalogs,
                            seed_system_settings, seed_metadata)
        seed_roles(); seed_admin(); seed_modules(); seed_menu(); seed_quick_actions()
        seed_clinics(); seed_blood_catalog(); seed_financial_catalogs(); seed_system_settings(); seed_metadata()
        seeded = True
    except Exception:
        pass
    if not seeded:
        from hms.models import Role, User
        from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS, DB_ADMIN_ROLES
        from werkzeug.security import generate_password_hash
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
        if admin_role:
            user = User.query.filter_by(username='admin').first()
            if not user:
                user = User(username='admin', email='admin@healthos.local',
                            password_hash=generate_password_hash('admin123'),
                            first_name='System', last_name='Administrator',
                            employee_id='EMP-0001', role_id=admin_role.id, active=True)
                db.session.add(user)
            else:
                user.password_hash = generate_password_hash('admin123')
                user.active = True
                user.role_id = admin_role.id
            db.session.commit()
    # sync QF pages from the project into DB
    try:
        from hms.models import User
        from hms.services.pages import sync_pages
        admin = User.query.filter_by(username='admin').first()
        sync_pages(actor_id=admin.id if admin else None)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        print(f'WARN: page sync skipped: {exc}')
    print("RESET_OK")
'''


def cmd_db(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    db_url = args.database_url or str(config.get("database_url") or f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}")
    env = _project_env(root, config, database_url=db_url)
    action = args.action

    if action == "reset":
        # destructive reset: drop all tables, re-apply schema, seed
        proc = _run([sys.executable, "-c", _BOOTSTRAP_CODE], env=env, cwd=root)
    elif action == "migrate":
        code = (
            "from hms import create_app\n"
            "from hms.extensions import db\n"
            "from hms.services.qf_schema import auto_migrate\n"
            "app=create_app(auto_migrate=False)\n"
            "with app.app_context():\n"
            "    result = auto_migrate(db.engine)\n"
            "    print('MIGRATE_OK')\n"
            "    print(result)\n"
        )
        proc = _run([sys.executable, "-c", code], env=env, cwd=root)
    elif action == "status":
        code = (
            "from hms import create_app\n"
            "from hms.extensions import db\n"
            "from hms.services.qf_schema import schema_status\n"
            "app=create_app(auto_migrate=False)\n"
            "with app.app_context():\n"
            "    s = schema_status(db.engine)\n"
            "    import json; print(json.dumps(s, default=str))\n"
        )
        proc = _run([sys.executable, "-c", code], env=env, cwd=root)
    else:
        return _fail(f"unknown db action: {action}", as_json=args.json, code=EXIT_USAGE)

    ok = proc.returncode == 0
    payload = {"ok": ok, "action": action, "database_url": db_url, "stdout": proc.stdout.strip()[-4000:], "stderr": proc.stderr.strip()[-4000:]}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(f"{'OK' if ok else 'FAILED'} qf db {action}")
        if proc.stdout.strip():
            print(proc.stdout.strip()[-2000:])
        if proc.stderr.strip():
            print(proc.stderr.strip()[-2000:])
    return EXIT_OK if ok else EXIT_FAIL


def cmd_dev(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    db_url = args.database_url or str(config.get("database_url") or f"sqlite:///{(root / 'instance' / 'app.db').as_posix()}")
    env = _project_env(root, config, database_url=db_url)
    host = args.host or "127.0.0.1"
    port = str(args.port or 5000)
    debug = "1" if args.debug else "0"
    env["FLASK_DEBUG"] = debug
    env["HOST"] = host
    env["PORT"] = port
    if args.json:
        print(json.dumps({"ok": True, "action": "dev", "host": host, "port": port, "database_url": db_url, "project": str(root)}))
    else:
        print(f"Starting QF dev server on http://{host}:{port} (project {root})")
    cmd = [sys.executable, "-c",
           "from hms import create_app; app=create_app(); "
           f"app.run(host={host!r}, port={int(port)}, debug={debug=='1'})"]
    return subprocess.call(cmd, env=env, cwd=str(root))


def cmd_build(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    out_dir = Path(args.output or (root / "dist")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.name or root.name
    archive_base = out_dir / f"{name}-qf-bundle"
    # include qf/, pages/, qf.project.yaml, README, tests, examples config
    staging = Path(tempfile.mkdtemp(prefix="qf-build-")) / name
    staging.mkdir(parents=True, exist_ok=True)
    for item in ["qf", "pages", "qf.project.yaml", "README.md", "tests", "run.sh", "config.toml", ".env.example"]:
        src = root / item
        if src.is_dir():
            shutil.copytree(src, staging / item)
        elif src.is_file():
            shutil.copy2(src, staging / item)
    fmt = "zip" if args.format == "zip" else "gztar"
    archive = shutil.make_archive(str(archive_base), fmt, root_dir=str(staging.parent), base_dir=name)
    payload = {"ok": True, "archive": archive, "project": str(root), "format": fmt}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"OK qf build: {archive}")
    return EXIT_OK


def cmd_pack(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    action = args.action
    packs_dir = (root / "packs").resolve()
    if action == "list":
        packs = []
        if packs_dir.is_dir():
            for p in sorted(packs_dir.glob("*.yaml")):
                try:
                    data = _load_yaml(p) or {}
                except Exception:
                    data = {}
                packs.append({
                    "name": p.stem,
                    "file": str(p.relative_to(root)),
                    "version": (data.get("version") if isinstance(data, dict) else None),
                    "description": (data.get("description") if isinstance(data, dict) else None),
                })
        # also list known packs from runtime
        runtime_packs = Path(__file__).resolve().parents[1] / "packs"
        if runtime_packs.is_dir() and runtime_packs != packs_dir:
            seen = {p["name"] for p in packs}
            for p in sorted(runtime_packs.glob("*.yaml")):
                if p.stem in seen:
                    continue
                try:
                    data = _load_yaml(p) or {}
                except Exception:
                    data = {}
                packs.append({"name": p.stem, "file": str(p), "version": (data.get("version") if isinstance(data, dict) else None),
                              "description": (data.get("description") if isinstance(data, dict) else None), "builtin": True})
        payload = {"ok": True, "packs": packs}
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            print(f"OK qf pack list: {len(packs)} pack(s)")
            for p in packs:
                origin = " (builtin)" if p.get("builtin") else ""
                print(f"  - {p['name']}{origin}: {p.get('description') or ''}")
        return EXIT_OK

    if action == "install":
        source = Path(args.source).resolve() if args.source else None
        if not source or not source.is_file():
            return _fail(f"pack source not found: {args.source}", as_json=args.json, code=EXIT_USAGE)
        packs_dir.mkdir(parents=True, exist_ok=True)
        dest = packs_dir / source.name
        shutil.copy2(source, dest)
        return _ok(f"installed pack {dest.name}", as_json=args.json, dest=str(dest))

    return _fail(f"unknown pack action: {action}", as_json=args.json, code=EXIT_USAGE)

def cmd_doctor(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    checks = []

    def check(name: str, ok: bool, detail: str = "", fix: str = ""):
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": fix})

    check("python", sys.version_info >= (3, 11), detail=sys.version.split()[0], fix="Install Python 3.11+")
    # deps
    for mod in ["flask", "yaml", "sqlalchemy", "flask_login", "flask_migrate"]:
        try:
            __import__(mod)
            check(f"dep:{mod}", True, detail="importable")
        except Exception as exc:
            check(f"dep:{mod}", False, detail=str(exc), fix="pip install -e .")
    # project structure
    qf_dir = root / str(config.get("qf_dir", "qf"))
    pages_dir = root / str(config.get("pages_dir", "pages"))
    check("project:qf_dir", qf_dir.is_dir(), detail=str(qf_dir))
    check("project:pages_dir", pages_dir.is_dir(), detail=str(pages_dir))
    check("project:app.yaml", (qf_dir / "app.yaml").is_file(), detail=str(qf_dir / "app.yaml"))
    check("project:navigation.yaml", (qf_dir / "navigation.yaml").is_file(), detail=str(qf_dir / "navigation.yaml"))
    check("project:manifest", (qf_dir / "db" / "manifest.yaml").is_file(), detail=str(qf_dir / "db" / "manifest.yaml"))
    # validation
    result = _validate_project(root, config)
    check("validate", result["ok"], detail=f"{len(result['errors'])} errors, {len(result['warnings'])} warnings")

    # db
    db_url = str(config.get("database_url") or "")
    check("config:database_url", bool(db_url), detail=db_url or "(not set)", fix="Set database_url in qf.project.yaml or DATABASE_URL")

    # qf cli
    check("qf:version", True, detail=_version())

    ok = all(c["ok"] for c in checks)
    payload = {"ok": ok, "project": str(root), "checks": checks}
    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(f"{'OK' if ok else 'ISSUES'} qf doctor ({sum(1 for c in checks if c['ok'])}/{len(checks)} checks passed)")
        for c in checks:
            mark = "PASS" if c["ok"] else "FAIL"
            line = f"  [{mark}] {c['name']}: {c['detail']}"
            if not c["ok"] and c.get("fix"):
                line += f"  (fix: {c['fix']})"
            print(line)
    return EXIT_OK if ok else EXIT_FAIL


def cmd_deploy(args: argparse.Namespace) -> int:
    root = _find_project_root(args.project)
    config = _load_project_config(root)
    adapter = args.adapter or (config.get("deploy") or {}).get("adapter") or "docker"
    deploy_cfg = config.get("deploy") or {}

    if adapter == "docker":
        compose = root / "docker-compose.yml"
        dockerfile = root / "Dockerfile"
        if not dockerfile.is_file() and not compose.is_file():
            # generate a minimal dockerfile
            dockerfile.write_text(
                "FROM python:3.12-slim\n"
                "WORKDIR /app\n"
                "COPY . /app\n"
                "RUN pip install --no-cache-dir -e .\n"
                "ENV HOST=0.0.0.0 PORT=8000\n"
                "CMD [\"qf\", \"dev\", \"--host\", \"0.0.0.0\", \"--port\", \"8000\"]\n",
                encoding="utf-8",
            )
        cmd = deploy_cfg.get("command") or "docker compose up --build -d"
        payload = {"ok": True, "adapter": adapter, "command": cmd, "project": str(root)}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"OK qf deploy ({adapter}): {cmd}")
            print("  (run the command above in your deployment environment)")
        return EXIT_OK

    if adapter == "gunicorn":
        bind = args.bind or deploy_cfg.get("bind") or "0.0.0.0:8000"
        cmd = deploy_cfg.get("command") or f"gunicorn --bind {bind} app:app"
        payload = {"ok": True, "adapter": adapter, "command": cmd, "bind": bind, "project": str(root)}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"OK qf deploy ({adapter}): {cmd}")
        return EXIT_OK

    if adapter == "command":
        cmd = args.command or deploy_cfg.get("command")
        if not cmd:
            return _fail("deploy adapter 'command' requires --command or deploy.command in qf.project.yaml", as_json=args.json, code=EXIT_USAGE)
        payload = {"ok": True, "adapter": adapter, "command": cmd, "project": str(root)}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"OK qf deploy ({adapter}): {cmd}")
        return EXIT_OK

    return _fail(f"unknown deploy adapter: {adapter}", as_json=args.json, code=EXIT_USAGE)

def _copy_template_dir(src: Path, dest: Path, *, name: str, force: bool = True) -> None:
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        target = dest / rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if target.exists() and not force:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        content = path.read_bytes()
        # simple token replacement for text files
        try:
            text = content.decode("utf-8")
            text = text.replace("{{PROJECT_NAME}}", name)
            target.write_text(text, encoding="utf-8")
        except UnicodeDecodeError:
            target.write_bytes(content)


def _scaffold_project(target: Path, *, name: str, template: str = "starter", force: bool = True) -> None:
    template = (template or "starter").lower()
    pkg_root = Path(__file__).resolve().parents[1]
    scaffold_dir = Path(__file__).resolve().parent / "scaffold" / template

    if template == "warehouse_erp":
        # prefer the full example from the source repo
        example = pkg_root / "examples" / "warehouse_erp"
        if example.is_dir():
            # copy example as project base
            _copy_template_dir(example, target, name=name, force=force)
            # normalize names/paths
            # ensure qf.project.yaml
            _write_project_config(target, name=name, template=template)
            _write_project_readme(target, name=name, template=template)
            _ensure_project_tests(target, name=name, template=template)
            return
        # fall back to built-in starter
        template = "starter"
        scaffold_dir = Path(__file__).resolve().parent / "scaffold" / template

    if not scaffold_dir.is_dir():
        raise ValueError(f"unknown template: {template}. Available: starter, warehouse_erp")

    _copy_template_dir(scaffold_dir, target, name=name, force=force)
    _write_project_config(target, name=name, template=template)
    _write_project_readme(target, name=name, template=template)
    _write_project_env(target, name=name)
    _write_project_run(target, name=name)


def _write_project_config(target: Path, *, name: str, template: str) -> None:
    config = target / "qf.project.yaml"
    if config.exists():
        return
    config.write_text(
        f"""name: {name}
version: 0.1.0
template: {template}
qf_dir: qf
pages_dir: pages
tests_dir: tests
database_url: sqlite:///instance/app.db
packs: core_platform
seed_profile: \"\"

deploy:
  adapter: docker
  # command: docker compose up --build -d
  # bind: 0.0.0.0:8000
""",
        encoding="utf-8",
    )


def _write_project_readme(target: Path, *, name: str, template: str) -> None:
    readme = target / "README.md"
    if readme.exists():
        return
    readme.write_text(
        f"""# {name}

A QF project scaffolded with the `{template}` template.

## Quick start

```bash
# from this project directory
qf doctor
qf validate
qf test

# run locally (uses temp/local sqlite by default from qf.project.yaml)
qf db reset
qf dev
```

Default login (after seed/reset): `admin` / `admin123`.

## Project layout

```text
{name}/
  qf.project.yaml          # project config (paths, db, deploy)
  qf/
    app.yaml               # app identity
    navigation.yaml        # sidebar navigation
    db/
      manifest.yaml        # schema manifest
      tables/              # table definitions
      relations/           # relations
      permissions/         # CRUD/rule permissions
  pages/                   # QF page definitions (dashboard + CRUD)
  tests/                   # smoke tests (run by `qf test`)
```

## Common commands

```bash
qf validate              # validate YAML/DSL/refs
qf lint                  # lint project definitions
qf fmt --check           # check YAML formatting
qf test                  # reset temp DB and run tests
qf build                 # export a bundle archive
qf pack list             # list available packs
qf db reset              # destructive local DB reset + seed
qf db migrate            # apply schema migrations
qf deploy --adapter docker
```
""",
        encoding="utf-8",
    )


def _write_project_env(target: Path, *, name: str) -> None:
    env = target / ".env.example"
    if not env.exists():
        env.write_text(
            f"""# {name} local environment
DATABASE_URL=sqlite:///instance/app.db
SECRET_KEY=change-me
FLASK_DEBUG=1
QF_PACKS=core_platform
""",
            encoding="utf-8",
        )


def _write_project_run(target: Path, *, name: str) -> None:
    run = target / "run.sh"
    if run.exists():
        return
    run.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export QF_APP_DIR="$ROOT/qf"
export QF_DB_DIR="$ROOT/qf/db"
export QF_DB_MANIFEST="$ROOT/qf/db/manifest.yaml"
export QF_PAGES_DIR="$ROOT/pages"
export QF_PACKS="${QF_PACKS:-core_platform}"
export DATABASE_URL="${DATABASE_URL:-sqlite:///$ROOT/instance/app.db}"
exec qf "$@"
""",
        encoding="utf-8",
    )
    try:
        run.chmod(0o755)
    except Exception:
        pass


def _ensure_project_tests(target: Path, *, name: str, template: str) -> None:
    tests_dir = target / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    smoke = tests_dir / "smoke_test.py"
    if smoke.exists():
        return
    # generic smoke
    smoke.write_text(
        """from hms import create_app
from hms.services.qf_schema import auto_migrate
from hms.extensions import db

app = create_app(auto_migrate=True)
with app.app_context():
    auto_migrate(db.engine)
print('SMOKE OK')
""",
        encoding="utf-8",
    )

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qf", description="QF developer CLI")
    parser.add_argument("--version", action="version", version=f"qf {_version()}")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="Create a new QF project from a template")
    p_new.add_argument("name", help="Project name / directory")
    p_new.add_argument("--template", default="starter", choices=["starter", "warehouse_erp"], help="Project template")
    p_new.add_argument("--path", default=".", help="Parent directory (default: current dir)")
    p_new.add_argument("--json", action="store_true")
    p_new.set_defaults(func=cmd_new)

    p_init = sub.add_parser("init", help="Initialize a QF project in the current directory")
    p_init.add_argument("--name", default=None)
    p_init.add_argument("--template", default="starter", choices=["starter", "warehouse_erp"])
    p_init.add_argument("--path", default=".")
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_val = sub.add_parser("validate", help="Validate project YAML/DSL/refs")
    p_val.add_argument("--project", default=None, help="Project root (default: auto-detect)")
    p_val.add_argument("--json", action="store_true")
    p_val.set_defaults(func=cmd_validate)

    p_lint = sub.add_parser("lint", help="Lint project definitions")
    p_lint.add_argument("--project", default=None)
    p_lint.add_argument("--json", action="store_true")
    p_lint.set_defaults(func=cmd_lint)

    p_fmt = sub.add_parser("fmt", help="Format project YAML files")
    p_fmt.add_argument("--project", default=None)
    p_fmt.add_argument("--check", action="store_true", help="Check only; non-zero if changes needed")
    p_fmt.add_argument("--json", action="store_true")
    p_fmt.set_defaults(func=cmd_fmt)

    p_test = sub.add_parser("test", help="Run project tests against a temp SQLite DB")
    p_test.add_argument("--project", default=None)
    p_test.add_argument("--database-url", default=None)
    p_test.add_argument("--path", default=None, help="Specific test file to run")
    p_test.add_argument("--json", action="store_true")
    p_test.set_defaults(func=cmd_test)

    p_dev = sub.add_parser("dev", help="Run development server")
    p_dev.add_argument("--project", default=None)
    p_dev.add_argument("--host", default=None)
    p_dev.add_argument("--port", type=int, default=None)
    p_dev.add_argument("--database-url", default=None)
    p_dev.add_argument("--debug", action="store_true")
    p_dev.add_argument("--json", action="store_true")
    p_dev.set_defaults(func=cmd_dev)

    p_build = sub.add_parser("build", help="Export a project bundle/archive")
    p_build.add_argument("--project", default=None)
    p_build.add_argument("--output", default=None)
    p_build.add_argument("--name", default=None)
    p_build.add_argument("--format", choices=["gztar", "zip"], default="gztar")
    p_build.add_argument("--json", action="store_true")
    p_build.set_defaults(func=cmd_build)

    p_export = sub.add_parser("export", help="Alias for build")
    p_export.add_argument("--project", default=None)
    p_export.add_argument("--output", default=None)
    p_export.add_argument("--name", default=None)
    p_export.add_argument("--format", choices=["gztar", "zip"], default="gztar")
    p_export.add_argument("--json", action="store_true")
    p_export.set_defaults(func=cmd_build)

    p_pack = sub.add_parser("pack", help="Manage QF packs")
    p_pack.add_argument("action", choices=["list", "install"], help="Pack action")
    p_pack.add_argument("source", nargs="?", default=None, help="Pack file to install (for install)")
    p_pack.add_argument("--project", default=None)
    p_pack.add_argument("--json", action="store_true")
    p_pack.set_defaults(func=cmd_pack)

    p_db = sub.add_parser("db", help="Database operations")
    p_db.add_argument("action", choices=["reset", "migrate", "status"], help="DB action")
    p_db.add_argument("--project", default=None)
    p_db.add_argument("--database-url", default=None)
    p_db.add_argument("--json", action="store_true")
    p_db.set_defaults(func=cmd_db)

    p_deploy = sub.add_parser("deploy", help="Deploy using a configured adapter")
    p_deploy.add_argument("--project", default=None)
    p_deploy.add_argument("--adapter", choices=["docker", "gunicorn", "command"], default=None)
    p_deploy.add_argument("--bind", default=None)
    p_deploy.add_argument("--command", default=None)
    p_deploy.add_argument("--json", action="store_true")
    p_deploy.set_defaults(func=cmd_deploy)

    p_doctor = sub.add_parser("doctor", help="Check environment and project health")
    p_doctor.add_argument("--project", default=None)
    p_doctor.add_argument("--json", action="store_true")
    p_doctor.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # propagate top-level --json if set
    if getattr(args, "json", False) is False:
        # argparse gives per-subparser json; keep as-is
        pass
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return EXIT_FAIL
    except Exception as exc:
        as_json = bool(getattr(args, "json", False))
        return _fail(str(exc), as_json=as_json)


if __name__ == "__main__":
    raise SystemExit(main())
