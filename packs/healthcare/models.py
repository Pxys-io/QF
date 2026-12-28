"""Healthcare ORM mapping.

This is an external connector pack: the core owns only the generic ORM models.
The classes register into the shared SQLAlchemy metadata and (through the pack
loader) onto ``hms.models`` so existing QF model-name resolution keeps working.
"""
from hms.extensions import db
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Numeric
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP

class Clinic(db.Model):
    """A clinic / department with its own opening hours and slot length."""
    __tablename__ = 'clinics'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(100), nullable=False)
    display_name = Column(String(200), nullable=False)
    description = Column(Text)
    open_time = Column(String(5), default='09:00')
    close_time = Column(String(5), default='17:00')
    slot_minutes = Column(Integer, default=30)
    working_days = Column(String(30), default='0,1,2,3,4')  # Mon=0 .. Sun=6
    schedule_yaml = Column(Text)  # optional YAML scheduling rules
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class ClinicHoliday(db.Model):
    """A date on which a clinic is closed (public holiday, closure, etc.)."""
    __tablename__ = 'clinic_holidays'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    clinic_id = Column(Integer, db.ForeignKey('clinics.id'), nullable=False, index=True)
    holiday_date = Column(Date, nullable=False, index=True)
    name = Column(String(200))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    clinic = db.relationship('Clinic', backref=db.backref('holidays', cascade='all, delete-orphan'))


class ClinicalCode(db.Model):
    """Cached clinical terminology (ICD-10-CM, ICD-11, HCPCS, WHO ICHI).

    Remote dictionaries are fetched on demand and persisted here so the
    pickers keep working when the network is unavailable.
    """
    __tablename__ = 'clinical_codes'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    system = Column(String(30), nullable=False, index=True)
    code = Column(String(50), nullable=False, index=True)
    description = Column(String(500), nullable=False)
    source = Column(String(100))
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('system', 'code', name='uq_clinical_code_system_code'),
    )


class ChatRoom(db.Model):
    """Encounter-centric conversation room.

    One room can exist per visit; rooms survive discharge so the clinical
    record keeps its communication transcript.
    """
    __tablename__ = 'chat_rooms'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(200), nullable=False)
    room_type = Column(String(30), default='patient', index=True)
    patient_id = Column(Integer, db.ForeignKey('patients.id'), index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'),
                          index=True)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    last_message_at = Column(TIMESTAMP)
    is_archived = Column(Boolean, default=False)

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    messages = db.relationship('ChatMessage', backref='room',
                               cascade='all, delete-orphan',
                               order_by='ChatMessage.created_at')
    participants = db.relationship('ChatParticipant', backref='room',
                                   cascade='all, delete-orphan')


class ChatMessage(db.Model):
    __tablename__ = 'chat_messages'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    room_id = Column(Integer, db.ForeignKey('chat_rooms.id'), nullable=False,
                     index=True)
    user_id = Column(Integer, db.ForeignKey('users.id'))
    body = Column(Text, nullable=False)
    message_type = Column(String(20), default='text')
    created_at = Column(TIMESTAMP, default=func.current_timestamp(), index=True)

    author = db.relationship('User', foreign_keys=[user_id])


class ChatParticipant(db.Model):
    __tablename__ = 'chat_participants'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    room_id = Column(Integer, db.ForeignKey('chat_rooms.id'), nullable=False,
                     index=True)
    user_id = Column(Integer, db.ForeignKey('users.id'), nullable=False,
                     index=True)
    last_read_at = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('room_id', 'user_id', name='uq_chat_participant'),
    )


class Medication(db.Model):
    """Prescribable medication dictionary (table-driven, not hardcoded UI)."""
    __tablename__ = 'medications'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(200), nullable=False)
    generic_name = Column(String(200))
    form = Column(String(50))
    strength = Column(String(50))
    atc_code = Column(String(20))
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class PharmacyStock(db.Model):
    """Stock batch held by a pharmacy dispensary."""
    __tablename__ = 'pharmacy_stock'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    medication_id = Column(Integer, db.ForeignKey('medications.id'), nullable=False,
                           index=True)
    dispensary = Column(String(100), default='Main pharmacy', index=True)
    batch = Column(String(80))
    quantity = Column(Integer, default=0, nullable=False)
    reorder_level = Column(Integer, default=10)
    expiry_date = Column(Date)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    medication = db.relationship('Medication', foreign_keys=[medication_id])


class PharmacyStockMovement(db.Model):
    """Append-only stock ledger for receive, adjust, transfer and dispense."""
    __tablename__ = 'pharmacy_stock_movements'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    stock_id = Column(Integer, db.ForeignKey('pharmacy_stock.id'), index=True)
    medication_id = Column(Integer, db.ForeignKey('medications.id'), index=True)
    dispensary = Column(String(100))
    movement_type = Column(String(30), nullable=False)
    quantity = Column(Integer, nullable=False)  # signed: receive +, dispense -
    reference = Column(String(120))
    notes = Column(Text)
    user_id = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    stock = db.relationship('PharmacyStock', foreign_keys=[stock_id])
    medication = db.relationship('Medication', foreign_keys=[medication_id])


class PharmacyDispense(db.Model):
    """One prescription line awaiting, partially or fully dispensed."""
    __tablename__ = 'pharmacy_dispenses'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    medical_record_id = Column(Integer, db.ForeignKey('medical_records.id'),
                               index=True)
    medication_id = Column(Integer, db.ForeignKey('medications.id'), index=True)
    medication_name = Column(String(200), nullable=False)
    dosage = Column(String(120))
    route = Column(String(50))
    frequency = Column(String(120))
    duration = Column(String(120))
    instructions = Column(Text)
    quantity_ordered = Column(Integer, default=1, nullable=False)
    quantity_dispensed = Column(Integer, default=0, nullable=False)
    status = Column(String(30), default='pending', index=True)
    dispensary = Column(String(100), default='Main pharmacy')
    prepared_by = Column(Integer, db.ForeignKey('users.id'))
    prepared_at = Column(TIMESTAMP)
    dispensed_by = Column(Integer, db.ForeignKey('users.id'))
    dispensed_at = Column(TIMESTAMP)
    notes = Column(Text)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id],
                              backref='dispenses')
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    medical_record = db.relationship('MedicalRecord',
                                     foreign_keys=[medical_record_id])
    medication = db.relationship('Medication', foreign_keys=[medication_id])
    dispenser = db.relationship('User', foreign_keys=[dispensed_by])
    administrations = db.relationship(
        'MedicationAdministration',
        foreign_keys='MedicationAdministration.dispense_id',
        back_populates='dispense',
        order_by='MedicationAdministration.administered_at')


class MedicationAdministration(db.Model):
    """Ward administration record: given, held, refused or not given."""
    __tablename__ = 'medication_administrations'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    dispense_id = Column(Integer, db.ForeignKey('pharmacy_dispenses.id'),
                         index=True)
    medication_name = Column(String(200), nullable=False)
    dose = Column(String(120))
    route = Column(String(50))
    status = Column(String(30), default='given', index=True)
    reason = Column(Text)
    notes = Column(Text)
    administered_by = Column(Integer, db.ForeignKey('users.id'))
    administered_at = Column(TIMESTAMP, default=func.current_timestamp(),
                             index=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    dispense = db.relationship('PharmacyDispense', foreign_keys=[dispense_id],
                               back_populates='administrations')
    user = db.relationship('User', foreign_keys=[administered_by])


class LabTestType(db.Model):
    """Laboratory test catalogue, including structured result fields."""
    __tablename__ = 'lab_test_types'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(200), nullable=False)
    code = Column(String(30))  # LOINC where available
    category = Column(String(100))
    specimen = Column(String(100))
    fasting_required = Column(Boolean, default=False)
    instructions = Column(Text)
    result_fields = Column(JSON)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class ServiceCatalog(db.Model):
    """Billable service catalogue used by the billing module."""
    __tablename__ = 'service_catalog'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    code = Column(String(30), nullable=False)
    name = Column(String(200), nullable=False)
    category = Column(String(100))
    unit_price = Column(Numeric(12, 2), default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class Payer(db.Model):
    """Insurance payer / financial responsibility party."""
    __tablename__ = 'payers'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(200), nullable=False)
    code = Column(String(30))
    contact = Column(String(200))
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class PriorAuthorization(db.Model):
    """Pre-authorization request for a service."""
    __tablename__ = 'prior_authorizations'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    payer_id = Column(Integer, db.ForeignKey('payers.id'))
    service_code = Column(String(30))
    service_name = Column(String(200), nullable=False)
    status = Column(String(20), default='pending', index=True)
    auth_number = Column(String(60))
    requested_at = Column(TIMESTAMP, default=func.current_timestamp())
    decided_at = Column(TIMESTAMP)
    valid_until = Column(Date)
    amount = Column(Numeric(12, 2), default=0)
    notes = Column(Text)
    created_by = Column(Integer, db.ForeignKey('users.id'))

    patient = db.relationship('Patient', backref='prior_authorizations')
    payer = db.relationship('Payer')


class Claim(db.Model):
    """Insurance claim / receivable for a patient encounter."""
    __tablename__ = 'claims'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    claim_number = Column(String(50), nullable=False)
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    payer_id = Column(Integer, db.ForeignKey('payers.id'))
    billing_id = Column(Integer, db.ForeignKey('billing.id'))
    status = Column(String(20), default='draft', index=True)
    total_amount = Column(Numeric(12, 2), default=0)
    approved_amount = Column(Numeric(12, 2), default=0)
    denial_reason = Column(Text)
    scrub_notes = Column(Text)
    submitted_at = Column(TIMESTAMP)
    last_response_at = Column(TIMESTAMP)
    resubmission_count = Column(Integer, default=0)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))

    patient = db.relationship('Patient', backref='claims')
    payer = db.relationship('Payer')
    billing = db.relationship('Billing')
    lines = db.relationship('ClaimLine', back_populates='claim', cascade='all, delete-orphan')
    events = db.relationship('ClaimEvent', back_populates='claim', cascade='all, delete-orphan',
                             order_by='ClaimEvent.created_at')


class ClaimLine(db.Model):
    __tablename__ = 'claim_lines'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    claim_id = Column(Integer, db.ForeignKey('claims.id'), nullable=False, index=True)
    service_code = Column(String(30))
    description = Column(String(200), nullable=False)
    quantity = Column(Integer, default=1)
    unit_price = Column(Numeric(12, 2), default=0)
    total = Column(Numeric(12, 2), default=0)
    trigger_source = Column(String(60))

    claim = db.relationship('Claim', back_populates='lines')


class ClaimEvent(db.Model):
    __tablename__ = 'claim_events'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    claim_id = Column(Integer, db.ForeignKey('claims.id'), nullable=False, index=True)
    event_type = Column(String(40), nullable=False)
    status = Column(String(20))
    message = Column(Text)
    user_id = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    claim = db.relationship('Claim', back_populates='events')


class ChargeRule(db.Model):
    """Maps clinical events to billable service codes."""
    __tablename__ = 'charge_rules'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    trigger_key = Column(String(120), nullable=False)
    service_code = Column(String(30), nullable=False)
    requires_auth = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class Encounter(db.Model):
    """Unified clinical encounter.

    encounter_type: outpatient | home_consultation | er | inpatient
    ER uses triage/zone; inpatient uses ward/bed. Outpatient and home visits
    share the same table so patient context and billing stay consistent.
    """
    __tablename__ = 'encounters'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    encounter_number = Column(String(50), nullable=False)
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    encounter_type = Column(String(30), nullable=False, index=True)
    status = Column(String(30), default='active', index=True)
    doctor_id = Column(Integer, db.ForeignKey('users.id'))
    department_id = Column(Integer, db.ForeignKey('clinics.id'))
    chief_complaint = Column(Text)
    notes = Column(Text)

    # ER workflow
    arrival_time = Column(TIMESTAMP, default=func.current_timestamp())
    triage_level = Column(Integer)  # 1 resuscitation .. 5 non-urgent
    triage_notes = Column(Text)
    zone = Column(String(30))  # waiting, triage, resuscitation, short_stay, er_icu, suturing, imaging, labs
    vital_signs = Column(JSON)
    arrival_mode = Column(String(80))
    mobility = Column(String(80))
    consciousness = Column(String(80))

    # Admission workflow
    ward = Column(String(100))
    bed = Column(String(50))
    admitted_at = Column(TIMESTAMP)
    discharged_at = Column(TIMESTAMP)
    parent_encounter_id = Column(Integer, db.ForeignKey('encounters.id'))
    disposition = Column(String(50))
    disposition_notes = Column(Text)

    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    patient = db.relationship('Patient', backref='encounters')
    doctor = db.relationship('User', foreign_keys=[doctor_id])
    department = db.relationship('Clinic')
    parent = db.relationship('Encounter', remote_side=[id])
    events = db.relationship('EncounterEvent', back_populates='encounter',
                             cascade='all, delete-orphan', order_by='EncounterEvent.created_at')


class EncounterEvent(db.Model):
    __tablename__ = 'encounter_events'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), nullable=False, index=True)
    event_type = Column(String(40), nullable=False)
    message = Column(Text)
    user_id = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    encounter = db.relationship('Encounter', back_populates='events')


class Patient(db.Model):
    __tablename__ = 'patients'
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_number = Column(String(50), nullable=False)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    date_of_birth = Column(Date, nullable=False)
    gender = Column(String(10))
    phone = Column(String(20))
    email = Column(String(100))
    address = Column(JSON)
    emergency_contact = Column(JSON)
    insurance_info = Column(JSON)
    medical_record_number = Column(String(50))
    codeword = Column(String(80))
    registration_date = Column(TIMESTAMP, default=func.current_timestamp())
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    # System meta-table audit/soft-delete columns (Plan 21: the physical schema
    # is QF-owned; the dynamic MetaTable layer extends these tables).
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    is_deleted = Column(Boolean, default=False)
    deleted_at = Column(TIMESTAMP)
    deleted_by = Column(Integer, db.ForeignKey('users.id'))

class VitalObservation(db.Model):
    """One set of vital signs measured at a point in time."""
    __tablename__ = 'vital_observations'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    measured_at = Column(TIMESTAMP, default=func.current_timestamp(), index=True)
    temperature = Column(db.Float)
    pulse = Column(Integer)
    respiratory_rate = Column(Integer)
    systolic = Column(Integer)
    diastolic = Column(Integer)
    spo2 = Column(Integer)
    weight = Column(db.Float)
    height = Column(db.Float)
    pain_score = Column(Integer)
    gcs = Column(Integer)
    notes = Column(Text)
    recorded_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    user = db.relationship('User', foreign_keys=[recorded_by])


class NursingOrder(db.Model):
    """Nursing task/order with perform/not-perform logging."""
    __tablename__ = 'nursing_orders'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    title = Column(String(200), nullable=False)
    instructions = Column(Text)
    frequency = Column(String(120))
    start_date = Column(Date)
    end_date = Column(Date)
    status = Column(String(30), default='active', index=True)
    ordered_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    logs = db.relationship('NursingOrderLog', backref='order',
                           cascade='all, delete-orphan',
                           order_by='NursingOrderLog.logged_at')


class NursingOrderLog(db.Model):
    __tablename__ = 'nursing_order_logs'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    order_id = Column(Integer, db.ForeignKey('nursing_orders.id'),
                      nullable=False, index=True)
    action = Column(String(30), nullable=False)
    notes = Column(Text)
    logged_by = Column(Integer, db.ForeignKey('users.id'))
    logged_at = Column(TIMESTAMP, default=func.current_timestamp(), index=True)

    user = db.relationship('User', foreign_keys=[logged_by])


class PatientProfileEntry(db.Model):
    """Editable longitudinal clinical profile item.

    One table serves allergies, symptoms, infections, lifestyle factors, risk
    flags, diagnoses and free clinical notes so the chart can treat them as
    one editable card feed.
    """
    __tablename__ = 'patient_profile_entries'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    category = Column(String(40), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    code = Column(String(80))
    severity = Column(String(30))
    status = Column(String(30), default='active', index=True)
    onset_date = Column(Date)
    notes = Column(Text)
    recorded_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id],
                              backref='profile_entries')
    recorder = db.relationship('User', foreign_keys=[recorded_by])


class Appointment(db.Model):
    __tablename__ = 'appointments'
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'))
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    doctor_id = Column(Integer, db.ForeignKey('users.id'))
    department_id = Column(Integer)
    appointment_date = Column(TIMESTAMP, nullable=False)
    duration_minutes = Column(Integer, default=30)
    appointment_type = Column(String(50))
    status = Column(String(20), default='scheduled')
    notes = Column(Text)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    # System meta-table audit columns (see Patient for the Plan 21 rationale).
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())
    updated_by = Column(Integer, db.ForeignKey('users.id'))
    
    # Relationships
    patient = db.relationship('Patient', backref='appointments')
    doctor = db.relationship('User', foreign_keys=[doctor_id], backref='doctor_appointments')
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id],
                                backref='appointments')

class MedicalRecord(db.Model):
    __tablename__ = 'medical_records'
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'))
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    doctor_id = Column(Integer, db.ForeignKey('users.id'))
    visit_date = Column(TIMESTAMP, default=func.current_timestamp())
    chief_complaint = Column(Text)
    diagnosis = Column(JSON)
    procedures = Column(JSON)
    treatment_plan = Column(Text)
    treatment_codes = Column(JSON)
    medications = Column(JSON)
    vital_signs = Column(JSON)
    notes = Column(Text)
    attachments = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    # Relationships
    patient = db.relationship('Patient', backref='medical_records')
    doctor = db.relationship('User', foreign_keys=[doctor_id], backref='medical_records')
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id],
                                backref='medical_records')

class LaboratoryTest(db.Model):
    __tablename__ = 'laboratory_tests'
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'))
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    ordered_by = Column(Integer, db.ForeignKey('users.id'))
    test_type = Column(String(100), nullable=False)
    priority = Column(String(20), default='routine')
    test_date = Column(TIMESTAMP, default=func.current_timestamp())
    results = Column(JSON)
    reference_ranges = Column(JSON)
    status = Column(String(20), default='pending')
    lab_technician_id = Column(Integer, db.ForeignKey('users.id'))
    notes = Column(Text)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    
    # Relationships
    patient = db.relationship('Patient', backref='lab_tests')
    ordering_doctor = db.relationship('User', foreign_keys=[ordered_by])
    technician = db.relationship('User', foreign_keys=[lab_technician_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id],
                                backref='lab_tests')

class Billing(db.Model):
    __tablename__ = 'billing'
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'))
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    invoice_number = Column(String(50), nullable=False)
    invoice_date = Column(Date, default=func.current_date())
    total_amount = Column(Numeric(12, 2), nullable=False)
    paid_amount = Column(Numeric(12, 2), default=0)
    payment_status = Column(String(20), default='pending')
    due_date = Column(Date)
    services = Column(JSON)
    insurance_claim_id = Column(Integer)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))
    
    # Relationships
    patient = db.relationship('Patient', backref='bills')
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id],
                                backref='bills')


class Payment(db.Model):
    """Cash, deposit, insurance, CBHI, credit and refund ledger entry."""
    __tablename__ = 'payments'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False,
                        index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    bill_id = Column(Integer, db.ForeignKey('billing.id'), index=True)
    receipt_number = Column(String(60), nullable=False)
    direction = Column(String(20), default='payment', index=True)
    amount = Column(Numeric(12, 2), nullable=False)
    method = Column(String(30), default='cash', index=True)
    payer_type = Column(String(30))
    payer_name = Column(String(200))
    payer_reference = Column(String(120))
    notes = Column(Text)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        index=True)

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    bill = db.relationship('Billing', foreign_keys=[bill_id],
                           backref='payments')
    creator = db.relationship('User', foreign_keys=[created_by])

# Audit Log Model
class Referral(db.Model):
    """FMOH WF-05/06/07 referral, feedback and internal handoff."""
    __tablename__ = 'referrals'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    direction = Column(String(20), nullable=False, index=True)  # in, out, feedback
    patient_id = Column(Integer, db.ForeignKey('patients.id'), index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    patient_name = Column(String(200))
    facility = Column(String(200))
    referral_number = Column(String(80))
    referral_date = Column(TIMESTAMP, default=func.current_timestamp())
    mode = Column(String(30), default='routine')
    emergency = Column(Boolean, default=False)
    communication_flag = Column(Boolean, default=False)
    findings = Column(Text)
    diagnosis = Column(Text)
    treatment = Column(Text)
    reason = Column(Text)
    followed_by = Column(String(200))
    status = Column(String(30), default='recorded', index=True)
    parent_referral_id = Column(Integer, db.ForeignKey('referrals.id'))
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])


class ServiceQueue(db.Model):
    """Chronological service-area queue used by WF-08."""
    __tablename__ = 'service_queues'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    service_area_id = Column(Integer, db.ForeignKey('clinics.id'), index=True)
    queue_type = Column(String(40), default='opd', index=True)
    arrival_time = Column(TIMESTAMP, default=func.current_timestamp(), index=True)
    priority = Column(String(20), default='routine')
    status = Column(String(30), default='waiting', index=True)
    called_by = Column(Integer, db.ForeignKey('users.id'))
    called_at = Column(TIMESTAMP)
    completed_at = Column(TIMESTAMP)
    notes = Column(Text)

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    service_area = db.relationship('Clinic', foreign_keys=[service_area_id])


class RadiologyExam(db.Model):
    """Configured radiology procedure with a daily quota and report template."""
    __tablename__ = 'radiology_exams'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(160), nullable=False)
    modality = Column(String(80), nullable=False)
    body_part = Column(String(120), nullable=False)
    quota_per_day = Column(Integer, default=0)  # 0 = unlimited
    report_template = Column(Text)
    prep_instructions = Column(Text)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (db.UniqueConstraint('name', name='uq_radiology_exam_name'),)


class RadiologyOrder(db.Model):
    """Radiology order and report lifecycle (WF-17)."""
    __tablename__ = 'radiology_orders'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    exam_id = Column(Integer, db.ForeignKey('radiology_exams.id'), index=True)
    modality = Column(String(80), nullable=False)
    body_part = Column(String(120), nullable=False)
    urgency = Column(String(20), default='routine')
    status = Column(String(30), default='ordered', index=True)
    appointment_date = Column(Date)
    report = Column(Text)
    image_path = Column(String(500))
    notes = Column(Text)
    ordered_by = Column(Integer, db.ForeignKey('users.id'))
    reported_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    reported_at = Column(TIMESTAMP)

    patient = db.relationship('Patient', foreign_keys=[patient_id],
                              backref='radiology_orders')
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    exam = db.relationship('RadiologyExam', foreign_keys=[exam_id])


class BloodRequest(db.Model):
    """Blood product request and unit status (WF-18)."""
    __tablename__ = 'blood_requests'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    blood_type = Column(String(10), nullable=False)
    product = Column(String(40), default='packed cells')
    units = Column(Integer, default=1)
    urgency = Column(String(20), default='routine')
    availability = Column(String(30), default='unknown')
    status = Column(String(30), default='requested', index=True)
    notes = Column(Text)
    requested_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])


class ResultView(db.Model):
    """Audited result notification/view event (WF-19)."""
    __tablename__ = 'result_views'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), nullable=False, index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    result_type = Column(String(40), nullable=False)
    result_reference = Column(String(120), nullable=False)
    notification_sent = Column(Boolean, default=False)
    viewed = Column(Boolean, default=True)
    provenance = Column(String(200))
    notes = Column(Text)
    viewed_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])


class Ward(db.Model):
    """Physical ward inside a department."""
    __tablename__ = 'wards'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(120), nullable=False)
    department_id = Column(Integer, db.ForeignKey('clinics.id'), index=True)
    floor = Column(String(40))
    description = Column(String(300))
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    department = db.relationship('Clinic', foreign_keys=[department_id])
    rooms = db.relationship('Room', backref='ward', cascade='all, delete-orphan',
                            order_by='Room.number')


class Room(db.Model):
    """Room inside a ward."""
    __tablename__ = 'rooms'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    ward_id = Column(Integer, db.ForeignKey('wards.id'), nullable=False,
                     index=True)
    number = Column(String(40), nullable=False)
    room_type = Column(String(30), default='general')
    capacity = Column(Integer, default=1)
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('ward_id', 'number', name='uq_room_ward_number'),
    )


class Bed(db.Model):
    """Ward/bed inventory and active assignment (WF-13/14)."""
    __tablename__ = 'beds'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    ward = Column(String(100), nullable=False, index=True)
    ward_id = Column(Integer, db.ForeignKey('wards.id'), index=True)
    room_id = Column(Integer, db.ForeignKey('rooms.id'), index=True)
    bed_number = Column(String(50), nullable=False)
    bed_type = Column(String(30), default='standard')
    status = Column(String(30), default='available', index=True)
    is_active = Column(Boolean, default=True)
    patient_id = Column(Integer, db.ForeignKey('patients.id'), index=True)
    encounter_id = Column(Integer, db.ForeignKey('encounters.id'), index=True)
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())

    patient = db.relationship('Patient', foreign_keys=[patient_id])
    encounter = db.relationship('Encounter', foreign_keys=[encounter_id])
    ward_ref = db.relationship('Ward', foreign_keys=[ward_id], backref='beds')
    room_ref = db.relationship('Room', foreign_keys=[room_id], backref='beds')

    __table_args__ = (db.UniqueConstraint('ward', 'bed_number', name='uq_bed_ward_number'),)


class ClinicalCertificate(db.Model):
    """Issued clinical/administrative certificate for WF-20."""
    __tablename__ = 'clinical_certificates'

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    patient_id = Column(Integer, db.ForeignKey('patients.id'), index=True)
    certificate_type = Column(String(80), nullable=False)
    content = Column(Text)
    signer = Column(String(200))
    status = Column(String(30), default='issued')
    issued_at = Column(TIMESTAMP, default=func.current_timestamp())
    created_by = Column(Integer, db.ForeignKey('users.id'))

    patient = db.relationship('Patient', foreign_keys=[patient_id])


