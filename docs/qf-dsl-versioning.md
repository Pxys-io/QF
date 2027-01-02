# QF DSL versioning and upgrade policy

This document defines how Qrokflow DSL definitions evolve without breaking app
authors or isolated agents.

## Contract

- Every QF page definition and page fragment (pages, queries, commands,
  actions, widgets, shared definitions) declares `spec_version` (current:
  `1.1`). Table, permission, service, navigation and app documents are also
  recognised as QF DSL documents and are checked when they declare
  `spec_version` or a deprecated version alias.
- `resolve_document()` defaults missing `spec_version` to `1.1` for runtime
  compatibility, but source files should pin `spec_version` explicitly.
- Supported window: **N/N-1** (`1.0`, `1.1` today). Older known versions are
  upgradeable; unsupported/unknown versions are reported.

## Deprecations

Deprecations are registered in `hms/services/qf_dsl_upgrade.py` (`DEPRECATIONS`).
Each diagnostic includes:

- code
- source path + line + location
- message
- replacement guidance
- tracking issue
- removal version

Current registry:

| Code | Deprecated in | Removal | Replacement | Issue |
|---|---:|---:|---|---|
| DSL001 | 1.1 | 2.0 | Rename top-level `spec` to `spec_version`. | QF-DSL-001 |
| DSL002 | 1.1 | 2.0 | Rename top-level `dsl_version` to `spec_version`. | QF-DSL-002 |

## Validation

```bash
python manage.py qf-validate
python manage.py qf-validate --strict --path hms/pages/definitions
```

- Default mode: deprecations/compatibility findings are warnings; structural
  errors are errors.
- `--strict` (or `QF_DSL_STRICT=1`): escalates deprecation/compatibility warnings
  to errors (CI gate).
- Builder validation (`validate_project` / `validate_page_definition`) validates
  raw page/fragment YAML before `resolve_document` defaults `spec_version`,
  returns deprecation/upgrade diagnostics in `warnings` and `diagnostics`, and
  renders them in the builder validation/designer screens. The same
  `QF_DSL_STRICT=1` switch makes builder validation fail on them.
- Builder page/fragment saves run the upgrade codemods, so legacy version
  aliases are normalized to `spec_version` on write.
- `qf-upgrade` reports `DSL900` parse errors with file/line and exits non-zero
  instead of aborting the tree walk.

## Upgrade / codemods

```bash
python manage.py qf-upgrade --dry-run          # diff/report only
python manage.py qf-upgrade --no-backup        # apply (idempotent)
python manage.py qf-upgrade --path examples/warehouse_erp/pages --path projects/oncoengine/pages
```

Properties:

- deterministic and idempotent
- dry-run diff/report
- atomic write (`.tmp` + replace)
- optional `.bak` backup
- preserves unknown keys; formatting is normalized by YAML round-trip (comments
  may not be preserved)

Codemods live in `CODEMODS` (Python registry) and are covered by
`tests/qf_dsl_upgrade.py` with fixture documents.

## Migration guide template

When adding a DSL change:

1. Add/extend a codemod in `hms/services/qf_dsl_upgrade.py`.
2. Register a deprecation (code/message/replacement/issue/removal) if old syntax remains readable.
3. Add fixture before/after coverage in `tests/qf_dsl_upgrade.py`.
4. Run `qf-upgrade --dry-run` on in-repo apps, then apply.
5. Run `qf-validate --strict` over all page dirs.
6. Update this table and the current version table.

## Current version table

| Spec version | Status | Notes |
|---:|---|---|
| 1.0 | supported (N-1) | Upgradeable to 1.1 by codemod. |
| 1.1 | current (N) | Explicit `spec_version` required by validation policy for page-like docs. |
