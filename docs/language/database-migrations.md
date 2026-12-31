# Database, migrations and DB versioning

## Overview

`qf/db/` is the single source of truth for database metadata:

```text
qf/db/
  manifest.yaml                 pack → table/relation/migration/permission paths
  tables/*.yaml                 tables, columns, indexes, FKs, unique constraints
  relations/*.yaml              named relations (belongs_to/has_many/many_to_many)
  migrations/NNNN-slug.yaml     ordered schema/data migrations + apply ledger
  permissions/
    crud.yaml                   table × read/create/update/delete × role
    rules.yaml                  row equations + field rules
```

At runtime `hms/services/qf_db.py` loads tables/relations/stores sources and validates references. `hms/services/qf_schema.py` creates/diffs/auto-migrates the physical schema from YAML (`alembic` is legacy/history only).

## Tables (`tables/*.yaml`)

```yaml
version: 1
description: Warehouse tables
tables:
  items:
    columns:
      id: {type: integer, primary_key: true, autoincrement: true}
      sku: {type: string(64), nullable: false, unique: true}
      name: {type: string(200), nullable: false}
      is_active: {type: boolean, default: true}
      created_at: {type: timestamp, default: current_timestamp}
    indexes:
      - {name: ix_items_name, columns: [name]}
    foreign_keys:
      - {columns: [category_id], target: item_categories.id, ondelete: SET NULL}
    unique_constraints:
      - {name: uq_items_sku_org, columns: [sku, tenant_id]}
```

Supported column types: `integer`, `bigint`, `string(n)`, `text`, `boolean`, `date`, `timestamp`/`datetime`, `time`, `float`, `numeric(p,s)`, `json`, `blob`.
Defaults: literal, `null`, `current_timestamp`, `now`, `current_date`, `true`, `false`; `server_default` supported.
Constraints: `primary_key`, `nullable`, `unique`, `autoincrement`, `default`, `server_default`, `index`, `foreign_keys`, `unique_constraints`.

## Relations (`relations/*.yaml`)

```yaml
version: 1
relations:
  item_category:
    type: belongs_to     # belongs_to | has_many | many_to_many
    from: items
    to: item_categories
    foreign_key: category_id
    backref: items
```

Relation names must match `^[A-Za-z_][A-Za-z0-9_]*$` (no dots). `from`, `to` must be declared tables; `foreign_key` literal or list; `many_to_many` requires `secondary` table. Relation metadata powers query dotted paths, aggregate/lookup helpers and generated ORM/model metadata.

## Schema engine (`qf_schema.py`)

- `load_schema(directory)` merges/validates table YAML.
- `build_metadata(schema)` creates SQLAlchemy `Table`s.
- `diff_schema(engine, schema)` reports `missing_tables`, `missing_columns`, `missing_indexes`, `missing_unique_constraints`, `type_mismatches`, `nullability_mismatches`, `extra_tables`, `extra_columns`.
- `ensure_schema(engine, schema)` creates missing tables/indexes/unique constraints (idempotent, additive).
- `auto_migrate(engine, schema, allow_destructive=False)` applies safe additive changes, logs every change to `qf_schema_migrations`; destructive type/nullability changes only with explicit flag (SQLite create-copy-swap rebuild).
- `schema_status(engine, schema)` reports per-table sync state.
- Startup `create_app()` calls `auto_migrate` unless `QF_AUTO_MIGRATE=0`.

## Declarative migrations (`qf_migrations.py`)

`qf/db/migrations/NNNN-slug.yaml` is the ordered migration registry and apply history:

```yaml
id: 0009-patients-middle-name
description: Add optional middle name to patients
operations:
  - {type: add_column, table: patients,
     column: {name: middle_name, type: string(80)}}
```

Rules:
- filename must equal `id`; `NNNN-slug` lowercase; ids unique/contiguous from `0001`.
- operations non-empty; keys strictly validated.
- `create_table` references table registry (`qf/db/tables`, fallback `hms/schema/definitions`) or inline `spec`/`columns`.
- `add_column` supports column mapping or `{column: name, definition: {...}}`.
- `create_index` index mapping with `name`, `columns`, optional `unique`.
- `rebuild_table` destructive: skipped/pending unless `allow_destructive=True`; requires `reason`.
- `backfill` data migration:
  ```yaml
  - type: backfill
    table: patients
    where:
      - {field: status, op: eq, value: null}
    set:
      status: {expr: "'active'"}
    batch_size: 500
  ```
  Supported `where` ops: `eq`, `ne`, `in`, `gte`, `lte`, `gt`, `lt`; values are SQL literals; `set` values are literal or `{expr: "..."}` evaluated with `record`/`row`/`old` scope. Primary key column required (`id` preferred). Supports `dry_run=True`.

### Ledger, checksums and `db-version`

- `qf_schema_migrations` stores engine/migration history (`version`, `applied_at`, `changes` JSON with marker `{type: migration, id, number, description, checksum}`, `success`).
- Each migration file gets a SHA-256 checksum when loaded; recorded in ledger marker.
- `status(engine)` returns rows with `state` (`applied|pending|failed`), `checksum`, `recorded_checksum`, `checksum_ok`, `applied_at`, changes; summary has `pending`, `failed`, `checksum_mismatches`, `in_sync`.
- `db_version(engine)` returns `current`/`current_number` (highest applied migration in registry order), `head`/`head_number` (newest declared), `outdated`, `pending`, `failed`, `checksum_mismatches`, `in_sync`, counts.
- Editing an applied migration file after apply → checksum mismatch → `in_sync=False` (apply `--dry-run`/status to inspect; never edit history silently — add a new migration instead).
- `apply(engine, allow_destructive=False, schema=None, directory=None, dry_run=False)` runs pending migrations in id order, executes schema/data operations, records changes/checksums, stops at first failure (later ids never apply out of order). `dry_run=True` plans schema diff + backfill counts/samples without mutating DB or ledger.
- `create_migration(slug, description)` allocates the next numbered file (with empty `operations: []` to fill).
- `manage.py reset-db`/`init-db` create schema then apply/sync migrations so a fresh DB starts at migration head with matching checksums.

### CLI workflow

```bash
# create next numbered migration file
python manage.py schema-migration-new --slug add-patient-middle-name \
  --description "Add optional middle name"

# edit operations, then validate without applying
python manage.py schema-migrate --dry-run

# apply pending migrations
python manage.py schema-migrate

# inspect history / sync / checksum state (exit 1 when not in sync)
python manage.py schema-migration-status
python manage.py db-version      # alias: schema-version

# destructive rebuild explicitly
python manage.py schema-migrate --destructive
```

Environment:
- `QF_AUTO_MIGRATE=0` disables startup additive schema sync (tests use this).
- `QF_DB_VERSION_STRICT=1` makes app startup fail if `db_version()` is not in sync (pending/failed/checksum mismatch). Recommended in CI/production with `manage.py schema-migrate` as the migration step.

### Multiple developer/branch workflow

1. Pull latest main and run `schema-migration-new --slug ...` immediately so the number is allocated from the current tree.
2. Keep migration files small (one logical change per file); never edit an applied migration; add a follow-up migration.
3. Before merging a branch that adds migrations, rebase/re-allocate its number after current head if another branch merged a migration first; run `schema-migrate --dry-run`, then `schema-migrate` on a copy/isolated DB, then tests.
4. Never let two migrations share a number (`duplicate migration number` validation catches this).
5. For destructive changes (`rebuild_table`), ship as its own migration, verify backup/restore and intentionally pass `--destructive` during maintenance.

## Permissions files

- `permissions/crud.yaml`: must list **every** table sorted alphabetically with all four operations and roles; missing entries fail `validate()`.
- `permissions/rules.yaml`: row-level equations per table/operation + per-field read/write rules; validated by `tests/qf_rules.py`.

See [Permissions & access](permissions-access.md) for rule syntax.

## Packs and schema

`manifest.yaml` defines pack names/paths; tables may include a `pack` metadata field in YAML. `qf_packs.py`/pack manifests (`pack.yaml`) manage pack-owned assets/migrations; installed pack lockfile tracks exact versions (see [Platform features](platform-features.md#packs-and-modules)).
