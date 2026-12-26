# HoloolHIS — reference reconnaissance

Read-only documentation of the live HoloolHIS tenant at `https://boulaq.docuin.com`
(hospital `Boulaq`), captured 4 Dec 2026 for parity planning of this rewrite.
No record was created, edited or deleted on the reference system.

| File | Contents |
|---|---|
| [`JOURNEYS.md`](JOURNEYS.md) | 29 user journeys: actors, entry URLs, steps, per-field tables, table columns, status vocabulary, UX notes, screenshots |
| [`SITEMAP.md`](SITEMAP.md) | Every discovered URL grouped by module with a one-line purpose |
| [`INVENTORY.md`](INVENTORY.md) | Field names/ids, status enums, table columns, nav labels, data-model hints |
| [`raw/pages.json`](raw/pages.json) | 300 machine-readable page records (forms, tables, links, buttons, tabs, badges, modals) |
| [`screens/`](screens) | 309 full-page WebP screenshots referenced by the journey report |
| [`tools/`](tools) | Playwright capture scripts used to produce the above |

Scale: 28 modules across 3 categories, 300 URLs, 547 forms, 321 tables.

Known gaps (detail in JOURNEYS.md §32): doctor encounter/EMR, patient create/edit,
lab order composer, radiology report editor and admission form body are only
reachable through POST commands; `/lab/enterresults` is denied to the observed
`Training User` role; payment/refund/advance/discharge/transfer screens were
deliberately not exercised because they mutate data.
