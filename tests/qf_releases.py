"""QF release/environment promotion tests.

Covers draft isolation, publish atomicity, diff correctness, rollback,
validation/migration gates, per-tenant publish, and concurrent publish lock.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Import module directly to avoid pulling flask/app package side effects.
import importlib.util
spec = importlib.util.spec_from_file_location(
    'qf_releases', ROOT / 'hms' / 'services' / 'qf_releases.py')
qf_releases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qf_releases)
ReleaseError = qf_releases.ReleaseError


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _make_project(base: Path) -> Path:
    root = base / 'proj'
    (root / 'pages').mkdir(parents=True)
    (root / 'qf' / 'db' / 'tables').mkdir(parents=True)
    (root / 'qf' / 'db' / 'permissions').mkdir(parents=True)
    (root / 'qf' / 'db' / 'migrations').mkdir(parents=True)
    _write(root / 'app.yaml', "app:\n  name: Demo\n  icon: fas fa-cube\n")
    _write(root / 'navigation.yaml', "navigation:\n  groups: []\n")
    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 1\nstatus: published\nname: Home\n"
           "page:\n  title: Home\n  tabs:\n    - {key: main, label: Main, view: home.main, default: true}\n"
           "views:\n  home.main:\n    type: dashboard\n    widgets: []\n")
    _write(root / 'qf' / 'db' / 'manifest.yaml', "version: 1\nname: demo\npaths:\n  tables: tables\n  relations: relations\n  migrations: migrations\n  permissions: permissions\npacks:\n  app:\n    tables: [app.yaml]\n    relations: []\n")
    _write(root / 'qf' / 'db' / 'tables' / 'app.yaml', "version: 1\ntables:\n  items:\n    columns:\n      id: {type: integer, primary_key: true}\n      name: {type: string}\n")
    _write(root / 'qf' / 'db' / 'permissions' / 'crud.yaml', "version: 1\ntables: {}\n")
    _write(root / 'qf' / 'db' / 'permissions' / 'rules.yaml', "version: 1\nrules: {}\n")
    _write(root / 'qf' / 'db' / 'migrations' / '0001-baseline.yaml', "id: 0001-baseline\ndescription: baseline\noperations: []\n")
    return root


def test_draft_isolation_and_publish():
    base = Path('/tmp/qf-releases-test-draft')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)

    # publish to prod
    res = qf_releases.publish(root, 'prod', author='tester', note='initial')
    assert res['ok'] and not res['noop']
    release_id = res['release']['id']
    snap = qf_releases.snapshot_dir(root, release_id)
    assert (snap / 'pages' / 'home.yaml').is_file()

    # edit workspace draft
    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 1\nstatus: published\nname: Home Draft Changed\n"
           "page:\n  title: Home Changed\n  tabs:\n    - {key: main, label: Main, view: home.main, default: true}\n"
           "views:\n  home.main:\n    type: dashboard\n    widgets: []\n")

    # prod pointer still points to old snapshot; snapshot content unchanged
    pointer = qf_releases.get_pointer(root, 'prod', '*')
    assert pointer['release_id'] == release_id
    snap_text = (snap / 'pages' / 'home.yaml').read_text()
    assert 'Home Draft Changed' not in snap_text
    assert 'Home Changed' not in snap_text

    # workspace diff shows change against prod
    diff = qf_releases.diff_workspace_against_release(root, release_id)
    assert diff['has_changes']
    changed_paths = [c['path'] if isinstance(c, dict) else c for c in diff.get('changed', [])]
    assert 'pages/home.yaml' in changed_paths

    # staging unaffected (no pointer)
    assert qf_releases.get_pointer(root, 'staging', '*') is None

    # publish to staging picks up draft
    res2 = qf_releases.publish(root, 'staging', author='tester', note='stage draft')
    assert res2['ok']
    snap2 = qf_releases.snapshot_dir(root, res2['release']['id'])
    assert 'Home Draft Changed' in (snap2 / 'pages' / 'home.yaml').read_text()
    # prod still unchanged
    assert 'Home Draft Changed' not in (snap / 'pages' / 'home.yaml').read_text()
    print('OK draft isolation and publish')


def test_diff_and_impact():
    base = Path('/tmp/qf-releases-test-diff')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    r1 = qf_releases.publish(root, 'prod', author='t', note='r1')['release']['id']

    # change page + add migration
    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 2\nstatus: published\nname: Home v2\n"
           "page:\n  title: Home v2\n  tabs:\n    - {key: main, label: Main, view: home.main, default: true}\n"
           "    - {key: extra, label: Extra, view: home.extra}\n"
           "views:\n  home.main:\n    type: dashboard\n    widgets: []\n  home.extra:\n    type: dashboard\n    widgets: []\n")
    _write(root / 'qf' / 'db' / 'migrations' / '0002-add.yaml', "id: 0002-add\ndescription: add\noperations: []\n")

    diff = qf_releases.diff_workspace_against_release(root, r1)
    assert diff['has_changes']
    changed_paths = [c['path'] if isinstance(c, dict) else c for c in diff['changed']]
    assert 'pages/home.yaml' in changed_paths
    assert 'qf/db/migrations/0002-add.yaml' in diff['added']
    impact = diff['impact']
    assert 'pages/home.yaml' in impact['pages']
    assert any('0002-add' in p for p in impact['migrations'])
    # summary contains tab/view changes
    home_change = [c for c in diff['changed'] if isinstance(c, dict) and c['path'] == 'pages/home.yaml'][0]
    summary = ' '.join(home_change.get('summary') or [])
    assert 'tab added' in summary or 'view added' in summary
    print('OK diff and impact')


def test_validation_and_migration_gate():
    base = Path('/tmp/qf-releases-test-gates')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    qf_releases.publish(root, 'prod', author='t', note='r1')

    # invalid YAML blocks publish
    _write(root / 'pages' / 'bad.yaml', "key: [oops\n")
    try:
        qf_releases.publish(root, 'prod', author='t', note='bad')
        raise AssertionError('expected validation failure')
    except ReleaseError as exc:
        assert 'validation' in str(exc).lower()
    # pointer unchanged
    items = qf_releases.list_snapshots(root, env='prod')
    assert len(items) == 1

    # fix YAML, but add migration -> requires approval
    _write(root / 'pages' / 'bad.yaml',
           "key: bad.page\nversion: 1\nstatus: published\nname: Bad\npage:\n  title: Bad\n  tabs: []\nviews: {}\n")
    _write(root / 'qf' / 'db' / 'migrations' / '0002-new.yaml', "id: 0002-new\ndescription: new\noperations: []\n")
    try:
        qf_releases.publish(root, 'prod', author='t', note='needs approval')
        raise AssertionError('expected migration gate')
    except ReleaseError as exc:
        assert 'migration approval' in str(exc).lower()
    assert len(qf_releases.list_snapshots(root, env='prod')) == 1

    # explicit approval allows publish
    res = qf_releases.publish(root, 'prod', author='t', note='approved', allow_migrations=True)
    assert res['ok']
    assert len(qf_releases.list_snapshots(root, env='prod')) == 2
    print('OK validation and migration gate')


def test_rollback():
    base = Path('/tmp/qf-releases-test-rollback')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    r1 = qf_releases.publish(root, 'prod', author='t', note='r1')['release']['id']

    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 2\nstatus: published\nname: Home V2\npage:\n  title: V2\n  tabs: []\nviews: {}\n")
    r2 = qf_releases.publish(root, 'prod', author='t', note='r2')['release']['id']
    assert r1 != r2
    assert qf_releases.get_pointer(root, 'prod', '*')['release_id'] == r2

    # rollback to r1
    rb = qf_releases.rollback(root, 'prod', release_id=r1, author='t', note='rollback')
    assert rb['ok'] and not rb['noop']
    assert qf_releases.get_pointer(root, 'prod', '*')['release_id'] == r1

    # snapshot r1 content is exact original
    snap1 = qf_releases.snapshot_dir(root, r1)
    assert 'Home V2' not in (snap1 / 'pages' / 'home.yaml').read_text()
    assert 'name: Home' in (snap1 / 'pages' / 'home.yaml').read_text()

    # audit records rollback
    audit = (root / 'releases' / 'audit.jsonl').read_text()
    assert '"action": "rollback"' in audit
    print('OK rollback')


def test_per_tenant_publish():
    base = Path('/tmp/qf-releases-test-tenant')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    r_base = qf_releases.publish(root, 'prod', tenant='*', author='t', note='base')['release']['id']

    # tenant-specific change
    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 2\nstatus: published\nname: Tenant Home\npage:\n  title: Tenant\n  tabs: []\nviews: {}\n")
    r_tenant = qf_releases.publish(root, 'prod', tenant='hospital-a', author='t', note='tenant a')['release']['id']

    assert qf_releases.get_pointer(root, 'prod', '*')['release_id'] == r_base
    assert qf_releases.get_pointer(root, 'prod', 'hospital-a')['release_id'] == r_tenant
    # unknown tenant inherits wildcard
    inherited = qf_releases.get_pointer(root, 'prod', 'hospital-b')
    assert inherited['release_id'] == r_base
    assert inherited.get('inherited_from') == '*'

    # content differs
    assert 'Tenant Home' in (qf_releases.snapshot_dir(root, r_tenant) / 'pages' / 'home.yaml').read_text()
    assert 'Tenant Home' not in (qf_releases.snapshot_dir(root, r_base) / 'pages' / 'home.yaml').read_text()
    print('OK per-tenant publish')


def test_concurrent_publish_lock():
    base = Path('/tmp/qf-releases-test-lock')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    qf_releases.publish(root, 'prod', author='t', note='base')

    results = []
    errors = []

    def worker(i):
        try:
            # each worker makes a distinct change so snapshots differ
            _write(root / 'pages' / f'w{i}.yaml',
                   f"key: w.{i}\nversion: 1\nstatus: published\nname: W{i}\npage:\n  title: W{i}\n  tabs: []\nviews: {{}}\n")
            res = qf_releases.publish(root, 'prod', author=f't{i}', note=f'w{i}')
            results.append(res)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # no crashes; some publishes may noop or succeed depending on timing, but
    # pointer must reference an existing snapshot and audit must be valid jsonl.
    assert not errors, errors
    pointer = qf_releases.get_pointer(root, 'prod', '*')
    assert pointer and pointer.get('release_id')
    snap = qf_releases.snapshot_dir(root, pointer['release_id'])
    assert snap.is_dir()
    # audit lines are valid JSON
    for line in (root / 'releases' / 'audit.jsonl').read_text().splitlines():
        if line.strip():
            json.loads(line)
    print('OK concurrent publish lock')


def test_runtime_resolution():
    base = Path('/tmp/qf-releases-test-resolve')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    r1 = qf_releases.publish(root, 'prod', author='t', note='r1')['release']['id']

    workspace_pages = [str(root / 'pages')]
    # no env active => workspace
    os.environ.pop('QF_RELEASE_ENV', None)
    os.environ.pop('QF_RELEASE_TENANT', None)
    os.environ.pop('QF_ENV', None)
    assert qf_releases.resolve_page_dirs(workspace_pages) == workspace_pages

    # prod active => snapshot
    os.environ['QF_RELEASE_ENV'] = 'prod'
    resolved = qf_releases.resolve_page_dirs(workspace_pages)
    assert resolved != workspace_pages
    assert resolved[0].endswith('/pages')
    assert r1 in resolved[0]
    assert Path(resolved[0]).is_dir()

    # rollback switches resolved snapshot
    _write(root / 'pages' / 'home.yaml',
           "key: home.dashboard\nversion: 2\nstatus: published\nname: V2\npage:\n  title: V2\n  tabs: []\nviews: {}\n")
    r2 = qf_releases.publish(root, 'prod', author='t', note='r2')['release']['id']
    resolved2 = qf_releases.resolve_page_dirs(workspace_pages)
    assert r2 in resolved2[0]
    qf_releases.rollback(root, 'prod', release_id=r1, author='t', note='back')
    resolved_back = qf_releases.resolve_page_dirs(workspace_pages)
    assert r1 in resolved_back[0]
    # workspace still has v2
    assert 'V2' in (root / 'pages' / 'home.yaml').read_text()
    # snapshot r1 does not
    assert 'V2' not in (Path(resolved_back[0]) / 'home.yaml').read_text()

    os.environ.pop('QF_RELEASE_ENV', None)
    print('OK runtime resolution')


def test_release_env_fail_closed():
    base = Path('/tmp/qf-releases-test-failclosed')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    workspace_pages = [str(root / 'pages')]
    workspace_qf = root / 'qf'

    # staging active but no pointer => must NOT return workspace
    os.environ['QF_RELEASE_ENV'] = 'staging'
    os.environ.pop('QF_RELEASE_TENANT', None)
    resolved = qf_releases.resolve_page_dirs(workspace_pages)
    assert resolved != workspace_pages
    assert not Path(resolved[0]).exists()

    resolved_qf = qf_releases.resolve_qf_dir(workspace_qf)
    assert resolved_qf != workspace_qf
    assert not resolved_qf.exists()

    # QF_ENV also activates fail-closed
    os.environ.pop('QF_RELEASE_ENV', None)
    os.environ['QF_ENV'] = 'prod'
    resolved2 = qf_releases.resolve_page_dirs(workspace_pages)
    assert resolved2 != workspace_pages
    assert not Path(resolved2[0]).exists()

    # dev remains draft workspace
    os.environ['QF_RELEASE_ENV'] = 'dev'
    assert qf_releases.resolve_page_dirs(workspace_pages) == workspace_pages
    os.environ.pop('QF_RELEASE_ENV', None)
    os.environ.pop('QF_ENV', None)
    print('OK release env fail closed')


def test_builder_layout_qf_dir_resolution():
    base = Path('/tmp/qf-releases-test-builder-layout')
    shutil.rmtree(base, ignore_errors=True)
    root = _make_project(base)
    # builder run.sh sets QF_APP_DIR=<project root> (root contains pages/ and qf/)
    r1 = qf_releases.publish(root, 'prod', author='t', note='r1')['release']['id']
    os.environ['QF_RELEASE_ENV'] = 'prod'
    resolved = qf_releases.resolve_qf_dir(root)
    assert resolved != root
    # app.yaml should be at snapshot root for builder layout
    assert (resolved / 'app.yaml').is_file()
    assert (resolved / 'navigation.yaml').is_file()
    assert (resolved / 'pages').is_dir()
    os.environ.pop('QF_RELEASE_ENV', None)
    print('OK builder layout qf dir resolution')


def main():
    tests = [
        test_draft_isolation_and_publish,
        test_diff_and_impact,
        test_validation_and_migration_gate,
        test_rollback,
        test_per_tenant_publish,
        test_concurrent_publish_lock,
        test_runtime_resolution,
        test_release_env_fail_closed,
        test_builder_layout_qf_dir_resolution,
    ]
    for test in tests:
        test()
    print(f'ALL {len(tests)} QF RELEASE TESTS PASSED')


if __name__ == '__main__':
    main()
