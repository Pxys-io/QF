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

## Record scopes, sharing and delegation (P1.28)

QF enforces composable record access in the generic runtime (no per-screen routes):

- **Scope metadata** on a query/command spec: `scope: {mode: own|team|unit|territory|branch|tenant|all, owner_field, unit_field, assignee_field, allow_roles, allow_permissions, strict_admin}`. Scoped reads filter list/summary/board/series/single results (count/summary leakage blocked) and scoped commands deny unauthorized record updates/deletes.
- **Record ACL** (`record_shares`): grant read/comment/edit/share to a user/role/group/org unit/tenant with optional expiry and reason; `effect: deny` wins over allow. Grants/revocations are audited.
- **Delegation** (`permission_delegations`): time-bounded permission delegation (global/table/record scope) with grant/revoke audit fields; effective permissions include active, non-expired delegations.
- **Org hierarchy** (`org_units`/`org_memberships`): hierarchical units (company/region/branch/team/territory/group) for unit/team/territory scope resolution.
- **Simulator**: `access.simulator` query/command (and `system.access` QF page) evaluates direct vs delegated vs scoped/ACL record access for a selected user.

Performance note: scope filters apply on the base SQL query (owner/unit/assignee fields) and deny-share ids are excluded; add indexes on owner/unit fields used by high-volume scoped models in production.

## 9. Reusable accounting kernel (GL, AR/AP, tax, multi-currency)

The generic accounting pack lives in the core registry (16 tables in
`qf/db/tables/accounting.yaml`, relations with named attributes in
`qf/db/relations/accounting.yaml`, migration `0007-accounting-core`) and is
reused by any vertical:

- **Chart of accounts** (`gl_accounts`) — hierarchical `parent_id` tree with
  cycle refusal, account types (`asset`, `liability`, `equity`, `income`,
  `expense`), optional currency and active flag. `accounting.coa_tree` returns
  indented rows for the tree view.
- **Fiscal periods** (`fiscal_periods`) — non-overlapping open/closed periods.
  Closed periods refuse backdated journal/document/AR/AP/payment/credit/reversal
  postings (Bend `period_open_ok` / `period_close_ok` / `period_reopen_ok`
  guards); reopening only works from closed to open.
- **Currencies & rates** (`currencies`, `exchange_rates`) — base currency and
  effective-dated rates used by `accounting.fx.convert` and foreign-currency
  AR/AP posting/revaluation.
- **Tax** (`tax_codes`) — exclusive/inclusive rates (0–100%) with rounding
  modes (`half_up`, `half_even`, `up`, `down`), exposed through
  `accounting.tax.calculate` and applied to invoice/bill/document lines. A tax
  code's configured GL account is used on posting when set, falling back to
  the posting-rule/default tax account. A
  total-only document with a tax code reverse-solves net and tax instead of
  taxing the gross twice.
- **Dimensions** (`cost_centers`) — attached to journal lines.
- **Journal engine** (`journal_entries`, `journal_lines`) — every posting must
  have at least two lines, positive debit/credit totals and `debit == credit`
  (Bend `journal_balanced_ok`); reversal posts swapped lines and marks the
  original `reversed` so both remain in the ledger and net to zero (each entry
  can be reversed only once). A closed original period is never mutated (both
  posted entries still net to zero), and document-linked journals cannot be
  reversed directly — post a credit note or correcting entry instead. Every mutation writes an `audit_logs` row. Approval
  fields (`approval_status`, `approved_by`, `approved_at`) are recorded on each
  posted journal alongside the role permissions that guard posting/reversal.
- **Posting rules** (`posting_rules`) — configurable `document_type` + `event`
  → debit/credit/tax accounts, used by `accounting.document.post` so a vertical
  can post a sale or purchase without coupling to the kernel.
- **AR/AP subledgers** (`ar_invoices`, `ar_invoice_lines`, `ap_bills`,
  `ap_bill_lines`, `gl_payments`, `gl_credit_notes`, `gl_allocations`) —
  invoice/bill creation from taxed lines, GL posting, receipts/payments
  (posted to GL), unallocated deposits, credit notes, payment/credit
  allocations (positive, bounded by outstanding and payment remainder, same
  partner/currency/kind), aging buckets, partner balances and running
  statements. Revaluation is incremental and idempotent, as-of the posting date
  and skips later entries.

The QF page is `accounting.core` (`hms/pages/definitions/accounting_core.yaml`):
dashboard widgets, chart of accounts, journals/detail/reverse, AR/AP,
payments/allocation, credit notes, deposits, trial balance, P&L, balance sheet,
aging, statements, periods, currencies/rates, tax codes, cost centres, posting
rules and FX revaluation. All reads/writes go through QF YAML queries/commands;
the Python `domain.finance` connector only implements the domain algorithms and
is listed as `qf/services/accounting.yaml` service definitions (35 services:
17 commands and 18 queries, including trial-balance/P&L/balance-sheet/aging
summary queries used by the report cards).

Quick walkthrough:

1. Create currencies (one base), a fiscal period covering the posting date, the
   chart of accounts (asset/liability/equity/income/expense, optional parent),
   tax codes, cost centres and posting rules.
2. Post a journal on the **Post journal** tab (balanced debit/credit or a JSON
   `lines` payload through the QF service contract), or create/post AR invoices
   and AP bills. Posting and reversal require `create_bill`; period/account/
   currency/tax/rule setup requires `manage_system`.
3. Record a payment and click **Allocate** on the payment row (or apply a credit
   note from the credit-note row). The selected record appears in the context
   bar and allocation details expand on the payment/credit note.
4. Review **Trial balance**, **P&L**, **Balance sheet**, **AR/AP aging** and
   **Statements**; summary cards show totals and Balanced/Out of balance, and
   report rows expand only where a meaningful detail table exists.

Seeding demo data:

```bash
QF_SEED_PROFILE=accounting DATABASE_URL=sqlite:////tmp/accounting.db \
  .venv/bin/python manage.py reset-db
```

The seed is idempotent and creates USD/EUR currencies, four open 2026 quarters
and a closed FY2025 period, 13 accounts, 2 VAT codes, 2 cost centres, 8 posting
rules and a EUR→USD rate. Opening `accounting.core` after seeding shows the
demo chart of accounts and periods.

The warehouse ERP example (`examples/warehouse_erp`) adds the accounting pack
tables and a `warehouse.accounting` page; sales and purchase order rows have a
**Post to GL** row action that calls `accounting.document.post` through the
generic kernel and writes a balanced journal entry. Verify with:

```bash
.venv/bin/python tests/accounting_core.py
.venv/bin/python tests/warehouse_erp.py
.venv/bin/python tests/bend_laws.py
```

## Search, indexing and facets

Declare searchable models in YAML (`search_indexes:`). The engine indexes
configured fields into SQLite FTS5 and keeps it in sync on QF command
create/update/delete. Rebuild/inspect: `python manage.py search-reindex`,
`python manage.py search-status`. Global search is a QF query (`qf.search`) via
`/api/query/<name>`. Use the `search` widget type and `facets:` on list queries.
