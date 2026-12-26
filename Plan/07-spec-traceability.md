# FMOH spec traceability

This is a traceability contract from the August 2020 draft to proposed work and future evidence. `Planned` means the plan describes work. It does not mean the application satisfies the requirement. For each workflow, retain an automated test result, role-denial evidence, migration result where schema changes, and signed UAT record before marking the requirement complete.

## Functional workflows

| Spec workflow | Spec source | Planned owner and acceptance evidence |
|---|---|---|
| WF-01 | pp. 4, 45; MRU p. 24; Table 62 pp. 103–106 | Plan 01, acceptance 1–2 and 8. Test field-level registration, MRN uniqueness, active encounter, required fee disposition, access and UAT. |
| WF-02 | p. 5; MRU p. 24; Table 62 p. 103 | Plan 01, acceptance 3. Test name/MRN/phone search, active chart context, role/unit denial and audit. |
| WF-03 | pp. 6, 46; MRU p. 24; Table 62 pp. 103–106 | Plan 01, acceptance 5. Reconcile cash, credit, free, insurance, staff and CBHI cases against ledger/receipt evidence. |
| WF-04 | p. 7; Lab Table 26 p. 30; Pharmacy Table 28 p. 32 | Plans 01 and 04. Test unavailable-line removal, price override, service delivered, invoice amount and actor/reason audit. |
| WF-05 | p. 8; Liaison Table 23 p. 25 | Plan 02, acceptance 1. Test each referral-in field, diagnosis, pre-registration capture and later patient link. |
| WF-06 | p. 9; Liaison Table 23 p. 25 | Plan 02, acceptance 1. Test destination fields, registered-patient requirement and prior referral decision. |
| WF-07 | p. 10; Liaison Table 23 p. 25 | Plan 02, acceptance 2. Test findings/diagnosis/treatment/followed-by, source-facility print and immutability. |
| WF-08 | p. 11; OPD Table 24 p. 26; Lab Table 26 p. 30; Table 62 p. 103 | Plan 02, acceptance 4–5. Test chronological order, printable list, view-versus-call access, scope and lab FIFO. |
| WF-09 | p. 12; Table 33 p. 48; Tables 24–25 pp. 26, 28 | Plan 03, acceptance 3 and 7. Test six required values, separate form, dated observations, role access and count event. |
| WF-10 | p. 13; Tables 34–35 pp. 49–54 | Plans 03 and 04. Test histories, exam systems, procedures, medication administration, diagnostics and specialty forms. |
| WF-11 | p. 14; Tables 24–25 pp. 26–29 | Plan 03, acceptance 4 and 7. Test role-based history views, search, trend, print and view-event count. |
| WF-12 | p. 15; Table 37 p. 56; Table 62 p. 106 | Plan 03 owns appointment/check-in. Plan 02 owns queue entry. Test calendar, service/provider/date, priority, idempotency and appointment count. |
| WF-13 | p. 16; Table 23 p. 25; Table 36 p. 55 | Plan 03, acceptance 7. Test bed display, ER area, keep/refer decision, access and display count. |
| WF-14 | p. 17; Tables 23 and 36 pp. 25, 55; Table 62 p. 106 | Plan 03, acceptance 7. Test admission form/mode/room/bed, urgency queue, occupancy, disposition, LOS and display count. |
| WF-15 | p. 18; Lab Table 26 p. 30; OPD/IPD Tables 34–35 pp. 50, 53 | Plan 04. Test catalog/availability, chronological reception, per-order specimen, preliminary/final result, supervisor feedback and unavailable path. |
| WF-16 | p. 19; Pharmacy Table 28 p. 32; Table 62 pp. 105–106 | Plan 04 owns prescription/dispense. Plan 03 owns administration. Test completeness, history, payer, stock, partial dispense, notification and administration record. |
| WF-17 | p. 20; Radiology Table 27 p. 31 | Plan 04. Test urgency, Ethiopian date, quota/warning, configurable status, image, report, spellcheck and unavailable path. |
| WF-18 | p. 21; IPD Table 25 p. 29 | Plan 04. Test blood type/availability, request, transfusion order and IPD-to-bank unit status. |
| WF-19 | p. 22; investigation-results use case p. 59; Tables 24–25 pp. 26, 28 | Plan 04 owns result lifecycle. Plan 03 owns chart display. Test role boundary, visible notification, authorized result link and provenance. |
| WF-20 | p. 23; Tables 22–23 pp. 24–25; report use case p. 59; Table 62 p. 106 | Plan 05 owns report/KPI/DHIS2. Plan 03 owns clinical certificates. Plan 02 owns referral print. Test custom variables, periods, signer/access, print/export audit and report count. |

## Department feature groups

| Spec area | Covered by |
|---|---|
| MRU | WF-01–04; Plan 01 + Plan 02 |
| Liaison | WF-05–07, WF-12–14; Plans 02, 03 |
| OPD | WF-08–12, WF-15–19; Plans 02–04 |
| IPD | WF-09–11, WF-14–19; Plans 03–04 |
| Laboratory | WF-15, WF-19; Plan 04 |
| Radiology | WF-17, WF-19; Plan 04 |
| Pharmacy | WF-16, WF-03/04; Plan 04 and Plan 01 |
| Quality / Plan-Budget / HIT | WF-20, KPI annex, DHIS2; Plan 05 |

## Non-functional requirements (printed pp. 68–85)

All NFR workstreams, tests, risks and acceptance evidence: [Plan 05](05-nfr-interoperability-reporting.md).

| Spec requirement | Plan 05 section |
|---|---|
| NFR-01 Performance, response time ≤3 sec | Performance/capacity |
| NFR-02 Availability, 24×7 | Availability, backup and recovery |
| NFR-03 Application/data/network security | Security |
| NFR-04 At least 200 concurrent users | Performance/capacity |
| NFR-06 Role-based and organizational-unit access | Identity, authorization and audit |
| NFR-08 Data quality validation; LQAS/RDQ | Data quality |
| NFR-09 Transaction/system/access logging | Audit and operations |
| NFR-12 UAT/system/functional testability | Verification and release evidence |
| NFR-14 Portability across desktop/tablet/laptop | Compatibility/deployment |
| NFR-15 Browser/OS compatibility | Compatibility/deployment |
| NFR-16 Local language, calendars, local formats | Localization |
| NFR-18 Shared data/integration across modules | Integration |
| NFR-19 Standards-based exchange | Interoperability |
| NFR-22 Maintainability/documentation | Maintainability |
| NFR-23 Usability | Usability/UAT |
| NFR-25 Scalability and platform independence | Scalability/configuration |
| NFR-26 Multi-user capacity | Performance/capacity |
| NFR-28 System values, data types and organogram configuration | Configuration |

## Feature-table coverage

This matrix groups the department feature tables into testable capability sets. It is not a claim that the feature exists. Each owner must add row-level acceptance evidence before release.

| Source feature group | Source | Owner | Acceptance focus |
|---|---|---|---|
| Configurable service units and visit assignment | MRU p.24 | Plans 01/03 | Configure a unit without code. Register one active encounter on it. Reject clinical edits without an open assigned visit. Close idle visits after 24 hours. |
| Patient search and configurable search attributes | MRU p.24; WF-02 | Plan 01 | Name, MRN and phone search. Authorized configuration adds a searchable attribute without code. Role/unit denial. |
| Configurable demographics and translation | MRU p.24 | Plan 01/05 | Add a demographic field and translated label without code. Validate and audit it. |
| Automatic and manual MRN | MRU p.24 | Plan 01 | Configure format/sequence, allow authorized manual entry, enforce uniqueness under concurrency. |
| Ethiopian-calendar date entry | MRU p.24; OPD/IPD pp.26–29; Table 62 p.106 | Plan 05 adapter | Round-trip date input/display. Reject invalid dates. Persist a canonical date. |
| Payment method and associated details | MRU p.24; Liaison p.25; WF-03 | Plan 01 | Set/change method. Show deposit balance, insurance ID or CBHI number as applicable. Keep payer liability separate from cash. |
| Deposit and service deduction | MRU p.24 | Plan 01 | Append deposit. Apply to a bill/service once. Reject overdraw/duplicate application. |
| Custom patient-visit reports | MRU p.24; WF-20 | Plan 05 | Define allowed variables without code. Select parameters/period. Generate and audit. |
| Referral in/out and directory | Liaison p.25; WF-05/06 | Plan 02 | Direction-specific fields. Directory selection. Registration/decision preconditions. Patient link. |
| Referral feedback print | Liaison p.25; WF-07 | Plan 02 | Findings/diagnosis/treatment/followed-by. Source-facility summary. Immutable source record. |
| Emergency/non-emergency admission and elective reservation | Liaison p.25; WF-13/14 | Plan 03 | Set mode. Reserve bed. Show free beds and projected vacancy. |
| Bed selection, ward view and length of stay | Liaison p.25; IPD p.28 | Plan 03 | Select a department bed. Show free/occupied/reserved. Show LOS. Block conflicts. |
| Priority appointments and provider/service waiting lists | Liaison p.25; WF-12 | Plans 02/03 | Date/service/provider filters. Medical priority visible. Queue order rule approved. |
| Elective admission queue and minimum information | Liaison p.25 | Plan 03 | Urgency order. Name, phone, MRN, history summary, reason, case team and urgency only. |
| Contact-information update | Liaison p.25 | Plan 01/02 | Authorized Liaison update. Audit old/new value. No unrelated demographic changes. |
| Death history and death certificate | Liaison p.25; WF-11/20 | Plan 03/05 | Retain death history. Authorized certificate print. Audit. |
| OPD assigned-area list and print | OPD p.26; WF-08 | Plan 02 | Arrival order, service filter, printable list. View-versus-call permission. |
| Separate OPD/IPD vital-sign form | OPD/IPD pp.26,28; WF-09 | Plan 03 | Six required values. Separate form. Timestamp, author, encounter. |
| Configurable history/exam concepts and named forms | OPD/IPD pp.26–29; WF-10 | Plan 03 | Add concept/value without code. Search by form name. Version changes. |
| Previous visits/admissions, details, print and search | OPD/IPD pp.26–29; WF-11 | Plan 03 | Chronological list. Linked history/exam/diagnosis/lab/radiology. Keyword search. Print. |
| Vitals and result trend graphs | OPD/IPD pp.27–28; WF-11 | Plan 03/04 | Dated graph with units. Preliminary/final distinction. Missing values not invented. |
| Available lab/radiology and multiple orders | OPD/IPD pp.26–29; WF-15/17 | Plan 04 | Availability display. Multiple orders in one visit. Encounter link. Unavailable handoff. |
| Procedures and procedure history | OPD/IPD pp.27–29; WF-10/11 | Plan 03 | Record minor/major procedure. Chronological search. Author/time. |
| Result-ready notification and access | OPD/IPD pp.26–28; WF-19 | Plans 03/04 | Visible recipient notification. Authorized link. Role denial. Status/provenance. |
| Medication list, prescribing and pharmacy transfer | OPD/IPD pp.27–29; WF-16 | Plan 04 | Configured medication list. Complete order fields. Pharmacy queue. |
| Follow-up forms | IPD p.29 | Plan 03 | Searchable named forms. DKA, fluid I/O, transfusion, growth chart, nursing assessment. |
| Blood availability, type, request and status report | IPD p.29; WF-18 | Plan 04 | Show type/availability. Request/transfusion order. IPD reports unit status to bank. |
| Lab chronological reception and order access | Lab p.30; WF-08/15 | Plan 04 | Strict receive/order chronology. Visit order access. No routine priority reordering. |
| Lab prices, quotations, override and removal | Lab p.30; WF-04 | Plans 01/04 | Catalogue price. Requested quote. Authorized override. Unavailable removal. Charge reconciliation. |
| Lab preliminary result, approval, feedback and reports | Lab p.30 | Plan 04 | Preliminary/final distinction. Supervisor queue. Feedback/recollect. Report generation. |
| Radiology patient search and Ethiopian dates | Radiology p.31 | Plan 04/05 | MRN/name/phone. Visit dates display in Ethiopian calendar. |
| Radiology templates, reports and spellcheck | Radiology p.31 | Plan 04 | Template selection. Procedure note/protocol. Spellcheck. Assigned-order report. |
| Radiology read-only clinical context and prior studies | Radiology p.31 | Plans 03/04 | Read-only history/exam/lab/prior reports/images. Patient scope. |
| Radiology appointment, quota and quota warning | Radiology p.31; WF-12/17 | Plans 03/04 | Calendar date picker. Daily quota. Warn at quota. Ethiopian display. |
| Configurable radiology order statuses | Radiology p.31 | Plan 04 | Define statuses without code. Enforce allowed transitions. Final report state. |
| Pharmacy search, visit prescriptions and dispense-date history | Pharmacy p.32 | Plan 04 | MRN/name search. Visit-date filter. Lookup with/without prior registration. |
| Prescription completeness and payment status | Pharmacy p.32; WF-16 | Plan 04 | Completeness check. Cash/insurance/free status. Deny dispense when policy requires. |
| Pharmacy prices and quotation | Pharmacy p.32; WF-04 | Plans 01/04 | Set medication price. Requested quote. Distinguish override/removal/dispensed quantity. |
| Diagnosis and medication history | Pharmacy p.32 | Plans 03/04 | Authorized read-only diagnosis/medication history. Document scope. |
| Remainder, stock, dispensary and automatic decrement | Pharmacy p.32; Table 62 pp.105–106 | Plan 04 | Remainder quantity. Configure dispensary. Receive/transfer/adjust stock. Decrement once per dispense. |
| Prescriber availability notification | Pharmacy p.32 | Plan 04 | Notify by payer method and dispensary. Visible delivery. No false “available” state. |
| Stock status, tracer drugs and stock-out/order-point reports | Table 62 p.106 | Plan 04 | Tracer list. Current stock. Stock-out and order-point report. |
| Report templates, periods, KPI/HMIS and DHIS2 | WF-20 p.23; Table 62 p.106 | Plan 05 | Parameters, period, custom variables, certificates, KPI definitions, DHIS2 reconciliation. |

## Shared ownership and lifecycle contracts

| Shared item | Owner | Contract for other plans |
|---|---|---|
| Patient identity, MRN, registration and visit payment | Plan 01 | Other modules use patient and active encounter IDs. They do not create parallel registration or payment records. |
| Open-or-reuse encounter service | Roadmap Gate 1 / Plan 06 architecture decision | Plan 01 invokes it for MRU registration. Plan 03 invokes it for appointment check-in. Plan 02 consumes the returned ID and never creates an encounter. |
| `ServiceQueueEntry` and queue events | Plan 02 | Plan 03 sends appointment check-ins. Plan 01/02 send triage or registration assignment. Queue does not own appointment or lab lifecycle. |
| Appointment and `Encounter.appointment_id` | Plan 03 | Plan 02 consumes the encounter for queueing. |
| Clinical notes, forms, vitals, beds, consent and clinical certificates | Plan 03 | Plan 04 supplies order/result links. Plan 02 supplies referral handoffs. |
| Lab order/result and encounter link | Plan 04 | Plan 02 reads chronological lab worklist data. Plan 03 renders linked results and notifications. |
| Radiology, pharmacy, blood, pathology and invasive diagnostic orders/results | Plan 04 | Plan 03 renders linked results and medication-administration records. |
| Locale/calendar, security, audit, KPI/report and external integration contracts | Plan 05 | Plans 01–04 use shared adapters and policy. No plan creates a competing implementation. |

Do not implement shared-schema work until the architecture ADR assigns component, table, field and migration ownership. Each migration must have one owner.

## Architecture, data and operational requirements

- The source describes three-tier separation and browser HTTPS. The ADR must map the chosen design to that pattern or approve a documented deviation. Plan 05 and roadmap Gate 0 own the architecture gate.
- The reference stack lists OpenMRS, OpenELIS, OpenERP/Odoo, dcm4chee, Atom Feed and mixed database arrangements. These are legacy interfaces/components to inventory, not a mandate to deploy unsupported versions. Plan 05 owns the supported target ADR and interoperability decision.
- Data integrity/domain/entity/referential constraints: Plan 05 acceptance matrix and roadmap Gate 1. Workflow plans own domain-specific acceptance.
- Daily 02:00 backup is a source recommendation. Ten-year inactive-record archiving is a GoE policy recommendation subject to current federal/state law and controller policy. Plan 05 and roadmap Gate 6 own verification.

## KPI annex caveat

WF-20 says “existing 26 KPI,” but Annex 1 visibly lists 18 identifiers: **3, 4, 6–19, 23, 24**. If “26” means IDs 1–26, IDs **1, 2, 5, 20, 21, 22, 25 and 26** are missing. Confirm the intended set. Annex cadence is Q: 3, 4, 10, 18; M: 6–9, 11–17, 19, 23; B: 24. The source reports monthly, quarterly and biannual periods on p. 23. Do not invent definitions for absent indicators. Plan 05 maps each confirmed KPI to source fields/events, producing module/system, owner and reporting period before implementation sign-off.

## Minimum release evidence

For every workflow, retain:

1. An automated happy-path and exception-path result linked to the workflow ID.
2. A role-denial and organizational-unit isolation result where access applies.
3. Migration-upgrade and rollback evidence for schema changes.
4. A signed department UAT record with scenario, tester, build, date, result and unresolved risks.
5. Audit evidence for clinical changes, privileged access, print/export and state transitions.
6. Performance evidence for workflows covered by the 3-second or 200-user criteria.

The workflow matrix above names the minimum evidence focus. Store actual test IDs, UAT artifacts, owners and pass/fail status in a release evidence register. Those values remain TBD until implementation.
