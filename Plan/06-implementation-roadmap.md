# Implementation roadmap

This is a dependency order, not an estimate. The spec does not define staffing, vendor dependencies, data volumes, regulatory interpretations or target service levels beyond its stated NFRs; estimate each phase only after those are confirmed.

## Gate 0 — Establish the target and baseline

- Review the existing rewrite and its local changes; stabilize a reproducible test baseline before feature work.
- Make an architecture decision: retain Flask modular monolith with PostgreSQL and adapters, or formally choose a supported EMR platform. The spec's Bahmni 0.92/CentOS 7.6 stack is dated; do not adopt it unchanged.
- Produce a signed architecture ADR before architecture-dependent build work or shared-schema migrations. Include target logical/deployment diagrams, component/data ownership, trust boundaries, database topology, supported runtime, interface contracts/versions, migration strategy, failure modes, failover and restore design. Assess the spec's three-tier pattern and its legacy OpenMRS/OpenELIS/OpenERP-Odoo/dcm4chee/Atom Feed arrangement.
- Confirm facility scope, clinical terminology, Ethiopian calendar/language needs, payer/CBHI rules, KPI definitions, DHIS2 endpoint/contract, PACS/DICOM endpoint and data migration owners.
- Define clinical safety owners, downtime/manual fallback, data classification, backup/restore objectives and production acceptance governance.

**Hard stop:** do not begin shared-schema migrations, interface implementation, deployment changes or recovery design before Gate 0 approval. Architecture-neutral discovery and documentation may continue.

**Exit:** signed ADR and scope record; approved diagrams/contracts; clean test DB and baseline suite; approved migration, security and UAT approach. Record deviations from the three-tier description and legacy interfaces. No work should assume unknown external contracts.

## Gate 1 — Secure shared clinical data spine (blocker for complete WF-01–WF-20)

Start only after Gate 0 passes.

- Make `Encounter` the canonical visit/episode and link appointments, medical records, orders/results, referrals, admissions, bed stays, quotations, claims and invoices to it. Preserve patient-level longitudinal history.
- Add explicit encounter lifecycle, service location, responsible clinician, arrival/check-in timestamps, visit payment coverage, and auditable status transitions.
- Plan additive Alembic migrations and a reversible compatibility period. Backfill only when the source mapping is reliable; leave ambiguous legacy records unlinked and report them rather than guessing.
- Add first-class clinical observation/history structures over time. Retain existing JSON fields as a migration bridge, with validated schemas and display compatibility.
- Define one owner and one migration for each shared table/field. Plan 01 owns patient/payment contracts. Plan 02 owns referral/queue entities. Plan 03 owns clinical history, appointment links and beds. Plan 04 owns diagnostic/treatment entities and their encounter links. Plan 05 owns configuration, reporting and integration contracts.
- Use one shared open-or-reuse encounter service. MRU registration and appointment check-in call it. Plan 02 consumes the returned encounter ID and never creates an encounter. Define repeat-visit, active-visit, transfer and idempotency rules before migration.
- Introduce organization/department scoping in authorization before broadening clinical roles.
- Apply baseline security early: block attempts after five incorrect passwords, enforce the approved password policy, log out after 15 minutes of inactivity, secure cookies/TLS, protect online/offline data, and audit patient-chart reads. Record physical data-centre controls.

**Exit:** encounter-level create/read/update tests; old records render; no cross-patient/cross-unit access; migration rollback/recovery documented; audit actor and timestamps preserved.

## Gate 2 — Front door and ambulatory coordination (WF-01–08, WF-12)

Deliver in order:

1. Registration/search: spec demographics, configurable MRN, duplicate detection, MRN/name/phone lookup, Ethiopian address and local date display, uploads for referral/support documents.
2. Triage/service assignment and referral directory; referral-in, referral-out and linked feedback.
3. Encounter-based arrival/check-in and per-service chronological queues with call/notify, no-show and transfer states. Any priority reordering is a local proposal that needs approval, visibility and audit.
4. Appointment workflow: retain clinics, YAML sessions, holidays and overlap guard; add service/provider selection, reason, medical priority, quota where required, and Ethiopian calendar UI.
5. Payment class on visit (cash/free/insurance/credit/staff), CBHI/member data, authorization documents and patient deposits/ledger.

**Exit:** the spec's MRU → service area → care workflow is runnable end-to-end. If an emergency bypass policy is approved, it is role-limited, visible and audited. Every transition appears in the encounter timeline.

## Gate 3 — Clinical chart and inpatient operations (WF-09–14)

- Complete metric vitals (BP, pulse, RR, °C, SpO₂, pain score; weight/height), separate nursing capture and chronological trend views.
- Add structured HPI, past medical/surgical/medication/allergy/family histories, system-based examination, assessment, diagnosis, procedures, progress notes and follow-up forms. Configure form concepts/values without source edits.
- Build longitudinal visit chart with role-based access, result links, search, printable visit summary and imported outside-facility documents.
- Add ward/room/bed inventory and reservation/occupancy/transfer/release. Admission must reserve/assign an available bed transactionally; discharge/death/referral closes the stay and releases it.
- Add admission/discharge/death/consent/referral/consultation documents and certificates, with review/approval where facility policy requires.
- Add medication-administration records, not only prescriptions and dispensing. Add named follow-up templates for nursing assessment, medication administration, pain score, DKA, malnutrition, partograph, fluid input/output, transfusion and SAM growth. Add searchable form names and configurable concepts/values.
- Define pathology and invasive-investigation orders, availability, specimen/procedure lifecycle, result/report, review, encounter link and unavailable-service path. Plan 04 owns these workflows. If an external system supplies them, approve its source-of-truth contract.
- Define internal consult/referral and consent flows. Plan 02 owns internal service routing. Plan 03 owns consultation, admission/discharge and consent artifacts. Track review/signature, print/scan and status.

**Exit:** OPD and IPD UAT flows demonstrate repeated encounters, daily inpatient notes/vitals, bed state accuracy, discharge and referral/death disposition.

## Gate 4 — Diagnostic and treatment services (WF-15–19)

1. **Laboratory:** encounter-linked orders, availability, chronological reception, per-order specimen collection/labeling, preliminary result, supervisor approval/final result, feedback/recollect, quotation/price override, unavailable/external handoff and uploaded outside result.
2. **Radiology:** procedure catalog and configurable order lifecycle, urgency/appointment/quota with notification, worklist, procedure protocol, image storage/PACS adapter, report templates, spellcheck, interpretation and prior image/report access.
3. **Pharmacy:** complete prescription (drug/form/dose/route/frequency/duration), completeness checks, diagnosis/history lookup, stock by dispensary, inter-store transfer, price/quotation, dispense/partial dispense/unavailable printout, payer-aware availability and auditable stock ledger.
4. **Blood bank:** inventory by type/product, unit ID/expiry/status, request/reserve/issue/transfusion/return/discard lifecycle linked to encounter, nursing documentation and unit-status reporting to the bank. Compatibility checks need clinical approval.
5. Consolidated results view and visible notifications for ordering clinicians. Plan 04 owns result state and approval. Plan 03 owns the chart display and consumes notifications.
6. Pathology and invasive diagnostics, including endoscopy and colonoscopy. Use the approved diagnostic-order contract or a signed external-system interface. Test ordering, availability, specimen/procedure, result/review, chart access and unavailable-service handoff.

**Exit:** orders move through configured state machines; every result/dispense/unit is linked to the right patient and encounter; unavailable-service paths avoid charging for services not delivered.

## Gate 5 — Finance, quality reporting and interoperability (WF-03/04/20)

- Implement encounter service quotations from the service catalogue; allow authorized price override and removal of unavailable/not-rendered lines with reason and audit.
- Unify manual billing and RCM around an encounter ledger. Separate patient and payer responsibility; support deposits, payment classes, Birr, partial payments, receipts and reconciliation.
- Build configurable report templates and custom visit variables. Generate reports on approved monthly/quarterly/biannual periods. Plan 03 owns medical/discharge/death certificates. Plan 02 owns referral-feedback prints. Plan 05 owns KPI/HMIS reports and DHIS2 delivery.
- Confirm the annex's KPI source of truth: prose says 26 KPIs while the visible annex lists 18 identifiers (3, 4, 6–19, 23, 24). Obtain the authoritative list, definitions, denominators and reporting periods before declaring KPI compliance.
- Map each confirmed KPI to source fields/events, producing workflow/system, owner and period. Add missing capture for surgery, perioperative outcomes, anesthesia, obstetric outcomes and staff satisfaction, or defer with an approved scope decision.
- Implement DHIS2 exchange only against an approved API/data-set contract; add retries, idempotency, delivery logs and reconciliation.
- Add standards adapter boundaries for HL7/FHIR, LOINC, ICD national terminology and DICOM/PACS. Validate exchange with partner test endpoints and avoid claiming standards support from code labels alone.

**Exit:** sample report totals reconcile to source events; quoted/removed charges and payments have an audit trail; DHIS2/interoperability contract tests pass.

## Gate 6 — Production readiness and acceptance

- Replace SQLite for hospital-scale operation if confirmed by architecture decision; prove schema migration, backup/restore and failover with production-like data volume.
- Demonstrate the source's maximum response time of ≤3 seconds and capacity criteria of 200 concurrent users and 200 simultaneous transactions. The source also names average page-load time and JMeter. Any p95 target is additional and requires approval.
- Configure 24/7 monitoring, error reporting, runbooks, failover, backups and recovery. Treat daily 02:00 backup as a source recommendation. Treat the 10-year inactive archive as a policy recommendation that must be checked against current law and controller policy.
- Verify supported desktop/tablet/browser matrix, Ethiopian calendar/date boundaries, languages, Birr and metric units; run accessibility/usability and department UAT.
- Reconcile every WF/NFR in `07-spec-traceability.md`; record exceptions explicitly with owner and approval.

**Release gate:** no critical clinical safety, privacy/security, data integrity or backup/restore defect; all critical WF/NFR acceptance tests pass; department owners sign UAT; deployment and rollback runbooks are exercised.
