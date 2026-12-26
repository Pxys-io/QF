# QF schema and auto-migration — Plan 21

**Purpose:** make the database schema, table creation, CRUD and auto-migration
QF-dependent. SQLAlchemy models remain the ORM mapping, but the source of truth
for tables, columns, indexes and foreign keys becomes
`hms/schema/definitions/*.yaml`. A generic engine reads those definitions and
creates/diffs/applies the schema. Alembic becomes a legacy connector, not the
migration path.

## 1. YAML format

```yaml
# hms/schema/definitions/clinical.yaml
version: 1
description: Clinical tables
tables:
  patients:
    columns:
      id: {type: integer, primary_key: true, autoincrement: true}
      patient_number: {type: string(32), nullable: false, unique: true}
      first_name: {type: string(80), nullable: false}
      last_name: {type: string(80), nullable: false}
      date_of_birth: {type: date}
      gender: {type: string(24)}
      phone: {type: string(32)}
      is_active: {type: boolean, default: true, nullable: false}
      created_at: {type: timestamp, default: current_timestamp}
      created_by: {type: integer}
    indexes:
      - {name: ix_patients_patient_number, columns: [patient_number], unique: true}
      - {name: ix_patients_name, columns: [last_name, first_name]}
    foreign_keys:
      - {columns: [created_by], target: users.id, ondelete: SET NULL}
    # Composite (or named single-column) uniqueness that the column-level
    # ``unique: true`` shorthand cannot name.
    unique_constraints:
      - {name: uq_patients_number_org, columns: [patient_number, created_by]}
```

Supported types: `integer`, `bigint`, `string(n)`, `text`, `boolean`, `date`,
`timestamp`/`datetime`, `time`, `float`, `numeric(p,s)`, `json`, `blob`.
Defaults: literal scalar, `null`, `current_timestamp`, `now`, `current_date`,
`true`, `false`.
Constraints: `primary_key`, `nullable`, `unique`, `autoincrement`, `default`,
`server_default`, `index`.
`foreign_keys` items: `columns`, `target` (`table.column`), optional `ondelete`,
`onupdate`, `name`.

Format extensions beyond the original draft:

- `unique_constraints` carries named single-column and composite unique
  constraints. An unnamed single-column unique constraint is normalised to the
  column-level `unique: true`.
- `current_date` is a supported default token (used by `billing.invoice_date`).
- `server_default` uses the same literal/token grammar and becomes a DDL
  `DEFAULT`; `default` is also emitted as a DDL default so a fresh QF-created
  database behaves like the ORM defaults.
- `onupdate=` in SQLAlchemy models is ORM-side behaviour, not a database
  constraint, so it is intentionally not represented in YAML. The model keeps
  owning it.
- `qf_schema_migrations` is engine bookkeeping, not an application table. It is
  excluded from `extra_tables` and from schema purity counts.

## 2. Engine contract

`hms/services/qf_schema.py`:

- `load_schema(directory=None) -> dict[str, TableSpec]` — merge all YAML files,
  validate duplicate tables/columns and unknown types. Raise `QFSchemaError` with
  the file and table for bad input.
- `build_metadata(schema=None) -> MetaData` — SQLAlchemy `Table` objects with
  columns, keys, indexes and foreign keys.
- `diff_schema(engine, schema=None) -> dict` — inspect the live database and
  return:
  `missing_tables`, `missing_columns` (table → columns), `missing_indexes`,
  `type_mismatches`, `extra_tables`, `extra_columns`.
- `ensure_schema(engine, schema=None) -> dict` — create missing tables and
  indexes. Idempotent. Never drops or rewrites existing data.
- `auto_migrate(engine, schema=None, allow_destructive=False) -> dict` — apply
  safe changes:
  1. create missing tables,
  2. `ALTER TABLE ... ADD COLUMN` for missing columns (nullable or with a
     default; a non-null column without a default on a non-empty table is
     reported, not applied),
  3. create missing indexes,
  4. log every change to `qf_schema_migrations`
     (`id, version, applied_at, changes JSON, success`).
  When `allow_destructive=True`, rebuild a SQLite table for type/nullability
  changes using create-copy-swap inside a transaction. Default is `False`.
- `schema_status(engine)` — one dict per table: `in_sync`, `missing`,
  `extra_columns`, `type_mismatches`.

The engine additionally reports `missing_unique_constraints` and
`nullability_mismatches`; both are derived from the `unique_constraints` format
extension above. Safe auto-migration creates a missing unique guarantee as a
unique index (additive, idempotent); a SQLite batch rebuild is still required
for type/nullability changes and only runs when explicitly enabled.

## 3. Integration

- `manage.py init-db` / `reset-db`: use `ensure_schema()` instead of
  `db.create_all()`.
- `manage.py seed`: call `auto_migrate()` first.
- `app.create_app()`: when `QF_AUTO_MIGRATE` is not `0`, call `auto_migrate()`
  after the engine is configured. It must be safe and idempotent. Log the change
  set at INFO. Never drop data.
- Add `manage.py schema-check` and `manage.py schema-sync` commands.
- Keep `migrations/` in the tree only as a legacy connector; do not add new
  Alembic revisions for app tables. Document the deprecation in Plan 21 §5.

## 4. Bootstrap

Add `scripts/generate_qf_schema.py` that introspects `db.metadata` and writes the
67 table YAML definitions. The generated YAML is reviewed into
`hms/schema/definitions/` and becomes the source of truth. After generation:

1. `auto_migrate()` on a fresh DB creates every table from YAML.
2. `auto_migrate()` on the current DB reports no missing tables/columns/indexes.
3. `tests/qf_schema.py` proves create, diff, auto-migrate, idempotency and a
   simulated add-column migration on `/tmp/qf-schema.db`.
4. The full suite passes with `manage.py reset-db` using the QF engine.

## 5. Legacy Alembic

Alembic revisions remain readable for history. `flask db upgrade` is no longer
the deployment path; `manage.py schema-sync` / startup auto-migration is. A
future cleanup may archive `migrations/` once all environments are on the QF
engine.

## 6. Declarative migration registry

`qf/db/migrations/` is the ordered source of truth for migration definitions
and applied history. The QF schema engine is still the executor: it creates,
diffs and applies the schema. The registry only declares *what changed*.

```text
qf/db/migrations/
  0001-baseline.yaml
  0002-<slug>.yaml
  README.md
```

Each file is `NNNN-slug.yaml`, the file name equals the `id`, ids are unique and
contiguous from `0001`, and `operations` is a non-empty ordered list:

```yaml
id: 0002-patients-middle-name
description: Add an optional middle name to patients
operations:
  - {type: create_table, table: patients}                # reference a table spec
  - {type: add_column, table: patients,
     column: {name: middle_name, type: string(80)}}
  - {type: create_index, table: patients,
     index: {name: ix_patients_middle_name, columns: [middle_name]}}
  - {type: rebuild_table, table: patients, reason: type-change}
```

`create_table` resolves the table spec from `qf/db/tables/**` (falling back to
`hms/schema/definitions/**`); it does not duplicate columns. `0001-baseline`
references all 67 tables by name.

`hms/services/qf_migrations.py` implements:

- `load_migrations(directory=None)` — ordered, validated specs. A duplicate or
  gapped id, a file/id mismatch, an unknown operation type or a malformed
  column/index raises a readable `QFMigrationError`.
- `pending(engine)` — migrations without a successful entry in the engine
  bookkeeping table `qf_schema_migrations`.
- `apply(engine, allow_destructive=False)` — resolves each spec into a target
  schema and calls `ensure_schema()` then `auto_migrate()`; records the id and
  change set (declared operations plus engine changes) as a `changes` entry with
  `type: migration`. Failures are recorded with `success: false` and stop the
  run, so later ids never apply out of order.
- `status(engine)` — applied / pending / failed per migration plus `in_sync`.

Safety: a `rebuild_table` spec is destructive. It is skipped and left pending
unless `allow_destructive=True`; no table or data is dropped implicitly. The
same rule applies to `manage.py schema-migrate --destructive`.

Commands:

```bash
manage.py schema-migration-status             # applied / pending / failed
manage.py schema-migrate                      # apply pending specs
manage.py schema-migrate --destructive        # allow table rebuilds
```

`schema-check` and `schema-sync` keep their meaning: they diff/apply the
*current* schema registry. `schema-migrate` replays the declared history and
records it, which is what makes later destructive changes auditable.

