# Platform features

Features added on top of the core page/query/command runtime.

## Localization (i18n) and RTL

- Locale catalogs: `qf/locales/<locale>.yaml` (e.g. `en.yaml`, `ar.yaml`) with translations and locale metadata.
- Runtime: locale negotiation from user/app/session/URL; helpers `current_locale()`, `translate()`, `format_date/number/money`, `is_rtl()`.
- Templates/context: `locale`, `lang`, `dir`, `is_rtl`, `t`/`translate`, `_`, format filters.
- RTL: `dir="rtl"` layout support in base templates/static CSS.
- Translation keys/labels can be used across pages, navigation, actions, messages and notifications.
- Files: `hms/services/qf_i18n.py` (+ compatibility aliases `i18n.py`, `locale.py`, `localization.py`, `translation.py`, `qf_locale.py`, `qf_translation.py`, `hms/i18n/__init__.py`).

## Global search and facets

- Declare searchable models via `search_indexes:` in page/shared YAML:
  ```yaml
  search_indexes:
    patients:
      model: Patient
      fields: [first_name, last_name, patient_number]
      title: {expr: "record.first_name + ' ' + record.last_name"}
      permission: view_patients
      url: {page: patient.workspace, params: {patient_id: id}}
  ```
- SQLite FTS5 backend (`qf_search_docs`/`qf_search_fts` + safe LIKE fallback); automatic index sync on QF command create/update/delete; reindex via `manage.py search-reindex`; status via `manage.py search-status`.
- Global search query `qf.search`; search page/widget (`type: search`), facets metadata, permission/tenant filtering, ranking/snippets, deep links.
- Files: `hms/services/qf_search.py`, `system_search.yaml` page, search widget/templates.

## Reporting, exports and jobs

- Report view + report definitions (`report_cache`, `report_schedules`, `report_runs`, `report_deliveries`, `report_jobs`).
- `hms/services/qf_reporting.py`: cache get/set/invalidate, multi-section report builder, schedules/runs/deliveries with test adapter, list helpers.
- `hms/services/qf_jobs.py`: async export jobs (`report_jobs`), formats CSV/XLSX/PDF/print (requirements `openpyxl`, `reportlab`); endpoints:
  - `GET /q/api/jobs/<id>` — status
  - `GET /q/api/jobs/<id>/download` — result file
- Schedule/delivery test adapter supports local testing without external mail/network.
- Caveat: async jobs currently use daemon thread in this implementation; production-grade worker queue/scheduler is tracked in FOCUS issues (#21/#24). Visual report builder/drill-down is partial/planned (#2).

## Tenant metering, quotas and billing hooks

See [Metering reference](../reference/metering.md). Summary:

- `qf/plans.yaml`: tenant plans, soft/hard limits per metric (daily/monthly), default plan.
- Tables: `usage_events`, `usage_counters`, `usage_plan_assignments`, `billing_records`.
- Service: `hms/services/qf_metering.py` records usage (`api_requests`, `query_calls`, `action_calls`, `rows_created`, `upload_bytes`, `jobs`, `reports`, `emails`, `active_users`), evaluates quotas, writes counters, supports billing adapters (`manual`, `webhook` via `2.3`).
- Enforcement hooks in page/API/storage/job paths; over-limit returns quota error envelope (402/429-style) and audits denial.
- Admin page `admin.metering` (`admin_metering.yaml`) shows usage summary/counters/events/plans/billing; capabilities `metering.summary_rows`, `metering.export_rows`, `metering.billing.generate` bridged through `provider: qf` services / platform connectors.
- Local-first design: no external billing provider required; manual adapter works offline; optional webhook hook.

## Generated API (REST / GraphQL / OpenAPI)

- Blueprint `hms/views/api.py` mounted at `/api`, `/q/api`, `/api/v1`.
- Metadata-driven endpoints:
  - `POST /api/token`, `/api/login`, `/api/auth/token` — token issue
  - `GET/POST /api/entities/<entity>` — list/create; `GET/PUT/PATCH/DELETE /api/entities/<entity>/<record_id>` — get/update/delete
  - `GET /api/entities/` (no trailing slash alias) — registered entities list
  - `GET/POST /api/query/<name>`, `/api/queries/<name>` — query execution
  - `POST /api/command/<name>`, `/api/commands/<name>` — command execution
  - `POST /api/sequences/<name>` — allocate a declarative sequence/ID (idempotent via `Idempotency-Key` header or body `idempotency_key`; see [Sequences](sequences.md))
  - `POST/GET /api/graphql` — GraphQL facade
  - `GET /api/openapi.json`, `/api/openapi.yaml`, `/api/schema`, `/api/schema.json` — schema docs
  - `GET /api/docs`, `/api/docs/`, `/api/swagger` — interactive docs
  - `GET /api/health` — API health
- Auth via token/bearer context (`_actor_or_401`), permission/rule/Bend checks apply; errors normalized via handlers.
- Backlog: enterprise token/OAuth/2FA depth (#6), generated API extensions (#10).

## Packs and modules

- `pack.yaml` manifests for packs/examples: name, version, dependencies, QF compatibility, assets, migrations, models/connectors metadata; lockfile records resolved versions/hashes.
- `hms/services/qf_packs.py` + `qf_connectors.py`: pack discovery, validation/signed archives, install/upgrade/uninstall/enable/disable/export commands via `manage.py pack-*` (uses `QF_PACK_ROOT`/`--root`).
- `QF_PACKS` selects active connector packs at runtime (`core_platform,healthcare` default).
- Pack purity tests (`qf_packs.py`, `qf_module_purity.py`, `qf_pack_system`/`qf_packs_install` in relevant branches) ensure core boots without verticals and pack pages/assets load cleanly.
- Backlog: full pack page split (#1), registry/marketplace (#4), page-pack ownership move.

## Bend laws and proofs

- `qf/bend/laws/{common,clinical,finance,inventory,platform,warehouse,accounting}.bend` — pure Bend domain invariants (IDs, ranges, enums, dates, booking overlap, bed status, payments/refunds, invoices/claims transitions, stock/dispense/batch/movement, prescriptions/vitals/records, platform workflow/forms/meta/roles/settings/menus/widgets, warehouse ERP, accounting balancing).
- `qf/bend/proofs/*.bend` executable proofs; `qf/bend/PROOF.bend` aggregates; `bend PROOF.bend` → `PROOF OK`.
- `hms/services/qf_bend.py`: `COMMAND_LAWS` explicit map for each command service (no generic fallback), `BEND_PRELUDE`, `LAW_MODULE`, `_checks_for`, `validate_command`; state-aware `bend_law` steps; `check_law(law, args)` ad-hoc law evaluation; `with_lock` booking/bed races.
- Missing Bend or failed law refuses writes (`QF_BEND_REQUIRED=0` explicit degraded override only).
- `tests/bend_laws.py`, `tests/bend_booking.py`, `tests/bend_warehouse.py` cover proof, safe/unsafe payloads, concurrency, missing-Bend fail-closed.
- API `/health` and builder Services show Bend availability/law mapping.

## Settings / feature flags

`SystemSetting` key/value store exists; typed settings/feature-flag schema/UI is planned in FOCUS issue #65. `settings.*` pages expose operations/organisation/catalogs settings.

## Access scopes / sharing / delegation

See [Permissions & access](permissions-access.md#4-record-scopes-sharing-and-delegation-p128).
