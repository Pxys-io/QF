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
  qf/db/tables/accounting.yaml    16 generic accounting kernel tables
  qf/db/relations/*.yaml          named relations
  qf/db/permissions/crud.yaml     table-level CRUD contract
  qf/db/permissions/rules.yaml    row/field equations (Firestore style)
  qf/services/accounting.yaml     generic accounting service contracts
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
- Accounting (journals, trial balance, P&L, balance sheet, chart of accounts)
  with **Post to GL** row actions on sales and purchase orders.

## Widgets and guide

Dashboard widgets are declared in `pages/home_dashboard.yaml` (`widgets:`)
and reused from `pages/_shared.yaml`; the `warehouse.overview` dashboard view
composes them with `widgets: [...]`. See
[`docs/qf-erp-guide.md`](../../docs/qf-erp-guide.md) for the full
"Build an ERP module in QF" guide covering pages, widgets, queries, commands,
declarative tables/permissions, Bend laws and the builder workflow.

## Why it is a QF project

- Tables/relations/permissions are all in `qf/db/*.yaml` (schema applied by `manage.py reset-db`).
- Pages, queries, forms, commands and redirects are all `pages/*.yaml`.
- Login branding, top-bar groups and the sidebar are `qf/app.yaml` and
  `qf/navigation.yaml` — no hospital links in the UI.
- The only Python is the QF engine and the generic `core_platform` pack.
- Run with `QF_PACKS=core_platform`; the healthcare pack is not loaded.

## Verified

```text
.venv/bin/python tests/warehouse_erp.py
OK warehouse pages render 13
OK native item.create
OK native warehouse.create
OK native location.create
OK native supplier/customer create
OK native stock.adjust upsert + movement child
OK native purchase_order.create
OK native sales_order.create
OK native shipment.create
OK warehouse sale/purchase post to the generic accounting GL
OK warehouse commands are pure QF (generic accounting capability reused)
WAREHOUSE ERP TESTS PASSED
```

- 53 tables created (26 core + 11 warehouse + 16 accounting); no `clinics`
  table is created because the healthcare pack is not loaded.
- ORM models are generated from `qf/db/tables/warehouse.yaml` and
  `qf/db/tables/accounting.yaml`.
- Warehouse commands are pure QF; GL posting reuses the generic
  `accounting.document.post` domain capability through a QF command contract.
- `QF_SEED_PROFILE=warehouse` seeds a demo chart of accounts (including a closed
  FY2025 period), 2026 fiscal quarters, currencies, tax codes, cost centres and
  posting rules.
- `tests/warehouse_erp.py` validates the example's declared accounting services
  and proves sales/purchase orders post balanced journals to the GL, duplicate
  posting is refused and a restricted `User` cannot post.
- The test is part of `tests/run_all.sh`.
