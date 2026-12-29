# __QF_TITLE__

A Qrokflow (QF) starter app scaffolded by `qf new`.

## Quick start

```bash
# from this project directory
qf validate
qf db reset
qf dev
# open http://127.0.0.1:5000  (admin / admin123)
```

## Useful commands

```bash
qf doctor          # check environment and project
qf validate        # validate YAML/DSL/schema refs
qf test            # run project smoke tests (isolated temp DB)
qf db reset        # recreate DB schema + seed admin
qf db migrate      # apply pending migrations
qf db status       # show migration status
qf build           # export a distributable bundle
```

## Project layout

- `qf.project.yaml` — project config
- `qf/app.yaml` — app identity/branding
- `qf/navigation.yaml` — sidebar navigation
- `qf/db/` — declarative tables, relations, permissions
- `pages/` — QF pages (views, widgets, queries, commands)
- `tests/` — project tests
