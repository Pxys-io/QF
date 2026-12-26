# HoloolHIS — Global Inventory

Derived mechanically from `raw/pages.json` (300 captured pages) plus manual reading of the screens. Counts are distinct occurrences, not totals of records.

## 1. Global form-field inventory

Every distinct `name`/`id` observed in a business form (hidden antiforgery/helper fields excluded except the command envelope). `Req` reflects the HTML `required` attribute. **Every business-form input was `required=false`, even where the label shows `*`; only the three login fields (`Hospital`, `Username`, `Password`) carry `required`.**

| Field name | id | Type | Label(s) seen | Modules | Req | Placeholder / sample options |
|---|---|---|---|---|---|---|
| `Access` | `` | select-one | Planned access | Cardiac Cath | no | Right radial, Left radial, Right femoral, Left femoral, Right brachial, Other |
| `Accompanied` | `` | select-one | Accompanied By | Emergency | no | Select Accompaniment, Alone, Family, Friend, Police, Paramedics |
| `ActionMode` | `` | hidden | Distributed Bag | Blood Bank | no |  |
| `Allergy` | `` | select-one | Contrast allergy | Cardiac Cath | no | No, Yes |
| `Anesthetist` | `` | select-one | Anesthetist | Operation Theater | no | -- Select Anesthetist --, محمد طه, عصام سليم, محمد دياب, د/ محمد ذكي, محمد طارق, د/ امال ع |
| `AppliedSearch` | `` | hidden | Donar ID | Blood Bank | no |  |
| `ApplyFilter` | `` | hidden | Distributed Bag; Request ID | Blood Bank | no |  |
| `AppointId` | `` | text | Optional Appointment ID | Operation Theater | no |  |
| `ArrivalDate` | `` | date | Arrival Date * | Emergency, OPD | no |  |
| `ArrivalTime` | `` | time | Arrival Time * | Emergency, OPD | no |  |
| `ArrivalType` | `` | select-one | Arrival Type * | Emergency | no | Walk-in, Ambulance, Inter-hospital Transfer |
| `Asa` | `` | select-one | ASA | Operation Theater | no | I, II, III, IV, V |
| `BackImage` | `hfNationalIdBack` | hidden | National ID * | Hemodialysis, OPD | no |  |
| `BedSid` | `BedSid` | hidden | Registration ID | Admission | no |  |
| `BedSid` | `` | select-one | Available Slot * | Emergency | no | Select available slot, ER_Triage_03 / ER_Triage (ER_Triage), ER_Triage_07 / ER_Triage (ER_ |
| `BillingProgram` | `ddlBillingProgram` | select-one | Billing Program * | OPD | no | نقدي, نقدي - أجنبي, تأمين صحي, نفقة الدولة, WHO |
| `BirthDate` | `` | date | Birth Date | Operation Theater | no |  |
| `CalDate` | `` | date |  | Cardiac Cath, Operation Theater | no |  |
| `CancelSid` | `` | hidden | National / Iqama ID | Operation Theater | no |  |
| `Category` | `` | select-one |  | Operation Theater | no | Services, Tests, x-Rays, Medications, Consumables |
| `CleaningRoomSid` | `` | hidden | Code | Operation Theater | no |  |
| `Complaint` | `` | select-one | Chief Complaint; Chief Complaint * | Emergency, OPD | no | Select Chief Complaint, Chest Pain, Abdominal Pain, Headache, Shortness of Breath, Fever,  |
| `ComplaintText` | `` | text | Complaint Description | Emergency | no | Brief description... |
| `ConsultationType` | `ddlConsultationType` | select-one | Consultation Type * | OPD | no | كشف عيادة مجاني, كشف عيادة نفقة, كشف عيادة إقتصادي |
| `ContrastLimit` | `` | text | Contrast limit | Cardiac Cath | no |  |
| `Creatinine` | `` | text | Creatinine | Cardiac Cath | no |  |
| `Csid` | `` | hidden | Blood Group; Request ID | Blood Bank | no |  |
| `DateOfBirth` | `txtDateOfBirth` | date | Date of Birth | Hemodialysis, OPD | no |  |
| `Day` | `` | date | Date; Date * | OPD | no |  |
| `Department` | `` | select-one | Department; Department * | OPD | no | Select Department, Cardiology Clinic - عيادة القلب, Dentistry Clinic - عيادة الأسنان, Derm |
| `Department` | `ddlDepartment` | select-one | Department * | OPD | no | Select Department, Cardiology Clinic - عيادة القلب, Dentistry Clinic - عيادة الأسنان, Derm |
| `Department` | `otDepartment` | select-one | Department | Operation Theater | no | -- Select Department --, Pharmacy, OPD, O.R, Labouratory, Radiology, ER, Inventory, Invent |
| `Diagnosis` | `` | textarea | Diagnosis | Operation Theater | no |  |
| `Dob` | `txtDateOfBirth` | date | Date of Birth | Emergency | no |  |
| `EditMode` | `` | hidden | Blood Group; Code; Donar ID; Machine ID; Request ID | Blood Bank, Hemodialysis, Operation Theater | no |  |
| `Egfr` | `` | text | eGFR | Cardiac Cath | no |  |
| `EmergencyMobile` | `` | text | Emergency Mobile; Emergency Mobile * | Emergency, Hemodialysis, OPD | no |  |
| `EmergencyName` | `` | text | Contact Name; Contact Name * | Emergency, Hemodialysis, OPD | no | Emergency Contact Name |
| `EmergencyPhone` | `` | text | Emergency Phone | Emergency, Hemodialysis, OPD | no |  |
| `EmergencyRelation` | `` | select-one | Relationship | Emergency, Hemodialysis, OPD | no | Select Relationship, Parent, Spouse, Sibling, Child, Friend, Other |
| `EndTime` | `txtEnd` | time | End | Cardiac Cath, Operation Theater | no |  |
| `ExtEditMode` | `` | hidden | Request ID | Blood Bank | no |  |
| `ExtSid` | `` | hidden | Request ID | Blood Bank | no |  |
| `Filter` | `` | select-one |  | Operation Theater | no | Waiting, Scheduled, Cancelled, All |
| `FilterBloodGroup` | `` | select-one | Blood Group | Blood Bank | no | All, A-, A+, AB+, AB-, B-, B+, O-, O+ |
| `FilterBloodType` | `` | select-one | Blood Type | Blood Bank | no | All, Full Blood / دم كامل, Component1 / كرات حمراء مجمعة, Component2 / كرات حمراء مجمعة مص |
| `FilterDate` | `` | date |  | Cardiac Cath, Operation Theater | no |  |
| `FirstName` | `txtFirstName` | text | First Name * | Emergency, Hemodialysis, OPD | no | First Name |
| `FromDate` | `FromDate` | date | Date: | InPatient | no |  |
| `FrontImage` | `hfNationalIdFront` | hidden | National ID * | Hemodialysis, OPD | no |  |
| `Gender` | `ddlGender` | select-one | Gender | Emergency, Hemodialysis, OPD | no | Select Gender, Male, Female |
| `GroupByRooms` | `` | hidden | Registration ID | Admission | no |  |
| `Hemoglobin` | `` | text | Hemoglobin | Cardiac Cath | no |  |
| `Hospital` | `hospital` | text | HOSPITAL ID | Login | yes | Enter hospital ID |
| `IdBack` | `hfNationalIdBack` | hidden | National ID * | Emergency | no |  |
| `IdFront` | `hfNationalIdFront` | hidden | National ID * | Emergency | no |  |
| `Indication` | `` | textarea | Indication | Cardiac Cath | no |  |
| `Inr` | `` | text | INR | Cardiac Cath | no |  |
| `IsolationRequired` | `` | hidden | Registration ID | Admission | no |  |
| `LastName` | `txtLastName` | text | Last Name * | Emergency, Hemodialysis, OPD | no | Last Name |
| `Laterality` | `` | select-one | Laterality | Operation Theater | no | N/A, Left, Right, Bilateral |
| `Level` | `svLevel` | hidden | Patient ID | Emergency | no |  |
| `LoadedPatientName` | `` | hidden | National ID * | Hemodialysis, OPD | no |  |
| `Locations` | `hdnLocations` | hidden | Injury details | Emergency | no |  |
| `MachineSid` | `` | hidden | Machine ID | Hemodialysis | no |  |
| `MaintenanceMachineSid` | `` | hidden | Machine ID | Hemodialysis | no |  |
| `Mechanism` | `hdnMechanism` | hidden | Injury description | Emergency | no |  |
| `Mobile` | `` | text | Mobile | Emergency, Hemodialysis, OPD, Operation Theater | no | Mobile Number |
| `Name` | `` | text | Patient Name | Operation Theater | no |  |
| `NationalId` | `txtNationalID` | text |  | Emergency, Hemodialysis, OPD | no | National ID |
| `NationalId` | `` | text | National / Iqama ID | OPD, Operation Theater | no |  |
| `Nationality` | `ddlNationality` | select-one | Nationality | Emergency | no | Egyptian, Other, Afghan, Albanian, Algerian, Andorran, Angolan, Antiguan, Argentine, Armen |
| `Nationality` | `` | select-one | Nationality | Hemodialysis, OPD | no | Egyptian, Other, Afghan, Albanian, Algerian, Andorran, Angolan, Antiguan, Argentine, Armen |
| `Notes` | `` | text | Notes | OPD, Operation Theater | no |  |
| `NurseName` | `` | select-one | Nurse | Cardiac Cath | no | Select nurse, يوسف عادل, اميرة شريف محمد, يسرية محمد ربيع, منة ياسر ربيع, ايمان احمد صقر,  |
| `OperatorName` | `` | select-one | Operator | Cardiac Cath | no | Select operator, د.كيرلس اشرف, د وائل خليفة, د احمد عبدالبار, د عبدالخالق محمد عبدالخالق,  |
| `PassportNo` | `` | text | Passport No | Emergency, Hemodialysis, OPD | no |  |
| `Password` | `pass` | password | PASSWORD | Login | yes | Enter password |
| `PatientCode` | `txtPatientID` | text | Patient ID | Emergency | no | Filled when found |
| `PatientFilter` | `PatientFilter` | hidden | Registration ID | Admission | no |  |
| `PatientId` | `` | text | Patient ID | Hemodialysis, OPD | no |  |
| `PatientName` | `` | text | Patient | OPD | no |  |
| `PatientName` | `cathPatientName` | hidden | Procedure (Product / Service) | Cardiac Cath | no |  |
| `PatientSearch` | `` | text |  | Cardiac Cath | no | National ID, MRN, or name |
| `PatientSid` | `` | hidden | Department; National / Iqama ID; National ID; National ID *; Patient ID; Procedu | Cardiac Cath, Emergency, Hemodialysis, OPD, Operation Theater | no |  |
| `Phone` | `` | text | Phone | Emergency, Hemodialysis, OPD | no | Phone Number |
| `PlannedDate` | `` | date | Planned Date | Cardiac Cath, Operation Theater | no |  |
| `PreferredDate` | `` | date | Preferred Date | Operation Theater | no |  |
| `Procedure` | `` | select-one | Procedure; Procedure (Product / Service) | Cardiac Cath, Operation Theater | no | -- Select Procedure -- |
| `RequestId` | `RequestId` | hidden | Registration ID | Admission | no |  |
| `ReservationId` | `ReservationId` | hidden | Registration ID | Admission | no |  |
| `ReturnFilter` | `` | select-one |  | Blood Bank | no | Pending only, All records |
| `Room` | `` | select-one | Cath lab; Room | Cardiac Cath, Operation Theater | no | -- Select Room --, Operating Ortho_1, Operating Ortho_2, Operating Room 3, Operating Room  |
| `RoomSid` | `` | hidden | Code | Cardiac Cath, Operation Theater | no |  |
| `Search` | `` | text |  | Operation Theater | no | Search... |
| `SearchText` | `` | text |  | Blood Bank | no | Search for... |
| `SelectedMachine` | `` | hidden | Machine ID | Hemodialysis | no |  |
| `SelectedPatientId` | `SelectedPatientId` | hidden | Registration ID | Admission | no |  |
| `SelectedRoom` | `` | hidden | Code | Operation Theater | no |  |
| `SelectedSid` | `` | hidden | Distributed Bag | Blood Bank | no |  |
| `Sex` | `` | select-one | Gender | Operation Theater | no | Male, Female |
| `` | `Show_Report` | submit |  | InPatient | no |  |
| `Sid` | `bbDonarSid` | hidden | Donar ID | Blood Bank | no |  |
| `SmartCaptchaChallengeToken` | `smartCaptchaChallengeToken` | hidden | I'm not a robot | Login | no |  |
| `SmartCaptchaPassToken` | `smartCaptchaPassToken` | hidden | I'm not a robot | Login | no |  |
| `StaffId` | `` | select-one | Registering Nurse/Staff * | Emergency | no | Select Staff, , , , أميرة مصطفى شلبى, احلام زين العابدين, احلام زين عابدين, احمد حسن ابراه |
| `StartTime` | `txtStart` | time | Start | Cardiac Cath, Operation Theater | no |  |
| `Surgeon` | `` | select-one | Surgeon | Operation Theater | no | -- Select Surgeon --, د.كيرلس اشرف, د وائل خليفة, د احمد عبدالبار, د عبدالخالق محمد عبدالخ |
| `TimeText` | `` | time | Time * | OPD | no |  |
| `Transport` | `` | select-one | Mode of Transport | Emergency | no | Select Transport, Private Car, Taxi, Ambulance, Public Transport, Walking |
| `Triage` | `` | select-one | Suggested ESI | Emergency | no | Leave for triage, ESI 1 - Resuscitation, ESI 2 - Emergency, ESI 3 - Urgent, ESI 4 - Semi-U |
| `Unknown` | `chkUnknown` | checkbox | Unknown/Not Egyptian | Emergency | no |  |
| `UnknownId` | `chkUnknownNationalId` | checkbox | Unknown/Not Egyptian | Hemodialysis, OPD | no |  |
| `Urgency` | `` | select-one | Urgency | Cardiac Cath, Operation Theater | no | Elective, Urgent, Emergency |
| `Username` | `uname` | text | USERNAME | Login | yes | Enter username |
| `ValidateSid` | `` | hidden | Request ID | Blood Bank | no |  |
| `VentilatorRequired` | `` | hidden | Registration ID | Admission | no |  |
| `Visit` | `` | hidden | Patient ID | Emergency | no |  |
| `VisitNo` | `cathVisitNo` | hidden | Procedure (Product / Service) | Cardiac Cath | no |  |
| `VisitSid` | `` | hidden | Department; Procedure (Product / Service) | Cardiac Cath, Operation Theater | no |  |
| `WithQty` | `chkWithQty` | checkbox | Only With Qty | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no |  |
| `__Invariant` | `` | hidden | Expected Stay (Days); In Date; In Time | Admission | no |  |
| `__RequestVerificationToken` | `` | hidden | Area; Area Type; Audit ID; Bank Group; Bank Group Name; Bank Name; Blood Group;  | Admission, Blood Bank, Burn Unit, CCU, Cardiac Cath, Cash & Banking, Cleaning, Clinical Insights, Emergency, Equipment, Hemodialysis, ICU, InPatient, Laboratory, Login, Medical Records, My Workspace, NICU, OPD, Operation Theater, Out-Patient, PICU, Pharmacy, Platform, Protocols, Quality, Radiology/PACS, Reception, Shared, Staff Management, Training | no |  |
| `accountId` | `` | select-one |  | Cash & Banking | no |  |
| `action` | `orderAction` | hidden | Patient; Patients List:; Search patient; Select Laboratory:; Select Patient; Sta | Laboratory, Pharmacy | no |  |
| `action` | `` | select-one | Action | Medical Records | no | All actions, ROI Create, ROI Complete, ROI Print, Patient Open, Chart Open, Medical Record |
| `aid` | `doctAid` | hidden | Procedure Room | Out-Patient | no |  |
| `air` | `` | select-one | Air detector | Hemodialysis | no | Low, Medium, High |
| `alarmDelay` | `` | number | Pressure delay (seconds) | Hemodialysis | no |  |
| `alertsOnly` | `` | checkbox | Show only equipment with alerts | Equipment | no |  |
| `approved` | `` | select-one | Approved by | Emergency, ICU, InPatient, NICU | no | Select, Select Doctor, د.كيرلس اشرف, د وائل خليفة, د احمد عبدالبار, د عبدالخالق محمد عبدال |
| `` | `arKeep` | hidden |  | Cash & Banking | no |  |
| `areaFilter` | `` | hidden | Area; Area Type; No Data... | Cleaning | no |  |
| `areaType` | `` | select-one | Area Type | Cleaning | no | --- All Types ---, Bathroom, Clinical Beds, Common Area, Common Areas, ICU Room, Laborator |
| `assignPatient` | `` | hidden | Equipment Type: | Equipment | no |  |
| `assignPatientText` | `` | hidden | Equipment Type: | Equipment | no |  |
| `autoQc` | `` | checkbox | Automatic QC | Hemodialysis | no |  |
| `back` | `` | hidden | Document Type | Admission | no |  |
| `bank` | `bsBank` | select-one | Bank Name | Cash & Banking | no |  |
| `` | `bankKeep` | hidden | Bank Group | Cash & Banking | no |  |
| `batch` | `` | select-one | Batch | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no |  |
| `` | `bgKeep` | hidden | Bank Group Name | Cash & Banking | no |  |
| `billing` | `` | select-one | Billing Program | Out-Patient, Reception | no | نقدي, نقدي - أجنبي, تأمين صحي, نفقة الدولة, WHO |
| `billing` | `billing` | select-one | Billing Program | Pharmacy | no | , نقدي, نقدي - أجنبي, تأمين صحي, نفقة الدولة, WHO |
| `billing` | `itemBilling` | hidden | Select Patient; Treatment Type | Pharmacy | no |  |
| `bloodFlow` | `` | number | Blood flow (mL/min) | Hemodialysis | no |  |
| `calibration` | `` | number | Calibration | Hemodialysis | no |  |
| `cat` | `prCat` | hidden |  | Protocols | no |  |
| `category` | `` | select-one | Category; Items; Items Category | Blood Bank, Cardiac Cath, Cleaning, Hemodialysis, OPD, Operation Theater, Out-Patient, Pharmacy, Reception | no | Items for Services, Items for Medications |
| `categoryFilter` | `` | hidden | Area; Area Type; No Data... | Cleaning | no |  |
| `closeKey` | `closeKey` | hidden |  | Reception | no |  |
| `command` | `receptCommand` | hidden | Area; Area Type; Audit ID; Bank Group; Bank Group Name; Bank Name; Blood Group;  | Blood Bank, Cardiac Cath, Cash & Banking, Cleaning, Equipment, Hemodialysis, Medical Records, OPD, Operation Theater, Out-Patient, Pharmacy, Quality, Radiology/PACS, Reception, Staff Management | no |  |
| `confirmPassword` | `` | password | Confirm New Password | Shared | no |  |
| `confirmed` | `` | select-one |  | Reception | no | Not Confirmed, Confirmed |
| `csid` | `` | hidden | Equipment Type: | Equipment | no |  |
| `currentPassword` | `` | password | Current Password | Shared | no |  |
| `` | `current_page` | number |  | Cash & Banking, Laboratory, OPD, Reception | no |  |
| `date` | `` | date | Date | Pharmacy | no |  |
| `dateFrom` | `` | date |  | Radiology/PACS | no | From Date |
| `dateRange` | `` | select-one | Date Range: | Radiology/PACS | no | Today, Last 7 Days, Last 30 Days, Last 90 Days |
| `dateTo` | `` | date |  | Radiology/PACS | no | To Date |
| `day` | `` | date | Date; Date: | OPD, Reception, Staff Management | no |  |
| `department` | `` | select-one | Department; Department: | OPD, Reception, Staff Management | no | All departments, Cardiology Clinic - عيادة القلب, Dentistry Clinic - عيادة الأسنان, Dermat |
| `department` | `` | hidden | Starting: | Staff Management | no |  |
| `dialysateFlow` | `` | number | Dialysate flow (mL/min) | Hemodialysis | no |  |
| `discAmt` | `` | number | Discount Amount | Reception | no |  |
| `discPer` | `` | number | % Discount | Reception | no |  |
| `discountAmount` | `` | number | Discount Amount | Out-Patient, Pharmacy | no |  |
| `discountPer` | `` | number | % Discount | Out-Patient, Pharmacy | no |  |
| `disinfection` | `` | number | Disinfection | Hemodialysis | no |  |
| `docSid` | `docSid` | hidden | Document Type | Admission | no |  |
| `dose` | `` | number | Drug Dose | Pharmacy, Reception | no |  |
| `drugDose` | `` | text | Drug Dose | Out-Patient | no |  |
| `duration` | `` | text | Duration; Duration (minutes) | Hemodialysis, Out-Patient, Pharmacy, Reception | no |  |
| `editMode` | `docEditMode` | hidden | Area; Area Type; Document Type; Employee Name; Equipment Name; Equipment Type:;  | Admission, Cleaning, Equipment | no |  |
| `electrical` | `` | number | Electrical safety | Hemodialysis | no |  |
| `end` | `txtenddate` | date | End Date | Reception | no |  |
| `endDate` | `` | date | To Date | Cash & Banking | no |  |
| `filter` | `` | hidden |  | Radiology/PACS | no |  |
| `filter` | `` | number | Filter change | Hemodialysis | no |  |
| `filterTaskType` | `` | select-one | Task Type | Cleaning | no | --- All Types ---, Daily Cleaning, Terminal Cleaning, Deep Cleaning, Bathroom Cleaning, Fl |
| `find` | `` | text | Select Patient | Pharmacy | no | Search for... |
| `` | `find_page` | text |  | Cash & Banking, Laboratory, OPD, Reception | no |  |
| `first` | `` | select-one | First patient | Emergency, ICU, InPatient, NICU | no | Select, None, 169976 - وعد محمد عبد الفتاح عبد الرحمن - S_410_002, 179049 - محمد رضا علي ع |
| `freq` | `` | number | Frequency | Reception | no |  |
| `frequency` | `` | text | Frequency | Out-Patient, Pharmacy | no |  |
| `from` | `` | date | From; From Date; From Date:; Starting: | Burn Unit, Cardiac Cath, Clinical Insights, InPatient, Laboratory, Medical Records, NICU, OPD, Operation Theater, PICU, Reception, Staff Management | no |  |
| `from` | `` | hidden | From | Clinical Insights | no |  |
| `fromDate` | `` | date | From; From Date; From: | Cleaning, Hemodialysis | no |  |
| `fromWarehouse` | `` | select-one | Request From Warehouse; Return To Warehouse | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no | Main Warehouse, Clinics, ICU Ward, NICU Ward, General Ward, PICU Ward, CCU Ward, SergicalI |
| `groupName` | `` | text |  | Cash & Banking | no |  |
| `grouping` | `` | checkbox | Group By Date | Cash & Banking | no |  |
| `` | `hdnLockedPatient` | hidden | Patient | Emergency | no |  |
| `heparinBolus` | `` | number | Heparin bolus (IU) | Hemodialysis | no |  |
| `heparinMaintenance` | `` | number | Heparin maintenance (IU/h) | Hemodialysis | no |  |
| `id` | `vacId` | hidden | Doctor Name | Out-Patient | no |  |
| `ids` | `taskIds` | hidden |  | Pharmacy | no |  |
| `interval` | `txtInterval` | hidden | Selected Patient: | Reception | no |  |
| `` | `invKeep` | hidden | Request Warehouse; Return Warehouse | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no |  |
| `item` | `` | select-one | Items | Out-Patient | no | BONE CEMENT 40G with Antibiotic (Brand name) CMW (Producing company) J&J (Origin) UK, BONE |
| `key` | `labKey` | hidden | Patient; Search patient; Select Laboratory:; Status; Test Category | Laboratory | no |  |
| `keys` | `labKeys` | hidden | Patient; Search patient; Select Laboratory:; Status; Test Category | Laboratory | no |  |
| `kind` | `posKind` | select-one | Treatment Type | Pharmacy | no | Medications, Tests, x-Rays |
| `lab` | `` | select-one | Select Laboratory: | Laboratory | no | inpatient_lab, ER_lab, ICU_ABG, Outpatient |
| `leak` | `` | select-one | Blood leak | Hemodialysis | no | Low, Medium, High |
| `line` | `reqLine` | hidden | Request Warehouse; Select Patient | Out-Patient, Pharmacy | no |  |
| `lineIndex` | `lineIndex` | hidden | Order Number | Cleaning | no |  |
| `lineKey` | `lineKey` | hidden | Request Warehouse; Select Patient | Reception | no |  |
| `loc` | `punchLoc` | hidden | Notes | Platform | no |  |
| `locationFilter` | `` | select-one | Location: | Equipment | no | All Locations, Female [Ward 1], ICU 1, Emergency Main Campus, W00004, Out-Patient, NICU 1, |
| `lockBank` | `` | hidden | Bank Name | Cash & Banking | no |  |
| `logParameters` | `` | checkbox | Log machine parameters | Hemodialysis | no |  |
| `machine` | `` | select-one | Machine: | Hemodialysis | no | All Machines, HD-001, HD-002, HD-003, HD-004, HD-005 |
| `maxBp` | `` | number | Max blood pressure | Hemodialysis | no |  |
| `maxHr` | `` | number | Max heart rate | Hemodialysis | no |  |
| `maxWeight` | `` | number | Max weight loss (kg) | Hemodialysis | no |  |
| `minBp` | `` | number | Min blood pressure | Hemodialysis | no |  |
| `minHr` | `` | number | Min heart rate | Hemodialysis | no |  |
| `mobno` | `receptMobile` | text |  | Reception | no | Mobile No. |
| `modality` | `` | select-one | Modality: | Radiology/PACS | no | All Modalities, CT Scanner, MRI Machine, X-Ray, Ultrasound, Nuclear Medicine |
| `modalitySid` | `` | hidden |  | Radiology/PACS | no |  |
| `nationalityText` | `smNatText` | hidden | Staff ID | Staff Management | no |  |
| `newPassword` | `` | password | New Password | Shared | no |  |
| `nid` | `` | text |  | Medical Records | no | National ID |
| `notes` | `` | text | Notes | Emergency, ICU, InPatient, Medical Records, NICU, Out-Patient, Pharmacy, Reception | no |  |
| `or` | `` | hidden | Provider | Reception | no |  |
| `patient` | `` | select-one | Patient; Patient:; Patients List: | Hemodialysis, InPatient, Pharmacy | no | All patients, ابراهيم عبد النبى ابراهيم احمد, اثار عاطف محمد حسن, احمد اكرم محمد, احمد عبد |
| `patient` | `duePatient` | hidden | Select Patient; Treatment Type | Emergency, Laboratory, Pharmacy | no |  |
| `patient` | `txtPatientFilter` | text | Patients | Reception | no |  |
| `patientKey` | `patientKey` | hidden | Select Patient; Selected Patient: | Reception | no |  |
| `patientid` | `receptPatientId` | text |  | Reception | no | Patient ID |
| `payKey` | `opdPayKey` | hidden | Department | OPD, Reception | no |  |
| `pharmacy` | `` | select-one | Pharmacy | Pharmacy | no | Default Pharmacy, kidney, Outpatient, صيدلية اسنان خارجي, صيدلية الاستقبال, صيدلية الاقتصا |
| `photo` | `` | file |  | Shared | no |  |
| `photo` | `punchPhoto` | hidden | Notes | Platform | no |  |
| `pid` | `` | hidden | Document Type | Admission | no |  |
| `posKey` | `posKey` | hidden |  | Reception | no |  |
| `post` | `` | text |  | My Workspace | no | Write a message |
| `preventive` | `` | number | Preventive | Hemodialysis | no |  |
| `price` | `` | number | Price | Out-Patient, Reception | no |  |
| `price` | `price` | number | Price | Pharmacy | no |  |
| `printIds` | `smStaffIds` | hidden | Staff ID | Staff Management | no |  |
| `priority` | `` | select-one | Priority | Emergency, ICU, InPatient, NICU | no | Routine, Urgent, Emergency |
| `product` | `product` | hidden |  | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no |  |
| `product` | `product` | select-one | Service Name | Pharmacy | no | , SmofKabiven Peripheral (1300 Kcal/1904ml)], Smofkabiven Peripheral (800 Kcal/1206ml), Ut |
| `product` | `` | select-one | Items; Service Name | Reception | no | BONE CEMENT 40G with Antibiotic (Brand name) CMW (Producing company) J&J (Origin) UK, BONE |
| `` | `product_search` | text |  | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no | Search... |
| `product_text` | `product_text` | hidden |  | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Pharmacy | no |  |
| `provider` | `` | select-one | Doctor Name; Provider; Providers | Out-Patient, Reception | no | د.كيرلس اشرف, د وائل خليفة, د احمد عبدالبار, د عبدالخالق محمد عبدالخالق, د عبدالمقصود مجدي |
| `provider` | `ddlProvider` | select-one |  | Out-Patient | no | د.كيرلس اشرف, د وائل خليفة, د احمد عبدالبار, د عبدالخالق محمد عبدالخالق, د عبدالمقصود مجدي |
| `provider` | `` | hidden | Procedure Room | Out-Patient | no |  |
| `purpose` | `` | textarea | Purpose * | Medical Records | no |  |
| `q` | `` | text | From; Search | Admission, Clinical Insights, InPatient, Protocols | no | Name, file number, or patient id; Patien |
| `qcFrequency` | `` | number | QC frequency (sessions) | Hemodialysis | no |  |
| `` | `qmFrom` | date | From | Emergency | no |  |
| `` | `qmTo` | date | To | Emergency | no |  |
| `qsid` | `smQsid` | hidden | Starting: | Staff Management | no |  |
| `qty` | `` | number | Quantity | Reception | no |  |
| `quantity` | `` | number | Quantity | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Out-Patient, Pharmacy | no |  |
| `quantity` | `` | hidden |  | Pharmacy | no |  |
| `queueKey` | `opdQueueKey` | hidden | Department | OPD | no |  |
| `reason` | `` | select-one | Reason | Emergency, ICU, InPatient, NICU | no | Treatment Requirements, Infection Control, Patient Request, Bed Shortage, Other |
| `relation` | `` | text | Relation to Patient | Medical Records | no | Self, Parent, Attorney... |
| `remoteAlarms` | `` | checkbox | Enable remote alarms | Hemodialysis | no |  |
| `reportSid` | `pacsReportSid` | hidden | Date Range: | Radiology/PACS | no |  |
| `requestId` | `` | text | Request ID: | Medical Records | no |  |
| `requested` | `` | select-one | Requested by | Emergency, ICU, InPatient, NICU | no | Select, Select Staff, , , , أميرة مصطفى شلبى, احلام زين العابدين, احلام زين عابدين, احمد ح |
| `requestor` | `` | text | Requestor Name * | Medical Records | no |  |
| `role` | `` | select-one | Staff Role: | Staff Management | no | All Roles, Nurse, Doctor, Head, Supervisor, Consultants, Specialist, Residents, Respirator |
| `roleText` | `smRoleText` | hidden | Staff ID | Staff Management | no |  |
| `routine` | `` | number | Routine | Hemodialysis | no |  |
| `rowKey` | `rowKey` | hidden | Doctor Name; Provider; Select Patient | Reception | no |  |
| `sampling` | `` | select-one | Sampling | Hemodialysis | no | Daily, Weekly |
| `screen` | `dueScreen` | hidden |  | Emergency | no |  |
| `search` | `` | text | Search | Hemodialysis, Medical Records, Pharmacy | no | Name, patient ID, visit #; National ID / |
| `search` | `` | hidden | Department ID; Job Position; Shift Type | Staff Management | no |  |
| `searchtext` | `` | text | Select Patient | Out-Patient, Reception | no | Search for...; Search patient, doctor, c |
| `searchtext` | `receptSearch` | text |  | Reception | no | Search for... |
| `second` | `` | select-one | Second patient | Emergency, ICU, InPatient, NICU | no | Select, None, 169976 - وعد محمد عبد الفتاح عبد الرحمن - S_410_002, 179049 - محمد رضا علي ع |
| `seedDose` | `seedDose` | hidden | Patients List: | Pharmacy | no |  |
| `seedFrequency` | `seedFrequency` | hidden | Patients List: | Pharmacy | no |  |
| `seedMedicine` | `seedMedicine` | hidden | Patients List: | Pharmacy | no |  |
| `seedProduct` | `seedProduct` | hidden | Patients List: | Pharmacy | no |  |
| `selecctedtime` | `selecctedtime` | hidden | Selected Patient: | Reception | no |  |
| `service` | `` | select-one | Service Name | Out-Patient | no | Freeflix bag (1904ml) "3 in 1 Chamber bag", Freeflix bag (1206ml) "3 in 1 Chamber bag", Fl |
| `showcal` | `` | hidden | Provider | Reception | no |  |
| `sid` | `patientSid` | hidden | Area; Area Type; Audit ID; Bank Group; Bank Group Name; Bank Name; Blood Group;  | Admission, Blood Bank, CCU, Cardiac Cath, Cash & Banking, Cleaning, Emergency, Equipment, Hemodialysis, ICU, InPatient, Medical Records, My Workspace, NICU, OPD, Operation Theater, Out-Patient, Pharmacy, Quality, Radiology/PACS, Staff Management | no |  |
| `sid` | `ddlFormType` | select-one | Select Form | Admission | no | -- Select Form --, إقرار الموافقة على إجراء عملية جراحية, أقرار الموافقة على التخدير, أقرا |
| `silence` | `` | number | Auto silence (minutes) | Hemodialysis | no |  |
| `` | `smAttKeep` | hidden | Date: | Staff Management | no |  |
| `` | `smDailyKeep` | hidden | Starting: | Staff Management | no |  |
| `` | `smDeptKeep` | hidden | Department ID | Staff Management | no |  |
| `` | `smProvKeep` | hidden | Employee | Staff Management | no |  |
| `` | `smRoleKeep` | hidden | Job Position | Staff Management | no |  |
| `` | `smShiftKeep` | hidden | Shift Type | Staff Management | no |  |
| `` | `smStaffKeep` | hidden | Staff ID | Staff Management | no |  |
| `` | `smartCaptchaSessionToken` | hidden | I'm not a robot | Login | no |  |
| `staffId` | `` | select-one | Staff Member | Cleaning | no | Mohamed, System Unassigned |
| `start` | `txtstartdate` | date | Start Date | Reception | no |  |
| `startDate` | `` | date | From Date | Cash & Banking | no |  |
| `status` | `` | select-one | Status; Status: | Hemodialysis, Radiology/PACS, Staff Management | no | All Status, Completed, In Progress, Scheduled |
| `status` | `` | hidden | Class | Quality | no |  |
| `statusFilter` | `` | select-one | Status: | Equipment, Radiology/PACS | no | All Reports, Draft, Preliminary, Final |
| `studySid` | `pacsStudySid` | hidden | Date Range: | Radiology/PACS | no |  |
| `tab` | `bankTab` | hidden | Bank Group | Cash & Banking | no |  |
| `target` | `obsPage` | hidden |  | Emergency | no |  |
| `temp` | `` | number | Temperature threshold (°C) | Hemodialysis | no |  |
| `to` | `` | date | Ending:; From; To; To Date; To Date: | Burn Unit, Cardiac Cath, Clinical Insights, InPatient, Laboratory, Medical Records, NICU, OPD, Operation Theater, PICU, Reception, Staff Management | no |  |
| `to` | `` | hidden | From | Clinical Insights | no |  |
| `toDate` | `` | date | To; To Date; To: | Cleaning, Hemodialysis | no |  |
| `todayKey` | `todayKey` | hidden |  | Reception | no |  |
| `treatment` | `` | select-one | Treatment Type | Out-Patient, Reception | no | Medications, Tests, x-Rays |
| `trends` | `` | checkbox | Trend analysis | Hemodialysis | no |  |
| `txtDateFilter` | `` | date |  | Out-Patient | no |  |
| `txtDateFilter` | `` | hidden | Procedure Room | Out-Patient | no |  |
| `txtDateFilter2` | `` | date |  | Out-Patient | no |  |
| `txtDateFilter2` | `` | hidden | Procedure Room | Out-Patient | no |  |
| `txtenddate` | `txtenddate` | date | End Date | Out-Patient | no |  |
| `` | `txtfind` | text |  | Cash & Banking, Laboratory, OPD, Reception | no |  |
| `txtstartdate` | `txtstartdate` | date | Start Date | Out-Patient | no |  |
| `typeFilter` | `` | select-one | Equipment Type: | Equipment | no | All Types, Ventilators, Patient Monitors, Infusion Pumps, Defibrillators, ECMO Machines, D |
| `typeFilter` | `` | hidden | Area; Area Type; No Data... | Cleaning | no |  |
| `unit` | `` | select-one | Unit | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Out-Patient, Pharmacy, Reception | no | 1 Item |
| `visit` | `dueVisit` | hidden |  | Emergency | no |  |
| `ward` | `` | select-one |  | Admission, Burn Unit, CCU, Emergency, ICU, InPatient, NICU, PICU | no | ---- Select Wards ----, Female [Ward 1], ICU 1, W00004, Out-Patient, NICU 1, PICU 1, CCU01 |
| `warehouse` | `` | select-one | Request Warehouse; Return Warehouse; Warehouse | Blood Bank, Cardiac Cath, Hemodialysis, OPD, Operation Theater, Out-Patient, Pharmacy, Reception | no | Clinics, ICU Ward, NICU Ward, General Ward, PICU Ward, CCU Ward, SergicalICU Ward, BurnUni |
| `week` | `` | date | Starting: | Staff Management | no |  |
| `week` | `` | hidden | Starting: | Staff Management | no |  |
| `year` | `cfYear` | select-one | Year: | Cash & Banking | no |  |
| `year` | `cffYear` | select-one | Year: | Cash & Banking | no |  |
| `year` | `cfsYear` | select-one | Year: | Cash & Banking | no |  |
| `year` | `isYear` | select-one | Year: | Cash & Banking | no |  |
| `year` | `ratioYear` | select-one | Year: | Cash & Banking | no |  |
| `yearText` | `cfYearText` | hidden | Year: | Cash & Banking | no |  |

## 2. Table columns per module

Union of all `<th>` headers seen per module, with the pages that exposed them.

### Admission

| Column | Seen on |
|---|---|
| Admission Date | /inpatient/inpatientlist |
| Admission ID | /inpatient/inpatientlist |
| Admission Time | /inpatient/inpatientlist |
| Admission Type | /inpatient/inpatientlist |
| Age | /inpatient/newadmission |
| Bed ID | /inpatient/inpatientlist |
| Billing | /inpatient/inpatientlist |
| BirthDate | /inpatient/newadmission |
| Department | /inpatient/inpatientlist, /inpatient/pendingadmissions |
| Description | /inpatient/dashboard |
| Doctor | /inpatient/inpatientlist, /inpatient/pendingadmissions |
| Due Date | /inpatient/dashboard |
| En Name | /inpatient/newadmission, /inpatient/patients |
| Mobile | /inpatient/newadmission, /inpatient/patients |
| National ID | /inpatient/newadmission, /inpatient/patients |
| Nationality | /inpatient/newadmission, /inpatient/patients |
| Notes | /inpatient/pendingadmissions |
| Patient # | /inpatient/pendingadmissions |
| Patient ID | /inpatient/newadmission |
| Patient ID (MRN) | /inpatient/inpatientlist, /inpatient/patients |
| Patient Name | /inpatient/inpatientlist, /inpatient/newadmission, /inpatient/patients (+1) |
| Priority | /inpatient/dashboard, /inpatient/pendingadmissions |
| Reason | /inpatient/pendingadmissions |
| Request Date | /inpatient/pendingadmissions |
| Status | /inpatient/pendingadmissions |
| Task Type | /inpatient/dashboard |
| Type | /inpatient/pendingadmissions |

### Blood Bank

| Column | Seen on |
|---|---|
| # of Bags | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Accepted / Rejected By | /bloodbank/returnitems |
| Action Notes | /bloodbank/brequestsreturned |
| Address | /bloodbank/donars |
| Approved By | /bloodbank/requestitems |
| B. Group | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Bag ID | /bloodbank/brequestsreturned, /bloodbank/stock |
| Barcode | /bloodbank/brequestsreturned, /bloodbank/stock |
| Batch | /bloodbank/returnitems |
| Billing Program | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal (+1) |
| Blood Group | /bloodbank/donars, /bloodbank/donations, /bloodbank/stock |
| Blood Pressure | /bloodbank/donations |
| Blood Sugar | /bloodbank/donations |
| Blood Type | /bloodbank/stock |
| Camp ID | /bloodbank/donations |
| Cell No. | /bloodbank/donations, /bloodbank/stock |
| City | /bloodbank/donars |
| Contact | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal (+1) |
| Date | /bloodbank/requestitems, /bloodbank/returnitems |
| Date Of Birth | /bloodbank/donars |
| Decision Date | /bloodbank/returnitems |
| Department | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal (+1) |
| Disease Detected | /bloodbank/diseaserec |
| Distribution Date | /bloodbank/brequestsdone |
| Doctor | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Donar ID | /bloodbank/donars, /bloodbank/donations |
| Donar Name | /bloodbank/donars |
| Donation Date | /bloodbank/donations, /bloodbank/stock |
| Donation For (Patient Name) | /bloodbank/donars |
| Donation ID | /bloodbank/diseaserec |
| Email | /bloodbank/donars |
| EmployeeID | /bloodbank/donations |
| Expire Date | /bloodbank/stock |
| External Request Date | /bloodbank/brequestsexternal |
| From Warehouse | /bloodbank/requestitems |
| Gender | /bloodbank/donars |
| Group Validated | /bloodbank/brequests, /bloodbank/brequestsdone |
| Haemoglobin | /bloodbank/donations |
| Hospital ID | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Is Valid | /bloodbank/donations |
| Life Time | /bloodbank/stock |
| National ID | /bloodbank/donars |
| Notes | /bloodbank/donations, /bloodbank/stock |
| Patient | /bloodbank/brequestsreturned |
| Patient ID | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Patient Name | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Priority | /bloodbank/brequests, /bloodbank/brequestsdone |
| Processed | /bloodbank/brequestsreturned |
| Processed By | /bloodbank/brequestsreturned |
| Product Name | /bloodbank/requestitems, /bloodbank/returnitems |
| Pulse | /bloodbank/donations |
| Quantity | /bloodbank/requestitems, /bloodbank/returnitems |
| R. Type | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Registered | /bloodbank/brequestsreturned |
| Registered By | /bloodbank/brequestsreturned |
| Request Date | /bloodbank/brequests, /bloodbank/brequestsdone |
| Request ID | /bloodbank/brequestsreturned |
| Request Type | /bloodbank/brequests, /bloodbank/brequestsexternal |
| Requester | /bloodbank/requestitems, /bloodbank/returnitems |
| Requester Name | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Required Date | /bloodbank/brequests, /bloodbank/brequestsdone, /bloodbank/brequestsexternal |
| Return Reason | /bloodbank/brequestsreturned |
| Sent By | /bloodbank/brequestsexternal |
| Sent Contact | /bloodbank/brequestsexternal |
| Sent Date | /bloodbank/brequestsexternal |
| Shelf No. | /bloodbank/donations, /bloodbank/stock |
| Source | /bloodbank/brequestsreturned |
| Status | /bloodbank/brequestsreturned, /bloodbank/donations, /bloodbank/requestitems (+1) |
| Storage ID | /bloodbank/stock |
| Test Date | /bloodbank/diseaserec, /bloodbank/donations |
| Test Results | /bloodbank/donations |
| To Warehouse | /bloodbank/returnitems |
| Unit | /bloodbank/requestitems, /bloodbank/returnitems |
| Warehouse | /bloodbank/requestitems, /bloodbank/returnitems |

### Burn Unit

| Column | Seen on |
|---|---|
| Acknowledged By | /burnunit/alerts, /burnunit/monitoring |
| Acknowledged Date | /burnunit/alerts |
| Admission Date | /burnunit/dashboard, /burnunit/patientlist |
| Admission ID | /burnunit/dashboard, /burnunit/patientlist |
| Admission Time | /burnunit/dashboard, /burnunit/patientlist |
| Alert | /burnunit/dashboard |
| Alert Level | /burnunit/alerts, /burnunit/monitoring |
| Alert Time | /burnunit/alerts, /burnunit/monitoring |
| Alert Type | /burnunit/alerts, /burnunit/monitoring |
| Bed | /burnunit/dashboard |
| Bed ID | /burnunit/dashboard, /burnunit/patientlist |
| Bed Number | /burnunit/alerts, /burnunit/monitoring |
| Department | /burnunit/dashboard, /burnunit/patientlist |
| Doctor | /burnunit/dashboard, /burnunit/patientlist |
| Doctor Instruction | /burnunit/dashboard |
| Dosage | /burnunit/dashboard |
| Due Date/Time | /burnunit/dashboard |
| Duration | /burnunit/dashboard |
| End Date | /burnunit/dashboard |
| Frequency | /burnunit/dashboard |
| Is Escalated | /burnunit/alerts |
| Length of Stay | /burnunit/dashboard, /burnunit/patientlist |
| Medicine | /burnunit/dashboard |
| Message | /burnunit/alerts, /burnunit/dashboard, /burnunit/monitoring |
| Patient | /burnunit/dashboard |
| Patient Name | /burnunit/alerts, /burnunit/dashboard, /burnunit/monitoring (+1) |
| Pharmacist Instruction | /burnunit/dashboard |
| Priority | /burnunit/dashboard |
| Resolved By | /burnunit/alerts |
| Route | /burnunit/dashboard |
| Severity | /burnunit/dashboard, /burnunit/patientlist |
| Start Date | /burnunit/dashboard |
| Status | /burnunit/alerts, /burnunit/monitoring |
| Time | /burnunit/dashboard |

### CCU

| Column | Seen on |
|---|---|
| Acknowledged By | /ccu/alerts, /ccu/monitoring |
| Acknowledged Date | /ccu/alerts |
| Admission Date | /ccu/dashboard, /ccu/patientlist |
| Admission ID | /ccu/dashboard, /ccu/patientlist |
| Admission Time | /ccu/dashboard, /ccu/patientlist |
| Alert | /ccu/dashboard |
| Alert Level | /ccu/alerts, /ccu/monitoring |
| Alert Time | /ccu/alerts, /ccu/monitoring |
| Alert Type | /ccu/alerts, /ccu/monitoring |
| Bed | /ccu/dashboard |
| Bed ID | /ccu/dashboard, /ccu/patientlist |
| Bed Number | /ccu/alerts, /ccu/monitoring |
| Cause of Death | /ccu/mortality |
| Date of Death | /ccu/mortality |
| Department | /ccu/dashboard, /ccu/patientlist |
| Doctor | /ccu/dashboard, /ccu/patientlist |
| Doctor Instruction | /ccu/dashboard |
| Dosage | /ccu/dashboard |
| Due Date/Time | /ccu/dashboard |
| Duration | /ccu/dashboard |
| End Date | /ccu/dashboard |
| Frequency | /ccu/dashboard |
| Is Escalated | /ccu/alerts |
| Length of Stay | /ccu/dashboard, /ccu/patientlist |
| Medicine | /ccu/dashboard |
| Message | /ccu/alerts, /ccu/dashboard, /ccu/monitoring |
| Notes | /ccu/mortality |
| Patient | /ccu/dashboard |
| Patient Name | /ccu/alerts, /ccu/dashboard, /ccu/monitoring (+2) |
| Pharmacist Instruction | /ccu/dashboard |
| Priority | /ccu/dashboard |
| Recorded Date | /ccu/mortality |
| Resolved By | /ccu/alerts |
| Route | /ccu/dashboard |
| Severity | /ccu/dashboard, /ccu/patientlist |
| Start Date | /ccu/dashboard |
| Status | /ccu/alerts, /ccu/monitoring |
| Time | /ccu/dashboard |
| Time of Death | /ccu/mortality |

### Cardiac Cath

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /cath/returnitems |
| Approved By | /cath/requestitems |
| Batch | /cath/returnitems |
| Case # | /cath/caselist, /cath/dashboard, /cath/schedule (+1) |
| Code | /cath/rooms |
| Contrast ml | /cath/reports |
| Date | /cath/requestitems, /cath/returnitems |
| Decision Date | /cath/returnitems |
| From Warehouse | /cath/requestitems |
| Lab | /cath/caselist, /cath/dashboard, /cath/reports (+2) |
| MRN | /cath/caselist, /cath/dashboard, /cath/schedule (+1) |
| Name | /cath/rooms |
| Notes | /cath/rooms |
| Patient | /cath/caselist, /cath/dashboard, /cath/reports (+2) |
| Procedure | /cath/caselist, /cath/dashboard, /cath/reports (+2) |
| Product Name | /cath/requestitems, /cath/returnitems |
| Quantity | /cath/requestitems, /cath/returnitems |
| Requester | /cath/requestitems, /cath/returnitems |
| Stage | /cath/caselist, /cath/dashboard, /cath/reports (+2) |
| Start | /cath/caselist, /cath/dashboard, /cath/reports (+2) |
| Status | /cath/requestitems, /cath/returnitems, /cath/rooms |
| To Warehouse | /cath/returnitems |
| Unit | /cath/requestitems, /cath/returnitems |
| Urgency | /cath/caselist, /cath/dashboard, /cath/schedule (+1) |
| Warehouse | /cath/requestitems, /cath/returnitems |

### Cash & Banking

| Column | Seen on |
|---|---|
| Bank Group Account | /banking/bankgroup |
| Bank Group Name | /banking/bankgroup |
| Description | /banking/ratio |
| Financial Ratio | /banking/ratio |
| Value | /banking/ratio |

### Cleaning

| Column | Seen on |
|---|---|
| Actions | /cleaning/createorder |
| Area | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Area Type | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Assigned Staff | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+6) |
| Available Stock | /cleaning/createorder |
| Bed | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Category | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+5) |
| Completed By | /cleaning/taskshistory |
| Contact | /cleaning/staff |
| Created | /cleaning/createorder |
| Created By | /cleaning/createorder |
| Current Stock | /cleaning/stocklevels, /cleaning/supplies |
| Date | /cleaning/createorder, /cleaning/taskshistory |
| Department | /cleaning/createorder |
| Duration (min) | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Employee ID | /cleaning/staff |
| Employee Name | /cleaning/staff |
| End Time | /cleaning/taskshistory |
| Equipment | /cleaning/dashboard |
| Equipment Name | /cleaning/equipment, /cleaning/stocklevels |
| Expected | /cleaning/createorder |
| Frequency | /cleaning/rooms |
| ID | /cleaning/createorder |
| Item Name | /cleaning/createorder |
| Items | /cleaning/createorder |
| Location | /cleaning/equipment, /cleaning/rooms, /cleaning/stocklevels |
| Maintenance Status | /cleaning/stocklevels |
| Manufacturer | /cleaning/equipment |
| Min Stock | /cleaning/stocklevels, /cleaning/supplies |
| Model | /cleaning/equipment |
| Next Maintenance | /cleaning/dashboard, /cleaning/stocklevels |
| Operational | /cleaning/dashboard, /cleaning/stocklevels |
| Position | /cleaning/staff |
| Priority | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/createorder (+5) |
| Quality Score | /cleaning/taskshistory |
| Quantity | /cleaning/createorder |
| Quantity to Add | /cleaning/createorder |
| Reorder Point | /cleaning/stocklevels, /cleaning/supplies |
| Requisition # | /cleaning/createorder |
| Room | /cleaning/dashboard |
| Room / Area | /cleaning/rooms |
| Room SID | /cleaning/rooms |
| SLA Deadline | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Scheduled Time | /cleaning/dashboard |
| Select | /cleaning/createorder |
| Serial Number | /cleaning/equipment |
| Start Time | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Status | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/createorder (+9) |
| Storage Location | /cleaning/supplies |
| Supplier | /cleaning/createorder, /cleaning/stocklevels, /cleaning/supplies |
| Supply Name | /cleaning/stocklevels, /cleaning/supplies |
| Task | /cleaning/dashboard |
| Task Status | /cleaning/dashboard |
| Task Type | /cleaning/cleaningtasks, /cleaning/commonareas, /cleaning/dashboard (+4) |
| Type | /cleaning/createorder, /cleaning/equipment, /cleaning/rooms (+2) |
| Unit Cost | /cleaning/createorder, /cleaning/stocklevels, /cleaning/supplies |
| Vacated | /cleaning/dashboard |
| Warehouse | /cleaning/createorder |

### Clinical Insights

| Column | Seen on |
|---|---|
| Allocated charges | /insights/cost, /insights/cost?from=2025-12-04&to=2026-12-04 |
| Category | /insights/category, /insights/category?from=2025-12-04&to=2026-12-04, /insights/cost (+1) |
| Chapter | /insights/category, /insights/category?from=2025-12-04&to=2026-12-04, /insights/cost (+1) |
| Code | /insights/code, /insights/code?from=2025-12-04&to=2026-12-04 |
| Cost between codes | /insights/graph, /insights/graph?from=2025-12-04&to=2026-12-04 |
| Description | /insights/code, /insights/code?from=2025-12-04&to=2026-12-04 |
| Diagnosis rows | /insights/cost, /insights/cost?from=2025-12-04&to=2026-12-04 |
| Events | /insights/category, /insights/category?from=2025-12-04&to=2026-12-04, /insights/code (+1) |
| From | /insights/graph, /insights/graph?from=2025-12-04&to=2026-12-04 |
| Moves | /insights/graph, /insights/graph?from=2025-12-04&to=2026-12-04 |
| Patients | /insights/category, /insights/category?from=2025-12-04&to=2026-12-04, /insights/code (+5) |
| Period | /insights/category, /insights/category?from=2025-12-04&to=2026-12-04, /insights/code (+1) |
| To | /insights/graph, /insights/graph?from=2025-12-04&to=2026-12-04 |

### Emergency

| Column | Seen on |
|---|---|
| Acknowledged By | /er/alerts |
| Acknowledged Date | /er/alerts |
| Active | /er/triagecategories |
| Admission Date | /er/patientlist |
| Admission ID | /er/patientlist |
| Admission Time | /er/patientlist |
| Alert Level | /er/alerts |
| Alert Time | /er/alerts |
| Alert Type | /er/alerts |
| Arrival Time | /er/triage |
| Bed Number | /er/alerts |
| Care zone | /er/observationcensus |
| Category | /er/triageprotocols |
| Cause of Death | /er/mortality |
| Chief Complaint | /er/triage |
| Cleared | /er/isolation |
| Color | /er/triagecategories |
| Complaint | /er/dashboard, /er/observationcensus |
| Created Date | /er/triageprotocols |
| Date | /er/bedswap |
| Date of Death | /er/mortality |
| Department | /er/patientlist |
| Description | /er/triagecategories |
| Doctor | /er/patientlist |
| Due | /er/reassessmentdue |
| ESI | /er/dashboard, /er/observationcensus |
| End Date | /er/isolation |
| Flag | /er/dashboard |
| From | /er/bedswap |
| Is Escalated | /er/alerts |
| Isolation Type | /er/isolation |
| Last assessed | /er/reassessmentdue |
| Length of Stay | /er/patientlist |
| Level | /er/isolation, /er/triagecategories |
| MD | /er/dashboard |
| Max Wait (min) | /er/triagecategories |
| Message | /er/alerts |
| Metric | /er/qualitymetrics |
| Name | /er/triagecategories |
| Notes | /er/mortality |
| Overdue | /er/reassessmentdue |
| Patient | /er/bedswap, /er/dashboard, /er/observationcensus (+1) |
| Patient Name | /er/alerts, /er/isolation, /er/mortality (+2) |
| Protocol Name | /er/triageprotocols |
| Recorded Date | /er/mortality |
| Risk | /er/reassessmentdue |
| Room | /er/isolation |
| Score | /er/reassessmentdue |
| Screen | /er/reassessmentdue |
| Severity | /er/patientlist |
| Slot | /er/observationcensus, /er/reassessmentdue, /er/triage |
| Slot / loc | /er/dashboard |
| Slot ID | /er/patientlist |
| Start Date | /er/isolation |
| Status | /er/alerts, /er/bedswap, /er/dashboard (+4) |
| Summary | /er/observationcensus |
| Target | /er/qualitymetrics |
| Time of Death | /er/mortality |
| To slot | /er/bedswap |
| Triage | /er/triage |
| Type | /er/triageprotocols |
| Updated | /er/observationcensus |
| Value | /er/qualitymetrics |
| Visit # | /er/reassessmentdue, /er/triage |
| Wait | /er/dashboard, /er/observationcensus |
| Wait Time | /er/triage |
| Zone | /er/observationcensus |

### Equipment

| Column | Seen on |
|---|---|
| Bed ID | /equipment/equipment |
| Device IP | /equipment/equipment |
| Equipment Name | /equipment/equipment |
| Location | /equipment/equipment |
| Manufacturer | /equipment/equipment |
| Model Number | /equipment/equipment |
| Notes | /equipment/equipment |
| Serial Number | /equipment/equipment |
| Status | /equipment/equipment |
| Type | /equipment/equipment |

### Hemodialysis

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /hemodialysis/returnitems |
| Access | /hemodialysis/patientreports |
| Access Type | /hemodialysis/patientlist, /hemodialysis/sessionhistory |
| Approved By | /hemodialysis/requestitems |
| Batch | /hemodialysis/returnitems |
| Clinic | /hemodialysis/dashboard, /hemodialysis/todayschedule, /hemodialysis/todaysvisit |
| Current Patient | /hemodialysis/dashboard |
| Date | /hemodialysis/requestitems, /hemodialysis/returnitems |
| Days | /hemodialysis/patientlist |
| Decision Date | /hemodialysis/returnitems |
| Dialysis | /hemodialysis/dashboard, /hemodialysis/todayschedule, /hemodialysis/todaysvisit |
| Duration (hrs) | /hemodialysis/dashboard |
| Duration (min) | /hemodialysis/patientreports, /hemodialysis/sessionhistory |
| End | /hemodialysis/patientreports |
| End Time | /hemodialysis/sessionhistory |
| Event | /hemodialysis/machines |
| From Warehouse | /hemodialysis/requestitems |
| Last Maintenance | /hemodialysis/dashboard, /hemodialysis/machines |
| Last Session | /hemodialysis/patientlist |
| Location | /hemodialysis/machines |
| Machine | /hemodialysis/dashboard, /hemodialysis/patientreports, /hemodialysis/sessionhistory |
| Machine ID | /hemodialysis/dashboard, /hemodialysis/machines |
| Manufacturer | /hemodialysis/machines |
| Model | /hemodialysis/machines |
| Next | /hemodialysis/machines |
| Next Due | /hemodialysis/dashboard |
| Next Maintenance | /hemodialysis/machines |
| Next Scheduled | /hemodialysis/patientlist |
| Notes | /hemodialysis/machines |
| Patient | /hemodialysis/dashboard, /hemodialysis/patientreports, /hemodialysis/sessionhistory (+2) |
| Patient ID | /hemodialysis/dashboard, /hemodialysis/patientlist, /hemodialysis/patientreports (+2) |
| Patient Name | /hemodialysis/dashboard, /hemodialysis/patientlist |
| Product Name | /hemodialysis/requestitems, /hemodialysis/returnitems |
| Quantity | /hemodialysis/requestitems, /hemodialysis/returnitems |
| Requester | /hemodialysis/requestitems, /hemodialysis/returnitems |
| Scheduled Time | /hemodialysis/sessionhistory |
| Serial | /hemodialysis/machines |
| Session Date | /hemodialysis/sessionhistory |
| Shift | /hemodialysis/patientlist |
| Staff | /hemodialysis/sessionhistory |
| Start | /hemodialysis/patientreports |
| Start Time | /hemodialysis/sessionhistory |
| Started | /hemodialysis/dashboard |
| Status | /hemodialysis/dashboard, /hemodialysis/machines, /hemodialysis/patientlist (+4) |
| Technician | /hemodialysis/machines |
| Time | /hemodialysis/dashboard, /hemodialysis/todayschedule, /hemodialysis/todaysvisit |
| To Warehouse | /hemodialysis/returnitems |
| Total Sessions | /hemodialysis/patientlist |
| Unit | /hemodialysis/requestitems, /hemodialysis/returnitems |
| Visit | /hemodialysis/dashboard, /hemodialysis/todayschedule, /hemodialysis/todaysvisit |
| Visit Date | /hemodialysis/patientreports |
| Warehouse | /hemodialysis/requestitems, /hemodialysis/returnitems |
| When | /hemodialysis/machines |

### ICU

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /icu/pharmorders |
| Acknowledged By | /icu/alerts, /icu/monitoring |
| Acknowledged Date | /icu/alerts |
| Admission Date | /icu/dashboard, /icu/patientlist |
| Admission ID | /icu/dashboard, /icu/patientlist |
| Admission Time | /icu/dashboard, /icu/patientlist |
| Alert | /icu/dashboard |
| Alert Level | /icu/alerts, /icu/monitoring |
| Alert Time | /icu/alerts, /icu/monitoring |
| Alert Type | /icu/alerts, /icu/monitoring |
| Already returned | /icu/pharmorders |
| Bed | /icu/administration, /icu/dashboard |
| Bed ID | /icu/dashboard, /icu/patientlist |
| Bed Number | /icu/alerts, /icu/monitoring |
| Cause of Death | /icu/mortality |
| Cleared | /icu/isolation |
| Date | /icu/bedswap, /icu/pharmorders |
| Date of Death | /icu/mortality |
| Decision Date | /icu/pharmorders |
| Department | /icu/dashboard, /icu/patientlist |
| Diluted In | /icu/pharmorders |
| Dispensed | /icu/pharmorders |
| Dissolved In | /icu/pharmorders |
| Doctor | /icu/dashboard, /icu/patientlist |
| Doctor Instruction | /icu/administration, /icu/dashboard |
| Doctor Name | /icu/pharmorders |
| Dosage | /icu/administration, /icu/dashboard, /icu/pharmorders |
| Due Date/Time | /icu/administration, /icu/dashboard |
| Duration | /icu/administration, /icu/dashboard, /icu/pharmorders |
| End Date | /icu/administration, /icu/dashboard, /icu/isolation |
| Frequency | /icu/administration, /icu/dashboard, /icu/pharmorders |
| From | /icu/bedswap |
| Infectious Diagnosis | /icu/pharmorders |
| Instructions | /icu/pharmorders |
| Is Emergency | /icu/pharmorders |
| Is Escalated | /icu/alerts |
| Isolation Type | /icu/isolation |
| Length of Stay | /icu/dashboard, /icu/patientlist |
| Level | /icu/isolation |
| Medicine | /icu/administration, /icu/dashboard, /icu/pharmorders |
| Message | /icu/alerts, /icu/dashboard, /icu/monitoring |
| Notes | /icu/mortality |
| Order ID | /icu/pharmorders |
| Order Notes | /icu/pharmorders |
| Order Status | /icu/pharmorders |
| Patient | /icu/administration, /icu/bedswap, /icu/dashboard |
| Patient Name | /icu/alerts, /icu/dashboard, /icu/isolation (+4) |
| Pharmacist Instruction | /icu/administration, /icu/dashboard |
| Priority | /icu/administration, /icu/dashboard |
| Recorded Date | /icu/mortality |
| Remaining | /icu/pharmorders |
| Resolved By | /icu/alerts |
| Return Decision | /icu/pharmorders |
| Return qty | /icu/pharmorders |
| Room | /icu/isolation |
| Route | /icu/administration, /icu/dashboard, /icu/pharmorders |
| Send to Pharmacy | /icu/pharmorders |
| Severity | /icu/dashboard, /icu/patientlist |
| Start Date | /icu/administration, /icu/dashboard, /icu/isolation |
| Status | /icu/alerts, /icu/bedswap, /icu/isolation (+1) |
| Time | /icu/dashboard |
| Time of Death | /icu/mortality |
| To bed | /icu/bedswap |

### InPatient

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /inpat/pharmorders |
| Admission Date | /inpat/dashboard, /inpat/patientlist |
| Admission ID | /inpat/dashboard, /inpat/patientlist |
| Admission Time | /inpat/dashboard, /inpat/patientlist |
| Already returned | /inpat/pharmorders |
| Bed | /inpat/administration, /inpat/dashboard |
| Bed ID | /inpat/dashboard, /inpat/patientlist |
| Cause of Death | /inpat/mortality |
| Completion Date | /inpat/procedures |
| Complications | /inpat/procedures |
| Date | /inpat/bedswap, /inpat/notes, /inpat/pharmorders |
| Date of Death | /inpat/mortality |
| Decision Date | /inpat/pharmorders |
| Department | /inpat/dashboard, /inpat/patientlist |
| Diluted In | /inpat/pharmorders |
| Dispensed | /inpat/pharmorders |
| Dissolved In | /inpat/pharmorders |
| Doctor | /inpat/dashboard, /inpat/patientlist, /inpat/procedures |
| Doctor Instruction | /inpat/administration, /inpat/dashboard |
| Doctor Name | /inpat/pharmorders |
| Dosage | /inpat/administration, /inpat/dashboard, /inpat/pharmorders |
| Due Date/Time | /inpat/administration, /inpat/dashboard |
| Duration | /inpat/administration, /inpat/dashboard, /inpat/pharmorders |
| End Date | /inpat/administration, /inpat/dashboard |
| FollowUp Date | /inpat/procedures |
| Frequency | /inpat/administration, /inpat/dashboard, /inpat/pharmorders |
| From | /inpat/bedswap |
| Infectious Diagnosis | /inpat/pharmorders |
| Instructions | /inpat/pharmorders |
| Is Emergency | /inpat/pharmorders |
| Length of Stay | /inpat/dashboard, /inpat/patientlist |
| Medicine | /inpat/administration, /inpat/dashboard, /inpat/pharmorders |
| Notes | /inpat/mortality, /inpat/notes, /inpat/procedures |
| Nurse | /inpat/notes |
| Order ID | /inpat/pharmorders |
| Order Notes | /inpat/pharmorders |
| Order Status | /inpat/pharmorders |
| Outcomes | /inpat/procedures |
| Patient | /inpat/administration, /inpat/bedswap, /inpat/dashboard (+2) |
| Patient Name | /inpat/dashboard, /inpat/mortality, /inpat/patientlist (+1) |
| Pharmacist Instruction | /inpat/administration, /inpat/dashboard |
| Priority | /inpat/administration, /inpat/dashboard |
| Procedure Type | /inpat/procedures |
| Recorded Date | /inpat/mortality |
| Remaining | /inpat/pharmorders |
| Return Decision | /inpat/pharmorders |
| Return qty | /inpat/pharmorders |
| Route | /inpat/administration, /inpat/dashboard, /inpat/pharmorders |
| Schedual Date | /inpat/procedures |
| Send to Pharmacy | /inpat/pharmorders |
| Severity | /inpat/dashboard, /inpat/patientlist |
| Start Date | /inpat/administration, /inpat/dashboard, /inpat/procedures |
| Status | /inpat/bedswap, /inpat/procedures |
| Time of Death | /inpat/mortality |
| To bed | /inpat/bedswap |

### Laboratory

| Column | Seen on |
|---|---|
| Accepted | /lab/barcodeprint, /lab/collection, /lab/patientreport (+5) |
| Accession | /lab/analyzers |
| Active | /lab/labs, /lab/testcatalog |
| Analytes | /lab/analyzers |
| Antibiotic | /lab/microbiology |
| Child Critical Max | /lab/testcatalog |
| Child Critical Min | /lab/testcatalog |
| Child Max | /lab/testcatalog |
| Child Min | /lab/testcatalog |
| Code | /lab/analyzers |
| Collect to exam (min) | /lab/reports |
| Collected | /lab/approveresults, /lab/barcodeprint, /lab/collection (+8) |
| Collection Guidance | /lab/testcatalog |
| Color Code | /lab/approveresults, /lab/receivesample, /lab/sampleexamin (+1) |
| Critical Max | /lab/testcatalog |
| Critical Min | /lab/testcatalog |
| Critical limit | /lab/criticalvalues |
| Default | /lab/labs |
| Department | /lab/approveresults, /lab/barcodeprint, /lab/collection (+8) |
| Device | /lab/analyzers |
| Exam to release (min) | /lab/reports |
| Examined | /lab/approveresults, /lab/barcodeprint, /lab/collection (+6) |
| Female Max | /lab/testcatalog |
| Female Min | /lab/testcatalog |
| Field | /lab/criticalvalues |
| Field Code | /lab/testcatalog |
| Field Name | /lab/testcatalog |
| Field Type | /lab/testcatalog |
| Flag | /lab/analyzers, /lab/criticalvalues |
| Internal | /lab/labs |
| Kind | /lab/analyzers |
| Lab ID | /lab/labs |
| Lab Name | /lab/labs |
| Male Max | /lab/testcatalog |
| Male Min | /lab/testcatalog |
| Name | /lab/analyzers |
| National ID | /lab/labpayment |
| Newborn Critical Max | /lab/testcatalog |
| Newborn Critical Min | /lab/testcatalog |
| Notes | /lab/barcodeprint, /lab/collection, /lab/storage (+4) |
| Order to collect (min) | /lab/reports |
| Ordered | /lab/approveresults, /lab/barcodeprint, /lab/collection (+8) |
| Organism | /lab/microbiology |
| Patient | /lab/analyzers, /lab/approveresults, /lab/barcodeprint (+13) |
| Patient Categories | /lab/labs |
| Patient ID | /lab/analyzers, /lab/approveresults, /lab/barcodeprint (+15) |
| Patient Name | /lab/labhistory, /lab/labsummary |
| Priority | /lab/reports, /lab/testorders |
| Range | /lab/analyzers |
| Received | /lab/analyzers, /lab/approveresults, /lab/sampleexamin |
| Reject reason | /lab/barcodeprint, /lab/collection, /lab/storage (+4) |
| Rejected | /lab/barcodeprint, /lab/collection, /lab/storage (+4) |
| Request | /lab/approveresults, /lab/barcodeprint, /lab/collection (+9) |
| Result | /lab/criticalvalues |
| Result date | /lab/criticalvalues |
| Sample | /lab/approveresults, /lab/barcodeprint, /lab/collection (+11) |
| Sample notes | /lab/testorders |
| Sample number | /lab/analyzers |
| Send To Lab | /lab/approveresults, /lab/barcodeprint, /lab/collection (+7) |
| Sensitivity | /lab/microbiology |
| Specimen | /lab/microbiology |
| Status | /lab/analyzers, /lab/approveresults, /lab/barcodeprint (+11) |
| Supervisor | /lab/labs |
| Supplier | /lab/labs |
| Technician | /lab/labs |
| Test | /lab/approveresults, /lab/barcodeprint, /lab/collection (+10) |
| Test Category | /lab/testcatalog |
| Test Group | /lab/approveresults, /lab/receivesample, /lab/sampleexamin (+1) |
| Test Name | /lab/testcatalog |
| Testing Guidance | /lab/testcatalog |
| Tests | /lab/labpayment |
| Total (min) | /lab/reports |
| Units | /lab/analyzers, /lab/criticalvalues |
| Value | /lab/analyzers |

### Medical Records

| Column | Seen on |
|---|---|
| Action | /medicalrecords/auditlog |
| Admission | /medicalrecords/admissions |
| Admission ID | /medicalrecords/admissions |
| Attending | /medicalrecords/admissions |
| Bed | /medicalrecords/admissions |
| Billing | /medicalrecords/admissions |
| Category | /medicalrecords/dashboard |
| Completed | /medicalrecords/roi |
| Date/Time | /medicalrecords/auditlog |
| Department | /medicalrecords/admissions, /medicalrecords/dashboard |
| Details | /medicalrecords/auditlog |
| En Name | /medicalrecords/findpatient |
| Entity | /medicalrecords/auditlog |
| ID | /medicalrecords/auditlog, /medicalrecords/roi |
| Mobile | /medicalrecords/findpatient |
| National ID | /medicalrecords/findpatient |
| Nationality | /medicalrecords/findpatient |
| Patient | /medicalrecords/admissions, /medicalrecords/dashboard, /medicalrecords/roi |
| Patient ID | /medicalrecords/dashboard |
| Patient ID (MRN) | /medicalrecords/findpatient |
| Patient Name | /medicalrecords/findpatient |
| Patient SID | /medicalrecords/auditlog |
| Phone | /medicalrecords/findpatient |
| Provider | /medicalrecords/dashboard |
| Purpose | /medicalrecords/roi |
| Ref ID | /medicalrecords/auditlog |
| Relation | /medicalrecords/roi |
| Requested | /medicalrecords/roi |
| Requestor | /medicalrecords/roi |
| Status | /medicalrecords/roi |
| Type | /medicalrecords/dashboard |
| User | /medicalrecords/auditlog |
| Visit Date | /medicalrecords/dashboard |

### My Workspace

| Column | Seen on |
|---|---|
| 12am | /mywork/calendar |
| Admitted Unit | /mywork/consults |
| Bed | /mywork/consults |
| Date | /mywork/attendance, /mywork/attendance?year=2026&month=11 |
| Detail | /mywork/tasks |
| Fri 12/4 | /mywork/calendar |
| Item | /mywork/home |
| Lunch In | /mywork/attendance, /mywork/attendance?year=2026&month=11 |
| Lunch Out | /mywork/attendance, /mywork/attendance?year=2026&month=11 |
| Message | /mywork/inbox |
| Mon 11/30 | /mywork/calendar |
| Patient | /mywork/consults |
| Patient MRN | /mywork/consults |
| Read | /mywork/inbox |
| Request | /mywork/consults |
| Requested | /mywork/consults |
| Sat 12/5 | /mywork/calendar |
| Source | /mywork/home, /mywork/tasks |
| Status | /mywork/consults |
| Sun 11/29 | /mywork/calendar |
| Task | /mywork/tasks |
| Thu 12/3 | /mywork/calendar |
| Time In | /mywork/attendance, /mywork/attendance?year=2026&month=11 |
| Time Out | /mywork/attendance, /mywork/attendance?year=2026&month=11 |
| Title | /mywork/inbox |
| Tue 12/1 | /mywork/calendar |
| Type | /mywork/consults |
| W49 | /mywork/calendar |
| Wed 12/2 | /mywork/calendar |
| When | /mywork/home, /mywork/inbox, /mywork/tasks |
| all-day | /mywork/calendar |

### NICU

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /nicu/pharmorders |
| Acknowledged By | /nicu/alerts, /nicu/monitoring |
| Acknowledged Date | /nicu/alerts |
| Admission Date | /nicu/dashboard, /nicu/patientlist |
| Admission ID | /nicu/dashboard, /nicu/patientlist |
| Admission Time | /nicu/dashboard, /nicu/patientlist |
| Alert | /nicu/dashboard |
| Alert Level | /nicu/alerts, /nicu/monitoring |
| Alert Time | /nicu/alerts, /nicu/monitoring |
| Alert Type | /nicu/alerts, /nicu/monitoring |
| Already returned | /nicu/pharmorders |
| Bed | /nicu/dashboard |
| Bed ID | /nicu/dashboard, /nicu/patientlist |
| Bed Number | /nicu/alerts, /nicu/monitoring |
| Cause of Death | /nicu/mortality |
| Date | /nicu/bedswap, /nicu/pharmorders |
| Date of Death | /nicu/mortality |
| Decision Date | /nicu/pharmorders |
| Department | /nicu/dashboard, /nicu/patientlist |
| Diluted In | /nicu/pharmorders |
| Dispensed | /nicu/pharmorders |
| Dissolved In | /nicu/pharmorders |
| Doctor | /nicu/dashboard, /nicu/patientlist |
| Doctor Instruction | /nicu/dashboard |
| Doctor Name | /nicu/pharmorders |
| Dosage | /nicu/dashboard, /nicu/pharmorders |
| Due Date/Time | /nicu/dashboard |
| Duration | /nicu/dashboard, /nicu/pharmorders |
| End Date | /nicu/dashboard |
| Frequency | /nicu/dashboard, /nicu/pharmorders |
| From | /nicu/bedswap |
| Infectious Diagnosis | /nicu/pharmorders |
| Instructions | /nicu/pharmorders |
| Is Emergency | /nicu/pharmorders |
| Is Escalated | /nicu/alerts |
| Length of Stay | /nicu/dashboard, /nicu/patientlist |
| Medicine | /nicu/dashboard, /nicu/pharmorders |
| Message | /nicu/alerts, /nicu/dashboard, /nicu/monitoring |
| Notes | /nicu/mortality |
| Order ID | /nicu/pharmorders |
| Order Notes | /nicu/pharmorders |
| Order Status | /nicu/pharmorders |
| Patient | /nicu/bedswap, /nicu/dashboard |
| Patient Name | /nicu/alerts, /nicu/dashboard, /nicu/monitoring (+3) |
| Pharmacist Instruction | /nicu/dashboard |
| Priority | /nicu/dashboard |
| Recorded Date | /nicu/mortality |
| Remaining | /nicu/pharmorders |
| Resolved By | /nicu/alerts |
| Return Decision | /nicu/pharmorders |
| Return qty | /nicu/pharmorders |
| Route | /nicu/dashboard, /nicu/pharmorders |
| Send to Pharmacy | /nicu/pharmorders |
| Severity | /nicu/dashboard, /nicu/patientlist |
| Start Date | /nicu/dashboard |
| Status | /nicu/alerts, /nicu/bedswap, /nicu/monitoring |
| Time | /nicu/dashboard |
| Time of Death | /nicu/mortality |
| To bed | /nicu/bedswap |

### OPD

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /opd/returnitems |
| Approved By | /opd/requestitems |
| Batch | /opd/returnitems |
| Billing Program | /opd/dashboard, /opd/queue, /opd/queuedone |
| Clinic | /opd/queue |
| Date | /opd/requestitems, /opd/returnitems |
| Decision Date | /opd/returnitems |
| Department | /opd/dashboard, /opd/queue, /opd/queuedone |
| From Warehouse | /opd/requestitems |
| ID | /opd/dashboard, /opd/queue, /opd/queuedone |
| National ID | /opd/dashboard, /opd/queue, /opd/queuedone |
| Patient | /opd/dashboard, /opd/queue, /opd/queuedone |
| Patient ID | /opd/queue |
| Product Name | /opd/requestitems, /opd/returnitems |
| Quantity | /opd/requestitems, /opd/returnitems |
| Referral | /opd/dashboard, /opd/queue, /opd/queuedone |
| Requester | /opd/requestitems, /opd/returnitems |
| Reservation Date | /opd/dashboard, /opd/queue, /opd/queuedone |
| Status | /opd/dashboard, /opd/queue, /opd/queuedone (+2) |
| Ticket | /opd/dashboard, /opd/queue, /opd/queuedone |
| Time | /opd/dashboard, /opd/queue, /opd/queuedone |
| To Warehouse | /opd/returnitems |
| Unit | /opd/requestitems, /opd/returnitems |
| Warehouse | /opd/requestitems, /opd/returnitems |

### Operation Theater

| Column | Seen on |
|---|---|
| # | /ot/waitinglist |
| Accepted / Rejected By | /ot/returnitems |
| Actual End | /ot/caselist |
| Actual Start | /ot/caselist |
| Admission ID | /ot/schedule |
| Admitted | /ot/schedule |
| Already returned | /ot/pharmorders |
| Approved By | /ot/requestitems |
| Batch | /ot/returnitems |
| Bed | /ot/schedule |
| By | /ot/rooms |
| Cancel Reason | /ot/waitinglist |
| Cancelled | /ot/reports |
| Case # | /ot/caselist, /ot/rooms, /ot/waitinglist |
| Cases | /ot/reports |
| Cleaning Type | /ot/rooms |
| Code | /ot/rooms |
| Completed | /ot/reports |
| Date | /ot/caselist, /ot/reports, /ot/requestitems (+1) |
| Decision Date | /ot/returnitems |
| Department | /ot/schedule |
| Description | /ot/favorites |
| Dispensed | /ot/pharmorders |
| Doctor | /ot/caselist, /ot/schedule |
| Dosage | /ot/pharmorders |
| Duration | /ot/pharmorders |
| Emergency | /ot/reports |
| End | /ot/rooms |
| Event | /ot/rooms |
| Frequency | /ot/pharmorders |
| From Warehouse | /ot/requestitems |
| Instructions | /ot/pharmorders |
| Item | /ot/favorites |
| MRN | /ot/waitinglist |
| Medicine | /ot/pharmorders |
| Monitor IP | /ot/rooms |
| Name | /ot/rooms |
| National ID | /ot/waitinglist |
| Notes | /ot/rooms |
| Patient | /ot/caselist, /ot/schedule, /ot/waitinglist |
| Preferred | /ot/waitinglist |
| Procedure | /ot/caselist, /ot/waitinglist |
| Product Name | /ot/requestitems, /ot/returnitems |
| Quantity | /ot/requestitems, /ot/returnitems |
| Remaining | /ot/pharmorders |
| Requester | /ot/requestitems, /ot/returnitems |
| Return qty | /ot/pharmorders |
| Room | /ot/caselist |
| Route | /ot/pharmorders |
| Search name | /ot/favorites |
| Stage | /ot/caselist |
| Start | /ot/rooms |
| Status | /ot/requestitems, /ot/returnitems, /ot/rooms (+1) |
| To Warehouse | /ot/returnitems |
| Type | /ot/rooms |
| Unit | /ot/requestitems, /ot/returnitems |
| Urgency | /ot/waitinglist |
| Warehouse | /ot/requestitems, /ot/returnitems |
| When | /ot/rooms |

### Out-Patient

| Column | Seen on |
|---|---|
| % Discount | /doct/pos |
| 12am | /doct/schedual |
| Address | /doct/pos |
| Appoint. Status | /doct/dashboard, /doct/dashboard2 |
| Appointment Category | /doct/dashboard, /doct/dashboard2 |
| Arival Time | /doct/dashboard |
| Arrival Time | /doct/dashboard, /doct/dashboard2 |
| Balance | /doct/pos |
| Case Type | /doct/dashboard, /doct/dashboard2 |
| Category | /doct/pos |
| City | /doct/pos |
| Country | /doct/pos |
| Discount Amount | /doct/pos |
| Doctor Name | /doct/dashboard |
| En Name | /doct/patients |
| End Date | /doct/docvacations |
| Fri 12/4 | /doct/schedual |
| IsActive | /doct/pos |
| Mobile | /doct/patients, /doct/pos |
| Mon 11/30 | /doct/schedual |
| Name | /doct/dashboard, /doct/dashboard2, /doct/pos |
| National ID | /doct/patients |
| Nationality | /doct/patients, /doct/pos |
| Net Total | /doct/pos |
| Notes | /doct/dashboard, /doct/dashboard2, /doct/pos |
| Patient Category | /doct/dashboard, /doct/dashboard2 |
| Patient ID | /doct/dashboard, /doct/dashboard2, /doct/pos |
| Patient ID (MRN) | /doct/patients |
| Patient Name | /doct/dashboard, /doct/patients |
| Price | /doct/pos |
| Product Name | /doct/pos, /doct/requestitems |
| Provider Name | /doct/dashboard, /doct/dashboard2 |
| Qty. Stock Unit | /doct/requestitems |
| Quantity | /doct/pos |
| Reservation Time | /doct/dashboard, /doct/dashboard2 |
| Room ID | /doct/dashboard, /doct/dashboard2 |
| Sat 12/5 | /doct/schedual |
| Start Date | /doct/docvacations |
| Stock Unit | /doct/requestitems |
| Sun 11/29 | /doct/schedual |
| Thu 12/3 | /doct/schedual |
| Ticket ID | /doct/dashboard, /doct/dashboard2 |
| Treatment Type | /doct/pos |
| Tue 12/1 | /doct/schedual |
| W49 | /doct/schedual |
| Wed 12/2 | /doct/schedual |
| all-day | /doct/schedual |

### PICU

| Column | Seen on |
|---|---|
| Acknowledged By | /picu/alerts, /picu/monitoring |
| Acknowledged Date | /picu/alerts |
| Admission Date | /picu/dashboard, /picu/patientlist |
| Admission ID | /picu/dashboard, /picu/patientlist |
| Admission Time | /picu/dashboard, /picu/patientlist |
| Alert | /picu/dashboard |
| Alert Level | /picu/alerts, /picu/monitoring |
| Alert Time | /picu/alerts, /picu/monitoring |
| Alert Type | /picu/alerts, /picu/monitoring |
| Bed | /picu/dashboard |
| Bed ID | /picu/dashboard, /picu/patientlist |
| Bed Number | /picu/alerts, /picu/monitoring |
| Department | /picu/dashboard, /picu/patientlist |
| Doctor | /picu/dashboard, /picu/patientlist |
| Doctor Instruction | /picu/dashboard |
| Dosage | /picu/dashboard |
| Due Date/Time | /picu/dashboard |
| Duration | /picu/dashboard |
| End Date | /picu/dashboard |
| Frequency | /picu/dashboard |
| Is Escalated | /picu/alerts |
| Length of Stay | /picu/dashboard, /picu/patientlist |
| Medicine | /picu/dashboard |
| Message | /picu/alerts, /picu/dashboard, /picu/monitoring |
| Patient | /picu/dashboard |
| Patient Name | /picu/alerts, /picu/dashboard, /picu/monitoring (+1) |
| Pharmacist Instruction | /picu/dashboard |
| Priority | /picu/dashboard |
| Route | /picu/dashboard |
| Severity | /picu/dashboard, /picu/patientlist |
| Start Date | /picu/dashboard |
| Status | /picu/alerts, /picu/monitoring |
| Time | /picu/dashboard |

### Pharmacy

| Column | Seen on |
|---|---|
| Accepted / Rejected By | /pharm/returnitems |
| Active | /pharm/pharmacies |
| Address | /pharm/pos |
| Approval Date | /pharm/donerequests |
| Approved By | /pharm/donerequests, /pharm/mix, /pharm/requestitems |
| Approved Date | /pharm/mix |
| Balance | /pharm/pos |
| Batch | /pharm/donerequests, /pharm/returnitems |
| Batch Number | /pharm/mix |
| Bed ID | /pharm/dashboard, /pharm/inorders |
| Category | /pharm/donerequests, /pharm/itemsrequestapproval, /pharm/pos |
| City | /pharm/pos |
| Clinical Effects | /pharm/druginteractions |
| Code | /pharm/pharmacies |
| Completion Date | /pharm/mix |
| Compound ID | /pharm/compounds, /pharm/mix |
| Country | /pharm/pos |
| Created By | /pharm/compounds |
| Created Date | /pharm/compounds |
| Date | /pharm/dashboard, /pharm/donerequests, /pharm/inorders (+3) |
| Decision Date | /pharm/returnitems |
| Default | /pharm/pharmacies |
| Description | /pharm/druginteractions |
| Diluted In | /pharm/inorders |
| Dissolved In | /pharm/inorders |
| Dosage | /pharm/inorders, /pharm/opdorders |
| Drug 1 | /pharm/druginteractions |
| Drug 2 | /pharm/druginteractions |
| Duration | /pharm/inorders, /pharm/opdorders |
| End Time | /pharm/mix |
| Expiry Date | /pharm/mix |
| Frequency | /pharm/inorders, /pharm/opdorders |
| From Batch | /pharm/itemsrequestapproval |
| From Warehouse | /pharm/donerequests, /pharm/itemsrequestapproval, /pharm/requestitems |
| Ingredient ID | /pharm/compounds |
| Instructions | /pharm/compounds, /pharm/dashboard, /pharm/inorders (+1) |
| Interaction Type | /pharm/druginteractions |
| IsActive | /pharm/pos |
| Management | /pharm/druginteractions |
| Mechanism | /pharm/druginteractions |
| Medicine | /pharm/dispense, /pharm/inorders, /pharm/opddispense (+1) |
| Mix Order ID | /pharm/mix |
| Mobile | /pharm/pos |
| Modified By | /pharm/compounds |
| Modified Date | /pharm/compounds |
| Name | /pharm/pharmacies, /pharm/pos |
| Nationality | /pharm/pos |
| Notes | /pharm/inorders, /pharm/mix, /pharm/pos |
| Onset | /pharm/druginteractions |
| Order Date | /pharm/mix |
| Order Number | /pharm/mix |
| Order Status | /pharm/dashboard, /pharm/inorders |
| Patient | /pharm/dashboard, /pharm/inorders |
| Patient ID | /pharm/dashboard, /pharm/inorders, /pharm/pos |
| Prepared By | /pharm/mix |
| Prescribed By | /pharm/dashboard, /pharm/inorders |
| Priority | /pharm/mix |
| Product | /pharm/itemsrequestapproval |
| Product Name | /pharm/donerequests, /pharm/itemsrequestapproval, /pharm/requestitems (+1) |
| QC By | /pharm/mix |
| QC Date | /pharm/mix |
| QC Notes | /pharm/mix |
| Qty | /pharm/opdorders |
| Quantity | /pharm/compounds, /pharm/dispense, /pharm/donerequests (+5) |
| Request ID | /pharm/donerequests, /pharm/itemsrequestapproval |
| Requested By | /pharm/mix |
| Requester | /pharm/donerequests, /pharm/itemsrequestapproval, /pharm/requestitems (+1) |
| Required Date | /pharm/mix |
| Route | /pharm/inorders, /pharm/opdorders |
| SID | /pharm/pharmacies |
| Severity | /pharm/druginteractions |
| Start Time | /pharm/mix |
| Status | /pharm/mix, /pharm/requestitems, /pharm/returnitems |
| Storage Location | /pharm/mix |
| To Warehouse | /pharm/donerequests, /pharm/itemsrequestapproval, /pharm/returnitems |
| Total Quantity | /pharm/mix |
| Type | /pharm/dispense, /pharm/itemsrequestapproval, /pharm/opddispense |
| Unit | /pharm/compounds, /pharm/dispense, /pharm/donerequests (+5) |
| Warehouse | /pharm/pharmacies, /pharm/requestitems, /pharm/returnitems |

### Quality

| Column | Seen on |
|---|---|
| Action Type | /quality/correctiveactions |
| Actions Required | /quality/inspections |
| Analyst | /quality/rootcause |
| Approver | /quality/policies |
| Audit Date | /quality/audits, /quality/findings |
| Audit ID | /quality/audits, /quality/findings |
| Audit Title | /quality/audits |
| Audit Type | /quality/audits, /quality/findings |
| Auditor | /quality/audits, /quality/findings |
| Author | /quality/policies |
| CA Date | /quality/correctiveactions |
| CA ID | /quality/correctiveactions |
| Check Date | /quality/equipment |
| Check ID | /quality/equipment |
| Check Type | /quality/equipment |
| Checked By | /quality/equipment |
| Class | /quality/incidentlog |
| Comments | /quality/audits, /quality/correctiveactions, /quality/dashboard (+4) |
| Completion Date | /quality/correctiveactions |
| Compliance Level | /quality/audits, /quality/findings, /quality/inspections |
| Contributing Factors | /quality/rootcause |
| Created Date | /quality/findings |
| Current Value | /quality/dashboard |
| Department | /quality/audits, /quality/correctiveactions, /quality/dashboard (+7) |
| Description | /quality/correctiveactions, /quality/policies |
| Due Date | /quality/audits, /quality/correctiveactions, /quality/equipment (+2) |
| Effective Date | /quality/policies |
| End Date | /quality/reports |
| Equipment | /quality/inspections |
| Equipment Name | /quality/equipment |
| Equipment Type | /quality/equipment |
| Expiry Date | /quality/policies |
| File Path | /quality/reports |
| Findings | /quality/audits, /quality/findings, /quality/inspections |
| Generated By | /quality/reports |
| Incident Date | /quality/incidentlog, /quality/incidents |
| Incident ID | /quality/correctiveactions, /quality/incidents, /quality/rootcause |
| Incident Time | /quality/incidentlog, /quality/incidents |
| Incident Title | /quality/incidents |
| Incident Type | /quality/incidents, /quality/rootcause |
| Incident Type Items | /quality/incidents |
| Inspection Date | /quality/inspections |
| Inspection ID | /quality/inspections |
| Inspection Title | /quality/inspections |
| Inspection Type | /quality/inspections |
| Inspector | /quality/inspections |
| Issues Found | /quality/inspections |
| Location | /quality/equipment, /quality/incidentlog, /quality/incidents (+1) |
| Maintenance Required | /quality/equipment |
| Measure Date | /quality/dashboard |
| Methodology | /quality/rootcause |
| Metric Name | /quality/dashboard |
| Metric Type | /quality/dashboard |
| Modified Date | /quality/findings |
| Patient | /quality/incidents |
| Policy ID | /quality/policies |
| Policy Name | /quality/policies |
| Policy Type | /quality/policies |
| Previous Value | /quality/dashboard |
| Priority | /quality/correctiveactions |
| Problem Statement | /quality/rootcause |
| RCA Date | /quality/rootcause |
| RCA ID | /quality/correctiveactions, /quality/rootcause |
| Recommendations | /quality/audits, /quality/findings, /quality/rootcause |
| Report Date | /quality/reports |
| Report ID | /quality/reports |
| Report Name | /quality/reports |
| Report Type | /quality/reports |
| Reported By | /quality/incidentlog |
| Responsible Person | /quality/correctiveactions |
| Results | /quality/equipment |
| Root Causes | /quality/rootcause |
| Serial Number | /quality/equipment |
| Severity | /quality/incidentlog |
| Severity Level | /quality/incidents |
| Start Date | /quality/reports |
| Status | /quality/audits, /quality/correctiveactions, /quality/dashboard (+8) |
| Target Value | /quality/dashboard |
| Title | /quality/findings, /quality/incidentlog |
| Trend | /quality/dashboard |
| Unit | /quality/dashboard |
| Verification | /quality/correctiveactions |
| Version | /quality/policies |

### Radiology/PACS

| Column | Seen on |
|---|---|
| AE Title | /pacs/modalities |
| Accession # | /pacs/orders, /pacs/pacs, /pacs/reports (+2) |
| Code | /pacs/orders |
| Date | /pacs/pacs |
| Department | /pacs/modalities |
| IP Address | /pacs/modalities |
| Images | /pacs/studies |
| Last Connection | /pacs/modalities |
| Manufacturer | /pacs/modalities |
| Modality | /pacs/orders, /pacs/pacs, /pacs/studies (+1) |
| Model | /pacs/modalities |
| Ordered | /pacs/orders |
| Patient | /pacs/orders, /pacs/pacs, /pacs/reports (+2) |
| Performing Physician | /pacs/studies |
| Port | /pacs/modalities |
| Procedure | /pacs/orders, /pacs/worklist |
| Radiologist | /pacs/pacs, /pacs/reports |
| Referring Physician | /pacs/studies |
| Report Date | /pacs/reports |
| Scheduled | /pacs/orders |
| Scheduled Date | /pacs/worklist |
| Station | /pacs/worklist |
| Station Name | /pacs/modalities |
| Status | /pacs/modalities, /pacs/orders, /pacs/pacs (+3) |
| Study | /pacs/pacs |
| Study Date | /pacs/studies |
| Study Description | /pacs/studies |
| Time | /pacs/worklist |
| Type | /pacs/modalities |
| Urgency | /pacs/worklist |

### Reception

| Column | Seen on |
|---|---|
| % Discount | /recept/receppos |
| Action | /recept/currentvisits |
| Address | /recept/newreservation, /recept/receppos |
| Anesth Doctor | /recept/patientdone |
| Anesth Type | /recept/patientdone |
| Appointment Category | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Arrival | /recept/currentvisits |
| Arrival Time | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Balance | /recept/receppos |
| Billing Program | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Case Type | /recept/appointconfirmation, /recept/dashboard, /recept/docdash (+2) |
| Category | /recept/appointconfirmation, /recept/newreservation, /recept/receppos (+1) |
| City | /recept/newreservation, /recept/receppos |
| Clinic | /recept/currentvisits, /recept/dashboard, /recept/docdash (+1) |
| Confirmed By | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Country | /recept/newreservation, /recept/receppos |
| Date | /recept/appointconfirmation, /recept/waitinglist |
| Discount Amount | /recept/receppos |
| Doctor | /recept/currentvisits |
| Doctor Name | /recept/dashboard, /recept/docdash, /recept/patientdone |
| En Name | /recept/patients |
| End Date | /recept/docvacation |
| Helper Doctor | /recept/patientdone |
| IsActive | /recept/newreservation, /recept/receppos |
| Mobile | /recept/appointconfirmation, /recept/dashboard, /recept/docdash (+5) |
| Name | /recept/newreservation, /recept/receppos, /recept/waitinglist |
| National ID | /recept/patients |
| Nationality | /recept/newreservation, /recept/patients, /recept/receppos |
| Net Total | /recept/receppos |
| Notes | /recept/appointconfirmation, /recept/dashboard, /recept/docdash (+3) |
| Order date | /recept/dashboard |
| Patient Category | /recept/appointconfirmation, /recept/dashboard, /recept/docdash (+2) |
| Patient ID | /recept/appointconfirmation, /recept/currentvisits, /recept/dashboard (+5) |
| Patient ID (MRN) | /recept/patients |
| Patient Name | /recept/appointconfirmation, /recept/currentvisits, /recept/dashboard (+3) |
| Price | /recept/receppos, /recept/serviceprice |
| Product Name | /recept/receppos, /recept/requestitems |
| Provider Name | /recept/appointconfirmation, /recept/waitinglist |
| Qty. Stock Unit | /recept/requestitems |
| Quantity | /recept/receppos |
| Reserv. Date | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Reserv. Time | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Reserved By | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Room ID | /recept/dashboard, /recept/docdash, /recept/patientdone |
| Service Name | /recept/serviceprice |
| Show O.R. Details | /recept/patientdone |
| Start Date | /recept/docvacation |
| Stock Unit | /recept/requestitems |
| Technician | /recept/patientdone |
| Ticket | /recept/currentvisits |
| Ticket ID | /recept/appointconfirmation |
| Ticket Issued | /recept/currentvisits |
| Time | /recept/appointconfirmation |
| Treatment Type | /recept/receppos |
| Visit Status | /recept/currentvisits |

### Staff Management

| Column | Seen on |
|---|---|
| # of Patients | /mgmstaff/weeklyview |
| Country | /mgmstaff/departments |
| Day | /mgmstaff/dailystaffschedule, /mgmstaff/weeklyview |
| Department | /mgmstaff/providers, /mgmstaff/staff |
| Department ID | /mgmstaff/departments |
| Department Name | /mgmstaff/departments |
| Email | /mgmstaff/providers |
| Employee | /mgmstaff/providers |
| End | /mgmstaff/dailystaffschedule, /mgmstaff/shifts |
| Friday | /mgmstaff/weeklyview |
| Full Name | /mgmstaff/staff |
| Hours | /mgmstaff/attendance |
| Is Active | /mgmstaff/providers, /mgmstaff/staff |
| Job Title | /mgmstaff/staff |
| Job Type | /mgmstaff/providers |
| Manager | /mgmstaff/departments |
| Mobile | /mgmstaff/providers |
| Monday | /mgmstaff/weeklyview |
| Name | /mgmstaff/attendance |
| Notes | /mgmstaff/attendance |
| Parent Department | /mgmstaff/departments |
| Provider ID | /mgmstaff/providers |
| Provider Name | /mgmstaff/providers |
| Provider Type | /mgmstaff/providers |
| Responsibilities | /mgmstaff/roles |
| Role | /mgmstaff/dailystaffschedule, /mgmstaff/roles |
| SID | /mgmstaff/attendance, /mgmstaff/dailystaffschedule, /mgmstaff/departments (+3) |
| Saturday | /mgmstaff/weeklyview |
| Shift | /mgmstaff/dailystaffschedule, /mgmstaff/shifts, /mgmstaff/weeklyview |
| Specialty | /mgmstaff/providers, /mgmstaff/staff |
| Staff ID | /mgmstaff/attendance, /mgmstaff/staff |
| Staff Name | /mgmstaff/dailystaffschedule |
| Start | /mgmstaff/dailystaffschedule, /mgmstaff/shifts |
| Status | /mgmstaff/roles, /mgmstaff/weeklyview |
| Sunday | /mgmstaff/weeklyview |
| Thursday | /mgmstaff/weeklyview |
| Time | /mgmstaff/weeklyview |
| Time In | /mgmstaff/attendance |
| Time Zone | /mgmstaff/departments |
| Tuesday | /mgmstaff/weeklyview |
| Type | /mgmstaff/departments |
| Wednesday | /mgmstaff/weeklyview |

## 3. Navigation labels per module

Visible and collapsed sidebar/left-rail labels, plus header actions. Duplicates removed.

- **Admission:** Adv. Payment · Bed Reservations · Beds Status · Cancel · Dashboard · Documents · Edit · Edit Details · In-Patient List · New · Patient Admission · Patient Adv. Payment · Patient Discharge · Patient Forms · Patient Registration · Patient Transfer · Pending Admissions · Points · Refresh · Statement · Statements · Trans. Report · Transactions · …
- **Blood Bank:** Add New Bag · Bank Stock · Blood Requests · Camp · Dashboard · Discard Bag · Disease Recognizer · Distributions · Donars · Donations · External Requests · Hospitals · Items Requests · Items Return · Replacement · Requests Done · Returned / Rejected · Storages · …
- **Burn Unit:** (Back To Dashboard) · Acknowledge · Active Patients · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Clinical Board · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Equipment Request Maintenance · Escalate · Favourite medicines · High Alert Medications · ICU Report · Items Requests · Items Return · Medication Administration · Medications Report · Monitoring · Mortality Report · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · P. Details · P. Status · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Procedures Log · Quality Metrics · Real-time Monitoring · Refresh · Resolve · Transfer Request · View Details · View Monitor · View Patient · …
- **CCU:** (Back To Dashboard) · Acknowledge · Active Patients · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Clinical Board · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Equipment Request Maintenance · Escalate · Favourite medicines · High Alert Medications · ICU Report · Items Requests · Items Return · Medical Record · Medication Administration · Medications Report · Monitoring · Mortality Report · New Mortality Record · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · P. Details · P. Status · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Procedures Log · Quality Metrics · Real-time Monitoring · Refresh · Resolve · Transfer Request · Update Record · View Details · View Monitor · View Patient · …
- **Cardiac Cath:** Case List · Cath Labs · Completed / Cancelled · Dashboard · Items Requests · Items Return · Live Lab Board · Open Selected · Refresh · Schedule · Schedule Case · Utilization and Contrast · Waiting List · …
- **Cash & Banking:** (Back To Banks) · Bank Groups · Bank Info. · Bank Statements · Banks Management · Cash Flow Forcast · Daily Reconciliation · Export · Financial Ratio · Monthly Cash Flow · Monthly Income Statement · Overview · Statement of Cash Flow
- **Cleaning:** Area Management · Cleaning Reports · Cleaning Staff · Cleaning Standards · Cleaning Supplies · Cleaning Tasks · Common Areas · Compliance Tracking · Cost Analysis · Dashboard · Emergency Cleaning · Equipment Inventory · Equipment Status · Inspection Reports · Maintenance Schedule · Performance Tracking · Quality Audits · Quality Reports · Repair Requests · Room Cleaning · Safety Checks · Specialized Cleaning · Staff Performance Reports · Staff Schedule · Stock Levels · Task Types · Tasks History · Training Records · Warehouse Requisition · …
- **Clinical Insights:** Cost by Category · Cost by category · Dashboard · Disease Graph · Disease progression graph · ICD-10 Categories · ICD-10 Codes · ICD-10 category progression · ICD-10 code progression · Patient Journey · Patient Journey Mapping
- **Emergency:** (Back To Dashboard) · Acknowledge · Active Patients · Add Isolation · Admitted · Chest pain · Code Blue · Controlled Substances · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Daily Visits Register · Dashboard · Disposition · Due Reassessments · Due reassess · ER Slots · Edit Isolation · Emergency Drugs · Emergency Kits · Escalate · Favourite medicines · High Alert Medications · Items Requests · Items Return · Kit Usage Audit · Kits & Drugs Setup · Live Board · Medical Record · Medication Administration · Medications Report · New Arrival · New Mortality Record · Nursing Notes · Obs · Observation / Fast Track Census · Open visit · Order Medications · Pain · Patient Arrival · Patient Flow · Patient Info · Patient Isolation · Patient Mortality · Patient Visit Report · Print Barcode · Print Ticket · Procedures Log · Quality & LOS Metrics · Refresh · Resolve · Sepsis · Slot Swap · Slot Transfer · Slots · Slots Overview · Stroke FAST · Transfer · Trauma · Trauma Assessment · Triage · Triage Categories · Triage Protocols · Update Record · View Patient · …
- **Equipment:** Equipment · Equipment Dashboard · …
- **Hemodialysis:** 1. Patient · 1. Register Patient · 2. Today's visit · Dashboard · Dialysis Machines · End Session · Equipment Settings · Items Requests · Items Return · Live Dialysis Board · Machine Utilization · Patient List · Patient Reports · Quality Metrics · Quality Metrics Settings · Refresh · Register Patient · Register visit · Session history · Today's Schedule · Today's Visit · …
- **ICU:** (Back To Dashboard) · (Back To In-Patient List) · Acknowledge · Active Patients · Add Isolation · Administrate · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Change Pharmacy · Clinical Board · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Edit Isolation · Equipment Request Maintenance · Escalate · Favourite medicines · High Alert Medications · ICU Report · Items Requests · Items Return · Medical Record · Medication Administration · Medications Report · Monitoring · Mortality Report · New Mortality Record · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · P. Details · P. Status · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Procedures Log · Quality Metrics · Real-time Monitoring · Received · Refresh · Resolve · Return Medicine · Send ALL to Pharmacy · Send to Pharmacy · Transfer Request · Update Record · View Details · View Monitor · View Patient · …
- **InPatient:** (Back To Dashboard) · (Back To In-Patient List) · Acknowledge · Active Patients · Add Isolation · Administrate · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Change Pharmacy · Clear · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Edit Isolation · Equipment Request Maintenance · Escalate · Favourite medicines · High Alert Medications · ICU Report · Items Requests · Items Return · Medical Record · Medication Administration · Medications Report · Monitoring · Mortality Report · New Mortality Record · New Round · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Procedures Log · Quality Metrics · Real-time Monitoring · Received · Refresh · Resolve · Return Medicine · Send ALL to Pharmacy · Send to Pharmacy · Transfer Request · Update Record · View Details · View Patient · …
- **Laboratory:** (Back To Dashboard) · Accept / Reject Selected · Approve · Approve Results · Barcode Printing · Cashier Report · Collect · Color Code · Critical Values · Dashboard · Devices · Enter Results · Examine · Histopathology · Items Requests · Items Return · Laboratories · Microbiology · Orders · Panels · Patient Lab History Report · Patient Lab Summary Report · Patient Report · Patient tests statistics · Payment · Print · Receive · Receive Sample · Rejected samples and results · Sample Collection · Sample Examination · Sample Storage · Send-out · Test Catalog · Test Category · Test Groups · Test Order Payment · Test Orders · Turnaround time · View Results · Volume by test · …
- **Login:** العربية — Arabic login
- **Medical Records:** All Reports Full catalog of HIM reports and analytics. · Audit Trail · Dashboard · Electronic Medical Record · Find Patient · Find Patient Quick search by National ID. · Inpatient Census · Inpatient Census Current admitted patients. · Patient Chart · Patient Registry · Patient Registry Search and maintain master patient index. · ROI Requests · Release of Information · Reports Center · Visit Search · …
- **My Workspace:** Attendance · Calendar · Change Password · Consultations · Home · Leave Request · Mark read · Open · Open messages · Previous · Profile · Profile Photo · Result · Tasks · see more details...
- **NICU:** (Back To Dashboard) · (Back To In-Patient List) · Acknowledge · Active Patients · Add Isolation · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Change Pharmacy · Clinical Board · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Edit Isolation · Equipment Request Maintenance · Escalate · Favourite medicines · Growth Charts · High Alert Medications · ICU Report · Items Requests · Items Return · Kangaroo Care · Medical Record · Medication Administration · Medications Report · Monitoring · Mortality Report · New Mortality Record · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · P. Details · P. Status · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Phototherapy · Procedures Log · Quality Metrics · Real-time Monitoring · Received · Refresh · Resolve · Return Medicine · Send ALL to Pharmacy · Send to Pharmacy · Transfer Request · Update Record · View Details · View Monitor · View Patient · …
- **OPD:** (Back To Dashboard) · Cashier Report · Dashboard · Items Requests · Items Return · New Patient Arrival · New Reservation · Patient Arrival · Print · Queue Display · Queue list · Reservations · Today Done · Today Queue · Wait For Payment · …
- **Operation Theater:** (Back To Case List) · Add to favourites · Case List · Change Pharmacy · Completed / Cancelled · Dashboard · Favourite lists · Full Schedule · Items Requests · Items Return · Live OR Board · New Case · OR Schedule · Open Selected · Operating Rooms · Pharmacy Orders · Received · Refresh · Remove · Return Medicine · Schedule · Schedule Case · Send ALL to Pharmacy · Send to Pharmacy · Settings · Utilization Report · Waiting List · …
- **Out-Patient:** (Back To Dashboard) · Doctor Dashboard · Doctors Vacations · Edit · Nurse Dashboard · POS · Patients · Request Items · Schedual · Schedule · …
- **PICU:** (Back To Dashboard) · Acknowledge · Active Patients · Admissions Report · Analytics · Bed Swap · Bed Transfer · Beds Overview · Clinical Board · Crash Cart · Critical Alerts · Daily Medications By Medicine · Daily Medications Report · Dashboard · Discharge Patient · Doctor Rounds · Equipment Request Maintenance · Escalate · Favourite medicines · High Alert Medications · ICU Report · Items Requests · Items Return · Medication Administration · Medications Report · Monitoring · Mortality Report · Nursing Notes · Occupancy Report · Open Crash Cart · Order Medications · P. Details · P. Status · Patient Isolation · Patient Mortality · Patient Reports · Patient Status · Patient Visit Report · Procedures Log · Quality Metrics · Real-time Monitoring · Refresh · Resolve · Transfer Request · View Details · View Monitor · View Patient · …
- **Pharmacy:** Compounds · Dashboard · Dispense By Patient · Dispense Report · Dispensing Queue · Done Requests · Drug Interactions · Items Requests · Items Return · Medication Orders · Mix Orders · OnHand By Batch · OnHand By Warehouse · OnHand Totals · Out-patient Dispense · Out-patient Orders · POS New Order · Pending Payment · Pharmacies · Requests Approval · Returned Items · WH Dispensed · …
- **Platform:** Admission Inpatient Admission · Blood Bank Blood donation and transfusion · Burn Unit Burn Unit · CCU Cardiac Care Unit · Cash & Banking Banks, reconciliation & cash flow · Cleaning Facility cleaning management · Clinical Insights Disease progression, journeys, and cost · ER Emergency Room management · Equipments Medical equipment management · Hemodialysis Unit Dialysis treatment management · ICU Intensive Care Unit · InPatient Inpatient care management · Laboratory Lab tests and results · Medical Records Patient medical records and visit history · My Workspace Calendar, tasks, messages, and my account · NICU Neonatal Intensive Care · OPD Outpatient reservation, arrival and payment · Operation Theater Clinical OR workflow & WHO checklist · Out-Patient Outpatient clinic management · PICU Pediatric Intensive Care · Pharmacy Medication management · Protocols Clinical guidelines and protocols · Quality Control Quality Control · Radiology/PACS Medical imaging and radiology · Reception Patient registration and front desk · Staff Management Staff schedules and management · Training Training Videos
- **Protocols:** All protocols · Download PDF · Open in new tab
- **Quality:** Add · Add Audit · Add CA · Add Equipment Check · Add Incident · Add Inspection · Add Quality Report · Add RCA · Audit Findings · Corrective Actions · Dashboard · Delete · Edit · Edit Audit · Edit CA · Edit Equipment Check · Edit Incident · Edit Inspection · Edit Quality Report · Edit RCA · Equipment Checks · Facility Inspections · Incident Log · Incident Reporting · Quality Audits · Quality Policies · Quality Reports · Root Cause Analysis
- **Radiology/PACS:** Image Viewer · Imaging Orders · MODALITIES · Manage Modalities · Modality Status · Modality Worklist · NEW ORDER · Patient Studies · REPORTS · Radiology Dashboard · Radiology Reports · Scheduled Examinations · Study Browser · VIEW STUDIES · View Full Worklist · WORKLIST · Worklist Management
- **Reception:** (Back To Dashboard) · (Back To Patients) · Adv. List · Adv. Payment · Cancel · Canceled Appointments · Cashier Report · Change · Clinic + doctor · Closed Appointments · Confirm · Confirm Reservations · Consultation Refund · Current Visit Queue · Dashboard · Doctors Dashboard Report · Doctors Vacations · Edit · Invoice List Report · Invoices Refund · Move To Waiting · New POS · New Reservation · New Reservations · Not Confirmed · Patients · Patients Points Report · Per clinic · Per doctor · Points · Print · Process · Queue Display · Queue Display Board · Queue list · Reception Dashboard · Request · Request Items · Services price · Statements · Transactions · Waiting Lists · …
- **Shared:** Back to modules
- **Staff Management:** Attendance · Daily Schedule · Dashboard · Departments · Doctors · Nurses · Others · Providers Management · Shifts · Specialists · Staff Management · Staff Roles · Supervisors · Weekly Schedule · …

## 4. Status / enumeration vocabulary

Values copied verbatim from badges, select options and table cells. Arabic values retained.

| Domain | Values |
|---|---|
| Visit / appointment | Waiting · In Clinic · Ready For Services · In Services · Wait For Payment · Done · Confirmed · Not Confirmed · Cancelled |
| Reception KPI | Total Today / Reservations · Awaiting Payment (not paid yet) · Waiting (in department queue) · In Clinic (with doctor) · Wait For Payment (after clinic) · Done Today (completed visits) |
| Billing / payment | Awaiting Payment · Wait For Payment · Ready For Payment · Waiting for Close Invoice · Pending Payment · Paid · Closed |
| Billing program | `نقدي` (cash) · `نقدي - أجنبي` (cash foreign) · `تأمين صحي` (health insurance) · `نفقة الدولة` (state expense) · `WHO` |
| Consultation type | `كشف عيادة مجاني` · `كشف عيادة نفقة` · `كشف عيادة إقتصادي` |
| Admission | Admitted · Discharged · Pending · InPatient · CCU Patient · ICU Patient · Emergency |
| Admission priority | Routine · Urgent · Emergency |
| ER triage (ESI) | ESI 1 – Resuscitation (Immediate) · ESI 2 – Emergency (<15 min) · ESI 3 – Urgent (<60 min) · ESI 4 – Semi-Urgent (<120 min) · ESI 5 – Non-Urgent (<240 min) · Waiting Triage · In Treatment · Observation · Boarding / Admit |
| ER board KPIs | ESI 1 RESUS · ESI 2 EMERG · ESI 3 URGENT · ESI 4 SEMI · ESI 5 NON · WAITING TRIAGE · NEEDS ACTION · IN DEPARTMENT · IN TREATMENT · OBSERVATION · BOARDING/ADMIT · OPEN SLOTS · REASSESS DUE · LONGEST WAIT |
| ER flow stages | Patient Arrival · Triage Assessment · Treatment & Care · Inpatient Admission · Department Transfer · Discharge |
| Alert level | Stable · Serious · Critical |
| Alert status | Active · Acknowledged · Resolved · Escalated |
| Admission type | InPatient · CCU Patient · ICU Patient · ER Patient · Burn Unit |
| Isolation | Isolation Type · Level · Status (Active/Cleared) · Cleared (yes/no) |
| OR case | Elective · Urgent · Emergency · Scheduled · In Progress · Completed · Cancelled |
| ASA | I · II · III · IV · V |
| Laterality | N/A · Left · Right · Bilateral |
| OR stage | Active Cases by Stage · Room Status · Today by Urgency |
| Lab order status | `فحص جديد` (new) · Collected · Send To Lab · Received · Examined · Accepted · Rejected (+ Reject reason) |
| Lab worklist | Results accepted today (status=3) · Sample rejected (status=4) · Result rejected (status=5) |
| Lab priority | STAT · Routine |
| Radiology order | Scheduled · In Progress · Completed |
| Radiology report | Draft · Preliminary · Final |
| Modality status | Online · Offline · Available |
| Radiology priority | Urgent · High · Medium · Low |
| Pharmacy order | Pending Payment · Send to Pharmacy · Dispensed · Cancelled |
| Blood group | A+ · A- · B+ · B- · AB+ · AB- · O+ · O- |
| Blood component | Full Blood / دم كامل · Component1 كرات حمراء مجمعة · Component2 مصفاة · Component3 مؤينة · Component4 بلازما حديثة مجمدة · Component5 صفائح دموية مكثفة |
| Blood request | Intenal (sic) · External · Group Validated Yes/No · Requested · Low Stock |
| Blood return | Pending only · All records · Returned · Rejected · Discarded |
| Dialysis session | Active · Completed · Completed with Complications · Terminated Early · Cancelled · Scheduled |
| Dialysis machine | Available · In Use · Maintenance · Out of Service |
| Equipment | Available · In Use · Maintenance · Out of Order |
| Equipment type | Ventilators · Patient Monitors · Infusion Pumps · Defibrillators · ECMO Machines · Dialysis Machines |
| Cleaning task | Daily Cleaning · Terminal Cleaning · Deep Cleaning · Bathroom Cleaning · Floor Maintenance · Emergency Cleaning · Isolation Terminal Clean |
| Cleaning category | Emergency · Maintenance · Routine · Specialized |
| Cleaning area type | Bathroom · Clinical Beds · Common Area(s) · ICU Room · Laboratory · Office · Operating Room · Patient Room(s) · Waiting Area |
| Staff attendance | Present · Absent · Late · On Leave |
| Staff role | Nurse · Doctor · Head · Supervisor · Consultants · Specialist · Residents · Respiratory Therapist · Pharmacist · Technician |
| Quality | Open / In Progress / Closed / Overdue (implied) · Severity Level · Compliance Level · Priority · Action Type · Verification |
| Audit actions (HIM) | ROI Create · ROI Complete · ROI Print · Patient Open · Chart Open · Medical Record Open · Report View · Visit Search |
| Document status | Draft · Final (radiology reports) |
| CRM/HelpDesk | category exists on dashboard but 0 modules visible for this role |
| Generic yes/no flags | Is Active · Is Valid · Is Emergency · Is Escalated · Ventilator Required · Isolation Required · Cleared · Default · Internal |

## 5. Data-model hints

Entities implied by forms, tables and cross-module references.

```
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
```

## 6. Cross-module repetition worth factoring

- `requestitems` / `returnitems` are byte-for-byte the same screen in 10 modules (recept, doct, opd, er, inpat, icu/nicu/picu/ccu/burn, ot, cath, lab, pharm, bloodbank, hemodialysis).
- The `patient list` table (`Patient ID (MRN) · Patient Name · En Name · National ID · Mobile · Nationality`) appears in 8 modules.
- The `bedsoverview` ward selector (same 12 wards) appears in inpatient, inpat, er, icu, nicu, picu, ccu, burnunit.
- The `bedswap` form (first, second, reason, priority, requested, approved, notes) is identical in inpat and ER (labels Bed vs Slot).
- The `pharmorders` table is identical in inpat, icu, nicu, picu, ccu, burnunit and ot.
- The ICU family (`/icu`, `/nicu`, `/picu`, `/ccu`, `/burnunit`) differs only by data scope, title and one filter word (Invasive vent vs Inhalation/vent).
- Module dashboards all follow: KPI tiles → quick actions → 3–6 live tables → charts.
