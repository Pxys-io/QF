# QF CLI

The `qf` CLI ships with the QF/HealthOS package and provides project scaffolding, validation, local dev, tests, packaging, and deployment helpers.

## Install

```bash
pip install -e .
qf --help
```

The console script is `qf` (entrypoint `hms.cli:main`).

## Quick start

```bash
qf new demo --template starter
cd demo
qf validate
qf test
qf dev
```

`qf test` resets an isolated temp SQLite database, seeds baseline data, and runs the project tests.

## Commands

- `qf new <name> [--template starter|warehouse_erp]` — scaffold a new project.
- `qf init [--template ...]` — initialize a project in the current directory.
- `qf validate` — validate YAML/DSL/refs/build (pages, queries, commands, manifest).
- `qf lint` — lint project definitions (validation + hygiene warnings).
- `qf fmt [--check]` — format YAML files.
- `qf test [--database-url ...] [--path tests/smoke_test.py]` — run project tests against temp SQLite.
- `qf dev [--host 127.0.0.1 --port 5000]` — run local dev server.
- `qf build|export [--format gztar|zip]` — export a project bundle.
- `qf pack list|install <file>` — list/install QF packs.
- `qf db reset|migrate|status` — schema reset/migrate/status.
- `qf deploy [--adapter docker|gunicorn|command]` — deployment adapter output.
- `qf doctor` — environment/project checks.

## JSON output and exit codes

Commands support `--json` for CI-friendly output. Exit codes: `0` success, `1` failure, `2` usage/config error.

```bash
qf validate --json
qf doctor --json
```

## Project layout

```text
my-app/
  qf.project.yaml
  qf/
    app.yaml
    navigation.yaml
    db/
      manifest.yaml
      tables/*.yaml
      relations/*.yaml
      permissions/*.yaml
  pages/
    _global.yaml
    _shared.yaml
    home_dashboard.yaml
    *.yaml
  tests/
    smoke_test.py
```

## Config

`qf.project.yaml` controls project paths, database URL, packs, seed profile, and deploy adapter settings. Environment variables (`QF_APP_DIR`, `QF_DB_DIR`, `QF_PAGES_DIR`, `DATABASE_URL`) override runtime paths.

## Versioning

Package version is tracked in `hms/_version.py` and `pyproject.toml`; releases are documented in `CHANGELOG.md` (SemVer).
