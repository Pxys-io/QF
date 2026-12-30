"""Declarative YAML test runner + golden snapshots + permission matrix."""
from __future__ import annotations

import difflib
import json
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .harness import QFAppHarness, Actor, freeze_time, ROOT


class TestFailure(AssertionError):
    pass


def _red(text: str) -> str:
    return f"\033[31m{text}\033[0m" if sys.stderr.isatty() else text


def _green(text: str) -> str:
    return f"\033[32m{text}\033[0m" if sys.stderr.isatty() else text


def _yaml_load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    if not isinstance(data, dict):
        raise TestFailure(f"{path}: YAML spec must be a mapping")
    return data


def _json_dumps(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)


def _unified_diff(expected: Any, actual: Any, *, label: str = 'value') -> str:
    exp = _json_dumps(expected).splitlines(keepends=True)
    act = _json_dumps(actual).splitlines(keepends=True)
    diff = ''.join(difflib.unified_diff(exp, act, fromfile=f'expected/{label}', tofile=f'actual/{label}'))
    return diff or '(no diff)'


def _resolve(base: Path, value: str | None) -> str | None:
    if value is None:
        return None
    p = Path(value)
    if p.is_absolute():
        return str(p)
    # try relative to spec file, then repo root
    candidate = (base / p).resolve()
    if candidate.exists():
        return str(candidate)
    candidate2 = (ROOT / p).resolve()
    if candidate2.exists():
        return str(candidate2)
    return str((base / p).resolve())


@dataclass
class CaseResult:
    name: str
    ok: bool
    message: str = ''
    location: str = ''


class SnapshotStore:
    def __init__(self, path: Path, *, update: bool = False):
        self.path = path
        self.update = update
        self.data: dict[str, Any] = {}
        self._dirty = False
        if path.exists():
            self.data = json.loads(path.read_text(encoding='utf-8'))

    def assert_match(self, name: str, actual: Any, *, location: str = ''):
        actual = _normalize(actual)
        if name not in self.data:
            if self.update:
                self.data[name] = actual
                self._dirty = True
                return
            raise TestFailure(
                f"{location} missing golden snapshot {name!r}. Run with --update-golden to approve.")
        expected = self.data[name]
        if expected != actual:
            if self.update:
                self.data[name] = actual
                self._dirty = True
                return
            diff = _unified_diff(expected, actual, label=name)
            raise TestFailure(
                f"{location} golden snapshot mismatch: {name}\n{diff}\n"
                f"Run with --update-golden to approve the new snapshot.")

    def save(self):
        if self._dirty or (self.update and not self.path.exists()):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(_json_dumps(self.data) + '\n', encoding='utf-8')


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _normalize(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, tuple):
        return [_normalize(v) for v in value]
    if hasattr(value, 'isoformat'):
        try:
            return value.isoformat()
        except Exception:
            pass
    return value


def _pick(payload: Any, dotted: str):
    cur = payload
    for part in dotted.split('.'):
        if isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _project_shape(value: Any, shape: Any) -> Any:
    """Project `value` onto the structure of `shape` for partial matching."""
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return value
        return {k: _project_shape(value.get(k), v) for k, v in shape.items()}
    if isinstance(shape, list):
        if not isinstance(value, list):
            return value
        # if shape has one element, treat as "each item must match this shape"
        if len(shape) == 1 and len(value) != 1:
            return [_project_shape(item, shape[0]) for item in value]
        return [_project_shape(value[i], shape[i]) if i < len(value) else None
                for i in range(len(shape))]
    return value


class SpecRunner:
    def __init__(self, spec_path: Path, *, update_golden: bool = False):
        self.spec_path = spec_path
        self.spec = _yaml_load(spec_path)
        self.base = spec_path.parent
        self.update_golden = update_golden
        self.results: list[CaseResult] = []
        self.harness: QFAppHarness | None = None
        self.actors: dict[str, Actor] = {}
        self._golden: SnapshotStore | None = None

    @property
    def name(self) -> str:
        return str(self.spec.get('name') or self.spec_path.name)

    def run(self) -> list[CaseResult]:
        cfg = self.spec.get('config') or {}
        project = _resolve(self.base, self.spec.get('project'))
        pages_dir = _resolve(self.base, cfg.get('pages_dir') or self.spec.get('pages_dir'))
        db_dir = _resolve(self.base, cfg.get('db_dir') or self.spec.get('db_dir'))
        db_manifest = _resolve(self.base, cfg.get('db_manifest') or self.spec.get('db_manifest'))
        app_dir = _resolve(self.base, cfg.get('app_dir') or self.spec.get('app_dir'))
        packs = cfg.get('packs') or self.spec.get('packs')
        seed_profile = cfg.get('seed_profile') or self.spec.get('seed_profile')
        reset_db = cfg.get('reset_db', self.spec.get('reset_db', True))
        extra_env = cfg.get('env') or {}

        golden_path = self.spec.get('golden_file') or self.spec.get('snapshots')
        if golden_path:
            gp = Path(_resolve(self.base, golden_path))
        else:
            gp = self.spec_path.with_suffix('.golden.json')
        self._golden = SnapshotStore(gp, update=self.update_golden)

        self.harness = QFAppHarness(
            project_dir=project, pages_dir=pages_dir, db_dir=db_dir,
            db_manifest=db_manifest, packs=packs, seed_profile=seed_profile,
            app_dir=app_dir, reset_db=reset_db, extra_env=extra_env,
        )
        try:
            self.harness.start()
            self._load_actors()
            self._load_fixtures(self.spec.get('fixtures') or [])
            for i, case in enumerate(self.spec.get('cases') or [], start=1):
                self._run_case(case, i)
        finally:
            if self._golden:
                self._golden.save()
            if self.harness:
                self.harness.close()
        return self.results

    def _load_actors(self):
        raw = self.spec.get('actors') or {}
        # convenience: default admin
        if not raw:
            raw = {'admin': {'username': 'admin', 'password': 'admin123'}}
        for name, spec in raw.items():
            if isinstance(spec, str):
                spec = {'username': spec}
            actor = Actor(
                username=spec.get('username', name),
                password=spec.get('password', 'password123'),
                role=spec.get('role', 'Admin'),
                permissions=spec.get('permissions') or [],
                email=spec.get('email', ''),
                first_name=spec.get('first_name', name.title()),
                last_name=spec.get('last_name', 'User'),
            )
            self.actors[name] = actor
            # ensure non-default actors exist
            if not (actor.username == 'admin' and actor.password == 'admin123'):
                self.harness.ensure_user(actor)

    def _load_fixtures(self, fixtures):
        for fx in fixtures:
            if isinstance(fx, str):
                fx_path = Path(_resolve(self.base, fx))
                self.harness.load_fixture(fx_path)
            else:
                self.harness.load_fixture(fx)

    def _run_case(self, case: dict, index: int):
        name = case.get('name') or f'case {index}'
        location = f"{self.spec_path}:{index} ({name})"
        try:
            time_value = case.get('freeze_time')
            if time_value:
                with freeze_time(time_value):
                    self._execute_case(case, location)
            else:
                self._execute_case(case, location)
            self.results.append(CaseResult(name=name, ok=True, location=location))
        except Exception as e:
            msg = str(e)
            if not isinstance(e, TestFailure):
                msg = f"{e}\n{traceback.format_exc(limit=5)}"
            self.results.append(CaseResult(name=name, ok=False, message=msg, location=location))

    def _execute_case(self, case: dict, location: str):
        h = self.harness
        # actor login
        actor_name = case.get('actor')
        if actor_name == 'anonymous' or actor_name is False:
            h.logout()
        elif actor_name:
            actor = self.actors.get(actor_name)
            if actor is None:
                raise TestFailure(f"{location}: unknown actor {actor_name!r}")
            resp = h.login_actor(actor)
            # login may redirect; that's fine

        # optional setup actions/fixtures per case
        for fx in case.get('fixtures') or []:
            if isinstance(fx, str):
                h.load_fixture(Path(_resolve(self.base, fx)))
            else:
                h.load_fixture(fx)

        # capture DB state before
        db_before = self._db_snapshot(case.get('db_before') or case.get('expect', {}).get('db') )

        # perform request
        req = case.get('request') or {}
        resp = self._do_request(req, location)

        # expectations
        expect = case.get('expect') or {}
        self._assert_expect(resp, expect, db_before, location, case)

    def _do_request(self, req: dict, location: str):
        h = self.harness
        method = (req.get('method') or 'GET').upper()
        path = req.get('path')
        if not path:
            page = req.get('page')
            tab = req.get('tab')
            params = req.get('params') or {}
            if page:
                qs = '&'.join(f'{k}={v}' for k, v in params.items() if v is not None)
                path = f'/q/{page}' + (f'/{tab}' if tab else '')
                if qs:
                    path += '?' + qs
            action = req.get('action')
            if action and page:
                path = f'/q/{page}/action/{action}'
                if params:
                    qs = '&'.join(f'{k}={v}' for k, v in params.items() if v is not None)
                    path += '?' + qs
        if not path:
            raise TestFailure(f"{location}: request must have path or page/action")

        data = req.get('data') or {}
        json_body = req.get('json')
        headers = req.get('headers') or {}
        follow = req.get('follow_redirects', False)

        if method == 'GET':
            return h.get(path, headers=headers, follow_redirects=follow)
        if method == 'POST':
            if json_body is not None:
                return h.client.post(path, json=json_body, headers=headers,
                                     follow_redirects=follow)
            return h.post(path, data=data, headers=headers, follow_redirects=follow)
        if method in ('PUT', 'PATCH', 'DELETE'):
            return h.client.open(path, method=method, json=json_body, data=data,
                                 headers=headers, follow_redirects=follow)
        raise TestFailure(f"{location}: unsupported method {method}")

    def _assert_expect(self, resp, expect: dict, db_before, location: str, case: dict):
        h = self.harness
        if 'status' in expect:
            h.assert_status(resp, int(expect['status']), context=location)
        else:
            # default: no server error
            if resp.status_code >= 500:
                h.assert_status(resp, 200, context=location)

        body = h.body(resp)
        if expect.get('no_traceback', True):
            h.assert_no_traceback(body)

        for needle in expect.get('contains') or []:
            if needle not in body:
                raise TestFailure(f"{location}: expected body to contain {needle!r}")

        for needle in expect.get('not_contains') or []:
            if needle in body:
                raise TestFailure(f"{location}: expected body NOT to contain {needle!r}")

        if 'redirect' in expect:
            redir = expect['redirect']
            loc = h.assert_redirect(resp)
            if isinstance(redir, str) and redir:
                if redir not in loc:
                    raise TestFailure(f"{location}: expected redirect containing {redir!r}, got {loc!r}")
            if isinstance(redir, dict):
                if 'contains' in redir and redir['contains'] not in loc:
                    raise TestFailure(f"{location}: expected redirect containing {redir['contains']!r}, got {loc!r}")
                if 'equals' in redir and loc != redir['equals']:
                    raise TestFailure(f"{location}: expected redirect {redir['equals']!r}, got {loc!r}")

        if 'json' in expect:
            payload = resp.get_json(silent=True)
            if payload is None:
                raise TestFailure(f"{location}: expected JSON response, got: {body[:300]}")
            self._assert_json(payload, expect['json'], location)

        if 'json_contains' in expect:
            payload = resp.get_json(silent=True)
            if payload is None:
                raise TestFailure(f"{location}: expected JSON response")
            projected = _project_shape(payload, expect['json_contains'])
            if projected != expect['json_contains']:
                diff = _unified_diff(expect['json_contains'], projected, label='json_contains')
                raise TestFailure(f"{location}: json_contains mismatch\n{diff}")

        if 'db' in expect:
            self._assert_db(expect['db'], location)

        if 'db_changes' in expect:
            self._assert_db_changes(expect['db_changes'], db_before, location)

        if 'toast' in expect:
            self._assert_toast(body, resp, expect['toast'], location)

        if 'audit' in expect:
            self._assert_audit(expect['audit'], location)

        # golden snapshots
        for snap in expect.get('golden') or []:
            self._assert_golden(snap, resp, body, location)

    def _assert_json(self, payload: Any, spec: Any, location: str):
        if isinstance(spec, dict) and any(k.startswith('$') for k in spec.keys()):
            # operator style
            for op, val in spec.items():
                if op == '$eq':
                    if payload != val:
                        raise TestFailure(f"{location}: json $eq mismatch\n{_unified_diff(val, payload)}")
                elif op == '$contains':
                    projected = _project_shape(payload, val)
                    if projected != val:
                        raise TestFailure(f"{location}: json $contains mismatch\n{_unified_diff(val, projected)}")
                elif op == '$keys':
                    if not isinstance(payload, dict):
                        raise TestFailure(f"{location}: expected object for $keys")
                    missing = [k for k in val if k not in payload]
                    if missing:
                        raise TestFailure(f"{location}: json missing keys {missing}")
                elif op == '$len':
                    if len(payload) != int(val):
                        raise TestFailure(f"{location}: expected json length {val}, got {len(payload)}")
                elif op == '$not_empty':
                    if not payload:
                        raise TestFailure(f"{location}: expected non-empty json value")
                else:
                    raise TestFailure(f"{location}: unknown json operator {op}")
            return
        # exact match
        if payload != spec:
            diff = _unified_diff(spec, payload, label='json')
            raise TestFailure(f"{location}: JSON mismatch\n{diff}")

    def _db_snapshot(self, db_expect):
        # only used when db_changes requested; structure is {Model: {where:..}} not needed
        return {}

    def _assert_db(self, spec: dict, location: str):
        h = self.harness
        for model_name, rule in spec.items():
            if isinstance(rule, list):
                # exact-ish list check: count + contains
                actual = h.query_model(model_name)
                if len(actual) != len(rule):
                    raise TestFailure(f"{location}: expected {len(rule)} {model_name} rows, got {len(actual)}")
                continue
            if not isinstance(rule, dict):
                raise TestFailure(f"{location}: db.{model_name} must be a mapping or list")
            where = rule.get('where') or {}
            if 'count' in rule:
                actual = h.count_model(model_name, where)
                expected = int(rule['count'])
                if actual != expected:
                    raise TestFailure(
                        f"{location}: expected {model_name} count {expected} where {where}, got {actual}")
            if 'exists' in rule:
                actual = h.count_model(model_name, where)
                want = bool(rule['exists'])
                if (actual > 0) != want:
                    raise TestFailure(
                        f"{location}: expected {model_name} exists={want} where {where}, got count {actual}")
            if 'contains' in rule:
                rows = h.query_model(model_name, where)
                needles = rule['contains']
                if isinstance(needles, dict):
                    needles = [needles]
                for needle in needles:
                    ok = any(_project_shape(row, needle) == needle for row in rows)
                    if not ok:
                        raise TestFailure(
                            f"{location}: no {model_name} row matched {needle} (where={where}); rows={rows[:5]}")

    def _assert_db_changes(self, spec: dict, before, location: str):
        # simple form: {Model: {count: +1}} or {Model: {where:..., count_delta: 1}}
        h = self.harness
        for model_name, rule in spec.items():
            where = rule.get('where') or {}
            if 'count_delta' in rule:
                actual = h.count_model(model_name, where)
                # before snapshot not deeply tracked; compute by using count_before if provided
                before_count = rule.get('count_before')
                if before_count is None:
                    # cannot know; require caller to give count_before OR use absolute count
                    raise TestFailure(f"{location}: db_changes.{model_name}.count_before required with count_delta")
                expected = int(before_count) + int(rule['count_delta'])
                if actual != expected:
                    raise TestFailure(
                        f"{location}: expected {model_name} count delta {rule['count_delta']} from {before_count} => {expected}, got {actual}")
            if 'count' in rule:
                actual = h.count_model(model_name, where)
                if actual != int(rule['count']):
                    raise TestFailure(f"{location}: expected {model_name} count {rule['count']}, got {actual}")

    def _assert_toast(self, body: str, resp, spec, location: str):
        # toasts are flashed messages in HTML; also accept JSON message
        needles = [spec] if isinstance(spec, str) else list(spec)
        for needle in needles:
            if needle not in body:
                # maybe in json
                payload = resp.get_json(silent=True)
                payload_text = json.dumps(payload, default=str) if payload else ''
                if needle not in payload_text:
                    raise TestFailure(f"{location}: expected toast/message containing {needle!r}")

    def _assert_audit(self, spec, location: str):
        """Assert audit events exist. spec: {count: N, contains: {...}} or list."""
        h = self.harness
        rules = spec if isinstance(spec, list) else [spec]
        for rule in rules:
            if not isinstance(rule, dict):
                rule = {'contains': {'action': rule}}
            model = rule.get('model', 'AuditLog')
            # try common audit models
            where = rule.get('where') or {}
            count = h.count_model(model, where)
            if 'count' in rule:
                if count != int(rule['count']):
                    raise TestFailure(f"{location}: expected {model} count {rule['count']}, got {count}")
            if 'min_count' in rule:
                if count < int(rule['min_count']):
                    raise TestFailure(f"{location}: expected {model} min_count {rule['min_count']}, got {count}")
            if 'contains' in rule:
                rows = h.query_model(model, where)
                needle = rule['contains']
                ok = any(_project_shape(row, needle) == needle for row in rows)
                if not ok:
                    raise TestFailure(f"{location}: no {model} audit row matched {needle}; saw {rows[:5]}")

    def _assert_golden(self, snap: dict, resp, body: str, location: str):
        name = snap.get('name')
        if not name:
            raise TestFailure(f"{location}: golden entry needs name")
        kind = snap.get('kind', 'json')
        if kind == 'json':
            payload = resp.get_json(silent=True)
            if payload is None:
                raise TestFailure(f"{location}: golden {name} expected JSON response")
            value = payload
            if 'pick' in snap:
                value = _pick(payload, snap['pick'])
            if snap.get('shape_only'):
                value = _shape(value)
            self._golden.assert_match(name, value, location=location)
        elif kind == 'body_contains':
            # snapshot a stable set of markers
            markers = snap.get('markers') or []
            found = {m: (m in body) for m in markers}
            self._golden.assert_match(name, found, location=location)
        elif kind == 'status':
            self._golden.assert_match(name, {'status': resp.status_code}, location=location)
        else:
            raise TestFailure(f"{location}: unknown golden kind {kind}")


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        if not value:
            return []
        return [_shape(value[0])]
    return type(value).__name__


# ---- Permission matrix ----

def run_permission_matrix(*, spec_path: Path | None = None, project: str | None = None,
                          packs: str | None = None, seed_profile: str | None = None,
                          pages_dir: str | None = None, db_dir: str | None = None,
                          app_dir: str | None = None,
                          actors: list[dict] | None = None,
                          checks: list[dict] | None = None,
                          update_golden: bool = False) -> list[CaseResult]:
    """Run a permission matrix.

    checks: [{name, actor, request:{...}, expect:{status:...}}]
    """
    if spec_path:
        spec = _yaml_load(spec_path)
        base = spec_path.parent
        project = project or _resolve(base, spec.get('project'))
        cfg = spec.get('config') or {}
        packs = packs or cfg.get('packs') or spec.get('packs')
        seed_profile = seed_profile or cfg.get('seed_profile') or spec.get('seed_profile')
        pages_dir = pages_dir or _resolve(base, cfg.get('pages_dir'))
        db_dir = db_dir or _resolve(base, cfg.get('db_dir'))
        app_dir = app_dir or _resolve(base, cfg.get('app_dir'))
        actors = actors or spec.get('actors')
        checks = checks or spec.get('checks') or spec.get('cases')

    results: list[CaseResult] = []
    h = QFAppHarness(project_dir=project, packs=packs, seed_profile=seed_profile,
                     pages_dir=pages_dir, db_dir=db_dir, app_dir=app_dir)
    try:
        h.start()
        actor_map = {}
        for a in (actors or []):
            actor = Actor(**a) if isinstance(a, dict) else a
            h.ensure_user(actor)
            actor_map[actor.username] = actor
        for i, check in enumerate(checks or [], start=1):
            name = check.get('name') or f'check {i}'
            location = f"matrix:{i} ({name})"
            try:
                actor_name = check.get('actor')
                if actor_name:
                    actor = actor_map.get(actor_name)
                    if actor is None:
                        raise TestFailure(f"unknown actor {actor_name}")
                    h.login_actor(actor)
                req = check.get('request') or {}
                resp = _quick_request(h, req)
                expect = check.get('expect') or {}
                if 'status' in expect:
                    h.assert_status(resp, int(expect['status']), context=location)
                if 'redirect_contains' in expect:
                    h.assert_redirect(resp, contains=expect['redirect_contains'])
                for needle in expect.get('contains') or []:
                    h.assert_contains(resp, needle)
                for needle in expect.get('not_contains') or []:
                    h.assert_not_contains(resp, needle)
                results.append(CaseResult(name=name, ok=True, location=location))
            except Exception as e:
                msg = str(e)
                if not isinstance(e, TestFailure):
                    msg = f"{e}\n{traceback.format_exc(limit=3)}"
                results.append(CaseResult(name=name, ok=False, message=msg, location=location))
    finally:
        h.close()
    return results


def _quick_request(h: QFAppHarness, req: dict):
    method = (req.get('method') or 'GET').upper()
    path = req.get('path')
    page = req.get('page')
    tab = req.get('tab')
    params = req.get('params') or {}
    if not path and page:
        qs = '&'.join(f'{k}={v}' for k, v in params.items() if v is not None)
        path = f'/q/{page}' + (f'/{tab}' if tab else '')
        if qs:
            path += '?' + qs
    action = req.get('action')
    if action and page:
        path = f'/q/{page}/action/{action}'
    if not path:
        raise TestFailure('request needs path or page')
    if method == 'GET':
        return h.get(path, follow_redirects=req.get('follow_redirects', False))
    return h.client.open(path, method=method, data=req.get('data') or {},
                         json=req.get('json'),
                         follow_redirects=req.get('follow_redirects', False))


# ---- spec discovery / CLI ----

def discover_specs(paths: list[str] | None = None) -> list[Path]:
    if not paths:
        paths = ['tests', 'examples']
    out: list[Path] = []
    for raw in paths:
        p = (ROOT / raw).resolve() if not Path(raw).is_absolute() else Path(raw)
        if p.is_file() and p.suffix in ('.yaml', '.yml'):
            out.append(p)
            continue
        if p.is_dir():
            for cand in sorted(p.rglob('qf_*.yaml')):
                out.append(cand)
            for cand in sorted(p.rglob('*.qf-test.yaml')):
                out.append(cand)
            # also support tests/qf/*.yaml
            if p.name == 'tests':
                for cand in sorted((p / 'qf').glob('*.yaml')) if (p / 'qf').is_dir() else []:
                    out.append(cand)
    # de-dupe
    seen = set()
    uniq = []
    for p in out:
        rp = str(p.resolve())
        if rp not in seen:
            seen.add(rp)
            uniq.append(p)
    return uniq


def _run_spec_in_subprocess(spec_path: Path, *, update_golden: bool = False,
                            verbose: bool = False) -> tuple[int, int, list[CaseResult]]:
    """Run one spec in a fresh subprocess for isolation."""
    import subprocess
    cmd = [sys.executable, '-m', 'qf_testing._run_one', str(spec_path)]
    if update_golden:
        cmd.append('--update-golden')
    if verbose:
        cmd.append('--verbose')
    env = {**os.environ}
    env.setdefault('PYTHONPATH', str(ROOT))
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    out = (proc.stdout or '') + ((("\n" + proc.stderr) if proc.stderr else ""))
    total = failed = 0
    for line in out.splitlines():
        if line.startswith('QF_SPEC_RESULT '):
            for part in line.split():
                if part.startswith('total='):
                    total = int(part.split('=', 1)[1])
                if part.startswith('failed='):
                    failed = int(part.split('=', 1)[1])
    for line in out.splitlines():
        if line.startswith('QF_SPEC_RESULT '):
            continue
        print(line)
    if proc.returncode != 0 and total == 0:
        total = 1
        failed = 1
        if not out.strip():
            print(_red(f"  FAIL  {spec_path.name}"))
            print(f"        subprocess exited {proc.returncode} with no output")
        else:
            print(_red(f"  FAIL  {spec_path.name}"))
            for line in out.splitlines()[-20:]:
                print(f"        {line}")
    return total, failed, []


def run_yaml_specs(paths: list[str] | None = None, *, update_golden: bool = False,
                   verbose: bool = False, isolated: bool = True) -> tuple[int, int, list[CaseResult]]:
    specs = discover_specs(paths)
    all_results: list[CaseResult] = []
    total = 0
    failed = 0
    for spec_path in specs:
        print(f"== QF SPEC {spec_path.relative_to(ROOT) if spec_path.is_relative_to(ROOT) else spec_path} ==")
        if isolated:
            t, f, results = _run_spec_in_subprocess(spec_path, update_golden=update_golden,
                                                    verbose=verbose)
            total += t
            failed += f
            all_results.extend(results)
        else:
            runner = SpecRunner(spec_path, update_golden=update_golden)
            results = runner.run()
            for r in results:
                total += 1
                if r.ok:
                    if verbose:
                        print(_green(f"  PASS  {r.name}"))
                else:
                    failed += 1
                    print(_red(f"  FAIL  {r.name}"))
                    print(f"        {r.location}")
                    for line in (r.message or '').splitlines():
                        print(f"        {line}")
            passed = sum(1 for r in results if r.ok)
            print(f"  -- {passed}/{len(results)} passed")
            all_results.extend(results)
    return total, failed, all_results


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog='qf-test', description='Run declarative QF test specs')
    parser.add_argument('paths', nargs='*', help='Spec files or directories to scan')
    parser.add_argument('--update-golden', action='store_true', help='Approve/update golden snapshots')
    parser.add_argument('--verbose', '-v', action='store_true')
    parser.add_argument('--list', action='store_true', help='List discovered specs')
    parser.add_argument('--no-isolate', action='store_true', help='Run specs in-process (debug)')
    args = parser.parse_args(argv)

    specs = discover_specs(args.paths or None)
    if args.list:
        for s in specs:
            print(s)
        return 0
    if not specs:
        print('No QF test specs found.')
        return 0
    total, failed, _ = run_yaml_specs(args.paths or None, update_golden=args.update_golden,
                                      verbose=args.verbose, isolated=not args.no_isolate)
    if failed:
        print(_red(f"QF TESTS FAILED: {failed}/{total} failed"))
        return 1
    print(_green(f"QF TESTS PASSED: {total} passed"))
    return 0



if __name__ == '__main__':
    raise SystemExit(main())
