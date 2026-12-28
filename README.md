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


## Localization, i18n and RTL

QF supports metadata-driven localization. Locale catalogs live in
`qf/locales/<locale>.yaml` (English and Arabic ship by default) and are keyed by
the labels used in page definitions, navigation, forms, validation and messages.
The default, enabled and RTL locales are declared in `qf/app.yaml`
(`default_locale`, `enabled_locales`, `rtl_locales`); a deployment may also set
`QF_DEFAULT_LOCALE`, `QF_ENABLED_LOCALES`, `QF_RTL_LOCALES` or `QF_LOCALES_DIR`.

**Locale negotiation** order:

1. URL parameter (`lang`, `locale`, `language`, `l`, `loc`) — persisted to the
   session.
2. Session locale (only written by an explicit URL choice or profile update).
3. Signed-in user preference (`users.preferred_locale`, editable on the profile
   page).
4. `Accept-Language` header (quality values respected, matched to enabled
   locales/base languages).
5. App default locale.

Unsupported locales fall back to the default, and catalog lookups follow
`<locale>` → base language → default → `en`. Missing keys fall back to the
original key/default and are recorded for the builder's missing-key report.

**Definitions** can use bare label keys (translated through the catalog),
localized maps (`label: {en: Patients, ar: المرضى}`), or explicit indirection
(`label_key: nav.Patients`). Page titles, tabs, subtabs, field labels/help,
options, actions, list/report headers and navigation are localized at render
time through `localize_definition()`; flash, validation, error and email
messages use the same catalogs.

**Runtime helpers** are available in `hms.services.qf_locale` (re-exported by
`hms.i18n`, `hms.services.i18n`, `...locale`, `...localization`,
`...translation`, `...qf_i18n`, `...qf_locale`, `...qf_localization`,
`...qf_translation`):

- `t()` / `translate()` / `_()` / `gettext()` with interpolation and catalog
  plural forms, `pluralize()` / `ngettext()`, `localize()`,
  `localize_definition()`.
- `format_date()`, `format_number()`, `format_currency()` are also registered as
  Jinja filters; the `money` filter uses locale-aware number formatting.
- `render_email(template, locale, **context)` and
  `render_notification(template, locale, **context)` render catalog-backed
  templates (`email.<template>.subject/body`,
  `notification.<template>.title/body`).
- `load_catalog()`, `export_catalog()`, `import_catalog()`,
  `catalog_report(locale)`, `missing_keys()`, `supported_locale()`,
  `available_locales()`, `locale_url()`, `locale_label()`, `is_rtl()`,
  `direction()`, `fallback_chain()`.

Templates receive `locale`, `dir`, `t`, `translate`, `pluralize`, formatting
helpers, `locales` (code/label/active) and `locale_url()` via the context
processor. The top bar and login page include a working language switcher. RTL
locales set `<html lang="…" dir="rtl">`, load Bootstrap RTL CSS on both the main
shell and login page, and custom CSS uses logical properties (`inset-inline-*`,
`margin-inline-*`, start/end border radii) so navigation, tables, forms and
chat bubbles mirror safely.

**Builder catalog editor:** open `/builder/language` (admin) to pick a locale,
edit its YAML catalog, save it, export it as `<locale>.yaml`, import an uploaded
or pasted YAML catalog (merge or replace), and review missing keys compared with
the default catalog plus runtime missing keys.

Run the self-contained localization regression suite (it creates an isolated
SQLite database under `/tmp`) with
`TZ=UTC .venv/bin/python tests/test_qf_i18n_localization.py`.
