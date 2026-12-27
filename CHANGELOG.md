# Changelog

All notable changes to QF are documented in this file. The project follows
[Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`).

## [1.1.0] — 2026-12-27

### Added

- Standalone `qf` console command (`hms.cli`) with `new`/`init`, `dev`,
  `validate`, `lint`, `fmt`, `test`, `build`, `export`, `pack list`,
  `pack install`, `db reset|migrate|status`, `deploy`, `doctor` and
  `generate module`.
- `qf.project.yaml` project configuration with environment profiles and
  project-local SQLite path resolution.
- Scaffold templates for the `starter` CRUD ERP project and `warehouse_erp`.
- `qf pack list` reports bundled runtime packs (`packs/<name>`) and project
  enablement; `qf pack install` enables a runtime pack in `qf.project.yaml`
  without vendoring a project-local copy.
- Project verifier that runs the real QF validators (`qf_db`, `qf_schema`,
  `qf_crud`, `qf_rules`, `qf_services`, pages, services and declarative
  model references) before any build/deploy command.
- Wheel packaging for runtime assets, packs, page/schema definitions and
  examples so `pip install .` produces a runnable standalone package.
- `tests/qf_cli.py` CLI regression coverage and a Page Studio regression for
  boolean `search: true` view options.
- `CHANGELOG.md` and CLI documentation in `README.md` and
  `docs/qf-erp-guide.md`.

### Fixed

- Fresh scaffold databases resolve their SQLite URL against the project
  directory and create the `instance/` directory, so `qf db reset`,
  `qf db migrate`, `qf db status` and `qf dev` work on a new project.
- Starter CRUD edit/update uses QF `operation: update` + `lookup` + `fields`
  and a `single` query with `rows:`; the generated smoke test covers
  create, list, dashboard, edit prefill and update without duplicate rows.
- Boolean `search: true` views render safely in both the QF list template and
  the Page Studio builder template.
- `qf dev --no-migrate` no longer auto-migrates; `qf doctor` reports a missing
  project `instance/` directory instead of creating it.
- Malformed YAML/rules and failed migrations are reported as structured,
  non-zero validation/database errors; `qf pack list` rejects malformed project
  configs and discovers only loadable runtime packs.

## [1.0.0] — 2026-12-01

- Initial HealthOS/Qrokflow release bundled as the reference application.
