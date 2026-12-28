# WF-01–20 as Qrokflow features

WF-01–20 are FMOH **features**, not a separate workflow runtime. Each workflow is implemented as Qrokflow pages, tabs, views, forms and registered actions. There is no workflow console and no "start workflow" button in the product surface.

| WF | Feature | Qrokflow surface | Registered capability | Evidence |
|---|---|---|---|---|
| WF-01 | Patient registration | `patient.list` → Register patient tab/form | `patient.register` | `tests/fmoh_features.py` |
| WF-02 | Patient search and chart context | `patient.list` directory + `patient.workspace` | `patient.search`, `patient.get` | `tests/fmoh_features.py` |
| WF-03 | Post payment, deposit and payer ledger | `financial.billing` → Payment, Deposits, Payments tabs | `billing.invoice.payment`, `billing.deposit.receive/refund` | `tests/deposits.py`, `tests/fmoh_features.py` |
| WF-04 | Service quotation, editable invoices and bill-to-claim transfer | `financial.billing` → Quotation, Edit invoice, Transfer to claim | `billing.invoice.create/update`, `rcm.claim.from_bill` | `tests/billing.py`, `tests/fmoh_features.py` |
| WF-05 | Referral in | `clinical.referrals` → Referral in | `referral.create` | `tests/fmoh_features.py` |
| WF-06 | Referral out | `clinical.referrals` → Referral out | `referral.create` | `tests/fmoh_features.py` |
| WF-07 | Referral feedback | `clinical.referrals` → Feedback | `referral.create` | `tests/fmoh_features.py` |
| WF-08 | Automatic service queues | `clinical.queue` (no manual add) | `queue.call/complete`; auto-enqueue from registration/check-in/lab/radiology/pharmacy/ER | `tests/encounters.py`, `tests/fmoh_features.py` |
| WF-09 | Vital signs | `clinical.records` → Vital signs | `vitals.record` | `tests/fmoh_features.py` |
| WF-10 | Clinical chart | `clinical.records` → New record | `medical_record.create/update` | `tests/fmoh_features.py` |
| WF-11 | Chart review / history | `patient.workspace` tabs + `clinical.records` print | patient/record queries | `tests/fmoh_features.py` |
| WF-12 | Appointment scheduling | `clinical.appointments` | `appointment.create/update` | `tests/fmoh_features.py` |
| WF-13 | Bed availability | `clinical.beds` + `emergency.board` | `bed.save/assign/release` | `tests/fmoh_features.py` |
| WF-14 | Admission | `emergency.admissions` + `emergency.board` admit | `emergency.admission.create` | `tests/fmoh_features.py` |
| WF-15 | Laboratory order | `clinical.labs` (bulk checklist default, searchable; per-test urgency + notes; auto lab queue) | `lab.create/results/bulk_create` | `tests/fmoh_features.py` |
| WF-16 | Prescribing and dispensing | `clinical.medications` + `clinical.pharmacy` (queue, stock, dispense, history) | `medication.bulk`, `medical_record.create`, `pharmacy.stock.receive/adjust`, `pharmacy.dispense`, `pharmacy.mark_unavailable` | `tests/pharmacy.py`, `tests/fmoh_features.py` |
| WF-17 | Radiology | `clinical.radiology` + examination catalogue | `radiology.order/report`, `radiology.exam.save`, daily quota enforcement, report templates | `tests/radiology.py`, `tests/fmoh_features.py` |
| WF-18 | Blood bank | `clinical.bloodbank` | `blood.request/status` | `tests/fmoh_features.py` |
| WF-19 | Result notification and access | `clinical.results` + `clinical.labs` results | `result.record`, `lab.results` | `tests/fmoh_features.py` |
| WF-20 | Reports, KPIs, certificates and exports | `reports.overview` (KPIs, financial, activity, appointments, audit, certificates, builder) | report/KPI queries, `certificate.issue`, KPI CSV export | `tests/kpis.py`, `tests/fmoh_features.py` |

## Visit spine

Every WF record is attached to one canonical `Encounter`. Registration opens the visit; appointment check-in joins it; clinical, laboratory, radiology, pharmacy, blood, billing, referrals, results and queues store `encounter_id`. Closed visits are never reused. See `tests/encounters.py`.

## Rules applied

- Every page, tab, view, form and action is declared in pack-owned `packs/<pack>/pages/*.yaml` (generic admin in `packs/core_platform/pages`, healthcare in `packs/healthcare/pages`).
- Python supplies only registered queries and commands.
- No WF-specific Flask route or template exists.
- The legacy feature blueprints and templates have been removed.
- `tests/fmoh_features.py` exercises every feature surface and the representative action path.
