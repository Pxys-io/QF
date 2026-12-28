# Qrokflow 1.1 language

**Status:** implemented foundation, migration in progress.
**Purpose:** move presentation and orchestration out of Python callbacks and into
reusable, tenant-readable Qrokflow definitions.

## 1. What changed

Qrokflow 1.1 adds five primitives on top of the page/tab/view engine:

1. **Reusable definitions** — `definitions` plus `use`/`with`.
2. **Native catalogs** — `options: {catalog: key, use_code: true}`.
3. **Safe expressions** — computed values, visibility and validation without Python.
4. **Declarative details** — list-row expansion defined in YAML.
5. **Native queries and commands** — ORM-backed `queries:` and `commands:` specs.

The runtime is `hms/services/qf_language.py`; pages still render through the same
generic Qrokflow shell.

## 2. Reusable definitions

```yaml
definitions:
  patient_picker:
    params: {label: Patient, required: true, col: 6}
    value:
      key: patient_id
      label: "{{ label }}"
      type: autocomplete
      required: "{{ required }}"
      options_query: clinical.patients
      options_value: id
      options_label: name
```

```yaml
fields:
  - {use: patient_picker, with: {required: false}}
```

Shared fragments live in `hms/pages/definitions/_shared.yaml`; page-local
definitions override the shared library. `use` can expand a dict or splice a list.
Cycles are rejected.

## 3. Native catalogs

```yaml
- {key: status, label: Status, type: select,
   options: {catalog: appointment_statuses, use_code: true}}
- {label: Status, param: status, type: select,
   options: {catalog: appointment_statuses, use_code: true,
             all_label: All statuses}}
```

No Python query is involved. Values stay stable through `use_code`; labels remain
tenant-editable in **Clinical catalogs**.

## 4. Safe expressions

Expressions run in a restricted AST evaluator. Allowed primitives include
arithmetic, comparisons, boolean logic, indexing, and named functions:
`abs`, `coalesce`, `date`, `days_between`, `float`, `int`, `len`, `lower`,
`max`, `min`, `money`, `now`, `round`, `str`, `sum`, `title`, `today`, `upper`.

```yaml
status: {expr: "'Active' if record.is_active else 'Disabled'"}
```

Arbitrary Python, imports and attribute calls are rejected.

## 5. Declarative details

```yaml
details:
  summary:
    - {label: Patient, field: patient}
    - {label: Total, field: total, format: money}
    - {label: Outstanding, expr: "total - paid", format: money}
  tables:
    - title: Invoice lines
      rows: services
      columns:
        - {key: description, field: name, default: Service}
        - {key: amount, field: amount, format: money}
    - title: Payments
      query: payment.by_bill
      params: {bill_id: id}
      columns: [...]
  text:
    - {label: Notes, field: notes}
```

Supported formats: `money`, `number`, `date`, `datetime`, `title`, `bool`,
`patient`, `catalog`.

## 6. Native queries

```yaml
queries:
  referrals.list:
    model: Referral
    rows:
      id: id
      patient: {field: patient, format: patient, fallback_field: patient_name}
      date: {field: referral_date, format: datetime}
    filters:
      - {param: direction, field: direction, op: eq, default: all, skip: [all]}
      - {param: status, field: status, op: eq, default: all, skip: [all]}
      - {context: patient_id, field: patient_id, op: eq}
    search: [facility, patient.first_name, patient.last_name]
    order: [{field: created_at, dir: desc}]
    paginate: false
```

Supported row sources: direct attributes, dotted relationship paths, formats,
`expr`, `default`, `counts`, and `computed`. `single` supports form records with
defaults and a context record. `summary` supports aggregate counts.

## 7. Native commands

```yaml
commands:
  settings.catalog.save:
    model: Catalog
    operation: create      # create | update | soft_delete | delete
    upsert: true
    lookup: {param: catalog_id, field: id}
    fields:
      name: {field: name, transform: strip}
      is_active: {field: is_active, transform: bool}
    key: {field: key, from: key, fallback: name, transform: slug}
    required: [name]
    unique: {catalog_id: {field: catalog_id}, name: {field: name}}
    audit: {table: catalogs, fields: [name, is_active]}
    result: {catalog_id: id}
```

Commands support required fields, validation expressions, defaults, uniqueness,
generated keys, audit and result mapping. Page actions still own permission,
message and redirect.

## 8. Migration rule

When a page needs behaviour the language cannot express, extend the generic
runtime first. Do not add a feature route, template or page-specific Python
callback. Domain services (encounters, billing, pharmacy stock, external
connectors) may remain registered capabilities until their primitives are
language-native.

## 9. Migration ledger

| Feature | Queries | Commands | Status |
|---|---|---|---|
| Clinical catalogs | YAML | YAML | **Migrated** |
| Referrals | YAML | Python | Query + declarative details migrated |
| Blood bank | YAML | Python | Query + declarative details migrated |
| Result access | YAML | Python | Query + declarative details migrated |
| Service queue | YAML | Python | Query, computed waiting/overdue and details migrated |
| Staff directory | YAML | Python | Query + declarative details migrated |
| Clinics | YAML | Python | List/form/closures queries + details migrated |
| Patient/clinic pickers | YAML | n/a | Option queries migrated |
| Radiology | YAML | Python | Query + declarative details migrated |
| Emergency visits/admissions | YAML | Python | Queries + declarative details migrated |
| Payments/deposits | YAML | Python | Queries + declarative details migrated |
| Prior authorizations | YAML | Python | Query + declarative details migrated |
| Appointments | YAML | Python | Queries, reusable fields and details migrated |
| Certificates | YAML | Python | Query + declarative details migrated |
| Wards/rooms/beds | YAML | Python | Board, lists, forms, pickers and details migrated |
| Pharmacy stock/dispensing | YAML | Python | Queue, stock, history, movements and administration history migrated |
| Laboratory worklist | YAML | Python | Query, results/reference expansion migrated |
| Medical records | YAML | Python | Query, diagnosis/procedure/prescription/vitals expansion migrated |
| Patient chart lists | YAML | Python | Encounters, records, labs, bills and appointments migrated |
| Billing register | YAML | Python | Invoice list, line/payment expansion migrated |
| Insurance claims | YAML | Python | Claim list, lines and events expansion migrated |
| Clinical profile | YAML | Partial | Entries, chips, summary, form, allergies; resolve migrated |
| Nursing orders | Python | Partial | Logging migrated; create/stop remain domain services |
| Medication administration | Python | YAML | Dose outcome, reason, event and audit migrated |
| Queue state | YAML | YAML | Call and complete migrated |
| Simple lookups | YAML | YAML | Payers, services, charge rules, roles, wards, blood status, bed status, certificate, radiology exams |
| System administration | Python | Partial | Modules, quick actions and menu items migrated |
| Emergency encounters | YAML | Python | Visit detail, encounter list, service picker, forms and admission context migrated |
| Vitals recent list | YAML | Python | Native observation list migrated |
| Nursing worklists | YAML | Partial | Patient and worklist queries, latest-action aggregates and history expansion migrated |
| Medication lists | YAML | YAML | Patient medication list and administration worklist migrated |
| Detail and form queries | YAML | Partial | Medical records, radiology exams/orders, certificates, referrals, staff user/role, bills/payment, claim detail, medication detail and bed assignment |
| Summary queries | YAML | n/a | Billing, bed and report summary counts/sums migrated |
| Chat rooms | YAML | Python | Room list migrated |
| Parallel wave (4 agents) | YAML | Partial | All four agents completed; 138 YAML queries, 32 YAML commands, no shadowed Python fallbacks left |
| Composite patient screens | YAML | Partial | Census, chart header, timeline, vitals series, vitals summary and printable full record migrated; audit remains a cross-table projection |
| Financial/appointment/RCM reports | YAML | Partial | Financial report, appointment report and RCM summary now compose flattened YAML sections; KPI and patient-activity reports remain Python |
| Emergency board | YAML | Partial | Board lanes, cards and zone/triage stats are a native board spec; emergency state commands remain domain services |
| Role permission matrix | YAML | YAML | General/table/module permission form and option lists are native specs |
| Core dynamic records | YAML | Python | Records, record detail, list columns and form fields are native dynamic specs; dynamic create/update/delete remain domain services |
| Everything else | Python | Python | Pending batches |

Next batches: wards/rooms/beds, medical records, labs, patient workspace,
pharmacy stock/dispensing, billing invoices/claims, emergency board, workflows,
reports, core table/form builders, system administration.

## 10. Language additions discovered during migration

The first migration batches added these primitives to the runtime:

- dotted relation filters and relation-aware search (`.has()`)
- `period` filters (`today`, `week`, `upcoming`)
- static filter values, maps, `limit`, and `all_if_patient_context`
- `single` query defaults sourced from params or expressions
- `sum`, `counts`, `relations`, computed fields and `row_class`
- `minutes_since`, `setting`, `deposit_balance`, `split_list` expressions
- `choices`, `catalog`, `patient`, `money`, `date` and `datetime` formatters
- safe string/list/dict/date methods (`replace`, `title`, `isoformat`)
- `relations` and `json_rows` for related records and JSON clinical payloads
- `dict` detail tables for key/value result sets
- `summary` and `medication_summary` expression helpers
- column-to-column stock comparisons (`column_lte` / `column_gte`)
- `within` window filters for period-relative datetime columns
- lookup `where` predicates and `prefer` ordering
- filtered/ordered/limited relation slices (`relations` with `where`, `order`, `limit`)
- subquery membership filters (`op: in_query`)
- composite-screen helpers (`age`, `page_url`, `elapsed`, `join_with`, `chips`, `audit_detail`)
- expression-driven relation aggregates (`relation_aggregates` with `expr`)
- command step composition (`steps: [{command: {name, params}, as}]`) to call
  another registered QF command with resolved parameters inside the current
  command (used by warehouse `stock.adjust` to route safe receive/issue)
- safe expression conversion errors (`float`/`int` on malformed input) raise a
  friendly `QFLanguageError`/`WorkflowError` instead of a raw `ValueError`

Add a primitive here whenever a migration needs it; never one-off a page.
