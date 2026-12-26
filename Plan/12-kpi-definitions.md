# KPI definitions

`reports.kpis` computes these metrics from live Qrokflow data for a selected period
(month, quarter, year or custom range). `reports.kpis_export` emits the same
metrics as a two-column `metric,value` CSV that can be mapped to a DHIS2 data
set once the national endpoint, data elements and category combinations are
confirmed.

| Metric | Source | Definition |
|---|---|---|
| New patients | `patients.registration_date` | Registrations inside the period. |
| Outpatient visits | `encounters.created_at`, type outpatient/home | Outpatient and home encounters opened in the period. |
| Admissions | `encounters.admitted_at`, type inpatient | Inpatient admissions in the period. |
| Discharges | `encounters.discharged_at`, type inpatient | Inpatient discharges in the period. |
| Active admissions | `encounters.status = admitted` | Current inpatient occupancy at report time. |
| Laboratory orders | `laboratory_tests.test_date` | Lab orders in the period. |
| Radiology orders | `radiology_orders.created_at` | Radiology orders in the period. |
| Prescriptions | `medical_records.created_at` with medications | Prescriptions issued in the period. |
| Units dispensed | `pharmacy_dispenses.dispensed_at/quantity_dispensed` | Units actually dispensed in the period. |
| Revenue billed | `billing.invoice_date/total_amount` | Invoiced amount in the period. |
| Revenue collected | `payments.direction=payment/amount` | Paying ledger entries in the period. |
| Outstanding | `billing.total_amount - paid_amount` | Unpaid balance on invoices in the period. |
| Bed occupancy | `beds.status` | Occupied beds divided by configured beds at report time. |
| Average length of stay | inpatient `admitted_at`/`discharged_at` | Mean stay for discharges in the period. |
| Visits by service | `encounters.department_id` → `clinics.display_name` | Encounter counts grouped by clinical service. |
| Collections by method | `payments.method` | Collected amount grouped by cash/card/mobile/bank/insurance/CBHI/credit/staff/deposit. |

## DHIS2 boundary

The current export is a deterministic flat file, not a live DHIS2 push. A live
connector requires the approved DHIS2 base URL, API version, data set UID,
data-element UIDs, category option combos, period format and retry/idempotency
contract. Until those are supplied, the CSV is the handoff artifact and is
generated from the same query used by the on-screen report.
