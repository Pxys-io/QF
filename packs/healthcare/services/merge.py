"""Duplicate-patient merge: preview counts and transactional reassignment."""
from __future__ import annotations

from hms.extensions import db
from hms.models import (Appointment, Bed, Billing, BloodRequest,
                        ChatRoom, Claim, ClinicalCertificate, Encounter,
                        LaboratoryTest, MedicalRecord, Patient,
                        PatientProfileEntry, Payment, PharmacyDispense,
                        PriorAuthorization, RadiologyOrder, Referral,
                        ResultView, ServiceQueue, WorkflowInstance)

# Tables reassigned from the duplicate to the surviving patient.
MERGE_TABLES = [
    (Encounter, 'Visits'),
    (Appointment, 'Appointments'),
    (MedicalRecord, 'Medical records'),
    (LaboratoryTest, 'Laboratory orders'),
    (RadiologyOrder, 'Imaging orders'),
    (BloodRequest, 'Blood requests'),
    (PharmacyDispense, 'Dispense lines'),
    (Billing, 'Invoices'),
    (Payment, 'Payments'),
    (Claim, 'Claims'),
    (PriorAuthorization, 'Prior authorizations'),
    (Referral, 'Referrals'),
    (ServiceQueue, 'Queue entries'),
    (ResultView, 'Result views'),
    (ClinicalCertificate, 'Certificates'),
    (PatientProfileEntry, 'Clinical profile entries'),
    (ChatRoom, 'Chat rooms'),
    (WorkflowInstance, 'Workflow instances'),
]


def merge_counts(patient_id: int) -> dict:
    counts = {}
    for model, label in MERGE_TABLES:
        counts[model.__tablename__] = {
            'label': label,
            'count': model.query.filter_by(patient_id=patient_id).count(),
        }
    counts['beds'] = {'label': 'Beds occupied',
                      'count': Bed.query.filter_by(patient_id=patient_id).count()}
    return counts


def merge_patients(target: Patient, duplicate: Patient) -> dict:
    """Move every record from duplicate onto target, then deactivate it."""
    if target.id == duplicate.id:
        raise ValueError('Choose two different patients.')
    moved = {}
    for model, label in MERGE_TABLES:
        count = (db.session.query(model)
                 .filter(model.patient_id == duplicate.id)
                 .update({'patient_id': target.id}, synchronize_session=False))
        if count:
            moved[label] = count
    released = (db.session.query(Bed)
                .filter(Bed.patient_id == duplicate.id)
                .update({'status': 'available', 'patient_id': None,
                         'encounter_id': None}, synchronize_session=False))
    if released:
        moved['Beds released'] = released

    # Keep the one-open-draft-bill invariant when both records had a draft.
    drafts = (Billing.query.filter_by(patient_id=target.id,
                                      payment_status='draft')
              .order_by(Billing.id).all())
    if len(drafts) > 1:
        keeper = drafts[0]
        for extra in drafts[1:]:
            if float(extra.paid_amount or 0) > 0:
                continue
            services = list(keeper.services or []) + list(extra.services or [])
            keeper.services = services
            keeper.total_amount = sum(float(item.get('total') or 0)
                                      for item in services)
            db.session.delete(extra)
            moved['Draft invoices combined'] = moved.get(
                'Draft invoices combined', 0) + 1

    duplicate.is_active = False
    db.session.flush()
    return {'moved': moved, 'duplicate': duplicate.id, 'target': target.id}
