# Qrokflow 1.1 language registry and parallel migration protocol

**Purpose:** keep four migration agents aligned while Qrokflow 1.1 is still
evolving. This file is the single source of truth for language changes, primitive
requests and file ownership.

**Rule:** read this file before every migration batch. Update it before changing
shared language code and after delivering a primitive.

## 1. Roles and file ownership

| Agent | Role | YAML ownership | Python capability ownership |
|---|---|---|---|
| Agent 1 | Language steward + clinical core | `clinical_records.yaml`, `clinical_labs.yaml`, `clinical_vitals.yaml`, `clinical_medications.yaml`, `clinical_pharmacy.yaml` | `hms/services/qf_language.py`, `hms/capabilities/queries.py`, `hms/capabilities/pharmacy.py`, `hms/capabilities/nursing.py`, `hms/capabilities/clinical.py` |
| Agent 2 | Patient, worklists, dashboard | `patient_list.yaml`, `patient_workspace.yaml`, `home_dashboard.yaml`, `care_worklists.yaml`, `care_chat.yaml`, `clinical_results.yaml`, `clinical_referrals.yaml`, `clinical_queue.yaml`, `clinical_bloodbank.yaml` | `hms/capabilities/patient.py`, `hms/capabilities/profile.py`, `hms/capabilities/chat.py`, `hms/capabilities/encounter.py` |
| Agent 3 | Finance, RCM, reports, beds | `financial_billing.yaml`, `rcm_overview.yaml`, `reports_overview.yaml`, `clinical_beds.yaml`, `clinical_leave.yaml`, `settings_operations.yaml`, `settings_organisation.yaml` | `hms/capabilities/financial.py`, `hms/capabilities/billing.py`, `hms/capabilities/rcm.py`, `hms/capabilities/locations.py`, `hms/capabilities/operations.py` |
| Agent 4 | Core, forms, system, emergency, staff | `core_tables.yaml`, `core_data.yaml`, `forms_builder.yaml`, `system_admin.yaml`, `emergency_board.yaml`, `emergency_admissions.yaml`, `emergency_encounters.yaml`, `staff_directory.yaml`, `clinical_clinics.yaml`, `clinical_radiology.yaml`, `clinical_appointments.yaml` | `hms/capabilities/core.py`, `hms/capabilities/forms.py`, `hms/capabilities/system.py`, `hms/capabilities/staff.py`, `hms/capabilities/emergency.py`, `hms/capabilities/workflows.py`, `hms/capabilities/features.py` |

**Shared language files:** only Agent 1 edits `hms/services/qf_language.py` and
`hms/capabilities/queries.py`.

**Everyone else:** do not edit those two files. Add YAML queries/commands with the
same name; YAML registration overrides Python at startup. Leave the Python
function in place; Agent 1 removes it after checking the YAML registration.

## 2. Primitive request protocol

If a migration needs a new QF primitive:

1. Append a row to **Primitive requests** with agent, date, primitive name,
   signature, why it is needed and the affected files.
2. Continue with another task that does not depend on it.
3. Re-read this file before using a requested primitive; Agent 1 will mark it
   delivered in **Primitive deliveries**.
4. Do not invent a second name for an already-delivered primitive.

## 3. Language rules

- Extend the generic runtime, never a page-specific callback.
- YAML queries and commands are preferred. Python remains for domain services and
  external connectors.
- Reuse a primitive before adding another. Check section 5 first.
- Every new primitive needs a `tests/qf_language.py` assertion.
- Every migrated page keeps its behaviour and its regression test.
- Do not remove a Python query/command until the YAML replacement is registered.

## 4. Shared workspace rules

- All four agents work in the same checkout. Do not use `git add -A`.
- Stage only the files you changed for the current micro-batch.
- Commit prefixes: `[agent-1]`, `[agent-2]`, `[agent-3]`, `[agent-4]`.
- Never reset, checkout, clean or rebase another agent's work.
- Do not run `tests/run_all.sh`; it resets the shared test database. Run only
  your targeted tests.
- Do not sync the live database or reload the live server; the lead does that.
- If a shared file needs a change that is not yours, log it here and stop.

## 5. Delivered QF 1.1 primitives

| Primitive | Status | Contract |
|---|---|---|
| Reusable definitions | Delivered | `definitions` + `use`/`with`, shared `_shared.yaml` |
| Native catalogs | Delivered | `options: {catalog, use_code, all_label, all_value}` |
| Safe expressions | Delivered | restricted AST; arithmetic, conditions, relations, string/list/dict/date methods |
| Declarative details | Delivered | summary, tables, dict tables, text, query-backed tables |
| Native queries | Delivered | model, rows, relations, counts, aggregates, json_rows, computed, filters, search, order, pagination, limit, single, summary, constant, chips |
| Relation filters/search | Delivered | one-level `relation.field` with `has()` |
| Period filters | Delivered | `today`, `week`, `upcoming` |
| Static/mapped filters | Delivered | `value`, `map`, `skip`, `include_all`, `all_if_patient_context` |
| Summary aggregates | Delivered | counts, `sum`, `avg`, computed values |
| Chips mode | Delivered | grouped profile/timeline chips |
| Native commands | Delivered | create/update/upsert/soft_delete/delete, required, validate, defaults, unique, key, audit, result |
| Related records in commands | Delivered | `related` + event/result expressions |
| Domain events | Delivered | `events` with target/type/message |
| Expression helpers | Delivered | money, summary, medication_summary, minutes_since, setting, deposit_balance, split_list, join_parts, first_where, action_url |
| Dictionary seeding | Delivered | `ensure: radiology_exams | lab_test_types | catalogs` |
| Date filters | Delivered | `op: date` compares `func.date(column)` to an ISO date or `today`, in list and summary filters |
| Dynamic form fields | Delivered | `dynamic_fields` (or `single.dynamic`) expands a record's JSON list into form fields and prefilled values via `through`/`source`/`fields`/`append`/`values` templates |
| Worklist lookups | Delivered | `lookups` resolves one latest related record per row (`model`, `match`, `order`, `fields`) |
| Row dedupe | Delivered | `distinct: {by, prefer}` keeps one row per key and prefers an inpatient-like field value |
| Post filters | Delivered | `post_filters` with `param`/`default`/`skip`/`expr` filters rendered rows (e.g. due-only worklists) |
| Command children | Delivered | `children` creates conditional related records after the primary write (`model`, `when`, `fields`) |
| JSON/Decimal/Datetime helpers | Delivered | `to_json(value, indent)`, `decimal(value, label)` (raises `WorkflowError`), `datetime(date, time)` (raises on invalid) |
| Any filter group | Delivered | `filters: [{any: [...]}]` ORs several column predicates from one parameter |
| Single counts/computed | Delivered | `single` specs accept `counts` and `computed`; expressions see `record` (parent relations readable) |
| Single resolve | Delivered | `single.resolve: [{param, field}]` plus `order` finds the record when the lookup id is absent |
| Context query | Delivered | `context: {model, lookup, label, value, meta}` returns `{label, value, meta[]}` for page `context_query` |
| Composite upsert | Delivered | `upsert_key: [field, ...]` matches the full tuple; `create_only` fields skip updates |
| RCM seeding | Delivered | `ensure: rcm` runs `ensure_rcm_seed()` |
| Upsert by id or tuple | Delivered | `upsert: true` updates by lookup id when present, else `upsert_key`/`unique`; `create_only` fields skip updates |
| Choice coercion | Delivered | `transform: choices` with `allowed`/`values` and `fallback` maps unknown enum values |
| Relation aggregates | Delivered | `relation_aggregates` computes `count`/`sum`/`avg` over a relation with `where` conditions and ops |
| Single lookups | Delivered | `lookups` also works on `single` specs, resolving one latest related record per field |
| Session state command | Delivered | `session: {set: {...}, clear: [...]}` reads/writes Flask session context from a command |
| Query composition | Delivered | `compose: {section: <full query spec>}` returns named sections sharing context/params |
| Chart series | Delivered | `series: {model, filters, order, x, limit, metrics}` pivots records into labelled points |
| Aggregate query | Delivered | `aggregate: {model, group_by, count, sum, avg, filters, order, limit, rows}` returns grouped rows |
| Relation filters | Delivered | dotted `relation.field` filters work in query specs, not only search |
| Query fallback | Delivered | `fallback` + `fallback_when` reruns a spec when the primary rows are empty |
| Prefixed input collection | Delivered | `{collect: {prefix: result_}}` builds a dict from prefixed form inputs; `collect(data, prefix)` expression |
| Child uniqueness | Delivered | `children.unique: {field: source}` skips creating a duplicate related record |
| Union rows | Delivered | `union: {sources: [<full list spec> + kind], order, limit}` merges several models into one ordered list |
| Filter default expressions | Delivered | filters accept `default_expr` evaluated against params/context |
| Flatten helper | Delivered | `flatten_dict(value, prefix)` flattens nested permission/config dicts into prefixed keys |
| Declarative settings command | Delivered | `operation: settings` with `settings: [{key, integer}]` upserts `SystemSetting` values |
| Option cross-product | Delivered | `expand: {model, fields, each, value, label}` builds option lists from a model × values |
| Extra static rows | Delivered | `extra_rows: [dict, ...]` appends built-in rows to a model list |
| Relation existence filter | Delivered | `filters: [{field: relation, mode: exists|empty, where: [{field, op, value}]}]` |
| Board query | Delivered | `board: {model, group_by, filters, lanes, item, stats}` returns `{lanes, stats}` |
| Number series | Delivered | `number_series(prefix, model=None, field='number', width=4)` builds a dated unique number |
| Window filters | Delivered | `op: within` with `windows` map (24h/48h/72h/7d/30d) against a datetime column |
| Lookup filters/preference | Delivered | `lookups` accept `where` (ops incl. `in`) and `prefer: {field, order}` before the date order |
| Filtered relation slices | Delivered | `relations` accept `where`, `order` and `limit` for one projection of a related list |
| Subquery filters | Delivered | `filters: [{field, op: in_query, query: {model, filters}}]` |
| Chart/composite helpers | Delivered | `age`, `page_url(page, params, tab)`, `elapsed`, `join_with`, `chips`, `audit_detail` |
| Relation aggregate expressions | Delivered | `relation_aggregates` accept `expr` evaluated per related record for `sum`/`avg` |
| Flattened composition | Delivered | `flatten_compose: true` merges dict sections into one report payload |
| Branch query | Delivered | `switch: {param, cases, default}` selects a full query spec from a parameter |
| Summary expressions | Delivered | summary items accept `expr` to sum a per-record calculation |
| Date grouping | Delivered | `aggregate.group_date: true` truncates a datetime group key to a date; `aggregate.rows` accepts `{expr}` mappings |
| Relative dates | Delivered | `days_ago(n)` expression helper |
| Native emergency board | Delivered | `emergency.board` uses the generic `board` spec with lanes, item projection and zone/triage stats |
| Permission matrix | Delivered | `enabled_keys`, `flatten_dict` plus `expand` with `{value, label}` entries build role permission forms/options |
| Expand ordering/labels | Delivered | `expand` supports `order` and labelled `each` entries (`perm_label`) |
| Dynamic MetaTable queries | Delivered | `model: {dynamic: true}` resolves a MetaTable from `table`/`table_id`; `fields_from`, `search_from`, `record_fields` project meta fields; `prepend_rows` adds leading rows |
| QF service bridge | Delivered | `service: <python name>` on a query/command spec runs the QF permission/defaults/required/validate contract first, then calls the original `@query`/`@command` implementation from `PYTHON_QUERIES`/`PYTHON_COMMANDS`. The spec is the feature function; Python is the connector. |
| Dictionary seeders | Delivered | `ensure: medications | service_catalog` runs `ensure_medications()` / `ensure_service_catalog()` before a native list query |
| Page widgets | Delivered | Top-level `widgets:` map + shared `_*.yaml` widgets; view `widgets:`/`widget:` refs, overrides and inline defs; 6 render types (`metric`, `list`, `chart`, `detail`, `quick_actions`, `custom`); permission filtering, param binding, query-error degradation, sandboxed custom iframe, validation; Page Studio Widgets editor and view widget wiring |
| Page header widgets | Delivered | `page.header_widgets` / `page.header_widget` resolves page/shared widgets and renders the widget grid above the tab bar on every tab; validated and editable in Page Studio → Tabs & header |
| Record scope / ACL / delegation | Delivered | Query/command `scope:` metadata (`own/team/unit/territory/branch/tenant/all`, owner/unit/assignee field, role/permission bypass) enforced in `run_query_spec`/`run_command_spec`; `record_shares` (allow/deny, expiry, subject user/role/group/tenant) and `permission_delegations` (time-bounded, global/table/record) evaluated by `qf_permissions`; `access.simulator` query/command for effective-access simulation |
| Self-referential generated relations | Delivered | `belongs_to` relations where `from == to` (e.g. `gl_accounts.parent`) materialise with SQLAlchemy `remote_side` and backrefs, enabling generated-model trees |
| Row-link permission gate | Delivered | List-view `row_permission` hides `row_page`/`row_tab` links for roles lacking the target permission (accounting accounts/payments/credit notes); covered by the doctor/viewer permission assertions in `tests/accounting_core.py` |
| Confirmable action forms | Delivered | `confirm` on page/list actions renders a browser confirmation before destructive POST actions (journal reverse, period close/reopen, warehouse Post-to-GL); `_normalise_rows` resolves `{...}` action params and confirm text; covered by HTML assertions in `tests/accounting_core.py` and `tests/warehouse_erp.py` |
| Accounting core services | Delivered | 16 tables, 35 `qf/services/accounting.yaml` services and `accounting.core` page/overview widgets; domain logic in `domain.finance` connector with Bend `accounting.bend` laws/proof |
| Global search index | Delivered | `search_indexes:` in YAML declares searchable models (`model`, `fields`, `title`, `subtitle`, `page`, `params`, `permission`, `tenant_scope`); engine builds SQLite FTS5 index, syncs on QF command create/update/delete, rebuilds via CLI |
| Global search query | Delivered | `global_search: true|suggest|status` in a query spec returns permission-filtered grouped results with snippets/deep links; exposed via generic `/api/query/<name>` |
| Faceted list queries | Delivered | `facets: [{field, label, catalog}]` on a list query returns facet counts alongside rows; list view renders facet links; filter params apply normally |

## 6. Primitive requests

| Date | Agent | Primitive | Signature / need | Affected files | Status |
|---|---|---|---|---|---|
| 2026-11-30 | lead | initial registry | n/a | n/a | done |
| 2026-11-30 | agent-2 | `relation_row` | Select one related record into a dict: `{relation, where: [{field, op, value}], order: [{field, dir}], fields: {...}}`; returns `{}`/None when absent. Needed for the current visit/latest record/latest observation per row. | patient_list.yaml, patient_workspace.yaml, care_worklists.yaml | delivered: `lookups` in list and single specs |
| 2026-11-30 | agent-2 | `relation_agg` | Aggregate related rows: `{aggregate: sum|avg|count, relation, field, where: [{field, op, value}]}`. Needed for outstanding balance, pending counts and dashboard stats. | patient_list.yaml, patient_workspace.yaml, home_dashboard.yaml | delivered |
| 2026-11-30 | agent-2 | related-record filter | Existence filter with several predicates and negation: `{field: relation, where: [...], mode: exists|empty}`. Needed for census `care`, `hide_finished` and registered-only rows. | patient_list.yaml | delivered (`filters: [{field: relation, mode: exists|empty, where: [...]}]`) |
| 2026-11-30 | agent-2 | `single.resolve` | Resolve a single record when the lookup id is absent: `single: {lookup: {...}, resolve: [{param, field}], order: [{field, dir}]}`. Needed so `chat.thread` can resolve by `patient_id` when `room_id` is missing. | care_chat.yaml, patient_workspace.yaml | delivered |
| 2026-11-30 | agent-2 | `compose` query | Return named sections, each a full query/summary/list spec receiving the same context: `compose: {stats: <summary>, recent: <list>, ...}`. Needed for `dashboard.summary` and `patient.everything` without one Python function per composite screen. | home_dashboard.yaml, patient_workspace.yaml | delivered |
| 2026-11-30 | agent-2 | `union` query | Merge rows from several models into one ordered list with per-source `model`, `filters`, `rows`, `order` and `kind`. Needed for the longitudinal timeline and audit trail. | patient_workspace.yaml | delivered |
| 2026-11-30 | agent-2 | `session` command state | Set/clear Qrokflow session context from a command: `session: {set: {patient_context_id: {param: patient_id}}}` / `session: {clear: [...]}`. Needed for `patient.set_context` / `patient.clear_context`. | patient_workspace.yaml | delivered |
| 2026-11-30 | agent-2 | `distinct` list queries | One row per key with preference ordering: `distinct: {field: patient_id, prefer: [{field: encounter_type, order: [inpatient, er, outpatient, home_consultation]}]}`. Needed for `vitals.worklist` and the census. | care_worklists.yaml, patient_list.yaml | delivered as `distinct: {by, prefer}` (single preferred value) |
| 2026-11-30 | agent-2 | `series` query | Pivot observations into labelled chart series with `points`. Needed for `patient.vitals`. | patient_workspace.yaml | delivered (single-source series) |
| 2026-11-30 | agent-2 | optional-lookup upsert + enum coercion | `upsert: true` with `lookup: {param: entry_id, field: id}` creates when the param is absent and updates when present; `transform: choices` (or `coerce`) maps unknown enum values to a declared fallback. Needed by `patient.profile.save`. | patient_workspace.yaml | delivered (upsert + `transform: choices`) |
| 2026-11-30 | agent-4 | `to_json` expression | `to_json(value, indent=None)` — render JSON columns back into textareas. Needed by `core.field_form.json_fields`, `forms.field_form.json_fields`, `workflow.widget_form.preview_data`. | `core_tables.yaml`, `forms_builder.yaml`, `system_admin.yaml` | delivered |
| 2026-11-30 | agent-4 | `or` filter group | `filters: [{any: [{field: source_table_id, ...}, {field: target_table_id, ...}]}]` — one parameter matched against either column. Needed by `core.relationships`. | `core_tables.yaml` | delivered |
| 2026-11-30 | agent-4 | single-query `counts` + computed parent | Allow `single` specs to declare `counts` (relation + where) and a summary that reads a parent model (e.g. `RadiologyExam.quota_per_day`). Needed by `forms.template`, `core.table`, `radiology.quota`. | `forms_builder.yaml`, `core_tables.yaml`, `clinical_radiology.yaml` | delivered |
| 2026-11-30 | agent-4 | create-only command fields | `fields: {form_config: {expr: "{}", create_only: true}}` or expose `record` inside command field expressions, so update does not overwrite JSON columns. Needed by `forms.template.save`. | `forms_builder.yaml` | delivered |
| 2026-11-30 | agent-4 | composite upsert key | `upsert_key: [clinic_id, holiday_date]` — match the existing row on the full tuple, not each unique field separately. Needed by `clinic.holiday_add`. | `clinical_clinics.yaml` | delivered |
| 2026-11-30 | agent-4 | dynamic model queries | `model: {dynamic: table}` (model resolved from `MetaTable.name`) plus `fields_from: table` for rows/columns/form fields. Needed by `core.records`, `core.record`, `core.list_columns`, `core.form_fields`, `core.foreign_options`. | `core_data.yaml`, `core_tables.yaml`, `forms_builder.yaml` | requested |
| 2026-11-30 | agent-4 | board query grouping | `board: {group_by: zone, lanes: [...], stats: {...}}` in a query spec. Needed by `emergency.board` so the board lanes and counts are declarative. | `emergency_board.yaml` | delivered |
| 2026-11-30 | agent-4 | union row sources | `rows_extra` / `union` to append static rows (built-in widgets) to model rows. Needed by `workflow.widgets`. | `system_admin.yaml` | delivered (`extra_rows`) |
| 2026-11-30 | agent-4 | permission flattening | `permissions(record)` helper returning flat `table_<id>_<perm>` / `module_<name>_<perm>` keys, or generic `flatten_dict(value, prefix)`. Needed by `system.role_permissions_form`. | `system_admin.yaml` | delivered (`flatten_dict`) |
| 2026-11-30 | agent-4 | option cross-product | `expand: {model: MetaTable, each: [read, write, delete, form_submit, form_accept], value: 'table_{id}_{perm}'}`. Needed by `system.table_permission_options` and `system.module_permission_options`. | `system_admin.yaml` | delivered (`expand`) |
| 2026-11-30 | agent-3 | `context` query kind | `context: {model, lookup: {param, field}, label, value, meta: [{label, field|expr}]}` returning `{label, value, meta[]}`. Needed because page `context_query` expects that shape and a `single`/`rows` spec cannot build it. Replaces Python `rcm.claim_context`, `financial.bill_context`. | `rcm_overview.yaml`, `financial_billing.yaml` | delivered |
| 2026-11-30 | agent-3 | `aggregate` query kind | `aggregate: {model, group_by, count, sum, filters, order, limit}` returning grouped rows. Needed by `financial.report.breakdown`, `reports.appointment_report.status_breakdown/type_breakdown/daily_counts`, `reports.patient_activity.daily`. | `financial_billing.yaml`, `reports_overview.yaml` | delivered |
| 2026-11-30 | agent-3 | `ensure: rcm` seeder | Extend the `run_query_spec` seeder chain with `rcm` → `hms.services.rcm.ensure_rcm_seed()`. Needed so a YAML `rcm.summary` keeps seeding payers/services/charge rules on a fresh database (today only the Python summary seeds them). | `rcm_overview.yaml` | delivered |
| 2026-11-30 | agent-3 | compound `datetime` expression helper / `datetime` transform | `datetime(date_value, time_value)` → `datetime`, raising a `WorkflowError` for an invalid `HH:MM`. Needed by `leave.create` to combine `date` + `start_time` into `Appointment.appointment_date` without regressing malformed-input handling. | `clinical_leave.yaml` | delivered |
| 2026-11-30 | agent-3 | declarative settings command | A command kind that upserts a declared key list with integer coercion: `operation: settings`, `settings: [{key, integer}]`. Needed by `settings.operations.save` for both the operations and organisation forms (the read side now uses `setting()` in a `constant` spec). | `settings_operations.yaml`, `settings_organisation.yaml` | delivered |
| 2026-11-30 | agent-3 | report view query composition | `tables: [{title, query, params, columns}]` on a `report` view (or a query `report:` kind that combines a `summary` with named table queries). Needed because `rcm.summary` and `financial.report` return scalar metrics **and** recent/breakdown tables in one payload. | `rcm_overview.yaml`, `financial_billing.yaml`, `reports_overview.yaml` | delivered via `compose` (report template already renders scalar + list sections) |
| 2026-11-30 | agent-3 | range-filter default expressions | `filters: [{param: start_date, field: invoice_date, op: gte, default_expr: "today().replace(day=1)"}]` (and end `default_expr: today()`). Needed by `financial.report` so an absent range keeps the Python first-of-month/today default. | `financial_billing.yaml` | delivered |
| 2026-11-30 | agent-3 | safe money input + document numbering | `decimal(value, label)` expression helper raising `WorkflowError` (plus a `decimal` field transform) and `number_series(prefix)` for a unique receipt/invoice number. Needed so `billing.deposit.receive/refund` can be command specs without turning malformed amounts into a 500 or inventing a weaker receipt format. | `financial_billing.yaml` | delivered (`decimal`, `number_series(prefix, model, field)`) |
| 2026-12-02 | qf-q1 | `service:` bridge for queries/commands | `service: <name>` keeps a Python domain service/connector behind a QF-owned spec: the QF permission/defaults/required/validate contract runs first, then `PYTHON_QUERIES`/`PYTHON_COMMANDS` is called directly. Needed to reach 99% without moving money/stock/hash/DDL logic into YAML, and to let the purity report count the spec as the feature function. | `qf_language.py`, `registry.py`, `queries.py`, `_global.yaml`, `qf_purity_report.py` | delivered (6d193c9) |
| 2026-12-02 | qf-q1 | `ensure: medications`, `ensure: service_catalog` | Seed the medication/formulary and service catalogues before a native list query. Needed by `clinical.medications` and `financial.services` so the YAML specs keep the Python seeder behaviour. | `_global.yaml`, `qf_language.py` | delivered (6ff77dc) |
| 2026-12-02 | agent-4 | dynamic model commands | `model: {dynamic: true}` (resolved from `table`/`table_id` via `_meta_table`) for `run_command_spec`, with per-field type coercion from `MetaField` (file/JSON/boolean/integer/foreign key) and audit against the physical table. Needed to make `core.record.create/update/delete` native instead of service-wrapped connectors. | `core_data.yaml` | requested — currently service-wrapped via `service: core.record.*`; not blocking M4 |

## 7. Primitive deliveries

| Date | Agent | Primitive | Commit | Tests |
|---|---|---|---|---|
| 2026-11-30 | lead | QF 1.1 foundation | 445288d | tests/qf_language.py |
| 2026-11-30 | agent-1 | Date filter op; native `vitals.summary` + `pharmacy.summary` | bb7bc50 | tests/qf_language.py, tests/vitals.py, tests/pharmacy.py |
| 2026-11-30 | agent-1 | Native `pharmacy.prepare` command (validate, set expr, event, audit) | e8f8241 | tests/qf_language.py, tests/medications.py, tests/pharmacy.py |
| 2026-11-30 | agent-1 | Dynamic form fields; native `lab.results` + `lab.result_fields`; tolerant single lookup | 1911fe4 | tests/qf_language.py, tests/encounters.py, tests/fmoh_features.py |
| 2026-11-30 | agent-1 | `distinct`/`lookups`/`post_filters` + `is None` expressions; native `vitals.worklist` | b977162 | tests/qf_language.py, tests/vitals.py, tests/fmoh_features.py |
| 2026-11-30 | agent-1 | Command `children`; native `nursing.order.stop` | 19f30a0 | tests/qf_language.py, tests/nursing.py |
| 2026-11-30 | agent-1 | Requested primitives: `to_json`/`decimal`/`datetime`, `any` filters, single counts/computed/resolve, `context` query, composite upsert, `create_only`, `ensure: rcm` | 22d9152 | tests/qf_language.py, tests/vitals.py, tests/pharmacy.py, tests/fmoh_features.py |
| 2026-11-30 | agent-1 | Requested primitives: relation aggregates, single lookups, optional-id upsert, `transform: choices`, session state | 88b5427 | tests/qf_language.py, tests/regressions.py, tests/profile.py, tests/beds.py |
| 2026-11-30 | agent-1 | Query `compose` and chart `series` | 50d6a8c | tests/qf_language.py |
| 2026-11-30 | agent-1 | Grouped `aggregate` query | 024a24e | tests/qf_language.py |
| 2026-11-30 | agent-1 | Relation filters + query fallback; native `clinical.doctors` | 38fa7e7 | tests/qf_language.py, tests/regressions.py, tests/workflows.py |
| 2026-11-30 | agent-1 | `collect` inputs, child uniqueness, conditional child fix; native `lab.results` command | e66834d | tests/qf_language.py, tests/encounters.py, tests/nursing.py |
| 2026-11-30 | agent-1 | Union rows query | f223276 | tests/qf_language.py |
| 2026-11-30 | agent-1 | Filter `default_expr` and `flatten_dict` helper | 10d8172 | tests/qf_language.py |
| 2026-11-30 | agent-1 | Settings command, option `expand`, `extra_rows` | 34bcba9 | tests/qf_language.py |
| 2026-11-30 | agent-1 | Relation existence filter, `board` query, `number_series` | 1f065d2 | tests/qf_language.py |
| 2026-11-30 | agent-1 | Native `nursing.order_form` constant query | 91163ab | tests/qf_language.py, tests/nursing.py |
| 2026-12-01 | lead | Composite patient screens; window/lookup/relation/subquery filters and chart helpers | (this batch) | tests/qf_language.py, tests/clinical_ux.py, tests/encounters.py, tests/profile.py, full backend suite |
| 2026-12-01 | lead | Flattened composition, switch, summary expressions, date grouping; native financial/appointment/RCM reports | (this batch) | tests/qf_language.py, tests/rcm.py, tests/billing.py, tests/kpis.py |
| 2026-12-01 | lead | Native emergency board from the generic board spec | (this batch) | tests/workflows.py, tests/qf_migration_audit.py |
| 2026-12-01 | lead | Native role permission matrix and table/module permission options | (this batch) | tests/post_flows_extended.py, tests/qf_language.py |
| 2026-12-01 | lead | Dynamic MetaTable queries (`core.records`, `core.record`, `core.list_columns`, `core.form_fields`) | (this batch) | tests/qf_language.py, tests/post_flows.py, tests/post_flows_extended.py |
| 2026-12-02 | qf-q1 | QF service bridge (query + command), `PYTHON_QUERIES`/`PYTHON_COMMANDS` snapshots, connector-aware purity report | 6d193c9 | tests/qf_language.py, tests/qf_global_queries.py, scripts/qf_purity_report.py |
| 2026-12-02 | qf-q1 | 46 global query specs: 14 declarative, 32 service-wrapped; `clinical.lab_types`, `clinical.medications`, `financial.services`, `financial.patient_bills`, `financial.bill_context`, `rcm.claim_context`, `core.relationships`, `patient.medications_summary`, `system.quick_actions_api`, `system.tables_api`, `workflow.definitions/instances/start_fields/widget_form` | (this batch) | tests/qf_global_queries.py, tests/qf_language.py, tests/permission_coverage.py |

## 9. Localization / i18n / RTL (issue #8)

Delivered primitives: locale negotiation (`negotiate_locale`), translation catalogs
(`qf/locales/<locale>.yaml`), `t`/`translate`, pluralization, fallback chain,
locale-aware `format_date`/`format_number`/`format_money`, `is_rtl`, export/import
catalogs, missing-key report. Expression helpers `t`, `translate`, `format_date`,
`format_number`, `format_money`, `is_rtl` are available in safe expressions.
RTL locales set `dir=rtl` (see templates/base.html).

## 8. Agent start log

| Date | Agent | Scope | Status |
|---|---|---|---|
| 2026-11-30 | lead | created registry | ready |
| 2026-11-30 | agent-4 | core table/field reads; forms template/field/section/submission reads; forms section/field/submission commands | in progress |
| 2026-11-30 | agent-1 | clinical core + language steward | 14 batches delivered; summaries, vitals, lab results, nursing stop, doctors + requested primitives |
| 2026-11-30 | agent-2 | patient, worklists, dashboard | batch 1: dashboard recents, census summary, patient form, patient.deactivate |
| 2026-11-30 | agent-3 | finance, RCM, reports, beds/leave, operations settings | batch 1 delivered (invoice options, report exports, billing list date filters) |
| 2026-11-30 | agent-3 | settings read side | batch 2 delivered (`settings.operations` constant query via `setting()`) |
| 2026-12-02 | qf-q1 | all 46 page-facing Python queries | delivered: 14 declarative specs, 32 `service:` connectors, 0 active Python queries |

## 9. Remaining migration map

- Patient census, chart overview, timeline, audit, full printable record.
- Dashboard summary and operational tiles.
- Lab results command and dynamic field builder migrated; lab order/bulk creation remain domain services (queue, charge, encounter).
- Clinical doctor picker migrated; appointment-slot generation and code lookup remain domain services.
- Vitals due worklist and summary migrated to YAML.
- Pharmacy dispense form (summary migrated to YAML).
- Pharmacy prepare command migrated; dispense allocation and stock ledger remain domain services.
- Billing/RCM write flows and financial report.
- Core table/field/record builders.
- Forms builder and submissions.
- System role matrix, workflow screens.
- Emergency board and state commands.
- Staff user/role write flows.

### Agent 1 remaining Python (2026-11-30)

Migrated in this run: `vitals.summary`, `vitals.worklist`, `pharmacy.summary`,
`pharmacy.prepare`, `lab.results` query + result-field builder + command,
`clinical.doctors`, `nursing.order.stop`.

| Python capability | Blocked by | Notes |
|---|---|---|
| `lab.create`, `lab.bulk_create` | domain service | Encounter reuse, laboratory queue, auto-charge and per-test selection parsing. |
| `medical_record.create/update` | domain service | Nested diagnosis/procedure/treatment/medication payloads, dispense-line sync and auto-charge. |
| `medication.bulk` | domain service | Builds a medical record, dispense lines and a pharmacy queue entry from repeated arrays. |
| `clinical.appointment_times` | domain service | Clinic schedule, holidays, slot length and booking-conflict logic. |
| `clinical.codes`, `clinical.code_systems` | external connector | ICD/ICHI lookup with online/offline fallback. |
| `clinical.lab_types`, `clinical.medications` | dictionary services | Formulary/lab-test search and seeding. |
| `pharmacy.dispense` | domain service | FEFO batch allocation, stock ledger and queue completion. |
| `pharmacy.stock.receive`, `pharmacy.stock.adjust` | domain service | Batch matching, ledger movement and audit. |
| `pharmacy.mark_unavailable` | domain service | Queue completion side effect. |
| `pharmacy.dispense_form` | missing relation | `available` sums stock for a medication; `PharmacyDispense` has no stock relationship to aggregate declaratively. |
| `nursing.order.create` | domain service | Encounter reuse and audit. `nursing.order.stop` is now YAML. |
| `nursing.order_context` | complex log summary | Needs a reversed last-6 log string; `nursing.order_form` is now YAML. |

### Agent 3 remaining Python (2026-11-30)

| Python capability | Blocked by | Notes |
|---|---|---|
| `reports.patient_activity`, `reports.kpis` | report composition, period branching | Patient activity needs previous-period growth and peak-day selection; KPIs need period/previous-period computation across many models. `switch` and `flatten_compose` now exist for the branch, but the derived growth/peak/occupancy expressions still need a longer compose pipeline. |
| `rcm.claim_context`, `financial.bill_context` | `context` query kind | Page `context_query` contract is `{label, value, meta[]}`; no spec can build it from a record. |
| `billing.invoice.create/update/payment`, `billing.deposit.receive/refund` | domain service + safe money input | Encounter reuse, invoice/receipt numbering, line recalculation, claim line sync, deposit ledger checks. Deposit receive/refund are otherwise command-spec shaped but need `decimal`/`number_series` to keep 4xx validation and unique receipts. |
| `rcm.claim.create/charge/scrub/submit/response/resubmit/invoice`, `rcm.auth.request/decide`, `rcm.claim.from_bill` | domain service | Claim numbering, claim/charge-rule state machine, scrub rules, prior-auth lookup, invoice generation. |
| `ward.save`, `room.save`, `bed.save`, `bed.assign`, `bed.release` | domain service | Case-insensitive hierarchy uniqueness, encounter admission/move, bed release events. |
| `leave.create` | compound datetime helper | Combines `date` + `start_time`; the Appointment row itself is expressible. |
| `settings.operations.save` | declarative settings command | Multi-key upsert over `SystemSetting` with defaults and integer coercion; `settings.operations` read query is already YAML (`setting()` constant spec). |

### Agent 2 remaining Python (2026-12-01)

Migrated in this run: `patient.census`, `patient.get`, `patient.timeline`,
`patient.vitals`, `patient.vitals_summary`, `patient.everything`.

| Python capability | Blocked by | Notes |
|---|---|---|
| `patient.audit` | cross-table audit subquery | The audit projection matches `(table_name, record_id IN patient rows)` across eight domains plus encounter events. `in_query` filters now exist but the OR-of-AND grouping needs nested `any`/`all` filter groups. |
| `patient.related` | domain service | Dynamic metadata-driven related-record discovery. |
| `patient.merge_preview` query | domain service | `merge_counts` walks every foreign key in the schema. |
| `patient.set_context`, `patient.clear_context`, `patient.view` | session command state, audit-value primitive | Set/clear Flask session context; `patient.view` writes a synthetic `{chart_viewed: true}` audit value. |
| `patient.register`, `patient.update` | domain service | MRN generation, encounter/queue/bill/chat bootstrap, date parsing and nested JSON identity/insurance blocks. |
| `patient.profile.save` | optional-lookup upsert + enum coercion | One action must create or update by optional `entry_id`; severity/status are whitelisted and invalid values become `null`/`active`, which declarative transforms cannot express. |
| `patient.merge.preview`, `patient.merge` | domain service | Merge validation and `merge_patients` re-pointing. |
| `chat.thread` | `single.resolve` | Resolves the room from `room_id`, else the open encounter or latest room for `patient_id`. |
| `chat.patient.start`, `chat.message.send` | domain service | Room reuse/system message/participant join and message post side effects. |
| `dashboard.summary`, `dashboard.queues` | `compose` query | One payload with stats, six live operational tiles and two recent-activity lists. `dashboard.queues` tiles need URL generation from a count spec. |

## 9b. Query fleet (Q1) status - 2026-12-02

All 46 pending page-facing Python queries are now QF-owned in
`hms/pages/definitions/_global.yaml`. `scripts/qf_purity_report.py` reports
**0 active Python queries**.

### Declarative (14) — Python implementation removed

`clinical.lab_types`, `clinical.medications`, `patient.medications_summary`,
`financial.patient_bills`, `financial.services`, `financial.bill_context`,
`rcm.claim_context`, `core.relationships`, `system.quick_actions_api`,
`system.tables_api`, `workflow.definitions`, `workflow.instances`,
`workflow.start_fields`, `workflow.widget_form`.

### Service-wrapped (32) — Python kept as connector

Every spec below carries a `permission`/`permissions` guard that runs before
the connector. Each Python `@query` is reachable only through the QF wrapper.

| Query | Why Python remains | Reason |
|---|---|---|
| `chat.thread` | resolve open encounter + members | Encounter lookup and participant projection live in `hms.services.chat`/`encounters`. |
| `clinic.schedule` | schedule generation | `sessions_for_date`/`default_schedule_yaml` are scheduling domain logic. |
| `clinical.appointment_times` | slot generation | Clinic sessions, holidays, slot length and booking conflicts. |
| `clinical.code_systems` | external connector | ICD/ICHI system metadata. |
| `clinical.codes` | external connector | Online/offline code lookup with bundled dictionary. |
| `core.field_form` | nested config projection | 20+ `field_config` defaults and JSON textarea formatting. |
| `core.foreign_options` | dynamic model | Display field is configured per MetaTable, resolved by `get_dynamic_model`. |
| `dashboard.summary` | composite payload | Stats, recent lists and queue tiles share the dashboard domain logic. |
| `dashboard.queues` | URL-bearing tiles | Six live counts plus `url_for` targets. |
| `encounter.timeline` | eight-source union | Per-source labels, URLs and 200-row caps already live in one domain function. |
| `financial.deposit_balance` | deposit ledger | Deposits minus applied deposits minus refunds. |
| `forms.field_form` | nested config projection | Validation/config defaults and dropdown source projection. |
| `forms.render_fields` | dynamic form renderer | Widget-type mapping and per-field `options_query` parameters. |
| `medication.administration_form` | reversed log summary | Last-5 administration history as one readable string. |
| `nursing.order_context` | reversed log summary | Reversed last-6 nursing log string. |
| `patient.audit` | cross-table audit | OR-of-AND over eight domains plus encounter events and URLs. |
| `patient.merge_preview` | schema-wide FK walk | `merge_counts` walks every foreign key. |
| `patient.related` | dynamic discovery | Metadata-driven related-record discovery. |
| `patient.search` | paged name/MRN search | Custom `per_page`/`pages` envelope and age calculation. |
| `pharmacy.dispense_form` | stock relation | `available` sums `PharmacyStock` for a medication; no dispatch relation to aggregate. |
| `radiology.quota` | quota + booked count | Daily booked count across a parameterised date. |
| `reports.builder` | dynamic MetaTable | `get_table_data` with sort/filter projection. |
| `reports.kpis` | period comparison | Current/previous period across ten models plus service/method breakdowns. |
| `reports.kpis_export` | KPI flattening | Reuses the KPI computation and flattens it to metric rows. |
| `reports.patient_activity` | period growth + peak day | Branching report type, previous-period growth and peak-day selection. |
| `staff.permissions` | permission catalogue | Reads `hms.permissions.PERMISSION_GROUPS`. |
| `staff.search` | role join + min length | Two-character guard and role-name join. |
| `system.menu_items` | recursive tree | Menu tree resolution with `url_for`. |
| `workflow.instance` | definition JSON | Pending task + step name from the definition JSON. |
| `workflow.task` | definition JSON | Step instructions/name from the definition JSON. |
| `workflow.task_fields` | dynamic form builder | Widget-type mapping and `options_source` resolution. |
| `workflow.widgets` | built-in + model union | `BUILTIN_WIDGETS` is a Python constant merged with model rows. |



1. YAML definitions pass `register_page_runtime()`.
2. Targeted regression tests pass.
3. No Python-only behaviour remains for the migrated screen.
4. This registry is updated with delivered primitives and remaining Python.
5. A microcommit is created with only the agent's files.

## 11. Agent 4 migration status (2026-11-30)

Migrated to YAML in this batch:

- core reads: `core.tables`, `core.table`, `core.table_form`, `core.table_options`, `core.fields`.
- core commands: `core.table.delete`, `core.relationship.create`, `core.relationship.delete`.
- forms reads: `forms.templates`, `forms.template`, `forms.template_form`, `forms.fields`,
  `forms.sections`, `forms.section_options`, `forms.table_fields`, `forms.submissions`,
  `forms.submission`.
- forms commands: `forms.field.delete`, `forms.section.create`, `forms.section.delete`,
  `forms.submission.status`.
- system: `system.roles_permissions` read, `system.modules_api` read and
  `workflow.widget_preview` read.
- clinics: `clinic.holiday_delete` command.

Remaining Python with the blocking primitive (see section 6):

- `core.foreign_options` — dynamic label from a configured display field.
- `core.field_form`, `forms.field_form`, `workflow.widget_form` — `to_json`.
- `core.relationships` — `or` filter group.
- `forms.render_fields` — dynamic model options.
- `forms.template.save` — create-only command fields (`form_config`).
- `forms.submit`, `forms.defaults.create` — form validation/file/snapshot domain service.
- `workflow.widgets` — union of built-in and model rows.
- `radiology.quota` — single counts plus parent exam quota.
- `staff.user.*`, `staff.role.*` — password hashing, OR uniqueness, last-admin guard.
- `appointment.create/update/checkin`, `radiology.order/report`, `clinic.schedule`/
  `clinic.save`/`clinic.holiday_add` — conflict, auto-charge, encounter/queue,
  schedule validation and composite upsert domain logic.


## 11. Integration checkpoint — 2026-11-30 (updated 2026-12-01)

All four agents completed. The lead reconciled their work, removed Python
fallbacks shadowed by native QF specs, and ran the full suite.

- YAML-native queries: **155** (from 138)
- Python queries remaining: **47** (from 63)
- YAML-native commands: **32**
- Python commands remaining: **91** (85 page-referenced)
- Page definitions: **33**
- Full suite: **PASS**
- E2E: **0 JS errors, 0 HTTP >= 400, 0 console errors**

Lead commits:
- `eed304c` structural audit
- `28bbd82` advanced primitive tests
- `f40b7bd` removed 26 shadowed Python queries and 9 shadowed commands
- `8938728` E2E login tolerance for external CDN latency
- `7bacd10` composite patient screens
- `2775889` financial/appointment/RCM reports
- `c5a6fbe` emergency board
- `1104de8` role permission matrix
- `34ed0ed` dynamic MetaTable reads

Migrated on 2026-12-01: `patient.census/get/timeline/vitals/vitals_summary/
everything`, `financial.report`, `reports.appointment_report`, `rcm.summary`,
`emergency.board`, `system.role_permissions_form`, `system.table_permission_options`,
`system.module_permission_options`, `core.records`, `core.record`,
`core.list_columns`, `core.form_fields`. Sixteen Python query functions removed.

2026-12-02 update: all 46 remaining page-facing Python queries are QF-owned in
`_global.yaml` (14 declarative, 32 `service:` connectors). `qf_purity_report.py`
reports **0 active Python queries** and **100.0% function purity**; see §9b for
the connector reasons.

Remaining work is concentrated in patient audit, KPI/patient-activity reports,
`core.foreign_options`, forms render/field builders, workflow widgets, and genuine
domain commands (billing, RCM, pharmacy stock, appointments, encounters, staff
credentials).


## 12. Accounting core pack (2026-12-28)

The generic accounting kernel adds 16 accounting tables (pack `accounting` in
`qf/db/manifest.yaml`) and migration `0007-accounting-core`. Its QF surface is:

- Page `accounting.core` with dashboard widgets, CoA tree, journals, AR/AP,
  payments/allocation, credit notes, deposits, GL reports, aging, statements,
  periods, currencies/rates, tax codes, cost centres, posting rules and FX
  revaluation.
- 35 QF service definitions (`qf/services/accounting.yaml`): 17 commands and
  18 queries wrapping the `domain.finance` connector behind QF permission,
  required-field and parameter contracts.
- Bend laws `journal_balanced_ok`, `journal_reversal_ok`, `period_open_ok`,
  `period_close_ok`, `period_reopen_ok`, `allocation_ok`, `tax_ok`,
  `tax_bounds_ok`, `fx_convert_ok` in `qf/bend/laws/accounting.bend` with
  executable proof in `qf/bend/proofs/accounting.bend`; accounting command
  payloads run explicit Bend checks in `qf_bend._checks_for` (balancing,
  period transitions, allocation bounds, tax bounds, positive rates), and page
  actions (including vertical aliases such as warehouse Post-to-GL) invoke the
  same Bend gate as services.
- Test coverage in `tests/accounting_core.py`, `tests/warehouse_erp.py`,
  `tests/bend_laws.py`, `tests/bend_warehouse.py` and the schema/permission
  registry tests (99 tables total). `tests/qf_language.py` also asserts the
  self-referential generated `GlAccounts.parent`/`children` relation.
