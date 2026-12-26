# HoloolHIS — Site Map

All URLs below were reached by plain `GET` navigation during the read-only session. Queries are shown where they were actually used. Base URL: `https://boulaq.docuin.com`.

## Login



| URL | Purpose |
|---|---|
| `/login?ReturnUrl=%2Finpat%2Ftests` | Sign-in: hospital id, username, password, SmartCAPTCHA, Arabic toggle. |

## Platform

`/admin/modules` — module launcher; header, time clock, search/filter chips, 28 module cards.

| URL | Purpose |
|---|---|
| `/admin/modules` | Module launcher (28 cards, categories, module search, punch clock). |

## Reception

Front desk: registration, appointments, arrival, queue, POS, cashier/invoice reports.

| URL | Purpose |
|---|---|
| `/recept/allcustpointsrep` | Patient points report. |
| `/recept/appointconfirmation` | Confirm/cancel/reschedule appointments; filter by provider, dates, confirmed state. |
| `/recept/cashierreport` | Cashier report by date range. |
| `/recept/currentvisits` | Today's visit queue with ticket, clinic, doctor, visit status. |
| `/recept/dashboard` | Reception KPI dashboard: today's appointments, ready-for-payment, close-invoice, POS payment. |
| `/recept/docdash` | Doctor dashboard report (waiting, wait-for-payment, in clinic, services). |
| `/recept/docvacation` | Doctor vacation calendar entries. |
| `/recept/invoicelist` | Invoice list report by date/provider/patient. |
| `/recept/newreservation` | Patient search and new appointment reservation. |
| `/recept/patientdone` | Closed appointments, with OR detail sub-table. |
| `/recept/patients` | Master patient list with edit/statements/transactions/points actions. |
| `/recept/queuedisplay` | Full-screen public clinic queue board (`?view=clinic|doctor|both`). |
| `/recept/queuedisplay?view=both` | Full-screen public clinic queue board (`?view=clinic|doctor|both`). |
| `/recept/queuedisplay?view=clinic` | Full-screen public clinic queue board (`?view=clinic|doctor|both`). |
| `/recept/queuedisplay?view=doctor` | Full-screen public clinic queue board (`?view=clinic|doctor|both`). |
| `/recept/receppos` | Reception POS: patient, billing program, service basket, discounts. |
| `/recept/requestitems` | Ward/clinic item request to a warehouse. |
| `/recept/serviceprice` | Service price list by department. |
| `/recept/waitinglist` | Appointment waiting list by provider. |

## Out-Patient (Doctor/Nurse)

Clinic queues and doctor schedules; two role dashboards (Nurse, Doctors).

| URL | Purpose |
|---|---|
| `/doct/dashboard` | Nurse view doctor dashboard: waiting/in-clinic/ready/in-service/served queues. |
| `/doct/dashboard2` | Doctor view dashboard with doctor selector and room change. |
| `/doct/docvacations` | Doctor vacations (add/delete). |
| `/doct/patients` | Out-patient patient list. |
| `/doct/pos` | Doctor POS: patient, services, basket, process invoice. |
| `/doct/requestitems` | Clinic item request. |
| `/doct/schedual` | Doctor weekly schedule calendar. |

## OPD

Outpatient department: arrival, reservation, queue, done list, cashiering, queue display.

| URL | Purpose |
|---|---|
| `/opd/arrival` | OPD patient arrival and registration. |
| `/opd/cashierreport` | OPD cashier report. |
| `/opd/dashboard` | OPD dashboard: today queue and done today. |
| `/opd/queue` | Today queue with department/wait-for-payment/lab-test tabs; print QR ticket. |
| `/opd/queuedisplay` | Full-screen OPD queue board. |
| `/opd/queuedone` | Patients done today by department/date. |
| `/opd/requestitems` | OPD item request. |
| `/opd/reservation` | Department appointment reservation. |
| `/opd/returnitems` | OPD item return. |

## Emergency

ER live board, triage, slots, reassessment, observation, alerts, mortality, isolation, protocols.

| URL | Purpose |
|---|---|
| `/er/alerts` | ER alert list and resolved alerts. |
| `/er/bedsoverview` | ER slots overview by ward/building. |
| `/er/bedswap` | Swap two ER patients between slots with reason/approval. |
| `/er/dashboard` | ED live board with ESI counters and patient table. |
| `/er/isolation` | ER isolation patients. |
| `/er/mortality` | ER mortality records. |
| `/er/observationcensus` | Observation and fast-track census. |
| `/er/patientarrival` | ER registration: demographics, arrival, emergency contact, slot, suggested ESI. |
| `/er/patientflow` | ER patient-flow stage board. |
| `/er/patientlist` | ER patient list by admission/slot. |
| `/er/qualitymetrics` | ER quality and length-of-stay metrics. |
| `/er/reassessmentdue` | Due/overdue ED reassessments. |
| `/er/traumaassessment` | Trauma case assessment list. |
| `/er/triage` | Triage queue; set ESI level, print ticket/barcode. |
| `/er/triagecategories` | Triage level catalogue (name, colour, max wait). |
| `/er/triageprotocols` | Triage protocol library. |

## Admission (IPD front office)

Admission requests, bed reservation/board, patient forms, current inpatient list.

| URL | Purpose |
|---|---|
| `/inpatient/bedreservations` | Active bed reservations; continue admission or cancel. |
| `/inpatient/bedsoverview` | Building-wise bed layout by ward. |
| `/inpatient/dashboard` | Admission dashboard: admissions/discharges, occupancy, alerts, pending tasks. |
| `/inpatient/inpatientlist` | Current in-patient list with transactions/documents/statement actions. |
| `/inpatient/newadmission` | Admit a patient: search patient, bed, in date/time, LOS, ventilator/isolation. |
| `/inpatient/patientforms` | Arabic consent/patient form library (surgery, anaesthesia, blood, admission). |
| `/inpatient/patients` | Admission-module patient registry. |
| `/inpatient/pendingadmissions` | Pending admission requests; admit/reject. |

## InPatient care

Ward nursing station: meds, notes, rounds, procedures, alerts, monitoring, mortality.

| URL | Purpose |
|---|---|
| `/inpat/administration` | Medication administration record for the ward. |
| `/inpat/alerts` | Ward/ICU alerts. |
| `/inpat/bedsoverview` | Ward bed layout. |
| `/inpat/bedswap` | Swap beds between patients with reason/approval. |
| `/inpat/dashboard` | Ward dashboard: critical alerts, medication administration, patient list. |
| `/inpat/highalert` | High-alert medication categories. |
| `/inpat/isolation` | Isolation patients. |
| `/inpat/medicineadminrep` | Daily medication administration report. |
| `/inpat/monitoring` | Patient monitoring and active alert summary. |
| `/inpat/mortality` | Mortality recording. |
| `/inpat/notes` | Nursing notes by patient/date. |
| `/inpat/patientlist` | Inpatient ward patient list. |
| `/inpat/pharmorders` | Pending pharmacy orders and return quantities. |
| `/inpat/pmonitor` | Real-time monitor wall. |
| `/inpat/procedures` | ICU/ward procedures with outcomes/complications. |
| `/inpat/rounds` | Physician rounds board and history. |

## ICU

Intensive care board, beds, monitoring, alerts, mortality, cost dashboard.

| URL | Purpose |
|---|---|
| `/icu/administration` | ICU medication administration. |
| `/icu/alerts` | ICU alerts. |
| `/icu/bedsoverview` | ICU bed layout. |
| `/icu/bedswap` | ICU bed swap. |
| `/icu/dashboard` | ICU dashboard (alerts, meds, patient list). |
| `/icu/dashboard2` | ICU clinical board (tasks + beds, filters). |
| `/icu/isolation` | ICU isolation. |
| `/icu/monitoring` | ICU monitoring/alerts. |
| `/icu/mortality` | ICU mortality. |
| `/icu/patientlist` | ICU patient list. |
| `/icu/pharmorders` | ICU pharmacy orders. |
| `/icu/pmonitor` | ICU real-time monitors. |

## NICU

Neonatal ICU — same template as ICU.

| URL | Purpose |
|---|---|
| `/nicu/alerts` | ICU Alerts / ICU Alerts |
| `/nicu/bedsoverview` | ICU Beds Overview / Building-wise Bed Layout |
| `/nicu/bedswap` | Bed Swap / Swap two patients |
| `/nicu/dashboard` | NICU Dashboard / Critical Alerts |
| `/nicu/dashboard2` | NICU Clinical Board / Delayed tasks overdue now First Prev 1 2 Next Last |
| `/nicu/isolation` | Isolation Patients Management / Isolation Patients |
| `/nicu/monitoring` | Patient Monitoring / Monitoring Controls |
| `/nicu/mortality` | ICU Mortality Recording / Mortality Records |
| `/nicu/patientlist` | NICU Patient List / NICU Patient List |
| `/nicu/pharmorders` | Pending Pharmacy Order / Medicine Orders |
| `/nicu/pmonitor` | Real-time Active Monitors / Monitoring Controls |
| `/nicu/stat2` | ICU Performance & Quality Dashboard / Key Performance Indicators |

## PICU

Paediatric ICU — same template as ICU.

| URL | Purpose |
|---|---|
| `/picu/alerts` | ICU Alerts / ICU Alerts |
| `/picu/bedsoverview` | ICU Beds Overview / Building-wise Bed Layout |
| `/picu/dashboard` | PICU Dashboard / Critical Alerts |
| `/picu/dashboard2` | PICU Clinical Board / Delayed tasks overdue now First Prev 1 2 3 4 Next Last |
| `/picu/monitoring` | Patient Monitoring / Monitoring Controls |
| `/picu/patientlist` | PICU Patient List / PICU Patient List |
| `/picu/pmonitor` | Real-time Active Monitors / Monitoring Controls |
| `/picu/stat2` | ICU Performance & Quality Dashboard / Key Performance Indicators |

## CCU

Cardiac care unit — same template as ICU.

| URL | Purpose |
|---|---|
| `/ccu/alerts` | ICU Alerts / ICU Alerts |
| `/ccu/bedsoverview` | ICU Beds Overview / Building-wise Bed Layout |
| `/ccu/dashboard` | CCU Dashboard / Critical Alerts |
| `/ccu/dashboard2` | CCU Clinical Board / Delayed tasks overdue now First Prev 1 2 3 4 5 6 Next Last |
| `/ccu/monitoring` | Patient Monitoring / Monitoring Controls |
| `/ccu/mortality` | ICU Mortality Recording / Mortality Records |
| `/ccu/patientlist` | CCU Patient List / CCU Patient List |
| `/ccu/pmonitor` | Real-time Active Monitors / Monitoring Controls |

## Burn Unit

Burn unit — same template as ICU with inhalation/vent filter.

| URL | Purpose |
|---|---|
| `/burnunit/alerts` | ICU Alerts / ICU Alerts |
| `/burnunit/bedsoverview` | ICU Beds Overview / Building-wise Bed Layout |
| `/burnunit/dashboard` | Burn Unit Dashboard / Critical Alerts |
| `/burnunit/dashboard2` | Burn Unit Clinical Board / Delayed tasks overdue now First Prev 1 2 3 Next Last |
| `/burnunit/monitoring` | Patient Monitoring / Monitoring Controls |
| `/burnunit/patientlist` | Burn Unit Patient List / Burn Unit Patient List |
| `/burnunit/pmonitor` | Real-time Active Monitors / Monitoring Controls |
| `/burnunit/stat2` | ICU Performance & Quality Dashboard / Key Performance Indicators |

## Operation Theater

OR board, case scheduling, waiting list, rooms, WHO checklist settings, reports.

| URL | Purpose |
|---|---|
| `/ot/caselist` | OR case list filtered active/today/completed/all. |
| `/ot/dashboard` | OR dashboard: active cases, room status, urgency, volume. |
| `/ot/favorites` | Favourite order sets (services/tests/x-rays/meds/consumables). |
| `/ot/orboard` | Live OR board by room and holding. |
| `/ot/pharmorders` | OR pharmacy orders. |
| `/ot/reports` | OR utilisation report. |
| `/ot/requestitems` | OR item request. |
| `/ot/returnitems` | OR item return. |
| `/ot/rooms` | Operating rooms, status, cleaning log. |
| `/ot/schedule` | OR case booking + day schedule + room calendar. |
| `/ot/settings` | WHO checklist templates and case stages. |
| `/ot/waitinglist` | OT waiting list with registration and scheduling. |

## Cardiac Catheterization

Cath lab board, schedule, cases, rooms, contrast utilisation.

| URL | Purpose |
|---|---|
| `/cath/caselist` | Cath case list. |
| `/cath/dashboard` | Cath lab dashboard: active cases, urgency, today's schedule. |
| `/cath/labboard` | Live cath lab board (3 labs + holding). |
| `/cath/reports` | Cath utilisation and contrast report. |
| `/cath/requestitems` | Cath item request. |
| `/cath/returnitems` | Cath item return. |
| `/cath/rooms` | Cath lab rooms. |
| `/cath/schedule` | Cath case scheduling. |
| `/cath/waitinglist` | Cath waiting list. |

## Laboratory

Test orders, sample pipeline, results, critical values, micro, catalog, TAT, payments.

| URL | Purpose |
|---|---|
| `/lab/analyzers` | Analyzer messages and parsed test details. |
| `/lab/approveresults` | Approve results worklist. |
| `/lab/barcodeprint` | Select sample and print barcode labels. |
| `/lab/cashierreport` | Cashier Report / Cashier Report |
| `/lab/collection` | Sample collection worklist. |
| `/lab/criticalvalues` | Critical value list with limits and flags. |
| `/lab/dashboard` | Lab dashboard by laboratory (volume, status, STAT, flags). |
| `/lab/labhistory` | Patient lab history report. |
| `/lab/labpayment` | Lab payment queue by patient. |
| `/lab/labs` | Laboratory catalogue (internal/default/technician/supervisor). |
| `/lab/labsummary` | Patient lab summary report. |
| `/lab/microbiology` | Culture and sensitivity results. |
| `/lab/patientreport` | Patient result report with selected order results. |
| `/lab/receivesample` | Receive samples at the lab. |
| `/lab/reports` | Turnaround-time report. |
| `/lab/sampleexamin` | Sample examination/result entry worklist. |
| `/lab/storage` | Sample storage. |
| `/lab/testcatalog` | Test catalogue with result fields and reference ranges. |
| `/lab/testorders` | Test order worklist with full sample/result timestamps. |
| `/lab/worklist?status=3&today=1` | Results accepted today. |
| `/lab/worklist?status=4` | Sample rejected worklist. |
| `/lab/worklist?status=5` | Result rejected worklist. |

## Radiology / PACS

Imaging orders, modality worklist, studies, reporting, DICOM viewer.

| URL | Purpose |
|---|---|
| `/pacs/dicomviewer` | DICOM image viewer. |
| `/pacs/modalities` | Imaging modality registry (AE title, IP, port, status). |
| `/pacs/orders` | Imaging orders list; new/view/edit. |
| `/pacs/pacs` | Radiology dashboard: KPIs, worklist priority, modality status, recent studies/reports. |
| `/pacs/reports` | Radiology reports (draft/preliminary/final). |
| `/pacs/studies` | Study list with images/report links. |
| `/pacs/worklist` | Modality worklist: scheduled procedures, start/complete. |

## Pharmacy

Medication orders, dispensing, POS, stock requests/approval, compounding, interactions.

| URL | Purpose |
|---|---|
| `/pharm/compounds` | Compound definitions and ingredients. |
| `/pharm/dashboard` | Pharmacy queues: medication orders, dispensing, outpatient, pending payment. |
| `/pharm/dispense` | Inpatient order dispensing with labels. |
| `/pharm/donerequests` | Approved/done requests; print delivery report. |
| `/pharm/druginteractions` | Drug interaction knowledge base. |
| `/pharm/inorders` | Inpatient medication orders; send to dispense queue, cancel. |
| `/pharm/itemsrequestapproval` | Approve/reject warehouse item requests. |
| `/pharm/mix` | Sterile/compound mix orders with QC and release. |
| `/pharm/opddispense` | Outpatient dispensing. |
| `/pharm/opdorders` | Outpatient medication orders. |
| `/pharm/pharmacies` | Pharmacy master data and assigned users. |
| `/pharm/pos` | Pharmacy POS basket. |
| `/pharm/posorders` | Pending-payment POS orders. |
| `/pharm/requestitems` | Pharmacy item request. |
| `/pharm/returnitems` | Pharmacy item return. |
| `/pharm/whdispensed` | Warehouse dispensed report. |

## Blood Bank

Requests, issue/return, stock, donors, donations, disease screening.

| URL | Purpose |
|---|---|
| `/bloodbank/brequests` | Blood requests; validate group, assign bags, external request. |
| `/bloodbank/brequestsdone` | Completed/distributed requests. |
| `/bloodbank/brequestsexternal` | External blood requests; mark received. |
| `/bloodbank/brequestsreturned` | Returned/rejected bags; acknowledge, restock, discard. |
| `/bloodbank/dashboard` | Blood bank dashboard: requests/donations by group, low stock. |
| `/bloodbank/diseaserec` | Disease recognizer results per donation. |
| `/bloodbank/donars` | Donor registry. |
| `/bloodbank/donations` | Donation records and screening results. |
| `/bloodbank/replacement` | Replacement donor management. |
| `/bloodbank/requestitems` | Blood bank item request. |
| `/bloodbank/returnitems` | Blood bank item return. |
| `/bloodbank/stock` | Stock by blood group/component with expiry. |

## Hemodialysis

Dialysis schedule, sessions, machines, safety settings, patient reports.

| URL | Purpose |
|---|---|
| `/hemodialysis/activesessions` | Active dialysis sessions. |
| `/hemodialysis/dashboard` | Dialysis dashboard: today's visits, active sessions, machine status. |
| `/hemodialysis/equipmentsettings` | Machine defaults, safety limits, alarms, maintenance and QC settings. |
| `/hemodialysis/machines` | Dialysis machines and maintenance log. |
| `/hemodialysis/patientlist` | Dialysis patient list with access type and shift. |
| `/hemodialysis/patientreports` | Patient visit reports by status/date. |
| `/hemodialysis/register` | Dialysis patient registration. |
| `/hemodialysis/requestitems` | Dialysis item request. |
| `/hemodialysis/returnitems` | Dialysis item return. |
| `/hemodialysis/sessionhistory` | Session history with filters and export. |
| `/hemodialysis/todayschedule` | Today's dialysis schedule by time/machine. |
| `/hemodialysis/todaysvisit` | Today's dialysis visits. |

## Medical Records / HIM

Patient search, chart, ROI, audit trail, census, HIM reports.

| URL | Purpose |
|---|---|
| `/medicalrecords/admissions` | Inpatient census (150 active). |
| `/medicalrecords/auditlog` | Access audit trail with action filter. |
| `/medicalrecords/chartworkspace` | Tabbed patient chart workspace. |
| `/medicalrecords/dashboard` | HIM dashboard with patient lookup and recent visits. |
| `/medicalrecords/findpatient` | Find patient; open chart or medical record. |
| `/medicalrecords/reports` | HIM reports centre. |
| `/medicalrecords/roi` | Release of information request and log. |
| `/medicalrecords/visitsearch` | Visit search. |

## Staff Management

Staff, providers, roles, departments, shifts, rosters, attendance.

| URL | Purpose |
|---|---|
| `/mgmstaff/attendance` | Daily attendance records. |
| `/mgmstaff/dailystaffschedule` | Daily staff schedule. |
| `/mgmstaff/dashboard` | Staff management dashboard. |
| `/mgmstaff/departments` | Department registry. |
| `/mgmstaff/providers` | Provider registry. |
| `/mgmstaff/roles` | Roles overview. |
| `/mgmstaff/shifts` | Shift definitions. |
| `/mgmstaff/staff` | Staff registry. |
| `/mgmstaff/weeklyview` | Weekly staff schedule grid. |

## Quality Control

Incidents, RCA, corrective actions, audits, inspections, policies, metrics.

| URL | Purpose |
|---|---|
| `/quality/audits` | Audit management. |
| `/quality/correctiveactions` | Corrective actions. |
| `/quality/dashboard` | Quality dashboard with compliance metrics. |
| `/quality/equipment` | Equipment checks. |
| `/quality/findings` | Audit findings. |
| `/quality/incidentlog` | Incident log. |
| `/quality/incidents` | Incident management. |
| `/quality/inspections` | Inspection management. |
| `/quality/policies` | Policy register. |
| `/quality/reports` | Quality reports. |
| `/quality/rootcause` | Root-cause analysis. |

## Cleaning

Bed turnover/cleaning tasks, rooms, supplies, equipment, staff, reorders.

| URL | Purpose |
|---|---|
| `/cleaning/cleaningtasks` | All cleaning tasks with area/task/category filters. |
| `/cleaning/commonareas` | Common-area cleaning tasks. |
| `/cleaning/createorder` | Warehouse requisitions/reorders. |
| `/cleaning/dashboard` | Housekeeping dashboard: urgent/active tasks, beds awaiting cleaning. |
| `/cleaning/emergency` | Emergency cleaning tasks. |
| `/cleaning/equipment` | Cleaning equipment inventory. |
| `/cleaning/rooms` | Room cleaning list and active tasks. |
| `/cleaning/specialized` | Specialised cleaning tasks. |
| `/cleaning/staff` | Cleaning staff registry. |
| `/cleaning/stocklevels` | Supplies and equipment stock levels. |
| `/cleaning/supplies` | Cleaning supplies catalogue and stock. |
| `/cleaning/taskshistory` | Completed task history with quality score. |

## Equipment

Biomedical asset register with status, location and maintenance actions.

| URL | Purpose |
|---|---|
| `/equipment/equipment` | Equipment list with type/status/location filters. |
| `/equipment/equipmentdb` | Equipment dashboard and device cards (120 devices). |

## Clinical Insights

Disease progression, patient journey, category/code/cost analytics.

| URL | Purpose |
|---|---|
| `/insights/category` | Insights by category. |
| `/insights/category?from=2025-12-04&to=2026-12-04` | Insights by category. |
| `/insights/code` | Insights by ICD code. |
| `/insights/code?from=2025-12-04&to=2026-12-04` | Insights by ICD code. |
| `/insights/cost` | Cost analytics. |
| `/insights/cost?from=2025-12-04&to=2026-12-04` | Cost analytics. |
| `/insights/dashboard` | Clinical insights landing. |
| `/insights/graph` | Disease progression graph. |
| `/insights/graph?from=2025-12-04&to=2026-12-04` | Disease progression graph. |
| `/insights/journey` | Patient journey timeline. |
| `/insights/journey?from=2025-12-04&to=2026-12-04` | Patient journey timeline. |

## Cash & Banking

Bank master data, reconciliation, cash-flow and financial statements.

| URL | Purpose |
|---|---|
| `/banking/ardailyreconciliation` | AR daily reconciliation. |
| `/banking/bankgroup` | Bank groups and GL account mapping. |
| `/banking/banks` | Bank list. |
| `/banking/bankstatementrep` | Bank statement report. |
| `/banking/cashflow` | Monthly cash flow. |
| `/banking/cashflowforcast` | Cash-flow forecast. |
| `/banking/cashflowstatement` | Statement of cash flow. |
| `/banking/incomestatment` | Monthly income statement. |
| `/banking/ratio` | Financial ratio analysis. |

## My Workspace

Personal calendar, tasks, inbox, consults, attendance, profile.

| URL | Purpose |
|---|---|
| `/mywork/attendance` | Monthly attendance. |
| `/mywork/attendance?year=2026&month=11` | Monthly attendance. |
| `/mywork/calendar` | Personal calendar (month/week/day/list). |
| `/mywork/consults` | Consultation requests (pending/done). |
| `/mywork/home` | Workspace home: KPIs, wall, needs attention. |
| `/mywork/inbox` | Notifications inbox. |
| `/mywork/profile` | My profile. |
| `/mywork/tasks` | Assigned tasks. |

## Protocols

Clinical guideline library and document viewer.

| URL | Purpose |
|---|---|
| `/protocols/default` | Protocol library. |
| `/protocols/view?id=cml` | Chronic Myeloid Leukemia |
| `/protocols/view?id=embaba-guide` | Embaba Hospital Clinical Guide |
| `/protocols/view?id=endocarditis` | Infective Endocarditis |
| `/protocols/view?id=guideline-5739` | Clinical Guideline 5739 |
| `/protocols/view?id=hodgkin` | Hodgkin's Lymphoma (HL) |
| `/protocols/view?id=hypertensive-crisis` | Hypertensive Crisis |
| `/protocols/view?id=iai` | Intra-abdominal Infection |
| `/protocols/view?id=meningitis` | Meningitis Protocol |
| `/protocols/view?id=mpn` | Myeloproliferative Neoplasms |
| `/protocols/view?id=pneumonia` | Pneumonia Protocols (CAP / HAP / VAP) |
| `/protocols/view?id=sbp` | Spontaneous Bacterial Peritonitis |

## Training

Training video playlist.

| URL | Purpose |
|---|---|
| `/training` | Training video playlist. |

## Shared

Cross-module user pages.

| URL | Purpose |
|---|---|
| `/shared/noaccess` | Access denied |
| `/shared/profile` | Current user profile; upload photo, change password. |

## Other discovered links (not followed)

These appear in navigation but were skipped because their text implies a mutation or they left the module scope.

| Link text | URL | Reason skipped |
|---|---|---|
| Consultation Refund | `/recept/openinv` | refund flow — mutation-implying |
| Invoices Refund | `/recept/refund2` | refund flow — mutation-implying |
| Adv. Payment | `/recept/advpayment` | payment — mutation-implying |
| Adv. List | `/recept/advpaymentlist` | payment-adjacent list — skipped conservatively |
| Canceled Appointments | `/recept/canceledapp` | cancel — skipped conservatively |
| Patient Discharge | `/inpatient/dischargelist` | discharge — skipped conservatively |
| Patient Transfer | `/inpatient/transfer` | transfer — skipped conservatively |
| Patient Adv. Payment | `/inpatient/advpayment` | payment — skipped conservatively |
| Logout | `/logout` | ends session |
| Arabic login | `/login` | public language switch |
| Change language | `/chrome/language` | POST from user menu |
| Vendor site | `https://www.smartware-it.net` | external |
