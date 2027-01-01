# QF documentation

QF (“Qflow”) is a declarative, metadata-driven low-code application DSL and runtime platform. You describe screens, data, permissions, business services, jobs, APIs, widgets and integrations in YAML; the Python runtime interprets the definitions. The visual **QF Builder** (`/builder`) edits the same YAML through structured forms and full-YAML modes.

## Start here

| Guide | What it covers |
|---|---|
| [Getting started](getting-started.md) | Install, run the reference app, run tests, open the builder |
| [Architecture](architecture.md) | Runtime layers, request flow, module boundaries, pack model |
| [Language overview](language/overview.md) | Every YAML file type and how they fit together |
| [Pages, views & fields](language/pages-views-fields.md) | Page shells, tabs/subtabs, 17 view types, 21 field types |
| [Widgets](language/widgets.md) | Metric/list/chart/detail/quick-action/custom/search widgets |
| [Queries & expressions](language/queries-expressions.md) | 14 query modes, filters, catalogs, safe expressions, formatters |
| [Commands & services](language/commands-services.md) | Command operations, step engine, service bridge |
| [Sequences & offline IDs](language/sequences.md) | Format rules, random/sequential/date tokens, idempotent offline allocation |
| [Database, migrations & versioning](language/database-migrations.md) | `qf/db` tables/relations, migration ledger, checksums, backfills |
| [Permissions & access](language/permissions-access.md) | CRUD/row/field rules, record scopes, sharing, delegation |
| [Platform features](language/platform-features.md) | i18n/RTL, global search, reporting/jobs, metering, generated API, packs, Bend |
| [Builder](builder.md) | Standalone QF Builder and Page Studio |
| [Operations](operations.md) | Configuration, deployment, backup, testing, security |
| [CLI reference](reference/cli.md) | `manage.py` commands |
| [Glossary](reference/glossary.md) | Terms and file map |

## Task-oriented guides

- [Build an ERP module with QF](qf-erp-guide.md) — tables, relations, permissions, pages, widgets, commands, services and the warehouse ERP example
- [Metering reference](reference/metering.md) — plans, usage events, quotas, billing hooks
- [Platform gap backlog](PLATFORM_GAPS.md) — open FOCUS issues and execution waves

## Reference project

The repository includes the **HealthOS HMS** reference application (`hms/`, `qf/`, `packs/healthcare/`) plus runnable examples:

- `examples/warehouse_erp/` — widget-driven warehouse ERP project
- `projects/oncoengine/` — oncology EMR reference project

## Language at a glance

```text
app.yaml / navigation.yaml / plans.yaml / locales/
pages/*.yaml  ── tabs → views → fields/columns/widgets
                    │
                    ├── actions ──→ commands (write)
                    └── queries (read)
qf/services/*.yaml ── multi-step services / connector bridges
qf/db/            ── tables, relations, migrations, permissions
qf/bend/          ── pure Bend domain laws + executable proofs
```

## Open source

QF is open source under the [MIT License](../LICENSE). See [CONTRIBUTING.md](../CONTRIBUTING.md) for development workflow and [SECURITY.md](../SECURITY.md) for vulnerability reporting.
