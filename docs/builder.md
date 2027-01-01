# QF Builder

The builder is a standalone Flask application (`app_builder.py` + `qf_builder_app/`) for authoring QF projects visually. It authenticates administrators against the shared user table, uses its own session cookie (`qf_builder_session`, path `/builder`), and exposes only builder routes.

## Run locally

```bash
BUILDER_PORT=5001 DATABASE_URL=sqlite:///instance/hms.db \
  .venv/bin/python app_builder.py
# http://127.0.0.1:5001/builder
```

Production nginx proxies `/builder` to `127.0.0.1:5001`; systemd unit `deploy/qf-builder.service`. The main app's Administration → **QF pages** tab lists published QF pages and links to the builder.

## Project layout

Projects live under `QF_PROJECTS_DIR` (default `projects/`):

```text
projects/<slug>/
  app.yaml                 app identity / login branding
  navigation.yaml          navigation groups/items
  pages/*.yaml             page definitions + shared `_*.yaml` fragments
  qf/db/                   tables, relations, migrations, permissions
  qf/services/             declarative service specs
  qf/locales/              translations
  qf/plans.yaml            metering plans
  qf/pack.yaml             pack metadata (for packs)
  run.sh                   project launcher
  app.db                   isolated project database
```

`scripts/import_qf_app.py` (or **Projects → Import the current QF application**) imports an existing QF app (`qf/` + pages) into a builder project.

## Panels

| Panel | Capabilities |
|---|---|
| Projects | create, open, export ZIP, import ZIP, delete |
| Identity & nav | name/short_name/tagline/icon/login copy/patient context flag; full `app.yaml`; visual navigation groups/items (page/tab/url/permission/all_permissions/params); raw navigation YAML |
| Schema | tables by pack, manifest editor, column designer (type/PK/auto/nullable/unique/index/default/server default), indexes, FKs, unique constraints |
| Relations | named belongs_to/has_many/many_to_many, secondary tables, YAML override |
| Permissions | CRUD grid, row-rule equations, field-rule editor (`table.column` read/write), baseline generator |
| Pages | page list + **Page Studio** |
| Services | `qf/services/*.yaml`: query/command/both, provider qf/connector, build lockfile, execute-with-params |
| Fragments | `_*.yaml` definitions, shared widgets, global queries/commands |
| Migrations | status, schema diff, create/edit/delete migration, baseline generation, apply schema + migrations |
| Releases (where available) | named environments, snapshots, diff/impact, publish/rollback, tenant pointers |
| Packs (where available) | pack manifests, lockfile, install/upgrade/validate/export |
| Data | browse, insert, edit, delete project rows |
| Validate | tables, relations, permissions/rules, pages, fragments, migrations |
| QF language | vocabulary + builder coverage/parity gaps |

## Page Studio

Structured editor while preserving raw YAML:

| Section | Language surface |
|---|---|
| Overview | key, name, status, version, title, subtitle, description, icon |
| Tabs & header | tabs, subtabs, default/hidden, per-tab permission, header actions, **header widgets** |
| Views & fields | all view types; query/action bindings, permissions, search, filters, details, card, charts, sections, row actions/links, empty states, **Widgets (YAML list)** / single widget; field/column list editor |
| Fields | all field types, catalogs, option queries, depends_on, defaults, permissions, readonly/required rules, field_rules, reusable `use`/`with` definitions |
| Actions | action registry, command binding, permissions, required fields, message, redirects, inline `command_spec`, confirm |
| Queries | all 14 modes; rows mapping, filters/operators, order, search, pagination, mode block YAML |
| Commands | all 7 operations; field mapping, defaults, validate, key generation, unique, lookup, related/children, events, session, result, audit, settings |
| Widgets | page-level widget library: create/edit/delete; type, title, query, permission, col, link, per-type keys, full YAML |
| Sequences | page-level ID rules: key, format, reset, scope, device, permission, description, token hints, full YAML |
| Exports | query, formats, filename, title, columns, permission |
| Field sets | reusable field lists |

Every editor supports structured inputs, **advanced YAML** box and **full YAML mode** so any language key round-trips. Unknown keys are preserved. Draft saves are allowed; validation reports unresolved refs/malformed specs. `qf_builder_parity.py` + `qf_builder_battle.py` + `hms_builder_representation.py` verify all vocabulary and Page Studio screens.

Tab wiring fields in the view form include `widgets_yaml` and `widget_yaml`; available widget names are shown from page `widgets:`. Header widgets are edited in **Tabs & header** (`header_widgets_yaml`).

## Builder engine services

`hms/services/qf_builder.py` provides project lifecycle, atomic YAML writes, table/relation/page helpers, permission generation, validation, schema apply, migration apply/status, data explorer, ZIP import/export, `language_manifest()` (cross-checks builder vocabulary against runtime sets such as `VIEW_TYPES`, `FIELD_TYPES`, `WIDGET_TYPES`, etc.). `scripts/run_qf_service.py` runs services in a subprocess to isolate project ORM/model state.

## Validation gates

```text
tests/qf_builder.py                  project lifecycle, schema apply, data, export
tests/qf_builder_parity.py           every view/query/command/field/widget variant
tests/qf_builder_battle.py           every documented language key round-trips
tests/qf_services.py                 declarative service execution + builder build/run
tests/hms_builder_representation.py  real HealthOS app import + all editor screens
tests/qf_builder_widgets.py          widget studio/widget save/delete
tests/admin_qf_pages.py              Administration → QF pages tab
tests/builder_standalone.py          standalone app, isolated session, no HMS routes
```
