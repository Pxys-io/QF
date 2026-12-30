# Changelog

## 1.1.0

- Add installable QF package metadata (`pyproject.toml` / `setup.py`) with `qf` console script.
- Add `qf` CLI: `new/init`, `validate`, `lint/fmt`, `test`, `db reset/migrate/status`, `dev`, `build/export`, `pack list/install`, `deploy`, `doctor`.
- Add starter project scaffold (widget dashboard + CRUD list/form + smoke test).
- Resolve relative SQLite URLs against project root; create instance dir automatically.
- Add CLI docs and CLI tests.
