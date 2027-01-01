# Commands and services

## Commands

Commands are declared at page top-level `commands:` or in `qf/services/*.yaml`. They are the write/action contract.

Operations (7): `create`, `update`, `upsert`, `delete`, `soft_delete`, `settings`, `service`.

```yaml
commands:
  patient.register:
    model: Patient
    permission: create_patient
    required: [first_name, last_name, date_of_birth]
    fields:
      first_name: {field: first_name, transform: strip}
      last_name: {field: last_name, transform: strip}
      date_of_birth: {field: date_of_birth, transform: date}
      gender: {field: gender}
      is_active: {expr: "True"}
    audit: {table: patients, action: CREATE, fields: [first_name, last_name]}
    result: {patient_id: id}
```

### Command specification keys

| Key | Meaning |
|---|---|
| `model` | ORM model/table target (or `{dynamic: true}` for MetaTable dynamic commands) |
| `operation` | create/update/upsert/delete/soft_delete/settings/service (default create) |
| `permission`, `all_permissions`, `any_permissions` | action permission gate |
| `required` | required params; missing raises friendly validation message |
| `validate` / `validate_fields` | list of `{expr, message}` / field checks |
| `fields` | mapping of output field → source spec: `field`/`value`/`expr`/`sequence`/`default`/`transform`/`create_only`/`when`/etc. Use `{sequence: key, idempotency_key: '$request_id'}` for offline-idempotent IDs (see [Sequences](sequences.md)). |
| `defaults`, `set` | static/default values or expressions |
| `lookup` | update/upsert record lookup: `{param, field}` |
| `upsert`, `upsert_key`, `create_only` | upsert by id/lookup or tuple of fields; create-only fields skip updates |
| `unique`, `unique_error` | unique constraints + friendly message |
| `key` | generated key field (expression/series) |
| `related` / `children` | create/update related records after primary write (children support conditional `when`, fields, unique) |
| `events` | domain events `{target, type, message}` |
| `audit` | audit table/action/fields/values |
| `session` | set/clear Flask session context (e.g. patient context) |
| `result` | output mapping (`row.id`, expressions, messages) |
| `not_found`, `active_field`, `settings` | operation-specific options |
| `law`, `law_args`, `law_message` | explicit Bend law guard for command |
| `steps` | declarative step engine body (see services) |
| `service`, `service_name` | Python connector/domain bridge (still runs QF contract first) |

Transforms include `strip`, `int`, `int_or_none`, `bool`, `date`, `datetime`, `decimal`, `choices`/`coerce`, `to_json`, `slug`, etc.

Commands run through:
1. permission/validation contract
2. CRUD/row/field rule guards
3. explicit Bend law validation (fail-closed if missing/false)
4. transaction/step execution
5. audit/event/result mapping
6. redirect/message handled by page action layer

## Services — `qf/services/*.yaml`

A service is a named query/command stored with the project so it is visible/editable in builder:

```yaml
version: 1
services:
  billing.deposit.receive:
    kind: command         # query | command | both
    provider: qf          # qf | connector
    permission: manage_deposits
    description: Receive a patient deposit and issue a receipt.
    spec:
      steps:
        - assert: {expr: "bool(data.get('patient_id'))", message: Patient is required.}
        - set: {amount: {expr: "float(data.get('amount') or 0)"}}
        - assert: {expr: "vars.amount > 0", message: Amount must be positive.}
        - primitive: {name: number, kind: receipt, as: receipt}
        - create:
            model: Payment
            fields:
              patient_id: {expr: "int(data.get('patient_id'))"}
              direction: deposit
              amount: {expr: "vars.amount"}
              receipt_number: '@receipt'
            as: payment
        - primitive:
            name: audit
            table: payments
            record_id: '@payment.id'
            action: CREATE
            values: {direction: deposit, amount: {expr: "vars.amount"}}
        - return: {payment_id: '@payment.id', receipt_number: '@payment.receipt_number'}
```

Providers:

- `provider: qf` — executes spec/steps in QF runtime.
- `provider: connector` — Python connector adapter; `external: true` marks outside connectors (e.g. clinical terminology).
- `kind: both` — same name exposes query `spec` and command `command_spec`.

`qf/services.lock.yaml` records built service state (`service_count`, `declarative`, `connector`, `internal_connectors`, `external_connectors`, Bend law info).

### Service bridge

`service: <domain>` + `service_name: <name>` maps a QF spec to a registered Python domain connector. The QF spec owns permission/defaults/required/validate/redirect; the connector only provides the domain function. Purity tests enforce that internal services are declarative; platform connectors (metering/access) are explicitly marked external.

### Step engine (`hms/services/qf_steps.py`)

Steps are ordered items under `spec.steps`:

| Step | Example / purpose |
|---|---|
| `find` | query a model by lookup/conditions, bind `as` |
| `create` | create record with field mapping/expressions |
| `update` | update matching record/field set |
| `upsert` | create or update |
| `delete` | delete record(s) |
| `query` | run named query, bind result |
| `service` | invoke another service |
| `if` | conditional nested steps |
| `foreach` | iterate collection/items |
| `map` | build transformed list/map |
| `set` | compute `vars` |
| `assert` | fail with message when expr false |
| `return` | construct response |
| `primitive` | call platform primitive: `sequence` (`key`, optional `idempotency_key`/`scope`/`device`/`meta`), `number`, `audit`, `event`, `bend_law`, `queue`, `encounter`, `billing`, `rcm`, `dynamic_table`, `form`, `workflow`, `deposit_balance`, `number_series`, etc. |
| `with_lock` | serialize concurrent operations by model/key/domain lock |

Expressions in steps reference `data` (payload), `vars`/`steps` (prior results), `context` (`actor`/`session`), `params`. `@name` references a bound step result.

Primitives are generic platform mechanics; no page-specific Python.

## Exports

Page-level `exports:` define downloadable exports:

```yaml
exports:
  patients_csv:
    query: patients.list
    filename: patients.csv
    columns:
      - {key: patient_number, label: MRN}
      - {key: name, label: Name}
```

Runtime supports CSV/XLSX/JSON/PDF/print exports; large exports can run through reporting/job primitives.

## Reporting primitives

`hms/services/qf_reporting.py` + `qf_jobs.py` provide:

- report cache (`report_cache`), multi-section report builder
- schedules/runs/deliveries (`report_schedules`, `report_runs`, `report_deliveries`) with test delivery adapter support
- async export jobs (`report_jobs`) with `/q/api/jobs/<id>` status and `/q/api/jobs/<id>/download`
- CSV/XLSX/PDF/print output (requires `openpyxl`/`reportlab`)
- note: visual report builder/drill-down and production worker backend are evolving; daemon-thread job execution is current implementation.

## Notifications/webhooks/automation

Durable jobs, scheduler, webhooks and notification/email framework are tracked in the FOCUS backlog (issues #21/#24/#14). Existing `events:`/`audit:` writes remain the synchronous audit/event path.
