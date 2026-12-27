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

## 9. Standalone QF package, CLI and project scaffolding

QF ships as an installable Python package (`qf`) whose console script creates,
validates, tests, runs, packages and deploys standalone Qrokflow projects. A
project is data: YAML definitions under a project directory, with no per-screen
Python or Flask routes.

### 9.1 Install, packaging and versioning

Requirements: Python 3.11 or newer.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e .               # editable development install; exposes `qf`
pip install .                  # build/install the standalone wheel
pip install '.[dev]'           # extras: pytest, Playwright, build
pip install '.[postgres]'      # extra: psycopg2-binary for PostgreSQL URLs
pip install '.[dev,postgres]'  # combine extras
qf --version                   # qf 1.1.0
```

The wheel packages the runtime (`hms*` and package data: pages/schema
definitions, data, starter scaffold), runtime `packs/`, `templates/`, `static/`,
`qf/` definitions and `examples/`, so `pip install .` produces a runnable
standalone package. The CLI entry point is `qf = hms.cli:main`.

Versioning follows [Semantic Versioning](https://semver.org/)
(`MAJOR.MINOR.PATCH`) and every release is recorded in
[`CHANGELOG.md`](../CHANGELOG.md):

- `MAJOR` — incompatible DSL/runtime or CLI contract changes.
- `MINOR` — backwards-compatible features and new commands/capabilities.
- `PATCH` — backwards-compatible fixes.

`qf --version` reads `hms/__init__.py:__version__` (currently `1.1.0`). Keep
`pyproject.toml` `[project].version` and `hms/services/qf_project.py:VERSION`
(the value written to `qf_version` in scaffolded `qf.project.yaml`) in sync with
it, and add a dated `## [X.Y.Z]` entry to `CHANGELOG.md` for each release.
Generated project versions start at `0.1.0` in `qf.project.yaml` `version:`.

### 9.2 Project layout specification

`qf new NAME` scaffolds a project directory (default `./<slug>`) with this
layout:

```text
<project>/
  qf.project.yaml           project identity, database URL, packs, paths, profiles
  qf/
    app.yaml                app identity: name, tagline, login copy, branding
    navigation.yaml         sidebar groups/items; page references must resolve
    db/
      manifest.yaml         schema version, paths and table/relation packs
      tables/*.yaml         declarative table definitions (core.yaml, app.yaml, ...)
      relations/*.yaml      named relations (belongs_to / has_many / ...)
      permissions/
        crud.yaml           per-table role lists for create/read/update/delete
        rules.yaml          row/field permission equations
      migrations/           ordered declarative migration YAML files
    services/*.yaml         optional QF query/command services
  pages/
    _global.yaml            shared queries/commands
    _shared.yaml            optional shared widgets and reusable definitions
    *.yaml                  page definitions (tabs, views, queries, commands, widgets)
  tests/                    generated smoke tests run by `qf test`
  instance/                 project-local runtime data (SQLite DB, .gitkeep)
  run.sh                    thin wrapper around `qf` (supports `serve` alias)
  README.md                 generated project quick start
```

The main `qf.project.yaml` keys are:

| Key | Meaning |
| --- | --- |
| `name`, `slug` | Display name and URL/page slug (slug defaults to the directory name) |
| `version` | Project version (default `0.1.0`) |
| `template` | Template used at creation (`starter`, `warehouse_erp`, or `custom`) |
| `description` | Free-text project description |
| `qf_version` | QF version that scaffolded the project (informational) |
| `database_url` | Database URL; relative SQLite URLs resolve against the project root (see 9.3) |
| `packs` | Enabled runtime packs (default `core_platform`) |
| `seed_profile` | Seed profile value exported as `QF_SEED_PROFILE` (default `starter`; `warehouse` for `warehouse_erp`) |
| `paths` | Optional path overrides: `app` (`qf`), `db` (`qf/db`), `pages` (`pages`), `services` (`qf/services`), `migrations` (`qf/db/migrations`), `tests` (`tests`) |
| `profiles` | Environment profiles applied to CLI/runtime subprocesses (see 9.4) |
| `deploy` | Deployment adapter configuration, e.g. `deploy: {adapter: docker}` (see 9.9) |

`-p/--project PATH` accepts either a project directory or a path to
`qf.project.yaml`. Commands default to the current directory. Projects without
`qf.project.yaml` but with `qf/db/manifest.yaml` (or `qf/db/tables/`) are still
accepted for validation as legacy/reference layouts (`template: custom`).

### 9.3 Database URL resolution

Database URLs are resolved by the CLI/tooling before launching a subprocess so
every command agrees on one path:

- The default is `sqlite:///instance/app.db`.
- A relative `sqlite:///...` URL is resolved against the **project root**, not
  Flask's package `instance_path` (so `instance/app.db` means
  `<project>/instance/app.db`). Absolute SQLite paths (`sqlite:////...`) are
  left as-is.
- `${PROJECT_DIR}` in the URL is replaced with the absolute project root, e.g.
  `sqlite:///${PROJECT_DIR}/instance/app.db`.
- `postgres://...` is normalised to `postgresql://...`.
- `qf new --database-url URL` sets the URL in the generated `qf.project.yaml`
  (the default is stored as the portable relative
  `sqlite:///instance/app.db` and resolved against the project root at
  runtime).
- `qf db * --database URL` overrides the URL for that invocation.
- `qf dev`, `qf test` and `qf db *` run the runtime with `DATABASE_URL` set to
  the resolved value (generated `run.sh` delegates to `qf`); SQLite parent
  directories are created when needed.

### 9.4 Environment profiles and variables

`profiles:` in `qf.project.yaml` maps profile names to settings. The scaffold
ships `development`, `production` and `test`:

```yaml
profiles:
  development:
    debug: true
    auto_migrate: true
    env:
      FLASK_ENV: development
      SECRET_KEY: qf-development-secret
      QF_BEND_REQUIRED: '1'
  production:
    debug: false
    auto_migrate: true
    env:
      FLASK_ENV: production
      SECRET_KEY: change-this-production-secret
  test:
    debug: false
    auto_migrate: false
    env:
      FLASK_ENV: testing
      QF_AUTO_MIGRATE: '0'
```

How a profile is applied (`qf_project.project_env`): the parent environment is
copied, then every key in `profiles.<name>.env` is added, then other scalar
profile keys are exported as environment strings (`true`/`false` become
`1`/`0`). Project path variables, `QF_PACKS`, `QF_SEED_PROFILE`,
`DATABASE_URL` and `FLASK_ENV` are then set from the project. `auto_migrate`
controls `QF_AUTO_MIGRATE` (`1`/`0`) unless explicitly overridden: `qf dev`
and `qf test` force it on, `qf db` subcommands force it off, and `qf test`
defaults to the `test` profile with an isolated temporary database. `qf dev`
defaults to the `development` profile and `qf db` also defaults to
`development`.

Variables injected into project subprocesses/dev server:

| Variable | Value |
| --- | --- |
| `QF_PROJECT_DIR` | Absolute project root |
| `QF_APP_DIR` | App config directory (`paths.app`, default `<root>/qf`) |
| `QF_DB_DIR` | Schema directory (`paths.db`, default `<root>/qf/db`) |
| `QF_DB_MANIFEST` | Manifest path (default `<root>/qf/db/manifest.yaml`) |
| `QF_PAGES_DIR` | Pages directory (`paths.pages`, default `<root>/pages`) |
| `QF_SERVICES_DIR` | Services directory (`paths.services`, default `<root>/qf/services`) |
| `QF_PACKS` | Comma-separated enabled runtime packs from `qf.project.yaml` `packs:` |
| `QF_SEED_PROFILE` | Seed profile from `seed_profile:` (default `starter`) |
| `DATABASE_URL` | Resolved project/override database URL |
| `QF_AUTO_MIGRATE` | `1`/`0` from the profile/command behavior above |

The project environment also sets `FLASK_ENV` defaults (`development`,
`production` or `testing` for `test`), `SECRET_KEY` if unset, and prepends the
project root to `PYTHONPATH` (so project-local overrides win and a checkout can
run `python -m hms.cli` before installation). The dev server also honours
`QF_HOST` and `QF_PORT`.

### 9.5 CLI reference

All commands support `--json` for machine-readable output and exit non-zero on
errors. Project commands accept `-p/--project PATH`. Run `qf --help` or
`qf <command> --help` for option summaries.

#### Project creation

```bash
qf new NAME [--template starter|warehouse_erp] [--directory PATH] \
  [--force] [--database-url URL] [--json]
qf init NAME ...        # alias for `qf new`
qf templates [--json]
```

- `NAME` is slugified for the default directory (`./<slug>`); `--directory`
  (alias `--path`) chooses another destination.
- `--force` replaces (deletes) a non-empty destination directory.
- `--template starter` copies the bundled starter CRUD project and adds the
  core schema tables, permissions and baseline migration.
- `--template warehouse_erp` copies `examples/warehouse_erp` (plus any
  `hms/scaffold/warehouse_erp` overlay) and defaults `seed_profile` to
  `warehouse`.
- Placeholders `__PROJECT_NAME__`, `__PROJECT_SLUG__` and
  `__PROJECT_SHORT_NAME__` are substituted in generated files.
- `qf templates` lists bundled templates and whether each source exists;
  `--json` returns `{ok, templates: [{name, available, path}]}`.

#### Validation, formatting and tests

```bash
qf validate [--json] [-p PATH]
qf lint [--json] [-p PATH]
qf fmt [--check] [--json] [-p PATH]
qf test [--profile test] [--json] [-p PATH]
```

- `qf validate` runs the full project verifier (see 9.7) and reports
  `OK <name>: N tables, N relations, N pages, N services` or errors/warnings.
  JSON includes `ok`, `errors`, `warnings`, `counts`, `checks` and `project`.
- `qf lint` runs validation and adds YAML hygiene warnings for CRLF line
  endings and trailing whitespace. Validation errors exit `1`; warnings do not.
- `qf fmt` canonicalises all project YAML (`qf/`, DB, `pages/`, `services/`,
  `qf.project.yaml`) using deterministic key order. `--check` writes nothing
  and exits `1` if any file would change.
- `qf test` provisions an isolated temporary SQLite database in a temp
  directory, resets the schema there, and runs `tests/smoke.py`,
  `tests/test_smoke.py`, `tests/test_*.py` and `tests/*_test.py` as Python
  scripts from the project root. If no test files exist, a built-in smoke test
  logs in and GETs every declared `/q/<page-key>` page. The project's real
  `instance/app.db` is never touched. JSON includes `ok`, `tests` (per-test
  `test`, `ok`, `returncode`, `output`, `error`), `database` and `isolated`.

#### Database management

```bash
qf db reset   [--profile development] [--database URL] [--destructive] [--json] [-p PATH]
qf db migrate [--profile development] [--database URL] [--destructive] [--json] [-p PATH]
qf db status  [--profile development] [--database URL] [--destructive] [--strict] [--json] [-p PATH]
```

Each `db` action runs in a fresh subprocess with the resolved project
environment:

- `reset` — deletes/resets the project SQLite file (or drops tables on other
  engines), recreates the declarative schema, applies declared migrations, and
  seeds roles, the admin account (default `admin` / `admin123`) and QF pages.
- `migrate` — applies safe schema auto-migrations and pending declarative
  migrations, then syncs seeds. `--destructive` allows safe-engine destructive
  table rebuilds.
- `status` — reports database existence, expected/live/missing tables,
  missing columns and migration counts (total/applied/pending/failed) plus
  `in_sync`. `--strict` exits `1` when the database is not in sync.

#### Development server

```bash
qf dev [--host 127.0.0.1] [--port 5000] [--profile development] \
  [--no-migrate] [--json] [-p PATH]
```

Runs `qf db migrate` first unless `--no-migrate` is passed, exports the
project environment, ensures the project `instance/` directory exists, and
serves the app with Flask's server (no reloader) after printing the URL and
resolved database. Host/port default to `127.0.0.1:5000` with
`QF_HOST`/`QF_PORT` fallbacks.

#### Packs

```bash
qf pack list [--json] [-p PATH]
qf pack install NAME [NAME ...] [--json] [-p PATH]
```

Runtime packs are Python packages under `packs/<name>` in the QF package —
currently `core_platform` and `healthcare`. A pack may expose connector
registration under `packs/<name>/connectors`; `hms.services.qf_connectors`
imports only the comma-separated packs in `QF_PACKS` and calls each pack's
`register()` (missing optional packs are logged and skipped so the core boots
without them). Project commands derive `QF_PACKS` from `qf.project.yaml`
`packs:` (default `core_platform`).

`qf pack install NAME ...` enables already-installed runtime pack(s) for the
project by recording them in `qf.project.yaml` `packs:`; it does not vendor or
copy pack source into the project. `qf pack list` reports runtime pack
availability/number of files/connector presence and whether each pack is
enabled for the current project (it also works outside a project). JSON returns
`{ok, packs: [{name, description, connectors, enabled, ...}]}`.

#### Build, export and deploy

```bash
qf build  [-o PATH] [--format zip] [--json] [-p PATH]
qf export [-o PATH] [--format zip] [--json] [-p PATH]
qf deploy [--adapter local|docker|systemd] [--dry-run] \
  [--host 127.0.0.1] [--port 5000] [--json] [-p PATH]
```

- `qf build` and `qf export` are the same validation-gated archive command.
  Validation runs first and failures exit `1` (JSON includes `validation`).
  Only `--format zip` is supported (tar/tgz are rejected for now). Default
  output is `<project-parent>/<slug>-<version>.zip`; `-o/--output` is resolved
  relative to the current directory. Archives exclude `.git`, `.venv`,
  `__pycache__`, `dist`, `node_modules`, `*.db`, `*.sqlite`, `*-wal` and
  `*-shm`. JSON returns `{ok, path, files, bytes}`.
- `qf deploy` selects an adapter from `--adapter` or `deploy.adapter` in
  `qf.project.yaml` (CLI wins; default `local`) and writes files under
  `<project>/deploy/`:
  - `local` — executable `deploy/run.sh` invoking `qf dev`.
  - `docker` — `deploy/Dockerfile` and `deploy/docker-compose.yml`.
  - `systemd` — `deploy/<unit>.service` (slug underscores become hyphens).
  Without `--dry-run`, validation runs first and must pass; `--dry-run` skips
  writing and validation, returning planned file names and commands. JSON
  returns `{ok, adapter, dry_run, files, commands, config}`.

#### Diagnostics and module generation

```bash
qf doctor [--profile development] [--json] [-p PATH]
qf generate module NAME [--label LABEL] [--json] [-p PATH]
```

- `qf doctor` checks Python >= 3.11, `qf` version, project config, `app.yaml`,
  `navigation.yaml`, manifest, pages/services directories, project validation,
  database URL, database directory existence/writability, database connectivity
  when the SQLite file exists, configured packs and bundled templates;
  migrations are an optional warning.
  Required check failures exit `1`. JSON includes `ok`, `checks`, `passed`,
  `total` and `failed`.
- `qf generate module NAME` accepts lower snake_case names (`^[a-z][a-z0-9_]{1,50}$`,
  `core`/`app` reserved) and generates a full declarative CRUD module:
  `qf/db/tables/<module>.yaml` (and relations file), manifest pack entry,
  `pages/<module>.yaml` (list/create/edit tabs, queries, commands, actions and
  KPI widget), `qf/services/<module>.yaml` query service, CRUD/rule
  permissions, baseline migration extension and a navigation item in the first
  group. It runs validation afterwards and exits `1` if validation fails.

### 9.6 Starter workflow and generated smoke tests

```bash
qf new demo && cd demo && qf validate && qf test
```

This creates the starter project, validates all YAML/DSL/references, and runs
the generated smoke test against an isolated temporary SQLite database. To run
it locally:

```bash
qf db reset          # create/seed instance/app.db (admin / admin123)
qf dev               # serve http://127.0.0.1:5000
./run.sh validate    # optional wrapper (falls back to python -m hms.cli)
```

The generated `tests/smoke.py` covers the real user flows end-to-end through
Qrokflow pages:

1. Login (`GET /auth/login`, `POST /auth/login`).
2. Dashboard widget rendering (`/q/home.dashboard`).
3. CRUD list empty state (`/q/starter.items`).
4. Create via the declarative action (`starter.item.create`).
5. Edit form prefill from the `single` query.
6. Update via the `update` command with `lookup`/`fields`.
7. Assert the update edits the existing row without creating a duplicate, and
   that the list reflects the change.

### 9.7 Validation depth

`qf validate` (and `qf lint`/`qf build`/`qf export`/`qf deploy`/`qf doctor`)
reuses the runtime validators rather than a separate schema approximation:

- Manifest/tables/relations registry via `qf_db.validate(manifest)`.
- Full schema load via `qf_schema.load_schema(manifest)`.
- CRUD permissions via `qf_crud.validate(crud.yaml)`.
- Row/field rules via `qf_rules.validate(rules.yaml)`.
- Services via `qf_services.validate`/`load_services`, including query and
  command specs.
- Pages: `pages.load_library_definitions`, resolving `_*.yaml` fragments and
  `use`/`with` documents, then `validate_page` with merged global/page queries
  and commands; page-local/fragment query and command specs are inspected too.
- Navigation: `navigation.groups` structure and every item `page:` reference
  must match a declared page key.
- Migrations: `qf_migrations.load_migrations` when the migrations directory
  exists (a missing directory is a warning; app schema auto-generation still
  works).
- App identity: `qf/app.yaml` must exist and be a YAML mapping.
- Declarative `model:` references in queries/commands/services are checked
  against loaded tables, CamelCase model aliases and built-in core model names.
- Command key checks reject unsupported `kind`/`input` keys, invalid
  `operation` values, non-mapping `fields` and non-list `required`.
- Runtime packs configured in `qf.project.yaml` `packs:` must exist under
  `packs/<name>`.

Results include per-check status (`registry`, `schema`, `crud`, `rules`,
`services`, `pages`, `migrations`, `app`, `packs`, `models`), counts, errors and
warnings. `qf fmt` and `qf lint` cover the project YAML files under the app,
DB, pages and services directories plus `qf.project.yaml`.

### 9.8 CI usage: JSON output and exit codes

Every command accepts `--json`; failures are non-zero and safe for CI without
interactive prompts. Error payloads use `{"ok": false, "error": "..."}` with
exit code `1`; validation/test/doctor/lint/fmt/db-status failures return their
structured payload (including `errors`/`tests`/`checks`) and also exit `1`.
`qf build`/`qf export`/`qf deploy` validation failures include the full
`validation` object.

```bash
qf fmt --check --json
qf validate --json
qf lint --json
qf test --json
qf db status --strict --json
qf build -o dist/demo.zip --json
qf doctor --json
```

Exit code `0` means success; `1` means validation errors, failed tests,
required doctor failures, formatting drift in `--check`, out-of-sync database
under `--strict`, or a configuration/runtime error. Warnings alone (lint
hygiene, missing optional migrations) do not fail the command.
