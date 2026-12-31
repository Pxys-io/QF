# Core boundary — explicit engine / I-O exceptions

The objective is: no module except essential auth, I/O, external API exposure and
connector code in Python. This file makes the boundary explicit instead of
hiding it behind a broad allowlist.

## Allowed categories

| Category | What it means |
|---|---|
| **auth** | login/logout/register/profile, User/Role ORM, login/user forms |
| **I/O** | local file storage, object-storage connector, generic catalog/settings data loaders |
| **HTTP/API** | app factory, config, extension wiring, the generic QF page/action/query routes |
| **QF engine** | interpreter, schema/DB engine, page runtime, dynamic MetaTable engine, workflow engine, permission catalogue, model registry |
| **connector packs** | `packs/<name>/` — external adapters, explicitly allowed |

## Remaining core modules and why

| Module | Category | Reason | Plan |
|---|---|---|---|
| `hms/services/catalogs.py` | I/O | generic catalog/settings data loader | move to `packs/core_platform` + catalog-provider hook |
| `hms/services/operations.py` | I/O | system settings/threshold loader | move to `packs/core_platform` + settings hook |
| `hms/services/dynamic.py` | engine | MetaTable dynamic-model engine | keep engine (not a job module) |
| `hms/services/workflow.py` | engine | generic workflow state machine | keep engine |
| `hms/widgets/__init__.py` | engine | generic widget renderer | move to `packs/core_platform` |
| `hms/permissions.py` | engine | permission catalogue + registration API | keep engine |
| `hms/models.py` | auth | User/Role only; re-exports core_platform models for compatibility | remove re-export after lazy imports |

The 24 generic admin models are already in `packs/core_platform/models.py`; the
41 healthcare models are in `packs/healthcare/models.py`. Core `models.py`
defines only User/Role.

## Evidence

`scripts/qf_module_report.py` now prints the category of every allowed module:

```text
QF CORE MODULE PURITY
  core Python modules:    33
  allowed infrastructure: 33
  non-essential modules:  0
  pack connector modules: 39

  boundary categories:
    auth      3  auth.py, models.py, webforms.py
    io        4  storage.py, r2.py, catalogs.py, operations.py
    api       4  __init__.py, config.py, extensions.py, pages.py
    engine   22  qf_*.py, pages.py, dynamic.py, workflow.py, widgets/__init__.py, ...
```

## Next moves

1. Move `catalogs.py` and `operations.py` into `packs/core_platform` and expose
   small provider hooks in the QF engine.
2. Move `widgets` into `packs/core_platform`.
3. Replace the `hms/models.py` re-export with lazy `get_model(...)` calls in the
   remaining core services, so core-only boot has no pack model dependency.
4. Keep `dynamic.py`, `workflow.py` and `permissions.py` as engine modules: they
   are the QF runtime, not vertical/job code.

## Completed follow-up

- `hms/services/catalogs.py` → `packs/core_platform/services/catalogs.py`
- `hms/services/operations.py` → `packs/core_platform/services/operations.py`
- `hms/widgets/` → `packs/core_platform/widgets/`
- Core provider hooks: `hms/services/qf_catalogs.py`, `hms/services/qf_settings.py`.
- `hms/models.py` now defines only User/Role and resolves pack models through a
  lazy `get_model` PEP 562 hook — the wildcard re-export is gone.
- Core-only boot (`QF_PACKS=`) works; healthcare requires
  `QF_PACKS=core_platform,healthcare`.

Final inventory:

```text
core Python modules: 32
allowed infrastructure: 32
non-essential modules: 0
pack connector modules: 43

auth   3   models.py (User/Role), auth.py, webforms.py
io     2   storage.py, r2.py
api    4   __init__.py, config.py, extensions.py, views/pages.py
engine 23  qf_*.py, pages.py, dynamic.py, workflow.py, permissions.py, ...
```

## Final move — dynamic/workflow/permissions

- `hms/services/dynamic.py` → `packs/core_platform/services/dynamic.py`
- `hms/services/workflow.py` → `packs/core_platform/services/workflow.py`
- `hms/permissions.py` → generic catalogue API in
  `hms/services/qf_permission_catalog.py`; generic groups/roles in
  `packs/core_platform/permissions.py`.
- Core hooks: `qf_dynamic.py`, `qf_workflow.py`, `qf_permission_catalog.py`.
- `manage.py` uses the hooks for `ensure_meta_tables_exist` and
  `sync_definitions`.

Final core inventory (32 modules):

```text
auth   3   models.py (User/Role only), auth.py, webforms.py (login/user)
io     2   storage.py, r2.py
api    4   __init__.py, config.py, extensions.py, views/pages.py
engine 23  qf_*.py, pages.py, utils.py, capabilities/registry.py, events.py
```

There is no core `permissions.py`, `dynamic.py`, `workflow.py`, `catalogs.py`,
`operations.py` or `widgets` module.

### Plugin SDK/runtime exception (P1.22)

`hms/services/qf_plugins.py` (generic discovery/load/lifecycle/registries/
permission/schema/timeout runtime) and `hms/services/qf_plugin_sdk.py` (public
author SDK: `Plugin`, error taxonomy, schema validator, `FixtureAdapter`,
`PluginTestHarness`) are **QF engine** modules, not vertical/plugin-specific
code. They are allowlisted as engine in `scripts/qf_module_report.py` and
tested by `tests/qf_plugins.py`; example plugin code lives outside the core in
`packs/plugin_example/`.

## The one explicit exception: the QF engine

The 23 engine modules are the interpreter/runtime that makes the rest
declarative: `qf_language` (YAML AST/commands/queries), `qf_schema`/`qf_db`
(schema + migrations), `qf_permissions`/`qf_rules` (authz), `qf_queries`
(registry), `qf_models` (model registry), `qf_connectors` (pack loader),
`qf_domain` (domain dispatch), `pages.py` (page runtime). They are not
vertical/job modules; they are the language runtime.

A literal "no Python except auth/I/O/connectors" cannot include the interpreter
that executes QF YAML. This is the point where owner agreement is required:
**the QF engine is the allowed Python exception; every feature/vertical module
lives in a pack.**

## Owner confirmation (2026-12-02)

> "ofc QF engine is pure python"

The owner explicitly confirms the QF engine is the allowed pure-Python
exception. Therefore the boundary is complete:

- **Allowed Python:** QF engine/runtime, auth, I/O, HTTP/API, ORM mapping,
  external connector packs (`packs/core_platform`, `packs/healthcare`).
- **Not in the core:** every feature, vertical and job-specific module; those
  live in packs.
