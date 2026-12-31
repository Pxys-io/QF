# Permissions and access control

QF enforces multiple layers, from coarse gates to record-level access. All are metadata-driven and validated by tests.

## 1. Page / tab / view / field permissions

```yaml
page:
  tabs:
    - {key: register, view: patient.register, permission: create_patient}
views:
  patient.register:
    type: form
    permission: create_patient
    fields:
      - {key: phone, label: Phone, type: tel, required_permission: edit_patient}
actions:
  patient.create:
    command: patient.register
    permission: create_patient
```

- Actions without permission fail for unauthorized actors.
- Tabs/views hide or deny based on `permission`; `all_permissions`/`any_permissions` supported where listed.
- Fields support `edit_permission`, `required_permission`, `readonly`, `hidden`, `fixed_by_permission`, `readonly_by_permission`, `required_by_permission`, `options_by_permission`, `options_permission`, `access`, `field_rules`.
- Quick actions/widgets filter individual actions by permission; list row links honor `row_permission`.
- Builder/UI should hide denied actions/tabs (no dead controls).

## 2. Table CRUD gate — `qf/db/permissions/crud.yaml`

Every table must declare all four operations for the 8 default roles (`Admin`, `Doctor`, `Nurse`, `Receptionist`, `Lab Technician`, `Blood Bank Doctor`, `Pharmacist`, `User`); missing table/operation fails validation (`tests/qf_crud_permissions.py`). Tables must be sorted alphabetically.

```yaml
version: 1
tables:
  patients:
    read: [Admin, Doctor, Nurse, Receptionist]
    create: [Admin, Doctor, Nurse, Receptionist]
    update: [Admin, Doctor, Nurse, Receptionist]
    delete: [Admin]
```

`Admin` is a hard override; empty lists are explicit deny (log tables). This is the coarse gate before query/command execution, API, imports and field rules.

## 3. Row and field rules — `qf/db/permissions/rules.yaml`

Firestore-style equations evaluated by `hms/services/qf_rules.py` using the safe expression evaluator (never Python `eval`). Unknown table/op/field or broken expression fails closed.

```yaml
rules:
  radiology_orders:
    read: "actor.has('view_radiology') or actor.has('order_radiology')"
    create: "actor.has('order_radiology')"
    update: "actor.has('report_radiology') or actor.has('order_radiology') or actor.has('view_radiology')"
    delete: "actor.role == 'Admin'"
fields:
  patients.codeword:
    read: "actor.has('view_medical_records')"
    write: "actor.has('edit_patient')"
```

- `actor.has('perm')`, `actor.role`, `data['field']` are normalized safe checks.
- Rules apply for native queries (read gate), native commands (row/field gate per operation), and generated API.
- Service connectors own their multi-table invariants but the QF spec still owns action permission.

## 4. Record scopes, sharing and delegation (P1.28)

Schema: `org_units` hierarchy, `org_memberships`, `record_shares` (ACL allow/deny + expiry + subject user/role/group/tenant), `permission_delegations` (time-bounded global/table/record permissions).

### Scopes

Queries/commands/actions can declare `scope:` metadata:

- modes: `own`, `team`, `unit`, `territory`, `branch`, `tenant`, `all`
- field mappings: owner field, unit field, assignee field, role/permission bypass
- enforced in `run_query_spec`/`run_command_spec` via `qf_access`/`qf_permissions`
- denies take precedence; list counts/exports/widgets/API must use the same scoped query path

### Sharing / ACL

- `record_shares`: `table_name`, `record_id`, `subject_type` (`user|role|group|tenant`), `subject_id`/`subject_name`, `permission` (`read|edit|comment|share...`), `effect` (`allow|deny`), `expires_at`, `reason`, `granted_by`, `revoked_by/at`, `is_active`.
- Sharing grants override role rules where policy allows; explicit deny wins; expiry/revocation checked at evaluation time.
- Share grant/revoke actions are audited (table `record_shares`).

### Delegation

- `permission_delegations`: `delegator_id`, `delegate_id`, `permission`, `scope_type` (`global|table|record`), `table_name`, `record_id`, `starts_at`, `expires_at`, `reason`, `is_active`, `revoked_*`.
- Effective permission resolution (`has_effective_permission`) unions direct permissions, active delegations, record shares and scope rules.

### Simulator / break-glass

`access.simulator` query/command (System → Access page) evaluates effective access for a target user/permission/record/scope and returns direct/effective/delegated/record access + result text. Tenant-scoped admin aid for permission debugging.

## 5. Tenant scoping and metering

- Tenant/org context is resolved from the authenticated user context (fail-closed; no trusting arbitrary request headers).
- Tenant-owned tables use tenant scope columns; queries and writes must apply tenant filters.
- Metering (`P1.26`) enforces tenant quotas on API calls, query/action calls, rows, uploads, jobs and reports; over-limit returns a quota envelope/audit; see [Metering reference](../reference/metering.md).
- `usage_events`, `usage_counters`, `usage_plan_assignments`, `billing_records` tables are platform-owned. Plans/metring settings live in `qf/plans.yaml`.

## API auth model

The generated API blueprint (`hms/views/api.py`) is mounted at `/api`, `/q/api`, `/api/v1`:

- token endpoint (`/auth/token`, `/token`, `/login`) issues/validates API credentials when bearer-token auth is enabled/merged;
- `/entities/...`, `/query/<name>`, `/command/<name>`, `/graphql`, `/openapi.json|yaml`, `/schema*`, `/docs`, `/swagger`, `/health`;
- requests call the same permission/rule/Bend/audit path as pages; unauthorized requests return 401/403 without leaking data.

(Enterprise auth SSO/2FA/API tokens are tracked in FOCUS issue #6; API surface in #10.)

## Testing gates

- `tests/qf_crud_permissions.py` — 96 tables × 4 ops × 8 roles coverage, fail-closed validation
- `tests/qf_rules.py` — every table/op/field equation parse/evaluate, deny semantics
- `tests/qf_permissions.py` / permission UI tests — field/action/tab policies and tampered POST refusals
- `tests/qf_access_scopes.py` — record scopes/ACL/delegation/simulator
- `tests/qf_primitive_purity.py` / `qf_module_purity.py` — architecture boundaries
