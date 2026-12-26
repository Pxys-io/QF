# HoloolHIS — User Journey Map (read-only reconnaissance)

**Target:** https://boulaq.docuin.com (tenant `Boulaq` — مستشفي بولاق الدكرور)
**Captured:** 4 December 2026, 23:20–00:20 local
**Method:** authenticated, read-only browsing with Playwright/Chromium. No record was created, edited, approved, paid, admitted, discharged, dispensed, cancelled or deleted. Create/edit pages were opened only when they are plain `GET` screens that render an empty form.
**Account role observed:** `Training User (Operations Team)` — the visible menu is broad (clinical + support + ERP) but several administrative areas (user administration, tenant settings) are not exposed to this role.

> Credentials are intentionally not reproduced in this document. Hospital ID `Boulaq`, user `Operation`; password held by the requesting team.

**Scale of evidence:** 300 distinct URLs captured, 309 screenshots, 28 module cards across 3 visible categories. Machine-readable dump: [`raw/pages.json`](raw/pages.json).

---

## Table of contents

1. [How the application is put together](#1-how-the-application-is-put-together)
2. [Sign in (tenant + SmartCAPTCHA)](#2-sign-in-tenant--smartcaptcha)
3. [Module launcher / home](#3-module-launcher--home)
4. [Patient registration & arrival](#4-patient-registration--arrival)
5. [Appointment booking & confirmation (Reception)](#5-appointment-booking--confirmation-reception)
6. [Patient arrival, visit queue & ticket (Reception)](#6-patient-arrival-visit-queue--ticket-reception)
7. [Doctor consultation queue (Out-Patient)](#7-doctor-consultation-queue-out-patient)
8. [OPD module — arrival, reservation, queue, payment](#8-opd-module--arrival-reservation-queue-payment)
9. [Emergency department (ER)](#9-emergency-department-er)
10. [Admission (IPD front office)](#10-admission-ipd-front-office)
11. [Inpatient care / nursing station](#11-inpatient-care--nursing-station)
12. [ICU / NICU / PICU / CCU / Burn Unit](#12-icu--nicu--picu--ccu--burn-unit)
13. [Operating Theater (OT)](#13-operating-theater-ot)
14. [Cardiac Catheterization (Cath Lab)](#14-cardiac-catheterization-cath-lab)
15. [Laboratory](#15-laboratory)
16. [Radiology / PACS](#16-radiology--pacs)
17. [Pharmacy](#17-pharmacy)
18. [Blood Bank](#18-blood-bank)
19. [Hemodialysis](#19-hemodialysis)
20. [Billing, cashiering & payments](#20-billing-cashiering--payments)
21. [Medical Records / HIM](#21-medical-records--him)
22. [Staff Management](#22-staff-management)
23. [Quality Control](#23-quality-control)
24. [Cleaning / Housekeeping](#24-cleaning--housekeeping)
25. [Equipment Management](#25-equipment-management)
26. [Clinical Insights (analytics)](#26-clinical-insights-analytics)
27. [Cash & Banking (ERP)](#27-cash--banking-erp)
28. [My Workspace](#28-my-workspace)
29. [Protocols & Training](#29-protocols--training)
30. [Profile, language, logout](#30-profile-language-logout)
31. [Cross-cutting UX patterns](#31-cross-cutting-ux-patterns)
32. [Gaps, blockers and unvisited pages](#32-gaps-blockers-and-unvisited-pages)
33. [Rewrite implications](#33-rewrite-implications)

---

## 1. How the application is put together

**Stack signals (observed, not assumed):**
- ASP.NET Core Razor Pages: `?handler=Refresh`, `?handler=Save`, `__RequestVerificationToken` antiforgery fields on every form.
- jQuery + Bootstrap 3-era markup (`x_panel`, `x_title`, `btn btn-app`, `col-md-*`), DataTables (First/Prev/1..n/Next/Last pager), Select2-enhanced selects, Chart.js charts, SweetAlert2 dialogs, daterangepicker, inputmask.
- Server-rendered HTML with small JS helpers (`labAct('neworder')`, `receptPick(...)`, `pacsCmd('View')`, `openPatient(...)`) that submit POST **commands** (`command=New|Edit|Search|…`) rather than exposing REST endpoints.
- Multi-tenant by `Hospital` id at login; hospital name is shown in Arabic in the header.

**Navigation model:**
- Global chrome: logo → `/admin/modules`; hospital name; user menu (`/shared/profile`, change-language POST, `/admin/modules`, `/logout`).
- Left rail / collapsible sidebar per module. Many module sidebars contain **two groups** (e.g. Out-Patient has `Nurse` and `Doctors`), each with its own dashboard.
- Left-rail links in the module dashboards are collapsed and only appear on hover; the crawler read them from the DOM.
- Some modules share an identical template (ICU/NICU/PICU/CCU/Burn; all `*/requestitems`, `*/returnitems`).

**Form conventions:**
- Most pages carry a hidden GET form `#bedReservationToken` holding only the antiforgery token — a global helper, not a business form.
- Business forms are `method="post"` with a hidden `command` field. There is **no HTML5 validation**: labels carry `*` but `required` is `false` on the observed inputs, and no `pattern`/`min`/`max` attributes were present. Validation is server-side and surfaced as a red banner.
- Selects are plain `<select>` elements enhanced at runtime; numeric inputs are `type="number"` without min/max.

---

## 2. Sign in (tenant + SmartCAPTCHA)

**Goal:** authenticate a hospital user into the correct tenant.
**Actor:** any staff user.
**Entry point:** `https://boulaq.docuin.com/login?ReturnUrl=%2Finpat%2Ftests`. In the observed run the post-login landing page was `/admin/modules`; the `ReturnUrl` was not honoured.

**Steps**

| # | Action | URL |
|---|--------|-----|
| 1 | Open the login page; brand panel "Welcome back / Sign in to your hospital account" | `/login?ReturnUrl=%2Finpat%2Ftests` |
| 2 | Enter **HOSPITAL ID** `Boulaq` | same |
| 3 | CAPTCHA area appears **only after the hospital id is entered** | same |
| 4 | Tick **I'm not a robot** — this reveals the captcha image and the answer box | same |
| 5 | Read the 5-character image, type it into **SmartCAPTCHA** | same |
| 6 | Enter username + password, press **Sign in** | same |
| 7 | Land on the module dashboard | `/admin/modules` |

**Form fields**

| Label | name / id | Type | Req | Notes |
|---|---|---|---|---|
| HOSPITAL ID | `Hospital` / `#hospital` | text | * (label) | placeholder "Enter hospital ID" |
| USERNAME | `Username` / `#uname` | text | * | placeholder "Enter username" |
| PASSWORD | `Password` / `#pass` | password | * | placeholder "Enter password" |
| I'm not a robot | — / `#smartCaptchaCheck` | checkbox | no | reveals challenge |
| SmartCAPTCHA | `SmartCaptchaAnswer` | text | implied | placeholder "Type the characters"; 5 uppercase letters |
| (hidden) | `smartCaptchaSessionToken` | hidden | — | server session token, id only (no `name`) |
| (hidden) | `SmartCaptchaPassToken` | hidden | — | pass token after a correct challenge |
| (hidden) | `SmartCaptchaChallengeToken` | hidden | — | challenge id |
| (hidden) | `__RequestVerificationToken` | hidden | — | antiforgery |

**Behaviours / errors observed**
- Captcha image is a 170×60 PNG served as `data:` URI in `#smartCaptchaImage` inside `#smartCaptchaChallenge`.
- Submitting with an empty/invalid code returns the same page with: **"Please enter the security code shown in the image."**
- Challenge is **case-sensitive**; the image contains 5 uppercase alphanumerics with noise lines.
- Language switch link: text `العربية — Arabic login`, href `/login` (does not preserve the return URL).
- Footer: `Privacy - Terms`, `© 2026 HoloolHIS. All rights reserved.`

**Screenshots:** [`screens/01-login.webp`](screens/01-login.webp), [`screens/01b-login-with-captcha.webp`](screens/01b-login-with-captcha.webp), captcha sample [`raw/captcha.png`](raw/captcha.png).

---

## 3. Module launcher / home

**Goal:** choose an application area.
**Actor:** all users; the card set is role-filtered server-side.
**Entry point:** `/admin/modules` (also "User Modules" in the user menu and the logo).

**Layout**
- Header: logo, Arabic hospital name `مستشفي بولاق الدكرور`, user chip `Training User (Operations Team)`.
- Time clock bar: `12/4/2026, 11:23:03 PM` + **Punch** button and four unlabeled totals `TIME IN · LUNCH OUT · LUNCH IN · TIME OUT` (all empty/zero at capture). **Punch is a mutation — not clicked.**
- Search box "Search modules…" and filter chips: **All · HIS · Clinical · Support · CRM & HelpDesk · ERP**.
- Three rendered category bands:
  - **Clinical & Patient Care — 18 modules**
  - **Hospital Support Services — 9 modules**
  - **CRM & HelpDesk System Modules — heading present, 0 cards for this role**
  - **ERP System Modules — 1 module**

**Module cards (label → route → description)**

| Category | Card | Route | Subtitle |
|---|---|---|---|
| Clinical | Reception | `/recept/dashboard` | Patient registration and front desk |
| Clinical | Out-Patient | `/doct/dashboard` | Outpatient clinic management |
| Clinical | Operation Theater | `/ot/dashboard` | Clinical OR workflow & WHO checklist |
| Clinical | Cardiac Catheterization | `/cath/dashboard` | Cath lab schedule, procedure, and recovery |
| Clinical | Pharmacy | `/pharm/dashboard` | Medication management |
| Clinical | Admission | `/inpatient/dashboard` | Inpatient Admission |
| Clinical | ER | `/er/dashboard` | Emergency Room management |
| Clinical | InPatient | `/inpat/dashboard` | Inpatient care management |
| Clinical | ICU | `/icu/dashboard` | Intensive Care Unit |
| Clinical | NICU | `/nicu/dashboard` | Neonatal Intensive Care |
| Clinical | PICU | `/picu/dashboard` | Pediatric Intensive Care |
| Clinical | CCU | `/ccu/dashboard` | Cardiac Care Unit |
| Clinical | Burn Unit | `/burnunit/dashboard` | Burn Unit |
| Clinical | Laboratory | `/lab/dashboard` | Lab tests and results |
| Clinical | Radiology/PACS | `/pacs/pacs` | Medical imaging and radiology |
| Clinical | OPD | `/opd/dashboard` | Outpatient reservation, arrival and payment |
| Clinical | Blood Bank | `/bloodbank/dashboard` | Blood donation and transfusion |
| Clinical | Hemodialysis Unit | `/hemodialysis/dashboard` | Dialysis treatment management |
| Support | My Workspace | `/mywork/home` | Calendar, tasks, messages, and my account |
| Support | Training | `/training` | Training Videos |
| Support | Protocols | `/protocols/default` | Clinical guidelines and protocols |
| Support | Medical Records | `/medicalrecords/dashboard` | Patient medical records and visit history |
| Support | Staff Management | `/mgmstaff/dashboard` | Staff schedules and management |
| Support | Equipments | `/equipment/equipmentdb` | Medical equipment management |
| Support | Quality Control | `/quality/dashboard` | Quality Control |
| Support | Clinical Insights | `/insights/dashboard` | Disease progression, journeys, and cost |
| Support | Cleaning | `/cleaning/dashboard` | Facility cleaning management |
| ERP | Cash & Banking | `/banking/banks` | Banks, reconciliation & cash flow |

**Screenshots:** [`screens/02-dashboard.webp`](screens/02-dashboard.webp).

## 4. Patient registration & arrival

**Goal:** find or create a patient, capture demographics and the reason for the visit, and open a visit.
**Actors:** receptionist, OPD clerk, ER registration nurse, dialysis clerk.
**Three equivalent entry points exist, sharing the same field vocabulary:**

| Variant | URL | Extra sections |
|---|---|---|
| OPD arrival | `/opd/arrival` | Patient Information · Department Visit · Emergency Contact |
| ER arrival | `/er/patientarrival` | Patient Information · Arrival Details · Emergency Contact · Initial Assessment |
| Dialysis registration | `/hemodialysis/register` | Patient Information · Emergency Contact (no visit/department) |

**Preconditions:** none; `Find` searches the existing master patient index by National ID / Patient ID / name, `Unknown/Not Egyptian` bypasses national-ID rules.

**Steps (OPD variant)**
1. Open `/opd/arrival` (nav: OPD → Patient Arrival).
2. Search an existing patient with **Find** (uses National ID or Patient ID) — or tick **Unknown/Not Egyptian** and type names manually.
3. Complete **Patient Information** (national ID, names, passport, nationality, DOB, gender, mobile, phone). National-ID front/back images are held in hidden fields `FrontImage`/`BackImage` (camera/scan integration).
4. Complete **Department Visit**: Department, Billing Program, Consultation Type, Arrival Date/Time, Chief Complaint.
5. Complete **Emergency Contact**: name, relationship, mobile, phone.
6. Press **Register Patient** (POST — not submitted during recon).

**Fields — OPD arrival (`/opd/arrival`, form `#opdArrivalForm`, POST)**

| Label | name | Type | Req* | Options / default / notes |
|---|---|---|---|---|
| Unknown/Not Egyptian | `UnknownId` / `#chkUnknownNationalId` | checkbox | no | value `true`; toggles national-ID requirement |
| National ID | `NationalId` / `#txtNationalID` | text | * | placeholder "National ID" |
| Patient ID | `PatientId` | text | no | existing MRN, filled by Find |
| First Name | `FirstName` / `#txtFirstName` | text | * | placeholder "First Name" |
| Last Name | `LastName` / `#txtLastName` | text | * | placeholder "Last Name" |
| Passport No | `PassportNo` | text | no | |
| Nationality | `Nationality` | select | no | **Egyptian** (default), Other, then ~190 countries alphabetically |
| Date of Birth | `DateOfBirth` / `#txtDateOfBirth` | date | no | |
| Gender | `Gender` / `#ddlGender` | select | no | Select Gender, Male, Female |
| Mobile | `Mobile` | text | no | placeholder "Mobile Number" |
| Phone | `Phone` | text | no | placeholder "Phone Number" |
| Department | `Department` | select | * | Select Department + 24 clinics (Cardiology, Dentistry, Dermatology, ENT, Gastroenterology, Gynecology & Obstetrics, Neurology, Nutrition, Oncology, Ophthalmology, Orthopedics, Pediatric, Physical Therapy, Urology, Family Medicine, Internal Medicine, Nephrology, Vascular, Oral & Maxillofacial, Hematology, Neuropsychiatry, Audiology, Rheumatology, Speech) — bilingual labels `English - عربي` |
| Billing Program | `BillingProgram` / `#ddlBillingProgram` | select | * | `نقدي` (cash, default value 1), `نقدي - أجنبي` (cash-foreign), `تأمين صحي` (health insurance), `نفقة الدولة` (state expense), `WHO` |
| Consultation Type | `ConsultationType` / `#ddlConsultationType` | select | * | `كشف عيادة مجاني` (free), `كشف عيادة نفقة` (state), `كشف عيادة إقتصادي` (economy) |
| Arrival Date | `ArrivalDate` | date | * | defaults to today |
| Arrival Time | `ArrivalTime` | time | * | defaults to now |
| Chief Complaint | `Complaint` | text | no | free text |
| Contact Name | `EmergencyName` | text | no | |
| Relationship | `EmergencyRelation` | select | no | Select, Parent, Spouse, Sibling, Child, Friend, Other |
| Emergency Mobile | `EmergencyMobile` | text | no | |
| Emergency Phone | `EmergencyPhone` | text | no | |

\* `*` is rendered in the label, but **no input carried the HTML `required` attribute**; enforcement is server-side.

**Fields — ER arrival additional (`/er/patientarrival`, form `#arrForm`)**

| Label | name | Type | Options / notes |
|---|---|---|---|
| Patient ID | `PatientCode` / `#txtPatientID` | text | placeholder "Filled when found" |
| Arrival Type | `ArrivalType` | select | **Walk-in** (default `walkin`), Ambulance, Inter-hospital Transfer |
| Mode of Transport | `Transport` | select | Select Transport, Private Car, Taxi, Ambulance, Public Transport, Walking |
| Accompanied By | `Accompanied` | select | Select Accompaniment, Alone, Family, Friend, Police, Paramedics |
| Chief Complaint | `Complaint` | select | Select Chief Complaint, Chest Pain, Abdominal Pain, Headache, Shortness of Breath, Fever, Trauma/Injury, Seizure, Other |
| Complaint Description | `ComplaintText` | text | placeholder "Brief description…" |
| Available Slot | `BedSid` | select | "Select available slot" + live slot list, e.g. `ER_Triage_03 / ER_Triage (ER_Triage)`, `ER_obs_Trauma_02 / ER_Trauma`, `ER_Pedi_01 / ER_obs_ped` |
| Suggested ESI | `Triage` | select | Leave for triage (0), ESI 1 – Resuscitation, ESI 2 – Emergency, ESI 3 – Urgent, ESI 4 – Semi-Urgent, ESI 5 – Non-Urgent |
| Registering Nurse/Staff | `StaffId` | select | Select Staff + staff directory |
| (hidden) | `IdFront` / `#hfNationalIdFront`, `IdBack` | hidden | base64/scan payloads |

**Tables**
- Both pages render the patient-result grid: `Patient ID (MRN) · Patient Name · En Name · National ID · Mobile · Nationality · BirthDate · Age`. Row click selects the patient (JS); no row-level links.
- A red **Missing** badge appears next to lookup fields that are mandatory but empty.

**Buttons:** `Clear`, `Register Patient` (POST), `Find` (search). **No save/destructive button was pressed.**

**Screenshots:** [`screens/39-opd-opd-arrival.webp`](screens/39-opd-opd-arrival.webp), [`screens/33-er-er-patientarrival.webp`](screens/33-er-er-patientarrival.webp), dialysis [`screens/105-hemodialysis-hemodialysis-dashboard.webp`].

**UX notes:** single long form in three visual panels; national ID drives lookup and (for Egyptians) auto-fills; `Unknown` checkbox is the escape hatch for unidentified/uninsured patients; no stepper, no client-side validation feedback; currency/insurance choice is captured at registration, not at cashiering.

---

## 5. Appointment booking & confirmation (Reception)

**Goal:** book a clinic appointment for a patient, confirm appointments, manage waiting lists and doctor vacations.
**Actor:** receptionist.
**Entry:** Reception → New Reservations (`/recept/newreservation`), Confirm Reservations (`/recept/appointconfirmation`), Waiting Lists (`/recept/waitinglist`), Doctors Vacations (`/recept/docvacation`).

### 5.1 New reservation
1. Open `/recept/newreservation`.
2. Search the patient by **Patient ID**, **Mobile No.** or free-text **Search for…**, press **Find**.
3. Select the row; the "Selected Patient" panel shows name and **Patient Points Balance**.
4. Complete the reservation panel (rendered by JS after selection) and submit. **The reservation form fields were not visible until a patient is selected, and selecting a row is a JS POST — so the exact reservation field set is a gap.** The page's hidden fields reveal the command envelope: `command`, `patientKey`, `selecctedtime` (sic), `interval`.

**Patient grid:** `Patient ID · Name · Category · Nationality · Country · City · Address · Notes · Mobile · IsActive` (10/page, 7 pages in the data set; `IsActive` = True/False). Buttons: `Find`, `New` (opens the patient editor through a POST command — not opened).

### 5.2 Confirm reservations
**URL:** `/recept/appointconfirmation` (POST filter).
**Filters:** Provider (doctor list), `From Date`, `To Date`, `searchtext`, `confirmed` (Not Confirmed / Confirmed). Button **Find**.
**Table:** `Patient ID · Patient Name · Mobile · Provider Name · Date · Time · Category · Case Type · Patient Category · Notes · Ticket ID`.
**Row actions (JS, not clicked):** `Confirm`, `Cancel`, `Not Confirmed`, `Change`, `Move To Waiting`.

### 5.3 Waiting list
**URL:** `/recept/waitinglist`. Filters: Provider, `searchtext`. Table: `Patient ID · Name · Mobile · Provider Name · Date · Category · Case Type · Patient Category`. Buttons `Find`, `Show Schedual` (sic).

### 5.4 Doctor vacations
**URL:** `/recept/docvacation`. Fields: `provider` (Doctor Name), `start`, `end`; grid `Start Date · End Date`; button `Add`. (Add is a mutation — not used.)

**Screenshots:** [`screens/211-reception2-recept-newreservation.webp`](screens/211-reception2-recept-newreservation.webp), [`screens/08-recept-confirm-reservations.webp`](screens/08-recept-confirm-reservations.webp), [`screens/214-reception2-recept-waitinglist.webp`].

---

## 6. Patient arrival, visit queue & ticket (Reception)

**Goal:** mark a booked patient as arrived, issue a ticket, watch the queue.
**Actor:** receptionist, clinic nurse.

### 6.1 Reception dashboard
**URL:** `/recept/dashboard`. Six KPI tiles: **TOTAL TODAY / Reservations**, **AWAITING PAYMENT / Not paid yet**, **WAITING / In department queue**, **IN CLINIC / With doctor**, **WAIT FOR PAYMENT / After clinic**, **DONE TODAY / Completed visits**. Below them: `QUICK ACTIONS` (New Reservation, Confirm Reservations, Current Visit Queue, Queue Display) and four live tables: **Today Appointments** (search + doctor + date + `Go`, button `Arrive`), **Ready For Payment** (button `Payment`), **Waiting for Close Invoice** (button `Close Inv.`), **POS Payment** (button `Payment`).

**Today Appointments filter:** `searchtext`, `provider` (`-- ALL Doctors --` + 12 doctors), `day` (date, defaults today).
**Table columns:** `Patient ID · Patient Name · Mobile · Doctor Name · Billing Program · Clinic · Appointment Category · Case Type · Reserv. Time · Patient Category · Room ID · Notes · Arrival Time · Notes · Reserved By · Confirmed By · Reserv. Date`.

### 6.2 Current visit queue
**URL:** `/recept/currentvisits`. Fields `searchtext`, `day`; buttons `Search`, `Today`.
**Table:** `Ticket · Patient ID · Patient Name · Clinic · Doctor · Visit Status · Ticket Issued · Arrival · Action`.
**Visit status vocabulary observed on the dashboard:** `Waiting`, `In Clinic`, `Wait For Payment`, `Ready For Services`, `In Services`, `Done`.

### 6.3 Queue display board
**URLs:** `/recept/queuedisplay` (+ `?view=clinic`, `?view=doctor`, `?view=both`). Full-screen public board, title `Now Serving - Clinic Queue Board`, `Full screen` button, empty-state `No patients in the queue yet`. No login chrome beyond a header.

**Screenshots:** [`screens/210-reception2-recept-dashboard.webp`](screens/210-reception2-recept-dashboard.webp), [`screens/212-reception2-recept-currentvisits.webp`](screens/212-reception2-recept-currentvisits.webp), [`screens/213-reception2-recept-queuedisplay.webp`].

---

## 7. Doctor consultation queue (Out-Patient)

**Goal:** a doctor (or nurse) sees who is waiting, calls the next patient into the room, and moves the visit through service stages.
**Actor:** doctor, clinic nurse. The module has **two role dashboards** in one sidebar: `Nurse → Nurse Dashboard /doct/dashboard` and `Doctors → Doctor Dashboard /doct/dashboard2`.

**URLs:** `/doct/dashboard` (nurse view, all doctors), `/doct/dashboard2` (doctor view with **Select Doctor** dropdown).

**Sections on both dashboards:** `Visits per Month`, `Monthly Invoices` (charts), then five live lists:
`Patient Waiting List`, `In Clinic`, `Ready For Services`, `In Services`, `Patient Served Today`.

**Table columns (shared):** `Appoint. Status · Patient ID · Name · Case Type · Arrival Time · Patient Category · Appointment Category · Room ID · Provider Name · Reservation Time · Notes · Ticket ID`.
**Filters:** date (`txtDateFilter`, `txtDateFilter2`), free-text search, doctor select.

**Actions visible (all JS / POST — not clicked):** `Waiting`, `In Clinic`, `Cancel`, `Select Room`, `Change Room`, `Keep` (hidden `changeCommand` values such as `keepRoom`).

**Room-change dialog:** contains Select Room, Cancel, Keep, Change Room.

**Screenshots:** [`screens/09-doct-doct-dashboard.webp`](screens/09-doct-doct-dashboard.webp), [`screens/15-doct-doct-dashboard2.webp`](screens/15-doct-doct-dashboard2.webp).

**Gap:** the actual clinical encounter/EMR screen (history, vitals, diagnosis, orders) is opened by selecting a patient row through a JS POST command. No GET URL for the encounter was discoverable, so the encounter form itself is **not documented**; see §32.

---

## 8. OPD module — arrival, reservation, queue, payment

**Goal:** the standalone outpatient department flow: register → reserve → queue → consult → pay.
**Actor:** OPD clerk, cashier, nurse.

### 8.1 Dashboard `/opd/dashboard`
KPI cards and two tables (`Today Queue`, `Done Today`) with columns `ID · Ticket · Reservation Date · Time · Patient · National ID · Department · Billing Program · Referral · Status`. Quick actions: Patient Arrival, Reservations, Today Queue, Today Done, Payments, Queue Display, Items Requests.

### 8.2 Reservation `/opd/reservation`
Fields: `NationalId`, `PatientId`, `PatientName`, `Department`*, `BillingProgram`*, `ConsultationType`*, `Day` (date)*, `TimeText` (time)*, `Notes`. Buttons `Find`, `Save Reservation` (not submitted).

### 8.3 Today queue `/opd/queue`
Tabs: **Department Queue**, **Wait For Payment**, **Lab Tests**.
Filter form: `Department` (All departments + 24 clinics), `Day`, three free-text inputs. Buttons `Refresh`, `Print QR Ticket` (print only), `Go`, `Payment`.
**Department queue columns:** `ID · Ticket · Reservation Date · Time · Patient · National ID · Department · Billing Program · Referral · Status`.
**Lab tests table:** `Patient ID · Patient · National ID · Clinic · Status` (20 rows).
**Queue display:** `/opd/queuedisplay` — public board, shows current clinic (`internal medicine clinic`) and `Full screen`.

### 8.4 Done today `/opd/queuedone`
GET filter: `department`, `day`. Table with the same queue columns.

### 8.5 Cashier report `/opd/cashierreport`
`From Date`, `To Date`; buttons `Show`, `OK`.

**Status vocabulary:** `Wait For Payment`, `Lab Tests`, `Done`, plus dashboard `Today Queue` / `Done Today`.

**Screenshots:** [`screens/38-opd-opd-dashboard.webp`](screens/38-opd-opd-dashboard.webp), [`screens/40-opd-opd-reservation.webp`](screens/40-opd-opd-reservation.webp), [`screens/41-opd-opd-queue.webp`](screens/41-opd-opd-queue.webp), [`screens/42-opd-opd-queuedone.webp`](screens/42-opd-opd-queuedone.webp).

---

## 9. Emergency department (ER)

**Goal:** register walk-in/ambulance arrivals, triage by ESI, track the live board, reassess, record mortality/isolation, and disposition (admit/transfer/discharge).
**Actor:** ER registration nurse, triage nurse, ER physician.

### 9.1 ED Live Board `/er/dashboard`
**KPI strip:** ESI 1 – RESUS (0, "Immediate"), ESI 2 – EMERG (2, "< 15 min"), ESI 3 – URGENT (9, "< 60 min"), ESI 4 – SEMI (24, "< 120 min"), ESI 5 – NON (0, "< 240 min"), WAITING TRIAGE (9, "Not yet ESI"), NEEDS ACTION (32, "Overdue / ESI 1"), IN DEPARTMENT (35), IN TREATMENT (35), OBSERVATION (0), BOARDING / ADMIT (0), OPEN SLOTS (40), REASSESS DUE (0), LONGEST WAIT (49h 45m).

**Quick actions:** `New Arrival`, `Triage`, `Slots`, `Trauma`, `Due reassess`, `Obs`, `Refresh`.
**Filters:** `All · Sepsis · Stroke FAST · Chest pain · Pain`; `Patient Info`, `Disposition`, `Transfer`, `Admitted`, `Open visit`.
**Live table:** `ESI · Patient · Slot / loc · Complaint · Wait · Status · MD · Flag`. Example status `In Treatment`; flags such as `ESI 2 wait`.

### 9.2 New arrival `/er/patientarrival`
See §4. Notable ER-specific choices: Arrival Type, Transport, Accompanied By, chief-complaint picklist, **Available Slot** (physical ER bay), **Suggested ESI**, registering nurse.

### 9.3 Triage `/er/triage`
Table `Visit # · Patient Name · Arrival Time · Chief Complaint · Triage · Wait Time · Slot`; example triage value `Waiting`, wait `1h 24m`.
Buttons: `Refresh`, `Print Ticket`, `Print Barcode`, `ESI 1 Resuscitation`, `ESI 2 Emergency`, `ESI 3 Urgent`, `ESI 4 Semi-urgent`, `Go`.
Forms: `?handler=Refresh`, `?handler=Ticket`, `?handler=Barcode`, `?handler=Save` (hidden `Visit`, `Level`) — all POST.

### 9.4 Beds/slots `/er/bedsoverview`
Ward selector: `---- Select Wards ----`, Female [Ward 1], ICU 1, W00004, Out-Patient, NICU 1, PICU 1, CCU01, Burn01, General_inpatient01, oncology_inpatient01, Surgical inpatient. Renders a building-wise bed layout (GET form).

### 9.5 Slot swap `/er/bedswap`
GET form: `first`, `second` (patient lists with bed), `reason` (Treatment Requirements, Infection Control, Patient Request, Slot Shortage, Other), `priority` (Routine, Urgent, Emergency), `requested` (staff), `approved` (doctor), `notes`. Table `Patient · From · To slot · Date · Status`; button `Swap slots`.

### 9.6 Other ER screens
| Page | URL | What it shows |
|---|---|---|
| Reassessment due | `/er/reassessmentdue` | `Patient · Visit # · Slot · Screen · Score · Risk · Due · Overdue · Last assessed`; `Open reassessment` |
| Observation census | `/er/observationcensus` | `Patient · ESI · Slot · Zone · Care zone · Status · Wait · Complaint · Summary · Updated` |
| Patient flow | `/er/patientflow` | Stage board: Patient Arrival → Triage Assessment → Treatment & Care → Inpatient Admission → Department Transfer → Discharge; current status badges `In Treatment` |
| Alerts | `/er/alerts` | `Alert Time · Patient · Bed · Status · Alert Type · Alert Level · Message · Acknowledged Date/By · Is Escalated`; KPI 5/5/1/11 |
| Mortality | `/er/mortality` | `Patient · Date of Death · Time of Death · Cause of Death · Notes · Recorded Date` |
| Isolation | `/er/isolation` | `Patient · Isolation Type · Level · Room · Status · Start · End · Cleared` |
| Quality metrics | `/er/qualitymetrics` | `Metric · Value · Target · Status` (7 metrics), date filter |
| Triage categories | `/er/triagecategories` | `Level · Name · Color · Max Wait (min) · Description · Active`; levels 1 Resuscitation … 4; `Add Category` |
| Triage protocols | `/er/triageprotocols` | `Protocol Name · Category · Type · Status · Created Date`; category tabs Cardiac/Trauma/Neurological/Infectious/Pediatric/All |
| Trauma assessment | `/er/traumaassessment` | `Current Trauma Cases`; `Record Trauma`, `Refresh` |
| ER patient list | `/er/patientlist` | `Admission ID · Patient · Slot ID · Severity · Admission Date/Time · Doctor · Department · Length of Stay` |

**Screenshot:** [`screens/32-er-er-dashboard.webp`](screens/32-er-er-dashboard.webp), [`screens/34-er-er-triage.webp`](screens/34-er-er-triage.webp), [`screens/40-er-er-patientflow.webp`](screens/40-er-er-patientflow.webp).

**UX notes:** the live board is a single dense table with ESI colour chips; every tile is a filter; "longest wait" is promoted to a KPI; `Disposition` is a modal (not opened).

---

## 10. Admission (IPD front office)

**Goal:** convert an outpatient/ER patient into an inpatient, reserve a bed, and manage pending admission requests and consent forms.
**Actor:** admission clerk, bed manager.
**Module:** `Admission` → `/inpatient/dashboard`.

### 10.1 Admission dashboard `/inpatient/dashboard`
Charts `Monthly Admissions`, `Monthly Discharges`, `Bed Occupancy by Department`; lists `Critical Alerts`, `Pending Tasks` (`Task Type · Description · Priority · Due Date`), `Recent Admissions`, `Recent Discharges`. Status badges observed: **Admitted**, **Discharged**; task priority **High**.

### 10.2 New admission `/inpatient/newadmission`
1. Search patient (GET `q` search, table `Patient ID · Patient Name · En Name · National ID · Mobile · Nationality · BirthDate · Age`).
2. Select the patient — the admission form is then populated server-side.
3. Complete admission details and **Save** (POST `#admitForm`, not submitted).

The empty page exposes the admission envelope as hidden fields plus their labels:
`SelectedPatientId`, `RequestId`, `ReservationId`, `PatientFilter`, `BedSid`, `In Date`, `In Time`, `Expected Stay (Days)`, `VentilatorRequired`, `IsolationRequired`, `GroupByRooms`.
This tells us the admission record needs: patient, optional reservation/request link, bed, in-date/time, expected LOS, ventilator flag, isolation flag, and a room-grouping preference.

### 10.3 Pending admissions `/inpatient/pendingadmissions`
Table `Patient # · Patient Name · Request Date · Type · Department · Priority · Reason · Notes · Status · Doctor`; buttons `Admit`, `Reject`.

### 10.4 Bed reservations `/inpatient/bedreservations`
`Active Reservations`; empty state "No data found"; buttons `Continue admission`, `Cancel reservation`.

### 10.5 Beds status `/inpatient/bedsoverview`
GET ward selector (same ward list as ER) → building-wise bed layout with per-bed status.

### 10.6 Patient forms `/inpatient/patientforms`
Select Form (Arabic consent templates):
- إقرار الموافقة على إجراء عملية جراحية (surgery consent)
- أقرار الموافقة على التخدير (anaesthesia consent)
- أقرار الموافقة على تدخلات خطرة (high-risk intervention consent)
- أقرار الموافقة على نقل دم و مشتقاته (blood transfusion consent)
- نموذج طلب الموافقة على دخول المستشفى وتلقي العلاج (admission/treatment consent)

Buttons `Load Form`, `Update Form`.

### 10.7 Current in-patient list `/inpatient/inpatientlist`
Columns `Admission ID · Admission Type · Admission Date · Admission Time · Patient ID (MRN) · Patient Name · Doctor · Department · Bed ID · Billing`.
Row actions: `Transactions`, `Documents`, `Edit Details`, `Cancel`, `Statement`, `Trans. Report`.
Example admission types: `InPatient`, `CCU Patient`, `ICU Patient`.

**Screenshots:** [`screens/16-admission-inpatient-dashboard.webp`](screens/16-admission-inpatient-dashboard.webp), [`screens/19-admission-inpatient-newadmission.webp`](screens/19-admission-inpatient-newadmission.webp), [`screens/20-admission-inpatient-pendingadmissions.webp`](screens/20-admission-inpatient-pendingadmissions.webp), [`screens/22-admission-inpatient-patientforms.webp`](screens/22-admission-inpatient-patientforms.webp).

## 11. Inpatient care / nursing station

**Goal:** run the ward: see occupied beds, give medications, chart nursing notes, do rounds, record procedures, handle alerts and mortality.
**Actor:** ward nurse, resident, attending physician.
**Entry:** `InPatient` → `/inpat/dashboard`; sidebar: Dashboard, ICU Beds Overview, Bed Swap, Med Administration, Nursing Notes, Physician Rounds, Procedures, Alerts, Monitoring, High-Alert Meds, Mortality, Isolation, Med Daily Report, Pharmacy Orders.

### 11.1 Ward dashboard `/inpat/dashboard`
Sections: `Critical Alerts`, `Medication Administration`, `ICU Patient List`.
- Medication table: `Patient · Bed · Priority · Medicine · Dosage · Route · Frequency · Due Date/Time · Start Date · Duration · End Date · Doctor Instruction · Pharmacist Instruction`.
- Patient table: `Admission ID · Patient Name · Bed ID · Severity · Admission Date · Admission Time · Doctor · Department · Length of Stay`.

### 11.2 Patient list `/inpat/patientlist`
Same patient table, 15 rows/page, `Go` filter.

### 11.3 Beds overview `/inpat/bedsoverview`
GET ward selector → building-wise bed layout.

### 11.4 Bed swap `/inpat/bedswap`
Fields: `first`, `second` (patients with current bed), `reason` (Treatment Requirements, Infection Control, Patient Request, Bed Shortage, Other), `priority` (Routine, Urgent, Emergency), `requested` (staff), `approved` (doctor), `notes`.
History table `Patient · From · To bed · Date · Status`; button `Swap beds`.

### 11.5 Medication administration `/inpat/administration`
Table `Patient · Bed · Priority · Medicine · Dosage · Route · Frequency · Due Date/Time · Start Date · Duration · End Date · Doctor Instruction · Pharmacist Instruction`. (Logging is a POST action — not exercised.)

### 11.6 Nursing notes `/inpat/notes`
GET filter `from`, `to`, `patient`, `q`. Table `Date · Patient · Notes · Nurse`.

### 11.7 Physician rounds `/inpat/rounds`
Board groups: `TODAY'S ROUNDS`, `COMPLETED`, `IN PROGRESS`, `SCHEDULED`, `QUALITY ISSUE`, `SAFETY CONCERNS`; filters and actions; `Recent Rounds History`.

### 11.8 Procedures `/inpat/procedures`
KPI 929 / 114 / 1 / 608; table `Procedure Type · Patient · Doctor · Status · Schedual Date · Notes · Start Date · Completion Date · Outcomes · Complications · FollowUp Date`.

### 11.9 Alerts, monitoring, high-alert
- `/inpat/alerts` — `Alert Time · Patient · Bed · Status · Alert Type · Alert Level · Message · Acknowledged Date/By · Is Escalated`; empty state "No Active Critical Alerts".
- `/inpat/monitoring` — `Patient Monitoring` + `Active Alerts Summary`; alert-level badges **Stable**, **Serious**, **Critical**.
- `/inpat/pmonitor` — real-time monitor wall, same badges.
- `/inpat/highalert` — high-alert medication categories: Anticoagulants, Insulin, Opioids.
- `/inpat/medicineadminrep` — date filter → daily medication administration report.

### 11.10 Mortality / isolation
- `/inpat/mortality` — `Patient · Date of Death · Time of Death · Cause of Death · Notes · Recorded Date`.
- `/inpat/isolation` — `Patient · Isolation Type · Level · Room · Status · Start · End · Cleared`.

### 11.11 Pharmacy orders `/inpat/pharmorders`
Table `Order ID · Patient Name · Date · Order Status · Send to Pharmacy · Doctor Name · Order Notes · Is Emergency · Medicine · Infectious Diagnosis · Dosage · Frequency · Duration · Route · Instructions · Dissolved In · Diluted In`; detail tables for order lines and return quantities (`Medicine · Dispensed · Already returned · Remaining · Return qty`).

**Screenshots:** [`screens/24-inpatient-inpat-dashboard.webp`](screens/24-inpatient-inpat-dashboard.webp), [`screens/33-inpatient-inpat-pharmorders.webp`](screens/33-inpatient-inpat-pharmorders.webp), [`screens/39-inpatient-inpat-notes.webp`](screens/39-inpatient-inpat-notes.webp).

---

## 12. ICU / NICU / PICU / CCU / Burn Unit

**Goal:** identical critical-care workflow for five units, with a second "clinical board" view.
**Routes:** `/icu/*`, `/nicu/*`, `/picu/*`, `/ccu/*`, `/burnunit/*` — same page names, same columns, separate data scopes and labels (`ICU Dashboard`, `NICU …`, `Burn Unit …`).

**Pages (per unit):**

| Page | URL suffix | Content |
|---|---|---|
| Dashboard | `/dashboard` | Critical Alerts, Medication Administration, `<Unit> Patient List` |
| Clinical board | `/dashboard2` | Delayed tasks overdue / Pending tasks due later this shift / Beds; filters `All beds · Critical · On watch · Invasive vent (ICU) / Inhalation-vent (Burn) · Isolation · Open beds · Open alerts` |
| Beds overview | `/bedsoverview` | building-wise bed layout + ward select |
| Bed swap | `/bedswap` | same form as §11.4, labels `Bed`/`Slot` |
| Patient list | `/patientlist` | `Admission ID · Patient · Bed ID · Severity · Admission Date/Time · Doctor · Department · Length of Stay` |
| Alerts | `/alerts` | alert table + `Today Resolved Alerts`; KPI counts |
| Monitoring | `/monitoring` | alert summary, badges Stable/Serious/Critical |
| Real-time monitors | `/pmonitor` | monitor wall |
| Mortality | `/mortality` | death record |
| Isolation | `/isolation` | isolation record |
| Pharmacy orders | `/pharmorders` | same as §11.11 |
| Med administration | `/administration` | same as §11.5 |
| Performance/cost | `/stat2` | KPI + financial + cost analysis, `From Date`/`To Date`, `Apply Filter` (heavy page; timed out at 60 s on `/inpat/stat2`, `/icu/stat2` and `/ccu/stat2`) |

**Clinical board detail:** the board is a kanban-style set of columns of tasks (overdue vs later this shift) plus a bed grid; clicking a bed opens the patient (JS). **Not clicked.**

**Screenshots:** [`screens/111-icu-icu-dashboard.webp`](screens/111-icu-icu-dashboard.webp), [`screens/112-icu-icu-dashboard2.webp`](screens/112-icu-icu-dashboard2.webp), [`screens/121-nicu-nicu-alerts.webp`](screens/121-nicu-nicu-alerts.webp).

---

## 13. Operating Theater (OT)

**Goal:** schedule and run surgical cases, manage OR rooms and the WHO checklist, and track the waiting list.
**Actor:** OR scheduler, surgeon, anaesthetist, OR nurse.
**Entry:** `/ot/dashboard`; sidebar: Dashboard, OR Board, Schedule, Waiting List, Case List, Favourites, Pharmacy Orders, Rooms, Settings, Items Requests, Returns, Reports.

### 13.1 Dashboard `/ot/dashboard`
`Active Cases by Stage`, `Room Status`, `Today by Urgency`, `Case Volume (Last 7 Days)`, `Today's Cases by Room`, `Today's Schedule`.

### 13.2 Live OR board `/ot/orboard`
Columns per room: `Operating Ortho_1`, `Operating Ortho_2`, `Operating Room 3` … `operation room 8`, plus `Holding / Unassigned`. Buttons `Open`, `Barcode`.

### 13.3 Schedule `/ot/schedule`
**Booking form (POST):**
`Department` (Pharmacy, OPD, O.R, Laboratory, Radiology, ER, Inventory, Inventory (medications & consumables), Anesthesiology and Intensive Care, Inpatient, Burn care), `Procedure (Product / Service)`, `Surgeon`, `Anesthetist`, `Diagnosis` (textarea), `Room` (8 rooms), `Urgency` (Elective, Urgent, Emergency), `ASA` (I–V), `PlannedDate`, `StartTime`, `EndTime`, `Laterality` (N/A, Left, Right, Bilateral), `Optional Appointment ID`.
Also `Select Inpatient` search, `New Case`, `Room Reservations Calendar`, `Day Schedule`; buttons `Refresh`, `Go`, `Create Case`, `Today`, `Load`.
Side table: `Admission ID · Patient · Bed · Doctor · Department · Admitted`.

### 13.4 Case list `/ot/caselist`
Filter `Active / Today / Completed / All`; table `Case # · Patient · Doctor · Procedure · Room · Date · Actual Start · Actual End · Stage`.

### 13.5 Waiting list `/ot/waitinglist`
Registration form: `National / Iqama ID`, `Patient Name`, `Mobile`, `Gender`, `Procedure`, `Urgency`, `Preferred Date`, `Diagnosis`, `Notes`.
Filter `Waiting / Scheduled / Cancelled / All`; table `# · MRN · Patient · National ID · Procedure · Urgency · Preferred · Status · Case # · Cancel Reason`; buttons `Find Patient`, `Add`, `Sync Selected`, `Cancel Selected`.

### 13.6 Rooms `/ot/rooms`
Table `Code · Name · Type · Monitor IP · Status`; room log `When · Event · Cleaning Type · Start · End · Case # · By · Notes`. Buttons `New`, `Edit`, `Record Cleaning`, `Out of Service`, `Return to Service`.

### 13.7 Settings `/ot/settings`
`WHO Checklist Templates`, `Case Stages` — configuration of the surgical safety checklist phases.

### 13.8 Reports `/ot/reports`
GET `from`/`to`; table `Date · Cases · Completed · Cancelled · Emergency`; `Run`.

**Status vocabulary:** `Elective / Urgent / Emergency`; ASA I–V; case filter `Active / Today / Completed / All`; stages (Active Cases by Stage); room status.

**Screenshots:** [`screens/79-ot-ot-dashboard.webp`](screens/79-ot-ot-dashboard.webp), [`screens/81-ot-ot-schedule.webp`](screens/81-ot-ot-schedule.webp), [`screens/80-ot-ot-orboard.webp`](screens/80-ot-ot-orboard.webp), [`screens/86-ot-ot-rooms.webp`](screens/86-ot-ot-rooms.webp).

---

## 14. Cardiac Catheterization (Cath Lab)

**Goal:** schedule and run cath-lab cases across labs, track stage and contrast use.
**Routes:** `/cath/dashboard`, `/cath/labboard`, `/cath/schedule`, `/cath/waitinglist`, `/cath/caselist`, `/cath/rooms`, `/cath/reports`, plus shared item request/return.

- **Dashboard** `Active Cases by Stage`, `Today by Urgency`, `Today's Schedule`; table `Case # · MRN · Patient · Procedure · Lab · Start · Urgency · Stage`.
- **Live Lab Board** columns `Cath Lab 1`, `Cath Lab 2`, `Hybrid Lab`, `Holding / Unassigned`.
- **Schedule** mirrors OT booking (patient, procedure, lab, urgency, planned start).
- **Waiting list** mirrors OT waiting list.
- **Case list** `Active cases` with same columns.
- **Rooms** lab list + status.
- **Reports** `Utilization and Contrast`: date range, totals, table `Patient · Procedure · Lab · Start · Stage · Contrast ml`.

**Screenshots:** [`screens/91-cath-cath-dashboard.webp`](screens/91-cath-cath-dashboard.webp), [`screens/92-cath-cath-labboard.webp`](screens/92-cath-cath-labboard.webp).

---

## 15. Laboratory

**Goal:** order tests, collect/receive samples, examine, approve results, release reports, manage catalog and TAT.
**Actor:** lab technician, pathologist, lab supervisor, cashier.

**Sidebar groups:** `Work queue` (Test Orders, Sample Collection, Receive Samples, Sample Examination, Approve Results, Barcode Printing, Storage), `Results` (Patient Report, Critical Values, Microbiology, Lab History, Lab Summary), `Items Requests`, `Payments`, `Reports` (TAT/report stats/volume), `Settings` (Test Catalog, Test Groups, Categories, Labs, Panels, Color Code).

### 15.1 Dashboard `/lab/dashboard`
Lab selector: `inpatient_lab`, `ER_lab`, `ICU_ABG`, `Outpatient`; charts `Volume by test`, `This month by status`, `STAT vs Routine`, `Flagged vs normal`, `orders vs flagged`, daily volume.

### 15.2 Test orders `/lab/testorders`
Search + `Go`, `New Order` (JS `labAct('neworder')` — opens an order composer via POST/modal, **not opened**).
**Table (18 cols):** `Request · Sample · Status · Test · Patient ID · Patient · Department · Ordered · Collected · Send To Lab · Examined · Accepted · Rejected · Reject reason · Notes · Priority · Sample notes`.
Example: `LAB-029856`, sample `26120400229`, status `فحص جديد` (new test), tests Troponin-I / CK-MB / Creatinine / Urea / Blood Gas for an ER patient.

### 15.3 Sample pipeline
| Page | URL | Table focus |
|---|---|---|
| Collection | `/lab/collection` | same order columns, 35 rows, phlebotomy worklist |
| Receive samples | `/lab/receivesample` | adds `Test Group · Color Code`, `Received` |
| Sample examination | `/lab/sampleexamin` | `Received`, result entry |
| Approve results | `/lab/approveresults` | `Received`, `Examined`, approve action |
| Barcode printing | `/lab/barcodeprint` | select sample → label preview, `Print Barcode` |
| Storage | `/lab/storage` | stored samples |

### 15.4 Results & reports
- `/lab/patientreport` — order list + `Selected order results` + `Test Results`; `Print PDF`.
- `/lab/criticalvalues` — `Patient · Sample · Test · Field · Result · Units · Critical limit · Flag · Result date`; `Print PDF`.
- `/lab/microbiology` — `Sample · Specimen · Organism · Antibiotic · Sensitivity`.
- `/lab/labhistory`, `/lab/labsummary` — patient pickers + `Print PDF`.
- `/lab/analyzers` — analyzer messages: `Device · Received · Patient · Sample number · Accession · Analytes · Kind`, plus test detail `Code · Name · Value · Units · Range · Flag · Status`.
- `/lab/reports` — TAT table: `Request · Sample · Patient · Test · Priority · Status · Order to collect (min) · Collect to exam (min) · Exam to release (min) · Total (min)`.

### 15.5 Catalog & payment
- `/lab/testcatalog` — tests `Test Category · Test Group · Test Name · Collection Guidance · Testing Guidance · Color Code`; result fields `Field Name · Field Type · Field Code · Female Min/Max · Male Min/Max · Child Min/Max · Critical Min/Max · Child Critical Min/Max · Newborn Critical Min/Max · Active`.
- `/lab/labs` — `Lab ID · Lab Name · Internal · Active · Default · Patient Categories · Technician · Supervisor · Supplier`.
- `/lab/labpayment` — `Patient ID · Patient · National ID · Tests · Status`; button `Payment`.
- `/lab/worklist?status=3&today=1` = "Results accepted today"; `status=4` = "Sample rejected"; `status=5` = "Result rejected".

**Status vocabulary:** `فحص جديد` (new), collected, sent to lab, received, examined, accepted, rejected (+ reject reason); worklist statuses 3/4/5 as above; priority STAT/Routine.

**Screenshots:** [`screens/59-lab-lab-dashboard.webp`](screens/59-lab-lab-dashboard.webp), [`screens/60-lab-lab-testorders.webp`](screens/60-lab-lab-testorders.webp), [`screens/61-lab-lab-collection.webp`](screens/61-lab-lab-collection.webp), [`screens/300-lab-approveresults.webp`](screens/300-lab-approveresults.webp), [`screens/301-lab-testcatalog.webp`](screens/301-lab-testcatalog.webp).

---

## 16. Radiology / PACS

**Goal:** order imaging, schedule on modality worklist, acquire/attach studies, report (draft→final), view images.
**Actor:** radiology clerk, radiographer, radiologist.
**Entry:** `/pacs/pacs`; sidebar: Orders & Scheduling, Image Management, Reporting, Modalities.

- **Dashboard** `/pacs/pacs` — KPI tiles `1 PENDING ORDERS`, `0 STUDIES TODAY`, `3 ACTIVE MODALITIES`, `1 PENDING REPORTS`, `1 SCHEDULED PROCEDURES`; charts by modality/day; `Quick Actions` NEW ORDER / VIEW STUDIES / REPORTS / MODALITIES / WORKLIST; worklist priority summary (Urgent 3, High 12, Medium 28, Low 45); modality status.
- **Orders** `/pacs/orders` — table `Accession # · Patient · Code · Procedure · Modality · Ordered · Scheduled · Status`; buttons `All Orders`, `Pending`, `Completed`, `New Order`, `View`, `Edit`. (`New` sets `pacsCommand=New` via POST — not opened.)
- **Worklist** `/pacs/worklist` — filters `modality` (All/CT/MR/XR/US), `status` (All/Scheduled/In Progress/Completed), date; table `Accession # · Patient · Procedure · Modality · Station · Scheduled Date · Time · Urgency · Status`; actions `Start`, `Complete`, `View Study`.
- **Studies** `/pacs/studies` — `Accession # · Patient · Study Description · Modality · Study Date · Referring Physician · Performing Physician · Status · Images`; `View Images`, `Report`.
- **Reports** `/pacs/reports` — `Accession # · Patient · Radiologist · Report Date · Status`; status filter `All Reports / Draft / Preliminary / Final`; `Create New Report`, `View`, `Edit`, `Images`.
- **Modalities** `/pacs/modalities` — `Type · AE Title · Station Name · Manufacturer · Model · IP Address · Port · Department · Status · Last Connection`; KPI Online 3 / Offline 1; `Refresh Status`, `Test`, `Worklist`.
- **DICOM viewer** `/pacs/dicomviewer` — image canvas with `Prev/Next`, `OK`.

**Screenshots:** [`screens/73-radiology-pacs-pacs.webp`](screens/73-radiology-pacs-pacs.webp), [`screens/74-radiology-pacs-orders.webp`](screens/74-radiology-pacs-orders.webp), [`screens/78-radiology-pacs-worklist.webp`](screens/78-radiology-pacs-worklist.webp), [`screens/76-radiology-pacs-reports.webp`](screens/76-radiology-pacs-reports.webp).

---

## 17. Pharmacy

**Goal:** receive medication orders, dispense (inpatient/outpatient/POS), manage stock requests, compounding and interactions.
**Actor:** pharmacist, pharmacy technician, cashier.
**Entry:** `/pharm/dashboard`; sidebar: Orders Queue, Out-Patient, POS, Items Requests, Compounds, Drug Interactions, Settings, Reports.
**Pharmacy selector (12):** Default Pharmacy, kidney, Outpatient, `صيدلية اسنان خارجي`, `صيدلية الاستقبال`, `صيدلية الاقتصادي الدور الرابع`, `صيدلية الاورام`, `صيدلية التأمين الدور الخامس`, `صيدلية النفقة الدور الرابع`, `صيدلية رعايات الدور السادس24`, `صيدلية طوارىء 24 الدور الرابع`, `صيدلية عمليات`.

### 17.1 Dashboard
Queues: `Medication Orders Queue`, `Dispensing Queue`, `Out-patient Medication Orders`, `Out-patient Dispense`, `Pending Payment`.
Queue table: `Date · Order Status · Patient ID · Patient · Bed ID · Prescribed By · Instructions`.

### 17.2 Inpatient orders `/pharm/inorders`
Filter `Patients List` (patient + bed) and free text; table `Date · Order Status · Patient ID · Patient · Bed ID · Medicine · Dosage · Frequency · Duration · Route · Instructions · Dissolved In · Diluted In · Prescribed By · Notes`; actions `Send To Dispense Q.`, `Cancel Order`.

### 17.3 Dispense `/pharm/dispense` and `/pharm/opddispense`
`Order Dispense (Default Pharmacy)` / `Out-patient Dispense`; order detail `Type · Medicine · Unit · Quantity`; buttons `Dispense`, `Cancel`, `Refresh`, `Print Labels`.

### 17.4 Outpatient orders `/pharm/opdorders`
`Out-patient Medication Orders`; detail `Medicine · Dosage · Frequency · Duration · Qty · Route · Instructions`; `Mark Pending`, `Send To Dispense Q.`.

### 17.5 POS `/pharm/pos` (and `/recept/receppos`, `/doct/pos`)
Patient search, `Billing Program`, then item composer: `Treatment Type` (Medications, Tests, x-Rays), `Service Name`, `Price`, `Unit`, `Quantity`, `Discount Amount`, `% Discount`, `Notes`, `Drug Dose`, `Frequency`, `Duration`; patient grid + basket `Treatment Type · Product Name · Quantity · Price · % Discount · Discount Amount · Net Total · Notes`; `Save Order`, `Find`, `Add`.

### 17.6 Stock requests
`/pharm/requestitems` and `/pharm/returnitems` (identical on every clinical module):
`Request Warehouse`, `Request From Warehouse` (Clinics, ICU Ward, NICU Ward, General Ward, PICU Ward, CCU Ward, SurgicalICU Ward, BurnUnit Ward, `مخدرات مجاني`, `مخدرات بأجر`, `مخزن الاورام`, `مخزن نفقه خارجي`), `Items Category` (Services / Medications), `Only With Qty`, product, unit, quantity.
Sent-request table: `Warehouse · From Warehouse · Date · Requester · Approved By · Status`.
`/pharm/itemsrequestapproval` — request lines + `Approve` / `Reject`.
`/pharm/donerequests` — approved requests, `Print Delivery Report`.

### 17.7 Compounding
- `/pharm/compounds` — `Compound ID · Ingredient ID · Quantity · Unit · Instructions · Created/Modified`.
- `/pharm/mix` — mix orders `Order Number · Order Date · Required Date · Status · Priority · Requested By · Prepared By · Approved By · Approved Date · Completion Date · Total Quantity`; lines `Mix Order ID · Compound ID · Quantity · Unit · Status · Prepared By · Start/End · QC By · QC Date · QC Notes · Batch · Expiry · Storage`; `Verify`, `Release`.

### 17.8 Interactions & settings
- `/pharm/druginteractions` — `Drug 1 · Drug 2 · Interaction Type · Severity · Description · Mechanism · Clinical Effects · Management · Onset`.
- `/pharm/pharmacies` — `Code · Name · Warehouse · Default · Active`; `Assigned Users`.
- `/pharm/whdispensed` — warehouse/date → dispensed report.

**Status vocabulary:** `Pending Payment`, `Send to Pharmacy`, order status values, `Dispensed`, request `Status`, mix `Status`, `Default`.

**Screenshots:** [`screens/47-pharmacy-pharm-dashboard.webp`](screens/47-pharmacy-pharm-dashboard.webp), [`screens/49-pharmacy-pharm-inorders.webp`](screens/49-pharmacy-pharm-inorders.webp), [`screens/50-pharmacy-pharm-dispense.webp`](screens/50-pharmacy-pharm-dispense.webp), [`screens/54-pharmacy-pharm-pos.webp`](screens/54-pharmacy-pharm-pos.webp).

---

## 18. Blood Bank

**Goal:** request blood, validate group, assign/issue bags, record donations and returns, keep stock.
**Actor:** blood-bank technician, transfusion officer.

- **Dashboard** `/bloodbank/dashboard` — requests/donations by blood group, monthly volumes, recent requests/donations, `Low Stock Alerts`, stock by group. Badges `Requested`, `Low Stock`.
- **Requests** `/bloodbank/brequests` — table `Request Date · Required Date · # of Bags · Patient ID · Patient Name · Department · Billing Program · R. Type · B. Group · Request Type · Group Validated · Requester · Contact · Doctor · Priority · Hospital ID`; actions `Validate Blood Group`, `Assign Bags`, `External Request`, `New Request`, `Edit`.
- **External requests** `/bloodbank/brequestsexternal` — adds `Sent By · Sent Contact · Sent Date`, `Mark as Received`.
- **Done** `/bloodbank/brequestsdone` — adds `Distribution Date`.
- **Returned/rejected** `/bloodbank/brequestsreturned` — `Request ID · Patient · Department · Billing Program · Source · Bag ID · Barcode · Return Reason · Status · Registered/By · Processed/By · Action Notes`; `Register Return`, `Acknowledge`, `Return to Stock`, `Discard Bag`; filter `Pending only / All records`.
- **Stock** `/bloodbank/stock` — filters `Blood Group` (A-, A+, AB+, AB-, B-, B+, O-, O+), `Blood Type` (Full Blood / دم كامل, Component1 red cells, Component2 filtered, Component3 irradiated, Component4 FFP, Component5 platelets); table `Donation Date · Expire Date · Bag ID · Barcode · Blood Group · Blood Type · Storage ID · Shelf No. · Cell No. · Life Time · Notes`; `Discard Bag`.
- **Donors** `/bloodbank/donars` — `Donar ID · Name · Donation For (Patient) · National ID · City · Address · Contact · Email · Gender · DOB · Blood Group`.
- **Donations** `/bloodbank/donations` — `Donation Date · Donar ID · Blood Group · Shelf/Cell No. · Status · Is Valid · Test Date · Results · Camp ID · Haemoglobin · BP · Pulse · Blood Sugar · Notes · EmployeeID`.
- **Disease recognizer** `/bloodbank/diseaserec` — `Donation ID · Disease Detected · Test Date`.
- **Replacement** `/bloodbank/replacement` — replacement-donor screen (no table on capture).

**Status vocabulary:** blood groups A±/B±/AB±/O±; components 1–5; `Intenal` (sic) request type; `Group Validated` Yes/No; `Requested`; `Low Stock`; return status; `Is Valid`.

**Screenshots:** [`screens/97-bloodbank-bloodbank-dashboard.webp`](screens/97-bloodbank-bloodbank-dashboard.webp), [`screens/99-bloodbank-bloodbank-brequests.webp`](screens/99-bloodbank-bloodbank-brequests.webp).

---

## 19. Hemodialysis

**Goal:** schedule and run dialysis sessions, manage machines and safety limits, report outcomes.
**Actor:** dialysis nurse, nephrologist, technician.

- **Dashboard** `/hemodialysis/dashboard` — Today's Visits, Active Dialysis Sessions, Machine Status; `Start dialysis`.
- **Today's schedule** `/hemodialysis/todayschedule` — `Patient ID · Patient · Time · Dialysis · Visit · Clinic`; `Print Schedule`, `Start dialysis`.
- **Today's visit** `/hemodialysis/todaysvisit` — same grid.
- **Active sessions** `/hemodialysis/activesessions` — running sessions.
- **Register** `/hemodialysis/register` — patient demographics + emergency contact (see §4); `Register Patient`.
- **Patient list** `/hemodialysis/patientlist` — `Patient ID · Patient Name · Access Type · Last Session · Total Sessions · Next Scheduled · Status · Days · Shift`; `View Patient`, `Open dialysis`.
- **Session history** `/hemodialysis/sessionhistory` — filters patient/machine (HD-001…HD-005)/status (All, Completed, Active, Cancelled, Scheduled)/date; table `Session Date · Scheduled Time · Start · End · Patient · Machine · Duration (min) · Status · Access Type · Staff`; `Export Report`, `Details`, `Print`.
- **Machines** `/hemodialysis/machines` — `Machine ID · Model · Manufacturer · Serial · Location · Status · Last/Next Maintenance`; log `When · Event · Technician · Status · Notes · Next`; `Record Maintenance`, `Out of Service`, `Return to Service`.
- **Equipment settings** `/hemodialysis/equipmentsettings` — protocol defaults:
  `Duration (minutes)`, `Blood flow (mL/min)`, `Dialysate flow (mL/min)`, `Max weight loss (kg)`, `Heparin bolus (IU)`, `Heparin maintenance (IU/h)`, `Max/Min blood pressure`, `Temperature threshold (°C)`, `Max/Min heart rate`, `Air detector` (Low/Medium/High), `Blood leak` (Low/Medium/High), `Pressure delay (seconds)`, `Auto silence (minutes)`, `Enable remote alarms`.
  Maintenance intervals: Routine, Filter change, Calibration, Disinfection, Electrical safety, Preventive.
  QC: `QC frequency (sessions)`, `Sampling` (Daily/Weekly), `Automatic QC`, `Log machine parameters`, `Trend analysis`.
- **Patient reports** `/hemodialysis/patientreports` — status filter (All, Active, Completed, Completed with Complications, Terminated Early); table `Patient ID · Patient · Visit Date · Start · End · Machine · Duration (min) · Status · Access`.

**Screenshots:** [`screens/105-hemodialysis-hemodialysis-dashboard.webp`](screens/105-hemodialysis-hemodialysis-dashboard.webp), [`screens/107-hemodialysis-hemodialysis-todayschedule.webp`].

## 20. Billing, cashiering & payments

**Goal:** turn clinical activity into invoice lines, collect money, close invoices, report the cashier.
**Actor:** cashier, receptionist, OPD cashier, lab cashier.

**Where billing lives (no standalone "Billing" module card exists):**
- Reception dashboard → **Ready For Payment** (`Payment`), **Waiting for Close Invoice** (`Close Inv.`), **POS Payment** (`Payment`).
- Reception POS `/recept/receppos`; Doctor POS `/doct/pos`; Pharmacy POS `/pharm/pos`.
- OPD `/opd/queue` → **Wait For Payment** tab, `Payment`; `/opd/cashierreport`.
- Lab `/lab/labpayment` (`Payment`), `/lab/cashierreport`.
- Admission `/inpatient/advpayment` (Patient Adv. Payment) and inpatient row actions `Statement` / `Trans. Report` (the statement page itself was not opened).
- Reception reports `/recept/invoicelist` (Invoice List Report), `/recept/cashierreport`, `/recept/patientdone`, `/recept/allcustpointsrep`.

**POS invoice composer (reception variant) `/recept/receppos`**
| Label | name | Type | Options / notes |
|---|---|---|---|
| Select Patient | `searchtext` | text | patient lookup + `Find` |
| Billing Program | `billing` | select | `نقدي`, `نقدي - أجنبي`, `تأمين صحي`, `نفقة الدولة`, `WHO` |
| Doctor Name | `provider` | select | 12 doctors |
| Treatment Type | `treatment` | select | Medications, Tests, x-Rays |
| Service Name | `product` | select | catalog, e.g. `Freeflix bag (1904ml)`, `Fluorouracil 250 Ampoule`, `Adrenaline 1mg/ml` |
| Price | `price` | number | |
| Unit | `unit` | select | 1 Item, 1 Bag, 1 ML, 1 MG, 1 IU, 1 Bottle, 1 Box, 1 can, 1 Capsule, 1 Cartridge, 1 Tablet, 1 Inhaler |
| Quantity | `qty` | number | |
| Discount Amount | `discAmt` | number | |
| % Discount | `discPer` | number | |
| Notes | `notes` | textarea | |
| Drug Dose | `dose` | number | shown for medication lines |
| Frequency | `freq` | number | |
| Duration | `duration` | text | |

Patient grid: `Patient ID · Name · Balance · Category · Nationality · Country · City · Address · Notes · Mobile · IsActive`.
Basket: `Treatment Type · Product Name · Quantity · Price · % Discount · Discount Amount · Net Total · Notes`.
Buttons `Find`, `Add`; invoice-level action is `Process` on the doctor POS.

**Invoice list report `/recept/invoicelist`:** `From Date`, `To Date`, `Providers` (All + doctors), `Patients`, free text; `Show`.
**Cashier report `/recept/cashierreport`:** `From Date`, `To Date`; `Show`.
**Service price list `/recept/serviceprice`:** `Department` (all specialties, Pharmacy, OPD, O.R, Laboratory, Radiology, ER, inventory, Anesthesiology and Intensive Care, inpatient) + search → `Service Name · Price`.
**Closed appointments `/recept/patientdone`:** search, provider, date; closed visit table + OR details sub-table (`Helper Doctor · Anesth Doctor · Anesth Type · Technician`).
**Patient points report `/recept/allcustpointsrep`.**

**Status vocabulary:** `AWAITING PAYMENT`, `WAIT FOR PAYMENT`, `Ready For Payment`, `Waiting for Close Invoice`, `Pending Payment`, `Closed`, `Paid` (implied), `DONE TODAY`.

**Gaps:** payment/refund/advance-payment *dialogs* were deliberately not opened because every entry point is a mutating action. The invoice detail layout is therefore inferred from the basket and reports, not observed. No insurance-claim/remittance module was found (see §32).

**Screenshots:** [`screens/218-reception2-recept-receppos.webp`](screens/218-reception2-recept-receppos.webp), [`screens/222-reception2-recept-invoicelist.webp`](screens/222-reception2-recept-invoicelist.webp), [`screens/219-reception2-recept-cashierreport.webp`](screens/219-reception2-recept-cashierreport.webp), [`screens/220-reception2-recept-serviceprice.webp`](screens/220-reception2-recept-serviceprice.webp).

---

## 21. Medical Records / HIM

**Goal:** find a patient, open the chart/record, release information, audit access, run HIM reports.
**Actor:** medical-records officer, HIM manager.

| Page | URL | Content |
|---|---|---|
| Dashboard | `/medicalrecords/dashboard` | `HEALTH INFORMATION MANAGEMENT`; national-ID lookup; table `Patient ID · Patient · Visit Date · Type · Department · Provider · Category`; `Open Chart` |
| Find patient | `/medicalrecords/findpatient` | `search`; grid `Patient ID (MRN) · Patient Name · En Name · National ID · Mobile · Phone · Nationality`; `Open Patient Chart`, `Open Medical Record` |
| Chart workspace | `/medicalrecords/chartworkspace` | tabbed chart shell (tabs rendered client-side; no data on capture) |
| Visit search | `/medicalrecords/visitsearch` | visit lookup shell |
| Inpatient census | `/medicalrecords/admissions` | badge `150 active`; `Admission ID · Patient · Admission · Attending · Department · Bed · Billing` |
| Release of information | `/medicalrecords/roi` | form `Requestor Name*`, `Relation to Patient`, `Purpose*`, `Notes`, `Request ID`; table `ID · Patient · Requestor · Relation · Purpose · Status · Requested · Completed`; `Mark Completed`, `Print ROI Form` |
| Audit trail | `/medicalrecords/auditlog` | filters `From`, `To`, `Action`; table `ID · Date/Time · Action · Entity · Ref ID · Patient SID · User · Details` |
| Reports center | `/medicalrecords/reports` | cards: Clinical Records, Master Patient Index, Release of Information |

**Audit action enum (exact):** `All actions`, `ROI Create`, `ROI Complete`, `ROI Print`, `Patient Open`, `Chart Open`, `Medical Record Open`, `Report View`, `Visit Search`.

**UI state vocabulary:** `Draft`/`Final` not present here; ROI `Status` and `Completed` date.

**Screenshots:** [`screens/143-medicalrecords-medicalrecords-dashboard.webp`], [`screens/147-medicalrecords-medicalrecords-findpatient.webp`](screens/147-medicalrecords-medicalrecords-findpatient.webp), [`screens/144-medicalrecords-medicalrecords-roi.webp`].

---

## 22. Staff Management

**Goal:** maintain staff, providers, roles, departments, shifts, schedules and attendance.
**Actor:** HR/admin. **Entry:** `/mgmstaff/dashboard`.

| Page | URL | Key content |
|---|---|---|
| Dashboard | `/mgmstaff/dashboard` | `Hospital Staff Management Dashboard`, attendance by job category |
| Staff | `/mgmstaff/staff` | grid `Staff ID · Staff ID · Full Name · Job Title · Department · Specialty · Is Active`; `Print Form`, `Export to Excel`, `Add Staff`, `Edit Staff`, `Set Inactive` |
| Providers | `/mgmstaff/providers` | `Provider ID · Provider Name · Employee · Provider Type · Specialty · Department · Job Type · Mobile · Email · Is Active`; `Add Provider`, `Edit Provider`, `Set Inactive` |
| Roles | `/mgmstaff/roles` | KPI 20/3/0/0; `SID · Role · Status · Responsibilities` |
| Departments | `/mgmstaff/departments` | KPI 91/91/0/0; `Department ID · Name · Manager · Country · Parent Department · Type · Time Zone` |
| Shifts | `/mgmstaff/shifts` | KPI 3; `Shift · Start · End` |
| Weekly scheduling | `/mgmstaff/weeklyview` | `Starting:` date + department → 4 weekly grids `Time × Mon…Sun` + `Day · Shift · Status · # of Patients`; `Load Schedule` |
| Daily schedule | `/mgmstaff/dailystaffschedule` | `Starting:`, `Ending:`, `Staff Role`; `SID · Staff Name · Role · Day · Shift · Start · End`; `Load Schedule` |
| Attendance | `/mgmstaff/attendance` | `Date`, `Department`, `Status` (All, Present, Absent, Late, On Leave), `Staff Role`; `SID · Staff ID · Name · Time In ×4 · Notes · Hours`; `New Attendance Record`, `Filter` |

**Role enum:** Nurse, Doctor, Head, Supervisor, Consultants, Specialist, Residents, Respiratory Therapist, Pharmacist, Technician.
**Status:** Present, Absent, Late, On Leave; `Is Active` True/False.

**Screenshots:** [`screens/151-staff-mgmstaff-dashboard.webp`], [`screens/155-staff-mgmstaff-staff.webp`](screens/155-staff-mgmstaff-staff.webp), [`screens/157-staff-mgmstaff-roles.webp`](screens/157-staff-mgmstaff-roles.webp).

---

## 23. Quality Control

**Goal:** incident reporting, root-cause analysis, corrective actions, audits, inspections, equipment checks, policy register, quality metrics.
**Actor:** quality officer, department head. **Entry:** `/quality/dashboard`.

| Page | URL | Table |
|---|---|---|
| Dashboard | `/quality/dashboard` | `Metric Name · Metric Type · Department · Unit · Target Value · Current Value · Previous Value · Trend · Status · Measure Date · Comments`; charts incidents by type, audits by status, inspections timeline |
| Incidents | `/quality/incidents` | `Incident ID · Title · Date · Time · Department · Location · Severity Level · Incident Type · Incident Type Items · Patient · Status` |
| Incident log | `/quality/incidentlog` | `Incident Date · Time · Class · Department · Location · Title · Severity · Status · Reported By` |
| RCA | `/quality/rootcause` | `RCA ID · Incident ID · Incident Type · Department · RCA Date · Analyst · Status · Methodology · Problem Statement · Root Causes · Contributing Factors · Recommendations` |
| Corrective actions | `/quality/correctiveactions` | `CA ID · Incident ID · RCA ID · Department · CA Date · Responsible Person · Status · Action Type · Priority · Description · Due Date · Completion Date · Verification` |
| Audits | `/quality/audits` | `Audit ID · Audit Type · Title · Department · Audit Date · Auditor · Compliance Level · Status · Due Date · Findings · Recommendations` |
| Findings | `/quality/findings` | audit findings view |
| Inspections | `/quality/inspections` | `Inspection ID · Type · Title · Location · Equipment · Date · Inspector · Compliance Level · Status · Due Date · Findings · Issues Found · Actions Required` |
| Equipment checks | `/quality/equipment` | `Check ID · Equipment Name · Type · Serial · Department · Location · Check Type · Check Date · Checked By · Results · Maintenance Required · Status · Due Date` |
| Policies | `/quality/policies` | `Policy ID · Name · Type · Department · Version · Effective Date · Expiry Date · Status · Author · Approver · Description` |
| Reports | `/quality/reports` | `Report ID · Report Name · Report Type · Department · Report Date · Start/End · Generated By · Status · File Path` |

**Enums:** Severity Level, Incident Type, Incident Class, Compliance Level, Status (Open/Closed/Overdue implied), Priority, Action Type, Verification.

**Screenshots:** [`screens/165-quality-quality-dashboard.webp`](screens/165-quality-quality-dashboard.webp), [`screens/168-quality-quality-incidents.webp`](screens/168-quality-quality-incidents.webp).

---

## 24. Cleaning / Housekeeping

**Goal:** bed turnover and facility cleaning with SLA tracking, supplies and staffing.
**Actor:** housekeeping supervisor, cleaner. **Entry:** `/cleaning/dashboard`.

- **Dashboard** — Urgent Tasks, Active Cleaning Tasks, Beds Awaiting Cleaning, Equipment Alerts.
- **Tasks** `/cleaning/cleaningtasks` — filters `Area Type` (Bathroom, Clinical Beds, Common Area(s), ICU Room, Laboratory, Office, Operating Room, Patient Room(s), Waiting Area), `Task Type` (Daily, Terminal, Deep, Bathroom, Floor Maintenance, Emergency, Isolation Terminal Clean), `Category` (Emergency, Maintenance, Routine, Specialized); table `Area · Bed · Task Type · Assigned Staff · Priority · Status · SLA Deadline · Start Time · Duration (min) · Area Type · Category`.
- **Rooms** `/cleaning/rooms` — `Room / Area · Type · Location · Room SID · Status · Frequency` + active tasks.
- **Common areas / Emergency / Specialized** — same task grid, pre-filtered.
- **Task history** `/cleaning/taskshistory` — filter staff, from/to; completed table adds `Completed By · Start · End · Duration · Quality Score · Status`.
- **Supplies** `/cleaning/supplies` — `Supply Name · Type · Category · Current Stock · Min Stock · Reorder Point · Unit Cost · Supplier · Storage Location · Status`.
- **Stock levels** `/cleaning/stocklevels` — supplies + equipment status.
- **Equipment** `/cleaning/equipment` — `Equipment Name · Type · Model · Serial · Manufacturer · Status · Location · Assigned Staff`.
- **Staff** `/cleaning/staff` — `Employee Name · Employee ID · Position · Status · Contact`.
- **Reorders** `/cleaning/createorder` — requisitions `Requisition # · Date · Department · Warehouse · Priority · Status · Items · Expected · Created By`.

**Status vocabulary:** task status (Pending/In Progress/Completed implied), `Quality Score`, bed `Awaiting Cleaning`, `Operational` Yes/No, `Priority`.

**Screenshots:** [`screens/184-cleaning-cleaning-dashboard.webp`](screens/184-cleaning-cleaning-dashboard.webp), [`screens/185-cleaning-cleaning-cleaningtasks.webp`](screens/185-cleaning-cleaning-cleaningtasks.webp).

---

## 25. Equipment Management

**Goal:** asset register and status of medical devices, with maintenance/release actions.
**Actor:** biomedical engineer, ward manager.

- **Equipment DB** `/equipment/equipmentdb` — KPI 23 / 120 / 0 / 0; filters `Equipment Type` (All Types, Ventilators, Patient Monitors, Infusion Pumps, Defibrillators, ECMO Machines, Dialysis Machines), `Status` (Available, In Use, Maintenance, Out of Order), `Location`, `Show only equipment with alerts`; grid (per-device cards, 120 items) with `Details`, `Release`, `Maintenance`.
- **Equipment list** `/equipment/equipment` — table `Equipment Name · Type · Serial Number · Status · Location · Manufacturer · Model Number · Notes · Device IP · Bed ID`.
- Badge `In Use` repeated per device.

**Screenshots:** [`screens/159-equipment-equipment-equipmentdb.webp`](screens/159-equipment-equipment-equipmentdb.webp), [`screens/160-equipment-equipment-equipment.webp`](screens/160-equipment-equipment-equipment.webp).

---

## 26. Clinical Insights (analytics)

**Goal:** disease progression, patient journeys, cost per code/category.
**Actor:** clinical leadership, finance. **Entry:** `/insights/dashboard`.

| Page | URL | Content |
|---|---|---|
| Dashboard | `/insights/dashboard` | Top ICD-10 categories, `Open an insight`, date range |
| Patient journey | `/insights/journey` | date range + patient search (`q`) → timeline |
| Category | `/insights/category` | date range → category table |
| Code | `/insights/code` | date range → ICD code table |
| Progression graph | `/insights/graph` | `From · To · Moves · Patients · Cost between codes` |
| Cost | `/insights/cost` | date range → cost table |

All filters are **GET** (`?from=…&to=…`), safe to bookmark.

**Screenshots:** [`screens/172-insights-insights-dashboard.webp`](screens/172-insights-insights-dashboard.webp), [`screens/173-insights-insights-journey.webp`](screens/173-insights-insights-journey.webp).

---

## 27. Cash & Banking (ERP)

**Goal:** bank master data, reconciliation, cash-flow and financial statements.
**Actor:** finance. **Entry:** `/banking/banks`.

| Page | URL | Content |
|---|---|---|
| Banks | `/banking/banks` | bank list |
| Bank groups | `/banking/bankgroup` | `groupName`, `accountId`; `Bank Group Name · Bank Group Account` |
| Daily reconciliation | `/banking/ardailyreconciliation` | AR daily recon |
| Bank statement | `/banking/bankstatementrep` | `bank`, `startDate`, `endDate`, `Group By Date`; `Show Report` |
| Cash flow | `/banking/cashflow` | `year`; `Show Report` |
| Cash-flow forecast | `/banking/cashflowforcast` | `year` |
| Cash-flow statement | `/banking/cashflowstatement` | `year` |
| Income statement | `/banking/incomestatment` | `year` |
| Ratio analysis | `/banking/ratio` | `year`; `Financial Ratio · Value · Description` |

**Screenshots:** [`screens/190-banking-banking-banks.webp`](screens/190-banking-banking-banks.webp), [`screens/191-banking-banking-bankgroup.webp`](screens/191-banking-banking-bankgroup.webp).

---

## 28. My Workspace

**Goal:** personal calendar, tasks, messages, consultations, attendance, profile.
**Actor:** every clinician/staff member. **Entry:** `/mywork/home`.

- **Home** — greeting + date, KPI `Unread`, `Open tasks`, `Clinic today`, `Open consults`, `My account`, `Manager`; wall post composer (`post` + `Send`); `Needs attention` list `Source · Item · When`.
- **Calendar** `/mywork/calendar` — FullCalendar week/month/day/list, `My schedule`.
- **Tasks** `/mywork/tasks` — `Source · Task · When · Detail`.
- **Inbox** `/mywork/inbox` — `Title · When · Message · Read`.
- **Consults** `/mywork/consults` — `Patient MRN · Patient · Admitted Unit · Bed · Type · Status · Request · Requested` (pending + done last 30 days).
- **Attendance** `/mywork/attendance` (+ `?year=&month=`) — `Date · Time In · Lunch Out · Lunch In · Time Out`.
- **Profile** `/mywork/profile`.

**Screenshots:** [`screens/138-mywork-mywork-home.webp`](screens/138-mywork-mywork-home.webp), [`screens/139-mywork-mywork-calendar.webp`](screens/139-mywork-mywork-calendar.webp).

---

## 29. Protocols & Training

**Protocols** `/protocols/default` — protocol library cards; detail `/protocols/view?id=<slug>` (e.g. `hypertensive-crisis`, `endocarditis`, `cml`, `hodgkin`, `mpn`, `meningitis`, `pneumonia`, `sbp`, `iai`, `guideline-5739`, `embaba-guide`). Content is a long-form clinical document, print-friendly.
**Training** `/training` — `🎓 Holool-HIS Training Videos`, playlist, `Play Video`, `⏮ Previous`, `Next ⏭`, `🔁 Loop All`. Lesson 1 = "Registration and admission" — i.e. the vendor documents this same journey.

**Screenshots:** [`screens/200-training-training.webp`](screens/200-training-training.webp).

---

## 30. Profile, language, logout

- **Profile** `/shared/profile` — user identity, `Upload Photo`, `Change Password`; also `/mywork/profile`.
- **Language** — user menu posts to `/admin/modules?handler=Language` with the button `تغيير اللغة - عربي`; a public link `/chrome/language` exists. The UI is **bilingual**: English chrome, Arabic hospital/doctor/pharmacy/catalog names, and Arabic clinical values inside selects.
- **Logout** `/logout` (GET link, not followed).

---

## 31. Cross-cutting UX patterns

1. **Server-rendered, POST-command architecture.** Almost every action is a form POST with `command=<Verb>` and an antiforgery token. Deep-linking is possible only for GET pages; dialogs are not addressable.
2. **Two-level sidebar.** Module → role group (Nurse/Doctors, Work queue/Results/Settings, etc.) → page. Groups are collapsed until hover; the landing page is always a dashboard.
3. **Dashboard-first.** Every module opens on KPI tiles + 3–6 live tables; the operational tables are the real workspace.
4. **DataTables everywhere** with First/Prev/1..n/Next/Last and no page-size selector; filters are separate forms above the grid.
5. **Select2** on every long select (patients, doctors, products, wards, beds) — type-ahead is essential because some lists have hundreds of options.
6. **Bilingual / RTL toggle**, but no per-field translation; Arabic appears inside option labels (`English - عربي`).
7. **Colour-coded clinical states** (ESI 1–5, alert levels Stable/Serious/Critical, bed states), rendered as badges/chips.
8. **Queue display boards** (`/recept/queuedisplay`, `/opd/queuedisplay`) are separate full-screen pages with no module chrome (they were opened while authenticated, so unauthenticated access was not tested); polling implied.
9. **Print surfaces:** tickets, barcodes, labels, ROI form, patient forms, lab/radiology PDFs, schedules, delivery reports. `Print` buttons were not pressed.
10. **No client-side validation**: asterisks in labels, but `required` is absent; the only observed validation message is server-side ("Please enter the security code…").
11. **Time clock** ("Punch", TIME IN/LUNCH OUT/LUNCH IN/TIME OUT) is global chrome on the module dashboard.
12. **Modal CRUD** helpers: `his-modal-crud.js`, `his-history-crud.js`, SweetAlert2 confirmations (`Delete`/`Cancel` actions typically JS-confirmed).
13. **Barcode-first** workflows in lab (specimen barcodes), blood bank (bag barcode), and OR (`Barcode` button).

---

## 32. Gaps, blockers and unvisited pages

| Area | What is missing | Why |
|---|---|---|
| **Doctor encounter / EMR** | history, vitals, diagnosis, CPOE order entry, prescription writing | opened only by selecting a patient row via JS POST; no GET route. The doctor dashboards expose queue stages only. |
| **Patient create/edit form (Reception)** | full demographics editor | `New`/`Edit` on `/recept/patients` submit `command=New/Edit` via POST; the form never renders on GET. Fields were recovered from the OPD/ER/dialysis registration screens instead (same vocabulary). |
| **Admission form body** | bed/date/ventilator fields as editable inputs | `/inpatient/newadmission` only renders the form after patient selection; the empty page leaks the field labels as hidden-input labels. |
| **Payment / refund / advance-payment dialogs** | invoice detail, tender types, refund reasons | all entry points are mutating (`Payment`, `Close Inv.`, `Consultation Refund`, `Invoices Refund`, `Adv. Payment`) — deliberately not clicked. |
| **Discharge & transfer** | `/inpatient/dischargelist`, `/inpatient/transfer` | nav text implies mutation; not opened. Discharge is only visible as a dashboard badge/`Recent Discharges`. |
| **Cancelled appointments** | `/recept/canceledapp` | nav text implies mutation; not opened. |
| **User administration / tenant settings** | users, roles, permissions, catalogs | not present in the menu for `Training User (Operations Team)`. `/admin/modules` is the only `/admin` page exposed. |
| **Insurance / claims / remittance** | claim creation, payer contracts, adjudication | no module card or sidebar entry. Insurance exists only as a **Billing Program** value (`تأمين صحي`) and pharmacy `صيدلية التأمين`. |
| **CRM & HelpDesk** | category heading exists on the dashboard with **0 cards** for this role | permission-filtered. |
| **Lab order composer / result entry form** | `New Order` is `labAct('neworder')` (JS/POST); result fields are edited in a modal | not reachable by GET. **`/lab/enterresults` redirects to `/shared/noaccess` — "Access denied / You are not allowed to open this page."** for this role. Catalog fields (`Field Name`, ranges) were read from `/lab/testcatalog`. |
| **Radiology new order / report editor** | `pacsCommand=New/Edit` POST commands | not reachable by GET. |
| **`/stat2` on some units** | performance & cost dashboard | timed out at 60 s on `/inpat/stat2`, `/icu/stat2`, `/ccu/stat2`; `/nicu/stat2`, `/picu/stat2`, `/burnunit/stat2` loaded. |
| **Outpatient `/recept/openinv`, `/recept/refund2`, `/recept/advpayment`, `/recept/advpaymentlist`** | refund/advance screens | mutation-implying nav; skipped. |
| **Inpatient `/inpatient/transfer`, `/dischargelist`, `/advpayment`** | transfer/discharge/advance | skipped for the same reason. |
| **`/recept/queuedisplay` live data** | board content | queue was empty at capture (`No patients in the queue yet`). |
| **Mobile/responsive layouts** | — | captured at 1440×900 only. |
| **Audit of GET-mutating links** | — | not exhaustively tested by design; mutation-keyword links were treated as unsafe. |

**Permission blocker observed:** `/lab/enterresults` → `/shared/noaccess` (`Access denied`). This confirms the role matrix is enforced per page, not only per menu.

**Login blocker encountered:** the SmartCAPTCHA is refreshed when the challenge container is re-rendered; a captcha read in one browser session and submitted in a new session fails with "Please enter the security code shown in the image." Solved by keeping one browser process alive (CDP) between reading and submitting. This is a real UX/automation constraint worth replicating (or removing) in the rewrite.

---

## 33. Rewrite implications

Concrete capabilities the QF/HMS rewrite must support to match these journeys. These are derived from observed screens/39-opd-opd-arrival.webp, not generic wishes.

### 33.1 Tenancy, identity, access
- **Hospital-id-first login** with per-tenant branding and a **captcha that appears only after the tenant is resolved**. Support a pluggable challenge widget; make it refresh-safe and accessible.
- **Role-scoped module catalogue** (cards, not a static menu): the same user may see 28 cards, 0 CRM cards, and no admin card. Card metadata = label, description, icon, colour, route, category, permission.
- **Two-tier sidebar** (role group → page) generated from definitions, with hover-expand and a landing dashboard per group.
- **Global time clock** (Punch / Time In / Lunch Out / Lunch In / Time Out) tied to staff attendance.

### 33.2 Patient identity
- **Master Patient Index** keyed by national ID (with `Unknown/Not Egyptian` bypass and passport), MRN, mobile; duplicate search on registration.
- **National-ID image capture** (front/back) as first-class attachments.
- **Patient points balance** and `IsActive` flag on the patient record.
- **One patient record shared by OPD, ER, Admission, Dialysis, Blood Bank, Lab, Radiology** — evidenced by the same patient IDs (222891 etc.) appearing across modules.

### 33.3 Encounter / visit model
- **Visit types**: OPD appointment, walk-in, ER arrival, admission, dialysis session, day-case/cath/OR case.
- **Stage vocabulary that must be modelled as states, not free text:** `Waiting → In Clinic → Ready For Services → In Services → Wait For Payment → Done`, plus ER `Waiting Triage → In Treatment → Observation → Boarding/Admit → Disposition`, and admission `Admitted → Discharged`.
- **Ticket/queue number** per visit (Ticket ID, `Print QR Ticket`, queue boards).
- **Department/clinic catalogue** (24 clinics, bilingual) and **room/bed/slot catalogue** per ward.

### 33.4 Scheduling
- Appointment slots per doctor/clinic with **confirm / cancel / reschedule / move-to-waiting**, doctor vacations, waiting lists, and public queue displays.
- **OR and cath scheduling** with procedure catalogue, surgeon, anaesthetist, room/lab, urgency (Elective/Urgent/Emergency), ASA I–V, laterality, planned start/end, and a **WHO checklist** template per case.
- **Dialysis scheduling** by machine, shift and day with session status.

### 33.5 Clinical documentation
- **Triage**: ESI 1–5 with max-wait targets, triage categories (level/name/colour/max wait) and protocols.
- **Vitals/monitoring**: alert levels Stable/Serious/Critical, real-time monitor wall, reassessment due lists.
- **Nursing notes**, **physician rounds** (scheduled/in-progress/completed/quality-issue/safety-concern), **procedures** (outcomes/complications/follow-up), **mortality** (date/time/cause), **isolation** (type/level/room/cleared).
- **Medication administration record** (MAR) with due date/time, start/end, doctor and pharmacist instructions.
- **Consent/patient forms** library with Arabic templates loaded per patient.

### 33.6 Orders & results
- **CPOE** for medications, lab tests, radiology, services, consumables, with priority (STAT/Routine) and clinical indication.
- **Lab lifecycle**: ordered → collected → sent → received → examined → accepted/rejected (reason) → reported; **critical values** with limits and flags; **microbiology** organism/antibiotic/sensitivity; **reference ranges** by sex/age/newborn and critical ranges; **TAT** reporting.
- **Radiology lifecycle**: ordered → scheduled → in progress → completed → reported (Draft/Preliminary/Final); accession numbers; modality worklist (DICOM AE title/IP/port); PACS viewer.
- **Order sets / favourites** (Services, Tests, x-Rays, Medications, Consumables).

### 33.7 Pharmacy & inventory
- **Multi-pharmacy** model (12 dispensaries incl. insurance, oncology, ER, OR, ICU), default pharmacy per user, warehouse per pharmacy.
- **Inpatient/outpatient/POS dispensing queues**, dispense/cancel/print labels, partial returns (`Dispensed / Already returned / Remaining`).
- **Stock requests and returns** between wards and warehouses with approval/rejection and status.
- **Compounding/mix orders** with preparation, QC, release, batch/expiry.
- **Drug–drug interaction checking** with severity/mechanism/management.
- **Item request** pattern repeated in 10 modules — implement once as a shared capability.

### 33.8 Blood bank
- Request → group validation → bag assignment → issue → return/discard; donor and donation records; component types; stock by group/component with expiry and low-stock alerts; disease screening.

### 33.9 Revenue cycle
- **Billing programs**: cash, cash-foreign, health insurance, state expense (`نفقة الدولة`), WHO — captured at registration and used at every cashier point.
- **Charge capture** from services/tests/x-rays/medications into an invoice basket with price, qty, unit, discount amount/percent, net.
- **Payment at multiple points** (reception, OPD, lab, pharmacy POS) and **invoice close**; cashier and invoice-list reports; service price list by department.
- **Patient statement / transactions / points** views from the patient row.
- **No claims module exists** — if the rewrite needs insurance adjudication, it is net-new, but the `Billing Program` + `نفقة الدولة` + `WHO` dimensions must be preserved.

### 33.10 Operations
- **Bed board** by building/ward with bed states, bed reservation, bed swap with reason/priority/approver, isolation and ventilator flags.
- **Housekeeping** bed-turnover tasks with SLA, task types (daily/terminal/deep/isolation), quality score.
- **Biomedical equipment** register with status (Available/In Use/Maintenance/Out of Order), location, bed link, device IP, maintenance log.
- **Staff** roster: staff/providers/roles/departments/shifts, weekly & daily schedules, attendance (Present/Absent/Late/On Leave).
- **Quality**: incidents → RCA → corrective actions → audits/inspections → policies → metrics.

### 33.11 Platform
- **Definition-driven pages** (per AGENTS.md): every dashboard, table, filter, form, tab, badge and action above must be a QF definition/view, not a bespoke route.
- **Generic primitives needed** (reusable, not one-offs): `kpi_tile`, `queue_board`, `bed_board`, `timeline`, `worklist`, `order_basket`, `document_viewer`, `print_template`, `audit_trail`, `approval_queue`, `public_display`, `time_clock`.
- **State machines** for visit, order, sample, dispense, claim-less invoice, admission, OR case, blood request, dialysis session.
- **Bilingual/RTL** rendering with per-tenant Arabic labels and Arabic option values preserved.
- **Audit**: every chart/record open is audited (action enum in §21); this must be automatic, not per-screen.
- **Safe GET discipline**: read-only pages must be GET-addressable so they can be linked/bookmarked; mutations must be POST. The current app already mostly follows this — the rewrite should enforce it.



