# Permission micromanagement

**Purpose:** make every Qrokflow section permission-aware, not just the page/tab.
A role must not be able to read, edit or submit a field merely because it can open
the page. Command execution is re-checked server-side.

## 1. Model

Permissions are capability strings (for example `manage_blood_availability`).
Roles are bundles of capabilities. The QF engine applies the policy on render and
again on action submit.

Examples:

```yaml
- key: availability
  label: Availability
  type: select
  edit_permission: manage_blood_availability
  options_by_permission:
    manage_blood_availability: {catalog: blood_availability, use_code: true}
    view_bloodbank:
      - {value: unknown, label: Unknown}
      - {value: available, label: Available}
      - {value: unavailable, label: Unavailable}
```

```yaml
- key: amount
  label: Amount
  required_permission: process_payment
  fixed_by_permission:
    view_billing: 0
```

```yaml
- key: status
  label: Status
  access:
    view: [view_bloodbank]
    edit: [issue_blood]
    required: [issue_blood]
    rules:
      - {permission: issue_blood, edit: true, required: true}
      - {permission: view_bloodbank, edit: false}
```

## 2. Supported field policy keys

| Key | Meaning |
|---|---|
| `permission` / `view_permission` | field is visible only with one of these |
| `edit_permission` | field is editable only with one of these |
| `required_permission` | field is required only with one of these |
| `options_permission` | field options are visible only with one of these |
| `options_by_permission` | different option lists per permission |
| `fixed_by_permission` | force a value for a permission and make it readonly |
| `required_by_permission` | require the field for a permission |
| `readonly_by_permission` | readonly for a permission |
| `field_rules` / `access.rules` | ordered overrides: view/edit/required/value/options |

Lists mean **any** by default. A dict `{any: [...]}` or `{all: [...]}` is also
accepted. Backend enforcement removes non-editable fields from the payload, forces
fixed values, and rejects missing required fields.

## 3. Other QF permission points

- tabs/subtabs: `permission`
- page actions, row actions, row links: `permission` / `permissions`
- list columns and filters: `permission`
- native command specs: `permission`
- Python commands: action permission still gates them

## 4. Default role intent

| Role | Key capabilities |
|---|---|
| Admin | everything |
| Doctor | patients, records, labs, radiology, prescribing, administer medication, nursing/vitals view; **not** blood availability/issue |
| Nurse | patients, records, administer medication, nursing orders/logging, vitals; **not** medication catalogue/prescribing, **not** blood availability |
| Lab Technician | patients, lab results, blood availability/issue |
| Blood Bank Doctor | patients, blood request/availability/issue/transfusion |
| Pharmacist | medication catalogue, dispensing, stock |
| Receptionist | registration, appointments, billing; no clinical records/labs/prescribing |

## 5. Agent ownership

| Agent | YAML | Python |
|---|---|---|
| P1 Clinical | clinical_records, clinical_labs, clinical_vitals, clinical_medications, clinical_pharmacy | clinical.py, pharmacy.py, nursing.py |
| P2 Blood/emergency | clinical_bloodbank, emergency_board, emergency_admissions, emergency_encounters, clinical_queue, clinical_results, clinical_referrals | features.py, emergency.py |
| P3 Finance/RCM | financial_billing, rcm_overview, reports_overview, clinical_leave | financial.py, billing.py, rcm.py |
| P4 Core/forms/staff | core_tables, core_data, forms_builder, system_admin, staff_directory, clinical_clinics, clinical_appointments, clinical_radiology, clinical_beds | core.py, forms.py, system.py, staff.py, workflows.py, locations.py |

React/care_worklists and patient_workspace are shared entry points; P1 owns
`care_worklists.yaml`; P4 owns `clinical_beds.yaml`. Lead owns
`hms/services/qf_permissions.py`, `hms/services/pages.py`,
`hms/services/qf_language.py`, `hms/permissions.py` and the form/list templates.

## 6. Rules

1. Do not edit lead-owned files. If a primitive is missing, append a request below
   and continue.
2. Add permissions to YAML first; only add Python command guards when the command
   is still Python.
3. Protect both render and submit. Never rely on hiding a field in HTML.
4. Every role-sensitive field/command needs a regression test with at least two
   roles (allowed and denied).
5. Use `flock` for git commits, stage only your files, prefix `[perm-N]`.
6. Do not run `tests/run_all.sh`; use targeted tests with an isolated DB.
7. Do not touch `instance/hms.db`, `.env`, systemd or nginx.
8. Record coverage below: page, field/command, roles tested.

## 7. Primitive requests

| Agent | Request | Status |
|---|---|---|
| lead | initial field/command permission engine | delivered 8f54cba |
| P3 | `manage_leave` / `approve_leave` catalogue permissions (lead-owned `hms/permissions.py`) — clinician leave needs its own capability so reception can be excluded without borrowing `view_medical_records`. | requested — workaround used: `{all: [edit_appointment, view_medical_records]}` on `clinical_leave.yaml` tabs/action/fields, which blocks Receptionist and keeps Doctor/Admin. Replace when the catalogue is extended. |
| P3 | recursive field policy for repeaters — `filter_view`/`enforce_payload` currently apply policy only to top-level fields, so `services[].amount` cannot require `edit_bill` while `services[].name` requires `create_bill`. | requested — workaround: gate the whole `services` repeater with `edit_bill`; nested keys carry `edit_permission` for the future engine. |
| P1 | `view_lab_results` catalogue permission — target policy needs a result-read capability distinct from `view_lab_tests`; `hms/permissions.py` only defines `view_lab_tests`. | requested — workaround: result columns/tabs use `[view_lab_results, view_lab_tests]` (any), so current roles still work through `view_lab_tests`. |
| P1 | Pharmacist `manage_pharmacy_stock` grant — `DEFAULT_ROLE_PERMISSIONS['Pharmacist']` has `manage_medication_stock` but not `manage_pharmacy_stock`, so the stock tabs are currently Admin-only. | requested — stock pages/commands are already gated on `manage_pharmacy_stock`; grant it to Pharmacist in `hms/permissions.py` (lead-owned). |
| P1 | detail-block permissions — `details.summary` / `details.tables` / `details.text` had no `permission` support, so a medical-record prescription table could render for a role without `prescribe_medication` even when the list column was hidden. | **resolved by lead** — `filter_view` now filters `details.summary` / `details.text` / `details.tables` and their columns. |
| P1 | query-level permission — `run_query`/`/q/api/query/<name>` did not check a query `permission`, so a denied role could call `clinical.medications` directly even when every field that uses it is hidden. | **resolved by lead** — every one of the 155 page query specs now declares `permission`/`permissions`/`all_permissions`; `run_query_spec` enforces it and the API returns 404 on denial. `tests/permission_coverage.py` fails if a query loses its guard. |
| P1 | invisible repeater sub-field stripping — `enforce_payload` removed an invisible parent key but not its `fields[]` payload keys, so `medication_name[]` could survive when the `medications` repeater was hidden. | **resolved by lead** — field filtering recurses into `fields`/`row_inputs`, and `enforce_payload` strips or forces every sub-field policy. |
| P1 | lead-owned native command specs in `patient_workspace.yaml` (`medication.administer`, `nursing.order.log`, `nursing.order.stop`) had no `permission`; they register after and override the same-named specs. | **resolved by lead** — command specs and patient-workspace queries now carry `permission` (`administer_medication`, `log_nursing`, `order_nursing`, and the matching read capability). |
| P4 | None — the delivered engine covers this scope with `all_permissions` on tabs/actions/commands, top-level `use` overrides for `edit_permission`/`field_rules`, `required_permission`, hidden `fixed_by_permission` fields and `permission`/`all_permissions` on native command specs. No catalogue additions were needed. | n/a |
| P4 | Note — `enforce_payload` only strips fields declared by the action's form view, so an undeclared POST key reaches a Python command. Every action in this scope either declares the guarded field (appointment `status`) or is gated on the whole command permission; no change requested. | n/a |
| P2 | submitted-view field policy — `enforce_payload` picks the first view whose `action` matches, so three views sharing `referral.create` (in/out/feedback) all validate against `referral.in` required fields. | requested — add the active view key/submitted form to the action request and enforce that view only (lead-owned `pages.py`). Workaround: direction-specific required fields moved into the `referral.create` Python command; tabs/action command stay gated on `create_referral`. |

## 8. Coverage log

| Agent | Area | Fields/commands guarded | Tests |
|---|---|---|---|
| lead | Blood bank availability, medication/nursing/vitals entry | examples | manual role checks |
| P3 | Invoices / billing | `billing.new`, `billing.quote`, `billing.edit` fields split on `create_bill` / `edit_bill`; `paid_amount` edit only with `process_payment` (`field_rules` keeps it readonly for `view_billing`-only roles); totals and line repeater only with `edit_bill`; commands `billing.invoice.create/update/payment` re-gated server-side | tests/permissions_finance.py (receptionist, doctor, admin, denied User) |
| P3 | Payments / deposits | Payment amount, method, payer name and reference require `process_payment`; deposit receive/refund tab, fields and commands require `manage_deposits` (not `process_payment`) | tests/permissions_finance.py |
| P3 | Revenue cycle | Claim create/charge/invoice on `create_bill`; scrub/submit/response/resubmit and payer setup on `manage_claims`; claim `status`/`approved_amount`/`denial_reason` fields require `manage_claims`; prior-auth decisions (tab, fields, action, Python command) require `manage_authorizations`; claim/auth decision option lists are `options_permission` gated; native `rcm.payer.create` spec carries `manage_claims` | tests/permissions_finance.py, tests/rcm.py |
| P3 | Financial reports / exports | `financial.billing/reports` and `reports.financial` tabs require `view_financial_reports`; export buttons and CSV exports require `export_data`, billing export requires both `export_data` + `view_financial_reports` | tests/permissions_finance.py, tests/fmoh_features.py |
| P3 | Clinician leave | Leave register, block-time tab, action and all form fields require `{all: [edit_appointment, view_medical_records]}` so Receptionist cannot block clinician availability; Doctor/Admin retained | tests/permissions_finance.py |
| P1 | Medical records / prescribing | `record.medications` repeater hidden and `medications` list column hidden without `prescribe_medication`; `medical_record.create/update` strip medication payload unless the actor may prescribe. Vital-sign fields require `record_vitals`; vitals tab/action require `record_vitals`. New-record button requires `create_medical_record` | tests/permissions_clinical.py (doctor, nurse, receptionist) |
| P1 | Laboratory | Order/bulk tabs, buttons, fields and `lab.create`/`lab.bulk_create` commands need `create_lab_test`; result entry tab/link/action and native `lab.results` spec need `enter_lab_results`; result column/tab use `[view_lab_results, view_lab_tests]`; worklist uses `view_lab_tests` | tests/permissions_clinical.py (doctor, nurse, lab technician, receptionist) |
| P1 | Vital signs | Due tab and recent button require `view_vitals`; collect tab, all measurement fields and `vitals.record` action require `record_vitals`; vitals worklist row action requires `record_vitals` | tests/permissions_clinical.py (nurse, lab technician, receptionist) |
| P1 | Medication orders | Bulk-prescribing page, tab, all fields and `medication.bulk` command require `prescribe_medication`; prescribing action not reachable by nurse | tests/permissions_clinical.py (doctor, nurse) |
| P1 | Pharmacy | Queue/stock/history tabs and stock links require `view_pharmacy`; receive/adjust tabs, fields and commands require `manage_pharmacy_stock`; dispense form fields, prepare/unavailable actions, native `pharmacy.prepare` spec and Python stock/dispense commands require `dispense_medication` | tests/permissions_clinical.py (pharmacist, nurse, doctor, receptionist) |
| P1 | Nursing worklists | Nursing tab and history need `view_nursing`; create order page action and Python `nursing.order.create` need `order_nursing`; log/stop row actions need `log_nursing`/`order_nursing`; administration worklist action needs `administer_medication`; queue and appointment row actions match their action capability | tests/permissions_clinical.py (nurse, receptionist), tests/nursing.py |
| P4 | Core metadata builders | `core.tables` tabs, page actions, form actions and native `core.table.delete`/`core.relationship.create`/`core.relationship.delete` require `all_permissions: [manage_system, manage_data]`; dynamic record actions need `manage_data`; Python `core.py` re-checks the same strings | tests/permissions_admin.py (doctor `manage_data` only, denied User, admin) |
| P4 | Forms builder | Builder tabs, page/row links, actions and native field/section delete+create specs require `manage_forms`; submission status requires `approve_submissions`; default-form generation moved from `manage_system` to `manage_forms`; Python `forms.py` guards match | tests/permissions_admin.py (doctor, denied User, admin) |
| P4 | System administration | Module/quick-action/menu tabs, actions and native specs require `manage_system`; role permission form and Python `system.role.permissions` require `manage_roles`; widget builder stays on `manage_workflows`; Python `workflows.py` guard added | tests/permissions_admin.py (receptionist, denied User, admin) |
| P4 | Staff directory | New/edit/role tabs gated on `create_user`/`edit_user`/`manage_roles`; page action buttons gated; `role_id` editable only with `manage_roles`; `is_active` only with `manage_user_status`; toggle requires `manage_user_status`, reset requires `reset_password`; `staff.py` strips role/status from a tampered payload and keeps the stored values | tests/permissions_admin.py (HR Clerk with create_user+edit_user only, receptionist, denied User, admin) |
| P4 | Clinics | Clinic list/new/edit, schedule form, closure form/list, schedule/closure actions and native `clinic.holiday_delete` require `manage_system` | tests/permissions_admin.py (receptionist, admin) |
| P2 | Blood bank | Availability status tab, availability field (`edit_permission` + required) and `blood.status`/native `blood.status` require `manage_blood_availability`; request fields carry `required_permission: request_blood`; Issue/Transfuse/Cancel row actions, actions and native specs require `issue_blood` / `transfuse_blood` / `cancel_blood_request`; Python `blood.request` re-checks `request_blood` | tests/permissions_emergency.py (doctor, nurse, lab technician, blood bank doctor, receptionist) |
| P2 | Emergency triage / zones | Triage tab, page action, every triage/vital field, `emergency.triage` action and Python command require `triage_emergency`; zone tab/action/field and Python move command require `manage_emergency_zone`; order-service action/command require `order_emergency`; new-visit triage/zone/vital fields are permission-editable | tests/permissions_emergency.py (doctor, nurse, lab technician, receptionist) |
| P2 | Emergency admission / discharge | Admit tabs, admission pages, move/transfer links, admit/discharge fields, actions and Python commands require `admit_emergency` / `discharge_emergency`; discharge row action on admissions requires `discharge_emergency` | tests/permissions_emergency.py (doctor, receptionist) |
| P2 | Service queue | Call/Complete row actions, page actions and native `queue.call`/`queue.complete` require `call_queue`/`complete_queue`; `queue.add` action and Python command require `add_queue` | tests/permissions_emergency.py (doctor, nurse, basic User) |
| P2 | Investigation results | Result access log tab requires `view_results`; record-result tab, page action, required fields and `result.record` command require `record_result`; Python command re-checks it | tests/permissions_emergency.py (lab technician, doctor, receptionist) |
| P2 | Referrals | Referral list/detail tabs require `view_referrals`; in/out/feedback tabs, create action and `referral.create` command require `create_referral`; Python command re-checks it and enforces direction-specific patient/facility rules | tests/permissions_emergency.py (doctor, nurse, basic User) |
| P4 | Appointments | Book requires `create_appointment`; edit requires `edit_appointment`; check-in requires `all_permissions: [edit_appointment, view_medical_records]` so reception books but clinicians check in; `status` is a hidden fixed field on create (`scheduled`); clinician/clinic/status fields on edit are `edit_permission: {all: [edit_appointment, view_medical_records]}` with `field_rules`, so a front-desk payload is stripped | tests/permissions_admin.py (receptionist, Booking Desk with `create_appointment` only, nurse, denied User, admin) |
| P4 | Radiology | Worklist/catalogue/detail need `view_radiology`; order tab/action and Python command need `order_radiology`; report tab/action need `report_radiology`; report `status`/`report` fields need `report_radiology`; a "Mark performed" row action and native `radiology.perform` spec require `view_radiology`, so a performer without reporting rights cannot overwrite a report | tests/permissions_admin.py (nurse, doctor, denied User, admin) |
| P4 | Beds / wards | Ward/room/bed create, edit, tabs, page actions and row links require `manage_wards`; bed board/list remain `view_patients`; assign/release/status actions, row actions and native `bed.status` require `manage_beds`; Python `locations.py` re-checks both strings | tests/permissions_admin.py (nurse `manage_beds` only, denied User, admin) |

| lead | Query API and record edit | All 155 page query specs now declare a permission; `/q/api/query/<name>` returns 404 for denied callers; `medical_record.update` requires `edit_medical_record`; the adversarial probe covers 21 query specs including staff, system, settings, reports and core-data reads | tests/permissions_bypass.py, tests/permission_coverage.py |
