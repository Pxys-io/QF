# Changelog

All notable changes to this project are documented in this file.

## [1.1.0] - 2026-12-27

### Added
- `qf` console script (`pip install -e .` exposes `qf --help`).
- QF CLI commands: `new`, `init`, `validate`, `lint`, `fmt`, `test`, `dev`, `build`/`export`, `pack list/install`, `db reset/migrate/status`, `deploy`, `doctor`.
- Starter project scaffold (`qf new demo --template starter`) with dashboard widgets, CRUD list/form pages, declarative schema, and a smoke test.
- Warehouse ERP scaffold template option (`--template warehouse_erp`).
- Project config file (`qf.project.yaml`) with environment/profile-friendly settings and deploy adapter config.
- JSON output mode (`--json`) and CI-friendly exit codes for CLI commands.
- Package version metadata (`hms._version.__version__`) and release/changelog documentation.

### Kept
- Existing HealthOS app entrypoints (`app.py`, `manage.py`, `app_builder.py`) remain runnable.
