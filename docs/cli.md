# QF CLI

The `qf` command ships with the `qf` Python package (`pip install -e .`).

## Install

```bash
pip install -e .
qf --help
qf --version
```

## Quick start

```bash
qf new demo
cd demo
qf doctor
qf validate
qf db reset
qf test
qf dev
```

`qf new` scaffolds a starter project with a widget dashboard + CRUD list/form.
The generated smoke test uses an isolated temp SQLite DB.

## Commands

- `qf new <name> [dir] [--template starter|warehouse_erp|healthcare]` — scaffold a new project.
- `qf init [name] [--directory .]` — initialize a project in a directory.
- `qf validate [path] [--json]` — validate YAML/DSL/refs/build.
- `qf lint [path] [--json]` — lint YAML files (syntax, tabs, trailing whitespace).
- `qf fmt [path] [--json]` — format YAML files (trim trailing whitespace, final newline).
- `qf test [path] [--json]` — run project tests (unittest discovery in `tests/`).
- `qf db reset|migrate|status|init|sync [path]` — DB lifecycle.
- `qf dev [path] [--host 127.0.0.1 --port 5000]` — run local dev server.
- `qf build [path] [-o dist]` / `qf export` — export a `.qfapp.tar.gz` bundle.
- `qf pack list|install <name> [--path project]` — list/install packs.
- `qf deploy [path] [--adapter docker|generic|render]` — prepare deploy adapter/config.
- `qf doctor [path] [--json]` — environment/project diagnostics.

All commands support `--json` where noted and use non-zero exit codes on failure.

## Project layout

```text
myapp/
  qf.project.yaml      # project config (name, version, database_url, env)
  app.py               # local entrypoint (resolves relative sqlite paths)
  qf/
    app.yaml
    navigation.yaml
    db/manifest.yaml
    db/tables/*.yaml
    db/permissions/*.yaml
  pages/
    _global.yaml
    _shared.yaml
    *.yaml
  tests/
    test_smoke.py
```

## Database URLs

Relative SQLite URLs in `qf.project.yaml` (for example `sqlite:///instance/app.db`)
are resolved against the project root by the CLI and by the generated `app.py`.
The `instance/` directory is created automatically.

## Versioning

QF uses semver. Current package version: `1.1.0`.
