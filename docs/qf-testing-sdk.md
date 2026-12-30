# QF Testing SDK (P1.21)

`qf.testing` / `qf_testing` provides a first-class test kit for QF app
definitions. It runs against isolated temp SQLite DBs with no external
services.

## Python harness

```python
from qf_testing import QFAppHarness, Actor, freeze_time

with QFAppHarness(project_dir='examples/warehouse_erp',
                  packs='core_platform', seed_profile='warehouse') as h:
    h.login('admin', 'admin123')

    # page render
    resp = h.page('warehouse.items')
    h.assert_status(resp, 200)
    h.assert_no_traceback(resp)
    h.assert_contains(resp, 'Items')
    h.assert_widget(resp, title='Warehouse')

    # action + DB side effect
    resp = h.action('warehouse.items', 'warehouse.item.create', data={
        'sku': 'SKU-1', 'name': 'Widget', 'uom': 'unit',
        'unit_cost': '10', 'sale_price': '15', 'reorder_level': '5', 'is_active': '1',
    })
    h.assert_status(resp, 302)
    h.assert_redirect(resp, contains='/q/warehouse.items')
    assert h.count_model('Items', {'sku': 'SKU-1'}) == 1

    # schema/migration sanity
    status = h.schema_status()
    mig = h.migration_status()
```

Helpers:
- `QFAppHarness(...)` boots a real app against a temp DB (runs `manage.py reset-db` in a subprocess).
- `h.login()` / `h.login_actor(Actor(...))` / `h.ensure_user()` for role/permission actors.
- `h.page()`, `h.action()`, `h.get()`, `h.post()`, `h.get_json()`, `h.post_json()`.
- Assertions: `assert_status`, `assert_redirect`, `assert_contains`, `assert_not_contains`, `assert_no_traceback`, `assert_widget`.
- DB: `query_model()`, `count_model()`, `load_fixture()`.
- Schema: `schema_status()`, `migration_status()`, `assert_schema_clean()`.
- `freeze_time('2026-01-01T12:00:00Z')` for deterministic clocks.

## Declarative YAML specs

Specs live in `tests/qf_*.yaml` or project `tests/*.yaml` and run via:

```bash
python manage.py qf-test                 # discover tests/qf_*.yaml + examples/**/qf_*.yaml
python manage.py qf-test examples/warehouse_erp/tests/qf_smoke.yaml
python -m qf_testing --update-golden examples/warehouse_erp/tests/qf_smoke.yaml
```

Example (`examples/warehouse_erp/tests/qf_smoke.yaml`):

```yaml
name: Warehouse ERP declarative smoke
project: examples/warehouse_erp
config:
  packs: core_platform
  seed_profile: warehouse
  reset_db: true
actors:
  admin: {username: admin, password: admin123}
cases:
  - name: create item
    actor: admin
    request:
      method: POST
      page: warehouse.items
      action: warehouse.item.create
      data: {sku: SKU-1, name: Widget}
    expect:
      status: 302
      redirect: {contains: /q/warehouse.items}
      db:
        Items:
          where: {sku: SKU-1}
          count: 1
```

Supported `expect` keys: `status`, `redirect`, `contains`/`not_contains`,
`json`/`json_contains` (with `$eq/$contains/$keys/$len/$not_empty`),
`db` (count/exists/contains), `toast`, `audit`, `golden`.

Golden snapshots are stored as `*.golden.json` next to the spec. Approve/update
with `--update-golden`. Failures print a unified diff with case location.

## Permission matrix

```python
from qf_testing import run_permission_matrix

results = run_permission_matrix(
    project='examples/warehouse_erp',
    packs='core_platform',
    seed_profile='warehouse',
    actors=[{'username': 'admin', 'password': 'admin123', 'role': 'Admin', 'permissions': ['manage_data']}],
    checks=[
        {'name': 'admin can view', 'actor': 'admin',
         'request': {'method': 'GET', 'page': 'warehouse.items'}, 'expect': {'status': 200}},
    ],
)
```

## CI integration

`tests/qf_testing.py` exercises the SDK and runs the example declarative spec.
`tests/run_all.sh` includes it in the normal platform suite. Specs run in fresh
subprocesses for DB/file isolation and exit non-zero with readable diffs.
