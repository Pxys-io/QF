# CLI reference — `manage.py`

All commands run in the app context; set `DATABASE_URL` and relevant `QF_*` env vars. Run `python manage.py <command> [options]`.

## Database & migrations

| Command | Description |
|---|---|
| `init-db` | Create schema from `qf/db/tables` (no drop), sync migration ledger, seed baseline |
| `reset-db` | Drop all tables/objects, recreate schema, sync migration ledger, seed |
| `seed` | Auto-migrate schema then seed baseline data |
| `schema-check` | Diff YAML schema registry vs live DB; reports missing/extra tables/columns/indexes/constraints/type/nullability |
| `schema-sync [--destructive]` | Apply safe additive schema changes; `--destructive` enables SQLite rebuilds for type/nullability drift |
| `schema-migrate [--destructive] [--dry-run]` | Apply pending declarative migration specs in order; `--dry-run` plans schema/backfill without mutation |
| `schema-migration-status` | Print applied/pending/failed spec status + checksum mismatches; exit 1 when not in sync |
| `schema-migration-new --slug <slug> [--description ...]` | Create next numbered migration file `qf/db/migrations/NNNN-slug.yaml` (empty operations to fill) |
| `db-version` / `schema-version` | Print current/head migration, counts, pending/failed/checksum drift; exit 1 when not in sync |

## Search

| Command | Description |
|---|---|
| `search-reindex` | Rebuild configured search indexes (FTS5) |
| `search-status` | Show FTS availability, registered index count, document counts |

## Packs

| Command | Description |
|---|---|
| `pack-validate --source <path\|archive>` | Validate a pack manifest/archive (optional `--signing-key` via env) |
| `pack-plan --source <path\|url\|name>` | Plan install/dependency changes |
| `pack-install --source ... [--force]` | Install pack + lockfile/migrations/assets |
| `pack-upgrade --source ...` | Upgrade installed pack |
| `pack-uninstall --name <pack> [--keep-data] [--drop-data]` | Remove pack; data policy explicit |
| `pack-disable --name <pack> [--drop-data]` | Disable pack in lockfile/runtime |
| `pack-enable --name <pack>` | Enable installed pack |
| `pack-list` | List installed packs |
| `pack-lock [--refresh]` | Generate/refresh `qf/packs.lock.yaml` |
| `pack-export --source <pack-dir> --out <archive> [--fmt zip]` | Package a pack (zip/tar.gz) |

## Users & shell

| Command | Description |
|---|---|
| `create-admin` | Create/reset admin account (uses configured defaults; override env/args as supported) |
| `shell` | Python shell with `app`/`db` in context |

## Global options

- `--destructive` — allow destructive rebuilds for `schema-sync`/`schema-migrate`
- `--dry-run` — plan-only migration run
- `--slug`, `--description` — for `schema-migration-new`
- `--source`, `--name`, `--root`, `--out`, `--fmt`, `--force`, `--keep-data`, `--drop-data`, `--refresh` — pack commands
- `QF_DB_VERSION_STRICT=1` — make app startup raise if database not at migration head/checksums mismatch

## Examples

```bash
# Fresh dev DB
DATABASE_URL=sqlite:///instance/hms.db python manage.py reset-db

# Add a migration and apply on a copy first
python manage.py schema-migration-new --slug add-item-barcode --description "Add item barcode"
# edit qf/db/migrations/0009-add-item-barcode.yaml
python manage.py schema-migrate --dry-run
python manage.py schema-migrate
python manage.py db-version

# Validate declarative services and search
python manage.py search-reindex
python manage.py search-status
```

Other scripts:

- `scripts/qf_purity_report.py` — function/route/schema QF purity report
- `scripts/qf_module_report.py` — core module allow-list gate
- `scripts/qf_primitive_audit.py` — static primitive import audit
- `scripts/qf_service_report.py` — declarative vs connector service split
- `scripts/run_qf_service.py` — run a project service in a subprocess
- `scripts/generate_qf_schema.py`, `scripts/import_qf_app.py` — schema/app import helpers
