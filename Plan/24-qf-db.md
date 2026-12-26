# qf/db — consolidated DB abstraction

`qf/db/` is the single place for every database-related definition. The QF
runtime reads it; there is no second source of truth for tables, relations,
migrations or DB permissions.

```text
qf/db/
  manifest.yaml                 pack -> table/relation files
  tables/
    core.yaml                   26 generic/admin tables
    healthcare.yaml             41 healthcare tables
  relations/
    core.yaml                   69 named relations
    healthcare.yaml             129 named relations
  migrations/
    0001-baseline.yaml          67 create_table operations
    README.md
  permissions/
    crud.yaml                   67 tables x read/create/update/delete x 8 roles
    rules.yaml                  67 tables x 4 operations + 108 field equations
  README.md
```

## Tables

67 tables, split 26 core / 41 healthcare. The QF schema engine
(`hms/services/qf_schema.py`) loads them via `hms/services/qf_db.py` and the
manifest. `tests/qf_db_registry.py` and `tests/qf_schema.py` prove 67/67 and an
empty diff on a fresh YAML-created database.

## Relations

198 named relations: 148 `belongs_to`, 50 `has_many`, 0 `many_to_many`. They are
built from every SQLAlchemy `relationship(...)` plus explicit belongs-to entries
for foreign keys without a relationship. `WorkflowInstance` patient/encounter
links are marked `optional: true`. Every relation target resolves to a table and
column.

## Migrations

`migrations/0001-baseline.yaml` describes the initial 67-table schema.
`hms/services/qf_migrations.py` loads ordered specs, detects pending/applied
through `qf_schema_migrations`, and applies them through the QF schema engine.
`manage.py schema-migrate` and `schema-migration-status` are the commands.
`rebuild_table` is destructive and only runs with `allow_destructive=True`.

## CRUD permissions

`permissions/crud.yaml` is the coarse table gate:

```yaml
tables:
  patients:
    read: [Admin, Doctor, Nurse, Receptionist, Lab Technician,
           Blood Bank Doctor, Pharmacist, User]
    create: [Admin, Doctor, Nurse, Receptionist]
    update: [Admin, Doctor, Nurse, Receptionist]
    delete: [Admin]
```

Coverage: read 67/67, create 66/67, update 54/67, delete 37/67; 627 allow
pairs. `audit_logs` is write-guarded because it is framework-written.

## Rule equations (Firestore style)

`permissions/rules.yaml` is the row/field layer:

```yaml
rules:
  radiology_orders:
    read: "actor.has('view_radiology')"
    create: "actor.has('order_radiology')"
    update: "actor.has('report_radiology') or actor.has('order_radiology') or actor.has('view_radiology')"
    delete: "actor.role == 'Admin'"
fields:
  radiology_orders.status:
    write: "actor.has('report_radiology') or (actor.has('view_radiology') and data['status'] == 'performed')"
```

Coverage: 67 tables x 4 operations; 108 field rules (81 read, 108 write). The
evaluator (`hms/services/qf_rules.py`) normalises `actor.has('x')` to a safe
membership test and uses `qf_language.safe_eval`; it never calls Python `eval`.
Unknown tables, operations, fields or broken expressions fail closed.

## Runtime enforcement

- Native queries: coarse CRUD read gate before execution.
- Native commands: coarse CRUD gate by operation, row equation before
  create/update/delete, and field-write equations before each column write.
- `service:` connectors remain responsible for their own multi-table writes;
  the QF spec still owns the action permission and contract.

## Gates

```text
tests/qf_db_registry.py       67 tables, 198 relations, validator
tests/qf_crud_permissions.py  67 x 4 x 8 coverage, fail-closed
tests/qf_rules.py             67 x 4 equations, 108 fields, 860 checks
tests/qf_migrations.py        baseline, pending, apply, destructive opt-in
```

All four are in `tests/run_all.sh`.
