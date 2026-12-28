"""Healthcare permission groups and default role bundles.

Registered into the generic core catalogue when ``QF_PACKS`` includes
``healthcare`` (normalised to ``core_platform,healthcare``).
"""
from __future__ import annotations

from hms.services.qf_permission_catalog import register_permission_group, register_role

register_permission_group('Patients', [
    'view_patients', 'create_patient', 'edit_patient', 'deactivate_patient',
])
register_permission_group('Clinical', [
    'view_appointments', 'create_appointment', 'edit_appointment',
    'view_medical_records', 'create_medical_record', 'edit_medical_record',
    'view_lab_tests', 'view_lab_results', 'create_lab_test',
    'enter_lab_results', 'view_radiology', 'order_radiology',
    'report_radiology', 'view_pharmacy', 'dispense_medication',
    'manage_pharmacy_stock', 'view_medication', 'prescribe_medication',
    'administer_medication', 'manage_medication_stock', 'view_bloodbank',
    'request_blood', 'manage_blood_availability', 'issue_blood',
    'transfuse_blood', 'cancel_blood_request', 'view_nursing',
    'order_nursing', 'log_nursing', 'view_vitals', 'record_vitals',
    'view_emergency', 'triage_emergency', 'manage_emergency_zone',
    'admit_emergency', 'discharge_emergency', 'order_emergency',
    'add_queue', 'call_queue', 'complete_queue', 'view_results',
    'record_result', 'view_referrals', 'create_referral', 'manage_beds',
    'manage_wards', 'view_surgery', 'manage_surgery',
    'view_dialysis', 'manage_dialysis', 'view_equipment',
    'manage_equipment', 'view_housekeeping', 'manage_housekeeping',
    'view_criticalcare', 'manage_criticalcare',
])
register_permission_group('Financial', [
    'view_billing', 'create_bill', 'edit_bill', 'process_payment',
    'manage_deposits', 'manage_claims', 'manage_authorizations',
    'view_financial_reports',
])

register_role('User', {'view_patients'})

register_role('Doctor', {
    'view_dashboard', 'view_staff',
    'view_patients', 'create_patient', 'edit_patient',
    'view_appointments', 'create_appointment', 'edit_appointment',
    'view_medical_records', 'create_medical_record', 'edit_medical_record',
    'view_lab_tests', 'view_lab_results', 'create_lab_test',
    'enter_lab_results', 'view_radiology', 'order_radiology',
    'report_radiology', 'view_pharmacy', 'dispense_medication',
    'view_medication', 'prescribe_medication', 'administer_medication',
    'view_bloodbank', 'request_blood', 'view_nursing', 'view_vitals',
    'record_vitals', 'view_emergency', 'triage_emergency',
    'manage_emergency_zone', 'admit_emergency', 'discharge_emergency',
    'order_emergency', 'add_queue', 'call_queue', 'complete_queue',
    'view_results', 'record_result', 'view_referrals', 'create_referral',
    'manage_beds', 'view_surgery', 'manage_surgery',
    'view_dialysis', 'manage_dialysis', 'view_equipment',
    'manage_equipment', 'view_housekeeping', 'manage_housekeeping',
    'view_criticalcare', 'manage_criticalcare',
    'view_billing', 'view_financial_reports', 'view_reports',
    'create_reports', 'export_data', 'view_submissions',
    'approve_submissions', 'manage_data', 'view_workflows',
    'start_workflow', 'complete_workflow_task', 'submit_forms',
}, 'Physician with clinical access')

register_role('Nurse', {
    'view_dashboard', 'view_staff',
    'view_patients', 'create_patient', 'edit_patient',
    'view_appointments', 'create_appointment', 'edit_appointment',
    'view_medical_records', 'create_medical_record',
    'view_lab_tests', 'view_lab_results', 'enter_lab_results',
    'view_radiology', 'view_pharmacy', 'dispense_medication',
    'view_bloodbank', 'request_blood', 'administer_medication',
    'view_nursing', 'order_nursing', 'log_nursing', 'view_vitals',
    'record_vitals', 'view_emergency', 'triage_emergency',
    'manage_emergency_zone', 'call_queue', 'complete_queue',
    'view_results', 'record_result', 'view_referrals', 'manage_beds',
    'view_surgery', 'view_dialysis', 'manage_dialysis',
    'view_equipment', 'view_housekeeping', 'manage_housekeeping',
    'view_criticalcare', 'manage_criticalcare',
    'view_billing', 'manage_data', 'view_workflows', 'start_workflow',
    'complete_workflow_task', 'submit_forms',
}, 'Nursing staff with clinical access')

register_role('Receptionist', {
    'view_dashboard', 'view_patients', 'create_patient', 'edit_patient',
    'deactivate_patient', 'view_appointments', 'create_appointment',
    'edit_appointment', 'view_billing', 'create_bill', 'edit_bill',
    'process_payment', 'manage_deposits', 'add_queue', 'call_queue',
    'complete_queue', 'view_referrals', 'manage_data', 'view_workflows',
    'start_workflow', 'complete_workflow_task', 'submit_forms',
}, 'Front-desk staff handling registration and payments')

register_role('Lab Technician', {
    'view_dashboard', 'view_staff', 'view_patients', 'view_medical_records',
    'view_lab_tests', 'view_lab_results', 'enter_lab_results', 'view_results',
    'record_result', 'view_bloodbank', 'manage_blood_availability',
    'issue_blood', 'submit_forms',
}, 'Laboratory and blood-bank technical staff')

register_role('Blood Bank Doctor', {
    'view_dashboard', 'view_staff', 'view_patients', 'view_medical_records',
    'view_bloodbank', 'request_blood', 'manage_blood_availability',
    'issue_blood', 'transfuse_blood', 'cancel_blood_request', 'view_results',
    'record_result', 'view_referrals', 'submit_forms',
}, 'Blood-bank clinician managing availability and issue')

register_role('Pharmacist', {
    'view_dashboard', 'view_staff', 'view_patients', 'view_medical_records',
    'view_pharmacy', 'view_medication', 'dispense_medication',
    'manage_medication_stock', 'manage_pharmacy_stock', 'submit_forms',
}, 'Pharmacy dispensing and medication stock')
