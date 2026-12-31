# OncoEngine — QF-only oncology EMR

A faithful reconstruction of the legacy **OncoEngine** oncology EMR
(`http://90.0.0.211`) built **entirely in Qrokflow YAML** — tables, relations,
permissions, pages, queries and commands. There is no oncology Python connector;
the QF engine plus the `core_platform` pack runs it.

## What was cloned

From the legacy ASP application's modules:

| Legacy area | QF tables / pages |
|---|---|
| Reception / patient registry | `patients`, `patient_insurances`, `insurance_payers`, `insurance_plans`, `price_lists` |
| Scheduling | `appointments`, `clinics`, `doctors` |
| EMR encounter | `encounters`, `encounter_diagnoses`, `patient_habits`, `vitals` |
| Chemotherapy | `chemo_protocols`, `chemo_cycles`, `chemo_orders` |
| Laboratory | `lab_tests` |
| Billing / cash | `invoices`, `invoice_lines`, `payments`, `services` |
| Pharmacy / inventory | `drugs`, `stock_levels`, `stock_movements` |
| Documents | `patient_documents` |
| Masters | clinics, clinicians, insurers, plans, price lists |
| Reports | activity + revenue summaries |

## Run

```bash
# create / seed the isolated database
./projects/oncoengine/run.sh reset-db

# serve on http://127.0.0.1:8060 (admin / admin123)
./projects/oncoengine/run.sh serve
```

## Layout

```text
projects/oncoengine/
  qf/app.yaml                 app identity + login branding
  qf/navigation.yaml          sidebar groups (Reception, EMR, Finance, Inventory, Admin)
  qf/db/manifest.yaml         pack -> table/relation files
  qf/db/tables/core.yaml      generic/admin tables (copied from the reference pack)
  qf/db/tables/oncology.yaml  24 oncology domain tables
  qf/db/relations/oncology.yaml
  qf/db/permissions/crud.yaml table-level CRUD contract
  qf/db/permissions/rules.yaml row/field equations
  pages/_global.yaml          44 native queries + 24 native commands
  pages/*.yaml                pages: dashboard, patients, chart, appointments,
                              encounters, chemo, labs, billing, inventory, masters, reports
```

## Pages

- **Dashboard** — live counts of patients, appointments, encounters, cycles, labs, invoices.
- **Patients** — search/register/edit; row opens the patient chart. Mirrors `BasicPatient.asp` fields: names, birth date, national ID, phones, email, address, occupation/employer, referral, emergency contact, preferred communication, price list.
- **Patient chart** — tabs: overview, encounters, appointments, chemotherapy, labs, vitals, diagnoses, insurance, billing, documents.
- **Appointments** — schedule, book, edit/status.
- **Whiteboard** — appointments grouped by status (scheduled, checked in, in consultation, completed, cancelled, no-show).
- **Encounters** — mirrors `emr.asp`: introduction, history date, complaint, present/past/family history, habits (smoking, alcohol, caffeine, diet, drugs, other), examination date/general/local, menopausal status, specialist visit, assessment, plan, plus a printable Story view.
- **Chemotherapy** — protocols, cycles, drug orders with "mark given".
- **Laboratory** — order and result entry.
- **Billing** — invoices, payments, services.
- **Pharmacy stock** — drugs, stock on hand, movements, adjustments.
- **Masters** — clinics, clinicians, insurers, plans, price lists.
- **Reports** — activity and revenue.

## Custom views

The Visit chart is a custom QF view type (`patient_chart`), not a bespoke route.
Step-by-step guide with the worked example: `docs/custom-views.md`.

**Patient in context:** opening a chart and choosing **Set active patient**
stores the patient in the session; the context bar then follows you across every
screen, with **Open chart** and **Clear context** on the chart.

## Fidelity

This is a **structural clone** of the OncoEngine app on `90.0.0.211`, built from the
screen map captured during read-only reconnaissance (module paths, navigation
labels, `BasicPatient.asp` field names, `emr.asp` note sections). It is not a
pixel-identical copy of the ASP markup, and it does not import production data.
Pixel/byte-identical output requires either live access to the legacy server or a
saved page/asset snapshot.

## Sample data

`run.sh reset-db` leaves the database empty. To populate the demo dataset:

```bash
./projects/oncoengine/run.sh reset-db
.venv/bin/python projects/oncoengine/scripts/seed_demo.py
```

Creates 12 patients, encounters, diagnoses, vitals, grouped lab orders with
results, chemotherapy cycles planned from regimens (dose calculated), invoices
with lines and payments, drugs/stock, appointments and priced service lists.

## Chemotherapy dosing

- Regimen lines (`chemo_protocol_drugs`) carry dose basis: **mg/m²**, **mg/kg**
  or **fixed**, per day and frequency.
- **Plan cycle** takes height/weight, computes **BSA (Mosteller)**, and creates
  one order per regimen drug with the calculated dose.
- **Day schedules resolve to real dates** from the cycle's planned date:
  `D1-D5` → consecutive dates, `D1,D15` → +14 days, `W1,W2` → weeks.
  Each order stores `day_schedule`, `start_date`, `end_date` (shown in the cycle
  panel and pharmacy/nursing queues).
- Seeded example: Doxorubicin `60 mg/m² × BSA 1.753 = 105.17 mg`;
  Cyclophosphamide `600 mg/m² = 1051.67 mg`; Carboplatin fixed `450 mg`.

## Cycle panel

Clicking a cycle opens **Chemotherapy cycle** with:

- **Drugs** (default) — each regimen drug with **basis, calculated dose,
  reduction %, actual dose, max-dose cap, status**; row opens per-drug edit.
- **Issue cycle** — applies a **general reduction %** to every drug (and AUC
  target / CrCl for Calvert), then marks the cycle active; each drug can be
  overridden afterwards.
- **Edit protocol** — edit the regimen header and its drug lines (basis,
  mg/m², mg/kg, fixed/AUC, max dose, day, step) without leaving the cycle.
- **Summary** — BSA, dose reduction, dose level, notes.

### Dose rules (inspired by the CTH regimen calculator)

| Basis | Calculation |
|---|---|
| `BSA` | dose × min(BSA, **2.0**) |
| `WEIGHT` | dose × weight |
| `FLAT` | fixed dose |
| `AUC` | AUC × (CrCl + 25) — Calvert |

A **max dose** caps the result. **Steps** (`treatment_steps`) are general and
reusable: regimen days (D1/D8/D15), dose levels (100/75/50%) and doctor degrees
(Consultant/Specialist/Registrar), managed under Chemotherapy → **Steps**.

## Chemo workflow (pharmacy + nursing)

State machine on each chemo order:

```
ordered → verified → prepared → dispensed → given   (or skipped)
```

1. **Doctor** plans/issues the cycle → orders are `ordered`.
2. **Pharmacy → To verify** → *Verify* records `verified_by` / `verified_at`.
3. **Pharmacy → To prepare** → lot/batch + expiry + notes → `prepared_by/at`.
4. **Pharmacy → To dispense** → `dispensed_by` / `dispensed_at`.
5. **Chemo administration → To administer** → nurse signs:
   - the **signature is the logged-in account** (name + timestamp captured
     server-side, shown read-only as "Signing as")
   - optional administration notes
   - records `administered_by`, `administered_at`, `signed_by`, `status = given`
   - or **Skip** with a reason.
6. **Given / skipped** tab shows the full audit: who verified/prepared/dispensed,
   who administered/signed, timestamps and notes.

Every transition captures the acting user's name server-side, so the record is
attributable without extra typing.

## Billing

- Invoices, **invoice lines** (service/description/qty/price with computed
  amount), payments, services, and price lists with priced service lines.
- Invoice rows expand to **Invoice lines** and **Payments**.

## Why it is a QF project

- Every table, relation, permission, page, view, query and command is YAML.
- Zero per-screen Python routes or templates.
- Login branding and sidebar come from `qf/app.yaml` / `qf/navigation.yaml`.
- The only Python is the QF engine and the generic `core_platform` pack.
