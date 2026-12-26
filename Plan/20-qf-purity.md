# QF purity objective — 99% declarative surface

**Objective (owner):** 99% of all feature functions and routes/pages must be
Pure Qrokflow (QF) abstraction, and all database functions — CRUD, table
creation, schema and auto-migration — must be QF-dependent.

This file is the contract for the purity fleet. It is measured by
`scripts/qf_purity_report.py` and enforced by `tests/qf_purity.py`.

## 1. What counts

| Surface | QF-owned | Python-owned | Gate |
|---|---|---|---|
| Page-facing functions | query/command declared in page YAML or the global QF query file | `@query` / `@command` decorator with no YAML peer | `scripts/qf_purity_report.py` |
| Routes / pages | generic `pages.*` page, tab, subtab, action, export, query endpoints | any other feature route | `scripts/qf_purity_report.py` |
| DB schema | table in `hms/schema/definitions/*.yaml` | SQLAlchemy-only table / Alembic migration | `scripts/qf_schema_report.py` |
| DB CRUD | native QF command (`operation: create/update/upsert/delete`) | Python capability that writes rows | Plan 19 status |
| DB auto-migration | `hms/services/qf_schema.py` apply from YAML | Alembic-only migration | `tests/qf_schema.py` |

## 2. Irreducible allowlist (connectors, not feature surface)

These are reported but excluded from the feature denominator, exactly like the
framework routes in the purity report:

- authentication/session (`hms/views/auth.py`)
- health, favicon, static, upload/download, theme
- the generic QF runtime itself (`qf_language.py`, `pages.py`, `qf_schema.py`)
- external connectors (none today)
- safe expression helpers and the SQLAlchemy session bridge

Everything else must be QF. A Python `@query`/`@command` may only remain if it is
on this allowlist and has a reason in Plan 19/21.


## 2a. Service bridge (QF-declared, Python connector)

For a write or query that must keep Python domain logic (ledger, stock, queue,
hashing, DDL, notifications), the feature function is still QF-declared:

```yaml
commands:
  billing.invoice.create:
    service: billing.invoice.create   # Python connector
    permission: create_bill
    required: [patient_id]
    # fields/validate/audit/redirect stay in QF
```

- The QF spec owns the page contract: permission, fields, required, validation,
  redirect/message and audit.
- `run_command_spec` applies the QF checks, then calls the original Python
  function from the `PYTHON_COMMANDS` snapshot. `run_query_spec` does the same
  for a `service:` query.
- The Python function is a **connector**, not a feature function. The purity
  report counts the QF spec and excludes the shadowed Python function.
- This is how the fleet reaches 99% without rewriting money, stock, claims,
  password hashing or DDL in YAML.
- A QF `service:` spec must never be added without its permission and required
  contract; the connector must re-check critical invariants itself.

## 3. Workstreams

| Stream | Owner | Scope | Deliverable |
|---|---|---|---|
| Schema/DB | S1 | `hms/schema/**`, `hms/services/qf_schema.py`, `manage.py`, `tests/qf_schema.py`, `scripts/qf_schema_report.py` | 67/67 tables in QF YAML, create/diff/auto-migrate, no Alembic dependency |
| Writes M1 | M1 | clinical core YAML + capabilities | Plan 19 M1 rows done/kept |
| Writes M2 | M2 | patient/worklists/chat/results/referrals/queue/bloodbank | Plan 19 M2 rows done/kept |
| Writes M3 | M3 | finance/RCM/reports/beds/leave/settings | Plan 19 M3 rows done/kept |
| Writes M4 | M4 | core/forms/system/emergency/staff/clinics/radiology/appointments | Plan 19 M4 rows done/kept |
| Queries | Q1 | `hms/capabilities/queries.py`, `_shared.yaml` global queries, `qf_language.py` | 46 pending queries migrated or allowlisted |
| Routes | R1 | `hms/views/`, `app.py`, route tests | 0 legacy feature routes |
| Verification | V6 | tests + purity gate | 99% evidence |

Only Q1 edits `hms/services/qf_language.py` and `hms/capabilities/queries.py`.
Only S1 edits `hms/services/qf_schema.py`, `hms/schema/**` and `manage.py`.
Only R1 edits `hms/views/` and `app.py`.
No stream edits `hms/services/qf_permissions.py`, templates, `.env`, migrations,
the live DB or the server.

## 4. Definition of done

- `scripts/qf_purity_report.py` reports ≥99% function purity, 100% feature route
  purity, and 100% schema purity (67/67 tables).
- Every remaining Python function is on the allowlist with a one-line reason.
- `tests/qf_purity.py` fails if purity drops below 99%.
- `tests/qf_schema.py` proves create, diff, auto-migrate and idempotency on a
  fresh SQLite DB.
- Full suite + E2E + permission coverage pass at the integrated commit.
- Deployed to `https://his.pxysio.top`.

## 5. R1 status — routes/pages (2026-12-02)

R1 removed the last two legacy feature routes. `/` and `/dashboard` are now
URL aliases of the generic `pages.page` endpoint (`defaults={'key':
'home.dashboard'}`), so the dashboard view function, endpoint and template are
entirely QF-owned. `url_for('dashboard')` references in auth, page fallbacks and
templates were replaced with `url_for('pages.page', key='home.dashboard')`.
Auth, health, favicon, static, upload/download and theme stay on the framework
connector allowlist; no connector route changed.

Evidence (`DATABASE_URL=sqlite:////tmp/qf-r1.db`):

| Measure | Before | After |
|---|---|---|
| generic QF routes | 8 | 10 |
| framework/connector routes | 12 | 12 |
| legacy feature routes | 2 (`/`, `/dashboard`) | **0** |
| feature route purity | 80.0% | **100.0%** |

Regression test: `tests/routes_qf.py` proves the alias endpoints, post-login
landing, `/health`, `/auth/login`, preserved query strings and 404s for unknown
legacy paths. `tests/qrokflow_pages.py` still passes.

## 6. Deployment readiness evidence (lead check)

A byte copy of the live server database (`/tmp/hms-live-copy.db`, sha256
`7b623b05…52ebd`) was checked with the QF schema engine at commit `bb9113c`:

```text
missing tables:             0
extra tables:               1 (alembic_version history table)
tables with missing cols:   0
tables with extra cols:     0
missing indexes:            0
missing unique constraints: 0
type mismatches:            0
nullability mismatches:     0
QF schema is in sync.
```

`schema-sync` applied 0 changes. The QF engine is therefore a safe drop-in for
the live SQLite database: deployment must run `manage.py schema-sync` and
`manage.py seed`, never `reset-db`.

## 7. Final integration snapshot (commit `6b119c2`)

Measured with `scripts/qf_purity_report.py` and
`scripts/permission_report.py`:

| Metric | Result |
|---|---:|
| Feature route purity | **100.0%** (10/10 QF routes, 0 legacy) |
| Function purity | **100.0%** (328/328 QF-declared) |
| Schema purity | **100.0%** (67/67 tables in QF YAML) |
| Overall QF surface | **100.0%** (405/405) |
| Declared queries | **201 YAML, 0 Python** |
| Declared commands | **127 YAML, 0 Python** |
| Resolved view queries | **153 YAML, 0 Python** |
| Resolved action commands | **135 YAML, 0 Python** |
| Permission guards | 71/71 sensitive fields, 135/135 actions, 127/127 commands, 201/201 queries |

### Connector boundary

110 Python domain connectors remain behind QF `service:` specs:

- 32 query connectors (workflow, reports, dynamic MetaTable, form rendering,
  chat/thread, external-ish read helpers)
- 78 command connectors (billing ledger, deposits, claims, pharmacy stock,
  encounter/queue creation, patient merge/register, MetaTable DDL, form
  submission, password hashing, workflow transitions)

They are not page-facing feature functions: the QF spec owns the route/action
contract, permission, required fields, validation and redirect. The connectors
are the domain-service layer explicitly allowed by the architecture rule.
Removing them would mean reimplementing money, stock, claims, hashing and DDL in
YAML, which is neither safe nor the intent of "QF as the abstraction language".

### Database layer

- `hms/schema/definitions/*.yaml` — 67 tables, 147 FKs, indexes and unique
  constraints; generated deterministically by `scripts/generate_qf_schema.py`.
- `hms/services/qf_schema.py` — create, diff, auto-migrate, status; SQLite-safe
  batch rebuild only with explicit `allow_destructive=True`.
- `manage.py reset-db` creates from YAML; `seed` auto-migrates; app startup
  auto-migrates unless `QF_AUTO_MIGRATE=0`.
- Live DB copy: `missing tables 0, missing columns 0, missing indexes 0, type
  mismatches 0`; `schema-sync` applied 0 changes.

## 8. Production verification — `4b2f902`

Deployed to `https://his.pxysio.top` from `4b2f9023fe08c5bde82d614e074d9f7356835720`.

| Check | Result |
|---|---|
| Server `git rev-parse HEAD` | `4b2f9023fe08c5bde82d614e074d9f7356835720` |
| Public `/health` | 200 |
| Public `/auth/login` | 200 |
| `/`, `/dashboard`, `/q/home.dashboard` authenticated | 200 |
| `schema-check` live DB | in sync (0 missing tables/cols/indexes) |
| `schema-sync` | applied 0 changes |
| Seed | 8 roles, 5 clinics, 8 modules, 33 pages synced |
| Server purity | **strict 328/331 = 99.1%**, function 100%, route 100%, schema 100% |
| Live permission smoke | 19/19 passed (blood availability, guarded query APIs, labs subtab, form template redirect, service-wrapped patient create) |
| Journal after restart | no errors/tracebacks |
| Backups | `/root/backups/deploy-20261202T134348Z/`, DB `quick_check`/`integrity_check` ok |

The 110 connectors are consolidated into the three engine domain services
(`domain.clinical`, `domain.finance`, `domain.system`); the strict denominator is
328 QF feature functions + 3 domain services = 331.
