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

## 9. Generic accounting kernel (E1)

The accounting kernel is a reusable QF pack: declarative tables/relations and
permissions in `qf/db`, services in `qf/services/accounting.yaml`, a Qrokflow
page in `hms/pages/definitions/accounting_core.yaml`, Bend laws in
`qf/bend/laws/accounting.bend` (+ `proofs/accounting.bend`) and an end-to-end
test in `tests/accounting_core.py`.

### Tables and invariants

`qf/db/tables/core.yaml` adds 14 tenant-scoped tables:
`accounting_accounts` (hierarchical chart of accounts/types),
`accounting_fiscal_periods`, `accounting_currencies`,
`accounting_exchange_rates`, `accounting_tax_codes`, `accounting_tax_rules`,
`accounting_cost_centres`, `accounting_dimensions`,
`accounting_journal_entries`, `accounting_journal_lines`,
`accounting_ar_invoices`, `accounting_ap_bills`, `accounting_payments` and
`accounting_payment_allocations`. Migration `0007-accounting` creates them.

The kernel is defined by QF services and Bend guards:

- **Balanced journals** — `accounting.journal.create` accepts JSON `lines` or
  repeater arrays (`line_account_id[]`, `line_debit[]`, `line_credit[]`,
  `line_description[]`), rejects unbalanced entries, lines with both/neither
  side, closed/locked periods and base-currency imbalance. Draft entries can be
  posted with `accounting.journal.post`; posted entries are reversed by a
  balanced mirror entry (`accounting.journal.reverse`) or voided
  (`accounting.journal.void`). Reports include `posted` and `reversed` entries
  (so a reversal and its original net to zero) and exclude `draft`/`voided`.
- **Periods** — `accounting.period.create` validates real dates and
  `start <= end`; `accounting.period.close`/`.lock` block backdated journal,
  invoice, bill and payment postings until a period covering the date is open.
- **Tax** — code creation supports inclusive/exclusive kinds and explicit
  rounding (`half_up`, `half_even`, `up`, `down`); `accounting.tax.calculate`
  returns reconciled net/tax/gross. AR/AP invoices and bills compute and post
  tax automatically.
- **AR/AP** — `accounting.ar.invoice.create` / `accounting.ap.bill.create`
  post the balanced journal and create open documents.
  `accounting.payment.create` supports customer receipts, supplier payments,
  customer deposits/credits and supplier advances; `accounting.payment.allocate`
  applies a payment to an invoice/bill (explicit amount or automatic minimum)
  and refuses over-allocation. Aging (`accounting.ar_aging`/`ap_aging`) and
  statements (`customer_statement`/`supplier_statement`) are query services.
- **Multi-currency** — dated `accounting.exchange_rates`,
  `accounting.fx.convert` and a basic open-AR `accounting.fx.revaluation`.

### Qrokflow page

`accounting.core` (sidebar Revenue → Accounting) provides tabs/subtabs for the
dashboard, chart of accounts, journals list/detail/new, fiscal periods,
receivables, payables, payments, allocation forms, trial balance, P&L, balance
sheet, AR/AP aging, customer/supplier statements, FX revaluation and setup for
tax codes/rules, currencies, exchange rates, cost centres and dimensions. Every
form/action calls a declared page command wrapper (`service_name:
accounting.*`); no custom Flask route or template is used.

### Warehouse integration

`warehouse.accounting.seed_demo`, `warehouse.accounting.post_sale` and
`warehouse.accounting.post_purchase` in `qf/services/accounting.yaml` reuse the
kernel from the warehouse example: a warehouse sales order posts Dr 1100
Accounts Receivable / Cr 4000 Sales Revenue and a purchase order posts
Dr 1200 Inventory / Cr 2000 Accounts Payable through
`accounting.journal.create`. The warehouse run script sets
`QF_SERVICES_DIR` to the shared core services, and `tests/warehouse_erp.py`
asserts the posted journals balance.

### New QF primitives used

`rows_from_fields` normalises JSON or repeated form arrays into step rows;
`next_sequence` generates prefixed document numbers; `group` supports multiple
`sums` fields; `op: null`/`not_null` filters and nested `query` step params
are supported; Bend validation rejects negative integer arguments. All are
covered by `tests/qf_language.py` and `tests/accounting_core.py`.
