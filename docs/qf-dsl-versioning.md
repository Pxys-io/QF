# QF DSL versioning, compatibility and upgrade policy

This document defines the versioning contract for declarative QF specs
(pages, queries, commands, widgets, tables, permissions, services).

Schema/data migrations are handled by `qf_migrations.py` / `manage.py schema-*`.
This policy covers **DSL syntax evolution** only.

## Current version table

| Spec kind | Current version | Supported (N/N-1) | Removed | Upgrade command |
|---|---:|---|---|---|
| page | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir>` |
| query | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind query` |
| command | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind command` |
| widget | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind widget` |
| table | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind table` |
| permission | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind permission` |
| service | 1.1 | 1.1, 1.0 | none | `python manage.py qf-upgrade --path <file-or-dir> --spec-kind service` |

`spec_version` is the DSL schema version. Missing `spec_version` is treated as
legacy `1.0` for compatibility and is reported as a deprecation.

## Compatibility policy (N/N-1)

- **Current (N)**: fully supported.
- **Previous (N-1)**: accepted for compatibility, emits deprecation diagnostics.
- **Older than N-1**: rejected with an upgrade diagnostic; run `qf-upgrade`.
- **Newer than runtime**: rejected (upgrade QF runtime).

Default validation mode reports deprecations as warnings. Strict mode
(`--strict` / `qf validate --strict`) fails on deprecated syntax so CI can
enforce clean specs.

## Deprecation diagnostics

Every deprecation diagnostic includes:

- stable code (`QF-DSL-...`)
- level (`warning` or `error` in strict mode)
- source file and logical key path (and line when available)
- replacement guidance
- removal schedule
- tracking issue link

Example:

```text
WARNING QF-DSL-010 demo.yaml (views.items.list.type): View 'items.list' uses deprecated type "table"; use "list".
Replacement: Rename view type "table" to "list". Removal: 2.0. Issue: https://github.com/Pxys-io/QF/issues/54.
```

## Upgrade tool

```bash
# Dry-run (no writes) with diff/report
python manage.py qf-upgrade --path hms/pages/definitions --dry-run

# Apply upgrades (atomic write, .bak backup by default)
python manage.py qf-upgrade --path hms/pages/definitions

# Validate (CI gate)
python manage.py qf-validate --path hms/pages/definitions --strict
```

Properties:

- deterministic transforms
- idempotent (second run reports no changes)
- dry-run diff/report
- atomic write with optional `.bak` backup
- preserves unknown keys
- format preserved where feasible (structured YAML round-trip)

## Migration registry (page 1.0 -> 1.1)

| Code / change | Before | After |
|---|---|---|
| `QF-DSL-001/002` | missing or `spec_version: "1.0"` | `spec_version: "1.1"` |
| `QF-DSL-013` | `specVersion: ...` | `spec_version: ...` |
| `QF-DSL-010` | view `type: table` | view `type: list` |
| `QF-DSL-011` | view `query_name: ...` | view `query: ...` |
| `QF-DSL-012` | action `command_name: ...` | action `command: ...` |

## Migration guide template

When adding a DSL deprecation/migration:

1. Add a diagnostic in `hms/services/qf_dsl_upgrade.py` with code, message,
   replacement, issue, removal version, and location.
2. Add a deterministic migration function `(from, to)` in the spec-kind
   registry. Preserve unknown keys.
3. Add/refresh fixtures under `tests/fixtures/qf_dsl/` for the historical spec
   version.
4. Add assertions in `tests/qf_dsl_upgrade.py`: diagnostic, strict failure,
   dry-run diff, apply, idempotence, upgraded spec validates cleanly.
5. Run `python manage.py qf-upgrade --path <app> --dry-run` and review diff.
6. Update this document's version table and migration table.
7. Only remove syntax after the removal version and after N/N-1 window passes.

## Builder / validation surfaces

- `validate_page(..., strict=True/False, source=...)` returns diagnostics and
  fails on strict deprecations.
- Builder page/project validation includes `diagnostics` and `warnings` in its
  result payload.
- `manage.py qf-validate --strict` is the CI-friendly gate.
