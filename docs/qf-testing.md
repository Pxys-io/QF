# QF App Testing SDK

`qf.testing` is the declarative/programmable test kit for QF apps. It boots an
isolated app against a temp SQLite DB, with no external services.

## Quick start (Python harness)

```python
from qf.testing import QFAppHarness

with QFAppHarness(project_root='examples/warehouse_erp') as h:
    h.login('admin')  # seeded by reset-db for full HMS apps; created for custom projects

    # page / widget assertions
    h.assert_page('warehouse.items', status=200, contains=['Items'])

    # action + DB side effect
    h.assert_action('warehouse.items', 'warehouse.item.create', data={
        'sku': 'SKU-1', 'name': 'Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
    }, status=302, redirect_contains='/q/warehouse.items')
    assert h.count('Items', sku='SKU-1') == 1

    # validation error: no side effect
    before = h.count('Items')
    resp = h.post_action('warehouse.items', 'warehouse.item.create', data={'name': ''})
    assert resp.status_code == 200
    assert h.count('Items') == before

    # permission denial (fail closed)
    h.logout()
    h.assert_permission_denied(page_key='warehouse.items', action='warehouse.item.create', data={})

    # query
    data = h.assert_query('warehouse.dashboard')
    assert 'items' in data
```

## Actors

```python
from qf.testing import Actor
h.ensure_user(Actor(username='viewer', password='viewer123', role='Viewer',
                    permissions=['view_dashboard']))
h.login(Actor(username='viewer', password='viewer123', role='Viewer',
              permissions=['view_dashboard']))
```

## Declarative YAML specs

Place specs in `tests/qf_*.yaml` (or `*_test.yaml` / `*_spec.yaml`). Run:

```bash
python -m qf.testing examples/warehouse_erp/tests
python manage.py qf-test examples/warehouse_erp/tests
python manage.py qf-test tests/qf_my_app.yaml --update-goldens
```

Spec shape:

```yaml
version: 1
name: My app tests
project: ..                 # project root (relative to spec file)

config:
  login: true               # login as admin before cases
  # seed_profile: demo      # optional P1.20 seed profile
  # packs: core_platform    # optional connector packs

fixtures:
  - actors:
      - username: viewer
        password: viewer123
        role: Viewer
        permissions: [view_dashboard]
  - records:
      Items:
        - sku: SEED-1
          name: Seeded

cases:
  - name: create item
    action:
      page: warehouse.items
      name: warehouse.item.create
      data: {sku: SKU-1, name: Widget}
    expect:
      status: 302
      redirect_contains: /q/warehouse.items
      db:
        model: Items
        where: {sku: SKU-1}
        exists: true
        fields: {name: Widget}

  - name: validation error
    action: {page: warehouse.items, name: warehouse.item.create, data: {name: ""}}
    expect:
      status: 200
      db: {model: Items, where: {sku: ""}, exists: false}

  - name: permission denied
    actor: anonymous
    action: {page: warehouse.items, name: warehouse.item.create, data: {sku: X, name: X}}
    expect:
      denied: true

  - name: query contract
    query: {name: warehouse.dashboard}
    expect:
      json:
        contains_keys: [items, stock_units]
```

Case types: `action`, `page`, `query`, `api`, `steps`.
Expectations: `status`, `redirect_contains`, `contains`, `not_contains`, `json`,
`db`, `audit`, `golden`, `golden_body`, `denied`.

## Golden / contract snapshots

```python
from qf.testing import assert_golden
assert_golden('dashboard', data, golden_dir='tests/goldens')
```

Approve/update snapshots:

```bash
QF_UPDATE_GOLDENS=1 python -m qf.testing tests/qf_*.yaml
python manage.py qf-test tests/qf_*.yaml --update-goldens
```

## Permission matrix

```python
from qf.testing import QFAppHarness, permission_matrix_cases
from qf.testing.matrix import assert_cases_fail_closed

with QFAppHarness(project_root='examples/warehouse_erp') as h:
    cases = permission_matrix_cases(kinds=('page', 'action', 'query'))
    assert_cases_fail_closed(h, cases)  # logs out and asserts 401/403/login redirect
```

## Schema/migration validation

```python
with QFAppHarness(project_root='examples/warehouse_erp') as h:
    h.validate_schema()  # raises on missing tables/columns/indexes/type mismatches
```

## Notes

- Harness uses a temp SQLite DB (`/tmp/qf-test-*`) and never touches live DBs.
- For custom projects (`project_root`/`pages_dir`/`db_*`), it builds schema and
  seeds a minimal admin (`admin` / `admin123`) + syncs pages.
- For the full HMS app, it uses `manage.py reset-db` for full parity.
- No JS/browser runtime is required for unit-level assertions; Playwright can be
  layered on top for browser E2E if needed.
