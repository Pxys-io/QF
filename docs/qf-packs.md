# QF packs — installable modules, dependencies and registry

QF packs turn verticals and starter applications into versioned, installable
modules. A pack is a directory with a `pack.yaml` manifest plus its QF assets.
Installing a pack into a project materialises its tables, permissions, pages,
queries, commands and services, applies its schema migrations and seeds, and
records the exact pack set in `qf/packs.lock.yaml`.

The engine lives in `hms/services/qf_packs.py`; the CLI is exposed through
`manage.py pack-*` and the standalone QF Builder has a project-scoped **Packs**
tab.

## 1. Manifest — `pack.yaml`

```yaml
name: warehouse_erp                 # required; [a-z][a-z0-9_-]*, never "." or ".."
version: 1.0.0                      # required semver
description: Inventory and fulfilment starter
qf: ">=1.0.0 <2.0.0"                # QF compatibility constraint (aliases: compat, requires_qf)
dependencies:                       # mapping name -> version constraint
  core_platform: ">=1.0.0 <2.0.0"

# All paths are relative to the pack root and must stay inside it.
tables:     [qf/db/tables/warehouse.yaml]
relations:  [qf/db/relations/warehouse.yaml]
migrations: [qf/db/migrations/0001-warehouse-pack-init.yaml]
permissions:
  - qf/db/permissions/warehouse_crud.yaml
  - qf/db/permissions/warehouse_rules.yaml
pages:      [pages]                 # page YAML files and/or directories of YAML
queries:    [pages/_global.yaml]    # files and/or inline mapping
commands:   [pages/_global.yaml]
services:   [qf/services]
seeds:      [qf/seeds/warehouse.yaml]
connectors: [connectors, models.py, permissions.py, services]  # Python support
assets:     []
navigation: qf/navigation.yaml      # optional sidebar groups/items to merge
uninstall:
  data: refuse                      # refuse | keep | drop
```

Directory entries are expanded to sorted `*.yaml` files for YAML assets and
kept as trees for `connectors`/`assets`. Inline `queries`, `commands` and
`services` mappings are also accepted and materialised as global fragments.
`seeds` entries may be YAML seed files (`table`, `rows`, `key`) or registered
seeder names (`rcm`, `medications`, …).

`validate()` rejects invalid names/versions/constraints, duplicate YAML keys,
missing files, path traversal (`..`, absolute paths, backslashes) and symlinks
in the pack tree. `load_manifest_file()` only reads `pack.yaml` at the given
pack root; it never searches recursively. `discover_packs(root)` walks every
immediate child pack (and `<name>/<version>/pack.yaml` registry layouts) and
returns all pack names sorted.

## 2. Example packs

| Pack | Location | Notes |
|---|---|---|
| `core_platform` | `packs/core_platform` | 26 platform tables/relations, filtered permissions and platform Python models/services/connectors |
| `healthcare` | `packs/healthcare` | Depends on `core_platform`; 57 healthcare tables, 44 pages, 114 services, 6 migrations and healthcare connectors |
| `warehouse_erp` | `examples/warehouse_erp` | Depends on `core_platform`; 11 warehouse tables, 8 pages, navigation, one migration and starter seeds; no Python connector |

Compatibility: the repository's existing HealthOS layout (`qf/db`,
`hms/pages/definitions`, `packs/healthcare` connectors) is unchanged, so all
existing HealthOS and warehouse tests keep passing. The manifests are
self-contained pack projections of those assets: installing `packs/healthcare`
into a fresh project produces the same 83 tables and 114 declarative services,
while installing `examples/warehouse_erp` produces 37 tables (26 core + 11
warehouse), 8 warehouse pages, navigation and seeded item categories.

## 3. Install / upgrade / remove

```bash
# fresh project is scaffolded automatically if --root has no qf/ project yet
.venv/bin/python manage.py pack-install examples/warehouse_erp --root /tmp/demo

.venv/bin/python manage.py pack-install https://example.org/warehouse_erp.zip --root /tmp/demo
.venv/bin/python manage.py pack-install healthcare --registry packs --root /tmp/demo
.venv/bin/python manage.py pack-list --root /tmp/demo
.venv/bin/python manage.py pack-validate packs/healthcare
.venv/bin/python manage.py pack-validate --root /tmp/demo
.venv/bin/python manage.py pack-lock --root /tmp/demo
.venv/bin/python manage.py pack-upgrade warehouse_erp --root /tmp/demo --version ">=1.1.0"
.venv/bin/python manage.py pack-disable warehouse_erp --root /tmp/demo
.venv/bin/python manage.py pack-enable warehouse_erp --root /tmp/demo
.venv/bin/python manage.py pack-uninstall warehouse_erp --root /tmp/demo --keep-data
.venv/bin/python manage.py pack-export warehouse_erp --root /tmp/demo -o warehouse_erp.zip
.venv/bin/python manage.py pack-import warehouse_erp.zip --root /tmp/other
.venv/bin/python manage.py pack-registry-list --registry packs
```

Every mutating operation is transactional: files, permissions, navigation,
manifest, installed pack directories, lockfile and SQLite database are
snapshotted and restored on failure. Incompatible dependencies, invalid
manifests, missing files, failed migrations/seeds and dependency cycles fail
before leaving partial state.

### Dependency resolution

The resolver reads installed packs (fixed versions) plus the target pack and
all configured registries (`--registry`, `QF_PACK_REGISTRY`, project `registry/`,
repo `packs/`, repo `examples/` and the target's sibling directory). It solves
semver constraints (`>= <= > < == != ^ ~ * ||`, comma/space AND) deterministically,
selecting the highest satisfying version, and checks the pack's QF compatibility
constraint. Conflicts report every requirement and requester, e.g.:

```text
Cannot resolve pack dependencies for gamma@1.0.0:
  - alpha: requires >=2.0.0 (from gamma@1.0.0); available: 1.0.0
```

Installed packs are never silently upgraded as a side effect of installing
another pack; dependent constraints block upgrades/uninstalls until the
dependent is removed or upgraded.

### Upgrade, migrations and seeds

Pack migrations keep their own immutable history and are applied with
namespaced ledger ids (`0001-<pack>-<slug>`, `0002-<pack>-<slug>`, …). Editing
an already-installed migration fails; add a new migration instead. Seeds are
idempotent (`key` upsert-insert, skipping existing rows) and are re-applied
safely on `enable`/project `seed`.

### Safe disable, uninstall and data policy

* `disable_pack` removes the pack's pages, global fragments, services and
  navigation additions (restoring any project page it replaced) while keeping
  tables/data and the installed pack directory. `enable_pack` restores them and
  re-applies pending migrations/seeds.
* Uninstall refuses if another installed pack depends on it, if project pages/
  services/navigation, table foreign keys or relations still reference its
  pages/models/tables, or if any owned table still has rows unless the pack's
  `uninstall.data` policy is `keep` or the caller passes `keep_data`/`keep-data`.
* `keep_data` removes the pack specs/files/lock entry but preserves database
  tables and rows. `drop_data`/`--drop-data` explicitly drops owned tables and
  their rows; with no data present, tables are dropped as part of removal.

## 4. Lockfile and reproducibility

`qf/packs.lock.yaml` is deterministic: sorted packs, sorted keys and content
checksums (`sha256` over relative file names + bytes, excluding cache/db/signature
files). Each entry records version, checksum, source, enabled state, dependencies,
QF constraint, declared tables/relations/pages/queries/commands/services,
materialised ownership metadata, migration mapping and uninstall policy.

`pack-lock` rebuilds from installed pack manifests while preserving existing
entries whose directories are temporarily absent; it never drops entries or
leaves a null checksum. `pack-list` reports all installed packs, enabled state,
checksum and path.

## 5. Packaging, registry and signing

`export_pack(source, output=None, fmt='zip'|'tar'|'tar.gz', signing_key=None)`
creates a byte-deterministic archive containing every regular pack file
(excluding caches and databases). `unpack_pack(source, target)` validates every
member before extraction: absolute paths, `..`, backslashes, symlinks, hard links,
devices/fifos, duplicates, oversized archives and partial extraction are rejected;
extraction is staged so a failed archive leaves the target untouched. Optional
HMAC-SHA256 signing writes `qf-pack.signature` (checksum + signature) and
verifies it when the key is supplied.

Registries implement `candidates(name)`, `list_packs()` and `resolve(name,
constraint)`:

* `LocalDirectoryRegistry(path)` — pack directories or `<name>/<version>` layout;
* `UrlRegistry(base_url)` — `index.json` listing archive URLs (HTTP/HTTPS/file);
* `GitHubReleaseRegistry('owner/repo')` — release assets named
  `<pack>-<version>.zip|tar.gz|tar`;
* `CompositeRegistry([...])` — combines adapters, highest version wins.

Direct archive URLs are also accepted as install sources; no hosted marketplace
or SaaS dependency is required.

## 6. Builder UI

Open a project in the standalone builder and choose **Packs** (also linked from
the project overview). The panel lists installed packs and registry packs,
shows dependencies/checksums/validation, and provides working forms for install
(local path/URL, version constraint, registry, apply toggle), import archive,
upgrade, disable/enable, uninstall (with keep/drop data and confirmation),
validate, recompute lockfile, export download and lockfile preview. All routes
are under `/builder/<slug>/packs/*`, require `manage_system`, and carry CSRF
tokens like the rest of the builder.

## 7. Python API

`hms.services.qf_packs` exposes `load_manifest_file`, `validate`,
`validate_pack`, `discover_packs`, `pack_checksum`, `export_pack`,
`unpack_pack`, `install_pack`, `upgrade_pack`, `uninstall_pack`,
`disable_pack`, `enable_pack`, `resolve_dependencies`, `lock_project`,
`read_lockfile`, `write_lockfile`, `list_installed_packs`,
`apply_installed_seeds`, `validate_installed_project` and the registry adapters.
