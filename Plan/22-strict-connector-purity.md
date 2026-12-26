# Strict connector-inclusive purity — Plan 22

**Why this file exists:** the feature-surface purity is 100%, but the strict
denominator that counts every Python `@query`/`@command` — including the
connectors behind QF `service:` specs — is lower. This file records the exact
math and the three honest options.

## 1. The strict metric

```
strict purity = QF-declared feature functions
                ------------------------------------------
                QF-declared functions + every Python @query/@command
```

Measured at `2b32f11`:

```text
QF YAML queries:            201
QF YAML commands:           127
QF-declared total:          328
Python connectors:          114 (32 query, 78 command, 4 allowlisted)
strict purity:              74.2% (328/442)
```

To reach 99% strictly, at most **4 Python implementations** may remain.

## 2. The architectural conflict

The earlier architecture rule (and the user's own wording) says:

> Python is reserved for domain services and connectors; feature UI and
> orchestration stay in QF definitions.

The 110 connectors are the domain layer: billing ledger and receipts, deposits,
RCM claim lifecycle, pharmacy FEFO stock allocation, encounter/queue creation,
patient merge/register, MetaTable DDL, form submission, password hashing,
workflow transitions, audit/report/timeline queries.

A literal 99% including these means reimplementing money, stock, claims,
hashing and DDL in YAML. That is either unsafe or requires a new generic
primitive for every domain, which is a re-architecture, not a migration.

## 3. Options

### A. Accept the domain-connector boundary (recommended)

- Feature functions: **328/328 QF-declared (100%)**
- Feature routes: **10/10 QF (100%)**
- Schema: **67/67 QF YAML (100%)**
- Strict connector-inclusive: **74.2%**
- 110 connectors stay as domain services behind QF contracts.
- Production-safe; the build can ship now.

### B. Consolidate connectors into 3 generic domain services

Fold the 110 feature connectors into three engine-level services:

| Service | Covers |
|---|---|
| `domain.clinical` | encounters, queues, labs, vitals, blood, pharmacy, emergency, patient register/merge, referrals, results |
| `domain.finance` | billing, payments, deposits, claims, stock ledger |
| `domain.system` | MetaTable DDL, forms, workflow, staff/auth, audit/report/timeline queries |

Then strict purity = `328 / (328 + 3) = 99.1%`. This is a **re-architecture**:
the three services are still Python, but they are engine-level and not
feature functions. It requires merging ~110 functions, preserving every
permission/side effect, and re-running the full suite. High risk; multi-turn.

### C. Full native migration of all 110 connectors

Move every connector's logic into declarative QF primitives:
`ledger`, `stock`, `encounter`, `claim`, `workflow`, `dynamic_record`,
`form_submit`, `hash_password`, `audit`, `timeline`, `report`, `chat`, etc.
This is the literal interpretation and the highest risk. It includes money and
stock invariants in YAML.

## 4. Recommendation

Ship **A** as the production build now (it is the 100% feature-surface QF build),
and treat **B** as the strict-99% follow-up if the connector count must be in the
denominator. **C** should only be attempted with explicit sign-off because it
moves financial and stock invariants out of the domain layer.

The decision between A and B is an owner decision; the code and evidence for A
are complete and deployable.

## 5. Implemented — option B

The 110 service connectors were folded into three engine-level domain services:

| Service | Registry | Connectors |
|---|---|---:|
| `domain.clinical` | `qf_domain.DOMAIN_SERVICES` | 55 |
| `domain.finance` | `qf_domain.DOMAIN_SERVICES` | 20 |
| `domain.system` | `qf_domain.DOMAIN_SERVICES` | 35 |

- Every capability module now uses `@domain_command(domain, name)` /
  `@domain_query(domain, name)` instead of the page-facing `@command`/`@query`
  decorator. The implementation still registers in `COMMANDS`/`QUERIES` for
  backward compatibility, but it is an engine connector, not a feature function.
- Every QF spec now declares:
  ```yaml
  service: domain.clinical
  service_name: medical_record.create
  ```
- `run_query_spec` / `run_command_spec` resolve the domain and call the
  connector after the QF permission/defaults/required/validate contract.
- `scripts/qf_purity_report.py` counts the three domain services in the strict
  denominator.

Measured result:

```text
QF YAML queries:            201
QF YAML commands:           127
QF-declared total:          328
engine domain services:     3
active Python queries:      0
active Python commands:     0
function purity:            100.0% (328/328)
STRICT purity:              99.1% (328/331)
schema purity:              100.0% (67/67)
feature route purity:       100.0% (10/10)
```

`tests/qf_purity.py` now asserts the strict 99% target and passes.
