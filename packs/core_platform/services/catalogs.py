"""Tenant-editable clinical catalogs.

The catalog tables are the local answer to Pulsonics' strongest administrative
feature: every clinical vocabulary is data an organisation can tune without a
release. Seeding is one-shot and additive, so an administrator's edits and
disabled entries are never overwritten.
"""
from __future__ import annotations

import logging

from hms.extensions import db
from hms.models import Catalog, CatalogItem

log = logging.getLogger(__name__)

DEFAULT_CATALOGS = [
    {'key': 'allergies', 'name': 'Allergies',
     'description': 'Substances recorded as patient allergies.',
     'items': ['Penicillin', 'Sulfonamides', 'Aspirin', 'Ibuprofen',
               'Latex', 'Peanuts', 'Shellfish', 'Eggs', 'Dust mites',
               'Pollen', 'Iodine contrast', 'Codeine']},
    {'key': 'symptoms', 'name': 'Symptoms',
     'description': 'Presenting symptoms offered on the chart.',
     'items': ['Cough', 'Fever', 'Shortness of breath', 'Headache',
               'Chest pain', 'Fatigue', 'Nausea', 'Vomiting', 'Diarrhoea',
               'Abdominal pain', 'Dizziness', 'Back pain']},
    {'key': 'infections', 'name': 'Infections',
     'description': 'Infection labels shown on the patient card.',
     'items': ['Bacterial pneumonia', 'Urinary tract infection', 'Malaria',
               'Tuberculosis', 'Sepsis', 'HIV', 'Hepatitis B', 'Measles',
               'Meningitis', 'Wound infection']},
    {'key': 'risk_flags', 'name': 'Risk flags',
     'description': 'Safety flags shown on census cards and the chart.',
     'items': ['Fall risk', 'Test patient', 'Infection isolation',
               'Pressure ulcer risk', 'Allergy alert', 'Difficult airway',
               'Pregnancy']},
    {'key': 'consciousness', 'name': 'Consciousness options',
     'description': 'Consciousness levels used at arrival and triage.',
     'items': ['Alert', 'Confused', 'Drowsy', 'Sedated', 'Unresponsive']},
    {'key': 'mobility', 'name': 'Mobility options',
     'description': 'Mobility status recorded on admission.',
     'items': ['Walking independently', 'Walking with aid', 'Wheelchair',
               'Bed bound', 'Stretcher']},
    {'key': 'arrival', 'name': 'Arrival mechanisms',
     'description': 'How the patient reached the facility.',
     'items': ['Self', 'Walk-in', 'Ambulance', 'Referral', 'Transfer',
               'Police', 'Other']},
    {'key': 'insurance_types', 'name': 'Insurance types',
     'description': 'Financial responsibility categories.',
     'items': ['Cash', 'CBHI', 'Private insurance', 'Employer', 'Staff',
               'Credit', 'Donor programme']},
    {'key': 'relationships', 'name': 'Relationships',
     'description': 'Emergency-contact relationships.',
     'items': ['Spouse or partner', 'Parent', 'Child', 'Sibling', 'Friend',
               'Guardian', 'Other relative']},
    {'key': 'lifestyle_types', 'name': 'Lifestyle types',
     'description': 'Lifestyle and social factors recorded on the chart.',
     'items': ['Smoker (light)', 'Smoker (heavy)', 'Ex-smoker', 'Alcohol use',
               'Sedentary lifestyle', 'Lives alone', 'Lives with family',
               'Uses walking aid', 'Drug use', 'Other']},
    {'key': 'dispensaries', 'name': 'Dispensaries',
     'description': 'Pharmacy dispensing points available to staff.',
     'items': ['Main pharmacy', 'OPD pharmacy', 'Ward pharmacy',
               'Emergency pharmacy', 'Satellite pharmacy']},
    {'key': 'medication_routes', 'name': 'Medication routes',
     'description': 'Routes of administration for prescriptions.',
     'items': [('Oral', 'oral'), ('IV', 'iv'), ('IM', 'im'), ('SC', 'sc'),
               ('Topical', 'topical'), ('Inhaled', 'inhaled'),
               ('Rectal', 'rectal'), ('Ophthalmic', 'ophthalmic'),
               ('Otic', 'otic'), ('Nasal', 'nasal'),
               ('Sublingual', 'sublingual')]},
    {'key': 'medication_frequencies', 'name': 'Medication frequencies',
     'description': 'Common dosing frequency patterns.',
     'items': ['OD', 'BD', 'TID', 'QID', 'PRN', 'STAT', 'Q4H', 'Q6H',
               'Q8H', 'Q12H', 'Weekly']},
    {'key': 'room_types', 'name': 'Room types',
     'description': 'Physical room categories used by bed management.',
     'items': [('General', 'general'), ('Private', 'private'),
               ('Isolation', 'isolation'), ('ICU', 'icu'),
               ('Maternity', 'maternity'), ('Paediatric', 'paediatric'),
               ('Theatre', 'theatre')]},
    {'key': 'bed_types', 'name': 'Bed types',
     'description': 'Bed categories used by bed management.',
     'items': [('Standard', 'standard'), ('ICU', 'icu'),
               ('Isolation', 'isolation'), ('Paediatric', 'paediatric'),
               ('Maternity', 'maternity'), ('Observation', 'observation')]},
    {'key': 'appointment_types', 'name': 'Appointment types',
     'description': 'Kinds of appointment the facility offers.',
     'items': [('Consultation', 'consultation'), ('Follow-up', 'follow_up'),
               ('Procedure', 'procedure'), ('Telemedicine', 'telemedicine')]},
    {'key': 'blood_groups', 'name': 'Blood groups',
     'description': 'ABO and Rh blood groups used by the blood bank.',
     'items': [('A+', 'A+'), ('A-', 'A-'), ('B+', 'B+'), ('B-', 'B-'),
               ('AB+', 'AB+'), ('AB-', 'AB-'), ('O+', 'O+'), ('O-', 'O-')]},
    {'key': 'blood_products', 'name': 'Blood products',
     'description': 'Transfusable blood components.',
     'items': [('Whole blood', 'whole blood'), ('Packed cells', 'packed cells'),
               ('Plasma', 'plasma'), ('Platelets', 'platelets')]},
    {'key': 'referral_modes', 'name': 'Referral modes',
     'description': 'Urgency of an internal or external referral.',
     'items': [('Routine', 'routine'), ('Emergency', 'emergency')]},
    {'key': 'triage_levels', 'name': 'Triage levels',
     'description': 'Emergency triage scale shown to clinicians.',
     'items': [('1 — Resuscitation', '1'), ('2 — Emergent', '2'),
               ('3 — Urgent', '3'), ('4 — Less urgent', '4'),
               ('5 — Non-urgent', '5')]},
    {'key': 'emergency_dispositions', 'name': 'Emergency dispositions',
     'description': 'Where an emergency visit ended.',
     'items': [('Discharged', 'discharged'), ('Admitted', 'admitted'),
               ('Transferred', 'transferred'),
               ('Left without being seen', 'left_without_seeing'),
               ('Deceased', 'deceased')]},
    {'key': 'discharge_dispositions', 'name': 'Discharge dispositions',
     'description': 'Where an inpatient went on discharge.',
     'items': [('Discharged home', 'discharged'), ('Transferred', 'transferred'),
               ('Deceased', 'deceased'), ('Absconded', 'absconded'),
               ('Against advice', 'against_advice')]},
    {'key': 'payment_methods', 'name': 'Payment methods',
     'description': 'Tender types accepted at the cashier.',
     'items': [('Cash', 'cash'), ('Card', 'card'), ('Mobile money', 'mobile'),
               ('Bank transfer', 'bank'), ('Insurance', 'insurance'),
               ('CBHI', 'cbhi'), ('Credit account', 'credit'),
               ('Staff', 'staff'), ('Deposit balance', 'deposit')]},
    {'key': 'priorities', 'name': 'Order priorities',
     'description': 'Turnaround priority for laboratory and imaging orders.',
     'items': [('Routine', 'routine'), ('Urgent', 'urgent'), ('STAT', 'stat')]},
    {'key': 'result_types', 'name': 'Result types',
     'description': 'Diagnostic result categories tracked for review.',
     'items': [('Laboratory', 'laboratory'), ('Radiology', 'radiology'),
               ('Pathology', 'pathology'), ('Invasive', 'invasive')]},
    {'key': 'queue_types', 'name': 'Queue types',
     'description': 'Service queues used by reception and worklists.',
     'items': [('Triage', 'triage'), ('OPD', 'opd'),
               ('Laboratory', 'laboratory'), ('Radiology', 'radiology'),
               ('Pharmacy', 'pharmacy'), ('Emergency', 'er')]},
    {'key': 'genders', 'name': 'Genders',
     'description': 'Sex/gender choices recorded for a patient.',
     'items': [('Male', 'M'), ('Female', 'F'), ('Other', 'O')]},
    {'key': 'care_settings', 'name': 'Care settings',
     'description': 'Care settings used to filter and classify patients.',
     'items': [('Inpatient', 'inpatient'), ('Outpatient', 'outpatient'),
               ('Emergency', 'er')]},
    {'key': 'profile_categories', 'name': 'Clinical profile categories',
     'description': 'Categories for entries on the patient clinical profile.',
     'items': [('Allergy', 'allergy'), ('Symptom', 'symptom'),
               ('Infection', 'infection'), ('Lifestyle', 'lifestyle'),
               ('Risk flag', 'risk_flag'), ('Diagnosis', 'diagnosis'),
               ('Clinical note', 'note')]},
    {'key': 'profile_severities', 'name': 'Profile severities',
     'description': 'Severity scale for clinical profile entries.',
     'items': [('Not set', ''), ('Mild', 'mild'), ('Moderate', 'moderate'),
               ('Severe', 'severe'), ('Critical', 'critical')]},
    {'key': 'profile_statuses', 'name': 'Profile statuses',
     'description': 'Whether a profile entry is active or resolved.',
     'items': [('Active', 'active'), ('Resolved', 'resolved')]},
    {'key': 'doctor_levels', 'name': 'Doctor levels',
     'description': 'Seniority levels for clinical staff.',
     'items': [('Not a doctor', ''), ('Consultant', 'consultant'),
               ('Specialist', 'specialist'), ('Resident', 'resident'),
               ('Intern', 'intern')]},
    {'key': 'staff_statuses', 'name': 'Staff statuses',
     'description': 'Active and inactive account labels.',
     'items': [('Active', 'active'), ('Inactive', 'inactive')]},
    {'key': 'chat_room_statuses', 'name': 'Chat room statuses',
     'description': 'Open or archived clinical chat rooms.',
     'items': [('Open', 'open'), ('Archived', 'archived')]},
    {'key': 'nursing_order_statuses', 'name': 'Nursing order statuses',
     'description': 'Whether a nursing order is active or stopped.',
     'items': [('Active', 'active'), ('Stopped', 'stopped')]},
    {'key': 'appointment_statuses', 'name': 'Appointment statuses',
     'description': 'Lifecycle of an appointment.',
     'items': [('Scheduled', 'scheduled'), ('Confirmed', 'confirmed'),
               ('Checked in', 'checked_in'), ('In progress', 'in_progress'),
               ('Completed', 'completed'), ('Cancelled', 'cancelled'),
               ('No show', 'no_show')]},
    {'key': 'encounter_types', 'name': 'Encounter types',
     'description': 'Kinds of visit opened at the facility.',
     'items': [('Outpatient', 'outpatient'), ('Inpatient', 'inpatient'),
               ('Emergency', 'er'), ('Home consultation', 'home_consultation')]},
    {'key': 'encounter_statuses', 'name': 'Encounter statuses',
     'description': 'Lifecycle states shown on the emergency board.',
     'items': [('Active', 'active'), ('Triaged', 'triaged'),
               ('Admitted', 'admitted'), ('Discharged', 'discharged')]},
    {'key': 'lab_statuses', 'name': 'Laboratory statuses',
     'description': 'Laboratory order and result lifecycle.',
     'items': [('Pending', 'pending'), ('Preliminary', 'preliminary'),
               ('Final', 'final'), ('Completed', 'completed'),
               ('Cancelled', 'cancelled')]},
    {'key': 'radiology_statuses', 'name': 'Radiology statuses',
     'description': 'Radiology order and reporting lifecycle.',
     'items': [('Ordered', 'ordered'), ('Scheduled', 'scheduled'),
               ('Performed', 'performed'), ('In progress', 'in_progress'),
               ('Reported', 'reported'), ('Cancelled', 'cancelled')]},
    {'key': 'referral_directions', 'name': 'Referral directions',
     'description': 'Incoming, outgoing or feedback referrals.',
     'items': [('In', 'in'), ('Out', 'out'), ('Feedback', 'feedback')]},
    {'key': 'referral_statuses', 'name': 'Referral statuses',
     'description': 'Referral handoff lifecycle.',
     'items': [('Pending', 'pending'), ('Accepted', 'accepted'),
               ('Completed', 'completed'), ('Feedback', 'feedback')]},
    {'key': 'bill_statuses', 'name': 'Bill statuses',
     'description': 'Invoice payment lifecycle.',
     'items': [('Pending', 'pending'), ('Partial', 'partial'),
               ('Draft', 'draft'), ('Paid', 'paid'), ('Overdue', 'overdue')]},
    {'key': 'bed_statuses', 'name': 'Bed statuses',
     'description': 'Operational status of a bed.',
     'items': [('Available', 'available'), ('Occupied', 'occupied'),
               ('Cleaning', 'cleaning'), ('Blocked', 'blocked')]},
    {'key': 'blood_statuses', 'name': 'Blood request statuses',
     'description': 'Blood request and unit lifecycle.',
     'items': [('Requested', 'requested'), ('Reserved', 'reserved'),
               ('Issued', 'issued'), ('Transfused', 'transfused'),
               ('Cancelled', 'cancelled')]},
    {'key': 'blood_urgencies', 'name': 'Blood request urgencies',
     'description': 'Urgency of a blood request.',
     'items': [('Routine', 'routine'), ('Urgent', 'urgent'),
               ('Emergency', 'emergency')]},
    {'key': 'blood_availability', 'name': 'Blood availability',
     'description': 'Whether a requested blood product is available.',
     'items': [('Unknown', 'unknown'), ('Available', 'available'),
               ('Unavailable', 'unavailable')]},
    {'key': 'queue_statuses', 'name': 'Queue statuses',
     'description': 'Patient queue lifecycle.',
     'items': [('Waiting', 'waiting'), ('Called', 'called'),
               ('Completed', 'completed')]},
    {'key': 'medication_dispense_statuses', 'name': 'Dispensing statuses',
     'description': 'Prescription preparation and dispensing lifecycle.',
     'items': [('Pending', 'pending'), ('Prepared', 'prepared'),
               ('Partial', 'partial'), ('Dispensed', 'dispensed'),
               ('Unavailable', 'unavailable')]},
    {'key': 'administration_outcomes', 'name': 'Medication outcomes',
     'description': 'Outcome recorded when a dose is administered.',
     'items': [('Given', 'given'), ('Not given', 'not_given'),
               ('Held', 'held'), ('Refused', 'refused')]},
    {'key': 'nursing_outcomes', 'name': 'Nursing outcomes',
     'description': 'Outcome recorded when a nursing order is logged.',
     'items': [('Performed', 'performed'), ('Not performed', 'not_performed')]},
    {'key': 'event_types', 'name': 'Timeline event types',
     'description': 'Event categories shown on the patient timeline.',
     'items': [('Patient record', 'record'), ('Visit', 'visit'),
               ('Clinical', 'clinical'), ('Laboratory', 'laboratory'),
               ('Radiology', 'radiology'), ('Blood bank', 'blood'),
               ('Referral', 'referral'), ('Billing', 'billing')]},
    {'key': 'claim_statuses', 'name': 'Claim statuses',
     'description': 'Insurance claim lifecycle.',
     'items': [('Draft', 'draft'), ('Ready', 'ready'), ('Submitted', 'submitted'),
               ('Pending', 'pending'), ('Approved', 'approved'),
               ('Partially paid', 'partially_paid'), ('Denied', 'denied'),
               ('Resubmitted', 'resubmitted'), ('Paid', 'paid')]},
    {'key': 'payer_responses', 'name': 'Payer responses',
     'description': 'Responses a payer can return on a claim.',
     'items': [('Pending', 'pending'), ('Approved', 'approved'),
               ('Partially paid', 'partially_paid'), ('Denied', 'denied')]},
    {'key': 'authorization_statuses', 'name': 'Authorization statuses',
     'description': 'Prior-authorization lifecycle.',
     'items': [('Pending', 'pending'), ('Approved', 'approved'),
               ('Denied', 'denied'), ('Expired', 'expired')]},
    {'key': 'authorization_decisions', 'name': 'Authorization decisions',
     'description': 'Decisions recorded on a prior authorization.',
     'items': [('Approved', 'approved'), ('Denied', 'denied'),
               ('Expired', 'expired')]},
    {'key': 'date_ranges', 'name': 'Date ranges',
     'description': 'Common date filters used by schedules and worklists.',
     'items': [('Today', 'today'), ('This week', 'week'),
               ('Upcoming', 'upcoming'), ('All dates', 'all')]},
    {'key': 'nursing_orders', 'name': 'Nursing order library',
     'description': 'Reusable nursing tasks.',
     'items': ['Vital signs', 'Wound dressing', 'Mobility assistance',
               'Fluid balance', 'Pressure area care', 'Pain assessment',
               'Blood glucose check', 'Oxygen therapy']},
    {'key': 'vitals_definitions', 'name': 'Vitals definitions',
     'description': 'Measurements collected in a vital-sign set.',
     'items': ['Blood pressure', 'Heart rate', 'Respiratory rate',
               'Temperature', 'SpO2', 'Weight', 'Height', 'Pain score',
               'Blood glucose', 'GCS']},
    {'key': 'chart_time_frames', 'name': 'Chart time frames',
     'description': 'Time windows offered by the vitals chart.',
     'items': [('Last 24 hours', '24h'), ('Last 48 hours', '48h'),
               ('Last 7 days', '7d'), ('Last 30 days', '30d'),
               ('All time', 'all')]},
    {'key': 'document_types', 'name': 'Document types',
     'description': 'Clinical documents that can be issued.',
     'items': ['Discharge summary', 'Referral letter', 'Consent form',
               'Medical certificate', 'Death certificate',
               'Visit summary']},
    {'key': 'codewords', 'name': 'Codewords',
     'description': 'Suggested identity-verification words.',
     'items': ['Desert', 'Falcon', 'Harbour', 'Lantern', 'Meadow',
               'Orchard', 'River', 'Summit', 'Willow']},
]


def _tenant_id():
    try:
        from hms.services.qf_tenancy import tenant_owned, current_tenant_id
        if tenant_owned(Catalog):
            return current_tenant_id()
    except Exception:
        return None
    return None


def _scoped_catalog_query(key=None, tenant_id=None):
    q = Catalog.query
    try:
        from hms.services.qf_tenancy import tenant_owned
        if tenant_owned(Catalog):
            tid = tenant_id if tenant_id is not None else _tenant_id()
            if tid is None:
                return q.filter(Catalog.id == -1)
            q = q.filter_by(tenant_id=tid)
    except Exception:
        pass
    if key is not None:
        q = q.filter_by(key=key)
    return q


def ensure_catalogs(tenant_id=None) -> None:
    """Seed the default catalogs once; never overwrite tenant edits."""
    try:
        try:
            from hms.services.qf_tenancy import tenant_owned
            scoped = tenant_owned(Catalog)
        except Exception:
            scoped = False
            tenant_owned = lambda m: False
        tid = tenant_id if tenant_id is not None else (_tenant_id() if scoped else None)
        if scoped and tid is None:
            return
        created = False
        for order, spec in enumerate(DEFAULT_CATALOGS):
            q = Catalog.query.filter_by(key=spec['key'])
            if scoped:
                q = q.filter_by(tenant_id=tid)
            if q.first() is not None:
                continue
            catalog = Catalog(key=spec['key'], name=spec['name'],
                              description=spec.get('description'),
                              scope=spec.get('scope', 'clinical'),
                              sort_order=order, is_active=True)
            if scoped:
                catalog.tenant_id = tid
            db.session.add(catalog)
            db.session.flush()
            for index, item in enumerate(spec['items']):
                if isinstance(item, tuple):
                    name, code = item
                else:
                    name, code = item, ''
                row = CatalogItem(
                    catalog_id=catalog.id, name=name, code=code or '',
                    sort_order=index, is_active=True)
                if tenant_owned(CatalogItem):
                    row.tenant_id = tid
                db.session.add(row)
            created = True
        if created:
            db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed clinical catalogs')


def catalog_item_names(key: str) -> list[str]:
    ensure_catalogs()
    catalog = _scoped_catalog_query(key).first()
    if catalog is None:
        return []
    return [item.name for item in catalog.items if item.is_active]
