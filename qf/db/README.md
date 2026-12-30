# DB abstraction registry

This folder is the single place for **all database-related definition**:

```text
qf/db/
  manifest.yaml            pack -> table/relation files
  tables/                  table + column definitions
    core.yaml              generic/admin tables
    healthcare.yaml        healthcare vertical tables
    accounting.yaml        generic accounting kernel tables
    ...                    one table file per manifest pack
  relations/               named relations (belongs-to / has-many / many-to-many)
    core.yaml
    healthcare.yaml
    accounting.yaml
    ...
  migrations/              declarative migration specs + applied history
  permissions/
    crud.yaml              table -> role -> read/create/update/delete
    rules.yaml             Firestore-style equations/pseudocode
```

## Tables

Same format as the QF schema engine:

```yaml
tables:
  patients:
    columns:
      id: {type: integer, primary_key: true, autoincrement: true}
      patient_number: {type: string(32), nullable: false, unique: true}
      created_by: {type: integer}
    indexes: [...]
    foreign_keys:
      - {columns: [created_by], target: users.id, ondelete: SET NULL}
```

## Relations

Relations are named, not inferred only from FKs:

```yaml
relations:
  patient_appointments:
    type: has_many
    from: patients
    to: appointments
    foreign_key: patient_id
    order: {created_at: desc}
  encounter_patient:
    type: belongs_to
    from: encounters
    to: patients
    foreign_key: patient_id
```

## Migrations

`migrations/` holds declarative, ordered specs. The QF schema engine applies
them and records the applied set. A baseline spec describes the initial schema;
later specs are add-table / add-column / add-index / rebuild-table.

## CRUD permissions

`permissions/crud.yaml` is the coarse table contract — the first permission
gate. It answers only “may this role touch this table at all?”. The row/field
level equation layer is `permissions/rules.yaml`; a coarse allow here does not
bypass a rule, and a coarse deny here is final.

Every table declares all four operations, even when a list is empty. An empty
list is an explicit deny (for example a log with no user write path). Tables
are sorted alphabetically and cover all 99 registry tables.

Roles: `Admin`, `Doctor`, `Nurse`, `Receptionist`, `Lab Technician`,
`Blood Bank Doctor`, `Pharmacist`, `User`.

```yaml
tables:
  patients:
    read: [Admin, Doctor, Nurse, Receptionist, Lab Technician,
           Blood Bank Doctor, Pharmacist, User]
    create: [Admin, Doctor, Nurse, Receptionist]
    update: [Admin, Doctor, Nurse, Receptionist]
    delete: []
```

`hms/services/qf_crud.py` loads the file through `manifest.yaml` and exposes
the generic enforcement API:

```python
from hms.services.qf_crud import allowed, require, validate, coverage

if not allowed('patients', 'update', actor):
    ...  # denied
require('patients', 'read', actor)   # raises QFCrudError when denied

errors = validate()                  # [] means the contract is valid
print(coverage())                    # table/operation counts, unguarded tables
```

`allowed()` resolves the actor's role, applies the Admin override for reads and
writes, and raises `QFCrudError` for an unknown table, operation or role — a
typo fails closed. Delete stays explicit, so Admin cannot erase an immutable
log whose `delete` list is empty.

## Rule equations (Firestore style)

`permissions/rules.yaml` holds row/field-level pseudocode evaluated by
`hms/services/qf_rules.py`:

```yaml
rules:
  patients:
    read: "actor.has('view_patients')"
    create: "actor.has('create_patient')"
    update: "actor.has('edit_patient') and (actor.role == 'Admin' or resource.created_by == actor.id)"
    delete: "actor.role == 'Admin'"
  billing:
    update: "actor.has('edit_bill') and resource.payment_status != 'paid'"
fields:
  patients.codeword:
    read: "actor.has('view_medical_records')"
    write: "actor.has('edit_patient')"
```

Every table in `tables/` must declare `read`, `create`, `update` and `delete`.
Field keys are `table.column` with a `read` and/or `write` equation.

### Evaluation context

| Name | Meaning |
|---|---|
| `actor` | `.id`, `.role` (role name), `.has('capability')` |
| `resource` | stored row; attribute or mapping access (`resource.created_by`) |
| `data` | submitted payload mapping (`data.get('status')`) |
| `table` | table name |
| `operation` | `read`, `create`, `update`, `delete` (or field `read`/`write`) |

`actor.has('capability')` is normalised to a safe membership test before
evaluation; the expression itself is never executed as Python. Only the
`qf_language.safe_eval` AST subset and its named functions are available.

### Fail-closed contract

`allowed(table, operation, actor, resource=None, data=None)` denies on an
unknown table, unknown operation, missing equation, unsupported syntax or any
runtime evaluation error. `field_allowed(table, field, mode, actor, ...)` does
the same for field `read`/`write`; a table rule and a field rule are independent
layers, so a permitted table write may still reject a sensitive field.

### Validation and coverage

```python
from hms.services.qf_rules import coverage, validate

errors = validate()      # [] when the registry is complete and parseable
report = coverage()      # tables / operations / field modes covered
```

`validate()` fails when a table or operation is missing, an expression does not
parse safely, or a field path is not a real `table.column`. Run the gate with:

```bash
.venv/bin/python tests/qf_rules.py
```

Unknown tables, operations and fields are a validation failure, never a silent
allow.
