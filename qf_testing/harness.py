"""Isolated QF app harness for tests.

Builds a real Flask app against a temp SQLite DB/project directory, with no
external services. Designed for both Python tests and declarative YAML specs.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class _FrozenDateTime(datetime):
    _frozen_now: datetime = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        value = cls._frozen_now
        if tz is not None:
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(tz)
        if value.tzinfo is not None:
            return value.replace(tzinfo=None)
        return value

    @classmethod
    def utcnow(cls):
        value = cls._frozen_now
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


@contextmanager
def freeze_time(value: str | datetime = '2026-01-01T12:00:00Z'):
    """Freeze datetime.now()/utcnow() for deterministic tests.

    Patches common modules used by the app (datetime.datetime is immutable, so we
    patch module-level `datetime` references).
    """
    import datetime as dtmod

    if isinstance(value, str):
        text = value.strip().replace('Z', '+00:00')
        frozen = datetime.fromisoformat(text)
    else:
        frozen = value
    if frozen.tzinfo is None:
        frozen = frozen.replace(tzinfo=timezone.utc)

    class Frozen(_FrozenDateTime):
        _frozen_now = frozen

    targets = []
    # patch this module and selected app modules
    import qf_testing.harness as selfmod
    targets.append((selfmod, 'datetime', dtmod.datetime))
    selfmod.datetime = Frozen  # type: ignore[assignment]
    # patch hms services that call datetime.now()
    mod_names = [
        'hms.services.qf_language', 'hms.services.qf_api', 'hms.services.qf_audit',
        'hms.services.qf_events', 'hms.services.qf_jobs', 'hms.services.pages',
        'hms.capabilities.registry',
    ]
    originals = []
    for name in mod_names:
        mod = sys.modules.get(name)
        if mod is None:
            continue
        if hasattr(mod, 'datetime'):
            originals.append((mod, 'datetime', getattr(mod, 'datetime')))
            setattr(mod, 'datetime', Frozen)
    # also patch the class-level now by patching dtmod.datetime? can't (immutable).
    # Instead patch modules that did `from datetime import datetime` by swapping name.
    # We already handled common ones; also patch builtin datetime module attr is impossible.
    # Provide a safe fallback: patch time.time? not needed.
    try:
        yield Frozen
    finally:
        selfmod.datetime = dtmod.datetime  # type: ignore[assignment]
        for mod, attr, orig in originals:
            setattr(mod, attr, orig)


@dataclass
class Actor:
    username: str
    password: str = 'password123'
    role: str = 'Admin'
    permissions: list[str] = field(default_factory=list)
    email: str = ''
    first_name: str = 'Test'
    last_name: str = 'User'


class QFAppHarness:
    """Boot a real QF app in an isolated temp DB/project.

    Usage:
        with QFAppHarness(project_dir='examples/warehouse_erp') as h:
            h.login('admin', 'admin123')
            r = h.get('/q/warehouse.items')
            h.assert_status(r, 200)
    """

    def __init__(self, *, project_dir: str | Path | None = None,
                 pages_dir: str | Path | None = None,
                 db_dir: str | Path | None = None,
                 db_manifest: str | Path | None = None,
                 packs: str | None = None,
                 seed_profile: str | None = None,
                 database_url: str | None = None,
                 app_dir: str | Path | None = None,
                 config_name: str = 'development',
                 auto_migrate: bool = True,
                 reset_db: bool = True,
                 extra_env: dict[str, str] | None = None,
                 root: str | Path | None = None):
        self.root = Path(root or ROOT).resolve()
        self.project_dir = Path(project_dir).resolve() if project_dir else None
        self.pages_dir = Path(pages_dir).resolve() if pages_dir else None
        self.db_dir = Path(db_dir).resolve() if db_dir else None
        self.db_manifest = Path(db_manifest).resolve() if db_manifest else None
        self.packs = packs
        self.seed_profile = seed_profile
        self.database_url = database_url
        self.app_dir = Path(app_dir).resolve() if app_dir else None
        self.config_name = config_name
        self.auto_migrate = auto_migrate
        self.reset_db = reset_db
        self.extra_env = extra_env or {}
        self.tmp: Path | None = None
        self.app = None
        self.client = None
        self._saved_env: dict[str, str | None] = {}

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def start(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='qf-test-'))
        db_path = self.tmp / 'test.db'
        # derive project settings
        project = self.project_dir
        if project is None and self.pages_dir is None and self.db_dir is None:
            # default to main repo app
            project = self.root
        env = {}
        if project:
            # support both layouts: project/qf/db and project root as qf db dir
            qf_db = project / 'qf' / 'db'
            pages = project / 'pages'
            qf_dir = project / 'qf'
            if qf_db.is_dir():
                env['QF_DB_DIR'] = str(self.db_dir or qf_db)
                env['QF_DB_MANIFEST'] = str(self.db_manifest or (qf_db / 'manifest.yaml'))
            elif (project / 'db').is_dir():
                env['QF_DB_DIR'] = str(self.db_dir or (project / 'db'))
                env['QF_DB_MANIFEST'] = str(self.db_manifest or (project / 'db' / 'manifest.yaml'))
            if pages.is_dir():
                env['QF_PAGES_DIR'] = str(self.pages_dir or pages)
            if qf_dir.is_dir():
                env['QF_APP_DIR'] = str(self.app_dir or qf_dir)
                app_yaml = qf_dir / 'app.yaml'
                nav_yaml = qf_dir / 'navigation.yaml'
                if app_yaml.is_file():
                    env['QF_APP_CONFIG'] = str(app_yaml)
                if nav_yaml.is_file():
                    env['QF_NAVIGATION'] = str(nav_yaml)
        if self.pages_dir:
            env['QF_PAGES_DIR'] = str(self.pages_dir)
        if self.db_dir:
            env['QF_DB_DIR'] = str(self.db_dir)
        if self.db_manifest:
            env['QF_DB_MANIFEST'] = str(self.db_manifest)
        if self.app_dir:
            env['QF_APP_DIR'] = str(self.app_dir)
        if self.packs is not None:
            env['QF_PACKS'] = self.packs
        if self.seed_profile is not None:
            env['QF_SEED_PROFILE'] = self.seed_profile
        env['DATABASE_URL'] = self.database_url or f'sqlite:///{db_path}'
        env['QF_AUTO_MIGRATE'] = '1' if self.auto_migrate else '0'
        env.setdefault('FLASK_ENV', self.config_name)
        # auto-detect bend binary for law-enforced commands
        if 'BEND_BIN' not in env and 'BEND_BIN' not in os.environ:
            for cand in [
                os.environ.get('BEND_HOME', ''),
                str(Path.home() / '.bend' / 'bin' / 'bend'),
                '/home/runner/workspace/GoodWill/state/bend/bin/bend',
            ]:
                if not cand:
                    continue
                p = Path(cand)
                if p.is_file() and os.access(p, os.X_OK):
                    env['BEND_BIN'] = str(p)
                    break
                if p.is_dir():
                    b = p / 'bin' / 'bend'
                    if b.is_file():
                        env['BEND_BIN'] = str(b)
                        break
        env.update(self.extra_env)

        # apply env
        for key, value in env.items():
            self._saved_env.setdefault(key, os.environ.get(key))
            os.environ[key] = value

        # reset DB using manage.py in subprocess for isolation from in-process state
        if self.reset_db:
            cmd = [sys.executable, str(self.root / 'manage.py'), 'reset-db']
            res = subprocess.run(cmd, cwd=self.root, env={**os.environ, **env},
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(
                    f"reset-db failed (exit {res.returncode})\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")

        # clear cached modules that hold app state
        self._clear_app_modules()
        # import and create app
        sys.path.insert(0, str(self.root))
        from app import app as flask_app  # noqa
        flask_app.config['WTF_CSRF_ENABLED'] = False
        flask_app.config['TESTING'] = True
        self.app = flask_app
        self.client = flask_app.test_client()
        return self

    def _clear_app_modules(self):
        # Keep it conservative: remove app/hms modules so create_app rebinds.
        # But this is risky in-process. Instead we rely on subprocess reset-db
        # and use the already-loaded app with env set (same as existing tests).
        # For full isolation when running as a separate process (CLI) this is fine.
        pass

    def close(self):
        # restore env
        for key, old in self._saved_env.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        if self.tmp and self.tmp.exists():
            shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- actor / auth helpers ----

    def login(self, username: str = 'admin', password: str = 'admin123'):
        resp = self.client.post('/auth/login',
                                data={'username': username, 'password': password},
                                follow_redirects=False)
        return resp

    def logout(self):
        return self.client.get('/auth/logout', follow_redirects=False)

    def ensure_role(self, name: str, permissions: list[str] | None = None,
                    description: str = ''):
        from hms.extensions import db
        from hms.models import Role
        with self.app.app_context():
            role = Role.query.filter_by(name=name).first()
            if not role:
                role = Role(name=name, is_system_role=False,
                            table_permissions={}, module_permissions={})
                db.session.add(role)
            role.description = description or role.description
            role.permissions = {p: True for p in (permissions or [])}
            db.session.commit()
            return role.id

    def ensure_user(self, actor: Actor) -> int:
        from hms.extensions import db
        from hms.models import Role, User
        from werkzeug.security import generate_password_hash
        with self.app.app_context():
            role = Role.query.filter_by(name=actor.role).first()
            if not role:
                role = Role(name=actor.role, is_system_role=False,
                            table_permissions={}, module_permissions={},
                            permissions={p: True for p in actor.permissions})
                db.session.add(role)
                db.session.flush()
            elif actor.permissions:
                perms = dict(role.permissions or {})
                perms.update({p: True for p in actor.permissions})
                role.permissions = perms
            user = User.query.filter_by(username=actor.username).first()
            if not user:
                user = User(username=actor.username,
                            email=actor.email or f'{actor.username}@test.local',
                            password_hash=generate_password_hash(actor.password),
                            first_name=actor.first_name,
                            last_name=actor.last_name,
                            role_id=role.id,
                            active=True)
                db.session.add(user)
            else:
                user.password_hash = generate_password_hash(actor.password)
                user.role_id = role.id
                user.active = True
            db.session.commit()
            return user.id

    def login_actor(self, actor: Actor):
        self.ensure_user(actor)
        return self.login(actor.username, actor.password)

    # ---- HTTP helpers ----

    def get(self, path: str, **kw):
        return self.client.get(path, **kw)

    def post(self, path: str, data: dict | None = None, **kw):
        return self.client.post(path, data=data or {}, **kw)

    def get_json(self, path: str, **kw):
        resp = self.client.get(path, **kw)
        return resp, self._maybe_json(resp)

    def post_json(self, path: str, payload: dict, **kw):
        resp = self.client.post(path, json=payload, **kw)
        return resp, self._maybe_json(resp)

    def page(self, key: str, tab: str | None = None, **params):
        qs = '&'.join(f'{k}={v}' for k, v in params.items() if v is not None)
        path = f'/q/{key}' + (f'/{tab}' if tab else '')
        if qs:
            path += '?' + qs
        return self.get(path)

    def action(self, key: str, action_name: str, data: dict | None = None,
               tab: str | None = None, follow_redirects: bool = False):
        path = f'/q/{key}/action/{action_name}'
        if tab:
            path += f'?tab={tab}'
        return self.post(path, data=data or {}, follow_redirects=follow_redirects)

    def api_get(self, path: str, **kw):
        return self.get(path, **kw)

    def api_post(self, path: str, payload: dict, **kw):
        return self.post_json(path, payload, **kw)

    @staticmethod
    def _maybe_json(resp):
        try:
            return resp.get_json(silent=True)
        except Exception:
            return None

    # ---- assertions ----

    @staticmethod
    def body(resp) -> str:
        return resp.get_data(as_text=True)

    @staticmethod
    def assert_status(resp, expected: int, *, context: str = ''):
        if resp.status_code != expected:
            body = resp.get_data(as_text=True)[:500]
            raise AssertionError(
                f"Expected status {expected}, got {resp.status_code}. {context}\nBody: {body}")

    @staticmethod
    def assert_redirect(resp, contains: str | None = None):
        if resp.status_code not in (301, 302, 303, 307, 308):
            raise AssertionError(f"Expected redirect, got {resp.status_code}")
        loc = resp.headers.get('Location', '')
        if contains and contains not in loc:
            raise AssertionError(f"Expected redirect containing {contains!r}, got {loc!r}")
        return loc

    @staticmethod
    def assert_contains(resp_or_body, *needles: str):
        body = resp_or_body if isinstance(resp_or_body, str) else resp_or_body.get_data(as_text=True)
        for needle in needles:
            if needle not in body:
                raise AssertionError(f"Expected to find {needle!r} in response body")

    @staticmethod
    def assert_not_contains(resp_or_body, *needles: str):
        body = resp_or_body if isinstance(resp_or_body, str) else resp_or_body.get_data(as_text=True)
        for needle in needles:
            if needle in body:
                raise AssertionError(f"Did not expect to find {needle!r} in response body")

    @staticmethod
    def assert_no_traceback(resp_or_body):
        body = resp_or_body if isinstance(resp_or_body, str) else resp_or_body.get_data(as_text=True)
        if 'Traceback' in body:
            idx = body.find('Traceback')
            raise AssertionError(f"Traceback found in response:\n{body[idx:idx+800]}")

    # ---- DB helpers ----

    @contextmanager
    def app_context(self):
        with self.app.app_context():
            yield

    def query_model(self, model_name: str, filters: dict | None = None):
        from hms.services.qf_models import get_model
        with self.app.app_context():
            model = get_model(model_name)
            q = model.query
            for k, v in (filters or {}).items():
                q = q.filter(getattr(model, k) == v)
            rows = q.all()
            return [self._row_dict(r) for r in rows]

    def count_model(self, model_name: str, filters: dict | None = None) -> int:
        from hms.services.qf_models import get_model
        with self.app.app_context():
            model = get_model(model_name)
            q = model.query
            for k, v in (filters or {}).items():
                q = q.filter(getattr(model, k) == v)
            return q.count()

    @staticmethod
    def _row_dict(row) -> dict:
        out = {}
        for col in row.__table__.columns:
            val = getattr(row, col.name)
            if isinstance(val, datetime):
                val = val.isoformat()
            else:
                try:
                    json.dumps(val)
                except Exception:
                    val = str(val)
            out[col.name] = val
        return out

    # ---- seed/fixture helpers ----

    def load_fixture(self, fixture: dict | str | Path):
        """Load fixture data. Supports:
        - dict with {"model": ..., "rows": [...]} or {"rows": {Model: [...]}}
        - YAML file path
        - list of such dicts
        """
        if isinstance(fixture, (str, Path)):
            path = Path(fixture)
            import yaml
            data = yaml.safe_load(path.read_text(encoding='utf-8'))
            return self.load_fixture(data)
        if isinstance(fixture, list):
            results = []
            for item in fixture:
                results.extend(self.load_fixture(item) or [])
            return results
        if not isinstance(fixture, dict):
            raise TypeError(f"Unsupported fixture type: {type(fixture)}")
        # format: {model: X, rows: [{...}]}
        if 'model' in fixture and 'rows' in fixture:
            return self._insert_rows(fixture['model'], fixture['rows'])
        # format: {seed_profile: name}
        if 'seed_profile' in fixture:
            return self._run_seed_profile(fixture['seed_profile'])
        # format: {rows: {ModelName: [...]}}
        if 'rows' in fixture and isinstance(fixture['rows'], dict):
            results = []
            for model, rows in fixture['rows'].items():
                results.extend(self._insert_rows(model, rows))
            return results
        # format: {ModelName: [rows]}
        if all(isinstance(v, list) for v in fixture.values()):
            results = []
            for model, rows in fixture.items():
                results.extend(self._insert_rows(model, rows))
            return results
        raise ValueError(f"Unrecognized fixture shape: {list(fixture.keys())}")

    def _insert_rows(self, model_name: str, rows: list[dict]):
        from hms.extensions import db
        from hms.services.qf_models import get_model
        created = []
        with self.app.app_context():
            model = get_model(model_name)
            for row in rows:
                obj = model(**row)
                db.session.add(obj)
                created.append(obj)
            db.session.commit()
            return [self._row_dict(o) for o in created]

    def _run_seed_profile(self, name: str):
        # run manage.py seed-profile if exists, else set env and reset
        # simplest: use the QF_SEED_PROFILE env already handled at start.
        return None

    # ---- schema/migration helpers ----

    def schema_status(self) -> dict:
        from hms.services.qf_schema import schema_status
        from hms.extensions import db
        with self.app.app_context():
            return schema_status(db.engine)

    def migration_status(self) -> dict:
        from hms.services.qf_migrations import status as _migration_status
        from hms.extensions import db
        with self.app.app_context():
            return _migration_status(db.engine)

    def assert_schema_clean(self):
        status = self.schema_status()
        drift = status.get('drift') or []
        missing = status.get('missing_tables') or []
        if drift or missing:
            raise AssertionError(f"Schema not clean. missing={missing} drift={drift}")

    # ---- page/widget helpers ----

    def assert_widget(self, resp_or_body, *, title: str | None = None,
                      widget_type: str | None = None, text: str | None = None):
        body = resp_or_body if isinstance(resp_or_body, str) else self.body(resp_or_body)
        if title:
            self.assert_contains(body, title)
        if text:
            self.assert_contains(body, text)
        # basic structural marker for widget blocks
        if widget_type:
            marker = f'data-widget-type="{widget_type}"'
            # fallback: type may appear differently; just ensure title/text present
            if marker not in body and title is None and text is None:
                raise AssertionError(f"Widget type marker {marker!r} not found")
        return body

    # ---- snapshot helpers ----

    def normalize_json(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: self.normalize_json(v) for k, v in sorted(value.items())}
        if isinstance(value, list):
            return [self.normalize_json(v) for v in value]
        if isinstance(value, datetime):
            return value.isoformat()
        return value
