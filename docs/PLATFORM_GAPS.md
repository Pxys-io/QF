# QF Platform Backlog — Gap Index

65 open, agent-ready FOCUS issues tracking the path from the current QF snapshot to a complete declarative, metadata-driven low-code ERP platform.

Repo: `Pxys-io/QF` · Snapshot source: `Pxys-io/HMS` `qf-extensions` @ `42ebb66`.

Every open issue carries the `FOCUS` label, gap context, scope, acceptance criteria, suggested touchpoints and the Agent execution contract. Filter with `gh issue list -R Pxys-io/QF --label FOCUS --state open --limit 100`.

New issues avoid mandatory external SaaS/token dependencies; use local DB, standard library, open-source dependencies and offline-capable pluggable adapters. The only deliberate GitHub-hosted exception is email dispatch via GitHub Actions workers in `#24` (owner direction).

## P0 — Platform foundations

P0 — foundations: tenancy, auth, API, workflow/jobs/notifications, transactions, packaging, deployment, metering.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#1](https://github.com/Pxys-io/QF/issues/1) | `5.1` | Pack page split and pack-aware page loader (Plan 23) | area:packaging, area:platform |
| [#3](https://github.com/Pxys-io/QF/issues/3) | `P0.1` | Multi-tenancy, organisation and data-scope model | area:platform, area:security |
| [#4](https://github.com/Pxys-io/QF/issues/4) | `5.2` | Installable module/pack format, dependency resolution and registry | area:builder, area:packaging |
| [#6](https://github.com/Pxys-io/QF/issues/6) | `P0.2` | Enterprise auth: SSO, 2FA, API tokens and service accounts | area:platform, area:security |
| [#7](https://github.com/Pxys-io/QF/issues/7) | `5.3` | Environment promotion, diff/rollback, publish history and per-tenant publishing | area:packaging, area:platform |
| [#10](https://github.com/Pxys-io/QF/issues/10) | `2.2` | Generated entity REST/GraphQL API with OpenAPI schema | area:api, area:platform |
| [#11](https://github.com/Pxys-io/QF/issues/11) | `5.4` | Standalone QF package, CLI and project scaffolding | area:packaging, area:platform |
| [#14](https://github.com/Pxys-io/QF/issues/14) | `2.3` | Webhooks, rate limiting and external integration builder | area:api, area:platform |
| [#15](https://github.com/Pxys-io/QF/issues/15) | `5.5` | Deploy latest QF widget/platform build to live servers with release process | area:ops, area:platform |
| [#16](https://github.com/Pxys-io/QF/issues/16) | `3.1` | Workflow engine depth: approvals, SLA, branches, delegation and timers | area:platform, area:workflow |
| [#21](https://github.com/Pxys-io/QF/issues/21) | `3.2` | Background jobs, scheduler, outbox queue, retries and DLQ | area:ops, area:platform, area:workflow |
| [#24](https://github.com/Pxys-io/QF/issues/24) | `3.3` | Notifications framework + email delivery via GitHub Actions workers | area:platform, area:workflow |
| [#28](https://github.com/Pxys-io/QF/issues/28) | `4.1` | Transaction semantics, optimistic locking, idempotency and sagas | area:dsl, area:platform |
| [#33](https://github.com/Pxys-io/QF/issues/33) | `4.2` | Generic concurrency/locking primitives for QF commands | area:dsl, area:workflow |
| [#36](https://github.com/Pxys-io/QF/issues/36) | `4.3` | Data migration/backfill DSL and reversible migrations | area:dsl, area:platform |
| [#41](https://github.com/Pxys-io/QF/issues/41) | `4.4` | Retention, archival and soft-delete lifecycle policies | area:dsl, area:platform |
| [#62](https://github.com/Pxys-io/QF/issues/62) | `P1.26` | Tenant usage metering, quotas and billing hooks | area:api, area:ops, area:platform |

## P1 — Language & DSL

P1 — DSL/runtime/UI: tooling, hooks, audit, collaboration, bulk/saved views, query depth, widgets, views, reporting, search, i18n, themes, import/export, validation, fields, seeds, testing SDK, plugins, data quality, upgrades, docs, permissions, settings.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#2](https://github.com/Pxys-io/QF/issues/2) | `P1.5` | Reporting gaps: visual report builder, scheduled reports, drill-down, caching, PDF/XLSX | area:dsl, area:erp, area:widgets |
| [#5](https://github.com/Pxys-io/QF/issues/5) | `P1.6` | Global search, full-text index and faceted search | area:dsl, area:platform |
| [#8](https://github.com/Pxys-io/QF/issues/8) | `P1.7` | Localization, i18n and RTL support | area:builder, area:dsl, area:platform |
| [#13](https://github.com/Pxys-io/QF/issues/13) | `P1.8` | Theme and design-system layer with visual theme builder | area:builder, area:dsl, area:widgets |
| [#18](https://github.com/Pxys-io/QF/issues/18) | `P1.9` | Bulk import/export operations with mapping, validation and dry-run | area:dsl, area:platform |
| [#19](https://github.com/Pxys-io/QF/issues/19) | `P1.1` | Typed schema, static validation, compiler and language tooling | area:dsl, area:qa |
| [#22](https://github.com/Pxys-io/QF/issues/22) | `P1.10` | Domain validation and constraint framework | area:dsl, area:platform |
| [#23](https://github.com/Pxys-io/QF/issues/23) | `P1.2` | Reactive widgets and safe client action bridge | area:dsl, area:security, area:widgets |
| [#27](https://github.com/Pxys-io/QF/issues/27) | `P1.3` | Missing view types: calendar, Gantt, map, tree and pivot | area:dsl, area:widgets |
| [#39](https://github.com/Pxys-io/QF/issues/39) | `P1.4.1` | Specialized clinical and operational widgets (priority !!!) | area:dsl, area:widgets |
| [#40](https://github.com/Pxys-io/QF/issues/40) | `P1.4.2` | Media, capture and integration widgets (priority !!!) | area:dsl, area:widgets |
| [#43](https://github.com/Pxys-io/QF/issues/43) | `P1.4.3` | Layout and container widgets + composable widget grid | area:builder, area:dsl, area:widgets |
| [#47](https://github.com/Pxys-io/QF/issues/47) | `P1.11` | Entity lifecycle hooks, computed fields and declarative triggers | area:dsl, area:platform |
| [#48](https://github.com/Pxys-io/QF/issues/48) | `P1.12` | Audit trail completeness, record change history and tamper-evidence | area:dsl, area:platform, area:security |
| [#49](https://github.com/Pxys-io/QF/issues/49) | `P1.13` | Record collaboration: comments, mentions, watchers and activity feed | area:dsl, area:widgets, area:workflow |
| [#50](https://github.com/Pxys-io/QF/issues/50) | `P1.14` | Bulk list selection and bulk actions | area:dsl, area:erp, area:widgets |
| [#51](https://github.com/Pxys-io/QF/issues/51) | `P1.15` | Saved views, filters, user preferences and bookmarks | area:builder, area:dsl, area:widgets |
| [#52](https://github.com/Pxys-io/QF/issues/52) | `P1.16` | Query engine depth: joins, multi-level relations, window functions, reusable subqueries | area:dsl, area:platform |
| [#53](https://github.com/Pxys-io/QF/issues/53) | `P1.17` | Filter/operator and builder vocabulary parity: strict unknown-op validation (ilike bug) | area:builder, area:dsl, area:qa |
| [#54](https://github.com/Pxys-io/QF/issues/54) | `P1.18` | DSL versioning, compatibility policy and app upgrade/migration tooling | area:dsl, area:packaging, area:platform |
| [#55](https://github.com/Pxys-io/QF/issues/55) | `P1.19` | Rich field types and composite inputs | area:dsl, area:widgets |
| [#56](https://github.com/Pxys-io/QF/issues/56) | `P1.20` | Declarative seed profiles, fixtures and demo data generators | area:dsl, area:platform, area:qa |
| [#57](https://github.com/Pxys-io/QF/issues/57) | `P1.21` | Declarative app testing SDK: fixtures, page/action assertions and golden contracts | area:builder, area:dsl, area:qa |
| [#58](https://github.com/Pxys-io/QF/issues/58) | `P1.22` | Connector and capability plugin SDK with versioned extension contract — implemented in `hms/services/qf_plugin_sdk.py` + `qf_plugins.py`, docs in `docs/plugins.md`, tests in `tests/qf_plugins.py` | area:dsl, area:packaging, area:platform |
| [#59](https://github.com/Pxys-io/QF/issues/59) | `P1.23` | Generic duplicate detection, merge and data-quality rules | area:dsl, area:erp, area:platform |
| [#64](https://github.com/Pxys-io/QF/issues/64) | `P1.28` | Record sharing, hierarchy/territory scopes and delegated permissions | area:erp, area:platform, area:security |
| [#65](https://github.com/Pxys-io/QF/issues/65) | `P1.29` | Typed settings, feature flags and tenant rollout controls | area:dsl, area:platform |

## P1 — Builder & authoring

P1 — visual authoring: canvas, workflow designer, templates/test runner, release UX.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#26](https://github.com/Pxys-io/QF/issues/26) | `B1` | Drag-and-drop page/layout/dashboard canvas with live preview | area:builder, area:widgets |
| [#30](https://github.com/Pxys-io/QF/issues/30) | `B2` | Visual workflow builder (states, transitions, approvals, tasks) | area:builder, area:workflow |
| [#34](https://github.com/Pxys-io/QF/issues/34) | `B3` | Template gallery, ERP starters and in-builder test runner | area:builder, area:erp |
| [#37](https://github.com/Pxys-io/QF/issues/37) | `B4` | Builder version history, draft diff, publish and rollback UX | area:builder, area:packaging |

## P1 — ERP primitives

P1 — reusable ERP kernel modules: accounting, inventory, procurement/sales, HR, assets/projects/mfg, documents, outputs.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#9](https://github.com/Pxys-io/QF/issues/9) | `E1` | Accounting core: GL, chart of accounts, journals, AR/AP, tax, multi-currency, period close | area:dsl, area:erp |
| [#12](https://github.com/Pxys-io/QF/issues/12) | `E2` | Inventory depth: valuation, batches/lots/serials, transfers, stocktakes, returns, reorder | area:dsl, area:erp |
| [#17](https://github.com/Pxys-io/QF/issues/17) | `E3` | Procurement and sales depth: approvals, price lists, discounts, credit limits, partials, returns, statements | area:dsl, area:erp |
| [#20](https://github.com/Pxys-io/QF/issues/20) | `E4` | HR and payroll primitives | area:dsl, area:erp |
| [#25](https://github.com/Pxys-io/QF/issues/25) | `E5` | Fixed assets, projects and manufacturing/BOM primitives | area:dsl, area:erp |
| [#29](https://github.com/Pxys-io/QF/issues/29) | `E6` | Generic line-item document and posting engine | area:dsl, area:erp |
| [#31](https://github.com/Pxys-io/QF/issues/31) | `E7` | ERP compliance and output pipelines: e-invoicing, bank reconciliation, barcode/print, mobile/offline, statements | area:dsl, area:erp |

## P2 — Quality, ops & security

P2 — hardening: observability, backup/export, performance, accessibility, security, QA gates, self-hosted assets, PostgreSQL parity.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#32](https://github.com/Pxys-io/QF/issues/32) | `Q1` | Observability: metrics, tracing, error tracking, audit dashboards and job SLAs | area:ops, area:qa |
| [#35](https://github.com/Pxys-io/QF/issues/35) | `Q2` | Backup, restore and tenant/project data export-import | area:ops, area:platform |
| [#38](https://github.com/Pxys-io/QF/issues/38) | `Q3` | Performance, load and soak testing with caching/query-plan strategy | area:ops, area:qa |
| [#42](https://github.com/Pxys-io/QF/issues/42) | `Q4` | Accessibility and responsive QA for QF shell, pages, widgets and builder | area:builder, area:qa, area:widgets |
| [#45](https://github.com/Pxys-io/QF/issues/45) | `Q5` | Security hardening: secrets vault, field encryption/masking, GDPR export/delete, upload/SSRF controls | area:platform, area:security |
| [#46](https://github.com/Pxys-io/QF/issues/46) | `Q6` | QA hardening: fuzz/property tests, browser matrix, fix navigation console error and coverage gates | area:ops, area:qa |
| [#60](https://github.com/Pxys-io/QF/issues/60) | `P1.24` | Self-host frontend assets and remove runtime CDN dependency | area:ops, area:qa, area:widgets |
| [#61](https://github.com/Pxys-io/QF/issues/61) | `P1.25` | PostgreSQL/production database parity and portability test matrix | area:ops, area:platform, area:qa |
| [#63](https://github.com/Pxys-io/QF/issues/63) | `P1.27` | Generated DSL reference, schema catalog and offline examples site | area:builder, area:dsl, area:qa |
| [#66](https://github.com/Pxys-io/QF/issues/66) | `P1.30` | Local-first storage abstraction, thumbnails, quotas and storage migration | area:ops, area:platform, area:security |

## Suggested execution waves

These are dependency-aware starting points for isolated agents; parallel work is safe when file ownership is disjoint.

| Wave | Issues | Why |
|---|---|---|
| 1 — Foundations | `5.4` CLI/package, `P1.1` typed validation, `P1.17` operator/parity fix, `P0.1` tenancy, `P0.2` enterprise auth, `3.2` jobs/queue, `4.1` transaction/idempotency, `5.1` pack page split, `P1.24` self-hosted assets | Most other work composes on these; CLI/static validation and offline assets unblock every agent and test. |
| 2 — Core platform surfaces | `2.2` API, `2.3` webhooks/integrations, `3.1` workflow depth, `3.3` notifications/email, `4.2` locks, `4.3` migrations, `4.4` lifecycle, `5.2` packs, `5.3` environments, `P1.2` reactive widgets, `P1.11` hooks, `P1.12` audit/history, `P1.16` query depth, `P1.19` rich fields, `P1.20` seeds, `P1.21` testing SDK, `P1.4.*` widget families, `B1` canvas, `Q6` QA gates | Direct user/agent-visible capabilities and safety foundations. |
| 3 — Builder, ERP & breadth | `B2` workflow builder, `B3` templates, `B4` release UX, `P1.3` view types, `P1.5` reporting, `P1.6` search, `P1.7` i18n, `P1.8` themes, `P1.9` imports, `P1.10` validation, `P1.13` collaboration, `P1.14` bulk actions, `P1.15` saved views, `P1.18` DSL upgrades, `P1.22` plugin SDK, `P1.23` dedupe/merge, `P1.28` scopes/sharing, `P1.29` settings/flags, `P1.30` storage, `E6` document engine, `E1` accounting, `E2` inventory, `E3` procurement/sales, `E4` HR, `E5` assets/projects/manufacturing, `E7` outputs | Delivers breadth; E1–E3 build on E6 and platform foundations. |
| 4 — Hardening & rollout | `5.5` deploy/release, `P1.25` PostgreSQL parity, `P1.26` tenant metering, `P1.27` generated docs, `Q1` observability, `Q2` backup/restore, `Q3` performance, `Q4` accessibility, `Q5` security hardening | Production readiness and evidence gates. |

## Isolated-agent rules

1. Clone `Pxys-io/QF`; branch from `main` as `feat/<gap-id>-<slug>`.
2. Read `AGENTS.md`, `docs/qf-erp-guide.md`, `Plan/15-qrokflow-1.1.md`, `Plan/16-qf-language-registry.md` and any issue-linked plans.
3. Never bypass QF with page-specific Python routes/templates/callbacks; extend the generic runtime/DSL/builder.
4. Keep all tests green; add targeted tests and evidence in the issue/PR. Use `/tmp` SQLite DBs only; never touch live DB/server.
5. Commit microcommits; update docs/`Plan/16` when adding a QF primitive. Report blockers/contract changes in the issue.
6. **No mandatory external SaaS/token dependencies** (Cloudflare, hosted DB, etc.); use local/open-source adapters with graceful optional hooks.
