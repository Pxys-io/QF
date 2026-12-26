# QF Platform Backlog — Gap Index

45 open, agent-ready issues tracking the path from the current QF snapshot to a complete declarative, metadata-driven low-code ERP platform.

Repo: `Pxys-io/QF` · Snapshot source: `Pxys-io/HMS` `qf-extensions` @ `42ebb66`.

Every issue body carries gap context, scope, acceptance criteria, suggested touchpoints and the Agent execution contract. Filter with `gh issue list -R Pxys-io/QF --label agent-ready --state open --limit 100`.

## P0 — Platform foundations

P0 — foundations: tenancy, auth, API, workflow/jobs/notifications, transactions, packaging, deployment.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#1](https://github.com/Pxys-io/QF/issues/1) | `5.1` | Pack page split and pack-aware page loader (Plan 23) | agent-ready, area:packaging, area:platform |
| [#3](https://github.com/Pxys-io/QF/issues/3) | `P0.1` | Multi-tenancy, organisation and data-scope model | agent-ready, area:platform, area:security |
| [#4](https://github.com/Pxys-io/QF/issues/4) | `5.2` | Installable module/pack format, dependency resolution and registry | agent-ready, area:builder, area:packaging |
| [#6](https://github.com/Pxys-io/QF/issues/6) | `P0.2` | Enterprise auth: SSO, 2FA, API tokens and service accounts | agent-ready, area:platform, area:security |
| [#7](https://github.com/Pxys-io/QF/issues/7) | `5.3` | Environment promotion, diff/rollback, publish history and per-tenant publishing | agent-ready, area:packaging, area:platform |
| [#10](https://github.com/Pxys-io/QF/issues/10) | `2.2` | Generated entity REST/GraphQL API with OpenAPI schema | agent-ready, area:api, area:platform |
| [#11](https://github.com/Pxys-io/QF/issues/11) | `5.4` | Standalone QF package, CLI and project scaffolding | agent-ready, area:packaging, area:platform |
| [#14](https://github.com/Pxys-io/QF/issues/14) | `2.3` | Webhooks, rate limiting and external integration builder | agent-ready, area:api, area:platform |
| [#15](https://github.com/Pxys-io/QF/issues/15) | `5.5` | Deploy latest QF widget/platform build to live servers with release process | agent-ready, area:ops, area:platform |
| [#16](https://github.com/Pxys-io/QF/issues/16) | `3.1` | Workflow engine depth: approvals, SLA, branches, delegation and timers | agent-ready, area:platform, area:workflow |
| [#21](https://github.com/Pxys-io/QF/issues/21) | `3.2` | Background jobs, scheduler, outbox queue, retries and DLQ | agent-ready, area:ops, area:platform, area:workflow |
| [#24](https://github.com/Pxys-io/QF/issues/24) | `3.3` | Notifications framework + email delivery via GitHub Actions workers | agent-ready, area:platform, area:workflow |
| [#28](https://github.com/Pxys-io/QF/issues/28) | `4.1` | Transaction semantics, optimistic locking, idempotency and sagas | agent-ready, area:dsl, area:platform |
| [#33](https://github.com/Pxys-io/QF/issues/33) | `4.2` | Generic concurrency/locking primitives for QF commands | agent-ready, area:dsl, area:workflow |
| [#36](https://github.com/Pxys-io/QF/issues/36) | `4.3` | Data migration/backfill DSL and reversible migrations | agent-ready, area:dsl, area:platform |
| [#41](https://github.com/Pxys-io/QF/issues/41) | `4.4` | Retention, archival and soft-delete lifecycle policies | agent-ready, area:dsl, area:platform |

## P1 — Language & DSL

P1 — DSL/runtime/UI: tooling, reactive widgets, views, specialized widgets, reporting, search, i18n, theme, imports, validation.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#2](https://github.com/Pxys-io/QF/issues/2) | `P1.5` | Reporting gaps: visual report builder, scheduled reports, drill-down, caching, PDF/XLSX | agent-ready, area:dsl, area:erp, area:widgets |
| [#5](https://github.com/Pxys-io/QF/issues/5) | `P1.6` | Global search, full-text index and faceted search | agent-ready, area:dsl, area:platform |
| [#8](https://github.com/Pxys-io/QF/issues/8) | `P1.7` | Localization, i18n and RTL support | agent-ready, area:builder, area:dsl, area:platform |
| [#13](https://github.com/Pxys-io/QF/issues/13) | `P1.8` | Theme and design-system layer with visual theme builder | agent-ready, area:builder, area:dsl, area:widgets |
| [#18](https://github.com/Pxys-io/QF/issues/18) | `P1.9` | Bulk import/export operations with mapping, validation and dry-run | agent-ready, area:dsl, area:platform |
| [#19](https://github.com/Pxys-io/QF/issues/19) | `P1.1` | Typed schema, static validation, compiler and language tooling | agent-ready, area:dsl, area:qa |
| [#22](https://github.com/Pxys-io/QF/issues/22) | `P1.10` | Domain validation and constraint framework | agent-ready, area:dsl, area:platform |
| [#23](https://github.com/Pxys-io/QF/issues/23) | `P1.2` | Reactive widgets and safe client action bridge | agent-ready, area:dsl, area:security, area:widgets |
| [#27](https://github.com/Pxys-io/QF/issues/27) | `P1.3` | Missing view types: calendar, Gantt, map, tree and pivot | agent-ready, area:dsl, area:widgets |
| [#39](https://github.com/Pxys-io/QF/issues/39) | `P1.4.1` | Specialized clinical and operational widgets (priority !!!) | agent-ready, area:dsl, area:widgets |
| [#40](https://github.com/Pxys-io/QF/issues/40) | `P1.4.2` | Media, capture and integration widgets (priority !!!) | agent-ready, area:dsl, area:widgets |
| [#43](https://github.com/Pxys-io/QF/issues/43) | `P1.4.3` | Layout and container widgets + composable widget grid | agent-ready, area:builder, area:dsl, area:widgets |

## P1 — Builder & authoring

P1 — visual authoring: canvas, workflow designer, templates/test runner, release UX.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#26](https://github.com/Pxys-io/QF/issues/26) | `B1` | Drag-and-drop page/layout/dashboard canvas with live preview | agent-ready, area:builder, area:widgets |
| [#30](https://github.com/Pxys-io/QF/issues/30) | `B2` | Visual workflow builder (states, transitions, approvals, tasks) | agent-ready, area:builder, area:workflow |
| [#34](https://github.com/Pxys-io/QF/issues/34) | `B3` | Template gallery, ERP starters and in-builder test runner | agent-ready, area:builder, area:erp |
| [#37](https://github.com/Pxys-io/QF/issues/37) | `B4` | Builder version history, draft diff, publish and rollback UX | agent-ready, area:builder, area:packaging |

## P1 — ERP primitives

P1 — reusable ERP kernel modules: accounting, inventory, procurement/sales, HR, assets/projects/mfg, documents, outputs.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#9](https://github.com/Pxys-io/QF/issues/9) | `E1` | Accounting core: GL, chart of accounts, journals, AR/AP, tax, multi-currency, period close | agent-ready, area:dsl, area:erp |
| [#12](https://github.com/Pxys-io/QF/issues/12) | `E2` | Inventory depth: valuation, batches/lots/serials, transfers, stocktakes, returns, reorder | agent-ready, area:dsl, area:erp |
| [#17](https://github.com/Pxys-io/QF/issues/17) | `E3` | Procurement and sales depth: approvals, price lists, discounts, credit limits, partials, returns, statements | agent-ready, area:dsl, area:erp |
| [#20](https://github.com/Pxys-io/QF/issues/20) | `E4` | HR and payroll primitives | agent-ready, area:dsl, area:erp |
| [#25](https://github.com/Pxys-io/QF/issues/25) | `E5` | Fixed assets, projects and manufacturing/BOM primitives | agent-ready, area:dsl, area:erp |
| [#29](https://github.com/Pxys-io/QF/issues/29) | `E6` | Generic line-item document and posting engine | agent-ready, area:dsl, area:erp |
| [#31](https://github.com/Pxys-io/QF/issues/31) | `E7` | ERP compliance and output pipelines: e-invoicing, bank reconciliation, barcode/print, mobile/offline, statements | agent-ready, area:dsl, area:erp |

## P2 — Quality, ops & security

P2 — hardening: observability, backup/export, performance, accessibility, security, QA gates.

| Issue | Gap ID | Title | Labels |
|---|---|---|---|
| [#32](https://github.com/Pxys-io/QF/issues/32) | `Q1` | Observability: metrics, tracing, error tracking, audit dashboards and job SLAs | agent-ready, area:ops, area:qa |
| [#35](https://github.com/Pxys-io/QF/issues/35) | `Q2` | Backup, restore and tenant/project data export-import | agent-ready, area:ops, area:platform |
| [#38](https://github.com/Pxys-io/QF/issues/38) | `Q3` | Performance, load and soak testing with caching/query-plan strategy | agent-ready, area:ops, area:qa |
| [#42](https://github.com/Pxys-io/QF/issues/42) | `Q4` | Accessibility and responsive QA for QF shell, pages, widgets and builder | agent-ready, area:builder, area:qa, area:widgets |
| [#45](https://github.com/Pxys-io/QF/issues/45) | `Q5` | Security hardening: secrets vault, field encryption/masking, GDPR export/delete, upload/SSRF controls | agent-ready, area:platform, area:security |
| [#46](https://github.com/Pxys-io/QF/issues/46) | `Q6` | QA hardening: fuzz/property tests, browser matrix, fix navigation console error and coverage gates | agent-ready, area:ops, area:qa |

## Suggested execution waves

These are dependency-aware starting points for isolated agents; parallel work is safe when file ownership is disjoint.

| Wave | Issues | Why |
|---|---|---|
| 1 — Foundations | `5.4` CLI/package, `P1.1` typed validation, `P0.1` tenancy, `P0.2` enterprise auth, `3.2` jobs/queue, `4.1` transaction/idempotency, `5.1` pack page split | Most other work composes on these; CLI and static validation also speed every agent. |
| 2 — DSL & platform surfaces | `2.2` API, `2.3` webhooks/integrations, `3.1` workflow depth, `3.3` notifications/email, `4.2` locks, `4.3` migrations, `4.4` lifecycle, `5.2` packs, `5.3` environments, `P1.2` reactive widgets, `P1.4.*` widget families, `B1` canvas, `Q6` QA gates | Builds direct user/agent-visible capabilities and closes key safety gaps. |
| 3 — Builder, ERP & platform breadth | `B2` workflow builder, `B3` templates, `B4` release UX, `P1.3` view types, `P1.5` reporting, `P1.6` search, `P1.7` i18n, `P1.8` themes, `P1.9` imports, `P1.10` validation, `E6` document engine, `E1` accounting, `E2` inventory, `E3` procurement/sales, `E4` HR, `E5` assets/projects/manufacturing, `E7` outputs | Delivers breadth; E1–E3 build on E6 and the completed platform foundations. |
| 4 — Hardening & rollout | `5.5` deploy/release, `Q1` observability, `Q2` backup/restore, `Q3` performance, `Q4` accessibility, `Q5` security hardening | Production readiness and evidence gates. |

## Isolated-agent rules

1. Clone `Pxys-io/QF`; branch from `main` as `feat/<gap-id>-<slug>`.
2. Read `AGENTS.md`, `docs/qf-erp-guide.md`, `Plan/15-qrokflow-1.1.md`, `Plan/16-qf-language-registry.md` and any issue-linked plans.
3. Never bypass QF with page-specific Python routes/templates/callbacks; extend the generic runtime/DSL/builder.
4. Keep all tests green; add targeted tests and evidence in the issue/PR. Use `/tmp` SQLite DBs only; never touch live DB/server.
5. Commit microcommits; update docs/`Plan/16` when adding a QF primitive. Report blockers/contract changes in the issue.
