"""QF declarative app testing SDK regressions.

Covers: temp app/DB harness, actor factories, page/action helpers, widget
assertions, DB side effects, permission matrix, golden snapshots, freeze_time,
schema/migration validation, and the declarative YAML spec runner.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qf_testing import (Actor, QFAppHarness, SnapshotStore, TestFailure,
                        freeze_time, run_permission_matrix, run_yaml_specs)

BEND = Path('/home/runner/workspace/GoodWill/state/bend/bin/bend')
BEND_ENV = {'BEND_BIN': str(BEND)} if BEND.exists() else {}


def ok(msg):
    print(f"OK {msg}")


# --- 1. Harness against the warehouse example (isolated temp DB) ------------
with QFAppHarness(project_dir=ROOT / 'examples/warehouse_erp',
                  packs='core_platform', seed_profile='warehouse',
                  extra_env=BEND_ENV) as h:
    login = h.login('admin', 'admin123')
    h.assert_status(login, 302)
    h.assert_redirect(login, contains='/')

    # page render + widget markers
    page = h.page('warehouse.items')
    h.assert_status(page, 200)
    h.assert_no_traceback(page)
    h.assert_contains(page, 'Items', 'New item')

    # action success + DB side effect
    resp = h.action('warehouse.items', 'warehouse.item.create', data={
        'sku': 'SDK-1', 'name': 'SDK Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
    })
    h.assert_status(resp, 302)
    h.assert_redirect(resp, contains='/q/warehouse.items')
    rows = h.query_model('Items', {'sku': 'SDK-1'})
    assert len(rows) == 1
    assert rows[0]['name'] == 'SDK Widget'
    ok('harness: page/action/DB side effect (warehouse example)')

    # validation error
    bad = h.action('warehouse.items', 'warehouse.item.create', data={'sku': 'SDK-BAD', 'name': ''})
    h.assert_status(bad, 200)
    h.assert_contains(bad, 'required')
    assert h.count_model('Items', {'sku': 'SDK-BAD'}) == 0
    ok('harness: validation error leaves no DB row')

    # permission denial (anonymous)
    h.logout()
    anon = h.get('/q/warehouse.items', follow_redirects=False)
    h.assert_status(anon, 302)
    h.assert_redirect(anon, contains='/auth/login')
    ok('harness: anonymous permission denial redirects to login')

    # widget assertions on dashboard
    h.login('admin', 'admin123')
    dash = h.page('home.dashboard')
    h.assert_status(dash, 200)
    h.assert_widget(dash, title='Warehouse', text='Items')
    ok('harness: widget assertion')

    # schema/migration validation
    status = h.schema_status()
    assert isinstance(status, dict)
    missing = status.get('missing_tables') or []
    assert not missing, missing
    mig = h.migration_status()
    assert isinstance(mig, dict)
    ok('harness: schema/migration status helpers')


# --- 2. Permission matrix ---------------------------------------------------
matrix_results = run_permission_matrix(
    project=str(ROOT / 'examples/warehouse_erp'),
    packs='core_platform',
    seed_profile='warehouse',
    actors=[
        {'username': 'admin', 'password': 'admin123', 'role': 'Admin', 'permissions': ['view_dashboard', 'manage_data']},
    ],
    checks=[
        {'name': 'admin can view items', 'actor': 'admin',
         'request': {'method': 'GET', 'page': 'warehouse.items'}, 'expect': {'status': 200}},
        {'name': 'admin can view dashboard', 'actor': 'admin',
         'request': {'method': 'GET', 'page': 'home.dashboard'}, 'expect': {'status': 200}},
    ],
)
failed = [r for r in matrix_results if not r.ok]
assert not failed, [(r.name, r.message) for r in failed]
ok(f'permission matrix: {len(matrix_results)} checks passed')


# --- 3. Golden snapshots ----------------------------------------------------
snap_path = Path('/tmp/qf-test-snap.json')
if snap_path.exists():
    snap_path.unlink()
store = SnapshotStore(snap_path, update=True)
store.assert_match('demo.shape', {'count': 1, 'rows': [{'id': 1, 'name': 'x'}]})
store.save()
assert snap_path.exists()
store2 = SnapshotStore(snap_path, update=False)
store2.assert_match('demo.shape', {'count': 1, 'rows': [{'id': 1, 'name': 'x'}]})
try:
    store2.assert_match('demo.shape', {'count': 2, 'rows': []})
    raise AssertionError('mismatch should fail')
except TestFailure as e:
    assert 'mismatch' in str(e).lower() or 'diff' in str(e).lower()
ok('golden snapshots: save/assert/mismatch diff')


# --- 4. freeze_time ---------------------------------------------------------
from datetime import datetime, timezone
with freeze_time('2026-06-15T10:30:00Z') as frozen:
    # our harness patches datetime references; verify the context object
    now = frozen.now(timezone.utc)
    assert now.year == 2026 and now.month == 6 and now.day == 15
    assert now.hour == 10 and now.minute == 30
ok('freeze_time: deterministic clock')


# --- 5. Declarative YAML spec runner (warehouse example) --------------------
spec = ROOT / 'examples/warehouse_erp/tests/qf_smoke.yaml'
total, failed_count, _ = run_yaml_specs([str(spec)], update_golden=True, verbose=False, isolated=True)
assert total >= 6, total
assert failed_count == 0, failed_count
ok(f'declarative YAML spec: {total} cases passed')


# --- 6. Runner exits non-zero on failure (diff output) ----------------------
bad_spec = Path('/tmp/qf_bad_spec.yaml')
bad_spec.write_text('''
name: bad spec
project: examples/warehouse_erp
config:
  packs: core_platform
  seed_profile: warehouse
cases:
  - name: missing text
    actor: admin
    request: {method: GET, page: warehouse.items}
    expect:
      status: 200
      contains: ["THIS STRING DOES NOT EXIST"]
''', encoding='utf-8')
# run in subprocess to avoid state issues
cmd = [sys.executable, '-m', 'qf_testing._run_one', str(bad_spec)]
proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                      env={**os.environ, 'PYTHONPATH': str(ROOT)})
assert proc.returncode != 0, proc.stdout + proc.stderr
out = proc.stdout + proc.stderr
assert 'FAIL' in out
assert 'THIS STRING DOES NOT EXIST' in out
ok('runner: non-zero exit and readable failure diff/location on mismatch')

print('QF TESTING SDK TESTS PASSED')
