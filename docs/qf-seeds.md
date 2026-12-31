# Declarative seed profiles (P1.20)

Seed profiles are first-class Qrokflow definitions. They live in
`qf/seeds/<profile>.yaml` (or under `seeds:` in the project's
`qf/db/manifest.yaml`) and are executed by the generic
`hms/services/qf_seeds.py` engine against the project schema. No Python
connector or per-screen route is required.

## Profile syntax

```yaml
version: 1
profile: warehouse
description: Warehouse demo
seed: 120                  # deterministic RNG seed; override with --seed N
extends: base              # profile name or list; cycles are rejected
params: {batch: DEMO}      # exposed as params.* in expressions/templates
permission: manage_data    # optional profile-level permission gate
dev_only: true             # optional; implied by any password directive
records:
  - model: warehouses      # table name or ORM model name
    alias: main            # reference handle for later records
    key: {code: WH-MAIN}   # required idempotent upsert key
    when: "params.batch != ''"  # optional safe boolean expression
    update: true           # false keeps existing rows unchanged
    create_only: [note]    # fields not overwritten on update
    fields:
      code: WH-MAIN
      name: Main Warehouse
      is_active: true
  - model: purchase_orders
    alias: po
    key: {po_number: PO-1001}
    fields:
      po_number: PO-1001
      warehouse_id: {ref: main}
      order_date: {today: '-3d'}
      expected_date: {today: '+7d'}
      notes: {template: "Seeded purchase order {params.batch}"}
```

Records are validated and topologically ordered by alias dependencies, so a
record may reference an alias declared later in the file. Supported directives:

| Directive | Behaviour |
| --- | --- |
| `{ref: alias}`, `{ref: alias.field}`, `{ref: {alias, field}}` | Foreign-key / field reference to an earlier (or later, sorted) record. Virtual FK fields such as `role: {ref: role_admin}` resolve to `role_id` and are checked against schema FKs. |
| `"$ref.alias.field"`, `"@alias.field"` | String shorthand for references. |
| `{today: +3d}`, `{today: '-2d'}`, `{today: 3}`, `{date: '+2d'}`, `{date: '2026-01-01'}`, `{days: 3}`, `{days_ago: 2}`, `{now: '+2h'}`, `{timestamp: '+2d'}` | UTC relative/absolute dates. Date columns receive `date`; timestamp columns receive naive UTC datetimes. |
| `today+3d`, `today-2d`, `now+2h` | Relative string shorthands in plain values and directives. Malformed shorthands fail validation. |
| `{rand: {int: [1, 10]}}`, `{rand: {float: [1, 5], round: 2}}`, `{rand: {choice: [...]}}`, `{rand: {bool: true}}` | Deterministic values derived from `seed`, alias, field and record index. |
| `{expr: "params.batch + '-' + str(seed)"}` | Restricted QF expression subset and documented named functions only. Private attributes, imports and unknown calls are rejected. |
| `{template: "PO-{alias.code}-{params.batch}"}` | Placeholder interpolation over aliases, params, seed, today and tenant. |
| `{password: "demo123"}` | Deterministic werkzeug-compatible PBKDF2 hash; marks the profile dev-only. |
| `{when: ...}` on a record | Skips the record when false. Expression evaluation errors raise `QFSeedError`; they are never silently skipped. |

Validation is fail-closed: unknown profile/record keys, tables/models, columns,
aliases, references, FK table mismatches, duplicate aliases, malformed dates,
unsafe expressions/templates, unknown role/record permissions and `extends`
cycles are reported before any write.

## Built-in profiles

| Profile | Contents |
| --- | --- |
| `minimal` | `Admin` and `User` roles plus the baseline `admin` / `admin123` login. |
| `base` | Minimal plus core modules, navigation menu, quick actions and `system_settings` defaults. |
| `test` | `base` plus a deterministic test clinic, doctor and `TEST-0001..2` patients + appointment and catalog. |
| `demo` | `base` plus staff roles/users, two clinics, catalogs, three patients and appointments. |

All built-in profiles are deterministic for a fixed `--seed` and UTC day, and
idempotent on repeat (`created` first run, `updated` on repeats, stable IDs).
Profiles that include passwords are refused when `QF_ENV`/`FLASK_ENV` is
`production` unless `--allow-dev-users` or `QF_ALLOW_DEV_USERS=1` is set.

## CLI

```bash
python manage.py seed --list
python manage.py seed --profile demo --dry-run --json
python manage.py seed --profile demo --seed 42
python manage.py seed --profile demo --seed-dir my/seeds --var batch=ACME
python manage.py seed --reset-project --profile demo --dry-run
python manage.py seed --reset-project --profile demo
```

- `--profile NAME` validates and applies the profile against `db.engine` after
  non-destructive `auto_migrate`; `--dry-run` validates and reports counts
  without writing rows, creating the SQLite file, creating `qf_seed_ledger` or
  dropping anything.
- `--list` prints/JSON-dumps available profiles with record counts, `extends`
  chain and dev-only flags.
- `--reset-project` deletes **only** rows recorded in `qf_seed_ledger` for the
  current project and tenant, optionally scoped with `--profile` (an `extends`
  chain is scoped by its source profile, so resetting `demo` leaves inherited
  `base` rows). It never drops
  tables or deletes unrelated rows; nullable references from external history
  rows (for example audit logs) are cleared so reset cannot be blocked by them.
- `--tenant` / `QF_TENANT_KEY` sets the tenant scope; tables with a
  `tenant_key` column inherit it automatically. `--project-key` /
  `QF_PROJECT_KEY` scopes the ledger to a project (default: the QF app dir).
- Built-in `seed` with no profile flags keeps the legacy baseline behaviour for
  `reset-db`/`init-db`.

## Fixtures, previews and CSV

`hms.services.qf_seeds` exposes helper APIs for tests and previews. They run in
an isolated in-memory SQLite database and never open the caller's database:

```python
from hms.services import qf_seeds

report = qf_seeds.preview_profile('test', seed=7,
                                  manifest='qf/db/manifest.yaml')['report']
patients = qf_seeds.fixture_rows('test', 'patients',
                                 manifest='qf/db/manifest.yaml')
csv_text = qf_seeds.fixture_csv('test', 'patients',
                                manifest='qf/db/manifest.yaml')
qf_seeds.write_fixture_csv('test', 'patients', '/tmp/patients.csv',
                           manifest='qf/db/manifest.yaml')
```

## Builder integration

The standalone builder (`hms.views.builder`, `qf_builder_app`) exposes a
**Seeds** tab with fully wired handlers:

- list profiles and their validation state (including project validation
  errors);
- run a profile with optional seed override and dry-run;
- reset only project-ledger rows, optionally scoped to one profile, with
  confirmation and dry-run preview;
- download per-table fixture CSV rendered from an isolated preview.

`hms.services.qf_builder` exposes the same contract programmatically:
`list_seed_profiles`, `validate_project_seeds`, `preview_project_seed`,
`seed_project(slug, profile, dry_run=..., reset=...)`,
`reset_project_seeds` and `project_fixture_csv`. `seed_project(reset=True,
dry_run=True)` never creates or modifies `app.db`; normal `seed_project`
validates before writing and returns structured errors.

## Warehouse ERP example

`examples/warehouse_erp/qf/seeds/` contains `base.yaml` and `warehouse.yaml`
(extends `base`). Run:

```bash
./examples/warehouse_erp/run.sh seed --profile warehouse
./examples/warehouse_erp/run.sh seed --profile warehouse --dry-run
./examples/warehouse_erp/run.sh seed --reset-project
```

The profile seeds warehouses, locations, categories, items (with seeded
random lead time/reorder levels), suppliers, customers, purchase/sales orders,
a shipment, stock levels and a stock movement. See §9 of
[`docs/qf-erp-guide.md`](qf-erp-guide.md) for the guide context.
