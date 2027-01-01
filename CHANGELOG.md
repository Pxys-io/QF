# Changelog

## Unreleased — 2026-12-31

### Added
- Offline-idempotent sequence/ID generator: declarative `sequences:` formats (`####` random digits, `{seq:04}` counters, `YYYY/MM/DD`, `{uuid}`, `{ulid}`, `{device}`, `{hex:N}`), daily/monthly/yearly reset, scoped counters, idempotency-key ledger with conflict detection, command field source, `sequence` step primitive, safe-expression helper, `POST /api/sequences/<name>`, Page Studio Sequences editor, tables/migration `0009-platform-sequences`.
- Migration & DB versioning: SHA-256 checksums on migrations, checksum-drift detection, `db_version()`/`db-version` CLI, schema-migrate `--dry-run`, declarative `backfill` data migrations, `schema-migration-new` helper, `QF_DB_VERSION_STRICT`. `reset-db`/`init-db` now sync the migration ledger so fresh DBs start at head.
- Page widgets runtime: top-level `widgets:` library, shared `_*.yaml` widgets, view `widgets:`/`widget:` refs, inline/override widgets, `page.header_widgets`, widget types `metric`, `list`, `chart`, `detail`, `quick_actions`, `custom` (sandboxed iframe) and `search`.
- Builder: Page Studio Widgets editor, view widget wiring, header-widgets editor, widget vocabulary/parity manifest.
- Warehouse ERP example widget dashboard + shared widgets; QF ERP guide.
- Merged platform features: generated REST/GraphQL/OpenAPI API surface, global FTS5 search + facets, i18n/RTL, reporting/cache/schedules/export-job primitives, tenant usage metering/quotas, record scopes/sharing/delegation, installable pack manifests/lockfile, inventory depth.
- Full documentation set in `docs/` and open-source project files (MIT license, contributing, security policy).

### Fixed
- `ilike`/filter vocabulary validation, project relation rows / count projections, column comparison filters, widget link serialization, platform access relations/migration, module purity allowlist, API routes purity classification, deterministic platform connector discovery, test survey counts/window checks.
- Restored OncoEngine reference project files in the standalone repo.

### Changed
- QF standalone snapshot seeded from `Pxys-io/HMS` `qf-extensions`.
- Added `tests/qf_db_versioning.py` and widget/builder/ERP tests to the suite.

## Initial snapshot

- Imported QF/Qflow platform + HealthOS reference app from `Pxys-io/HMS` `qf-extensions` @ `42ebb66`.
