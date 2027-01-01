# QF language overview

QF is a YAML-first declarative application language. Everything a business app needs is expressed as metadata:

| Layer | Location | Purpose |
|---|---|---|
| App identity | `qf/app.yaml` | name/short_name/tagline/icon/login copy/theme/skin/patient context flag |
| Navigation | `qf/navigation.yaml` | sidebar groups/items with page/tab/permissions/params |
| Plans/quotas | `qf/plans.yaml` | tenant usage limits/services for metering |
| Locales | `qf/locales/<locale>.yaml` | translations; `dir`/RTL metadata |
| Pages | `pages/*.yaml` (or `hms/pages/definitions/`) | screens: tabs → views → fields/columns/widgets → actions |
| Fragments | `pages/_*.yaml` | shared `definitions:`, `widgets:`, global `queries:`/`commands:` |
| Services | `qf/services/*.yaml` | named query/command services and multi-step QF steps |
| Sequences | `pages/*.yaml` `sequences:`, `qf/sequences/*.yaml` | offline-idempotent ID/number formats (RNG, dates, counters) |
| Database | `qf/db/tables/*.yaml` | table/column/index/FK/unique definitions |
| Relations | `qf/db/relations/*.yaml` | named belongs_to/has_many/many_to_many relations |
| Migrations | `qf/db/migrations/NNNN-*.yaml` | ordered schema/data changes + ledger/checksum versioning |
| Permissions | `qf/db/permissions/crud.yaml`, `rules.yaml` | table CRUD gate + row/field rule equations |
| Runtime capabilities | `qf/runtime.yaml` (projects) | captured connector capability names |
| Bend laws | `qf/bend/laws/*.bend`, `proofs/` | pure domain invariants + executable proofs |
| Packs | `pack.yaml` / project lock | installable modules bundling tables/pages/services/assets |

## The building blocks (one by one)

1. **Page shell** — identity + tabs/subtabs + header actions + header widgets.
2. **View** — how a tab displays data (`list`, `form`, `detail`, `board`, `dashboard`, `report`, `chart`, `timeline`, `calendar` planned, etc.).
3. **Field / column** — typed input or display cell with options/catalog/validation/permissions.
4. **Action** — user intent that triggers a command (with permission, required fields, message, redirect, optional confirm).
5. **Query** — metadata read: model + rows + filters + search + order + relation expansion + aggregates + formatting.
6. **Command** — metadata write: model + operation + fields/transforms + required/validate/unique + related/children + audit/events + result.
7. **Widget** — reusable composable UI block (`metric`, `list`, `chart`, `detail`, `quick_actions`, `custom`, `search`).
8. **Service** — named query/command declared in `qf/services/*.yaml`; can use `spec:` or `steps:` primitives; `provider: qf|connector`.
9. **Database metadata** — tables/relations/migrations/permissions define the app data model.
10. **Expression** — safe restricted evaluator used by queries/commands/visibility/validation/messages.
11. **Catalog** — data-driven option lists (`options: {catalog: key, use_code: true}`), tenant-editable.
12. **Reusable definition** — named fragment in `definitions:` reused via `use:`/`with:`.
13. **Rule** — row/field permission equation (Firestore-style) evaluated in queries/writes/API.
14. **Search index** — `search_indexes:` metadata feeding global FTS5 search/facets/widget.
15. **Bend law** — pure proof-backed validation guard for writes, fail-closed when Bend missing/false.
16. **Job / reporting definition** — async exports/schedules/cache metadata (reporting primitives).
17. **Locale/translation** — i18n keys/strings and RTL support.
18. **Pack** — versioned bundle of models/connectors/pages/services/assets installed by lockfile.
19. **Sequence** — named ID format (random digits, dates, counters, ULID/UUID/device) with offline idempotent allocation ledger.

## Design rules (must follow)

- **Definitions are the source of truth.** Pages/tabs/fields/queries/commands/widgets live in YAML, not per-screen Python.
- **No page-specific Python routes/templates/callbacks.** When the language lacks something, extend the generic runtime and register a reusable primitive.
- **Reuse before repetition**: shared fragments (`_shared.yaml`) for fields/widgets/definitions/queries/commands.
- **All reads/writes go through QF contracts**: queries, commands, services, permissions, audit, Bend.
- **Safe expressions only**: no arbitrary Python imports/eval; use documented helpers.
- **Fail friendly**: malformed IDs/params must not cause 500s; widgets/query errors degrade visibly.
- **Tests are part of the feature**: render + action + DB-side-effect + permission + regression tests.

## Page YAML top-level keys

```yaml
key: domain.page                 # unique page key (string)
version: 1
status: draft | published | archived
name: Human name
description: Optional description
context_params: [patient_id]     # params allowed to survive tab navigation
definitions: { ... }             # reusable fragments local to page
page:
  title: ...
  subtitle: ...
  header_widgets: [...]          # widgets above tabs on every tab
  actions: [...]                 # header actions (type command/link/route/endpoint/menu/modal)
  tabs: [...]                    # keys, labels, icons, view, permission, default, hidden, subtabs, badge, params
views: { <key>: <view spec> }
field_sets: { <name>: [fields] }
widgets: { <name>: <widget spec> }
queries: { <name>: <query spec> }
commands: { <name>: <command spec> }
actions: { <name>: <action spec> }
exports: { <name>: <export spec> }
search_indexes: { <name>: <search index spec> }
sequences: { <name>: <sequence format spec> }
```

Next: [Pages, views & fields](pages-views-fields.md).
