# Core/pack boundary — Plan 23

**Objective:** no module except essential infrastructure (QF runtime, ORM,
auth, I/O, HTTP/API surface, external connectors) may live in Python inside the
core. Vertical/job modules live in `packs/<name>/` as external connector
adapters and are loaded only when `QF_PACKS` enables them.

## 1. Core inventory (28 modules, 0 non-essential)

```text
hms/__init__.py                 application factory
hms/config.py                  configuration
hms/extensions.py              Flask extension wiring
hms/models.py                  SQLAlchemy ORM mapping for the QF schema
hms/permissions.py             generic permission catalogue + registration API
hms/utils.py                   generic helpers
hms/webforms.py                generic form renderer
hms/capabilities/__init__.py   capability package exports
hms/capabilities/registry.py   generic command registry
hms/services/catalogs.py       generic catalog I/O
hms/services/dynamic.py        generic MetaTable engine
hms/services/events.py         generic event writer
hms/services/operations.py     generic settings service
hms/services/pages.py          QF page runtime
hms/services/qf_connectors.py  pack loader
hms/services/qf_context.py     context-provider registry
hms/services/qf_domain.py      domain-service registry
hms/services/qf_language.py    QF language interpreter
hms/services/qf_permissions.py permission engine
hms/services/qf_queries.py     query registry
hms/services/qf_schema.py      schema/auto-migration engine
hms/services/qf_seeders.py     seeder registry
hms/services/r2.py             object-storage connector (I/O)
hms/services/storage.py        file-storage I/O
hms/services/workflow.py       workflow engine
hms/views/auth.py              authentication
hms/views/pages.py             QF HTTP/API surface
hms/widgets/__init__.py        generic widget helpers
```

Gate: `scripts/qf_module_report.py` and `tests/qf_module_purity.py` report
`28 allowed / 0 non-essential = 100.0%`.

## 2. Pack inventory (35 modules)

`packs/healthcare/connectors/` — 20 command/query connector modules
`packs/healthcare/services/` — 8 domain services + dictionaries/codes
`packs/healthcare/permissions.py` — Patients/Clinical/Financial groups and
Doctor/Nurse/Receptionist/Lab Technician/Blood Bank Doctor/Pharmacist roles.

These are **external connector adapters**; the objective explicitly allows
Python for external connectors.

## 3. Loader and hooks

- `hms/services/qf_connectors.py` reads `QF_PACKS` (default `healthcare`),
  imports `packs.<name>.connectors`, and calls `register()`.
- A missing pack is logged and skipped, so the core boots without it.
- Pack-owned hooks use small generic registries:
  - `hms/services/qf_context.py` — patient-context provider
  - `hms/services/qf_seeders.py` — `ensure:` data seeders
  - `hms/services/qf_domain.py` — query/command connectors
- Core never imports `packs.healthcare` directly.

## 4. Evidence

```text
QF CORE MODULE PURITY GATE
  core Python modules:    28
  allowed infrastructure: 28
  non-essential modules:  0
  pack connector modules: 35
OK no non-essential Python module in the core
```

```text
QF PACK BOUNDARY
OK core boots without the healthcare pack
OK healthcare pack registers its connectors on demand
QF PACK BOUNDARY PASSED
```

## 5. ORM model split (done)

`hms/models.py` now contains only the **26 generic/admin models** (users, roles,
meta\*, catalogs, settings, audit, modules, menu, forms, workflow\*,
qrokflow\*, file upload, drawing annotation). The **41 healthcare models** live
in `packs/healthcare/models.py` and register through
`hms/services/qf_models.py`; the core resolves them by name only when the pack
is loaded. Core-only boot has no `Patient`; the healthcare pack provides it.

## 6. Consolidated DB abstraction (qf/db)

`qf/db/` is the single source of truth for all database-related definitions:

```text
qf/db/
  manifest.yaml
  tables/{core,healthcare}.yaml
  relations/{core,healthcare}.yaml
  migrations/
  permissions/{crud,rules}.yaml
  README.md
```

A multiagent fleet (D1 tables/relations, D2 migrations, D3 CRUD, D4 rules) is
filling it now.

## 7. Remaining template work

- Move healthcare page YAML into `packs/healthcare/pages` and make the page
  loader pack-aware.
- Split generic ERP builders (core/forms/staff/system/workflows) into a
  `packs/core_admin` pack so the template core plus generic admin can run
  without the healthcare vertical.
- Generate ORM models dynamically from `qf/db/tables` if the generic ORM
  mapping itself must leave Python.

## 8. Second split — auth-only core models

`hms/models.py` now contains only **User and Role** (auth). The 24 generic
admin/platform models live in `packs/core_platform/models.py`; the 41
healthcare models live in `packs/healthcare/models.py`. `hms/webforms.py`
contains only `LoginForm` and `UserForm`; the generic dynamic-form classes were
removed (the QF page engine renders forms from YAML).

Default packs: `QF_PACKS=core_platform,healthcare`.

```text
core models:          2   (User, Role)
core_platform models: 24  (catalogs, meta*, forms, workflow*, qrokflow*, files)
healthcare models:    41  (patients, encounters, clinical, pharmacy, billing...)

QF CORE MODULE PURITY GATE
  core Python modules:    33
  allowed infrastructure: 33
  non-essential modules:  0
  pack connector modules: 39
```

The remaining core modules are classified as:
- auth: `views/auth.py`, `models.py` (User/Role), `webforms.py` (login/user)
- I/O: `storage.py`, `r2.py`, `catalogs.py`, `operations.py`
- HTTP/API: `views/pages.py`, `__init__.py`, `config.py`, `extensions.py`
- QF engine: `qf_*`, `pages.py`, `dynamic.py`, `workflow.py`, `widgets`
- connector packs: `packs/core_platform`, `packs/healthcare`

`hms/models.py` re-exports the core_platform models for compatibility with the
QF engine and existing imports; the model classes themselves are not defined in
the core.

## 9. Connector/capability plugins (P1.22, issue #58)

Plugins are versioned capability packages (`packs/<name>/qf-plugin.yaml` +
entrypoint) loaded by the generic runtime in `hms/services/qf_plugins.py`.
The public author surface is `hms/services/qf_plugin_sdk.py` (no Flask/DB
imports): `Plugin`, stable `PluginError` taxonomy, typed schema validator,
`FixtureAdapter` and `PluginTestHarness`.

- Discovery/load/enable/disable/pin/dependencies/atomic rollback live in the
  generic runtime; `create_app()` and `create_builder_app()` call
  `load_plugins(strict=False)` so a broken optional plugin is logged and never
  blocks core boot.
- Manifests declare QF/API compatibility, permissions, typed query/command
  request/response contracts, config schema/secrets, services, connectors,
  seeders and models. Registration must match the manifest exactly; duplicate
  names, capability conflicts, missing entrypoints, path traversal and symlink
  escapes are rejected clearly.
- Page services bind through `provider: plugin` (`plugin` + `capability`) with
  service-level and capability-level fail-closed permissions, schema validation
  and stable error mapping. Plugin commands do not pass through Bend laws;
  QF-engine commands still do.
- Models register through `qf_models.register_model` (re-exported by
  `hms.models`) and roll back with the plugin. Runtime config resolves nested
  `env:`/`secret:` references before schema validation.
- Reference plugin: `packs/plugin_example` (local fixtures, no network).
  Tests: `tests/qf_plugins.py`,
  `packs/plugin_example/tests/test_plugin_example.py`. Docs: `docs/plugins.md`.
- Builder support: `provider: plugin` in the Services editor/list and lock
  summary (`plugin` count beside `declarative` and `connector`).
