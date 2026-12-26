"""Clinical Qrokflow commands: appointments, records, labs, clinics and leave."""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from hms.capabilities.registry import WorkflowError, command
from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.models import (Appointment, Clinic, ClinicHoliday, Encounter,
                        LabTestType, LaboratoryTest, MedicalRecord, Patient,
                        Role, User)
from packs.healthcare.services.dictionaries import ensure_lab_test_types
from packs.healthcare.services.encounters import ensure_encounter, record_event
from packs.healthcare.services.pharmacy import (create_dispense_lines,
                                   reset_pending_dispense_lines)
from packs.healthcare.services.queue import enqueue
from packs.healthcare.services.scheduling import (default_schedule_yaml, sessions_for_date,
                                     validate_schedule)
from hms.utils import has_permission, log_audit_event


def _may(actor, permission):
    """System callers (no actor) keep full access; a user is capability-checked."""
    return actor is None or has_permission(actor, permission)


def _require(actor, permission,
             message='You do not have permission to perform this action.'):
    if actor is not None and not has_permission(actor, permission):
        raise WorkflowError(message)


def _int(value, label):
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(f'{label} is required.') from exc


def _date(value, label='Date'):
    if not value:
        raise WorkflowError(f'{label} is required.')
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise WorkflowError(f'{label} must use YYYY-MM-DD.') from exc


def _datetime(date_value, time_value, label='Appointment'):
    if not date_value or not time_value:
        raise WorkflowError(f'{label} date and time are required.')
    try:
        return datetime.fromisoformat(f'{date_value}T{time_value}')
    except ValueError as exc:
        raise WorkflowError(f'{label} must use a valid date and time.') from exc


def _list(data, key):
    value = data.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _auto_charge(patient_id, trigger_key, description, user_id, quantity=1):
    try:
        from packs.healthcare.services.rcm import capture_charge
        patient = db.session.get(Patient, patient_id)
        if patient:
            capture_charge(patient, trigger_key, description=description,
                           quantity=quantity, user_id=user_id)
    except Exception:
        db.session.rollback()
        logging.exception('RCM auto charge capture failed for %s', trigger_key)


def _conflict(doctor_id, start, duration, exclude_id=None):
    end = start + timedelta(minutes=duration)
    day_start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    query = Appointment.query.filter(
        Appointment.doctor_id == doctor_id,
        Appointment.appointment_date >= day_start,
        Appointment.appointment_date < day_start + timedelta(days=1),
        Appointment.status.in_(['scheduled', 'confirmed', 'in_progress', 'blocked']))
    if exclude_id:
        query = query.filter(Appointment.id != exclude_id)
    for existing in query.all():
        existing_end = existing.appointment_date + timedelta(
            minutes=existing.duration_minutes or 30)
        if existing.appointment_date < end and existing_end > start:
            raise WorkflowError('That doctor already has an appointment in this slot.')


def _doctors():
    return (User.query.join(Role)
            .filter(User.active.is_(True), db.func.lower(Role.name) == 'doctor')
            .order_by(User.last_name, User.first_name).all())


@domain_command('domain.clinical', 'appointment.create')
def create_appointment(context, data):
    actor = context.get('actor')
    doctor_id = _int(data.get('doctor_id'), 'Doctor')
    patient_id = _int(data.get('patient_id'), 'Patient')
    start = _datetime(data.get('appointment_date'), data.get('appointment_time'))
    duration = int(data.get('duration_minutes') or 30)
    _conflict(doctor_id, start, duration)
    doctor = db.session.get(User, doctor_id)
    clinic_id = data.get('clinic_id') or (doctor.department_id if doctor else None)
    appointment = Appointment(
        patient_id=patient_id,
        doctor_id=doctor_id,
        appointment_date=start,
        duration_minutes=duration,
        appointment_type=data.get('appointment_type') or 'consultation',
        department_id=int(clinic_id) if clinic_id else None,
        status=data.get('status') or 'scheduled',
        notes=data.get('notes'),
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(appointment)
    db.session.flush()
    log_audit_event('appointments', appointment.id, 'CREATE', new_values={
        'patient_id': patient_id, 'doctor_id': doctor_id,
        'appointment_date': start.isoformat(),
    }, user_id=getattr(actor, 'id', None))
    kind = appointment.appointment_type.replace(' ', '_')
    _auto_charge(patient_id, f'appointment:{kind}',
                 f'{kind.replace("_", " ").title()} appointment',
                 getattr(actor, 'id', None))
    return {'appointment_id': appointment.id, 'patient_id': patient_id}


@domain_command('domain.clinical', 'appointment.update')
def update_appointment(context, data):
    actor = context.get('actor')
    appointment = db.session.get(Appointment, _int(data.get('appointment_id'), 'Appointment'))
    if appointment is None:
        raise WorkflowError('Appointment not found.')
    start = _datetime(data.get('appointment_date'), data.get('appointment_time'))
    duration = int(data.get('duration_minutes') or appointment.duration_minutes or 30)
    _conflict(appointment.doctor_id, start, duration, exclude_id=appointment.id)
    old = {'appointment_date': appointment.appointment_date.isoformat(),
           'status': appointment.status, 'notes': appointment.notes}
    appointment.appointment_date = start
    appointment.duration_minutes = duration
    if data.get('doctor_id'):
        appointment.doctor_id = int(data['doctor_id'])
    if data.get('clinic_id'):
        appointment.department_id = int(data['clinic_id'])
    appointment.appointment_type = data.get('appointment_type') or appointment.appointment_type
    appointment.status = data.get('status') or appointment.status
    appointment.notes = data.get('notes')
    log_audit_event('appointments', appointment.id, 'UPDATE', old_values=old,
                    new_values={'appointment_date': start.isoformat(),
                                'status': appointment.status,
                                'notes': appointment.notes},
                    user_id=getattr(actor, 'id', None))
    return {'appointment_id': appointment.id, 'patient_id': appointment.patient_id}


@domain_command('domain.clinical', 'appointment.checkin')
def checkin_appointment(context, data):
    """Move a booked appointment into the patient's active encounter."""
    actor = context.get('actor')
    appointment = db.session.get(Appointment, _int(data.get('appointment_id'), 'Appointment'))
    if appointment is None:
        raise WorkflowError('Appointment not found.')
    if appointment.status in ('cancelled', 'completed', 'no_show'):
        raise WorkflowError('This appointment cannot be checked in.')
    encounter = ensure_encounter(
        appointment.patient_id, 'outpatient', data={'encounter_id': appointment.encounter_id},
        actor=actor, doctor_id=appointment.doctor_id,
        department_id=appointment.department_id)
    appointment.encounter_id = encounter.id
    appointment.status = 'checked_in'
    queue_entry, _ = enqueue(appointment.patient_id, encounter.id, 'opd',
                             service_area_id=appointment.department_id)
    record_event(encounter, 'appointment_checkin',
                 f'Appointment {appointment.id} checked in.', actor)
    log_audit_event('appointments', appointment.id, 'UPDATE',
                    new_values={'status': 'checked_in',
                                'encounter_id': encounter.id},
                    user_id=getattr(actor, 'id', None))
    return {'appointment_id': appointment.id,
            'patient_id': appointment.patient_id,
            'encounter_id': encounter.id,
            'queue_id': queue_entry.id,
            'message': 'Appointment checked in and queued.'}


def _medical_payload(data, actor=None):
    vitals = {key: data.get(key) for key in
              ('blood_pressure', 'heart_rate', 'pulse', 'respiratory_rate',
               'temperature', 'weight', 'height', 'pain_score', 'spo2',
               'oxygen_saturation', 'gcs')
              if data.get(key)} if _may(actor, 'record_vitals') else {}
    diagnosis = []
    if data.get('primary_diagnosis'):
        diagnosis.append({'type': 'primary', 'system': 'ICD-10-CM',
                          'description': data['primary_diagnosis'],
                          'code': data.get('primary_diagnosis_code')})
    if data.get('secondary_diagnosis'):
        diagnosis.append({'type': 'secondary', 'system': 'ICD-10-CM',
                          'description': data['secondary_diagnosis'],
                          'code': data.get('secondary_diagnosis_code')})
    procedures = []
    descriptions = _list(data, 'procedure_description')
    codes = _list(data, 'procedure_code')
    systems = _list(data, 'procedure_system')
    notes = _list(data, 'procedure_notes')
    for index, description in enumerate(descriptions):
        if not (description or '').strip():
            continue
        procedures.append({
            'system': systems[index] if index < len(systems) and systems[index] else 'ichi',
            'code': (codes[index] if index < len(codes) else '').strip(),
            'description': description.strip(),
            'notes': (notes[index] if index < len(notes) else '').strip(),
        })
    treatment_codes = []
    descriptions = _list(data, 'treatment_code_description')
    codes = _list(data, 'treatment_code')
    notes = _list(data, 'treatment_code_notes')
    for index, description in enumerate(descriptions):
        if not (description or '').strip():
            continue
        treatment_codes.append({
            'system': 'ICHI',
            'code': (codes[index] if index < len(codes) else '').strip(),
            'description': description.strip(),
            'notes': (notes[index] if index < len(notes) else '').strip(),
        })
    medications = []
    if _may(actor, 'prescribe_medication'):
        names = _list(data, 'medication_name')
        dosages = _list(data, 'medication_dosage')
        routes = _list(data, 'medication_route')
        frequencies = _list(data, 'medication_frequency')
        durations = _list(data, 'medication_duration')
        quantities = _list(data, 'medication_quantity')
        instructions = _list(data, 'medication_instructions')
        for index, name in enumerate(names):
            if not (name or '').strip():
                continue
            try:
                quantity = int(quantities[index] or 1) if index < len(quantities) else 1
            except (TypeError, ValueError):
                quantity = 1
            medications.append({
                'name': name.strip(),
                'dosage': dosages[index] if index < len(dosages) else '',
                'route': routes[index] if index < len(routes) else '',
                'frequency': frequencies[index] if index < len(frequencies) else '',
                'duration': durations[index] if index < len(durations) else '',
                'instructions': (instructions[index]
                                 if index < len(instructions) else ''),
                'quantity': max(quantity, 1),
            })
    payload = {
        'diagnosis': diagnosis or None,
        'procedures': procedures or None,
        'treatment_codes': treatment_codes or None,
    }
    if _may(actor, 'record_vitals'):
        payload['vital_signs'] = vitals or None
    if _may(actor, 'prescribe_medication'):
        payload['medications'] = medications or None
    return payload


@domain_command('domain.clinical', 'medical_record.create')
def create_medical_record(context, data):
    actor = context.get('actor')
    _require(actor, 'create_medical_record')
    patient_id = _int(data.get('patient_id'), 'Patient')
    parsed = _medical_payload(data, actor)
    encounter = ensure_encounter(patient_id, 'outpatient', data=data, actor=actor)
    record = MedicalRecord(
        patient_id=patient_id,
        encounter_id=encounter.id,
        doctor_id=getattr(actor, 'id', None),
        chief_complaint=data.get('chief_complaint'),
        treatment_plan=data.get('treatment_plan'),
        notes=data.get('notes'),
        **parsed,
    )
    db.session.add(record)
    db.session.flush()
    create_dispense_lines(record, record.medications, patient_id, encounter.id)
    record_event(encounter, 'clinical_record',
                 f'Clinical record {record.id} saved.', actor)
    log_audit_event('medical_records', record.id, 'CREATE', new_values={
        'patient_id': patient_id, 'doctor_id': record.doctor_id,
        'encounter_id': encounter.id,
    }, user_id=getattr(actor, 'id', None))
    for procedure in record.procedures or []:
        _auto_charge(patient_id, f'procedure:{procedure.get("description", "procedure")}',
                     procedure.get('description', 'Procedure'), getattr(actor, 'id', None))
    return {'record_id': record.id, 'patient_id': patient_id,
            'encounter_id': encounter.id}


@domain_command('domain.clinical', 'medical_record.update')
def update_medical_record(context, data):
    actor = context.get('actor')
    _require(actor, 'edit_medical_record')
    record = db.session.get(MedicalRecord, _int(data.get('record_id'), 'Medical record'))
    if record is None:
        raise WorkflowError('Medical record not found.')
    parsed = _medical_payload(data, actor)
    record.chief_complaint = data.get('chief_complaint')
    record.treatment_plan = data.get('treatment_plan')
    record.notes = data.get('notes')
    for key, value in parsed.items():
        setattr(record, key, value)
    if 'medications' in parsed:
        reset_pending_dispense_lines(record, record.medications,
                                     record.patient_id, record.encounter_id)
    log_audit_event('medical_records', record.id, 'UPDATE',
                    new_values={'patient_id': record.patient_id},
                    user_id=getattr(actor, 'id', None))
    return {'record_id': record.id, 'patient_id': record.patient_id}


@domain_command('domain.clinical', 'lab.create')
def create_lab(context, data):
    actor = context.get('actor')
    _require(actor, 'create_lab_test')
    patient_id = _int(data.get('patient_id'), 'Patient')
    test_type = (data.get('test_type') or '').strip()
    if not test_type:
        raise WorkflowError('Test type is required.')
    encounter = ensure_encounter(patient_id, 'outpatient', data=data, actor=actor)
    lab = LaboratoryTest(patient_id=patient_id, encounter_id=encounter.id,
                         ordered_by=getattr(actor, 'id', None),
                         test_type=test_type, priority=data.get('priority') or 'routine',
                         notes=data.get('notes'), status='pending')
    db.session.add(lab)
    db.session.flush()
    enqueue(patient_id, encounter.id, 'laboratory',
            priority=lab.priority or 'routine')
    record_event(encounter, 'lab_order', f'Laboratory ordered: {test_type}.', actor)
    log_audit_event('laboratory_tests', lab.id, 'CREATE',
                    new_values={'patient_id': patient_id, 'test_type': test_type,
                                'encounter_id': encounter.id},
                    user_id=getattr(actor, 'id', None))
    _auto_charge(patient_id, f'lab:{test_type}', test_type, getattr(actor, 'id', None))
    return {'test_id': lab.id, 'patient_id': patient_id,
            'encounter_id': encounter.id}


@domain_command('domain.clinical', 'lab.bulk_create')
def bulk_lab_create(context, data):
    actor = context.get('actor')
    _require(actor, 'create_lab_test')
    patient_id = _int(data.get('patient_id'), 'Patient')
    group_urgency = data.get('group_urgency') or 'routine'
    group_notes = (data.get('group_notes') or '').strip()
    selections = []
    # Qrokflow selection_rows: each checked row points at indexed value/urgency/notes.
    for index in _list(data, 'tests__selected'):
        index = str(index)
        test_type = (data.get(f'tests__value_{index}') or '').strip()
        if not test_type:
            continue
        selections.append({
            'test_type': test_type,
            'urgency': (data.get(f'tests__urgency_{index}') or group_urgency),
            'notes': (data.get(f'tests__notes_{index}') or '').strip(),
        })
    if not selections:
        # Backwards compatibility for API/definition callers using test_type[].
        selected = [value for value in _list(data, 'test_type') if (value or '').strip()]
        urgencies = _list(data, 'item_urgency')
        notes = _list(data, 'item_notes')
        for index, test_type in enumerate(selected):
            selections.append({
                'test_type': test_type,
                'urgency': (urgencies[index] if index < len(urgencies)
                            and urgencies[index] else group_urgency),
                'notes': (notes[index] if index < len(notes) else '').strip(),
            })
    if not selections:
        raise WorkflowError('Select at least one laboratory test.')
    encounter = ensure_encounter(patient_id, 'outpatient', data=data, actor=actor)
    created = 0
    for item in selections:
        combined = ' | '.join(part for part in [item['notes'], group_notes] if part)
        db.session.add(LaboratoryTest(patient_id=patient_id,
                                      encounter_id=encounter.id,
                                      ordered_by=getattr(actor, 'id', None),
                                      test_type=item['test_type'],
                                      priority=item['urgency'],
                                      notes=combined or None, status='pending'))
        _auto_charge(patient_id, f"lab:{item['test_type']}",
                     item['test_type'], getattr(actor, 'id', None))
        created += 1
    highest = ('stat' if any(item['urgency'] == 'stat' for item in selections)
               else 'urgent' if any(item['urgency'] == 'urgent' for item in selections)
               else 'routine')
    enqueue(patient_id, encounter.id, 'laboratory', priority=highest,
            notes=f'{created} test(s) ordered')
    record_event(encounter, 'lab_order',
                 f'{created} laboratory test(s) ordered.', actor)
    return {'patient_id': patient_id, 'created': created,
            'encounter_id': encounter.id,
            'message': f'{created} laboratory test(s) ordered.'}


@domain_command('domain.clinical', 'leave.create')
def create_leave(context, data):
    doctor = db.session.get(User, _int(data.get('doctor_id'), 'Doctor'))
    if doctor is None:
        raise WorkflowError('Doctor not found.')
    start = _datetime(data.get('date'), data.get('start_time'), 'Leave')
    minutes = int(data.get('duration_minutes') or 60)
    db.session.add(Appointment(
        doctor_id=doctor.id, department_id=doctor.department_id,
        appointment_date=start, duration_minutes=minutes, status='blocked',
        appointment_type='leave', notes=data.get('reason') or 'Doctor unavailable'))
    return {'doctor_id': doctor.id}


@domain_command('domain.clinical', 'medication.bulk')
def bulk_medications(context, data):
    actor = context.get('actor')
    _require(actor, 'prescribe_medication')
    patient_id = _int(data.get('patient_id'), 'Patient')
    names = _list(data, 'medication_name')
    dosages = _list(data, 'medication_dosage')
    routes = _list(data, 'medication_route')
    frequencies = _list(data, 'medication_frequency')
    durations = _list(data, 'medication_duration')
    quantities = _list(data, 'medication_quantity')
    instructions = _list(data, 'medication_instructions')
    medications = []
    for index, name in enumerate(names):
        if name and name.strip():
            try:
                quantity = (int(quantities[index] or 1)
                            if index < len(quantities) else 1)
            except (TypeError, ValueError):
                quantity = 1
            medications.append({
                'name': name.strip(),
                'dosage': dosages[index] if index < len(dosages) else '',
                'route': routes[index] if index < len(routes) else '',
                'frequency': frequencies[index] if index < len(frequencies) else '',
                'duration': durations[index] if index < len(durations) else '',
                'instructions': (instructions[index]
                                 if index < len(instructions) else ''),
                'quantity': max(quantity, 1),
            })
    if not medications:
        raise WorkflowError('Add at least one medication.')
    encounter = ensure_encounter(patient_id, 'outpatient', data=data, actor=actor)
    record = MedicalRecord(patient_id=patient_id, encounter_id=encounter.id,
                           doctor_id=getattr(actor, 'id', None),
                           chief_complaint='Medication order',
                           medications=medications, notes=data.get('notes') or None)
    db.session.add(record)
    db.session.flush()
    create_dispense_lines(record, medications, patient_id, encounter.id)
    enqueue(patient_id, encounter.id, 'pharmacy')
    record_event(encounter, 'prescription',
                 f'{len(medications)} medication(s) ordered.', actor)
    return {'record_id': record.id, 'patient_id': patient_id,
            'encounter_id': encounter.id,
            'message': f'{len(medications)} medication(s) ordered.'}


@domain_command('domain.clinical', 'clinic.save')
def save_clinic(context, data):
    clinic = (db.session.get(Clinic, int(data['clinic_id']))
              if data.get('clinic_id') else Clinic())
    name = (data.get('name') or data.get('display_name') or '').strip().lower().replace(' ', '_')
    if not name:
        raise WorkflowError('Clinic name is required.')
    if not data.get('display_name'):
        raise WorkflowError('Display name is required.')
    clinic.name = name
    clinic.display_name = data['display_name']
    open_time = data.get('open_time') or '09:00'
    close_time = data.get('close_time') or '17:00'
    for label, value in (('Opening time', open_time), ('Closing time', close_time)):
        try:
            time.fromisoformat(value)
        except ValueError as exc:
            raise WorkflowError(f'{label} must use HH:MM.') from exc
    clinic.open_time = open_time
    clinic.close_time = close_time
    try:
        slot_minutes = int(data.get('slot_minutes') or 30)
    except (TypeError, ValueError) as exc:
        raise WorkflowError('Slot minutes must be a number.') from exc
    if slot_minutes < 5 or slot_minutes > 240:
        raise WorkflowError('Slot minutes must be between 5 and 240.')
    clinic.slot_minutes = slot_minutes
    working = data.get('working_days')
    if isinstance(working, list):
        try:
            days = sorted({int(str(value).strip()) for value in working
                           if str(value).strip() != ''})
        except ValueError as exc:
            raise WorkflowError('Working days must be day numbers 0–6.') from exc
        if any(day < 0 or day > 6 for day in days):
            raise WorkflowError('Working days must be day numbers 0–6.')
        clinic.working_days = ','.join(str(day) for day in days) or '0,1,2,3,4'
    else:
        clinic.working_days = str(working or '0,1,2,3,4')
    clinic.is_active = str(data.get('is_active')).lower() in ('y', 'yes', 'true', '1', 'on')
    if not clinic.id:
        db.session.add(clinic)
    db.session.flush()
    return {'clinic_id': clinic.id}


@domain_command('domain.clinical', 'clinic.schedule')
def save_clinic_schedule(context, data):
    clinic = db.session.get(Clinic, _int(data.get('clinic_id'), 'Clinic'))
    if clinic is None:
        raise WorkflowError('Clinic not found.')
    text = data.get('schedule_yaml') or ''
    valid, message = validate_schedule(text)
    if not valid:
        raise WorkflowError(f'Schedule not saved: {message}')
    clinic.schedule_yaml = text or None
    return {'clinic_id': clinic.id}


@domain_command('domain.clinical', 'clinic.holiday_add')
def add_holiday(context, data):
    clinic_id = _int(data.get('clinic_id'), 'Clinic')
    holiday_date = _date(data.get('holiday_date'), 'Closure date')
    name = (data.get('name') or '').strip() or None
    existing = ClinicHoliday.query.filter_by(clinic_id=clinic_id,
                                             holiday_date=holiday_date).first()
    if existing:
        existing.name = name or existing.name
    else:
        db.session.add(ClinicHoliday(clinic_id=clinic_id,
                                     holiday_date=holiday_date, name=name))
    return {'clinic_id': clinic_id}
def delete_holiday(context, data):
    holiday = db.session.get(ClinicHoliday, _int(data.get('holiday_id'), 'Closure'))
    if holiday is not None:
        clinic_id = holiday.clinic_id
        db.session.delete(holiday)
        return {'clinic_id': clinic_id}
    return {}
