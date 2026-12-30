# Changelog

## 1.1.0 (2026-12-29)

- Add `qf` CLI (`qf_cli`) with project scaffolding, validation, dev/test/db/build/doctor commands.
- Add starter project template (widget dashboard + CRUD list/form + smoke test).
- Package `qf` console script via `pyproject.toml`; include package data for CLI templates, packs, and app assets.
- Make CLI DB paths resolve relative to project root and create instance directories automatically.
- Add CLI docs (`docs/qf-cli.md`) and CLI tests (`tests/qf_cli.py`).
