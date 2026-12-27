# Page definitions (legacy location)

This directory is **not** the source of truth for QF page definitions.

Page YAML files are pack-owned and loaded from:

- `packs/<pack>/pages/*.yaml` for each enabled pack in `QF_PACKS` order
  (default: `core_platform,healthcare`).

Loader precedence (highest to lowest):

1. `QF_PAGES_DIR` env var (comma/`os.pathsep` separated). When set, it is the
   only page source (used by standalone projects/examples).
2. Pack page directories in `QF_PACKS` order (`packs/<name>/pages`).
3. This legacy directory, only as a fallback when no pack page directories
   exist and it contains YAML files.

Duplicate page basenames across configured directories are an error. Shared
runtime fragments (`_*.yaml`) follow the same rules.

Navigation follows the same pack boundary: `packs/<name>/navigation.yaml`
fragments are merged in `QF_PACKS` order (System/Settings groups are kept last).
Standalone projects that set `QF_APP_DIR`/`QF_DB_DIR` use their own
`qf/navigation.yaml` instead.
