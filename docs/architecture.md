# Architecture

## Core idea

QF separates **metadata** (YAML definitions) from the **runtime** (Python interpreters). Application authors edit YAML; the runtime generically renders pages, executes queries/commands/services, enforces permissions and schema rules.

```text
                    ┌─────────────────────────────┐
  app.yaml          │         QF Runtime          │
  navigation.yaml   │  pages.py / qf_language.py  │
  pages/*.yaml ────▶│  qf_steps.py / qf_services  │──▶ Flask routes (/q, /api)
  qf/services/*.yaml│  qf_permissions / qf_rules  │──▶ Jinja page shell + widgets
  qf/db/** ────────▶│  qf_schema / qf_migrations  │──▶ SQLAlchemy / SQLite/Postgres
  qf/bend/** ──────▶│  qf_bend (fail-closed laws) │
                    └───────────┬─────────────────┘
                                │
              ┌─────────────────┼──────────────────┐
              ▼                 ▼                  ▼
      packs/core_platform  packs/healthcare   projects/examples
      (platform models,    (HMS clinical       (standalone QF apps:
       metering, widgets)   models, services)   warehouse ERP, oncoengine)
```

## Request lifecycle (simplified)

1. Flask receives `/q/<page>/<tab>/<subtab>`.
2. `hms/services/pages.py` loads page YAML (`resolve_document` expands shared definitions/`use:`/`with:` and shared widget library), validates it.
3. Active view is selected; its `query:` runs through `run_query` → `run_query_spec` (native QF query DSL) or a registered service/connector.
4. View widgets (if any) resolve via `resolve_widgets` (permission filtering, params, query execution, error degradation).
5. Jinja renders `templates/pages/shell.html` → tab bar → `pages/views/*.html` → `pages/widgets/*.html`.
6. Page actions POST to `/q/<page>/action/<action>`, which resolves the action's command and runs it through `run_command_spec` (permissions → Bend law → validation/fields → steps/connector → audit/result/redirect).

## Core modules (`hms/`)

| Area | Modules |
|---|---|
| App factory/config | `hms/__init__.py`, `config.py`, `extensions.py`, `utils.py` |
| Language/interpreter | `services/qf_language.py`, `services/qf_queries.py`, `services/qf_services.py`, `services/qf_steps.py`, `services/qf_bend.py` |
| Page runtime | `services/pages.py`, `views/pages.py`, `views/api.py`, `widgets/__init__.py` |
| Database/schema | `services/qf_schema.py`, `services/qf_migrations.py`, `services/qf_db.py`, `services/qf_crud.py`, `services/qf_models.py`, `services/qf_sequences.py` |
| Permissions | `permissions.py`, `services/qf_permissions.py`, `services/qf_rules.py`, `services/qf_access.py`, `services/qf_permission_catalog.py` |
| Search/i18n/reporting | `services/qf_search.py`, `services/qf_i18n.py` (+ compat aliases), `services/qf_reporting.py`, `services/qf_jobs.py` |
| Metering/packs | `services/qf_metering.py`, `services/qf_packs.py`, `services/qf_connectors.py` |
| Builder engine | `services/qf_builder.py`, `views/builder.py`, `app_builder.py`, `qf_builder_app/` |
| Auth | `views/auth.py`, `models.py` (User/Role), pack auth tables |

Domain models, permissions and connectors live in **packs**:

- `packs/core_platform/` — generic admin/models (catalogs, meta tables, forms, workflows, widgets, auth tables, metering)
- `packs/healthcare/` — HealthOS clinical/financial models, connectors, services

## Runtime purity boundary

- Core modules must be generic engine/infrastructure; vertical/job logic lives in packs or project YAML.
- `scripts/qf_module_report.py` / `tests/qf_module_purity.py` enforce the allow-list of core modules.
- `scripts/qf_purity_report.py` / `tests/qf_purity.py` measure page/function/route/schema declarativeness.
- `tests/qf_primitive_purity.py` proves step primitives don't delegate to legacy connectors.
- `scripts/qf_primitive_audit.py` checks imports statically.

## Configuration/context resolution

- `qf_dir()` resolves `QF_APP_DIR`, then parent of `QF_DB_DIR`, then repo `qf/`.
- Page directories come from `QF_PAGES_DIR` (os.pathsep/comma separated), otherwise project/default pages.
- `QF_PACKS` (default `core_platform,healthcare`) controls loaded connector packs.
- `QF_DB_MANIFEST` / `QF_DB_DIR` / `QF_APP_DIR` resolve project database definitions.
- `QF_DEVICE_ID` supplies the `{device}` token for offline sequence/ID rules; `qf/sequences/*.yaml` and page `sequences:` declarations are loaded alongside pages.
- `DATABASE_URL` is SQLite or PostgreSQL; `QF_AUTO_MIGRATE=0` disables startup schema sync.

## Builder architecture

`app_builder.py` creates a standalone Flask app (`create_builder_app`) using the same `hms` models/validators. Projects live under `QF_PROJECTS_DIR` (`projects/<slug>/`): `app.yaml`, `navigation.yaml`, `qf/db/**`, `qf/services/**`, `pages/*.yaml`, `app.db`. The builder reads/writes YAML atomically, validates, imports/exports archives, applies schemas/migrations and runs services in a subprocess via `scripts/run_qf_service.py`.

## Extension points

- Add new primitives in `qf_language.py` / `qf_steps.py` (never page-specific Python).
- Add new widgets in runtime/templates/builder vocab.
- Add new views/field types in `VIEW_TYPES`/`FIELD_TYPES` + templates + builder.
- Add services in `qf/services/*.yaml` (prefer QF steps; connectors explicitly declared).
- Add domain laws in `qf/bend/` with proofs and runtime mapping in `qf_bend.py`.

See [Language overview](language/overview.md) for the user-facing model.
