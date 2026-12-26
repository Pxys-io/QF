# 05 — NFR, interoperability & reporting plan

**Status:** proposed plan; architecture and clinical-owner approval required before implementation.
**Source:** FMoH *EMR Technical Specification Document* (draft, Aug 2020), NFR tables pp. 68–85, workflow gap analysis pp. 86–89, performance indicators p. 90, architecture/infrastructure/backup/database/retention pp. 91–107, and KPI Annex p. 108. Page references below are the printed page numbers.

## Current baseline and constraints

- This rewrite is a Flask application (`hms/`), with SQLAlchemy, SQLite/WAL by default and a configurable PostgreSQL URL (`hms/config.py`, `hms/extensions.py`). The README describes SQLite as the current default and PostgreSQL as optional. The checked-in `docker-compose.yml` explicitly uses SQLite, one Gunicorn worker/four threads, a placeholder secret, and no TLS/backup service. `Dockerfile` has no non-root runtime user; TLS is not terminated in the container.
- Configuration exists in both root `config.py` and canonical-looking `hms/config.py`. Production config enables secure cookies, but the base secret has a development fallback and the configured base session lifetime is eight hours. The login flow has no visible lockout or 15-minute inactivity timeout, accepts six-character password changes, and user creation assigns a known default password (`hms/views/auth.py`). Treat these as release-blocking hardening gaps, not accepted production behavior.
- `hms/permissions.py` defines granular roles and permissions; `User` has a role and `department_id`, but no evident organizational-unit enforcement in the central permission check (`hms/utils.py`). Existing role tests cover route access, not cross-unit patient-data isolation.
- `AuditLog` and an audit-report view exist. `log_audit_event()` commits per event but catches failures and continues, so it is best-effort rather than a guaranteed audit boundary. App logs use Python logging and Gunicorn writes local access/error files. Config has backup/audit retention flags (backup disabled by default; 30-day backup and 2,555-day audit defaults), but the inspected Compose/entrypoint does not schedule backups or provide a restore/DR procedure.
- Alembic has a baseline and incremental revisions; dynamic tables also have runtime schema-management code. Tests include security checks, role-access checks, workflows, migrations indirectly through setup, and a 12-thread SQLite write smoke test. There is no demonstrated 200-user/200-transaction load test, <3-second performance gate, recovery exercise, or requirement-to-test traceability.
- Existing terminology support includes ICD-10-CM/ICD-11/ICHI and lab-code/LOINC fields. The inspected code does not demonstrate FHIR/HL7 exchange, DICOM/PACS, or DHIS2 reporting interfaces. Dates/currency are currently Gregorian/ISO-like and USD-formatted; Ethiopian calendar, ETB and locale selection are not evident.

These observations are a planning baseline, not a full security or architecture audit. Paths below are likely touchpoints, not authorization to change them in this docs-only task.

## Decision gate — approve architecture before choosing a build path

The specification’s **Bahmni 0.92 on CentOS 7.6** prescription, its 2020-era component versions, and its Apache/Tomcat/Atom Feed/database deployment details are legacy guidance—not a supported deployment recommendation. Do not carry those versions forward or mandate a wholesale rebuild from the document. The listed 16 GB/2 TB/eight-core server and “1000 MB” bandwidth are historical planning inputs; validate workload, units, PACS/network needs, and current supported sizing rather than copying them.

Before production architecture or interface implementation, record an approved ADR that:

1. Confirms clinical workflows, facility/network constraints, data classification, current systems/devices, migration scope and applicable Ethiopian/national policy. Inventory the source document's OpenMRS, OpenELIS, OpenERP/Odoo, dcm4chee and Atom Feed context. Record MySQL/OpenMRS and PostgreSQL/other-subsystem arrangements as legacy constraints to assess, not requirements to reproduce.
2. Selects a supported deployment and database topology, including whether to retain/evolve this Flask app. Define runtime support, hosting/network boundaries, scaling and availability. Compare options against migration risk and operational capacity. Do not presume a rewrite or product.
3. Approves a target logical/deployment diagram, component/data ownership, trust boundaries, interface contracts and versions, database topology, migration path, and failover/restore design. Assess the spec's three-tier pattern, medical-device interfaces, and scaling from primary to multi-specialty hospitals. Record accepted deviations.
4. Approves interface standards/versions and national profiles, source-of-truth ownership, terminology mappings, DHIS2 package, and delivery/reconciliation behavior. The source lists JSON, CSV, DICOM, HL7, LOINC and ICD-10/national disease classification. FHIR and DICOMweb remain candidate choices until approved. DHIS2 REST is specified by the source.
5. Signs service objectives. The source requires 24×7 availability. Propose **99.9% monthly availability**, **RPO ≤15 minutes**, and **RTO ≤4 hours** for clinical-owner/operations approval. These targets do not appear in the source. Confirm whether NFR-26 means 200 simultaneous transactions or 200 transactions/day. Its acceptance text says 200 simultaneous.
6. Approves retention/legal-hold policy, audit retention distinct from clinical-record retention, supported locales/units, and requirement-to-evidence traceability.

No production rollout proceeds until this ADR, the objectives, and named operational owners are approved.

## NFR delivery plan

| Requirement | Plan and likely touchpoints | Measurable acceptance / evidence |
|---|---|---|
| **NFR-01 Performance** (p.68) | Instrument request, database and dependency latency. Establish representative clinical journeys and workload. Profile indexes, queries, payloads, image/report paths, throughput, resource use, compression, bandwidth, and import/export time after architecture approval. (`hms/views/`, `hms/services/`, `hms/models.py`, deployment config, `tests/`) | Source requirement: system response must not exceed **3 seconds**. The source also reports average requested-page display time using JMeter (p.90). Test every agreed workflow and retain maximum and average. A **p95 <3 seconds** target is stricter and proposed. Do not exclude PACS transfers, reports or other paths without an approved, bounded deviation. Record workload, environment, scripts and raw results.
| **NFR-02 Availability** (p.69) | Implement health/readiness monitoring, alerting, redundancy/failover, maintenance windows and runbooks appropriate to the approved architecture. Track app, DB, network, power and dependency failures. (`/health`, `Dockerfile`, `docker-compose.yml` or approved deployment manifests, operations docs) | Meet the ADR-approved monthly SLO (proposed 99.9%), measure 24×7 excluding only declared scheduled maintenance as the source specifies, and report availability/downtime by cause. Demonstrate failover and incident alert/runbook exercise.
| **NFR-03 Security** (p.70) | Threat-model app, data, network, integrations and online/offline modes. Enforce TLS, firewall/network segmentation, least privilege, secrets management, encryption, secure file access, patching and hardened deployment. Preserve source password, lockout and idle-session controls. (`hms/config.py`, `hms/views/auth.py`, deployment, storage and auth tests) | Test the source password/lockout/session criteria and access controls. Validate online and offline protection where supported. Record physical data-centre security evidence, including cameras and lock/key control named by Table 44. Proposed controls such as non-root containers, key rotation and fail-closed startup require architecture/security approval.
| **NFR-04 Concurrency** (p.71), **NFR-26 Capacity** (p.84) | Replace the 12-thread smoke test as the only evidence with realistic read/write mix and data volume, including registration, clinical entry, orders/results, billing and reporting. Resolve the “200 per day” description versus “200 simultaneous” criterion at the ADR gate. (`tests/concurrency.py`, new load-test suite, DB/deployment config) | Sustain at least **200 concurrent users and 200 simultaneous transaction attempts** without service denial, dropped/duplicated writes, or data inconsistency; meet NFR-01 latency under the same run. Retain results and seed/workload scripts. If the owner confirms a different NFR-26 interpretation, trace and test it separately.
| **NFR-06 RBAC** (p.72) | Formalize role × module/action × organizational-unit policy; scope patient, encounter, export, report and file queries server-side, not just menu visibility. Define break-glass behavior and review access periodically. (`hms/permissions.py`, `hms/utils.py`, `hms/models.py`, route/service tests) | A signed access matrix covers every role and facility/unit. Automated allow/deny tests prove users cannot read, mutate, export, or infer another unit’s records, including direct URLs/APIs. Every grant/change and break-glass use is audited; privilege review is reproducible.
| **NFR-08 Data quality** (p.73; database rules pp.99–101) | Build profiling/exception queues for LQAS and RDQ. Validate domain, entity and referential integrity at UI, service and database boundaries. Require named patient, unique MRN, consistent age/DOB, valid values and encounter completeness. Flag contextual exceptions for review. (`hms/models.py`, `hms/services/dynamic.py`, forms, migrations, data-quality reports) | Test patients with no name, inconsistent records, invalid domain name/size/type/format, duplicate/unused fields, empty encounters, invalid dates and invalid codes. Every table has a unique, non-null primary key and valid foreign-key references. Preserve MRN uniqueness for patients. Do not interpret the source's awkward MRN primary-key wording as a requirement that every table use MRN as its primary key. LQAS/RDQ reports show source, owner and resolution.
| **NFR-09 Logging/audit** (p.74) | Capture database query logs, change tracking/native audit trail, Linux audit/auth logs (`/var/log/audit/audit.log`, `/var/log/auth.log` or equivalents), and web access logs. Map source IP to authenticated users where possible. Restrict readers and minimize PHI. (`hms/models.py`, `hms/utils.py`, auth, web/OS/DB logging config) | Test the source log types and map web source IP to user identity. Retain the proposed clinical audit trail with actor, time, unit, action, subject, outcome and version reference. Tamper evidence, forwarding and fail/queue behavior are added controls that need owner approval. Set audit retention separately from clinical archive retention.
| **NFR-12 Testability** (p.75) | Maintain a requirement-to-test/UAT matrix and seeded, de-identified fixtures; automate unit, integration, system, migration, security, performance and recovery tests. Include clinical users in workflow UAT. (`tests/`, migration CI, test plan/docs) | Every approved requirement has an owner, test/evidence and pass state. Release CI runs functional/security/migration suites; production-like UAT signs off all critical journeys and NFR gates. No open critical clinical-safety/security defect at go-live.
| **NFR-14 Portability** (p.76), **NFR-15 Compatibility** (p.77) | Keep clients browser-based; define supported desktop/tablet/laptop OS and browser matrix from current vendor-supported releases. Test the approved deployment on supported environments; document install/upgrade/rollback and avoid client-local installation. (`Dockerfile`, deployment manifests, templates/static assets, E2E docs) | Critical workflows pass the published browser/device matrix with no installation on user devices; responsive layout and file/image viewing work on each. Supported server deployment can be recreated from versioned configuration and documented procedures.
| **NFR-16 Localization** (p.78) | Table 52 labels the requirement Mandatory / Non-critical. Add locale-aware strings, input/display formats, time zone and configurable holidays/weekend. Keep canonical dates/time unambiguous and store currency/measure values with codes. Support Ethiopian-calendar entry/display, ETB (Birr), metric units and approved language translations. Confirm launch languages with FMoH/facility users. (`hms/config.py`, `hms/utils.py`, templates/forms, scheduling and reporting) | Ethiopian↔Gregorian dates, leap-year boundaries, date ranges, timezone/day boundaries and holidays pass golden tests. Approved translations cover launch workflows. ETB and coded units display/export correctly without changing stored values.
| **NFR-18 Integration** (p.79) | Define shared identifiers, field ownership and a consistent shared repository. Auto-populate shared patient/visit fields between internal modules. Validate external inputs against a predetermined format. Versioned APIs/events and retry controls are implementation proposals. (`hms/services/`, API blueprints, migrations and integration tests) | Tests prove shared fields populate consistently across modules and external payloads meet the approved format. Add idempotency, retries and reconciliation if the ADR selects asynchronous exchange. Invalid or stale messages are visible and recoverable.
| **NFR-19 Interoperability** (p.80; architecture pp.91–96) | Implement only after the architecture/interface gate: standards-based APIs, selecting the applicable **HL7 FHIR** version/profiles and/or HL7 v2 feeds per partner; DICOM/DICOMweb and PACS workflow; LOINC lab mappings and ICD-10/national diagnosis mappings; approved DHIS2 REST reporting. Support JSON/CSV only with versioned schemas, terminology, provenance and validation. (`hms/services/`, `hms/models.py`, `hms/data/`, reporting/API modules; new interface adapters/tests) | Partner sandbox conformance and end-to-end tests prove agreed FHIR/HL7, DICOM/PACS, LOINC/ICD and DHIS2 workflows, identifiers, acknowledgements, retries and reconciliation. Clinical terminology mapping is reviewed; no silent code substitution. DHIS2 totals reconcile to the signed reporting period and source query.
| **NFR-22 Maintainability** (p.81) | Document architecture, interfaces, operations, data model and migration/rollback. Keep code quality gates, supported dependency/runtime policy, observability and reproducible builds. Review dynamic-schema changes against static Alembic-managed schema. (`README.md`, `hms/`, `migrations/`, CI and runbooks) | A new environment can be built and a prior supported version upgraded using documented steps; migration tests pass on the approved production DB with backup/rollback evidence. CI reports tests, dependency/security status, and no unreviewed schema drift.
| **NFR-23 Usability** (p.82) | Conduct role-based task walkthroughs with representative facility staff on actual devices/networks. Reduce repeat demographic entry, paper handoffs and department round-trips identified in pp.86–89. Preserve accessible, predictable error/recovery paths. (templates, forms, E2E/UAT plan) | UAT covers registration/MRN, appointments, triage, orders/results, dispensing/billing, admission/discharge and reports. A 90% unassisted task-completion rate is a proposed target for owner approval, not a source requirement. Record completion, task time and feedback against a baseline. Resolve all critical workflow/safety blockers before release.
| **NFR-25 Scalability** (p.83) | Keep capacity/configuration separable by facility and module. Load-test scale against the architecture choice. Do not make scalability contingent on a vendor stack. (`hms/config.py`, deployment, DB/index migrations, load tests) | Table 57 labels this requirement Mandatory / Non-critical. A 2× growth point (proposed 400 concurrent users) is an added target for approval. Record tested capacity, workload, latency and limits. No cross-facility configuration/data leakage.
| **NFR-28 Configurability** (p.85) | Provide authorized configuration for facility organogram, data types, values/categories, forms/workflows, logo, language/calendar and metadata. Validate changes and support versioning/rollback. (`hms/models.py`, `hms/views/system.py`, `hms/views/core.py`, `hms/services/dynamic.py`, migrations) | An authorized administrator changes each agreed item without a code rebuild. Test organogram and data-type changes explicitly. Unauthorized users are denied. Invalid configuration is rejected. Changes are audited and can be restored without data loss.

### Source priorities, performance indicators, and infrastructure context

Table 52 marks NFR-16 Mandatory / Non-critical. Table 57 gives the same priority labels for NFR-25. Preserve these labels in rollout decisions. Do not silently make non-critical items a blocker without an owner decision.

The source lists three operational performance indicators on p.90:

| Indicator | Source definition | Planned evidence |
|---|---|---|
| Number of users | Number of people with accounts in the EMR. | Count distinct user accounts at an approved reporting snapshot. Record whether disabled accounts are excluded. Plan 05 owns the dashboard and definition. |
| Average page-loading time | Average time to display a requested page. The source names JMeter. | Run JMeter against an agreed page/journey set. Report average and maximum beside NFR-01 response results. |
| System availability | Availability/downtime includes network, server and power failure. Scheduled downtime is excluded from this indicator. | Capture outage start/end and cause. Report 24×7 availability and scheduled-maintenance exclusion separately. Operations owns source logs and dashboard. |

The source describes a server with 16 GB RAM, 2 TB disk and eight-core CPU, and “1000 MB” bandwidth. It also recommends client devices with at least 4 GB RAM, 250 GB disk and Core i3 or above, plus the latest Chrome browser (pp. 97–98). Treat all as historical sizing input. Validate units, current workload, supported browsers, network and PACS needs before adopting values.

## Reporting, KPI and interoperability deliverables

### Configurable reports and clinical certificates

WF-20 requires reports, including medical certificates. It names healthcare and administrative staff as participants. It requires monthly, quarterly and biannual reporting. Table 22 also requires custom reports with custom variables for patient visits. Table 62 requires report templates with selected parameters, KPI/HMIS outputs and DHIS2 submission (printed pp. 23–24, 106). The report use case is on printed p. 59.

Ownership:

- Plan 05 owns configurable report templates, custom variables, reporting periods, KPI/HMIS outputs and DHIS2 delivery.
- Plan 03 owns medical, discharge and death certificate records, clinical approval/signature policy and print views.
- Plan 02 owns referral-feedback printouts and internal/external referral handoffs.
- Every owner defines permission, patient/facility scope, signing/review requirements, print/export audit and correction behavior.

**Acceptance:** an authorized report user can select a template and parameters, preview the source period, generate a deterministic report and print/export it. A custom visit report can define allowed variables without code changes. Tests deny unauthorized patient-level reports. Every generated report records template/version, parameters, period, requester and time. Certificate tests verify required clinical record, authorized signer, patient identity, signature/status, print output and audit trail. Count generated reports once per completed generation, not per preview or page refresh.

### KPI annex

Table 21 says there are 26 KPIs. Annex 1 visibly lists 18 identifiers: 3, 4, 6–19, 23 and 24. If the claim means identifiers 1–26, IDs 1, 2, 5, 20, 21, 22, 25 and 26 are absent. Ask the reporting owner for the authoritative list. Do not invent missing definitions.

The Annex cadence markers are readable as follows. Q means quarterly, M means monthly and B means biannual, matching the reporting periods on p.23. Confirm these meanings with the report owner before coding.

| Cadence | Annex IDs |
|---|---|
| Quarterly (Q) | 3, 4, 10, 18 |
| Monthly (M) | 6–9, 11–17, 19, 23 |
| Biannual (B) | 24 |

Build a versioned KPI catalogue. For every confirmed indicator, approve its definition, numerator/denominator, exclusions, source fields/events, producing module or external system, reporting period, disaggregation, owner and DHIS2 mapping before coding. Confirm that the product can capture every source field. Add missing capture workflows or approved integrations. Explicitly defer indicators without a viable source. Preserve these visible Annex rows:

| Annex ID | Key performance indicator |
|---|---|
| KPI 3 | Outpatient waiting time to consultation |
| KPI 4 | Outpatients not seen on same day |
| KPI 6 | Emergency-room attendances with length of stay >24 hours |
| KPI 7 | Delay for elective surgical admission |
| KPI 8 | Pressure-ulcer incidence |
| KPI 9 | Surgical-site infection rate |
| KPI 10 | Completeness of inpatient medical records |
| KPI 11 | Peri-operative mortality |
| KPI 12 | Rate of safe-surgery checklist utilization |
| KPI 13 | Mean duration of in-hospital pre-elective operative stay |
| KPI 14 | Surgical volume |
| KPI 15 | Anesthetic adverse outcome |
| KPI 16 | Proportion of women survived from PPH |
| KPI 17 | Births by surgical, instrumental or assisted vaginal delivery |
| KPI 18 | Percentage of clients with 100% prescribed drugs filled |
| KPI 19 | Essential laboratory tests availability |
| KPI 23 | Major surgeries per surgeon |
| KPI 24 | Staff satisfaction |

Proposed source map below identifies capture work. It does not claim those source events already exist.

| KPI | Required source fields/events | Proposed owner / open dependency |
|---|---|---|
| 3 | Encounter arrival/check-in, queue assignment, consultation start | Plans 02–03. Agree start/end event definitions. |
| 4 | Arrival date, queue outcome, completed/not-seen disposition | Plans 02–03. Define same-day boundary and cancellations. |
| 6 | ER arrival and discharge timestamps | Plan 03. Confirm whether transfers count as discharge. |
| 7 | Elective admission decision, requested/planned date and actual admission | Plan 03. Clinical owner defines delay start and exclusions. |
| 8 | Pressure-ulcer assessment, onset/prevalence and patient-days | Plan 03 forms plus nursing policy. Confirm numerator/denominator. |
| 9 | Surgery event and post-operative infection diagnosis/follow-up | New surgical/infection workflow owner required. |
| 10 | Required inpatient form/field completion by admission | Plan 03. Reporting owner approves the completeness checklist. |
| 11 | Operation date, peri-operative death and outcome attribution | Surgical/anesthesia workflow owner required. |
| 12 | Safe-surgery checklist steps and completion timestamps | Surgical workflow owner required. |
| 13 | Elective admission, operation date and pre-operative stay interval | Plan 03 plus surgical workflow owner. |
| 14 | Completed procedure/surgery event, type and date | Plan 03 procedure record. Confirm required scope. |
| 15 | Anesthesia encounter and adverse-outcome event | Anesthesia workflow owner required. |
| 16 | PPH event, treatment and maternal survival outcome | Obstetric workflow owner required. |
| 17 | Birth event and delivery mode | Obstetric workflow owner required. |
| 18 | Prescribed quantity, dispensed quantity, payer and encounter | Plan 04. Define “100% filled” and partial-fill period. |
| 19 | Essential-test catalogue, availability window, order and stock-out event | Plan 04. Reporting owner approves essential-test set. |
| 23 | Major-surgery event and responsible surgeon | Surgical workflow owner required. Define “major.” |
| 24 | Staff-satisfaction response, period and denominator | HR/survey owner or approved external source required. |

**Acceptance:** the reporting owner confirms the authoritative KPI set. Each confirmed indicator has an approved, versioned definition and cadence. Fixture tests prove numerator, denominator, exclusions and period. Reports identify facility, period, definition/version, freshness and completeness. Role/unit scoping applies to dashboards and exports. DHIS2 submissions are authenticated, acknowledged, retry-safe and reconciled. Failures alert an owner. Report generation is auditable.

### 10-year clinical archive and recovery

The source recommends a daily backup at 02:00 (p.98) and domain/entity/referential database constraints (pp.99–101). GoE health policy recommends archiving inactive medical records after **10 years**. The source separately requires retention to follow federal and state law (p.107). Do not describe the 10-year recommendation as a statutory mandate until current law and controller policy confirm it. Treat backup, archive and audit retention as separate policies. Archive the clinical record and related attachments/images, terminology/version context, identifiers, provenance and required audit links. Archive does not mean deletion. Confirm the legal trigger, jurisdiction, legal holds, access controls and any later destruction rule with the data controller.

**Plan:** deploy encrypted, access-separated backups (daily full at the source’s 02:00 low-traffic window plus a transaction-log/PITR cadence sufficient for approved RPO); include DB, upload/object storage, configuration and keys via managed key recovery. Keep off-site/immutable copies. Monitor job age, integrity and capacity. Define 10 years of inactivity from the approved policy event; move eligible records to indexed, integrity-checked archive storage while preserving a minimal locator in the live system. Retain PACS/image objects consistently. Restore data only through authorized, audited workflows; legal hold blocks purge.

**Acceptance:** scheduled backups report successful completion and checksums. Alerts fire on missed/invalid jobs. Quarterly restore exercises are a proposed cadence pending operations approval. Exercises restore DB/files into isolation and prove references, attachments and audit links within approved RTO/RPO. A one-business-day archive retrieval target is proposed for approval. A simulated eligibility run archives only qualifying inactive records, leaves active/legal-held records untouched, and produces a reconciliation manifest. Confirm archive and audit retention meet approved law/policy before go-live.

## Staged execution and release gates

1. **Discovery and approval:** complete the architecture ADR, data/workflow baseline, national interface/terminology inventory, KPI definitions, retention/legal review, locale list, threat model, 200-user interpretation, and signed SLO/RPO/RTO. Deliver requirement→test traceability. **Gate:** architecture, clinical, security, reporting and operations owners approve.
2. **Safe operating foundation:** implement approved deployment/database, secrets/TLS/network controls, role/unit boundary, reliable audit/central logs, health/availability monitoring, backup/restore and migration/rollback pipeline. Establish baseline load and failure dashboards. **Gate:** security review, restore/failover evidence and CI migration tests pass.
3. **Clinical quality and local readiness:** domain validation/LQAS/RDQ, Ethiopian calendar/time-zone, selected languages, ETB/units, configurable facility/workflow settings, and role-based UAT. **Gate:** data-quality and clinical UAT sign-off; no critical workflow blocker.
4. **Interfaces and reporting:** publish approved API/terminology contracts; deliver FHIR/HL7, DICOM/PACS, LOINC/ICD and DHIS2 adapters in partner-tested increments; build KPI definitions, dashboards and reconciliations. **Gate:** conformance, end-to-end reconciliation and privacy/access tests pass.
5. **Scale, archive and staged rollout:** execute 200-user latency/capacity test, 2× growth test, security verification, DR exercise, and 10-year archive/retrieval simulation; pilot at a representative facility, monitor SLOs and correct gaps before expansion. **Go-live gate:** signed acceptance evidence for every critical NFR, named on-call/backup owners, runbooks, approved residual risks, and rollback plan.

### Gap-analysis baseline and evaluation

The source's gap analysis reports observations from Tirunesh Beijing General Hospital (pp. 86–89). Treat them as facility-specific baseline inputs, not guaranteed benefits or universal findings. Agree a baseline owner and period before pilot. Compare the same measures after deployment.

| Gap area in source | Planned capture/workflow | Proposed before/after evidence |
|---|---|---|
| Duplicate identity, missing demographics and repeat data entry | Plans 01–03: MRN search, configurable registration, encounter-linked chart | Duplicate/MRN correction rate, missing-field rate, repeated demographic-entry rate |
| Payment/invoice errors and undocumented charges | Plans 01/04: encounter ledger, quote, itemized receipt and adjustment audit | Invoice-to-service reconciliation errors, undocumented charge count, removed unavailable lines |
| Triage and service assignment | Plan 02: referral, acuity, service availability and queue assignment | Assignment completeness and arrival-to-service wait, segmented by acuity/service |
| Medication and investigation availability, including unavailable-drug handling | Plan 04: lab/radiology availability, dispensary stock, partial/unavailable dispensing | Availability/stock-out periods, unfilled quantities, external handoffs and reconciliation |
| Missing procedure, consent and clinical documentation | Plans 03–04: procedure, consent, admission/discharge and specialty forms | Required-form completeness, unsigned/missing form rate and review time |
| Radiology images and interpretation access | Plan 04: linked image/report and patient-history context | Order-to-report time, missing image/report links and access failures |
| Manual stock and report collection | Plans 04–05: inventory ledger, stock-out/order-point report and configurable KPI/HMIS reports | Manual collection hours, stock reconciliation variance, report preparation time and correction rate |
| Workload and interdepartmental round-trips | Plans 01–05: shared patient/encounter data and electronic handoffs | Duplicate entry, paper handoffs, return visits caused by missing data and task time |

These proposed measures supplement the source's performance indicators. They require facility-owner approval and a stable measurement definition. Do not claim improvement from deployment alone.
