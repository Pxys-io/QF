# QF write migration — Plan 19

**Purpose:** move feature orchestration out of Python action commands and into
Qrokflow native command specs, while keeping domain services and connectors in
Python. This is the write-side companion to Plan 16 (query migration) and
Plan 17/18 (permissions).

**Baseline at `283c578`:** 134 resolved action commands — YAML 43 (32.1%),
Python 91 (67.9%). 85 unique Python command names are reachable from page
actions; the rest are shared handlers such as `appointment.checkin` and
`settings.operations.save`.

**Target:** migrate every command that is pure orchestration/CRUD. Keep the
domain services that own money, stock, claims, encounter creation, queue
enqueueing, password hashing, DDL or notifications.

## 1. Boundary rule

Migrate when the behaviour is expressible with the delivered native command
contract:

- `operation: create | update | upsert | soft_delete | delete`
- `model`, `lookup`, `upsert`, `upsert_key`, `unique`, `key`, `create_only`
- `fields`, `defaults`, `set`, `required`, `validate`, `validate_fields`
- `children` (conditional related records, child uniqueness)
- `related`, `result`, `events`, `audit`
- `session` state, `operation: settings`
- expressions/transforms already delivered (`int`, `choices`, `decimal`,
  `datetime`, `number_series`, `flatten_dict`, `collect`, ...)

Keep in Python when the command owns:

- financial ledger, payments, deposits, invoices, receipts, claim scrub/submit/
  response/resubmit, prior authorisation decisions
- pharmacy stock movements and dispensing
- service-queue enqueueing, encounter creation/numbering, patient registration
  and merge
- DDL / MetaTable schema sync (`core.table.save`, `core.sync`, `core.field.*`)
- form submission with dynamic field validation
- password hashing/reset
- notifications or external connectors that QF `events`/`audit` do not cover

If a command needs a new generic primitive, log it in Plan 16 §6 and stop that
item; do not invent a page-specific callback.

## 2. Ownership (disjoint)

| Agent | Page YAML | Python capability modules | Shared language |
|---|---|---|---|
| M1 | `clinical_records`, `clinical_labs`, `clinical_vitals`, `clinical_medications`, `clinical_pharmacy` | `clinical.py`, `pharmacy.py`, `nursing.py` | log requests to Q1 |
| M2 | `patient_list`, `patient_workspace`, `home_dashboard`, `care_worklists`, `care_chat`, `clinical_results`, `clinical_referrals`, `clinical_queue`, `clinical_bloodbank` | `patient.py`, `profile.py`, `chat.py`, `encounter.py` | log requests to Q1 |
| M3 | `financial_billing`, `rcm_overview`, `reports_overview`, `clinical_beds`, `clinical_leave`, `settings_operations`, `settings_organisation` | `financial.py`, `billing.py`, `rcm.py`, `locations.py`, `operations.py` | log requests to Q1 |
| M4 | `core_tables`, `core_data`, `forms_builder`, `system_admin`, `emergency_board`, `emergency_admissions`, `emergency_encounters`, `staff_directory`, `clinical_clinics`, `clinical_radiology`, `clinical_appointments` | `core.py`, `forms.py`, `system.py`, `staff.py`, `emergency.py`, `workflows.py`, `features.py` | log requests to Q1 |

Only Q1 (the query/language steward) edits `hms/services/qf_language.py` and
`hms/capabilities/queries.py`. M1-M4 log primitive requests in Plan 16 §6.
No agent edits `hms/services/qf_permissions.py`, `hms/services/pages.py`,
templates, `hms/permissions.py`, `migrations/`, `.env` or the live database.

## 3. Inventory and status

`MIGRATE` = expected to move. `KEEP` = domain service, document the reason.
`ASSESS` = agent decides from the source; if kept, write the reason.


| Owner | File | Action | Command | Python module | Suggested | Status |
|---|---|---|---|---|---|---|
| M1 | `clinical_labs.yaml` | `lab.bulk_create` | `lab.bulk_create` | `hms.capabilities.clinical` | KEEP | done — service bridge (encounter reuse + lab queue + charge) |
| M1 | `clinical_labs.yaml` | `lab.create` | `lab.create` | `hms.capabilities.clinical` | ASSESS | done — service bridge (encounter reuse + lab queue + charge) |
| M1 | `clinical_medications.yaml` | `medication.bulk` | `medication.bulk` | `hms.capabilities.clinical` | KEEP | done — service bridge (record + dispense lines + pharmacy queue) |
| M1 | `clinical_pharmacy.yaml` | `pharmacy.dispense` | `pharmacy.dispense` | `hms.capabilities.pharmacy` | KEEP | done — service bridge (FEFO stock ledger + queue completion) |
| M1 | `clinical_pharmacy.yaml` | `pharmacy.stock.adjust` | `pharmacy.stock.adjust` | `hms.capabilities.pharmacy` | KEEP | done — service bridge (stock movement + audit) |
| M1 | `clinical_pharmacy.yaml` | `pharmacy.stock.receive` | `pharmacy.stock.receive` | `hms.capabilities.pharmacy` | KEEP | done — service bridge (batch matching + stock movement + audit) |
| M1 | `clinical_records.yaml` | `medical_record.create` | `medical_record.create` | `hms.capabilities.clinical` | MIGRATE | done — service bridge (encounter + dispense lines + events + charge) |
| M1 | `clinical_records.yaml` | `medical_record.update` | `medical_record.update` | `hms.capabilities.clinical` | MIGRATE | done — service bridge (nested payload + dispense-line sync) |
| M1 | `clinical_records.yaml` | `vitals.record` | `vitals.record` | `hms.capabilities.features` | ASSESS | done — service bridge (observation + chart entry + encounter event) |
| M2 | `care_chat.yaml` | `chat.message.send` | `chat.message.send` | `hms.capabilities.chat` | MIGRATE | done — service (room activity/participant join) |
| M2 | `care_chat.yaml` | `chat.patient.start` | `chat.patient.start` | `hms.capabilities.chat` | MIGRATE | done — service (room reuse/system message) |
| M2 | `care_worklists.yaml` | `appointment.checkin` | `appointment.checkin` | `hms.capabilities.clinical` | ASSESS | done — service (encounter+queue+event) |
| M2 | `care_worklists.yaml` | `pharmacy.mark_unavailable` | `pharmacy.mark_unavailable` | `hms.capabilities.pharmacy` | MIGRATE | done — service (pharmacy queue completion) |
| M2 | `clinical_bloodbank.yaml` | `blood.request` | `blood.request` | `hms.capabilities.features` | ASSESS | done — service (encounter+blood-bank queue) |
| M2 | `clinical_queue.yaml` | `queue.add` | `queue.add` | `hms.capabilities.features` | ASSESS | done — service (encounter+queue de-dupe) |
| M2 | `clinical_referrals.yaml` | `referral.create` | `referral.create` | `hms.capabilities.features` | MIGRATE | done — service (encounter reuse) |
| M2 | `clinical_results.yaml` | `result.record` | `result.record` | `hms.capabilities.features` | KEEP | done — service (encounter reuse) |
| M2 | `patient_list.yaml` | `patient.create` | `patient.register` | `hms.capabilities.patient` | KEEP | done — service (MRN+encounter/queue/bill/chat bootstrap) |
| M2 | `patient_list.yaml` | `patient.update` | `patient.update` | `hms.capabilities.patient` | MIGRATE | done — native |
| M2 | `patient_workspace.yaml` | `nursing.order.create` | `nursing.order.create` | `hms.capabilities.nursing` | MIGRATE | done — service (encounter reuse+audit) |
| M2 | `patient_workspace.yaml` | `patient.clear_context` | `patient.clear_context` | `hms.capabilities.patient` | MIGRATE | done — service (session-only, no write row) |
| M2 | `patient_workspace.yaml` | `patient.merge` | `patient.merge` | `hms.capabilities.patient` | KEEP | done — service (re-points every related table) |
| M2 | `patient_workspace.yaml` | `patient.merge.preview` | `patient.merge.preview` | `hms.capabilities.patient` | ASSESS | done — service (validation-only preview) |
| M2 | `patient_workspace.yaml` | `patient.profile.save` | `patient.profile.save` | `hms.capabilities.profile` | MIGRATE | done — native |
| M2 | `patient_workspace.yaml` | `patient.set_context` | `patient.set_context` | `hms.capabilities.patient` | MIGRATE | done — native (session primitive) |
| M2 | `patient_workspace.yaml` | `patient.view` | `patient.view` | `hms.capabilities.patient` | MIGRATE | done — service (synthetic audit value) |
| M3 | `clinical_beds.yaml` | `bed.assign` | `bed.assign` | `hms.capabilities.locations` | MIGRATE | done (service bridge: encounter admission) |
| M3 | `clinical_beds.yaml` | `bed.release` | `bed.release` | `hms.capabilities.locations` | MIGRATE | done (service bridge: encounter event) |
| M3 | `clinical_beds.yaml` | `bed.save` | `bed.save` | `hms.capabilities.locations` | MIGRATE | done (service bridge: case-insensitive uniqueness) |
| M3 | `clinical_beds.yaml` | `room.save` | `room.save` | `hms.capabilities.locations` | MIGRATE | done (service bridge: case-insensitive uniqueness) |
| M3 | `clinical_beds.yaml` | `ward.save` | `ward.save` | `hms.capabilities.locations` | MIGRATE | done (service bridge: case-insensitive uniqueness) |
| M3 | `clinical_leave.yaml` | `leave.create` | `leave.create` | `hms.capabilities.clinical` | MIGRATE | done (native QF) |
| M3 | `financial_billing.yaml` | `billing.deposit.receive` | `billing.deposit.receive` | `hms.capabilities.financial` | KEEP | done (service bridge: deposit ledger + receipt) |
| M3 | `financial_billing.yaml` | `billing.deposit.refund` | `billing.deposit.refund` | `hms.capabilities.financial` | KEEP | done (service bridge: deposit ledger + receipt) |
| M3 | `financial_billing.yaml` | `billing.invoice.create` | `billing.invoice.create` | `hms.capabilities.financial` | KEEP | done (service bridge: invoice numbering + lines) |
| M3 | `financial_billing.yaml` | `billing.invoice.payment` | `billing.invoice.payment` | `hms.capabilities.financial` | KEEP | done (service bridge: payment ledger + receipt) |
| M3 | `financial_billing.yaml` | `billing.invoice.update` | `billing.invoice.update` | `hms.capabilities.financial` | KEEP | done (service bridge: line recalc + claim sync) |
| M3 | `financial_billing.yaml` | `rcm.claim.from_bill` | `rcm.claim.from_bill` | `hms.capabilities.rcm` | KEEP | done (service bridge: claim lifecycle) |
| M3 | `rcm_overview.yaml` | `rcm.auth.decide` | `rcm.auth.decide` | `hms.capabilities.rcm` | ASSESS | done (native QF) |
| M3 | `rcm_overview.yaml` | `rcm.auth.request` | `rcm.auth.request` | `hms.capabilities.rcm` | ASSESS | done (service bridge: prior-auth numbering) |
| M3 | `rcm_overview.yaml` | `rcm.charge` | `rcm.claim.charge` | `hms.capabilities.rcm` | ASSESS | done (service bridge: charge capture + ledger) |
| M3 | `rcm_overview.yaml` | `rcm.claim.create` | `rcm.claim.create` | `hms.capabilities.rcm` | ASSESS | done (service bridge: claim numbering + lines) |
| M3 | `rcm_overview.yaml` | `rcm.invoice` | `rcm.claim.invoice` | `hms.capabilities.rcm` | ASSESS | done (service bridge: invoice generation) |
| M3 | `rcm_overview.yaml` | `rcm.response` | `rcm.claim.response` | `hms.capabilities.rcm` | ASSESS | done (service bridge: claim state + event) |
| M3 | `rcm_overview.yaml` | `rcm.resubmit` | `rcm.claim.resubmit` | `hms.capabilities.rcm` | ASSESS | done (service bridge: claim state + event) |
| M3 | `rcm_overview.yaml` | `rcm.scrub` | `rcm.claim.scrub` | `hms.capabilities.rcm` | ASSESS | done (service bridge: scrub + claim state) |
| M3 | `rcm_overview.yaml` | `rcm.submit` | `rcm.claim.submit` | `hms.capabilities.rcm` | ASSESS | done (service bridge: submit + invoice) |
| M3 | `settings_operations.yaml` | `settings.operations.save` | `settings.operations.save` | `hms.capabilities.operations` | MIGRATE | done (native QF) |
| M4 | `clinical_appointments.yaml` | `appointment.create` | `appointment.create` | `hms.capabilities.clinical` | MIGRATE | done — service (slot conflict + auto-charge) |
| M4 | `clinical_appointments.yaml` | `appointment.update` | `appointment.update` | `hms.capabilities.clinical` | MIGRATE | done — service (slot-conflict guard) |
| M4 | `clinical_clinics.yaml` | `clinic.holiday_add` | `clinic.holiday_add` | `hms.capabilities.clinical` | MIGRATE | done — native (composite upsert) |
| M4 | `clinical_clinics.yaml` | `clinic.save` | `clinic.save` | `hms.capabilities.clinical` | MIGRATE | done — service (slug + HH:MM/slot/working-day validation) |
| M4 | `clinical_clinics.yaml` | `clinic.schedule_save` | `clinic.schedule` | `hms.capabilities.clinical` | MIGRATE | done — service (schedule YAML validation) |
| M4 | `clinical_radiology.yaml` | `radiology.order` | `radiology.order` | `hms.capabilities.features` | ASSESS | done — service (encounter + quota + queue + charge) |
| M4 | `clinical_radiology.yaml` | `radiology.report` | `radiology.report` | `hms.capabilities.features` | MIGRATE | done — native |
| M4 | `core_data.yaml` | `core.record.create` | `core.record.create` | `hms.capabilities.core` | ASSESS | done — service (dynamic MetaTable model + uploads/coercion) |
| M4 | `core_data.yaml` | `core.record.delete` | `core.record.delete` | `hms.capabilities.core` | ASSESS | done — service (dynamic soft delete + audit) |
| M4 | `core_data.yaml` | `core.record.update` | `core.record.update` | `hms.capabilities.core` | ASSESS | done — service (dynamic model + type coercion + audit) |
| M4 | `core_tables.yaml` | `core.field.delete` | `core.field.delete` | `hms.capabilities.core` | KEEP | done — service (DDL column migration + soft delete) |
| M4 | `core_tables.yaml` | `core.field.save` | `core.field.save` | `hms.capabilities.core` | KEEP | done — service (MetaField + physical column DDL) |
| M4 | `core_tables.yaml` | `core.sync` | `core.table.sync` | `hms.capabilities.core` | KEEP | done — service (physical DDL sync) |
| M4 | `core_tables.yaml` | `core.table.save` | `core.table.save` | `hms.capabilities.core` | KEEP | done — service (MetaTable + physical table DDL) |
| M4 | `emergency_admissions.yaml` | `emergency.admission.create` | `emergency.admission.create` | `hms.capabilities.emergency` | ASSESS | done — service (encounter + bed + charge) |
| M4 | `emergency_admissions.yaml` | `encounter.discharge` | `encounter.discharge` | `hms.capabilities.emergency` | MIGRATE | done — service (bed release + encounter event) |
| M4 | `emergency_admissions.yaml` | `encounter.move` | `encounter.move` | `hms.capabilities.emergency` | MIGRATE | done — service (bed release/occupy + event) |
| M4 | `emergency_admissions.yaml` | `encounter.transfer` | `encounter.transfer` | `hms.capabilities.emergency` | MIGRATE | done — service (bed release + event) |
| M4 | `emergency_board.yaml` | `emergency.admit` | `emergency.admit` | `hms.capabilities.emergency` | ASSESS | done — service (inpatient encounter + charge) |
| M4 | `emergency_board.yaml` | `emergency.discharge` | `emergency.discharge` | `hms.capabilities.emergency` | MIGRATE | done — native (encounter event) |
| M4 | `emergency_board.yaml` | `emergency.order` | `emergency.order` | `hms.capabilities.emergency` | KEEP | done — service (lab row + imaging event + charge) |
| M4 | `emergency_board.yaml` | `emergency.triage` | `emergency.triage` | `hms.capabilities.emergency` | MIGRATE | done — service (vital-sign merge + event) |
| M4 | `emergency_board.yaml` | `emergency.visit.create` | `emergency.visit.create` | `hms.capabilities.emergency` | KEEP | done — service (encounter numbering + queue + charge) |
| M4 | `emergency_board.yaml` | `emergency.zone` | `emergency.zone` | `hms.capabilities.emergency` | MIGRATE | done — native (zone validation + event) |
| M4 | `emergency_encounters.yaml` | `emergency.encounter.create` | `emergency.encounter.create` | `hms.capabilities.emergency` | KEEP | done — service (encounter numbering + queue + charge) |
| M4 | `forms_builder.yaml` | `forms.defaults.create` | `forms.defaults.create` | `hms.capabilities.forms` | KEEP | done — service (MetaTable field walk) |
| M4 | `forms_builder.yaml` | `forms.field.save` | `forms.field.save` | `hms.capabilities.forms` | MIGRATE | done — service (dynamic field_config assembly) |
| M4 | `forms_builder.yaml` | `forms.submit` | `forms.submit` | `hms.capabilities.forms` | KEEP | done — service (dynamic validation + uploads + snapshot) |
| M4 | `forms_builder.yaml` | `forms.template.save` | `forms.template.save` | `hms.capabilities.forms` | MIGRATE | done — native (create-only form_config) |
| M4 | `staff_directory.yaml` | `staff.reset_password` | `staff.user.reset_password` | `hms.capabilities.staff` | KEEP | done — service (password hashing) |
| M4 | `staff_directory.yaml` | `staff.role.create` | `staff.role.create` | `hms.capabilities.staff` | MIGRATE | done — native |
| M4 | `staff_directory.yaml` | `staff.role.update` | `staff.role.update` | `hms.capabilities.staff` | MIGRATE | done — native |
| M4 | `staff_directory.yaml` | `staff.toggle_status` | `staff.user.toggle_status` | `hms.capabilities.staff` | MIGRATE | done — service (last-admin guard) |
| M4 | `staff_directory.yaml` | `staff.user.create` | `staff.user.create` | `hms.capabilities.staff` | ASSESS | done — service (password hashing + OR uniqueness) |
| M4 | `staff_directory.yaml` | `staff.user.update` | `staff.user.update` | `hms.capabilities.staff` | MIGRATE | done — service (role/status permission guards) |
| M4 | `system_admin.yaml` | `system.role.permissions` | `system.role.permissions` | `hms.capabilities.system` | MIGRATE | done — service (permission matrix flattening) |
| M4 | `system_admin.yaml` | `system.widget.save` | `workflow.widget.save` | `hms.capabilities.workflows` | MIGRATE | done — service (widget security validation) |

Also service-wrapped though not page-action reachable (they count against function
purity): `emergency.admission.discharge` (`emergency_admissions.yaml`),
`workflow.start`, `workflow.task.complete`, `workflow.cancel`
(`system_admin.yaml`). The generic `pages.workflow_start` and
`pages.workflow_complete` routes now run through those QF specs.

**Total unique Python commands: 85.**

## 4. Agent protocol

1. Read Plan 16, Plan 17, Plan 19 and `AGENTS.md`.
2. Inspect every Python command in your scope with `inspect.getsource` / the
   capability module. Classify it `MIGRATE` or `KEEP` using §1.
3. For `MIGRATE`:
   - add a native command spec under the page YAML `commands:` section with the
     same command name, so YAML registration overrides Python at startup;
   - preserve `permission`, `required`, validation, defaults, audit, events,
     `redirect`/`message` on the page action;
   - add or extend a targeted test that exercises the allowed path and a denied
     tampered path; assert the database state, not just the status code;
   - keep the Python function until the YAML path is proven, then remove it only
     if `grep -rn "<name>"` shows no remaining Python/test imports.
4. For `KEEP`: add a one-line reason in the status column (e.g.
   “financial ledger + receipt numbering”). Do not migrate it.
5. Update the status column to `done` (migrated) or `kept` (reason).
6. Use an isolated DB per agent (`/tmp/qf-m1.db` … `/tmp/qf-m4.db`). Never run
   `tests/run_all.sh`; never reset the shared `instance/test-suite.db`; never
   touch the live DB or server.
7. Commit only your files with `flock -x /tmp/hms-git.lock` and a prefix:
   `[qf-m1]`, `[qf-m2]`, `[qf-m3]`, `[qf-m4]`. Never `git add -A`.
8. If a shared-language primitive is needed, append it to Plan 16 §6, mark the
   item `blocked`, and continue with the next item. M1 delivers and marks it.

## 5. Definition of done

- Every inventory row is `done` or `kept` with a reason.
- Every migrated command has a YAML spec and a targeted regression test.
- Permission coverage still passes: 71/71 sensitive fields, 134/134 actions,
  36/36 commands, 155/155 queries.
- The full suite + E2E passes in the lead checkout.
- The final report states YAML vs Python action-command percentages.
