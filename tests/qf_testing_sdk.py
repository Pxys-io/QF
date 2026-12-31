"""Targeted tests for the QF declarative app testing SDK (issue #57)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('BEND_BIN', '/home/runner/workspace/GoodWill/state/bend/bin/bend')

from qf.testing import (Actor, QFAppHarness, assert_golden,  # noqa: E402
                        permission_matrix_cases, run_spec_file)
from qf.testing.spec import SpecFailure  # noqa: E402


def ok(name):
    print(f'OK {name}')


# 1) Harness: isolated warehouse app, page/action/query/DB assertions
with QFAppHarness(project_root=ROOT / 'examples/warehouse_erp') as h:
    h.login('admin')

    # page assertion
    h.assert_page('warehouse.items', status=200, contains=['Items'])
    ok('harness page assertion')

    # action + DB side effect
    h.assert_action('warehouse.items', 'warehouse.item.create', data={
        'sku': 'SDK-1', 'name': 'SDK Item', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
    }, status=302, redirect_contains='/q/warehouse.items')
    assert h.count('Items', sku='SDK-1') == 1
    assert h.scalar('Items', 'name', sku='SDK-1') == 'SDK Item'
    ok('harness action + DB side effect')

    # validation error: missing required field => form re-render, no new row
    before = h.count('Items')
    resp = h.post_action('warehouse.items', 'warehouse.item.create', data={'name': ''})
    assert resp.status_code == 200
    assert h.count('Items') == before
    ok('harness validation error no side effect')

    # permission denial (unauthenticated)
    h.logout()
    h.assert_permission_denied(page_key='warehouse.items', action='warehouse.item.create',
                               data={'sku': 'NO', 'name': 'No'})
    assert h.count('Items', sku='NO') == 0
    ok('harness permission denial fail-closed')

    # query assertion
    h.login('admin')
    data = h.assert_query('warehouse.dashboard')
    assert 'items' in data and 'stock_units' in data
    ok('harness query assertion')

    # schema validation
    diff = h.validate_schema()
    assert isinstance(diff, dict)
    ok('harness schema validation')


# 2) Declarative spec runner (warehouse example)
spec = ROOT / 'examples/warehouse_erp/tests/qf_warehouse.yaml'
results = run_spec_file(spec)
assert results and all(r.ok for r in results)
ok('declarative spec runner (warehouse example)')


# 3) Golden assertion + update workflow
golden_dir = Path('/tmp/qf-golden-test')
golden_dir.mkdir(parents=True, exist_ok=True)
for p in golden_dir.glob('*.json'):
    p.unlink()
path = assert_golden('sample', {'b': 1, 'a': 2}, golden_dir=golden_dir, update=True)
assert path.exists()
assert_golden('sample', {'a': 2, 'b': 1}, golden_dir=golden_dir)  # normalized order
try:
    assert_golden('sample', {'a': 999}, golden_dir=golden_dir)
    raise SystemExit('golden mismatch should have failed')
except AssertionError as e:
    assert 'Golden mismatch' in str(e)
    assert 'QF_UPDATE_GOLDENS=1' in str(e)
ok('golden assertion + update/approve workflow')


# 4) Permission matrix generator (runs against loaded pages)
# Build a harness so the pages are registered in app context.
with QFAppHarness(project_root=ROOT / 'examples/warehouse_erp') as h:
    h.login('admin')
    cases = permission_matrix_cases(kinds=('page', 'action'))
    assert isinstance(cases, list)
    # at least the warehouse actions/pages should be present
    names = {c.name for c in cases}
    assert any(n.startswith('action:warehouse.items:') for n in names)
    ok(f'permission matrix generator ({len(cases)} cases)')

# 5) CLI entry point exits non-zero on failure and prints location/diff
bad = Path('/tmp/qf-bad-spec.yaml')
bad.write_text('version: 1\nproject: examples/warehouse_erp\ncases:\n  - name: bad\n    page: {key: home.dashboard}\n    expect: {status: 404}\n', encoding='utf-8')
proc = subprocess.run([sys.executable, '-m', 'qf.testing', str(bad)],
                      cwd=ROOT, env={**os.environ, 'BEND_BIN': os.environ.get('BEND_BIN', '')},
                      capture_output=True, text=True)
assert proc.returncode != 0
out = proc.stdout + proc.stderr
assert 'bad' in out
assert ('Expected HTTP 404' in out) or ('FAIL' in out)
ok('CLI non-zero failure with readable location')

print('\nQF testing SDK tests passed.')
