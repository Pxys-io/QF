"""Declarative YAML test spec runner for QF apps."""
from __future__ import annotations

import json
import os
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from qf.testing.golden import _normalize, _render, assert_golden
from qf.testing.harness import Actor, QFAppHarness, freeze_time


class SpecFailure(AssertionError):
    pass


@dataclass
class CaseResult:
    name: str
    ok: bool
    error: str | None = None
    detail: str | None = None


def _load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    if not isinstance(data, dict):
        raise SpecFailure(f'Spec root must be a mapping: {path}')
    return data


def _resolve(base: Path, value: str | None) -> Path | None:
    if not value:
        return None
    p = Path(value)
    if not p.is_absolute():
        p = (base / p).resolve()
    return p


def _format_diff(expected: Any, actual: Any) -> str:
    import difflib
    e = _render(expected).splitlines(keepends=True)
    a = _render(actual).splitlines(keepends=True)
    diff = ''.join(difflib.unified_diff(e, a, fromfile='expected', tofile='actual'))
    return diff or f'expected={expected!r} actual={actual!r}'


def _get_path(data: Any, path: str) -> Any:
    cur = data
    for part in path.split('.'):
        if part == '':
            continue
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                raise KeyError(part)
            cur = cur[part]
        else:
            raise KeyError(part)
    return cur


def _assert_json_expectation(payload: Any, spec: Any, *, context: str):
    if isinstance(spec, dict):
        if 'equals' in spec:
            if _normalize(payload) != _normalize(spec['equals']):
                raise SpecFailure(f'{context}: JSON mismatch\n{_format_diff(spec["equals"], payload)}')
        if 'contains_keys' in spec:
            for key in spec['contains_keys']:
                if not isinstance(payload, dict) or key not in payload:
                    raise SpecFailure(f'{context}: missing key {key!r} in {payload!r}')
        if 'length' in spec:
            if len(payload) != spec['length']:
                raise SpecFailure(f'{context}: expected length {spec["length"]}, got {len(payload)}')
        if 'length_min' in spec:
            if len(payload) < spec['length_min']:
                raise SpecFailure(f'{context}: expected length >= {spec["length_min"]}, got {len(payload)}')
        if 'length_max' in spec:
            if len(payload) > spec['length_max']:
                raise SpecFailure(f'{context}: expected length <= {spec["length_max"]}, got {len(payload)}')
        if 'item_contains' in spec:
            if not isinstance(payload, list):
                raise SpecFailure(f'{context}: expected list for item_contains')
            want = spec['item_contains']
            found = any(all(_normalize(item.get(k)) == _normalize(v) for k, v in want.items())
                        for item in payload if isinstance(item, dict))
            if not found:
                raise SpecFailure(f'{context}: no item contains {want!r}')
        if 'path' in spec:
            for p, expected in spec['path'].items():
                actual = _get_path(payload, p)
                if _normalize(actual) != _normalize(expected):
                    raise SpecFailure(f'{context}: path {p!r} mismatch\n{_format_diff(expected, actual)}')
        if 'not_empty' in spec and spec['not_empty']:
            if not payload:
                raise SpecFailure(f'{context}: expected non-empty value')
        # allow shorthand key:value assertions on dict payload
        reserved = {'equals', 'contains_keys', 'length', 'length_min', 'length_max', 'item_contains', 'path', 'not_empty'}
        plain = {k: v for k, v in spec.items() if k not in reserved}
        if plain and isinstance(payload, dict):
            for k, v in plain.items():
                if k not in payload or _normalize(payload[k]) != _normalize(v):
                    raise SpecFailure(f'{context}: key {k!r} mismatch\n{_format_diff(v, payload.get(k))}')
        return
    if _normalize(payload) != _normalize(spec):
        raise SpecFailure(f'{context}: JSON mismatch\n{_format_diff(spec, payload)}')


def _assert_db(harness: QFAppHarness, spec: dict, *, context: str):
    model = spec['model']
    where = spec.get('where') or {}
    exists = spec.get('exists')
    count = spec.get('count')
    fields = spec.get('fields') or {}
    with harness.app.app_context():
        q = harness.query_model(model, **where)
        rows = q.all()
        actual_count = len(rows)
    if exists is True and actual_count < 1:
        raise SpecFailure(f'{context}: expected {model} row {where!r} to exist')
    if exists is False and actual_count != 0:
        raise SpecFailure(f'{context}: expected {model} row {where!r} to not exist, got {actual_count}')
    if count is not None and actual_count != count:
        raise SpecFailure(f'{context}: expected {model} count {count}, got {actual_count} for {where!r}')
    if fields:
        if not rows:
            raise SpecFailure(f'{context}: cannot assert fields, no {model} row for {where!r}')
        row = rows[0]
        for field_name, expected in fields.items():
            actual = getattr(row, field_name)
            # normalize decimals/dates
            actual_n = _normalize(actual)
            expected_n = _normalize(expected)
            if str(actual_n) != str(expected_n) and actual_n != expected_n:
                raise SpecFailure(
                    f'{context}: {model}.{field_name} mismatch\n{_format_diff(expected_n, actual_n)}')


def _run_case(harness: QFAppHarness, case: dict, *, spec_path: Path, golden_dir: Path) -> None:
    name = case.get('name', '<unnamed case>')
    actor = case.get('actor')
    if actor is not None:
        if actor is False or actor == 'anonymous' or (isinstance(actor, str) and actor.lower() == 'anonymous'):
            harness.logout()
        elif isinstance(actor, str):
            harness.login(actor)
        elif isinstance(actor, dict):
            harness.login(Actor(**actor))
        else:
            raise SpecFailure(f'{name}: actor must be string, mapping, or "anonymous"')
    if case.get('logout'):
        harness.logout()

    freeze = case.get('freeze_time')
    ctx = freeze_time(freeze) if freeze else None
    if ctx:
        ctx.__enter__()
    try:
        response = None
        payload = None
        if 'action' in case:
            action = case['action']
            response = harness.post_action(action['page'], action['name'],
                                           data=action.get('data') or {},
                                           follow_redirects=bool(action.get('follow_redirects')))
        elif 'page' in case:
            page = case['page']
            if isinstance(page, str):
                page = {'key': page}
            response = harness.get_page(page['key'], tab=page.get('tab'), subtab=page.get('subtab'),
                                        params=page.get('params'))
        elif 'query' in case:
            query = case['query']
            if isinstance(query, str):
                query = {'name': query}
            response = harness.get_query(query['name'], params=query.get('params'))
        elif 'api' in case:
            api = case['api']
            method = (api.get('method') or 'GET').upper()
            path = api['path']
            if method == 'GET':
                response = harness.get_api(path)
            else:
                response = harness.client.open(path, method=method,
                                               json=api.get('json'),
                                               data=api.get('data'))
        elif 'steps' in case:
            for step in case['steps']:
                _run_case(harness, {**step, 'name': step.get('name', name)}, spec_path=spec_path, golden_dir=golden_dir)
            return
        else:
            raise SpecFailure(f'{name}: case must define action, page, query, api, or steps')

        expect = case.get('expect') or {}
        if expect.get('denied'):
            harness.assert_permission_denied(response)
            return

        if 'status' in expect:
            harness.assert_status(response, expect['status'], context=name)
        if 'redirect_contains' in expect:
            harness.assert_redirect(response, contains=expect['redirect_contains'])
        if 'contains' in expect:
            harness.assert_contains(response, *expect['contains'])
        if 'not_contains' in expect:
            harness.assert_not_contains(response, *expect['not_contains'])

        if 'json' in expect:
            payload = response.get_json()
            _assert_json_expectation(payload, expect['json'], context=name)

        if 'db' in expect:
            db_expect = expect['db']
            if isinstance(db_expect, list):
                for item in db_expect:
                    _assert_db(harness, item, context=name)
            else:
                _assert_db(harness, db_expect, context=name)

        if 'audit' in expect:
            audit = expect['audit']
            model = audit.get('model', 'AuditLog')
            where = audit.get('where') or {}
            if 'exists' not in audit:
                audit = {**audit, 'exists': True}
            _assert_db(harness, {'model': model, 'where': where, 'exists': audit.get('exists'),
                                  'count': audit.get('count')}, context=f'{name} audit')

        if 'golden' in expect:
            golden_name = expect['golden']
            if payload is None:
                try:
                    payload = response.get_json()
                except Exception:
                    payload = {'status': response.status_code,
                               'headers': dict(response.headers),
                               'body': response.get_data(as_text=True)}
            assert_golden(golden_name, payload, golden_dir=golden_dir)

        if 'golden_body' in expect:
            assert_golden(expect['golden_body'], response.get_data(as_text=True), golden_dir=golden_dir)

    finally:
        if ctx:
            ctx.__exit__(None, None, None)


def run_spec_file(path: str | Path, *, golden_dir: str | Path | None = None,
                  update_goldens: bool | None = None) -> list[CaseResult]:
    spec_path = Path(path).resolve()
    spec = _load_yaml(spec_path)
    base = spec_path.parent
    repo_root = Path(__file__).resolve().parents[2]

    project = _resolve(base, spec.get('project'))
    if project is None and spec.get('project'):
        project = _resolve(repo_root, spec.get('project'))
    config = spec.get('config') or {}

    pages_dir = _resolve(base, config.get('pages_dir')) or (
        _resolve(repo_root, config.get('pages_dir')) if config.get('pages_dir') else None)
    db_dir = _resolve(base, config.get('db_dir')) or (
        _resolve(repo_root, config.get('db_dir')) if config.get('db_dir') else None)
    db_manifest = _resolve(base, config.get('db_manifest')) or (
        _resolve(repo_root, config.get('db_manifest')) if config.get('db_manifest') else None)

    # golden dir default: next to spec or tests/goldens
    gdir = Path(golden_dir) if golden_dir else (base / 'goldens')
    if update_goldens is None:
        update_goldens = os.environ.get('QF_UPDATE_GOLDENS') == '1'
    if update_goldens:
        os.environ['QF_UPDATE_GOLDENS'] = '1'

    harness = QFAppHarness(
        project_root=project,
        pages_dir=pages_dir,
        db_dir=db_dir,
        db_manifest=db_manifest,
        packs=config.get('packs'),
        seed_profile=config.get('seed_profile'),
        database_url=config.get('database_url'),
        config_name=config.get('config_name', 'development'),
        auto_migrate=bool(config.get('auto_migrate', False)),
    )

    results: list[CaseResult] = []
    try:
        harness.boot(reset_db=not bool(config.get('no_reset_db', False)))
        # default login as admin when available
        if config.get('login', True):
            try:
                harness.login(config.get('login_actor', 'admin'))
            except Exception:
                pass

        for fixture in spec.get('fixtures') or []:
            if isinstance(fixture, str):
                fpath = _resolve(base, fixture) or _resolve(repo_root, fixture)
                harness.load_fixture(fpath)
            else:
                harness.load_fixture(fixture)

        for case in spec.get('cases') or []:
            name = case.get('name', '<unnamed case>')
            try:
                _run_case(harness, case, spec_path=spec_path, golden_dir=gdir)
                results.append(CaseResult(name=name, ok=True))
                print(f'  OK  {name}')
            except Exception as e:
                tb = traceback.format_exc()
                detail = str(e)
                results.append(CaseResult(name=name, ok=False, error=detail, detail=tb))
                print(f'  FAIL {name}')
                print(f'       {detail.splitlines()[0]}')
                # continue to report all failures? Better fail fast with clear diff.
                # But also useful to see all; fail fast is clearer. We'll fail fast.
                raise SpecFailure(
                    f'{spec_path}:{name}: {detail}\n\nTraceback:\n{tb}') from e
    finally:
        harness.close()
    return results


def run_specs(paths: list[str | Path], *, golden_dir: str | Path | None = None,
              update_goldens: bool | None = None) -> int:
    """Run one or more spec files or directories. Returns exit code."""
    spec_files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            spec_files.extend(sorted(path.glob('qf_*.yaml')))
            spec_files.extend(sorted(path.glob('*_test.yaml')))
            spec_files.extend(sorted(path.glob('*_spec.yaml')))
        else:
            spec_files.append(path)
    # de-dupe
    seen = set()
    unique = []
    for p in spec_files:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            unique.append(p)
    spec_files = unique
    if not spec_files:
        print('No QF spec files found.')
        return 1

    failed = 0
    total = 0
    for spec_file in spec_files:
        print(f'== {spec_file} ==')
        try:
            results = run_spec_file(spec_file, golden_dir=golden_dir, update_goldens=update_goldens)
            total += len(results)
        except SpecFailure as e:
            failed += 1
            print(str(e))
            return 1
        except Exception as e:
            failed += 1
            traceback.print_exc()
            print(f'ERROR: {spec_file}: {e}')
            return 1
    print(f'QF TESTS PASSED ({total} cases in {len(spec_files)} spec files)')
    return 0
