"""Isolated QF app harness for tests.

Builds a real Flask app against a temp SQLite DB/project directory, provides
actor/login factories, HTTP helpers (page/tab/action/query/API), widget
assertions, schema/migration validation and seed/fixture loading.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from werkzeug.security import generate_password_hash


@dataclass
class Actor:
    """A test actor that can be logged into the app."""

    username: str = 'admin'
    password: str = 'admin123'
    role: str = 'Admin'
    permissions: list[str] | dict[str, bool] | None = None
    email: str | None = None
    first_name: str = 'Test'
    last_name: str = 'User'
    is_db_admin: bool = False
    user_id: int | None = None


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, 'item'):  # numpy scalars
        return value.item()
    return value


class FrozenDateTime(datetime):
    """datetime subclass whose now()/utcnow() are frozen."""

    _frozen_now: datetime = datetime(2026, 1, 1, 12, 0, 0)

    @classmethod
    def now(cls, tz=None):
        value = cls._frozen_now
        if tz is not None:
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(tz)
        return value

    @classmethod
    def utcnow(cls):
        value = cls._frozen_now
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


@contextmanager
def freeze_time(value: str | datetime | date):
    """Freeze ``datetime.now()/utcnow()`` and ``date.today()`` for deterministic tests."""
    import datetime as _dt

    if isinstance(value, str):
        frozen = datetime.fromisoformat(value.replace('Z', '+00:00'))
    elif isinstance(value, datetime):
        frozen = value
    elif isinstance(value, date):
        frozen = datetime(value.year, value.month, value.day, 12, 0, 0)
    else:
        raise TypeError(f'unsupported freeze_time value: {value!r}')
    if frozen.tzinfo is not None:
        # keep naive local-like value for code using now(); utcnow() handles tz
        frozen = frozen.replace(tzinfo=None)

    class FrozenDate(_dt.date):
        @classmethod
        def today(cls):
            return cls(frozen.year, frozen.month, frozen.day)

    FrozenDateTime._frozen_now = frozen
    originals = (_dt.datetime, _dt.date)
    _dt.datetime = FrozenDateTime
    _dt.date = FrozenDate
    # also patch common module-level imports
    patched = []
    for mod_name, attr in (('hms.services.qf_language', 'datetime'),
                           ('hms.services.qf_schema', 'datetime')):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, attr):
            patched.append((mod, attr, getattr(mod, attr)))
            setattr(mod, attr, FrozenDateTime)
    try:
        yield frozen
    finally:
        _dt.datetime, _dt.date = originals
        for mod, attr, original in patched:
            setattr(mod, attr, original)


class QFAppHarness:
    """Build and drive an isolated QF application for tests."""

    def __init__(
        self,
        *,
        project_root: str | Path | None = None,
        pages_dir: str | Path | None = None,
        db_dir: str | Path | None = None,
        db_manifest: str | Path | None = None,
        packs: str | None = None,
        seed_profile: str | None = None,
        database_url: str | None = None,
        config_name: str = 'development',
        auto_migrate: bool = False,
        env: Mapping[str, str] | None = None,
        keep_files: bool = False,
    ):
        self.repo_root = Path(__file__).resolve().parents[2]
        self.project_root = Path(project_root) if project_root else None
        self.pages_dir = Path(pages_dir) if pages_dir else None
        self.db_dir = Path(db_dir) if db_dir else None
        self.db_manifest = Path(db_manifest) if db_manifest else None
        self.packs = packs
        self.seed_profile = seed_profile
        self.config_name = config_name
        self.auto_migrate = auto_migrate
        self.extra_env = dict(env or {})
        self.keep_files = keep_files
        self._tmp = tempfile.TemporaryDirectory(dir='/tmp', prefix='qf-test-')
        self.tmp_path = Path(self._tmp.name)
        self.db_path = self.tmp_path / 'test.db'
        self.database_url = database_url or f"sqlite:///{self.db_path}"
        self.app = None
        self.client = None
        self._env_backup: dict[str, str | None] = {}

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def __enter__(self):
        self.boot()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        if self.app is not None:
            try:
                # pop app context if left behind
                from flask import _app_ctx_stack
                while _app_ctx_stack.top is not None:
                    _app_ctx_stack.pop()
            except Exception:
                pass
        self._restore_env()
        if not self.keep_files:
            self._tmp.cleanup()

    def _set_env(self):
        values = {
            'DATABASE_URL': self.database_url,
            'QF_AUTO_MIGRATE': '1' if self.auto_migrate else '0',
        }
        # Bend is required for command writes by default. Auto-detect a local
        # install so the harness works in sandboxed environments.
        if not os.environ.get('BEND_BIN') and not os.environ.get('BEND_HOME'):
            for candidate in (
                Path('/home/runner/workspace/GoodWill/state/bend/bin/bend'),
                Path.home() / '.bend' / 'bin' / 'bend',
            ):
                if candidate.is_file():
                    values.setdefault('BEND_BIN', str(candidate))
                    break
        if self.project_root:
            # Conventional project layout (examples/warehouse_erp)
            qf_dir = self.project_root / 'qf'
            values.setdefault('QF_DB_DIR', str(qf_dir / 'db'))
            manifest = qf_dir / 'db' / 'manifest.yaml'
            if manifest.exists():
                values.setdefault('QF_DB_MANIFEST', str(manifest))
            values.setdefault('QF_PAGES_DIR', str(self.project_root / 'pages'))
            app_yaml = qf_dir / 'app.yaml'
            nav_yaml = qf_dir / 'navigation.yaml'
            if app_yaml.exists():
                values.setdefault('QF_APP_CONFIG', str(app_yaml))
            if nav_yaml.exists():
                values.setdefault('QF_NAVIGATION_FILE', str(nav_yaml))
        if self.pages_dir:
            values['QF_PAGES_DIR'] = str(self.pages_dir)
        if self.db_dir:
            values['QF_DB_DIR'] = str(self.db_dir)
        if self.db_manifest:
            values['QF_DB_MANIFEST'] = str(self.db_manifest)
        if self.packs is not None:
            values['QF_PACKS'] = self.packs
        if self.seed_profile is not None:
            values['QF_SEED_PROFILE'] = self.seed_profile
        values.update(self.extra_env)
        for key, value in values.items():
            self._env_backup.setdefault(key, os.environ.get(key))
            os.environ[key] = value

    def _restore_env(self):
        for key, old in self._env_backup.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        self._env_backup.clear()

    def _reset_modules(self):
        # Ensure a clean app/page state for in-process isolation.
        for name in list(sys.modules):
            if name == 'hms' or name.startswith('hms.'):
                # keep models/extensions? safer to drop to reload config
                # but dropping everything can be expensive; drop key modules.
                if name.startswith('hms.services.pages') or name.startswith('hms.services.qf_') or name == 'hms.services.qf_queries' or name == 'hms.capabilities.registry':
                    sys.modules.pop(name, None)
        # also clear qf.testing? no.
        # clear connector/seed registries that survive module reloads poorly
        for mod_name in ('hms.services.qf_seeders', 'hms.services.qf_connectors',
                         'hms.capabilities.registry', 'hms.services.qf_queries'):
            sys.modules.pop(mod_name, None)

    def boot(self, *, reset_db: bool = True):
        """Create the temp DB and Flask app."""
        self._set_env()
        # make repo importable
        if str(self.repo_root) not in sys.path:
            sys.path.insert(0, str(self.repo_root))

        # reset DB using manage.py in a subprocess for true isolation when possible.
        if reset_db:
            self.reset_db()

        # patch page dirs before app creation uses them
        self._apply_page_dirs_patch()
        from hms import create_app
        self.app = create_app(config_name=self.config_name,
                              auto_migrate=self.auto_migrate)
        self.app.config['WTF_CSRF_ENABLED'] = False
        self.app.config['TESTING'] = True
        self.client = self.app.test_client()
        return self

    def _apply_page_dirs_patch(self):
        # Import pages module after env is set and patch its dirs.
        try:
            from hms.services import pages as pages_mod
            if self.pages_dir:
                pages_mod.PAGE_DIRS[:] = [str(self.pages_dir)]
                pages_mod.PAGE_DIR = str(self.pages_dir)
            elif self.project_root:
                pdir = self.project_root / 'pages'
                if pdir.is_dir():
                    pages_mod.PAGE_DIRS[:] = [str(pdir)]
                    pages_mod.PAGE_DIR = str(pdir)
        except Exception:
            pass

    def reset_db(self):
        """Reset the isolated DB.

        For custom project DBs (examples/standalone apps) do an in-process
        schema build + minimal auth seed so the harness works against any QF
        manifest, not only the full HMS schema. For the default HMS app use
        ``manage.py reset-db`` for full parity.
        """
        if self._uses_custom_project():
            return self._reset_custom_db()
        env = os.environ.copy()
        cmd = [sys.executable, str(self.repo_root / 'manage.py'), 'reset-db']
        result = subprocess.run(cmd, cwd=self.repo_root, env=env,
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"reset-db failed (exit {result.returncode})\n"
                f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
        return result

    def _uses_custom_project(self) -> bool:
        return bool(self.project_root or self.pages_dir or self.db_dir or self.db_manifest)

    def _reset_custom_db(self):
        """Create schema for a custom QF project and seed minimal auth."""
        # Run in a subprocess to avoid polluting this process's module state
        # and to guarantee env isolation.
        code = r'''
import os, sys
root = sys.argv[1]
sys.path.insert(0, root)
from hms import create_app
from hms.extensions import db
from hms.services.qf_schema import ensure_schema
app = create_app(config_name=os.environ.get("QF_TEST_CONFIG", "development"), auto_migrate=False)
with app.app_context():
    from sqlalchemy import inspect
    with db.engine.begin() as conn:
        if db.engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        db.metadata.drop_all(bind=conn)
        for table_name in inspect(conn).get_table_names():
            conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{table_name}"')
        if db.engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    result = ensure_schema(db.engine)
    print(f"QF schema: {len(result.get('tables_created', []))} table(s) created")
    # minimal auth seed
    from werkzeug.security import generate_password_hash
    from hms.models import Role, User
    admin_role = Role.query.filter_by(name="Admin").first()
    if admin_role is None:
        admin_role = Role(name="Admin", description="Administrator", is_system_role=True,
                          is_db_admin=True, table_permissions={}, module_permissions={},
                          permissions={"*": True, "view_dashboard": True, "manage_data": True,
                                       "view_patients": True, "edit_patients": True,
                                       "admin_panel": True, "view_reports": True})
        db.session.add(admin_role)
        db.session.flush()
    admin = User.query.filter_by(username="admin").first()
    if admin is None:
        admin = User(username="admin", email="admin@test.local",
                     password_hash=generate_password_hash("admin123"),
                     first_name="Admin", last_name="User",
                     role_id=admin_role.id, active=True)
        db.session.add(admin)
    db.session.commit()
    # sync QF pages from the configured page dirs
    try:
        from hms.services.pages import sync_pages
        sync_pages(actor_id=admin.id if admin else None)
        db.session.commit()
        print("pages synced")
    except Exception as e:
        db.session.rollback()
        print(f"page sync warning: {e}")
    print("admin: admin/admin123")
'''
        env = os.environ.copy()
        cmd = [sys.executable, '-c', code, str(self.repo_root)]
        result = subprocess.run(cmd, cwd=self.repo_root, env=env,
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f"custom reset-db failed (exit {result.returncode})\n"
                f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
        return result

    # ------------------------------------------------------------------
    # actors / auth
    # ------------------------------------------------------------------
    def ensure_role(self, name: str, *, permissions: list[str] | dict[str, bool] | None = None,
                    description: str | None = None, is_system_role: bool = False,
                    is_db_admin: bool = False):
        from hms.extensions import db
        from hms.models import Role
        with self.app.app_context():
            role = Role.query.filter_by(name=name).first()
            if role is None:
                role = Role(name=name, description=description or name,
                            is_system_role=is_system_role, is_db_admin=is_db_admin,
                            table_permissions={}, module_permissions={})
                db.session.add(role)
            if permissions is not None:
                if isinstance(permissions, dict):
                    role.permissions = permissions
                else:
                    role.permissions = {p: True for p in permissions}
            role.is_db_admin = bool(is_db_admin)
            db.session.commit()
            return role.id

    def ensure_user(self, actor: Actor | None = None, **kwargs) -> Actor:
        actor = actor or Actor(**kwargs)
        from hms.extensions import db
        from hms.models import Role, User
        with self.app.app_context():
            role = Role.query.filter_by(name=actor.role).first()
            if role is None:
                role = Role(name=actor.role, description=actor.role,
                            is_system_role=False, is_db_admin=actor.is_db_admin,
                            table_permissions={}, module_permissions={},
                            permissions=({p: True for p in actor.permissions}
                                         if isinstance(actor.permissions, list)
                                         else (actor.permissions or {})))
                db.session.add(role)
                db.session.flush()
            elif actor.permissions is not None:
                perms = ({p: True for p in actor.permissions}
                         if isinstance(actor.permissions, list)
                         else actor.permissions)
                role.permissions = perms
                role.is_db_admin = bool(actor.is_db_admin)
            user = User.query.filter_by(username=actor.username).first()
            if user is None:
                user = User(
                    username=actor.username,
                    email=actor.email or f'{actor.username}@test.local',
                    password_hash=generate_password_hash(actor.password),
                    first_name=actor.first_name,
                    last_name=actor.last_name,
                    role_id=role.id,
                    active=True,
                )
                db.session.add(user)
            else:
                user.password_hash = generate_password_hash(actor.password)
                user.role_id = role.id
                user.active = True
            db.session.commit()
            actor.user_id = user.id
        return actor

    def login(self, actor: Actor | str = 'admin', password: str | None = None):
        """Log in via the real auth route. Returns the response."""
        if isinstance(actor, str):
            actor = Actor(username=actor, password=password or ('admin123' if actor == 'admin' else 'pass123'))
            # seeded admin exists; only ensure non-admin string users
            if actor.username != 'admin':
                self.ensure_user(actor)
        else:
            # explicit Actor: always ensure so role/permissions are applied
            self.ensure_user(actor)
        resp = self.client.post('/auth/login', data={
            'username': actor.username,
            'password': actor.password,
        }, follow_redirects=False)
        return resp

    def login_follow(self, actor: Actor | str = 'admin', password: str | None = None):
        if isinstance(actor, str):
            actor = Actor(username=actor, password=password or ('admin123' if actor == 'admin' else 'pass123'))
        if actor.username != 'admin' or actor.permissions is not None or actor.role != 'Admin':
            self.ensure_user(actor)
        return self.client.post('/auth/login', data={
            'username': actor.username,
            'password': actor.password,
        }, follow_redirects=True)

    def logout(self):
        return self.client.get('/auth/logout', follow_redirects=True)

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------
    def get(self, path: str, *, follow_redirects: bool = False, **kw):
        return self.client.get(path, follow_redirects=follow_redirects, **kw)

    def post(self, path: str, data: dict | None = None, *, follow_redirects: bool = False, **kw):
        return self.client.post(path, data=data or {}, follow_redirects=follow_redirects, **kw)

    def get_page(self, page_key: str, *, tab: str | None = None, subtab: str | None = None,
                 params: dict | None = None, follow_redirects: bool = False):
        path = f'/q/{page_key}'
        if tab:
            path += f'/{tab}'
            if subtab:
                path += f'/{subtab}'
        if params:
            from urllib.parse import urlencode
            path += '?' + urlencode(params, doseq=True)
        return self.get(path, follow_redirects=follow_redirects)

    def post_action(self, page_key: str, action: str, data: dict | None = None,
                    *, follow_redirects: bool = False):
        return self.post(f'/q/{page_key}/action/{action}', data=data or {},
                         follow_redirects=follow_redirects)

    def get_query(self, name: str, *, params: dict | None = None):
        from urllib.parse import urlencode
        path = f'/q/api/query/{name}'
        if params:
            path += '?' + urlencode(params, doseq=True)
        return self.get(path)

    def get_api(self, path: str, **kw):
        if not path.startswith('/'):
            path = '/api/' + path.lstrip('/')
        return self.get(path, **kw)

    def post_api(self, path: str, json_data: dict | None = None, data: dict | None = None, **kw):
        if not path.startswith('/'):
            path = '/api/' + path.lstrip('/')
        if json_data is not None:
            return self.client.post(path, json=json_data, **kw)
        return self.post(path, data=data, **kw)

    # ------------------------------------------------------------------
    # assertions / helpers
    # ------------------------------------------------------------------
    @staticmethod
    def body(response) -> str:
        return response.get_data(as_text=True)

    @staticmethod
    def json(response):
        return response.get_json()

    @staticmethod
    def assert_status(response, expected: int, *, context: str = ''):
        actual = response.status_code
        if actual != expected:
            body = response.get_data(as_text=True)[:500]
            raise AssertionError(
                f'Expected HTTP {expected}, got {actual}.{(" " + context) if context else ""}\nBody: {body}')
        return response

    @staticmethod
    def assert_redirect(response, contains: str | None = None):
        if response.status_code not in (301, 302, 303, 307, 308):
            raise AssertionError(f'Expected redirect, got HTTP {response.status_code}')
        location = response.headers.get('Location', '')
        if contains and contains not in location:
            raise AssertionError(f'Expected redirect containing {contains!r}, got {location!r}')
        return location

    @staticmethod
    def assert_contains(response, *markers: str):
        body = response.get_data(as_text=True)
        for marker in markers:
            if marker not in body:
                raise AssertionError(f'Expected marker not found: {marker!r}\nBody excerpt: {body[:500]}')
        return body

    @staticmethod
    def assert_not_contains(response, *markers: str):
        body = response.get_data(as_text=True)
        for marker in markers:
            if marker in body:
                raise AssertionError(f'Unexpected marker found: {marker!r}')
        return body

    def assert_page(self, page_key: str, *, tab: str | None = None, subtab: str | None = None,
                    params: dict | None = None, status: int = 200, contains: list[str] | None = None,
                    not_contains: list[str] | None = None):
        resp = self.get_page(page_key, tab=tab, subtab=subtab, params=params)
        self.assert_status(resp, status, context=f'page {page_key}')
        if contains:
            self.assert_contains(resp, *contains)
        if not_contains:
            self.assert_not_contains(resp, *not_contains)
        return resp

    def assert_action(self, page_key: str, action: str, data: dict | None = None, *,
                      status: int = 302, redirect_contains: str | None = None,
                      follow_redirects: bool = False):
        resp = self.post_action(page_key, action, data=data, follow_redirects=follow_redirects)
        self.assert_status(resp, status, context=f'action {page_key}/{action}')
        if redirect_contains:
            self.assert_redirect(resp, contains=redirect_contains)
        return resp

    def assert_permission_denied(self, response=None, *, page_key: str | None = None,
                                 action: str | None = None, data: dict | None = None):
        """Assert a request is denied (403 or redirect to login/denied)."""
        if response is None:
            if page_key and action:
                response = self.post_action(page_key, action, data=data)
            elif page_key:
                response = self.get_page(page_key)
            else:
                raise ValueError('provide response or page_key')
        status = response.status_code
        location = response.headers.get('Location', '')
        ok = status in (401, 403) or (status in (301, 302, 303) and (
            '/auth/login' in location or 'denied' in location.lower() or '/login' in location))
        if not ok:
            body = response.get_data(as_text=True)[:400]
            raise AssertionError(
                f'Expected permission denial, got HTTP {status} location={location!r}\nBody: {body}')
        return response

    def assert_query(self, name: str, *, params: dict | None = None, status: int = 200):
        resp = self.get_query(name, params=params)
        self.assert_status(resp, status, context=f'query {name}')
        return self.json(resp)

    def assert_widget(self, page_key: str, *, tab: str | None = None, params: dict | None = None,
                      contains: list[str] | None = None, widget_markers: list[str] | None = None):
        """Assert a page renders widget markers/content."""
        resp = self.get_page(page_key, tab=tab, params=params)
        self.assert_status(resp, 200, context=f'widget page {page_key}')
        markers = list(contains or []) + list(widget_markers or [])
        if markers:
            self.assert_contains(resp, *markers)
        return resp

    # ------------------------------------------------------------------
    # DB / fixtures / seeds
    # ------------------------------------------------------------------
    def db_session(self):
        from hms.extensions import db
        return db.session

    def app_context(self):
        return self.app.app_context()

    def query_model(self, model_name: str, **filters):
        """Return a model query filtered by simple equality fields."""
        from hms.services.qf_models import get_model
        model = get_model(model_name)
        if model is None:
            # try core models
            from hms import models as core_models
            model = getattr(core_models, model_name, None)
        if model is None:
            raise LookupError(f'Unknown model: {model_name}')
        q = model.query
        for key, value in filters.items():
            q = q.filter(getattr(model, key) == value)
        return q

    def get_model(self, model_name: str):
        from hms.services.qf_models import get_model
        model = get_model(model_name)
        if model is None:
            from hms import models as core_models
            model = getattr(core_models, model_name, None)
        if model is None:
            raise LookupError(f'Unknown model: {model_name}')
        return model

    def count(self, model_name: str, **filters) -> int:
        with self.app.app_context():
            return self.query_model(model_name, **filters).count()

    def exists(self, model_name: str, **filters) -> bool:
        return self.count(model_name, **filters) > 0

    def scalar(self, model_name: str, field: str, **filters):
        with self.app.app_context():
            row = self.query_model(model_name, **filters).first()
            if row is None:
                return None
            return getattr(row, field)

    def load_fixture(self, fixture: str | Path | dict | list):
        """Load fixtures from YAML/dict/list.

        Supported forms:
          - dict with 'seed_profiles': [..]  (runs P1.20 seed profiles)
          - dict with 'actors': [...]
          - dict with 'records': {Model: [{...}, ...]}
          - dict with 'sql': ["..."]
          - list of such dicts
          - path to YAML file containing any of the above
        """
        if isinstance(fixture, (str, Path)):
            path = Path(fixture)
            import yaml
            data = yaml.safe_load(path.read_text(encoding='utf-8'))
            return self.load_fixture(data)
        if isinstance(fixture, list):
            for item in fixture:
                self.load_fixture(item)
            return None
        if not isinstance(fixture, dict):
            raise TypeError(f'Unsupported fixture type: {type(fixture)!r}')

        if 'seed_profiles' in fixture:
            self.run_seed_profiles(fixture['seed_profiles'])
        for actor in fixture.get('actors', []):
            self.ensure_user(Actor(**actor))
        for model_name, rows in (fixture.get('records') or {}).items():
            self._insert_records(model_name, rows)
        for stmt in fixture.get('sql', []):
            self._exec_sql(stmt)
        return None

    def run_seed_profiles(self, profiles: list[str] | str):
        """Run named QF seed profiles (P1.20 hook / project seeds)."""
        if isinstance(profiles, str):
            profiles = [profiles]
        for profile in profiles:
            self._run_seed_profile(profile)

    def _run_seed_profile(self, profile: str):
        # 1) qf_seeders registry
        try:
            from hms.services.qf_seeders import run_seeder
            with self.app.app_context():
                result = run_seeder(profile)
                if result is not None:
                    from hms.extensions import db
                    db.session.commit()
                    return result
        except Exception:
            pass
        # 2) project seeds/ directory (YAML/JSON fixtures)
        candidates = []
        if self.project_root:
            candidates.extend([
                self.project_root / 'seeds' / f'{profile}.yaml',
                self.project_root / 'seeds' / f'{profile}.yml',
                self.project_root / 'seeds' / f'{profile}.json',
                self.project_root / 'fixtures' / f'{profile}.yaml',
                self.project_root / 'fixtures' / f'{profile}.yml',
            ])
        for path in candidates:
            if path.exists():
                return self.load_fixture(path)
        # 3) built-in manage.py-style seeding for default HMS app
        if profile in ('default', 'hms', 'base'):
            self._run_builtin_seed()
            return None
        raise LookupError(f'Unknown seed profile: {profile}')

    def _run_builtin_seed(self):
        # Minimal baseline seed for HMS app tests.
        cmd = [sys.executable, str(self.repo_root / 'manage.py'), 'seed']
        env = os.environ.copy()
        result = subprocess.run(cmd, cwd=self.repo_root, env=env,
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f'seed failed: {result.stdout}\n{result.stderr}')

    def _insert_records(self, model_name: str, rows: list[dict]):
        from hms.extensions import db
        model = self.get_model(model_name)
        with self.app.app_context():
            for row in rows:
                payload = dict(row)
                # simple FK resolution: field__lookup_model__lookup_field=value
                resolved = {}
                for key, value in payload.items():
                    if '__' in key:
                        local_field, ref_model, ref_field = key.split('__', 2)
                        ref = self.get_model(ref_model)
                        target = ref.query.filter(getattr(ref, ref_field) == value).first()
                        if target is None:
                            raise LookupError(f'Fixture FK not found: {key}={value!r}')
                        resolved[local_field] = target.id
                    else:
                        resolved[key] = value
                db.session.add(model(**resolved))
            db.session.commit()

    def _exec_sql(self, stmt: str):
        from hms.extensions import db
        from sqlalchemy import text
        with self.app.app_context():
            db.session.execute(text(stmt))
            db.session.commit()

    # ------------------------------------------------------------------
    # schema / migration validation
    # ------------------------------------------------------------------
    def validate_schema(self):
        """Return schema diff/status; raises on missing tables/columns."""
        from hms.services.qf_schema import load_schema, diff_schema
        with self.app.app_context():
            from hms.extensions import db
            schema = load_schema()
            diff = diff_schema(db.engine, schema)
        problems = []
        if diff.get('missing_tables'):
            problems.append(f"missing tables: {diff['missing_tables']}")
        if diff.get('missing_columns'):
            problems.append(f"missing columns: {diff['missing_columns']}")
        if diff.get('type_mismatches'):
            problems.append(f"type mismatches: {diff['type_mismatches']}")
        if problems:
            raise AssertionError('Schema validation failed: ' + '; '.join(problems))
        return diff
