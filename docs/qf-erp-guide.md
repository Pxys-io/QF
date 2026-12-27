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

## 4b. Report views, builder and exports

A `report` view renders a multi-section report from declarative sections. Each
section may run its own query (or read a key from the main query payload) and
can declare `permission` (or `all_permissions`). Sections support:

- `type: kpi` (alias `metrics`/`summary`) with `metrics: [{key, label, expr,
  field, agg, format, money, suffix, previous, direction}]`; expressions can use
  `rows`/`data` with `count_where(rows, field, value)`, `sum_values(rows, field)`
  and `len(rows)`.
- `type: table` with `columns` (`key`, `label`, `format`, `total`, `hidden`,
  `permission`, `drilldown`), optional `group_by`, `totals: true` (or a list /
  map) and `limit`.
- `type: chart` with `chart_type` (`bar`/`line`/`pie`/`doughnut`), `label_key`
  / `x`, `value_key` / `y`, `group_by`, `color` and `title`.
- `type: note` with `text`.

View `filters` (alias `parameters`) declare `label`, `param`, `type`, `col`,
`default`, `required`, `options` / `options_query`, `options_value` and
`options_label`. Filter defaults are passed to the report query and sections;
the filter form preserves other query-string context. A column drill-down uses
`drilldown: {page, tab?, params: {patient_id: $id, start_date: =start_date}}`
where `$field` reads the row, `=param` reads the current request parameter and
all remaining filters are preserved in the generated link.

```yaml
views:
  reports.analytics:
    type: report
    query: reports.patients
    export_key: patients
    cache_ttl: 60
    filters:
      - {label: From, param: start_date, type: date, col: 2}
    sections:
      - key: summary
        type: kpi
        title: Summary
        metrics:
          - {key: total, label: Patients, expr: "len(rows)", format: integer}
      - key: patients
        type: table
        title: Patients
        columns:
          - key: patient_number
            label: Patient No.
            drilldown: {page: patient.workspace, params: {patient_id: $id}}
      - key: gender
        type: table
        query: reports.by_gender
        columns:
          - {key: label, label: Gender, format: title}
          - {key: value, label: Patients, format: integer, total: true}
        totals: true
```

Declare downloadable exports under a page's `exports:` map:

```yaml
exports:
  patients:
    query: reports.patients_export
    permission: export_data
    filename: patients_report.csv
    title: Patient register
    cache_ttl: 60
    max_rows: 50000
    pdf: {orientation: landscape, footer: Patient register}
    print: {footer: Patient register}
    columns:
      - {key: patient_number, label: Patient Number}
      - {key: first_name, label: First Name}
```

The export route serves `format=csv|xlsx|pdf|print|json` and `async=1` (or a
command/action using `report.export.create_job`). Filtered data and permissions
always apply; CSV/XLSX values are formula-safe and print/PDF output is escaped.
Async exports create a durable `background_jobs` job (`report.export`), update
`export_jobs.progress`, write the artifact, expose
`/q/export-jobs/<id>/download` (ownership + export permission checked), expire
after 24 hours and audit create/update/download. The report template shows CSV,
XLSX, PDF, Print and a polling **Run async** control that displays the download
link when complete.

Queries can opt into materialised caching with `cache: {ttl: 60, name: ...}`;
the cache is scoped by actor id, roles and tenant and is invalidated by QF
writes and `report.cache.invalidate`. The **Report Jobs** page
(`reports.exports`) lists export jobs, schedules, run history and notification
deliveries, and exposes admin actions to run due schedules and invalidate
cache. Scheduled reports are created under **Schedules** with a 5-field cron
expression, format, recipients, optional JSON filter params and enabled flag;
run due schedules with `manage.py scheduler-tick` or the page action. Digest
emails are created through the notification framework (`notification_deliveries`
with `test`/`smtp` adapters) and recorded in run history only after the export
succeeds.

In Page Studio, selecting a view with `type: report` opens the **Report
builder** panel: query picker, report export key/cache settings, structured
sections (KPI/table/chart/note with query, chart config, columns, totals,
grouping and permissions), parameters/filters editor, column format/total/
drill-down editor and a **Preview report** button. Full YAML mode and raw YAML
editing round-trip the same report definition and preserve unknown keys.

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
   - **Views & fields** — every view type and its columns/fields. Report views
     add a structured **Report builder** panel (sections, parameters/filters,
     column format/total/drill-down editor and preview).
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
