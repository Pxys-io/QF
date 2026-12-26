# 14 — Pulsonics / his-docs parity matrix

**Sources:** `projects/his-docs/pulsonics-emr/11-feature-inventory.md`,
`08-settings.md`, `04-patient-chart.md`, `06-worklists.md`;
`projects/his-docs/spec/30,40,50,60`.

Legend: **✅ parity** · **⚠️ partial / different design** · **— out of scope**.
Every ✅ row is exercised by the test named in the final column.

## Access and onboarding

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Email/password sign-in | ✅ | `/auth/login` | E2E |
| Self-service sign-up | ⚠️ | Users are created by an administrator (appropriate for an internal hospital system) | `tests/staff` via E2E |
| Self-service password reset | ⚠️ | Administrator reset, matching the documented product | — |
| Language selector | — | Amharic/localisation is a separate backlog item | — |
| Tenant setup wizard | ⚠️ | Organisation, operations, catalogs and MRN settings replace the 11-step wizard | `tests/catalogs.py` |
| MFA / SSO / encryption escrow | — | Infrastructure concern, not implemented | — |

## Census and patient search

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Department-grouped card census | ✅ | Care-setting grouped cards with ward/department headers | `tests/clinical_ux.py` |
| All / Inpatients / Outpatients filters | ✅ | `care`, `gender`, `hide_finished` filters | `tests/clinical_ux.py` |
| Patient search by name/MRN/phone | ✅ | Live census search | `tests/clinical_ux.py` |
| Clinical chips (allergy/infection/flag) | ✅ | Active profile chips on every card | `tests/profile.py` |
| Test-patient / VIP identity | ⚠️ | Test patients can be flagged in the profile; VIP masking was removed at the owner's request | — |
| Dental forensic search | — | Dental module is out of scope | — |
| Admit from census | ✅ | Census action opens the admission form | E2E |

## Patient chart

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Persistent patient banner | ✅ | Shell context bar with visit and open-chart action | E2E |
| Multi-tab chart | ✅ | Overview, Clinical, Nursing, Profile, Appointments, Vitals, Billing, Timeline, Logs, Chat, Related | E2E |
| Editable clinical profile | ✅ | Allergies, symptoms, infections, lifestyle, risk flags, diagnoses, notes | `tests/profile.py` |
| Vitals time series | ✅ | One Chart.js card per measure with its own axis; catalog time frames | `tests/clinical_ux.py` |
| Audit log incl. patient viewed | ✅ | Time/type filters; `patient.view` records every chart open | `tests/clinical_ux.py` |
| Encounter chat | ✅ | Automatic per-visit room, members, composer, chart tab | `tests/chat.py` |
| Full patient record | ✅ | Printable record across every domain (`$everything` pattern) | `tests/profile.py` |
| Allergy safety banner | ✅ | Medication and record forms show active allergies | `tests/profile.py` |
| AI chart analysis | — | Bring-your-own-LLM integration is out of scope | — |

## Orders and clinical tasks

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Nursing orders | ✅ | Frequency, dates, instructions, performed/not-performed log, stop | `tests/nursing.py` |
| Medication prescribing | ✅ | Bulk prescription with medication dictionary and dispense lines | `tests/pharmacy.py` |
| Medication given / not given | ⚠️ | Pharmacy prepare/dispense lifecycle; no separate administration record | `tests/pharmacy.py` |
| Procedure orders and reports | ✅ | Radiology order, schedule, report, template | `tests/radiology.py` |
| Prescription print queue | ⚠️ | Prescriptions and full record print through the browser; no dedicated queue state | `tests/printing.py` |
| Documentation finalisation queue | — | Not implemented; billing reads invoices directly | — |

## Patient flow

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Admission | ✅ | Sectioned admission with bed, clinician, arrival, mobility, consciousness | `tests/catalogs.py` |
| Admission wizard with draft | ⚠️ | Shorter one-page flow; no resumable draft | `tests/catalogs.py` |
| Anonymous / no-name admission | — | Emergency placeholder identity not implemented | — |
| Outpatient arrival / check-in | ✅ | Queue and appointment check-in | `tests/encounters.py` |
| Move bed | ✅ | Transactional release/occupy with event | `tests/flow.py` |
| Transfer / discharge | ✅ | Ward transfer, disposition, notes, bed release | `tests/flow.py` |
| Merge duplicate patients | ✅ | Preview counts, move all domains, keep one draft, deactivate source | `tests/flow.py` |

## Worklists

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Eight operational queues | ✅ | Waiting, nursing, medications, procedures, appointments, results, referrals, billing, inpatients | `tests/catalogs.py` |
| Action-first rows | ✅ | Call, complete, prepare, report, check in, log, stop, pay | `tests/catalogs.py`, `tests/nursing.py` |
| Waiting-room alarms | ✅ | Configurable minutes; overdue rows highlighted | `tests/catalogs.py` |
| Location scoping | ⚠️ | Per-patient ward/bed; no global location selector | — |

## Pharmacy

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Dispensing queue | ✅ | Pending/partial/full, FIFO expiry, unavailable path | `tests/pharmacy.py` |
| Stock, batches, expiry | ✅ | Richer than the documented product | `tests/pharmacy.py` |
| Active medication grouped by ward | ⚠️ | Dispense worklist with ward/bed column | `tests/pharmacy.py` |
| Allergy prompt | ✅ | Form banner | `tests/profile.py` |
| Drug interaction checking | — | Requires a drug-knowledge service | — |

## Messaging

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Encounter chat rooms | ✅ | Automatic room per visit; transcript survives discharge | `tests/chat.py` |
| Group / direct messages | — | Not implemented | — |
| Attachments, read receipts, threads | — | Not implemented | — |

## Reporting

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| KPI dashboard | ✅ | Operational KPIs with definitions | `tests/kpis.py` |
| Previous-period comparison | ✅ | Every KPI card shows the previous value/delta | `tests/kpis.py` |
| CSV export | ✅ | DHIS2-ready export | `tests/kpis.py` |
| PDF export | ✅ | Browser print/PDF with print-safe CSS | `tests/catalogs.py` |
| Role-gated reporting | ✅ | `view_reports` permission | `tests/role_access.py` |
| 40+ specialised quality KPIs | ⚠️ | Core flow/finance/clinical KPIs; not the full Pulsonics card set | `tests/kpis.py` |

## Administration

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Organisation profile | ✅ | Name, country, phone, address, bed count | `tests/catalogs.py` |
| Users and roles | ✅ | Staff directory, role editor, permission matrix | E2E, `tests/role_access.py` |
| Locations | ⚠️ | Clinics + wards/beds; no facility/room hierarchy | `tests/flow.py` |
| MRN rules | ✅ | Configurable first number/digits; unique; skips repeated digits | `tests/catalogs.py` |
| Time zone / domain | ✅ | Organisation time-zone setting | `tests/catalogs.py` |
| Clinical catalogs | ✅ | 15 seeded, tenant-editable lists with import-ready export | `tests/catalogs.py` |
| Task-monitoring thresholds | ✅ | Before/after/procedure warning settings | `tests/catalogs.py` |
| Triage questionnaire | ⚠️ | Five-level triage with vitals and notes; not tenant-versioned | `tests/workflows.py` |
| Waiting-room alarms | ✅ | Global threshold, overdue highlighting | `tests/catalogs.py` |
| Scope permission matrix | ⚠️ | General/table/module permissions; no facility/ward scope | `tests/role_access.py` |
| Patient portal | — | Out of scope | — |
| Cloud storage / AI / push / subscription | — | Vendor integrations, out of scope | — |

## Platform

| Capability | Status | Implementation | Evidence |
|---|---|---|---|
| Offline banner + retry | ✅ | Client banner | E2E |
| Deep-link safety / error boundary | ✅ | 404/500 page | `tests/clinical_ux.py` |
| Fast, non-freezing forms | ✅ | Combobox, guard, unsaved state | `tests/ux_forms.py` |
| Audit trail | ✅ | Patient and global audit | `tests/clinical_ux.py` |

## his-docs API / interoperability surface

| Capability | Status | Notes |
|---|---|---|
| FHIR facade (69 types) | — | Deliberately not cloned; the product is the application |
| SMART launch / OAuth scopes | — | Out of scope |
| Bulk `$export` | — | Out of scope |
| `Patient/$everything` | ⚠️ | Implemented as a printable full record, not a FHIR operation |
| Terminology search | ✅ | Local ICD-10-CM (74,879), ICHI, medication and lab dictionaries |
| `Patient/$match` | — | Duplicate merge exists, but not probabilistic matching |
| Charge capture / RCM | ✅ | Charges, claims, scrub, submit, denial, resubmission, invoices |
| Availability / appointments | ✅ | Clinic hours, holidays, slot generation |
| Consent / Provenance write | ⚠️ | Audit log, no FHIR Consent |

## Recommended next parity work

1. Medication administration (given / not given) and a dedicated prescription print queue.
2. Documentation finalisation and billing-review queues over the encounter.
3. Facility → department → ward → room → bed hierarchy.
4. Versioned triage questionnaire and a resumable admission draft.
5. Chat attachments, read receipts and group/direct rooms.
6. Only then consider a FHIR facade for external interoperability — it is a separate product surface,
   not a hospital workflow requirement.
