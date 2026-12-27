# QF — Qflow platform

Declarative, metadata-driven low-code application DSL/platform. This repo includes the HealthOS reference application; the language and runtime live in `hms/services/qf_*.py`, `qf/`, `packs/` and `templates/pages/`.

> **Platform backlog:** see [`docs/PLATFORM_GAPS.md`](docs/PLATFORM_GAPS.md) for the 65-issue FOCUS gap index, milestones, suggested execution waves and isolated-agent rules.

## Reference application — HealthOS HMS

A modular, customisable hospital information system. This is the clean rewrite of
the original Flask app: a package-based application factory, a single canonical
model set, SQLite/WAL by default, reusable services, and an isolated test suite.

The legacy implementation is preserved on the `legacy-stable` branch.

## Feature parity

- **Auth** — login/logout, profile, password change, admin user registration.
- **Patients** — search, create, view, edit, deactivate, per-patient appointments,
  medical records, and related dynamic records.
- **Clinical** — appointments (create/edit, slot API), medical records, lab orders
  and result entry.
- **Financial** — bills, services, partial payments, printable invoice, financial report.
- **Staff** — users, create/edit, activation, password reset; roles and granular
  permission management.
- **Reporting** — dashboard, financial, patient activity, appointments, audit trail,
  report builder, CSV export.
- **Core** — dynamic table builder, metadata fields, relationships, dynamic CRUD,
  record view, physical-table sync, table-tree API.
- **Type-aware dynamic fields** — image/file/video storage folder + naming rules,
  annotation base-image uploader and canvas, JSON sub-field builder with visual editor.
- **Forms** — dynamic form builder, sections, 15 field types, file/image uploads,
  drawing annotations, submissions, approval status, default forms.
- **System** — modules, dynamic menu builder, quick actions, theme API.
- **Dashboard** — live stats, recent patients/appointments, quick actions, table tree.

## QF page widgets

Qrokflow pages can compose declarative widgets above any view or across the
whole page header. A page declares reusable widgets once and a view attaches
them by name, by override, or inline:

```yaml
widgets:
  kpi_items:
    type: metric          # metric | list | chart | detail | quick_actions | custom
    title: Active items
    query: warehouse.dashboard
    value: items
    col: 3
    permission: view_dashboard
    link: warehouse.items

views:
  warehouse.overview:
    type: dashboard
    widgets:
      - kpi_items
      - {widget: recent_items, col: 6}
```

`page.header_widgets` renders a widget grid above the tab bar on every tab.
Shared widgets live in `_*.yaml` fragments (`widgets:` map) and can be used by
any page; page definitions override shared keys. Permissions are enforced,
query failures degrade the widget instead of the page, and `custom` widgets
render published `QrokflowWidget` records inside a sandboxed CSP iframe.
The visual Page Studio edits page widgets under **Widgets**, view widget lists
in the view form, and page header widgets under **Tabs & header**.

See `docs/qf-erp-guide.md` and the widget-driven warehouse ERP example in
`examples/warehouse_erp/`.

## Localization, i18n and RTL

Qrokflow apps are localizable from metadata. Locale catalogs live in
`qf/locales/<locale>.yaml`; `qf/app.yaml` declares the `default_locale` and
enabled `locales`. Each catalog carries metadata (`name`, `native_name`,
`direction`/`rtl`, `fallback`, date/currency/digit settings), `messages`
(source strings, explicit keys and plural forms) and optional `emails` /
`notifications` templates.

- **Runtime negotiation**: `?lang=<locale>`, Flask session, `User.locale`
  preference, `Accept-Language` header, app default and `en` fallback.
  The language picker lives in the main navigation, login page and profile
  page; `/q/api/locale` reads/persists the signed-in user's preference.
- **Definitions**: page titles, tabs, fields, help text, options, actions,
  validation messages, report headers and navigation labels are translated
  automatically (source-string keys). Definitions may also use `label_key` or
  localized maps such as `{en: Patients, ar: المرضى}`.
- **Formatting**: `format_number`, `format_money`, `format_date`,
  `format_datetime` (Jinja + safe-expression helpers) honour the active
  locale, including Arabic-Indic digits and catalog currency/date metadata.
- **Notifications**: `operation: notify` commands (`template`, `channel`,
  `recipient`, `context`) render localized email/notification templates and
  deliver via SMTP when configured or the durable audit outbox otherwise.
- **RTL**: RTL locales emit `dir="rtl"` plus Bootstrap's RTL stylesheet on the
  HMS, auth and builder shells; `static/css/custom.css` uses logical
  properties for mirrored layout.
- **Builder**: project **Languages** edits catalogs side-by-side with source
  strings, supports full YAML editing (metadata, plurals, email/notification
  templates), creates locales, exports/imports catalog YAML and validates
  catalogs. Project ZIP export/import and `import_qf_app` include
  `qf/locales/`.

## QF Builder (standalone)

The visual Qrokflow builder runs as its own Flask application, separate from the
HMS runtime:

```bash
DATABASE_URL=sqlite:///instance/hms.db BUILDER_PORT=5001 \
  .venv/bin/python app_builder.py
# http://127.0.0.1:5001/builder — administrators with manage_system
```

In production nginx proxies `/builder` to `127.0.0.1:5001`; see
`deploy/qf-builder.service` and `deploy/nginx-builder-location.conf`. The main
app's Administration → **QF pages** tab lists every published QF page.

Services used by pages live in the project at `qf/services/*.yaml`. A service
can be `provider: qf` (executed entirely by the QF language) or
`provider: connector` (reserved for an external system). The builder's
**Services** tab lists, edits, builds and runs them. The HMS project has 112
declarative services, 2 external connectors and **0 internal services running
Python**.

## Architecture

```
hms/
  __init__.py         app factory, blueprints, health/uploads/dashboard
  config.py           environment + SQLite defaults
  extensions.py       db, login, migrate, CSRF, SQLite WAL pragmas
  models.py           canonical SQLAlchemy models
  permissions.py      permission catalogue + default roles
  utils.py            request/permission/format helpers
  webforms.py         WTForms definitions
  services/
    dynamic.py        metadata-driven table engine + model cache
    storage.py        local uploads (R2 optional)
    r2.py             Cloudflare R2 client
  views/
    auth.py patients.py clinical.py financial.py staff.py
    reporting.py core.py forms.py system.py
templates/ static/     unchanged UI surface (endpoint-compatible)
tests/                 isolated backend + Playwright E2E suite
migrations/            Alembic baseline
```

Endpoint names and URL paths match the legacy app so the existing templates and
bookmarks keep working.

## Quick start

```bash
cd /home/pxy/HMS-rewrite
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py reset-db
python app.py                 # http://127.0.0.1:5000
```

Default login: `admin` / `admin123`.

## Database

- Default: SQLite at `instance/hms.db`.
- WAL mode, foreign keys, and a 30s busy timeout are enabled per connection.
- Schema is managed by Alembic (`migrations/`); `manage.py reset-db` drops
  everything (including dynamic tables), upgrades to head, and seeds.
- Set `DATABASE_URL=postgresql://...` only if you install `psycopg2-binary`.

```bash
python manage.py init-db      # migrate + seed an empty/existing DB
python manage.py reset-db     # destructive full reset
python manage.py seed         # roles/admin/modules/menu only
python manage.py create-admin # create/reset the admin account
```

## Tests

The suite uses its own SQLite database and its own web server, so it never touches
the live data:

```bash
./tests/run_all.sh
```

It covers: full GET crawl, all create/edit/delete flows, route-URL resolution for
dynamic menus/quick actions, link integrity, role permissions, security checks,
uploads, 12-way concurrent writes, and a headless Chromium E2E run.

## Always-on service

A systemd user unit runs the app on `0.0.0.0:5000` with auto-restart and code/template
reload:

```bash
./hms.sh status | logs | restart | reset | url
```

## Notes

- `.env` is gitignored; use `.env.example` as the template.
- The previous branch contained committed credentials (Supabase URL/password and an
  LLM API key). Treat them as compromised and rotate them.
- Uploads use local storage unless R2 credentials are present.

## Bend booking guard

Bend is a hard dependency for booking writes. Install it with the official
installer:

```bash
curl -fsSL https://bend-lang.com/install.sh | sh
```

The booking laws live in `qf/bend/LAWS.bend`; run the executable proof before
committing:

```bash
cd qf/bend && bend PROOF.bend
```

Every QF command is Bend-validated before its steps run: a law is resolved from
the service name (`booking`, `bed`, `money`, `inventory`, `vitals`, `identity`
or `generic`) and a generated Bend program decides whether the payload is safe.
Appointments additionally take a per-clinician/day file lock and ask Bend
whether the candidate slot overlaps an existing booking. Bed assignment checks
`bed_free`, payments check `payment_ok`, refunds check `refund_ok`, dispenses
check `dispense_ok`, and vitals check `vitals_ok`. If Bend is missing any write
fails closed (`QF_BEND_REQUIRED=0` is the explicit degraded override).

The builder's Services page shows the Bend law for every command and the live
Bend availability. `tests/bend_booking.py` runs `PROOF.bend`, proves unsafe
booking/money/bed/vitals/dispense payloads are refused, races six bookings for
one slot, and verifies the missing-Bend failure.

