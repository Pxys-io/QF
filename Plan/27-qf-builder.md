# QF visual builder

The QF Builder is a **standalone Flask application** (`app_builder.py` +
`qf_builder_app/`). It authenticates administrators against the shared user
table, keeps its own `/builder` session cookie, and exposes only builder routes
— no patient, clinical or financial pages. HMS no longer registers the builder
blueprint.

In production nginx proxies `/builder` to the builder process on
`127.0.0.1:5001` (`deploy/nginx-builder-location.conf`), managed by
`deploy/qf-builder.service`. The main application's Administration →
**QF pages** tab lists every published QF page and links to the builder.

The builder edits a self-contained project under `projects/<slug>/` and uses
the same QF validators and schema/migration engines as the runtime. Every
element retains a full-YAML mode so the builder can express the complete
Qrokflow language, not a subset.

An existing QF application can be imported with
`scripts/import_qf_app.py` or **Projects → Import the current QF application**.
The importer copies `app.yaml`, `navigation.yaml`, `qf/db/` and every page,
and records connector query/command names in `qf/runtime.yaml`. Page validation
accepts cross-page queries/commands and these runtime capabilities.

Builder reads use libyaml (`CSafeLoader`) and are cached by file mtime/size. A
34-page imported app opens its Page Studio in tens of milliseconds after the
first read; without the cache a single field editor re-parsed every page and
re-resolved the whole document. Cold project overview dropped from ~10s to
~1.6s; cached editor requests are ~50-160ms.

```bash
# local standalone builder
BUILDER_PORT=5001 DATABASE_URL=sqlite:///instance/hms.db \
  .venv/bin/python app_builder.py
# open http://127.0.0.1:5001/builder
```

## Project layout

```text
projects/<slug>/
  app.yaml                 identity + login branding
  navigation.yaml          QF navigation groups/items
  run.sh                   project launcher
  qf/db/manifest.yaml
  qf/db/tables/{core,app}.yaml
  qf/db/relations/app.yaml
  qf/db/migrations/0001-baseline.yaml
  qf/db/permissions/{crud,rules}.yaml
  pages/*.yaml
  pages/_*.yaml            shared fragments: definitions, queries, commands
  app.db                   isolated project database
```

## Builder panels

| Panel | Capabilities |
|---|---|
| Projects | create, open, export ZIP, import ZIP, delete |
| Identity & nav | name/short name/tagline/icon/login copy/patient-context flag; full `app.yaml`; visual navigation groups/items with page/tab/url/permission/all_permissions/params; raw navigation YAML |
| Schema | tables by pack, manifest editor, table description, column designer (type/PK/auto/nullable/unique/index/default/server default), indexes, foreign keys, unique constraints |
| Relations | named belongs_to / has_many / many_to_many, secondary tables, full YAML override |
| Permissions | table × operation × role CRUD matrix, row-rule equations, field-rule editor (`table.column` read/write), baseline generator |
| Pages | page list + Page Studio |
| Services | project `qf/services/*.yaml`: query/command services, `provider: qf` or `connector`, build lock and execute-with-params |
| Fragments | `_*.yaml` definitions, global queries and global commands |
| Migrations | status, schema diff, migration create/edit/delete, baseline generation, apply schema + migrations |
| Data | browse, insert, edit and delete project rows |
| Validate | tables, relations, permissions/rules, pages, fragments and migrations |
| QF language | vocabulary + builder coverage matrix and parity gaps |

## Page Studio

The page list opens a structured Studio while keeping the raw YAML editor.

| Studio section | Language surface |
|---|---|
| Overview | key, name, status, version, title, subtitle, icon, description |
| Tabs & header | tabs, subtabs, default/hidden, per-tab permission, header link actions |
| Views & fields | all 14 view types; query/action binding, permissions, search, filters, details, card, charts, sections, row actions/links, empty states; field list editor for `fields`/`columns` |
| Fields | all 21 field types, catalogs, option queries, depends_on, defaults, permissions, fixed/readonly/required rules, `field_rules`, reusable `use`/`with` definitions |
| Actions | action registry, command binding, permission/all_permissions, required fields, message, redirects, inline `command_spec` |
| Queries | all 14 modes (`rows`, `single`, `summary`, `compose`, `switch`, `series`, `union`, `board`, `expand`, `aggregate`, `context`, `constant`, `service`, `dynamic_fields`), rows mapping, 12 filter operators, order, search, limit, pagination, mode block YAML |
| Commands | all 7 operations (`create`, `update`, `upsert`, `delete`, `soft_delete`, `settings`, `service`), field mapping, defaults, set, validate, key generation, unique, lookup, related, children, events, session, result, audit, settings |
| Exports | query, format (csv/xlsx/json/pdf/print), filename, title, columns, permission |
| Field sets | reusable field lists |

Each editor has:

- structured inputs for the common keys;
- an **advanced YAML** box for additional keys;
- a **full YAML mode** that makes the exact QF element authoritative.

Draft saves are allowed while an element is being assembled; project and page
validation report unresolved references and malformed specs.

## Declarative services

Every service used by a page is now declared in the project:

```yaml
# qf/services/finance.yaml
services:
  financial.deposit_balance:
    kind: query
    provider: qf
    permissions: [view_billing, manage_deposits]
    spec:
      compose: ...
    result:
      balance: "totals.deposits - totals.applied - totals.refunds"
```

- `provider: qf` executes the spec through the QF language. The entire HMS
  service surface is now declarative: 112 services across
  `qf/services/*.yaml`, including patient, appointment, encounter, bed,
  clinical, pharmacy, laboratory, billing, RCM, staff, core, forms, reports,
  workflow and administration services.
- Multi-table behaviour is expressed with the QF step engine
  (`hms/services/qf_steps.py`): `find`, `create`, `update`, `upsert`, `delete`,
  `query`, `service`, `if`, `foreach`, `map`, `set`, `assert`, `return`, plus
  parameterised primitives for encounter resolution, queueing, numbering,
  audit, events, billing, RCM, dynamic tables, forms and the workflow engine.
- `kind: both` lets a name expose a query and a command spec (for example
  `clinic.schedule`), so a service can be read and saved without falling back
  to Python.
- `provider: connector` is reserved for explicit outside connectors. The only
  remaining connector services are `clinical.codes` and
  `clinical.code_systems`, both marked `external: true`.
- `Services → Build services` validates definitions and page references and
  writes `qf/services.lock.yaml` with `internal_connectors` and the exact list.
  The builder shows a red violation banner until that count is zero.
- `Services → Edit → Run service` executes in a separate project process via
  `scripts/run_qf_service.py`, so project ORM/model state never leaks into the
  builder/admin app.

The HMS import creates 114 service definitions: 112 `qf`, 2 external
connectors, and 0 internal Python services. `scripts/qf_service_report.py`
reports the split.

## Bend booking guard

Bend 2.0.40 is installed from the official script and is a hard dependency for
appointment writes. `qf/bend/LAWS.bend` defines the interval-overlap law;
`qf/bend/PROOF.bend` is the executable proof run before commits. The QF step
engine adds `with_lock` (file lock per clinician/day) and
`bend_booking_guard`, which generates a Bend program from the candidate and
existing bookings, runs it, and refuses the write on overlap. `qf_bend.py` fails
closed when Bend is missing. Every QF command resolves a Bend law and passes a
generated validation program before its steps run; the strict laws cover
booking bounds/overlap, bed status/occupancy, payment/refund limits, dispense
quantity against remaining/stock, and vital-sign ranges. `tests/bend_booking.py`
runs the proof, checks unsafe payload refusal, races six bookings for one slot,
and verifies the missing-Bend failure. `/health` and the builder Services page
report Bend availability and the law for each command.

The primitive layer is audited separately. `scripts/qf_primitive_audit.py`
fails if `hms/services/qf_steps.py` imports a legacy
`packs.*.connectors`/`packs.*.services` module. The RCM claim lifecycle,
dashboard counters, patient audit trail, pharmacy dispensing, clinical context
queries, reports and timeline are expressed as project YAML steps; the
remaining primitives are generic mechanics (encounters, queues, numbering,
billing lines, inventory allocation, audit/events, workflow/form/dynamic-table
engines). `tests/qf_primitive_purity.py` blocks those legacy modules and enters
all 107 internal services.

## Releases / environment promotion

`hms/services/qf_releases.py` manages immutable published snapshots per named
environment and optional tenant. The draft workspace is the editable project
files; publishing validates, captures a content-hashed snapshot, and atomically
swaps the environment pointer. Rollback repoints to a prior snapshot.

- Environments: `dev` (draft workspace), `staging`, `prod` by default; named
  environments can be added.
- Snapshot contents: pages, app/navigation, QF db tables/relations/permissions/
  migrations/services metadata.
- Gates: workspace validation must pass; migration/table changes require explicit
  approval before publish.
- Runtime: set `QF_RELEASE_ENV` (and optional `QF_RELEASE_TENANT`) so
  `hms/services/pages.py` and `hms/services/qf_app.py` load from the active
  snapshot instead of draft workspace files. `dev`/unset keeps draft behavior.
- Builder UI: **Releases** tab shows env/tenant context, diff vs active release,
  publish, release history, rollback and audit log.
- CLI: `manage.py release status|envs|list|diff|publish|rollback --env ... --tenant ... --note ... --allow-migrations`.

## Engine

`hms/services/qf_builder.py` provides project lifecycle, atomic YAML writes,
table/relation/page helpers, permission generation, validation, schema apply,
migration apply/status, data explorer and ZIP import/export. It also exposes
`language_manifest()`, which cross-checks the builder vocabulary against the
runtime (`VIEW_TYPES`, `TYPE_NAMES`, column keys) and reports parity gaps.

## Gates

```text
tests/builder_standalone.py          standalone app, isolated session, no HMS routes
tests/qf_builder.py                  project lifecycle, schema apply, data, export
tests/qf_builder_parity.py           every view/query/command/field variant
tests/qf_builder_battle.py           every documented language key round-trips
tests/qf_services.py                 declarative service execution + builder build/run + zero-internal gate
tests/hms_builder_representation.py  34-page HMS app, 2070 editor screens
tests/admin_qf_pages.py              Administration → QF pages tab
tests/qf_purity.py                   builder is engine/tooling, not a feature route
```

`tests/qf_builder_parity.py` proves:

- all 15 view types
- all 14 query modes
- all 7 command operations
- all 21 field types, including reusable `use` definitions
- tabs, subtabs, header actions and navigation
- action command specs, permissions and redirects
- exports in all formats, field sets and fragments
- table description/index/server-default editing
- field-rule editing
- migration create/validate/save/delete
- raw-YAML round-trip and unknown-key preservation
- every Page Studio screen renders

Expected tail:

```text
OK project validation and language parity manifest
OK all Page Studio screens render
OK page validation and project export
QF BUILDER LANGUAGE PARITY PASSED
```
