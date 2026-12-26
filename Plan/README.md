# FMOH EMR specification implementation plan

## Purpose and source

This plan turns the **Federal Ministry of Health (FMOH) EMR Technical Specification Document, Draft, August 2020** into an implementation sequence for `HMS-rewrite`. The attached PDF has 118 physical pages (108 numbered document pages). It contains workflows WF-01–WF-20, department feature tables, detailed use cases, NFRs, architecture/database guidance, retention requirements and a KPI annex.

This is a **plan and traceability aid**, not evidence of compliance. The HMS rewrite already has a Flask/SQLite core, scheduling, clinical code dictionaries, basic lab entry, ER/admission flows and an RCM slice. Those are foundations, not proof that the full workflow is implemented. Every acceptance check below must be demonstrated in code and UAT before a requirement is called Done.

## Plan files

| File | Scope |
|---|---|
| [07-spec-traceability.md](07-spec-traceability.md) | WF/NFR/department/architecture-to-plan crosswalk |
| [06-implementation-roadmap.md](06-implementation-roadmap.md) | Dependency order, release gates and shared foundations |
| [01-registration-payments.md](01-registration-payments.md) | WF-01–04: registration, search, payments and service quotations |
| [02-referrals-queue.md](02-referrals-queue.md) | WF-05–08: referrals, triage routing and service queues |
| [03-clinical-visits-beds.md](03-clinical-visits-beds.md) | WF-09–14: vitals, clinical chart, appointments and beds |
| [04-lab-radiology-pharmacy-blood.md](04-lab-radiology-pharmacy-blood.md) | WF-15–19: laboratory, radiology, prescribing/dispensing, blood products and results |
| [05-nfr-interoperability-reporting.md](05-nfr-interoperability-reporting.md) | WF-20, department-wide reporting, NFRs, deployment, interoperability and retention |

The workflow documents were drafted from separately reviewed workflow groups. Five independent read-only reviewers then checked them against the source. The final pass added cited gaps, measurable outcomes, shared ownership rules and acceptance evidence. Resolve open decisions through the architecture ADR and clinical-owner approval before converting this plan into build tickets.

## Qrokflow execution contract

[08-function-context-spec.md](08-function-context-spec.md) defines the code-side function contract for Qrokflow. It covers the capability manifest, scoped reads, command context, transaction modes, failure propagation, rollback and compensation, snapshots, audit evidence and the `FakeContext` test harness. It is a companion architecture contract, not part of the FMOH traceability set.

[09-qrokflow-view-model.md](09-qrokflow-view-model.md) defines Qrokflow as the application surface: pages, tabs, subtabs, views, widgets, navigation, actions and optional stateful workflows. It also defines the custom UI builder and the sandbox model for DICOM/PACS viewers and other custom widgets.

[10-qrokflow-application-spec.md](10-qrokflow-application-spec.md) inventories every current feature and defines the Qrokflow primitives required to replace it. This is the migration contract for removing the legacy feature layer.

## Terms

| Term | Meaning in this plan |
|---|---|
| Encounter | One visit or inpatient stay for a patient. Clinical records, orders, results, documents and charges link to it. |
| Open-or-reuse encounter service | One shared application service that returns an existing matching open encounter or creates one. Only this service creates encounters. |
| MRU | Medical Records Unit. It registers patients, checks payment method and assigns a service area. |
| OPD | Outpatient Department. |
| IPD | Inpatient Department. |
| Liaison | The department and staff that coordinate referrals, admissions, bed status, appointments and patient movement. |
| MRN | Medical Record Number. The patient's facility identifier. |
| WF | Workflow identifier in the FMOH specification (WF-01 to WF-20). |
| NFR | Non-functional requirement. The source numbers them NFR-01 onward. |
| KPI | Key Performance Indicator listed in the source report requirements and Annex 1. |
| Proposed | A design recommendation in this plan. It is not a statement that the source requires it or that the product implements it. |
| TBD | A decision or value that still needs an accountable owner. Do not replace it with a guess. |

## Independent review record

Five read-only reviews compared the plan with the source. The reviews covered WF-01–08, WF-09–14, WF-15–19, NFR/architecture/reporting, and cross-plan traceability. No reviewer edited code or the plan. The author then incorporated the findings below.

| Review area | Material corrections made |
|---|---|
| WF-01–04 | Added each registration field and Receptionist access. Added CBHI, credit, staff and registration-fee handling. Added post-payment service handoff and WF measures. Separated price override from unavailable-line removal. |
| WF-05–08 | Made referral validation direction-specific. Enforced WF-06 preconditions. Rejected triage/certificate when a referral or service is unavailable. Added Liaison branches, contact updates, payment context, printable queues, view-versus-call permissions and internal service referral. |
| WF-09–14 | Added discharge/death/referral/consent paths, bed keep-versus-refer and elective queue detail, projected vacancy, medication administration, result notification contracts, role/time rules and workflow measures. |
| WF-15–19 | Fixed lab queue ordering, quotation/charge reconciliation, external results, radiology quota/calendar/context, pharmacy history/price/stock detail, blood-unit status reporting, visible notifications and pathology/invasive diagnostics. |
| WF-20/NFR | Corrected KPI cadence and missing-ID analysis. Added report/certificate ownership and KPI source map. Preserved exact NFR priorities, security/logging details, performance indicators, infrastructure context and retention uncertainty. |
| Cross-plan | Added one encounter service, one owner per shared table, architecture ADR hard stop, pathology ownership, report/certificate ownership and release evidence requirements. Removed duplicated lab schema ownership. |

## Open decisions

These decisions block implementation or acceptance. Keep them visible until an accountable owner approves a recorded outcome.

| Decision | Why it matters | Owner | Gate |
|---|---|---|---|
| Target architecture and supported runtime | Selects database, deployment, integration boundaries and migration path. | TBD | Roadmap Gate 0 |
| Shared encounter lifecycle and open-or-reuse rules | Prevents duplicate visits across MRU registration, appointment check-in and queues. | TBD | Roadmap Gate 1 |
| Walk-in triage policy | Table 29 requires a referral for its triage path and does not describe walk-ins. | Clinical owner | Plan 02 triage |
| Queue priority and emergency bypass policy | WF-08 specifies chronological order. Any reordering changes access and fairness. | Clinical/operations owner | Plan 02 staging |
| Time-restricted correction window | Table 62 says clinical updates have a time restriction but gives no window. | Clinical/records owner | Plan 03 roles |
| KPI set and cadence | The prose says 26 KPIs and Annex 1 lists 18 identifiers. | Reporting owner | Plan 05 KPI catalogue |
| NFR-26 interpretation | Description says 200 transactions/day; acceptance says 200 simultaneous transactions. | Architecture/operations owner | Roadmap Gate 0 |
| External interfaces and source-of-truth | HL7/FHIR, DICOM/PACS, DHIS2, pathology and device contracts are not all defined. | Integration owner | Roadmap Gate 0 |
| Retention and legal-hold policy | Ten-year archiving is a policy recommendation and must be checked against current law. | Data controller/legal owner | Roadmap Gate 6 |
| Clinical safety gates | Result release, blood compatibility, medication administration and certificate signing need owners. | Clinical safety owner | Each affected plan |

## Baseline decisions and cautions

1. **The visit/encounter is the clinical unit of work.** Patient identity remains longitudinal; appointments, triage, clinical notes, orders/results, admission, quotation, claim and invoice must be traceable to the correct encounter/visit.
2. **Do not attach all new scope to the existing JSON fields.** Keep backward compatibility during phased migrations, but introduce normalized, auditable entities for orders, results, bed assignments, referrals, queue events, payments and medication stock where lifecycle/ownership matters.
3. **Keep HMS-rewrite unless architecture review decides otherwise.** The reference deployment describes Bahmni 0.92/OpenMRS/OpenELIS/Odoo/dcm4chee on CentOS 7.6. That is a 2020 reference, not a safe instruction to deploy obsolete components. Decide whether to keep the Flask modular monolith and implement standards-based adapters or adopt supported components; record the decision and migration/data-retention implications before substantial integration work.
4. **Localize as a product requirement.** Preserve canonical date/time and units internally; add Ethiopian-calendar display/input, ETB, metric units, configurable local languages and local address fields with tested conversions.
5. **Clinical safety and availability are gates.** Do not claim production readiness from route coverage alone. Require role-based UAT, data migration/backup restore drills, security checks, 200-user load evidence and clinical sign-off.

## Definition of done for spec coverage

A WF/NFR is complete only when:

- Its main flow, alternatives, unavailable-service path and failure/recovery behavior have acceptance criteria traced to this plan.
- The relevant schema migration is reviewed, repeatable on a clean database, and preserves/backfills legacy data safely.
- Authorized roles can perform the flow; unauthorized roles and organizational units are denied and tested.
- Automated workflow/regression coverage passes and the clinical owner signs the corresponding UAT scenario.
- Audit, localization, performance and interoperability requirements that apply to the flow are verified, not assumed.
