# Build an ERP module in QF

This guide walks through building a warehouse/ERP-style module with **Qrokflow
(QF) only** — declarative tables, relations, permissions, pages, queries,
commands and dashboard widgets. No Python connector is needed. The working
reference is [`examples/warehouse_erp`](../examples/warehouse_erp).

## 1. Project layout

An imported/builder project lives under its project folder (or under
`QF_APP_DIR` for a checked-in example):

```text
my_erp/
  qf/
    app.yaml                  app identity (name, tagline, login copy)
    navigation.yaml           sidebar groups/items
    db/
      manifest.yaml           table/relation packs
      tables/*.yaml           declarative tables
      relations/*.yaml        named relations (has_many / belongs_to ...)
      permissions/
        crud.yaml             table-level CRUD by role
        rules.yaml            row/field rule equations
    services/                 optional qf services
  pages/
    _global.yaml              shared queries + commands
    _shared.yaml              shared widgets (and other reusable defs)
    home_dashboard.yaml       dashboard page with widgets
    items.yaml                list + create/edit forms
    warehouses.yaml           list + hidden form tabs
    ...
```

Run `manage.py reset-db` after changing `qf/db/**` to create the tables and
regenerate ORM models, then sync/validate the pages.

## 2. Page YAML skeleton

Every page document is a YAML map:

```yaml
key: warehouse.items
version: 1
status: published
name: Items
description: Item master and catalogue.
page:
  title: Items
  actions:
    - {type: link, label: New item, icon: 'fas fa-plus',
       page: warehouse.items, tab: new, variant: primary,
       permission: manage_data}
  tabs:
    - key: list
      label: Items
      view: items.list
      permission: view_dashboard
      default: true
    - key: new
      label: New item
      view: items.new
      permission: manage_data
      hidden: true
views: {...}          # view definitions, referenced by tabs/actions
queries: {...}        # optional page-local queries
commands: {...}       # optional page-local commands
actions: {...}        # action registry: command + redirect + permissions
widgets: {...}        # optional display widgets used by dashboard views
exports: {...}        # optional downloadable query exports
field_sets: {...}     # optional reusable form field lists
```

Shared `_*.yaml` fragments may declare `queries:`, `commands:` and (for
`_shared.yaml`) top-level `widgets:` reused by pages.

## 3. Views: list, form, detail, board and dashboard

- **list** — rows table with columns, search, filters and row links:

  ```yaml
  items.list:
    type: list
    query: warehouse.items
    columns:
      - {key: sku, label: SKU}
      - {key: name, label: Item}
      - {key: sale_price, label: Price}
    row_page: warehouse.items
    row_tab: edit
    row_param: item_id
    row_label: Edit
    empty: No items yet.
  ```

- **form** — create/edit form wired to an action (and a `query` when editing):

  ```yaml
  items.new:
    type: form
    action: warehouse.item.create
    submit: Create item
    cancel_page: warehouse.items
    fields:
      - {key: sku, label: SKU, type: text, required: true, col: 3, section: Item}
      - {key: name, label: Item name, type: text, required: true, col: 5, section: Item}
      - {key: is_active, label: Active, type: checkbox, value: '1'}
  ```

- **detail** — single record with fields/details sections.
- **board** — lanes grouped from a board query (`group_by`, `lanes`).
- **dashboard / widget** — a `type: dashboard` view renders `widgets:`; a
  `type: widget` view renders a single `widget:`.

### Display widgets

Widgets live in the page's top-level `widgets:` map (`name -> definition`) or
in shared `_shared.yaml`. Every definition accepts common keys `type`, `title`,
`subtitle`/`description`, `icon`, `col` (1–12, default 4), `permission`,
`params`, `link` (page key) or `url`.

| Type | Extra keys | Purpose |
|---|---|---|
| `metric` | `query`, `value`, `expr`, `format`, `variant`, `empty` | Headline KPI from a summary query key or expression |
| `list` | `query`, `columns`, `limit`, `row_page`, `row_tab`, `row_param`, `row_key`, `empty` | Compact table with optional row link |
| `chart` | `query`, `x`, `y` | Series query or rows charted by x/y |
| `detail` | `query`, `fields`, `empty` | Record card with label/value fields |
| `quick_actions` | `actions` | Buttons with `label`, `icon`, `page`/`tab`/`params` or `url`, `variant`, `permission` |
| `custom` | `key`, `query` | Published QrokflowWidget rendered in a page |

Example — KPI cards, a recent-items list, a chart and quick actions:

```yaml
widgets:
  kpi_items:
    type: metric
    title: Active items
    icon: fas fa-box
    col: 3
    variant: primary
    permission: view_dashboard
    query: warehouse.dashboard   # summary query returning {items: 12, ...}
    value: items
    format: number
    link: warehouse.items

  recent_items:
    type: list
    title: Recent items
    col: 6
    query: warehouse.items
    columns:
      - {key: sku, label: SKU}
      - {key: name, label: Item}
      - {key: sale_price, label: Sale price, format: money}
    limit: 5
    row_page: warehouse.items
    row_tab: edit
    row_param: item_id
    row_key: id
    empty: No items yet.

  stock_chart:
    type: chart
    title: Stock by item
    col: 12
    query: warehouse.stock_by_item  # rows with item_name + quantity
    x: item_name
    y: quantity

  quick_actions:
    type: quick_actions
    title: Quick actions
    col: 12
    actions:
      - {label: New item, icon: 'fas fa-box', page: warehouse.items,
         tab: new, variant: primary, permission: manage_data}

views:
  warehouse.overview:
    type: dashboard
    query: warehouse.dashboard
    widgets:
      - kpi_items
      - recent_items
      - warehouse_recent_shipments   # defined in _shared.yaml
      - stock_chart
      - quick_actions
```

Views may also pass per-instance overrides:
`widgets: [{widget: recent_items, col: 8, params: {warehouse_id: '$warehouse_id'}}]`.
A page may declare a single `widget: kpi_items` instead of a list.

## 4. Native queries and commands

Queries are QF language specs (no Python needed for DB-backed queries):

- `summary` — counts/sums for dashboards and metric widgets:

  ```yaml
  warehouse.dashboard:
    permission: view_dashboard
    summary:
      items: {model: Items, where: {is_active: true}}
      stock_units: {model: StockLevels, sum: quantity}
  ```

- `rows` — list rows with `rows` mapping, `lookups`, `filters`, `search`,
  `order`, `limit`, `paginate: false`.
- `single` — one record for a detail/edit view:
  `single: {model: Items, lookup: {param: item_id, field: id}}`.
- `series` — time/ordered metric points for charts.
- `compose`, `switch`, `union`, `board`, `expand`, `aggregate`, `context`,
  `constant`, `service` cover the remaining query modes.

Commands write data declaratively:

```yaml
commands:
  warehouse.item.create:
    model: Items
    permission: manage_data
    required: [sku, name]
    fields:
      sku: {field: sku, transform: strip}
      name: {field: name, transform: strip}
      unit_cost: {expr: "float(data.get('unit_cost') or 0)"}
      is_active: {field: is_active, transform: bool}
    result: {item_id: row.id}
```

Other operations: `update` (with `lookup`), `upsert` (with `upsert_key`),
`delete`, `soft_delete` (with `active_field`), `settings`, and `service`.
Commands can validate (`validate`, `validate_fields`), write child rows
(`children`), audit (`audit`), emit `events` and map `result` values for
redirects.

Bind a command to a page action under `actions:`:

```yaml
actions:
  warehouse.item.create:
    command: warehouse.item.create
    permission: manage_data
    redirect: {page: warehouse.items}
```

## 5. Declarative tables, relations and permissions

Tables are declared in `qf/db/tables/*.yaml` and listed by pack in
`qf/db/manifest.yaml`:

```yaml
tables:
  items:
    columns:
      id: {type: "integer", primary_key: true, autoincrement: true}
      sku: {type: "string(60)", nullable: false}
      name: {type: "string(200)", nullable: false}
      sale_price: {type: "float", default: 0}
      is_active: {type: "boolean", default: true}
      created_at: {type: "timestamp", default: "current_timestamp"}
    unique_constraints:
      - {name: "uq_items_sku", columns: ["sku"]}
    indexes:
      - {name: "ix_items_categories", columns: ["category_id"]}
    foreign_keys:
      - {columns: ["category_id"], target: "item_categories.id"}
```

Relations in `qf/db/relations/*.yaml` (`has_many` / `belongs_to` with
`from`, `to`, `foreign_key`) document joins for lookups and related views.

Permissions are split into:

- `qf/db/permissions/crud.yaml` — role lists per table and action
  (`create`, `read`, `update`, `delete`).
- `qf/db/permissions/rules.yaml` — Firestore-style row rules
  (`actor.has('manage_data')`) and field-level rules
  (`fields: {items.sale_price: {write: actor.has('manage_data')}}`).

## 6. Bend domain laws

Bend is the hard write guard. Pure Bend law modules live under
`qf/bend/laws/*.bend` and are imported by `qf/bend/LAWS.bend`; run the proof
with `cd qf/bend && bend PROOF.bend`.

- **Service/connector commands** are mapped to a named law in
  `hms/services/qf_bend.py` (`COMMAND_LAWS`); there is no generic fallback.
  A command with no registered law is refused.
- **Declarative page commands** can declare a pure law inline:

  ```yaml
  commands:
    warehouse.stock.adjust:
      model: StockLevels
      permission: manage_data
      law: nonnegative
      law_args:
        - {type: u32, value: {expr: "data.get('quantity')"}}
      law_message: Quantity cannot be negative.
      fields: {...}
  ```

If Bend is unavailable, writes fail closed unless `QF_BEND_REQUIRED=0` is set
explicitly for a degraded environment.

## 7. Builder workflow (Page Studio)

Open the standalone builder (`/builder`, usually on port 5001 in dev), sign in
as an admin, and create or import a project. Then:

1. **Schema** — edit tables/columns/indexes/FKs; **Manifest** lists packs.
2. **Relations** — declarative relations.
3. **Permissions** — CRUD grid plus row/field rules.
4. **Pages** — create a page, then open **Page Studio**:
   - **Overview** — key, name, status, title, subtitle, refresh.
   - **Tabs & header** — tabs, subtabs, header link/action buttons.
   - **Views & fields** — every view type and its columns/fields.
   - **Actions / Queries / Commands / Exports / Field sets** — structured
     editors; advanced and full-YAML modes preserve every language key.
   - **Widgets** — list, create, edit and delete display widgets. Pick a type
     (`metric`, `list`, `chart`, `detail`, `quick_actions`, `custom`), title,
     query (existing page/global query or free text), permission, layout `col`
     and optional link. Full-YAML mode and the advanced YAML box express all
     widget keys (`columns`, `actions`, `fields`, `limit`, `x`, `y`, `params`,
     custom `key`, ...).
   - **View widgets** — the view form has a **Widgets (YAML list)** box (and a
     single-widget shortcut) to attach, override and order page/shared widgets
     on that view; available widget names are listed inline.
   - **Header widgets** — the **Tabs & header** section edits
     `page.header_widgets`, rendering a widget grid above the tab bar on every
     tab of the page.
5. **Raw YAML** — edit the whole page document directly at any time.
6. **Validate page** — checks queries, commands, actions, tabs and views.
7. **Migrations** — generate a baseline or apply declared migrations.
8. **Language** — shows the manifest, vocabulary and parity gaps.

Unknown YAML keys are preserved when editing through structured forms or
full-YAML mode, so newer language features round-trip safely.

## 8. Run the warehouse ERP example

```bash
# create/seed the isolated warehouse database
./examples/warehouse_erp/run.sh reset-db

# serve on http://127.0.0.1:5050 (admin / admin123)
./examples/warehouse_erp/run.sh serve

# end-to-end verification
.venv/bin/python tests/warehouse_erp.py
```

The dashboard (`home.dashboard`) demonstrates metric KPIs from the
`warehouse.dashboard` summary, a shared recent-shipments list from
`pages/_shared.yaml`, a recent-items list, a stock chart from the page-local
`warehouse.stock_by_item` query, and quick-action buttons wired to the real
item/warehouse/purchase-order/sales-order/stock/shipment forms.

## 9. Inventory depth (E2 pack)

The warehouse example extends the simple stock ledger into an ERP-grade
inventory pack. Everything is still declarative QF YAML, steps and Bend laws —
there is no warehouse Python connector.

### 9.1 Schema

`qf/db/tables/warehouse.yaml` adds item-master extensions (`track_batch`,
`track_serial`, `track_expiry`, `costing_method`, `average_cost`,
`reorder_quantity`), ledger dimensions on `stock_movements`
(`warehouse_id`, `batch_id`, `unit_cost`, `total_cost`) and ten tables:

| Table | Purpose |
|---|---|
| `uom_conversions` | item/global UoM conversion factors |
| `stock_batches` | lot/serial/expiry traceability and quarantine status |
| `valuation_layers` | FIFO receipt layers and weighted-average cost pools |
| `stock_reservations` | active/released/fulfilled allocations |
| `stock_transfers` | warehouse/bin transfers with dispatched/received in-transit state |
| `stocktakes`, `stocktake_lines` | count sheets, expected/counted/variance and approval |
| `stock_returns` | customer/supplier returns and requested/received RMA |
| `purchase_requisitions` | reorder suggestions generated as draft requisitions |
| `accounting_postings` | E1 accounting/COGS posting hook outbox (pending/posted) |

### 9.2 Commands and invariants

All E2 inventory commands declare `required`, `validate`, `law`, `law_args` and
`law_message`, use the `with_lock` step primitive on the shared
`inventory:ledger` lock and call `bend_law` state guards inside the lock.
Negative quantities and costs, negative stocktake counts, over-reservation,
over-issue, over-receipt, stocktake loss below active reservations or
quarantined/expired stock and invalid quarantine transitions fail closed.
Quarantined, status-expired and elapsed-expiry batches are excluded from
available stock and FIFO consumption until released. Reservations can be
fulfilled partially or fully (reservation quantity is decremented; release
clears the remainder), and FIFO issues/transfers/returns consume matching
batches and valuation layers in receipt order. Weighted-average pools revalue
from each location's existing pool rather than a global item average. Unit
conversion factors are reference data for the item's base UoM and reject
duplicates.

| Command | Effect | Top-level law + nested Bend guards |
|---|---|---|
| `warehouse.stock.receive` | create batch + valuation layer + receipt movement/posting, update stock | `inventory_receive_ok`; `inventory_tracking_ok`, `inventory_movement_ok`, `inventory_valuation_ok` |
| `warehouse.stock.issue` | consume batches/layers FIFO, post COGS, fulfil optional reservation | `inventory_issue_ok`; `inventory_available_ok`, `inventory_movement_ok`, `inventory_batch_remaining_ok`, `inventory_valuation_ok`, `inventory_release_ok` |
| `warehouse.stock.reserve` / `warehouse.stock.release` | allocate or release stock quantity | `inventory_issue_ok` / `id_ok`; `inventory_available_ok`, `inventory_reserve_ok` / `inventory_release_ok` |
| `warehouse.transfer.create` / `warehouse.transfer.receive` | source -> in-transit -> destination with conserved valuation | `inventory_transfer_ok`; `inventory_available_ok`, `inventory_batch_remaining_ok`, `inventory_movement_ok`, `inventory_valuation_ok` |
| `warehouse.stocktake.create` / `.count` / `.approve` | count sheet, non-negative counts, approval applies variance + posting | `inventory_stocktake_create_ok` / `inventory_count_ok` / `inventory_stocktake_approve_ok`; `inventory_stocktake_create_ok`, `inventory_variance_ok`, `inventory_movement_ok` |
| `warehouse.return.create` / `.receive` | customer return inbound or supplier return outbound (RMA can be deferred) | `inventory_return_ok`; `inventory_tracking_ok`, `inventory_return_ok`, `inventory_movement_ok` |
| `warehouse.reorder.generate` | low-stock item -> draft purchase requisition | `id_ok`; `inventory_reorder_ok` |
| `warehouse.stock.quarantine` | available/quarantined/expired batch transition | `id_ok`; `inventory_quarantine_ok` |
| `warehouse.uom.create` | validated item or global UoM conversion | `inventory_uom_ok`; `inventory_uom_ok` |

`accounting_postings` records `inventory_receipt`, `cogs_issue`,
`inventory_transfer_out`, `inventory_transfer_in`, `stocktake_adjustment`,
`customer_return` and `return_to_supplier` hooks with debit/credit account
hints, amount and source row for E1. E3-facing procurement/sales linkage is the
draft `purchase_requisitions` (source/reorder, supplier and warehouse) and
`stock_returns` (customer/supplier type, source reference and requested/received
RMA status); external ERP posting itself remains out of scope.

The legacy `warehouse.stock.adjust` command composes the safe receive/issue
commands through the generic `command` step primitive so old forms still work
without bypassing the ledger.

### 9.3 Reports, pages and widgets

Global queries in `pages/_global.yaml` provide `warehouse.stock_dimensions`
(item/warehouse/location/bin), `warehouse.low_stock` (reorder suggestions),
`warehouse.expiring_batches` (90-day default with `days` filter),
`warehouse.stock_batches`, `warehouse.valuation_layers`,
`warehouse.valuation_report` (stock vs ledger vs valuation variance),
`warehouse.stock_ledger`, `warehouse.accounting_postings`,
`warehouse.reservations`, `warehouse.stock_transfers` / `transfer_board`
(board lanes), `warehouse.stocktakes` / `stocktake_lines`,
`warehouse.stock_returns`, `warehouse.purchase_requisitions` and
`warehouse.uom_conversions`, plus option/single helpers
(`warehouse.batch_options`, `warehouse.reservation_options`,
`warehouse.transfer_options`, `warehouse.stocktake_options`,
`warehouse.stocktake_approve_options`, `warehouse.return_options`,
`warehouse.stock_batch`, `warehouse.stocktake`, `warehouse.stock_return`,
`warehouse.stock_transfer`).

New pages are `warehouse.inventory` (stock by item, low stock, expiring
batches, batches, valuation report, ledger, layers, accounting hooks,
requisitions, UoM conversions and reorder form), `warehouse.transfers`
(list/board/create/receive), `warehouse.stocktakes` (list/lines/create/count/
approve) and `warehouse.returns` (list/create/receive). `warehouse.stock` gains
receive/issue/reserve/release/quarantine forms. Home dashboard widgets include
stock valuation, open stocktakes, transfers in transit, low-stock and expiring
batch lists. The ten new tables are registered in `qf/db/permissions/crud.yaml`
and `rules.yaml` (with field rules on quantities, statuses and valuation
columns), and `qf/navigation.yaml` adds Inventory reports, Transfers, Stocktakes
and Returns.

### 9.4 Law proofs and tests

Extend `qf/bend/laws/warehouse.bend` and `qf/bend/proofs/warehouse.bend`; verify:

```bash
(cd qf/bend && bend PROOF.bend)
.venv/bin/python tests/qf_language.py
.venv/bin/python tests/bend_warehouse.py
.venv/bin/python tests/warehouse_inventory.py
.venv/bin/python tests/warehouse_erp.py
.venv/bin/python tests/qf_erp_widgets.py
```

`tests/warehouse_inventory.py` proves the full lifecycle, valuation/ledger/batch
invariants (`stock_units == valuation_units == ledger_units == batch_units`),
FIFO batch/layer COGS alignment and weighted-average per-location COGS and
deferred returns, full/partial reservation fulfilment, tracked
batch/serial/expiry validation, quarantine/status-expired/elapsed-expiry
blocking, stocktake approval with reserved-stock protection, return/RMA
idempotency for customer and supplier flows, reorder requisitions, item and
global UoM conversions with duplicate refusal, low/expiring alerts,
negative/over-allocation refusal and ten-way concurrent issue through the lock
primitive.
