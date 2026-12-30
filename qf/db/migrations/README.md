# Migration registry

`qf/db/migrations/` is the ordered, declarative migration source of truth.
`hms/services/qf_schema.py` remains the **executor**: it creates/diffs/applies
the schema. This folder holds only *what changed* and *what has been applied*.

```text
qf/db/migrations/
  0001-baseline.yaml     ordered migration specs (NNNN-slug.yaml)
  0002-....yaml
  README.md              this contract
```

## File format

```yaml
id: 0002-patients-middle-name
description: Add an optional middle name to patients
operations:
  - {type: create_table, table: patients}                 # reference a table spec
  - {type: add_column, table: patients, column: {name: middle_name, type: string(80)}}
  - {type: create_index, table: patients, index: {name: ix_patients_middle_name, columns: [middle_name]}}
  - {type: rebuild_table, table: patients, reason: type-change}
```

Rules:

- The file name **must** equal the `id` (`0002-patients-middle-name.yaml`).
- `id` is four digits, a dash, then a lower-case slug (`^[0-9]{4}-[a-z0-9-]+$`).
- Ids are unique and **contiguous from 0001**. A duplicate, gap, or mismatch
  between file name and `id` raises a readable `QFMigrationError`.
- `operations` is an ordered, non-empty list. Supported `type` values are
  `create_table`, `add_column`, `create_index` and `rebuild_table`.
- Unknown types, unknown keys and malformed column/index definitions are
  rejected at load time, before the database is touched.

## Operation contract

| type | required | optional | effect |
| --- | --- | --- | --- |
| `create_table` | `table` | `spec` / `columns` | Reference a table spec by name (the table registry wins) or provide an inline table definition. |
| `add_column` | `table`, `column` | — | `column` is a full column mapping (`name`, `type`, `nullable`, `default`, ...). Use a string name plus `definition` for the shorthand form. |
| `create_index` | `table`, `index` | — | `index` is `{name, columns, unique}`; the columns must exist on the table. |
| `rebuild_table` | `table`, `reason` | `spec` / `columns` | Marks a table for a SQLite create-copy-swap rebuild (type/nullability change). **Destructive**: only applied with `allow_destructive=True`. |

Table specs for `create_table` are resolved from `qf/db/tables/**` and fall back
to `hms/schema/definitions/**`. The baseline `0001-baseline.yaml` references the
original 67 tables by name; `0002`–`0006` add the clinical wave modules and
`0007-accounting-core` adds the 16 accounting tables (99 registry tables total).
Migratory specs reference tables by name and never duplicate column
definitions.

## Execution contract

`hms/services/qf_migrations.py`:

```python
load_migrations(directory=None) -> list[Migration]
pending(engine, directory=None) -> list[Migration]
apply(engine, allow_destructive=False, schema=None, directory=None) -> dict
status(engine, directory=None) -> dict
```

- `load_migrations()` validates the registry (unique/contiguous ids, operation
  shapes) and returns migrations ordered by id.
- `pending()` returns migrations whose id is not yet recorded as successful in
  the engine bookkeeping table `qf_schema_migrations`.
- `apply()` resolves each pending migration into a target schema and calls
  `ensure_schema()` then `auto_migrate()`. It records the migration id and the
  full change set (declared operations + engine changes) in
  `qf_schema_migrations`, using a `changes` entry of
  `{type: migration, id: <migration id>, ...}` as the marker.
- `status()` returns applied / pending / failed per migration plus an `in_sync`
  flag.
- A migration containing `rebuild_table` is skipped and left pending without
  `allow_destructive=True`. Data is **never** dropped silently.
- A failure is recorded with `success: false`; later migrations are not applied
  out of order.

## Commands

```bash
.venv/bin/python manage.py schema-migration-status
.venv/bin/python manage.py schema-migrate
.venv/bin/python manage.py schema-migrate --destructive   # rebuilds tables
```

`schema-check` / `schema-sync` are unchanged: they diff/apply the *current*
schema registry. `schema-migrate` replays the *declared* migration history on
top of the same engine. Use `schema-sync` for drift repair on an already
migrated database; use `schema-migrate` when a new spec file must be recorded.
