# Permission matrix

**Purpose:** one readable contract for what each default role can reach, what it
is denied, and which fields change behaviour inside a reachable page. This is the
human companion to `tests/permission_coverage.py` and
`scripts/permission_report.py`.

**Source of truth:** `hms/permissions.py` (`DEFAULT_ROLE_PERMISSIONS`) and the
pack-owned page YAML under `packs/<pack>/pages/`. A locally customised role in the
database may grant a different bundle; this document describes the seeded
defaults, not a tenant override.

**Enforcement:** all limits below are checked on render and again on submit.
Hiding a field in HTML is never the control. Page query specs also declare a
permission, so `/q/api/query/<name>` cannot be used to read data the caller
cannot reach through the page. The field policy keys are defined in
`Plan/17-permission-micromanagement.md`; the main ones are `permission`,
`edit_permission`, `required_permission`, `options_by_permission`,
`fixed_by_permission` and `field_rules`.

## Coverage snapshot

| Metric | Value |
|---|---|
| Page definitions parsed | 33 (+ `_shared.yaml`) |
| Views | 208 |
| Fields (including repeater children) | 761 |
| Fields with a permission policy | 243 (31.9%) |
| Sensitive fields | 71 |
| Sensitive fields guarded | 71 / 71 (100%) |
| Page actions guarded | 134 / 134 |
| Native command specs guarded | 36 / 36 |
| Page query specs guarded | 155 / 155 |
| Blood-availability policy fields | 2 |
| Prescribing policy fields | 24 |
| Payment policy fields | 3 |
| Role-matrix policy fields | 3 |

Run the gate with:

```bash
.venv/bin/python tests/permission_coverage.py
```

The gate fails if a sensitive field loses its guard, any of the four key
policies weakens, a page action, native command or page query stops declaring a
permission, or a baseline count falls.

## Role x area summary

Legend: **Yes** = the role's default bundle supports the ordinary work in that
area; **Part** = read-only or a subset of actions; **No** = the page or action is
denied. Field-level exceptions are in the per-role sections.

| Role | Patients | Records | Labs | Radiology | Medications | Pharmacy | Nursing | Vitals | Blood bank | Emergency |
|---|---|---|---|---|---|---|---|---|---|---|
| Admin | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Doctor | Yes | Yes | Yes | Yes | Yes | Part | Part | Yes | Part | Yes |
| Nurse | Yes | Part | Part | Part | No | Part | Yes | Yes | Part | Part |
| Receptionist | Yes | No | No | No | No | No | No | No | No | Part |
| Lab Technician | Part | Part | Part | No | No | No | No | No | Part | Part |
| Blood Bank Doctor | Part | Part | Part | No | No | No | No | No | Yes | Part |
| Pharmacist | Part | Part | No | No | Part | Yes | No | No | No | Part |
| User | Part | No | No | No | No | No | No | No | No | Part |

| Role | Queue | Finance | RCM | Reports | Core | Forms | System | Staff | Appointments | Beds |
|---|---|---|---|---|---|---|---|---|---|---|
| Admin | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes |
| Doctor | Yes | Part | Part | Yes | Part | Part | No | Part | Yes | Part |
| Nurse | Part | Part | Part | No | Part | Part | No | Part | Yes | Part |
| Receptionist | Yes | Yes | Part | No | Part | Part | No | No | Yes | Part |
| Lab Technician | Part | No | No | No | No | Part | No | Part | No | Part |
| Blood Bank Doctor | Part | No | No | No | No | Part | No | Part | No | Part |
| Pharmacist | Part | No | No | No | No | Part | No | Part | No | Part |
| User | Part | No | No | No | No | Part | No | No | No | Part |

## Admin

**Bundle:** all 79 capabilities. This is the only default role with
`manage_system`, `manage_roles`, `manage_wards`, `manage_claims`,
`manage_authorizations` and every financial capability.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | Register, edit, deactivate, merge, view | None | All patient fields; merge confirmation fields. |
| Records | View, create, update, prescribe, print | None | All record fields, including the `medications` repeater, diagnosis/treatment repeaters and embedded vital signs. |
| Labs | Worklist, order, bulk order, result entry | None | All order and result fields. |
| Radiology | Worklist, order, report, perform, exam catalogue | None | All order/report fields and `is_active` catalogue fields. |
| Medications | Bulk prescribing and patient medication list | None | All prescribing fields. |
| Pharmacy | Queue, prepare, dispense, receive, adjust, history | None | All dispense and stock fields. |
| Nursing | View, create, log and stop nursing orders | None | All order, outcome and note fields. |
| Vitals | Due, collect, recent | None | All measurement fields and `record_vitals`-guarded entry fields. |
| Blood bank | Request, availability, issue, transfuse, cancel | None | Availability editable; all request, issue and cancellation fields. |
| Emergency | Board, triage, zone, order, admit, discharge, encounters | None | All triage, zone, disposition and admission fields. |
| Queue | Add, call, complete | None | All queue entry fields. |
| Finance | Billing, invoice, payment, deposits, financial reports | None | Payment amount/method/paid amount, deposit amount/method and line items all editable. |
| RCM | Claims, charge, scrub, submit, response, resubmit, payers, prior auth | None | Claim decision, approved amount, denial reason and prior-auth decision fields editable. |
| Reports | All report tabs, certificates, builder, exports | None | All report filters and certificate fields; export buttons enabled. |
| Core | Dynamic records and the metadata/table builder | None | All dynamic record fields and builder/relationship fields. |
| Forms | Builder, fields, sections, submissions, approvals | None | All builder fields and submission status fields. |
| System | Modules, quick actions, menu, widgets, settings, clinics, catalogues | None | All system, catalogue, clinic and widget fields. |
| Staff | Directory, create/edit staff, roles, password reset, status | None | `role_id`, `is_active`, `password` and role-permission checkboxes editable. |
| Appointments | Book, edit, check in, leave calendar | None | All booking fields; create `status` is fixed as `scheduled`. |
| Beds | Ward/room/bed setup, assign, release, status | None | All ward/room/bed setup and assignment fields. |

## Doctor

**Bundle:** 54 capabilities. Clinical breadth, but no system, role, ward-setup,
stock, deposit, claims-decision or blood-availability capability. `manage_beds`
is granted, `manage_wards` is not.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | Register, edit, merge, view, view staff | Deactivate patient | All registration fields and merge confirmation; no deactivate control. |
| Records | View, create, update, print, prescribe, record vitals | None | Full record form, including the `medications` repeater and vital signs. |
| Labs | Worklist, order, bulk order, result entry, result read | None | All order and result fields. |
| Radiology | Worklist, order, report, perform | Exam catalogue maintenance | Order/report fields editable; `is_active` exam fields denied. |
| Medications | Bulk prescribing, patient medication list, administer | None | All prescribing fields; `medication_name`/dosage/route/frequency/quantity editable. |
| Pharmacy | View queue, stock and history; prepare and dispense | Receive/adjust stock | Dispense quantity, dispensary and notes editable; stock receive/adjust denied. |
| Nursing | View nursing orders and worklists | Create/log/stop nursing orders | Nursing forms are read-only or hidden; no `order_nursing`/`log_nursing`. |
| Vitals | View and record | None | All measurement fields editable. |
| Blood bank | View requests, request blood | Edit availability, issue, transfuse, cancel | `availability` is readonly with only the `unknown` option; issue/transfuse/cancel actions hidden. |
| Emergency | Triage, zone, order, admit, discharge, encounters | None | All triage, zone, admission and discharge fields editable. |
| Queue | Add, call, complete | None | All queue actions available. |
| Finance | View bills, payments and financial reports | Create/edit bill, take payment, manage deposits | Payment amount/method and paid amount are hidden or readonly; no invoice line editing. |
| RCM | View claims, claim detail, authorizations, payers, rules | Create/charge claim, scrub/submit/respond/resubmit, payer setup, auth decisions | Claim `status`/`approved_amount`/`denial_reason` and auth decision fields are readonly or hidden because `manage_claims`/`manage_authorizations` are absent. |
| Reports | All clinical and financial report tabs, certificates, exports | None | All report filters and export buttons available. |
| Core | Dynamic records (`core.data`) | Table/field/relationship builder (`core.tables`) | Dynamic record fields editable; builder needs `manage_system` + `manage_data`. |
| Forms | View/approve submissions, submit forms | Build templates/fields/sections | Builder fields denied; submission status editable with `approve_submissions`. |
| System | None | System admin, settings, clinics, catalogues | No system or catalogue fields. |
| Staff | View directory and staff detail | Create/edit staff, roles, reset password, toggle status | `role_id`, `is_active`, `password` and role checkboxes hidden. |
| Appointments | View, book, edit, check in, clinician leave | None | Create `status` fixed `scheduled`; edit clinician/clinic/status allowed because the role has both `edit_appointment` and `view_medical_records`; clinician leave is open for the same reason. |
| Beds | Bed board/list, assign, release, status | Ward/room/bed setup | Assignment fields editable; `is_active` and ward/room setup fields require `manage_wards`. |

## Nurse

**Bundle:** 39 capabilities. Strong ward role: records/vitals, medication
administration, nursing, triage and bed assignment. No prescribing, lab ordering,
radiology ordering/reporting, stock, billing write, or blood issue.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | Register, edit, merge, view | Deactivate patient | All registration fields and merge confirmation; no deactivate control. |
| Records | View, create, record vitals, print | Update medical record, prescribe | Record creation fields editable; the `medications` repeater and medication list column are hidden without `prescribe_medication`. |
| Labs | Worklist and result entry/read | Order/bulk order | Result entry fields editable; order and bulk tabs denied. |
| Radiology | View worklist, catalogue and detail | Order or report imaging | Radiology forms are read-only; no order/report action. |
| Medications | Medication administration worklist (`administer_medication`) | Bulk prescribing, patient medication list (`view_medication`) | Administration outcome/reason/notes editable; prescription fields hidden without `prescribe_medication`. |
| Pharmacy | View queue/stock/history; prepare and dispense | Receive/adjust stock | Dispense fields editable; stock receive/adjust denied. |
| Nursing | View, create, log and stop orders | None | All nursing order, outcome and note fields editable. |
| Vitals | View due/recent, collect | None | All measurement fields editable. |
| Blood bank | View requests, request blood | Edit availability, issue, transfuse, cancel | Request fields editable; availability readonly with only `unknown`; issue/transfuse/cancel hidden. |
| Emergency | Board, triage, zone | Order services, admit, discharge, new encounter | Triage and zone fields editable; order/admit/discharge forms denied. |
| Queue | Call and complete | Add queue entry | Call/complete actions only. |
| Finance | View bills and payments | Create/edit bill, take payment, deposits, financial reports | Payment and deposit fields hidden. |
| RCM | View claims, authorizations, payers, rules | Create/charge claim, manage claims/auth | Claim and auth decision fields readonly or hidden. |
| Reports | None | All reports and exports | No report fields. |
| Core | Dynamic records (`core.data`) | Table builder (`core.tables`) | Dynamic record fields editable; builder denied. |
| Forms | Submit forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | View directory and staff detail | Create/edit staff, roles, reset password, toggle status | Staff write fields hidden. |
| Appointments | View, book, edit, check in, clinician leave | None | Booking fields editable; check-in and the clinician leave calendar are allowed with `edit_appointment` + `view_medical_records`. |
| Beds | Bed board/list, assign, release, status | Ward/room/bed setup | Assignment fields editable; ward/room setup and `is_active` denied. |

## Receptionist

**Bundle:** 22 capabilities. Front desk: registration, appointments, billing,
payments, deposits, queue and workflow submission. No clinical read access, no
labs, radiology, pharmacy, nursing, vitals or blood bank.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | Register, edit, deactivate, merge, view | None | All registration fields, including deactivate and merge confirmation. |
| Records | None | View/create/update medical records | No clinical record fields. |
| Labs | None | Worklist, ordering, results | No lab fields. |
| Radiology | None | Worklist, ordering, reporting | No radiology fields. |
| Medications | None | Prescribing and medication lists | No medication fields. |
| Pharmacy | None | Queue, dispense, stock | No pharmacy fields. |
| Nursing | None | Nursing orders and worklists | No nursing fields. |
| Vitals | None | Vitals due/collect/recent | No vital-sign fields. |
| Blood bank | None | Requests, availability, issue | No blood-bank fields. |
| Emergency | Read board, visits, admissions and encounter lists via `view_patients` | Triage, zone, order, admit, discharge, new encounter | Emergency clinical forms hidden; only read surfaces open. |
| Queue | Add, call, complete | None | All queue entry fields. |
| Finance | Billing list/new/edit/payment, deposits, payments | Financial reports | `payment_amount`, `payment_method`, `paid_amount` editable with `process_payment`; deposit amount/method editable with `manage_deposits`; invoice lines editable with `edit_bill`. |
| RCM | View claims/authorizations/payers/rules; create claim, charge, request prior auth | Scrub/submit/respond/resubmit, payer setup, auth decisions | Claim decision/status fields and auth decision fields hidden; claim and charge fields editable with `create_bill`. |
| Reports | None | All reports and exports | No report fields. |
| Core | Dynamic records (`core.data`) | Table builder (`core.tables`) | Dynamic record fields editable; builder requires `manage_system` + `manage_data`. |
| Forms | Submit rendered forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | None | Directory and role administration | No staff fields. |
| Appointments | View, book, edit | Check in, clinician leave | Create `status` fixed `scheduled`; clinician/clinic/status edit fields require both `edit_appointment` and `view_medical_records`, so a front-desk payload is stripped. Check-in and the clinician leave calendar need both capabilities and are denied. |
| Beds | Bed board/list view | Ward/room/bed setup, assign, release, status | Read-only bed surfaces. |

## Lab Technician

**Bundle:** 13 capabilities. Laboratory results plus blood availability/issue;
no ordering, radiology, pharmacy, vitals or finance.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | View | Register/edit/deactivate | Patient fields readonly. |
| Records | View medical records | Create/update records, record vitals | Record forms hidden; only read surfaces. |
| Labs | View worklist and results, enter results | Order/bulk order | Result fields editable; order and bulk tabs denied. |
| Radiology | None | Worklist, order, report | No radiology fields. |
| Medications | None | Prescribing and medication lists | No medication fields. |
| Pharmacy | None | Queue, dispense, stock | No pharmacy fields. |
| Nursing | None | Nursing orders and worklists | No nursing fields. |
| Vitals | None | Vitals due/collect/recent | No vital-sign fields. |
| Blood bank | View requests, update availability, issue units | Request, transfuse, cancel | Availability editable with `manage_blood_availability`; issue action available; request fields and transfuse/cancel hidden. |
| Emergency | Read board/visits/admissions/encounters via `view_patients` | Triage, zone, order, admit, discharge, new encounter | Only read surfaces. |
| Queue | View queue list | Add/call/complete | No queue writes. |
| Finance | None | Billing, payments, deposits, reports | No finance fields. |
| RCM | None | Claims and authorizations | No RCM fields. |
| Reports | None | All reports and exports | No report fields. |
| Core | None | Dynamic records and builder | No core fields. |
| Forms | Submit rendered forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | View directory and staff detail | Create/edit staff, roles, reset password, toggle status | Staff write fields hidden. |
| Appointments | None | Appointment scheduling | No appointment fields. |
| Beds | Bed board/list view | Ward/room/bed setup, assign, release, status | Read-only bed surfaces. |

## Blood Bank Doctor

**Bundle:** 14 capabilities. Full blood-bank lifecycle plus investigation result
entry and referral read. No lab test worklist, radiology, pharmacy, vitals or
finance.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | View | Register/edit/deactivate | Patient fields readonly. |
| Records | View medical records | Create/update records, record vitals | Record forms hidden. |
| Labs | Read/record investigation results (`clinical.results`) | Lab test worklist, ordering, bulk order | Result entry fields editable via `record_result`; lab-order fields denied. |
| Radiology | None | Worklist, order, report | No radiology fields. |
| Medications | None | Prescribing and medication lists | No medication fields. |
| Pharmacy | None | Queue, dispense, stock | No pharmacy fields. |
| Nursing | None | Nursing orders and worklists | No nursing fields. |
| Vitals | None | Vitals due/collect/recent | No vital-sign fields. |
| Blood bank | Request, availability, issue, transfuse, cancel | None | All request fields, availability and unit-status transitions editable. |
| Emergency | Read board/visits/admissions/encounters via `view_patients` | Triage, zone, order, admit, discharge, new encounter | Only read surfaces. |
| Queue | View queue list | Add/call/complete | No queue writes. |
| Finance | None | Billing, payments, deposits, reports | No finance fields. |
| RCM | None | Claims and authorizations | No RCM fields. |
| Reports | None | All reports and exports | No report fields. |
| Core | None | Dynamic records and builder | No core fields. |
| Forms | Submit rendered forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | View directory and staff detail | Create/edit staff, roles, reset password, toggle status | Staff write fields hidden. |
| Appointments | None | Appointment scheduling | No appointment fields. |
| Beds | Bed board/list view | Ward/room/bed setup, assign, release, status | Read-only bed surfaces. |

## Pharmacist

**Bundle:** 10 capabilities. Medication catalogue read, dispensing and stock;
no prescribing, administration, clinical records or finance.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | View | Register/edit/deactivate | Patient fields readonly. |
| Records | View medical records | Create/update records, record vitals, prescribe | Record forms hidden; medication list read only. |
| Labs | None | Worklist, ordering, results | No lab fields. |
| Radiology | None | Worklist, order, report | No radiology fields. |
| Medications | View medication lists (`view_medication`) | Bulk prescribing, prescribe medication | No prescription editing; the `medications` repeater is hidden. |
| Pharmacy | Queue, prepare, dispense, receive, adjust, history | None | All dispense and stock fields editable (`dispense_medication`, `manage_pharmacy_stock`, `manage_medication_stock`). |
| Nursing | None | Nursing orders and worklists | No nursing fields. |
| Vitals | None | Vitals due/collect/recent | No vital-sign fields. |
| Blood bank | None | Requests, availability, issue | No blood-bank fields. |
| Emergency | Read board/visits/admissions/encounters via `view_patients` | Triage, zone, order, admit, discharge, new encounter | Only read surfaces. |
| Queue | View queue list | Add/call/complete | No queue writes. |
| Finance | None | Billing, payments, deposits, reports | No finance fields. |
| RCM | None | Claims and authorizations | No RCM fields. |
| Reports | None | All reports and exports | No report fields. |
| Core | None | Dynamic records and builder | No core fields. |
| Forms | Submit rendered forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | View directory and staff detail | Create/edit staff, roles, reset password, toggle status | Staff write fields hidden. |
| Appointments | None | Appointment scheduling | No appointment fields. |
| Beds | Bed board/list view | Ward/room/bed setup, assign, release, status | Read-only bed surfaces. |

## User

**Bundle:** 3 capabilities: `view_dashboard`, `view_patients`, `submit_forms`.
Read-only patient surfaces and form submission. Every clinical, financial,
administrative and write capability is denied.

| Area | Allowed | Denied | Field-level rules |
|---|---|---|---|
| Patients | View directory/detail | Register/edit/deactivate/merge | Patient fields readonly. |
| Records | None | View/create/update medical records | No record fields. |
| Labs | None | Worklist, ordering, results | No lab fields. |
| Radiology | None | Worklist, order, report | No radiology fields. |
| Medications | None | Prescribing and medication lists | No medication fields. |
| Pharmacy | None | Queue, dispense, stock | No pharmacy fields. |
| Nursing | None | Nursing orders and worklists | No nursing fields. |
| Vitals | None | Vitals due/collect/recent | No vital-sign fields. |
| Blood bank | None | Requests, availability, issue | No blood-bank fields. |
| Emergency | Read board/visits/admissions/encounters via `view_patients` | Triage, zone, order, admit, discharge, new encounter | Only read surfaces. |
| Queue | View queue list | Add/call/complete | No queue writes. |
| Finance | None | Billing, payments, deposits, reports | No finance fields. |
| RCM | None | Claims and authorizations | No RCM fields. |
| Reports | None | All reports and exports | No report fields. |
| Core | None | Dynamic records and builder | No core fields. |
| Forms | Submit rendered forms | Build forms, view/approve submissions | Only rendered form fields. |
| System | None | System admin, settings, clinics, catalogues | No system fields. |
| Staff | None | Directory and role administration | No staff fields. |
| Appointments | None | Appointment scheduling | No appointment fields. |
| Beds | Bed board/list view | Ward/room/bed setup, assign, release, status | Read-only bed surfaces. |

## Role administration

Role and permission administration is intentionally narrow:

- `manage_roles` is granted to **Admin** only.
- `system.admin` tabs `roles` and `permissions` require `manage_roles`.
- `staff.directory` tabs `roles`, `role-new` and `role-edit` require
  `manage_roles`.
- The actions `system.role.permissions`, `staff.role.create` and
  `staff.role.update` require `manage_roles`.
- The `permissions` checkbox matrix and `role_id` fields carry
  `edit_permission: manage_roles`.
- `manage_system`, `manage_data`, `create_user` or `edit_user` alone do **not**
  open the role matrix.

`tests/permission_coverage.py` asserts these role-matrix points directly, so a
future YAML edit cannot quietly widen role administration.
