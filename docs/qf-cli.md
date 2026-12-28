# QF CLI

The `qf` CLI makes a QF project installable and reproducible.

## Install

```bash
pip install -e .
qf --help
qf --version
```

## Create and run a project

```bash
qf new demo
cd demo
qf validate
qf db reset
qf dev
```

`qf new` scaffolds a starter project with:
- `qf.project.yaml` (project config + profiles)
- `qf/` (app identity, navigation, DB schema/permissions)
- `pages/` (dashboard + CRUD list/form)
- `tests/test_smoke.py`
- `instance/` (local SQLite DB location)

The generated `database.url` is an absolute SQLite path so it works from fresh checkouts regardless of Flask instance path.

## Commands

- `qf init [path]` — initialize a project in a directory
- `qf new <path>` — create a new project (`--template starter|warehouse_erp|healthcare`)
- `qf dev` — run development server (`--host`, `--port`, `--debug`)
- `qf validate` — validate project config, YAML, schema and page definitions
- `qf lint` — lint project YAML files
- `qf fmt` — format project YAML files (`--check`)
- `qf test` — run project tests (`--runner auto|pytest|unittest`)
- `qf build` / `qf export` — build a project bundle archive
- `qf db reset|migrate|status` — schema operations on the project DB
- `qf pack list|install` — list/install QF packs into project config
- `qf deploy` — adapter-driven deploy (`command` or `docker`, `--dry-run`)
- `qf doctor` — environment/project checks

## JSON output / CI

All commands accept `--json` and return machine-readable output with a non-zero exit code on failure.

```bash
qf --json validate
qf --json db reset
qf --json test
```

## Project config

`qf.project.yaml`:

```yaml
version: 1
name: demo
template: starter
runtime:
  app_dir: qf
  pages_dir: pages
  db_dir: qf/db
  packs: [core_platform]
  seed_profile: starter
database:
  url: sqlite:////absolute/path/to/instance/app.db
profiles:
  development:
    database_url: sqlite:////absolute/path/to/instance/app.db
  test:
    database_url: sqlite:////absolute/path/to/instance/test.db
```

Relative SQLite URLs are normalized to absolute project paths by the CLI to avoid Flask instance-path surprises.

## Release

Package version follows semver in `pyproject.toml` (`project.version`) and `hms/cli.py` (`VERSION`).
