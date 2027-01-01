# Glossary

| Term | Definition |
|---|---|
| **QF / Qflow / Qrokflow** | The declarative metadata-driven app DSL/platform in this repository. |
| **Page** | A YAML screen definition (`pages/*.yaml`) with tabs/subtabs, header actions/widgets, views, actions, queries/commands exports. |
| **Tab / subtab** | Navigation unit inside a page; points at a view and can carry permission/hidden/default/badge. |
| **View** | Renderer type for a tab/region (list, form, detail, dashboard, board, report, chart, timeline, calendar planned, etc.). |
| **Field / column** | Typed control/display in a form/list/detail with validation/options/permissions. |
| **Action** | Declarative button/link/command trigger (`actions:` or page/view `actions`). |
| **Query** | Declarative read definition (`queries:`), one of 14 modes (rows/single/summary/compose/switch/series/union/board/expand/aggregate/context/constant/service/dynamic_fields). |
| **Command** | Declarative write/action definition (`commands:`), 7 operations (create/update/upsert/delete/soft_delete/settings/service). |
| **Service** | Named query/command declared in `qf/services/*.yaml`; provider `qf` (spec/steps) or `connector` (Python bridge). |
| **Step engine** | Generic YAML step runner (`find/create/update/upsert/delete/query/service/if/foreach/map/set/assert/return/primitive/with_lock`). |
| **Widget** | Reusable UI block declared in `widgets:` and attached by name/inline/overrides; types metric/list/chart/detail/quick_actions/custom/search. |
| **Header widget** | Widget grid above the tab bar on every tab (`page.header_widgets`). |
| **Custom widget** | Published `QrokflowWidget` rendered in a sandboxed iframe with CSP + `window.QROKFLOW_DATA`. |
| **Catalog** | Data-backed option list (`options: {catalog: key, use_code: true}`), tenant-editable. |
| **Definition / fragment** | Reusable YAML block in `definitions:` (`pages/_shared.yaml` or page-local), expanded with `use:`/`with:`. |
| **Safe expression** | Restricted expression evaluated by `safe_eval`; no arbitrary Python. |
| **Predicate** | Safe client/server expression tree (`all/any/not` + field/op/value) for UI visibility/rules. |
| **Table spec** | YAML table definition in `qf/db/tables` (columns/types/constraints/indexes/FKs/unique constraints). |
| **Relation spec** | Named `belongs_to`/`has_many`/`many_to_many` relation in `qf/db/relations` (from/to/fk/backref/secondary). |
| **Migration** | Declarative file `qf/db/migrations/NNNN-slug.yaml` with ordered operations (create_table/add_column/create_index/rebuild_table/backfill), checksummed and recorded in `qf_schema_migrations`. |
| **Backfill** | Data migration operation updating matching rows with literal/expression values; dry-run supported. |
| **Ledger** | `qf_schema_migrations` table storing append-only migration/schema change entries with success/checksum metadata. |
| **Checksum drift** | Applied migration file changed after apply (recorded SHA-256 differs); `in_sync` false. |
| **Sequence** | Named declarative ID/number rule (`sequences:` / `qf/sequences/*.yaml`) with format tokens, reset, scope, device and optional permission. |
| **Sequence allocation ledger** | `qf_sequence_allocations` rows storing every value plus optional idempotency key and payload fingerprint; counters live in `qf_sequence_counters`. |
| **Idempotency key** | Caller-retry key for sequence allocation; same key + same payload replays the stored value, different payload raises conflict. |
| **DB version** | `current` applied migration vs `head` latest declared migration; pending/failed/drift make out of sync. |
| **Bend** | External proof-oriented language used for fail-closed domain law validation (`qf/bend/*.bend`). |
| **Law / proof** | Pure Bend invariant (`placings/laws`) and executable proof aggregated by `PROOF.bend`. |
| **Pack** | Versioned module bundle (models/connectors/pages/services/assets/migrations) described by `pack.yaml`, installed/locked via pack system. |
| **Connector** | Python capability adapter registered by a pack (`provider: connector`) for external/domain services. |
| **Previous/global runtime files** | `_*.yaml` fragments declaring shared `definitions:`, `widgets:`, global queries/commands/search indexes. |
| **Search index** | `search_indexes:` metadata powering SQLite FTS5 global search (`qf.search`, `type: search` widget). |
| **Report cache/schedule/job** | Reporting primitives (`report_cache`, `report_schedules`, `report_runs`, `report_deliveries`, `report_jobs`). |
| **Metering** | Tenant usage events/counters/plans/quotas/billing hooks (`qf_metering`, `qf/plans.yaml`, `admin.metering` page). |
| **Scope / ACL / Delegation** | Record-level permission modes (`own/team/unit/territory/branch/tenant/all`), share grants (`record_shares`), time-bounded permission delegation (`permission_delegations`), simulator (`access.simulator`). |
| **Builder / Page Studio** | Standalone visual authoring app (`app_builder.py`, `/builder`) with structured + full YAML editors. |
| **Project** | Builder project directory (`projects/<slug>/`) containing app YAML, qf db/services/pages, project DB. |
| **Purity gates** | Automated checks for declarative functions/routes/schema, core module boundaries, primitive imports and pack boundaries. |
| **FOCUS** | Label on GitHub backlog issues intended for automated/isolated agent execution. |
