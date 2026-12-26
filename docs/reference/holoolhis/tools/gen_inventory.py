import json, collections, re

d = json.load(open("/home/pxy/HMS-rewrite/docs/reference/holoolhis/raw/pages.json"))

def seg(u):
    p = u.split("?")[0].split("/")
    return p[3] if len(p) > 3 else (p[1] if len(p) > 1 else "")

MOD = {
 "recept":"Reception","doct":"Out-Patient","opd":"OPD","er":"Emergency","inpatient":"Admission",
 "inpat":"InPatient","icu":"ICU","nicu":"NICU","picu":"PICU","ccu":"CCU","burnunit":"Burn Unit",
 "ot":"Operation Theater","cath":"Cardiac Cath","lab":"Laboratory","pacs":"Radiology/PACS",
 "pharm":"Pharmacy","bloodbank":"Blood Bank","hemodialysis":"Hemodialysis","medicalrecords":"Medical Records",
 "mgmstaff":"Staff Management","quality":"Quality","cleaning":"Cleaning","equipment":"Equipment",
 "insights":"Clinical Insights","banking":"Cash & Banking","mywork":"My Workspace","protocols":"Protocols",
 "training":"Training","shared":"Shared","admin":"Platform","login":"Login",
}

# ---------- fields ----------
fields = {}
for x in d:
    m = MOD.get(seg(x["url"]), seg(x["url"]))
    for f in x.get("forms", []):
        for fl in f.get("fields", []):
            if fl["type"] == "hidden":
                key = ("hidden", fl["name"] or fl["id"])
            else:
                key = (fl["name"] or fl["id"] or fl["label"], fl["id"])
            if key not in fields:
                fields[key] = {"name": fl["name"], "id": fl["id"], "type": fl["type"],
                               "labels": set(), "mods": set(), "opts": [], "req": False, "ph": set()}
            e = fields[key]
            if fl["label"]: e["labels"].add(fl["label"])
            e["mods"].add(m)
            e["req"] = e["req"] or fl["required"]
            if fl.get("placeholder"): e["ph"].add(fl["placeholder"])
            if fl.get("options") and not e["opts"]:
                e["opts"] = [o["t"] for o in fl["options"]][:10]

out = ["# HoloolHIS — Global Inventory", "",
"Derived mechanically from `raw/pages.json` (299 captured pages) plus manual reading of the screens. "
"Counts are distinct occurrences, not totals of records.", ""]

out += ["## 1. Global form-field inventory", "",
"Every distinct `name`/`id` observed in a business form (hidden antiforgery/helper fields excluded except the command envelope). "
"`Req` reflects the HTML `required` attribute — **all observed inputs were `required=false`, even where the label shows `*`**.", "",
"| Field name | id | Type | Label(s) seen | Modules | Req | Placeholder / sample options |",
"|---|---|---|---|---|---|---|"]

def esc(s): return str(s).replace("|", "\\|")

for key, e in sorted(fields.items(), key=lambda kv: (kv[1]["name"] or kv[1]["id"] or "")):
    if not (e["name"] or e["id"]): continue
    if e["name"] in ("__RequestVerificationToken", "SmartCaptchaPassToken", "SmartCaptchaChallengeToken") and not e["labels"]:
        continue
    labels = "; ".join(sorted(e["labels"]))[:80]
    opts = ", ".join(e["opts"])[:90]
    ph = "; ".join(sorted(e["ph"]))[:40]
    extra = "; ".join([x for x in [ph, opts] if x])
    out.append(f"| `{esc(e['name'])}` | `{esc(e['id'])}` | {esc(e['type'])} | {esc(labels)} | {esc(', '.join(sorted(e['mods'])))} | {'yes' if e['req'] else 'no'} | {esc(extra)} |")

# ---------- table columns ----------
out += ["", "## 2. Table columns per module", "",
"Union of all `<th>` headers seen per module, with the pages that exposed them.", ""]
cols = collections.defaultdict(lambda: collections.defaultdict(set))
for x in d:
    m = MOD.get(seg(x["url"]), seg(x["url"]))
    u = x["url"].replace("https://boulaq.docuin.com", "")
    for t in x.get("tables", []):
        for h in t["headers"]:
            h = (h or "").strip()
            if h:
                cols[m][h].add(u)
for m in sorted(cols):
    out += [f"### {m}", "", "| Column | Seen on |", "|---|---|"]
    for h, us in sorted(cols[m].items()):
        sample = ", ".join(sorted(us)[:3])
        if len(us) > 3: sample += f" (+{len(us)-3})"
        out.append(f"| {esc(h)} | {esc(sample)} |")
    out.append("")

# ---------- nav labels ----------
out += ["## 3. Navigation labels per module", "",
"Visible and collapsed sidebar/left-rail labels, plus header actions. Duplicates removed.", ""]
NAV_SKIP = {"", "First", "Prev", "Next", "Last", "Holool-HIS", "Training User (Operations Team)",
            "My Profile", "User Modules", "Logout", "تغيير اللغة - عربي"}
nav = collections.defaultdict(set)
for x in d:
    m = MOD.get(seg(x["url"]), seg(x["url"]))
    for l in x.get("sidebar_links", []) + x.get("hidden_links", []) + x.get("links", []):
        t = (l.get("text") or "").strip()
        if t and t not in NAV_SKIP and len(t) < 60 and not re.match(r"^\d+$", t):
            nav[m].add(t)
for m in sorted(nav):
    out.append(f"- **{m}:** " + " · ".join(sorted(nav[m])))

# ---------- enums ----------
out += ["", "## 4. Status / enumeration vocabulary", "",
"Values copied verbatim from badges, select options and table cells. Arabic values retained.", "",
"| Domain | Values |", "|---|---|",
"| Visit / appointment | Waiting · In Clinic · Ready For Services · In Services · Wait For Payment · Done · Confirmed · Not Confirmed · Cancelled |",
"| Reception KPI | Total Today / Reservations · Awaiting Payment (not paid yet) · Waiting (in department queue) · In Clinic (with doctor) · Wait For Payment (after clinic) · Done Today (completed visits) |",
"| Billing / payment | Awaiting Payment · Wait For Payment · Ready For Payment · Waiting for Close Invoice · Pending Payment · Paid · Closed |",
"| Billing program | `نقدي` (cash) · `نقدي - أجنبي` (cash foreign) · `تأمين صحي` (health insurance) · `نفقة الدولة` (state expense) · `WHO` |",
"| Consultation type | `كشف عيادة مجاني` · `كشف عيادة نفقة` · `كشف عيادة إقتصادي` |",
"| Admission | Admitted · Discharged · Pending · InPatient · CCU Patient · ICU Patient · Emergency |",
"| Admission priority | Routine · Urgent · Emergency |",
"| ER triage (ESI) | ESI 1 – Resuscitation (Immediate) · ESI 2 – Emergency (<15 min) · ESI 3 – Urgent (<60 min) · ESI 4 – Semi-Urgent (<120 min) · ESI 5 – Non-Urgent (<240 min) · Waiting Triage · In Treatment · Observation · Boarding / Admit |",
"| ER board KPIs | ESI 1 RESUS · ESI 2 EMERG · ESI 3 URGENT · ESI 4 SEMI · ESI 5 NON · WAITING TRIAGE · NEEDS ACTION · IN DEPARTMENT · IN TREATMENT · OBSERVATION · BOARDING/ADMIT · OPEN SLOTS · REASSESS DUE · LONGEST WAIT |",
"| ER flow stages | Patient Arrival · Triage Assessment · Treatment & Care · Inpatient Admission · Department Transfer · Discharge |",
"| Alert level | Stable · Serious · Critical |",
"| Alert status | Active · Acknowledged · Resolved · Escalated |",
"| Admission type | InPatient · CCU Patient · ICU Patient · ER Patient · Burn Unit |",
"| Isolation | Isolation Type · Level · Status (Active/Cleared) · Cleared (yes/no) |",
"| OR case | Elective · Urgent · Emergency · Scheduled · In Progress · Completed · Cancelled |",
"| ASA | I · II · III · IV · V |",
"| Laterality | N/A · Left · Right · Bilateral |",
"| OR stage | Active Cases by Stage · Room Status · Today by Urgency |",
"| Lab order status | `فحص جديد` (new) · Collected · Send To Lab · Received · Examined · Accepted · Rejected (+ Reject reason) |",
"| Lab worklist | Results accepted today (status=3) · Sample rejected (status=4) · Result rejected (status=5) |",
"| Lab priority | STAT · Routine |",
"| Radiology order | Scheduled · In Progress · Completed |",
"| Radiology report | Draft · Preliminary · Final |",
"| Modality status | Online · Offline · Available |",
"| Radiology priority | Urgent · High · Medium · Low |",
"| Pharmacy order | Pending Payment · Send to Pharmacy · Dispensed · Cancelled |",
"| Blood group | A+ · A- · B+ · B- · AB+ · AB- · O+ · O- |",
"| Blood component | Full Blood / دم كامل · Component1 كرات حمراء مجمعة · Component2 مصفاة · Component3 مؤينة · Component4 بلازما حديثة مجمدة · Component5 صفائح دموية مكثفة |",
"| Blood request | Intenal (sic) · External · Group Validated Yes/No · Requested · Low Stock |",
"| Blood return | Pending only · All records · Returned · Rejected · Discarded |",
"| Dialysis session | Active · Completed · Completed with Complications · Terminated Early · Cancelled · Scheduled |",
"| Dialysis machine | Available · In Use · Maintenance · Out of Service |",
"| Equipment | Available · In Use · Maintenance · Out of Order |",
"| Equipment type | Ventilators · Patient Monitors · Infusion Pumps · Defibrillators · ECMO Machines · Dialysis Machines |",
"| Cleaning task | Daily Cleaning · Terminal Cleaning · Deep Cleaning · Bathroom Cleaning · Floor Maintenance · Emergency Cleaning · Isolation Terminal Clean |",
"| Cleaning category | Emergency · Maintenance · Routine · Specialized |",
"| Cleaning area type | Bathroom · Clinical Beds · Common Area(s) · ICU Room · Laboratory · Office · Operating Room · Patient Room(s) · Waiting Area |",
"| Staff attendance | Present · Absent · Late · On Leave |",
"| Staff role | Nurse · Doctor · Head · Supervisor · Consultants · Specialist · Residents · Respiratory Therapist · Pharmacist · Technician |",
"| Quality | Open / In Progress / Closed / Overdue (implied) · Severity Level · Compliance Level · Priority · Action Type · Verification |",
"| Audit actions (HIM) | ROI Create · ROI Complete · ROI Print · Patient Open · Chart Open · Medical Record Open · Report View · Visit Search |",
"| Document status | Draft · Final (radiology reports) |",
"| CRM/HelpDesk | category exists on dashboard but 0 modules visible for this role |",
"| Generic yes/no flags | Is Active · Is Valid · Is Emergency · Is Escalated · Ventilator Required · Isolation Required · Cleared · Default · Internal |",
]

# ---------- data model ----------
out += ["", "## 5. Data-model hints", "",
"Entities implied by forms, tables and cross-module references.", "",
"""```
Tenant (Hospital)
  └─ User ──< UserRole >── Role ──< Permission
  └─ Department (self-parenting: Parent Department)
  └─ Clinic / DepartmentVisitSite
  └─ Ward / Room / Bed (Bed ID, Slot ID, Building)
  └─ Warehouse / Pharmacy (Pharmacy → Warehouse, Default flag, Assigned Users)
  └─ ServiceCatalog (Service Name, Price, Department, Unit)
  └─ Catalog: Nationality, BloodGroup, BloodComponent, TriageCategory, Shift, PolicyType, …

Patient (MPI)
  ├─ PatientId (MRN) · NationalId · PassportNo · First/Last/En name · DOB · Gender
  ├─ Nationality · Mobile · Phone · Address (Country/City) · IsActive · PointsBalance
  ├─ PatientDocument (national-id front/back, photo)
  ├─ EmergencyContact (Name, Relation, Mobile, Phone)
  └─ PatientCategory / BillingProgram (cash, cash-foreign, insurance, state, WHO)

Visit / Encounter
  ├─ VisitType: OPD appointment · Walk-in · ER · Admission · Dialysis · OR/Cath case
  ├─ Ticket (TicketId, QR) · QueueStatus · ArrivalTime · RoomId · ProviderId
  ├─ Appointment (Provider, Clinic, Date, Time, Category, CaseType, ConfirmedBy)
  ├─ Triage (ESI level, complaint, slot, wait time)
  ├─ Vitals / Monitoring (alert level)
  ├─ ClinicalNote (nursing note, rounds)
  ├─ Procedure (type, status, outcome, complications, follow-up)
  ├─ Diagnosis / ICD-10 code
  └─ Disposition (admit / transfer / discharge / death)

Admission
  ├─ AdmissionId (IP-xxxxx) · AdmissionType · InDate/Time · ExpectedStay
  ├─ Patient · Doctor · Department · Bed · BillingProgram
  ├─ Flags: VentilatorRequired · IsolationRequired · GroupByRooms
  ├─ AdmissionRequest (pending → admitted/rejected)
  ├─ BedReservation (active → continued/cancelled)
  ├─ Transfer / BedSwap (from, to, reason, priority, requestedBy, approvedBy)
  ├─ Discharge (date, type)
  └─ ConsentForm (Arabic template, loaded/updated)

Order (polymorphic)
  ├─ MedicationOrder (medicine, dose, frequency, duration, route, instructions,
  │    dissolvedIn, dilutedIn, isEmergency, infectiousDiagnosis, prescriber)
  ├─ LabOrder (request LAB-xxxxx, sample, tests[], priority, status timestamps)
  │    └─ LabResult (field, value, unit, range, flag, critical limits)
  ├─ ImagingOrder (accession, procedure, modality, scheduled, status)
  │    └─ ImagingReport (radiologist, draft/prelim/final, images)
  ├─ ServiceOrder (treatment type, product, qty, price, discount)
  └─ BloodRequest (bags, group, component, validated, assigned bags)

Inventory
  ├─ Item / Product (name, unit, category: service|medication, batch)
  ├─ StockLevel (warehouse, qty, batch, expiry)
  ├─ ItemRequest (from/to warehouse, lines, requester, approver, status)
  ├─ ItemReturn (from/to warehouse, batch, qty, decision)
  ├─ Compound (ingredients) · MixOrder (prepare/QC/release, batch, expiry)
  ├─ BloodBag (bagId, barcode, group, component, donation, expiry, storage, status)
  ├─ Donor · Donation (screening results, camp, vitals)
  └─ Equipment (type, serial, status, location, bedId, deviceIp, maintenance log)

Billing
  ├─ Invoice (patient, visit, billingProgram, status)
  ├─ InvoiceLine (treatmentType, product, qty, price, discount%, discountAmt, net)
  ├─ Payment (method, amount, cashier, shift) — dialog not observed
  ├─ AdvancePayment — page not opened
  └─ CashierReport / InvoiceListReport / ServicePrice

Workforce
  ├─ Staff (staffId, jobTitle, department, specialty, isActive)
  ├─ Provider (providerType, specialty, employee link, jobType)
  ├─ Role · Shift · StaffSchedule (weekly/daily) · Attendance (in/lunch/out)
  └─ DoctorVacation (provider, start, end)

Quality & Operations
  ├─ Incident (class, type, severity, location, status)
  ├─ RootCauseAnalysis (methodology, causes, recommendations)
  ├─ CorrectiveAction (responsible, due, verification)
  ├─ Audit / AuditFinding / Inspection / Policy / QualityMetric
  ├─ CleaningTask (area, bed, type, staff, SLA, status, qualityScore)
  ├─ CleaningSupply / Requisition
  ├─ DialysisSession (patient, machine, duration, status, access)
  ├─ DialysisMachine (model, serial, status, maintenance)
  └─ OR/CathCase (procedure, room, urgency, ASA, stage, team)

Governance
  ├─ AuditEvent (action, entity, refId, patientSid, user, details)
  ├─ ROIRequest (requestor, relation, purpose, status, completed)
  └─ ConsentFormTemplate (Arabic)
```""", ""]

out += ["## 6. Cross-module repetition worth factoring", "",
"- `requestitems` / `returnitems` are byte-for-byte the same screen in 10 modules (recept, doct, opd, er, inpat, icu/nicu/picu/ccu/burn, ot, cath, lab, pharm, bloodbank, hemodialysis).",
"- The `patient list` table (`Patient ID (MRN) · Patient Name · En Name · National ID · Mobile · Nationality`) appears in 8 modules.",
"- The `bedsoverview` ward selector (same 12 wards) appears in inpatient, inpat, er, icu, nicu, picu, ccu, burnunit.",
"- The `bedswap` form (first, second, reason, priority, requested, approved, notes) is identical in inpat and ER (labels Bed vs Slot).",
"- The `pharmorders` table is identical in inpat, icu, nicu, picu, ccu, burnunit and ot.",
"- The ICU family (`/icu`, `/nicu`, `/picu`, `/ccu`, `/burnunit`) differs only by data scope, title and one filter word (Invasive vent vs Inhalation/vent).",
"- Module dashboards all follow: KPI tiles → quick actions → 3–6 live tables → charts.",
""]
open("/home/pxy/HMS-rewrite/docs/reference/holoolhis/INVENTORY.md","w").write("\n".join(out))
print("fields", len(fields), "lines", len(out))
