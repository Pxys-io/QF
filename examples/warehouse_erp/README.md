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
  qf/db/tables/warehouse.yaml     21 warehouse tables (incl. inventory depth)
  qf/db/relations/warehouse.yaml  named relations
  qf/db/permissions/crud.yaml     table-level CRUD contract
  qf/db/permissions/rules.yaml    row/field equations (Firestore style)
  pages/                          QF pages + global queries/commands
```

## Pages

- Warehouse overview (dashboard with metric KPIs, quick actions, recent-items
  list, shared recent-shipments list, low-stock/expiring lists, valuation and
  stocktake KPIs and a stock-by-item chart)
- Items (list/create/edit, tracking flags, costing method, reorder policy)
- Warehouses + locations
- Stock on hand, receive, issue, reserve/release, quarantine and adjustment
- Inventory reports (stock dimensions, low stock, expiring batches, batches,
  valuation, ledger, valuation layers, accounting hooks, purchase requisitions,
  UoM conversions and reorder generation)
- Transfers (list, board, dispatch and receive with in-transit state)
- Stocktakes (list, lines, create, count and approve)
- Returns and RMA (customer/supplier returns, requested RMA receipt)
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

## Inventory depth (E2)

The example includes ERP-grade inventory: FIFO valuation layers and
weighted-average costing, COGS/accounting posting hooks (`accounting_postings`),
batches/lots/serials/expiry, reservations, transfers with an in-transit state,
stocktakes with count/approval/variance adjustment, customer/supplier returns
and RMA receipt, quarantine status, reorder suggestions/purchase requisitions
and UoM conversions. Every E2 inventory command is guarded by
`required`/`validate`, Bend `law`/`law_args`, state `bend_law` checks inside a
`with_lock` lock, and audit events. See `docs/qf-erp-guide.md` section 9 for the
command, invariant and query overview. The generic `command` step primitive lets
one QF command compose another registered command with its full contract (used
by legacy `warehouse.stock.adjust` to route through safe receive/issue).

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

- 47 tables created (26 core + 21 warehouse); no `clinics` table is created,
  because the healthcare pack is not loaded.
- ORM models are generated from `qf/db/tables/warehouse.yaml`.
- Every warehouse command resolves to no Python connector.
- `tests/warehouse_erp.py`, `tests/warehouse_inventory.py`,
  `tests/bend_warehouse.py` and `tests/qf_erp_widgets.py` are part of
  `tests/run_all.sh`.
- `tests/warehouse_inventory.py` proves FIFO/weighted-average valuation,
  stock/ledger/valuation/batch invariants, reservations, transfers,
  returns/RMA (customer and supplier), stocktakes, expiry/low-stock alerts,
  reorder requisitions, UoM conversions and concurrent negative-stock refusal.
