# QF CLI

The `qf` CLI ships with the `healthos` package (`console_scripts`: `qf = "qf_cli:main"`).

## Install

```bash
pip install -e .
qf --help
qf --version
```

## Commands

| Command | Purpose |
|---|---|
| `qf new <name>` / `qf init <name>` | Scaffold a starter QF project |
| `qf validate` | Validate YAML/DSL/schema refs and page structure |
| `qf lint` | Validate + whitespace/tab checks |
| `qf fmt` | Normalize trailing whitespace in YAML |
| `qf test` | Run `tests/test_*.py` against isolated temp SQLite DBs |
| `qf dev` | Ensure schema + seed + run dev server |
| `qf db reset` | Drop/recreate schema, seed admin, sync pages |
| `qf db migrate` | Apply pending QF migrations and sync pages |
| `qf db status` | Show schema/migration status |
| `qf doctor` | Environment/project health checks (DB path writable/openable) |
| `qf build` / `qf export` | Zip project bundle into `dist/` |
| `qf pack list` | List available local packs |
| `qf pack install <name>` | Add a pack to `qf.project.yaml` |
| `qf deploy --target docker|gunicorn|generic` | Print deploy plan |

All commands accept `--json` for machine-readable output and return non-zero on failure.

## Project config (`qf.project.yaml`)

```yaml
name: demo
version: 0.1.0
packs: [core_platform]
seed_profile: default
database_url: sqlite:///instance/app.db  # resolved relative to project root
qf_dir: qf
pages_dir: pages
```

Relative `sqlite:///...` paths are resolved against the project root and the parent
directory is created automatically.

## Starter scaffold

`qf new demo` generates a CRUD "items" module with:
- declarative tables/relations/permissions (`qf/db/`)
- widget dashboard (`pages/home_dashboard.yaml`)
- list + create/edit forms (`pages/items.yaml`)
- a smoke test (`tests/test_smoke.py`) that runs with an isolated temp DB

## Versioning

QF uses semver. Current package version: `1.1.0` (see `CHANGELOG.md`).
