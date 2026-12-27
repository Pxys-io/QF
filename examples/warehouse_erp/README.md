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
  qf/db/tables/warehouse.yaml     22 warehouse tables
  qf/db/relations/warehouse.yaml  named relations
  qf/db/permissions/crud.yaml     table-level CRUD contract
  qf/db/permissions/rules.yaml    row/field equations (Firestore style)
  pages/                          QF pages + global queries/commands
```

## Pages

- Warehouse overview (dashboard with metric KPIs, inventory value, low stock
  and expiring-batch widgets, quick actions, recent items/shipments and a
  stock-by-item chart)
- Items (list/create/edit with costing, tracking, reorder policy and UoM
  conversions)
- Warehouses + locations
- Stock (on hand, by item, low stock, valuation layers, ledger, COGS
  postings, reservations, receipt, issue, adjust, reserve/release)
- Transfers (list, status board, create, ship in-transit, receive)
- Stocktakes (list, count lines, create, count, approve/adjust)
- Returns (customer returns to stock and supplier returns with valuation)
- Batches & traceability (expiring batches, all batches, serials, movement
  trace, quarantine/expiry status control)
- Reorder (low-stock suggestions, purchase requisition generation and list)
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
OK warehouse pages render 13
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

.venv/bin/python tests/warehouse_inventory.py
OK 17 inventory commands declare law, required and validate
OK 13 warehouse pages and every tab render; all actions are bound
OK item extensions, UoM conversion and master data persisted
OK duplicate SKU is friendly and new items default to untracked
OK negative/malformed stock commands fail closed
OK FIFO valuation, COGS posting and negative issue refusal
OK weighted-average costing and valuation layers
OK multi-layer valuation rounding and wide unit-cost/quantity bounds
OK fractional FIFO consumption preserves exact layer/ledger value
OK batch quantity law, expiry query, quarantine and serial traceability
OK batch-specific valuation, batch status lifecycle and serial ownership guards
OK reservations, double-release guard, reserved transfer check and transfer lifecycle
OK stocktake approve adjustment, no-stock handling, zero-count, stale/idempotency guards
OK customer/supplier returns, low-stock/UI labels, min/max reorder and idempotent requisitions
OK concurrency lock serialized reserve vs issue (one winner)
OK concurrent transfer ship/receive and reservation release refresh under lock
OK concurrent transfer ship vs stock issue serialized on the stock lock
OK concurrent reorder generation is idempotent under the global lock
OK stock on hand, movements, valuation layers and reports reconcile
WAREHOUSE INVENTORY DEPTH TESTS PASSED
```

- 48 tables created (26 core + 22 warehouse); no `clinics` table is created,
  because the healthcare pack is not loaded.
- ORM models are generated from `qf/db/tables/warehouse.yaml`.
- Every warehouse command resolves to no Python connector.
- The test is part of `tests/run_all.sh`.
