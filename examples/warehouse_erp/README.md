# Warehouse ERP — QF-only reference project

A small warehouse ERP built **entirely in Qrokflow YAML**: tables, relations,
migrations, CRUD permissions, rule equations, pages and native commands. There
is no warehouse Python connector; the QF engine plus the `core_platform` pack
(auth/admin/models) runs it.

## Run

```bash
# create/seed the isolated warehouse database
./examples/warehouse_erp/run.sh reset-db

# serve on http://127.0.0.1:5050 (admin / admin123)
./examples/warehouse_erp/run.sh serve
```

## What is inside

```text
examples/warehouse_erp/
  qf/db/tables/core.yaml          generic tables (users, roles, pages, forms...)
  qf/db/tables/warehouse.yaml     11 warehouse tables
  qf/db/relations/warehouse.yaml  named relations
  qf/db/permissions/crud.yaml     table-level CRUD contract
  qf/db/permissions/rules.yaml    row/field equations (Firestore style)
  pages/                          QF pages + global queries/commands
```

## Pages

- Warehouse overview (dashboard with metric KPIs, quick actions, recent-items
  list, shared recent-shipments list and a stock-by-item chart)
- Items (list/create/edit)
- Warehouses + locations
- Stock on hand + adjustment
- Suppliers + customers
- Purchase orders
- Sales orders
- Shipments + status

## Widgets and guide

Dashboard widgets are declared in `pages/home_dashboard.yaml` (`widgets:`)
and reused from `pages/_shared.yaml`; the `warehouse.overview` dashboard view
composes them with `widgets: [...]`. See
[`docs/qf-erp-guide.md`](../../docs/qf-erp-guide.md) for the full
"Build an ERP module in QF" guide covering pages, widgets, queries, commands,
declarative tables/permissions, Bend laws and the builder workflow.

## Why it is a QF project

- Tables/relations/migrations/permissions are all in `qf/db/*.yaml`.
- Pages, queries, forms, commands and redirects are all `pages/*.yaml`.
- Login branding, top-bar groups and the sidebar are `qf/app.yaml` and
  `qf/navigation.yaml` — no hospital links in the UI.
- The only Python is the QF engine and the generic `core_platform` pack.
- Run with `QF_PACKS=core_platform`; the healthcare pack is not loaded.

## Verified

```text
.venv/bin/python tests/warehouse_erp.py
OK warehouse pages render 8
OK native item.create
OK native warehouse.create
OK native location.create
OK native supplier/customer create
OK native stock.adjust upsert + movement child
OK native purchase_order.create
OK native sales_order.create
OK native shipment.create
OK warehouse commands are pure QF (no Python connector)
WAREHOUSE ERP TESTS PASSED
```

## Declarative tests (QF testing SDK)

The example also includes a runnable declarative spec:

```bash
python manage.py qf-test examples/warehouse_erp/tests/qf_smoke.yaml
# or
python -m qf_testing examples/warehouse_erp/tests/qf_smoke.yaml
```

The spec covers success, validation error, permission denial and DB side
effects against an isolated temp SQLite DB. See
[`docs/qf-testing-sdk.md`](../../docs/qf-testing-sdk.md).

- 37 tables created (26 core + 11 warehouse); no `clinics` table is created,
  because the healthcare pack is not loaded.
- ORM models are generated from `qf/db/tables/warehouse.yaml`.
- Every warehouse command resolves to no Python connector.
- The test is part of `tests/run_all.sh`.
