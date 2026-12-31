# Pulsonics → OncoEngine gap analysis

Source: `projects/his-docs/pulsonics-emr`
(`11-feature-inventory.md`, `03`, `04`, `05`, `06`, `07`, `08`, `10`).

Legend: **✅ present** · **🟡 partial** · **❌ missing**

## Access & shell

| Feature | Status | Notes |
|---|---|---|
| Email/password login | ✅ | QF auth |
| Self-service registration | ❌ | Admin creates users (same as Pulsonics' gap) |
| Password reset | 🟡 | Auth exists; no reset flow |
| Language selector | ❌ | English only |
| Location/facility selector (global, scopes queues) | ❌ | No facility/ward hierarchy |
| Bottom nav / mobile shell | ✅ | Patients · Chemo · Pharmacy · Nursing · Home |
| Offline banner + retry | ❌ | Not implemented |

## Census / patients

| Feature | Status | Notes |
|---|---|---|
| Department accordion + cards | 🟡 | Grouped view exists; currently **flat list** by decision |
| All / Inpatients / Outpatients filters | ❌ | No inpatient flag |
| Hide finished / expand all | ❌ | |
| Search name / MRN / birth | 🟡 | Name, MRN, phone, national ID (no birth) |
| VIP aliasing / test-patient flag | ❌ | |
| Patient banner + Actions menu | ✅ | Name, MRN, age/sex chips |
| Merge duplicate patients | ❌ | |
| Demographic edit | ✅ | |

## Patient chart

| Feature | Status | Notes |
|---|---|---|
| Review / Chart / Details tabs | ✅ | Chat and Logs missing |
| ~20 editable review cards | 🟡 | Review = encounter list; details + clinical sections |
| Vitals **time-series charts** | ❌ | Vitals captured as rows only |
| Clinical results series | ❌ | Labs are tabular |
| Audit log tab (filters, "patient viewed") | ❌ | No patient audit |
| Patient chat tab | ❌ | No messaging |
| Allergy/infection/risk chips | ❌ | No clinical profile |
| Documents | ✅ | Patient documents list |
| Insurance | ✅ | Insurer/plan/insured ID |

## Orders

| Feature | Status | Notes |
|---|---|---|
| Nursing orders (frequency, performed / not performed) | ❌ | |
| Medication orders (general, allergy banner, given/not given) | ❌ | Only **chemo** orders |
| Procedure orders + reports | ❌ | |
| Stop / edit orders | 🟡 | Chemo orders yes; general meds no |
| Prescription print / supersede queue | ❌ | |
| Chemo regimens + dose calculation + day schedules | ✅✅ | **Beyond Pulsonics** |
| Lab orders + results + catalogue | ✅ | Beyond Pulsonics |

## Patient flow

| Feature | Status | Notes |
|---|---|---|
| Admission wizard / draft | ❌ | |
| Anonymous admission | ❌ | |
| Outpatient arrival / waiting room | 🟡 | Appointments + appointments board only |
| Transfer / move / discharge | ❌ | |
| Merge duplicates | ❌ | |

## Worklists

Pulsonics has **8 role queues**. OncoEngine has **chemo-specific** queues.

| Pulsonics queue | Status | Notes |
|---|---|---|
| Procedures (schedule/reject/report) | ❌ | |
| Medications (mark prepared, bulk) | 🟡 | Chemo verify/prepare/dispense only |
| Appointments (requests/upcoming/past) | 🟡 | List + book; no requests/past split |
| Waiting room (arrivals, status verbs) | ❌ | |
| Follow-ups | ❌ | |
| To print (prescriptions) | ❌ | |
| To finalise (documentation) | ❌ | |
| Billing (open/completed, insurance) | 🟡 | Invoices list; no finalisation workflow |
| Chemo pharmacy queue | ✅ | Verify → prepare → dispense |
| Chemo administration queue | ✅ | Sign + skip + history |
| Bulk "mark all prepared" | ❌ | Row-by-row only |

## Pharmacy / stock

| Feature | Status | Notes |
|---|---|---|
| Stock, batches, expiry | ✅ | OncoEngine has drug stock + movements (Pulsonics lacks this) |
| Interaction checking | ❌ | Requires drug knowledge base |
| Allergy prompt | ❌ | No allergy profile |

## Messaging

| Feature | Status |
|---|---|
| Encounter chat rooms | ❌ |
| Attachments / read receipts / threads | ❌ |

## Reporting

| Feature | Status | Notes |
|---|---|---|
| KPI dashboard | 🟡 | Counts + recent activity |
| 40+ KPIs, scope + range | ❌ | |
| CSV / PDF export | ❌ | |
| Role-gated reports | 🟡 | `view_dashboard`; no report role split |

## Administration

| Feature | Status | Notes |
|---|---|---|
| Organisation profile / timezone | ❌ | |
| Users & roles UI | 🟡 | Roles seeded (Oncologist/Pharmacist/Nurse); no screens |
| Granular permission matrix | 🟡 | Capability-gated commands; no matrix UI |
| Locations / wards / beds | ❌ | Clinics only |
| MRN rules | ❌ | |
| Clinical catalogs (tenant-editable) | 🟡 | Lab catalogue + masters only |
| Triage questionnaire | ❌ | |
| Task thresholds / waiting-room alarms | ❌ | |
| BYO S3 / LLM / push / portal | ❌ | Out of scope |

## Where OncoEngine is already ahead

1. **Chemotherapy engine**: regimens, mg/m² / mg/kg / FLAT / AUC (Calvert), BSA cap 2.0,
   max-dose caps, general reduction + per-drug override, day schedules resolved to real dates.
2. **Grouped lab orders** with a real catalogue and server-side unit/reference.
3. **Pharmacy stock** with movements (Pulsonics has none).
4. **Roles with per-transition capabilities** for the chemo workflow (Pulsonics ships roles with
   almost no permissions).

## Recommended next builds (priority)

1. **Vitals chart** on the chart (data already stored) — high value, low cost.
2. **Patient audit log tab** + "patient viewed" event — safety/audit.
3. **Allergy/clinical profile chips** + allergy banner on orders — safety.
4. **Waiting room + arrival statuses** over appointments.
5. **Nursing orders** and **general medication orders** with given/not-given.
6. **Worklists**: procedures, to-print, to-finalise, billing.
7. **Merge patients**.
8. **Admin**: users/roles UI, locations/wards, catalogs.
