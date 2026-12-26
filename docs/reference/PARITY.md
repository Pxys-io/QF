# HoloolHIS parity plan

Reference: [`holoolhis/JOURNEYS.md`](holoolhis/JOURNEYS.md) — 29 journeys captured read-only from the live
`boulaq.docuin.com` tenant on 4 Dec 2026.

Goal: **capability parity with a professional EMR/HIS, with fewer clicks and fewer
screens than the reference.** Parity is judged by whether a clinician, cashier or
administrator can complete the journey end to end — not by copying its page count.

---

## 1. Where we stand

Coverage is measured against the 28 module cards observed in HoloolHIS.

| HoloolHIS module | Ours | Status |
|---|---|---|
| Reception (arrival, appointments, queue, ticket) | `patient.list`, `clinical.appointments`, `clinical.queue`, `patient.workspace` | **Partial** — arrival and visit are two separate forms |
| Out-Patient / OPD (queue, reservation, payment) | `clinical.queue`, `patient.workspace`, `financial.billing` | **Partial** — no OPD day board, no per-clinic payment desk |
| Operation Theater (board, schedule, waiting list, rooms, WHO checklist) | `clinical.surgery` | **Covered** — board, case form, team, WHO checklist |
| Cardiac Cath (board, schedule, rooms, contrast) | — | **Missing** |
| Pharmacy (dispense, stock, returns, insurance) | `clinical.pharmacy`, `clinical.medications` | **Partial** — no batch/expiry, no returns, no insurance price list |
| Admission / IPD front office | `emergency.admissions`, `clinical.beds` | **Partial** — admission form is a tab, not a patient-first flow |
| ER (arrival, triage, zones, board) | `emergency.board`, `emergency.encounters` | **Covered** (ESI + zones + admit/discharge) |
| InPatient / nursing station | `care.worklists`, `clinical.vitals`, `clinical.beds` | **Partial** — no fluid balance, intake/output, turn chart, falls risk |
| ICU | `clinical.criticalcare` | **Covered** — unit board, ventilation, infusion, observations |
| NICU / PICU / CCU / Burn | `clinical.criticalcare` | **Covered** — unit types, incubator and birth weight |
| Laboratory (orders, pipeline, results, critical values, micro, TAT) | `clinical.labs`, `clinical.lab_pipeline`, `clinical.results` | **Covered** — specimen states, critical call-back, TAT; microbiology pending |
| Radiology / PACS (orders, report editor, viewer) | `clinical.radiology`, `clinical.radiology_reports` | **Covered** — versioned report signing/amendment; DICOM viewer widget pending |
| Blood bank (inventory units, crossmatch, issue, return) | `clinical.bloodbank`, `clinical.bloodbank_inventory` | **Covered** — units, expiry, crossmatch, issue/return/discard |
| Hemodialysis (schedule, sessions, machines, reports) | `clinical.dialysis` | **Covered** — machine board, sessions, dry weight |
| Medical Records / HIM (ROI, deficiency, coding) | `clinical.records` | **Partial** — no ROI requests, no chart deficiency queue |
| Staff Management | `staff.directory` | **Partial** — no shift roster, no credential/expiry tracking |
| Quality Control (incidents, RCA, audits, CAPA, policies) | — | **Missing** |
| Cleaning / Housekeeping (tasks, bed turnover, supplies) | `operations.housekeeping` | **Covered** — board, completion releases bed |
| Equipment (asset register, maintenance) | `operations.equipment` | **Covered** — register, service due, history |
| Clinical Insights (journey, progression, cost, ICD) | `reports.overview` | **Partial** — no patient-journey timeline, no cost/ICD analytics |
| Cash & Banking (shifts, reconciliation, cash flow) | `financial.billing` | **Partial** — no cashier shift/drawer, no bank reconciliation |
| My Workspace | `home.dashboard` | **Partial** — no per-user widget layout |
| Protocols / Training | — | **Missing** |
| Forms builder | `forms.builder` | **Covered** (reference has no equivalent) |
| QF builder / page studio | builder | **Covered** (reference has no equivalent) |

**Score after wave 1: 4 missing modules, 12 partial, 6 covered, 2 we have and the reference does not.**

---

## 2. Capability gaps that block parity

Ordered by clinical/financial risk.

1. **Surgery / OT** — no case, team, room, WHO checklist, implant or utilisation model.
2. **Critical-care units** — ICU/NICU/PICU/CCU/Burn have no unit board, no
   ventilator settings, no infusion pump record, no neonatal observations.
3. **Dialysis** — no machine, session, shift or dry-weight model.
4. **Blood bank inventory** — units, groups, components, crossmatch, issue/return, wastage.
5. **Laboratory pipeline** — specimen states, critical-value call-back, TAT clock.
6. **Radiology reporting** — report editor, signing, amendment, DICOM viewer widget.
7. **Chart deficiency / HIM** — missing signature, missing diagnosis, ROI release.
8. **Equipment** — asset register, preventive maintenance, calibration, downtime.
9. **Housekeeping** — bed-turnover tasks tied to bed state, quality score.
10. **Cashier shift & banking** — drawer open/close, denominations, variance, deposit.
11. **Quality & safety** — incident, RCA, CAPA, audit, policy register.
12. **Patient journey analytics** — timeline across encounters, cost and ICD views.
13. **One-screen arrival** — patient + visit + billing program in one submit.
14. **Nursing flowsheet** — intake/output, fluid balance, turns, falls, pressure injury.
15. **Protocols / training** — document library, acknowledgements, competency records.

---

## 3. Fewer clicks: design rules

The reference is sophisticated but verbose: a registration is a single long page with
~20 field interactions, an order is a modal chain, and most actions are reachable only
after selecting a row and re-entering a module. We keep the capability and remove the
navigation.

Rules every new QF page must follow:

1. **Search first.** One global patient search (`Ctrl+K`) opens the patient workspace
   with every role-appropriate action inline. No "find patient again" screens.
2. **One screen per task.** Patient + visit + payer in one form. Surgery case + team +
   room in one form. Bed + patient + expected stay in one form.
3. **Board before list.** Operational modules land on a board (rooms, beds, machines,
   cases) with row actions; lists are filters of that board, not separate destinations.
4. **Inline actions.** Call, start, complete, assign, dispense, collect are row actions.
   No drill-down → edit → back cycle.
5. **Defaults carry context.** Today, my unit, my clinic, my shift are preselected;
   filters persist per user.
6. **One modal maximum.** No modal opening a modal. Long forms become tabs in the
   same page, and the tab is addressable.
7. **Barcode as input.** Specimen, blood bag, wristband and asset scans fill the
   focused field; there is no "scan screen".
8. **Tab budget.** A page has ≤ 6 tabs; related records live in expandable details
   with domain-meaningful summaries (money totals, vitals trends, line items).
9. **Keyboard complete.** `/` focuses search, `Ctrl+K` palette, `Enter` submits,
   `Esc` closes, `g d` dashboard, `g p` patients.
10. **Every save is one contract.** A command validates, writes, audits and returns
    the redirect target in one call (QF command + Bend guard), so no "save then
    confirm then refresh" sequences.

### Click budget per journey

| Task | Reference (observed) | Our target |
|---|---|---|
| Register patient + open visit | open module → arrival → ~20 fields → register → separate visit step | 1 page, 1 submit, ≤ 8 required fields |
| Book appointment | module → schedule → new → patient modal → doctor → date → slot → type → save | 1 page, patient search + date + slot, 1 submit |
| Triage → bed | ER arrival → triage → zone → admit → bed page → assign | 2 steps: triage inline, bed assign from ER board |
| Lab order | patient → order composer → test picker → save → specimen | order from patient workspace, multi-test picker, 1 submit |
| Dispense | queue → select → prepare → confirm | dispense row action with stock check |
| Surgery case | OT → waiting list → register → schedule → room → team | one case form, board drag not required |
| Bed turnover | cleaning module → room → task → complete → bed page → release | complete cleaning releases the bed in the same command |
| Cashier close | billing → shift → denominations → deposit | one shift panel with variance and deposit |

---

## 4. Delivery waves

**Wave 1 — absent operational modules (done)**
- Surgery / Operating Theater: `surgery_cases`, `surgery_team`, `surgery_checklist`, `surgery_notes`; board + case form + status transitions.
- Hemodialysis: `dialysis_machines`, `dialysis_sessions`; today board + start/complete.
- Equipment: `equipment_assets`, `equipment_maintenance`; register + due/overdue board.
- Housekeeping: `housekeeping_tasks`; board by area/bed + complete (releases bed).
- One-screen arrival: patient + encounter + payer in one command. **Done** — the register form captures department, clinician and reason for visit and opens the visit, queue and draft invoice in one submit.

**Wave 2 — critical care and diagnostics depth (critical care done)**
- ICU/NICU/PICU/CCU/Burn unit boards (`care_units`, `ventilator_settings`, `infusions`, neonatal observations).
- Laboratory pipeline + critical values + TAT.
- Radiology report editor + DICOM widget.
- Blood bank units/crossmatch/issue.

**Wave 3 — revenue, HIM and safety**
- Cashier shift/banking, AR reconciliation.
- Chart deficiency + ROI release.
- Quality incidents/RCA/CAPA/audits.
- Staff roster and credential expiry.

**Wave 4 — intelligence and enablement**
- Patient journey timeline, cost/ICD analytics, unit utilisation.
- Protocols and training with acknowledgement tracking.
- Per-user workspace widgets.
- Arabic/RTL UI pass and print surfaces (tickets, labels, reports).


---

## 5. Platform extensions added for these modules

These are generic and reusable by any definition, not one-off screens:

| Extension | Contract | Proof |
|---|---|---|
| Generated-model relations | `qf/db/relations/*.yaml` entries with `name` and `backref` are materialised as SQLAlchemy relationships on schema-only models, with explicit `primaryjoin` and `foreign_keys`. | `SurgeryCases.patient`, `DialysisSessions.machine`, `EquipmentMaintenance.asset` used by page queries; `tests/qf_schema.py`, `tests/surgery.py`. |
| Generated-model indexes, uniques and defaults | Schema indexes, unique constraints and column defaults (including `current_timestamp`) are carried onto generated models. | `tests/qf_schema.py` compares every model index; fresh rows get `status`/`is_active` defaults. |
| Declarative Bend guard | A page command may declare `law:` plus `law_args:`; `run_command_spec` evaluates the law before any step or SQL. | `surgery.case.create`, `dialysis.session.create`, `equipment.maintenance.log`, `housekeeping.task.complete`; `tests/*` assert refusal. |
| Step-scoped lookups | Steps resolve `{data: field}`, `{expr: ...}` and `@step` references consistently, including `find` by id and conditional child updates. | `housekeeping.task.complete` releases the bed in the same command; `tests/housekeeping.py`. |


---

## 5. Definition of done per module

A module is on par only when all of these exist and pass:

- tables + relations in `qf/db/tables/`, applied by `apply_schema`;
- QF page with board/list/form/detail views and row actions;
- declarative commands with permission, required, validate and audit;
- Bend law for the write where a domain invariant exists;
- navigation entry and role permissions;
- a focused test that drives the page through QF (not a bespoke route);
- full suite green and public schema applied.
