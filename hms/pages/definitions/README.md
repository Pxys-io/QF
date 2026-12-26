# Page definitions moved (single source of truth)

HealthOS page YAML definitions are **pack-owned**.

- Core/platform pages: `packs/core_platform/pages/`
- Healthcare pages: `packs/healthcare/pages/`

The runtime loads page directories from enabled packs in `QF_PACKS` order.
Set `QF_PAGES_DIR` only for standalone projects that own their own page tree
(for example `examples/warehouse_erp`, `projects/oncoengine`).

Do not add page YAMLs here. Add them to the owning pack (or a new pack) and
declare the pack in the manifest/environment.
