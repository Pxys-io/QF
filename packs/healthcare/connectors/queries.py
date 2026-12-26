"""Read-only Qrokflow query capabilities.

Pages and views call named queries. A query returns JSON-safe dicts and lists.
No custom page route reads the database directly.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta

from flask import url_for
from sqlalchemy import and_, func, or_

from hms.extensions import db
from hms.models import (Appointment, AuditLog, Billing,
                        ChatMessage, ChatRoom, Clinic, ClinicHoliday, Encounter,
                        LabTestType, LaboratoryTest, MedicalRecord, MetaTable,
                        NursingOrder, Patient, PatientProfileEntry, Payment,
                        User)
from packs.healthcare.services.scheduling import default_schedule_yaml, sessions_for_date
from hms.utils import patient_display_name

from hms.services.qf_queries import (
    QUERIES, PYTHON_QUERIES, QueryError, domain_query, query,
    run_query,
)


def _value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _summary(value, preferred='description'):
    """Readable one-line summary for clinical JSON values."""
    if isinstance(value, list):
        parts = [_summary(item, preferred) for item in value]
        return ', '.join(str(part) for part in parts if part not in (None, ''))
    if isinstance(value, dict):
        for key in (preferred, 'description', 'name', 'label', 'value', 'title'):
            if value.get(key) not in (None, ''):
                return value[key]
        return ', '.join(f'{key.replace("_", " ")}: {item}'
                         for key, item in value.items() if item not in (None, ''))
    return value


def _record(obj, fields: list[str]) -> dict:
    return {field: _value(getattr(obj, field, None)) for field in fields}


@domain_query('domain.clinical', 'dashboard.summary')
def dashboard_summary(context, params):
    today = date.today()
    stats = {
        'total_patients': Patient.query.filter_by(is_active=True).count(),
        'total_appointments': Appointment.query.count(),
        'total_staff': User.query.filter_by(active=True).count(),
        'pending_bills': Billing.query.filter_by(payment_status='pending').count(),
        'todays_appointments': Appointment.query.filter(
            db.func.date(Appointment.appointment_date) == today).count(),
        'scheduled_appointments': Appointment.query.filter(
            Appointment.appointment_date >= datetime.now(),
            Appointment.status.in_(['scheduled', 'confirmed'])).count(),
        'pending_tests': LaboratoryTest.query.filter_by(status='pending').count(),
        'revenue_this_month': float(
            db.session.query(func.coalesce(func.sum(Billing.paid_amount), 0)).scalar() or 0),
        'outstanding_amount': float(
            db.session.query(
                func.coalesce(func.sum(Billing.total_amount - Billing.paid_amount), 0))
            .filter(Billing.payment_status != 'paid').scalar() or 0),
    }
    recent_patients = [
        _record(item, ['id', 'first_name', 'last_name', 'patient_number', 'created_at'])
        for item in (Patient.query.filter_by(is_active=True)
                     .order_by(Patient.created_at.desc()).limit(5).all())
    ]
    recent_appointments = [
        {
            'id': item.id,
            'appointment_date': _value(item.appointment_date),
            'status': item.status,
            'patient_name': (patient_display_name(item.patient, context.get('actor'))
                             if item.patient else '—'),
        }
        for item in (Appointment.query
                     .order_by(Appointment.appointment_date.desc()).limit(5).all())
    ]
    return {'stats': stats, 'recent_patients': recent_patients,
            'recent_appointments': recent_appointments,
            'queues': dashboard_queues(context, params)}


@domain_query('domain.clinical', 'dashboard.queues')
def dashboard_queues(context, params):
    """Action-first operational queues for the home dashboard.

    Each number is a live count over the same state the worklist page reads, so
    clicking a tile always lands on the queue that produced the number.
    """
    from hms.models import (Bed, PharmacyDispense, RadiologyOrder,
                            ServiceQueue)
    waiting = ServiceQueue.query.filter_by(status='waiting').count()
    triage = ServiceQueue.query.filter_by(status='waiting',
                                          queue_type='triage').count()
    labs = LaboratoryTest.query.filter(
        LaboratoryTest.status.in_(('pending', 'preliminary'))).count()
    imaging = RadiologyOrder.query.filter(
        RadiologyOrder.status.in_(('ordered', 'scheduled',
                                   'in_progress'))).count()
    pharmacy = PharmacyDispense.query.filter(
        PharmacyDispense.status.in_(('pending', 'partial'))).count()
    bills = Billing.query.filter(
        Billing.payment_status.in_(('draft', 'pending', 'partial'))).count()
    open_visits = Encounter.query.filter(
        Encounter.status.in_(('active', 'triaged', 'in_consultation',
                              'admitted'))).count()
    beds_free = Bed.query.filter_by(status='available').count()
    return [
        {'label': 'Waiting now', 'value': waiting,
         'caption': f'{triage} awaiting triage', 'icon': 'fas fa-list-ol',
         'variant': 'warning',
         'url': url_for('pages.page', key='clinical.queue')},
        {'label': 'Laboratory', 'value': labs,
         'caption': 'Results outstanding', 'icon': 'fas fa-vials',
         'variant': 'info',
         'url': url_for('pages.page', key='clinical.labs')},
        {'label': 'Imaging', 'value': imaging,
         'caption': 'Orders awaiting report', 'icon': 'fas fa-x-ray',
         'variant': 'primary',
         'url': url_for('pages.page', key='clinical.radiology')},
        {'label': 'Pharmacy', 'value': pharmacy,
         'caption': 'Doses to prepare', 'icon': 'fas fa-pills',
         'variant': 'success',
         'url': url_for('pages.page', key='clinical.pharmacy')},
        {'label': 'Billing', 'value': bills,
         'caption': 'Invoices open', 'icon': 'fas fa-file-invoice-dollar',
         'variant': 'danger',
         'url': url_for('pages.page', key='financial.billing')},
        {'label': 'Open visits', 'value': open_visits,
         'caption': f'{beds_free} beds available', 'icon': 'fas fa-hospital-user',
         'variant': 'secondary',
         'url': url_for('pages.page', key='patient.list')},
    ]
def recent_patients(context, params):
    return [
        _record(item, ['id', 'first_name', 'last_name', 'patient_number', 'created_at'])
        for item in (Patient.query.filter_by(is_active=True)
                     .order_by(Patient.created_at.desc()).limit(20).all())
    ]
def recent_appointments(context, params):
    return [
        {
            'id': item.id,
            'appointment_date': _value(item.appointment_date),
            'status': item.status,
            'patient_name': (patient_display_name(item.patient, context.get('actor'))
                             if item.patient else '—'),
        }
        for item in (Appointment.query
                     .order_by(Appointment.appointment_date.desc()).limit(20).all())
    ]


@domain_query('domain.clinical', 'patient.audit')
def patient_audit(context, params):
    """Clinical audit trail for one patient, with period and type filters."""
    from hms.models import (AuditLog, BloodRequest, EncounterEvent,
                            RadiologyOrder, Referral, User)
    patient_id = _patient_context(context, params)
    if not patient_id:
        return []
    patient_id = int(patient_id)
    period = params.get('period') or '7d'
    windows = {'24h': timedelta(hours=24), '48h': timedelta(hours=48),
               '72h': timedelta(hours=72), '7d': timedelta(days=7)}
    since = datetime.now() - windows.get(period, timedelta(days=3650))
    kind_filter = params.get('type') or 'all'

    encounters = Encounter.query.filter_by(patient_id=patient_id).all()
    encounter_ids = [item.id for item in encounters]
    groups = {
        'medical_records': [row.id for row in MedicalRecord.query.filter_by(
            patient_id=patient_id).all()],
        'laboratory_tests': [row.id for row in LaboratoryTest.query.filter_by(
            patient_id=patient_id).all()],
        'billing': [row.id for row in Billing.query.filter_by(
            patient_id=patient_id).all()],
        'radiology_orders': [row.id for row in RadiologyOrder.query.filter_by(
            patient_id=patient_id).all()],
        'blood_requests': [row.id for row in BloodRequest.query.filter_by(
            patient_id=patient_id).all()],
        'referrals': [row.id for row in Referral.query.filter_by(
            patient_id=patient_id).all()],
        'patients': [patient_id],
    }
    kind_by_table = {
        'medical_records': 'clinical', 'laboratory_tests': 'laboratory',
        'billing': 'billing', 'claims': 'billing',
        'radiology_orders': 'radiology', 'blood_requests': 'blood',
        'referrals': 'referral', 'patients': 'record',
    }
    targets = {
        'medical_records': ('clinical.records', 'edit', 'record_id'),
        'laboratory_tests': ('clinical.labs', 'results', 'test_id'),
        'billing': ('financial.billing', 'view', 'bill_id'),
        'radiology_orders': ('clinical.radiology', 'view', 'radiology_id'),
        'blood_requests': ('clinical.bloodbank', 'status', 'blood_request_id'),
        'referrals': ('clinical.referrals', 'view', 'referral_id'),
        'patients': ('patient.workspace', None, 'patient_id'),
    }

    rows = []
    claim_ids = []
    try:
        from hms.models import Claim
        claim_ids = [row.id for row in Claim.query.filter_by(
            patient_id=patient_id).all()]
    except Exception:
        claim_ids = []
    conditions = []
    if claim_ids:
        conditions.append(and_(AuditLog.table_name == 'claims',
                               AuditLog.record_id.in_(claim_ids)))
    for table, ids in groups.items():
        if ids:
            conditions.append(and_(AuditLog.table_name == table,
                                   AuditLog.record_id.in_(ids)))
    if conditions:
        entries = (AuditLog.query
                   .filter(or_(*conditions), AuditLog.timestamp >= since)
                   .order_by(AuditLog.timestamp.desc()).limit(300).all())
    else:
        entries = []
    user_ids = {entry.user_id for entry in entries if entry.user_id}
    users = ({row.id: f'{row.first_name} {row.last_name}'
              for row in User.query.filter(User.id.in_(user_ids)).all()}
             if user_ids else {})
    for entry in entries:
        kind = kind_by_table.get(entry.table_name, 'record')
        if kind_filter != 'all' and kind != kind_filter:
            continue
        detail = entry.table_name.replace('_', ' ').title()
        if isinstance(entry.new_values, dict) and entry.new_values:
            bits = [f'{key.replace("_", " ")}: {value}'
                    for key, value in entry.new_values.items()
                    if not isinstance(value, (dict, list, tuple))]
            if bits:
                detail = ' · '.join(bits[:4])
        target = targets.get(entry.table_name)
        url = (url_for('pages.tab', key=target[0], tab_key=target[1],
                       **{target[2]: entry.record_id})
               if target and target[1] else
               url_for('pages.page', key=target[0], **{target[2]: entry.record_id})
               if target else None)
        rows.append({
            'when': _value(entry.timestamp), 'kind': kind,
            'event': f'{entry.action.title()} · {detail}',
            'actor': users.get(entry.user_id, 'System'),
            'url': url,
        })

    if encounter_ids and kind_filter in ('all', 'visit'):
        events = (EncounterEvent.query
                  .filter(EncounterEvent.encounter_id.in_(encounter_ids),
                          EncounterEvent.created_at >= since)
                  .order_by(EncounterEvent.created_at.desc()).limit(200).all())
        event_user_ids = {event.user_id for event in events if event.user_id}
        event_users = ({row.id: f'{row.first_name} {row.last_name}'
                        for row in User.query.filter(
                            User.id.in_(event_user_ids)).all()}
                       if event_user_ids else {})
        for event in events:
            rows.append({
                'when': _value(event.created_at), 'kind': 'visit',
                'event': f'{event.event_type.replace("_", " ").title()} · '
                         f'{event.message or ""}'.strip(' ·'),
                'actor': event_users.get(event.user_id, 'System'),
                'url': url_for('pages.tab', key='emergency.encounters',
                               tab_key='view', encounter_id=event.encounter_id),
            })
    rows.sort(key=lambda row: row.get('when') or '', reverse=True)
    return rows


@domain_query('domain.clinical', 'patient.search')
def patient_search(context, params):
    search = (params.get('q') or params.get('search') or '').strip()
    page = max(int(params.get('page') or 1), 1)
    per_page = int(params.get('per_page') or 20)
    query = Patient.query.filter_by(is_active=True)
    if search:
        like = f'%{search}%'
        query = query.filter(
            Patient.first_name.ilike(like) |
            Patient.last_name.ilike(like) |
            Patient.patient_number.ilike(like) |
            Patient.medical_record_number.ilike(like))
    total = query.count()
    rows = (query.order_by(Patient.created_at.desc())
            .offset((page - 1) * per_page).limit(per_page).all())
    from hms.utils import get_age_from_dob
    return {
        'rows': [{
            'id': row.id,
            'patient_number': row.patient_number,
            'name': f'{row.first_name} {row.last_name}',
            'gender': row.gender,
            'age': get_age_from_dob(row.date_of_birth),
            'phone': row.phone,
            'created_at': _value(row.created_at),
        } for row in rows],
        'total': total,
        'page': page,
        'pages': max((total + per_page - 1) // per_page, 1),
        'search': search,
    }



@domain_query('domain.clinical', 'nursing.order_context')
def nursing_order_context(context, params):
    order = (db.session.get(NursingOrder, int(params.get('order_id')))
             if params.get('order_id') else None)
    if order is None:
        return {}
    logs = list(order.logs or [])[-6:]
    recent = ' · '.join(
        f'{row.action.replace("_", " ")}'
        + (f' by {row.user.first_name} {row.user.last_name}' if row.user else '')
        + (f': {row.notes}' if row.notes else '')
        + f' ({_value(row.logged_at)})'
        for row in reversed(logs)) or 'No history yet.'
    return {'order_id': order.id, 'patient_id': order.patient_id,
            'title': order.title, 'frequency': order.frequency or '',
            'instructions': order.instructions or '',
            'status': order.status, 'recent': recent}


@domain_query('domain.clinical', 'patient.merge_preview')
def patient_merge_preview(context, params):
    from packs.healthcare.services.merge import merge_counts
    target = (db.session.get(Patient, int(params.get('patient_id')))
              if params.get('patient_id') else None)
    duplicate = (db.session.get(Patient, int(params.get('duplicate_id')))
                 if params.get('duplicate_id') else None)
    if target is None or duplicate is None or target.id == duplicate.id:
        return {}
    target_counts = merge_counts(target.id)
    duplicate_counts = merge_counts(duplicate.id)
    rows = []
    for key, item in target_counts.items():
        rows.append({
            'domain': item['label'],
            'surviving': item['count'],
            'duplicate': duplicate_counts.get(key, {}).get('count', 0),
        })
    return {
        'surviving_patient': patient_display_name(target, context.get('actor')),
        'surviving_number': target.patient_number,
        'duplicate_patient': patient_display_name(duplicate, context.get('actor')),
        'duplicate_number': duplicate.patient_number,
        'action': 'The duplicate is deactivated; it is not deleted.',
        'records': rows,
    }


@domain_query('domain.clinical', 'patient.related')
def patient_related(context, params):
    from packs.core_platform.services.dynamic import get_all_related_records_for_patient
    patient_id = params.get('patient_id')
    if not patient_id:
        return []
    groups = []
    hidden = {'id', 'patient_id', 'is_deleted', 'created_at', 'updated_at',
              'created_by', 'updated_by'}
    for name, data in get_all_related_records_for_patient(int(patient_id)).items():
        records = data['records']
        columns = [column for column in records[0].keys() if column not in hidden]
        groups.append({
            'name': name,
            'display_name': data.get('display_name') or name.replace('_', ' ').title(),
            'count': data.get('count', len(records)),
            'columns': columns,
            'rows': records,
        })
    return groups


# ---------------------------------------------------------------------------
# Clinical queries
# ---------------------------------------------------------------------------

def _patient_context(context, params):
    value = params.get('patient_id') or (
        (context.get('session') or {}).get('patient_context_id')
        if context.get('session') else None)
    try:
        return int(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None


@domain_query('domain.clinical', 'clinical.appointment_times')
def clinical_appointment_times(context, params):
    from packs.healthcare.services.scheduling import slot_minutes_for
    doctor_id = params.get('doctor_id')
    date_str = params.get('date') or params.get('appointment_date')
    if not doctor_id or not date_str:
        return []
    try:
        day = date.fromisoformat(date_str)
        doctor = db.session.get(User, int(doctor_id))
        clinic = (db.session.get(Clinic, int(params['clinic_id']))
                  if params.get('clinic_id') else
                  (db.session.get(Clinic, doctor.department_id)
                   if doctor and doctor.department_id else None))
        if clinic:
            slot_minutes = slot_minutes_for(clinic)
            sessions = sessions_for_date(clinic, day)
        else:
            slot_minutes = 30
            sessions = ([(datetime.min.time().replace(hour=9),
                          datetime.min.time().replace(hour=17))]
                        if day.weekday() < 5 else [])
        day_start = datetime.combine(day, datetime.min.time())
        booked = Appointment.query.filter(
            Appointment.doctor_id == int(doctor_id),
            Appointment.appointment_date >= day_start,
            Appointment.appointment_date < day_start + timedelta(days=1),
            Appointment.status.in_(['scheduled', 'confirmed', 'in_progress', 'blocked'])
        ).all()
        slots = []
        for session_start, session_end in sessions:
            current = datetime.combine(day, session_start)
            end_time = datetime.combine(day, session_end)
            while current < end_time:
                available = True
                for appointment in booked:
                    appt_end = appointment.appointment_date + timedelta(
                        minutes=appointment.duration_minutes or slot_minutes)
                    if appointment.appointment_date <= current < appt_end:
                        available = False
                        break
                if available:
                    slots.append(current.strftime('%H:%M'))
                current += timedelta(minutes=slot_minutes)
        return slots
    except Exception:
        return []


@domain_query('domain.clinical', 'clinic.schedule')
def clinic_schedule(context, params):
    clinic = (db.session.get(Clinic, int(params.get('clinic_id')))
              if params.get('clinic_id') else None)
    if clinic is None:
        return {}
    preview = []
    for offset in range(7):
        day = date.today() + timedelta(days=offset)
        preview.append({'date': day.isoformat(),
                        'sessions': [f'{start.strftime("%H:%M")}–{end.strftime("%H:%M")}'
                                     for start, end in sessions_for_date(clinic, day)]})
    return {
        'clinic_id': clinic.id,
        'clinic': clinic.display_name,
        'schedule_yaml': default_schedule_yaml(clinic),
        'preview': preview,
        'holidays': [{'id': holiday.id, 'date': _value(holiday.holiday_date),
                      'name': holiday.name}
                     for holiday in ClinicHoliday.query
                     .filter_by(clinic_id=clinic.id)
                     .order_by(ClinicHoliday.holiday_date).all()],
    }


@domain_query('domain.clinical', 'clinical.codes')
def clinical_codes(context, params):
    from packs.healthcare.services.codes import lookup_code, search_codes
    system = params.get('system', 'icd10cm')
    code = (params.get('code') or '').strip()
    online = params.get('online')
    if isinstance(online, str):
        online = online.strip().lower()
        online = True if online in ('1', 'true', 'yes', 'on') else (
            False if online in ('0', 'false', 'no', 'off') else None)
    if code:
        match = lookup_code(system, code, online)
        return [match] if match else []
    return search_codes(system, params.get('q', ''), int(params.get('limit') or 20),
                        online=online)


@domain_query('domain.clinical', 'clinical.code_systems')
def clinical_code_systems(context, params):
    from packs.healthcare.services.codes import system_metadata
    return system_metadata()


# ---------------------------------------------------------------------------
# Financial queries
# ---------------------------------------------------------------------------

def _deposit_balance(patient_id):
    from sqlalchemy import func
    if not patient_id:
        return 0
    deposits = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'deposit').scalar() or 0
    applied = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'payment',
        Payment.method == 'deposit').scalar() or 0
    refunds = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'refund').scalar() or 0
    return float(deposits) - float(applied) - float(refunds)


@domain_query('domain.finance', 'financial.deposit_balance')
def financial_deposit_balance(context, params):
    patient_id = params.get('patient_id') or (
        (context.get('session') or {}).get('patient_context_id')
        if context.get('session') else None)
    return {'patient_id': patient_id,
            'balance': _deposit_balance(patient_id)}


# ---------------------------------------------------------------------------
# Staff and role queries
# ---------------------------------------------------------------------------

@domain_query('domain.system', 'staff.permissions')
def staff_permissions(context, params):
    from hms.services.qf_permission_catalog import PERMISSION_GROUPS
    return [{'value': permission,
             'label': permission.replace('_', ' ').title() + f' · {group}'}
            for group, permissions in PERMISSION_GROUPS.items()
            for permission in permissions]


@domain_query('domain.system', 'staff.search')
def staff_search(context, params):
    from hms.models import Role
    query_text = params.get('q', '')
    if len(query_text) < 2:
        return []
    query = User.query.filter(
        (User.first_name.ilike(f'%{query_text}%')) |
        (User.last_name.ilike(f'%{query_text}%')) |
        (User.username.ilike(f'%{query_text}%'))).filter_by(active=True)
    if params.get('role'):
        query = query.join(Role).filter(Role.name == params['role'])
    return [{'id': user.id, 'name': f'{user.first_name} {user.last_name}',
             'username': user.username,
             'role': user.role.name if user.role else None,
             'employee_id': user.employee_id}
            for user in query.limit(10).all()]


# ---------------------------------------------------------------------------
# Reporting queries and exports
# ---------------------------------------------------------------------------

def _range(params, default_days=30):
    end_value = params.get('end_date')
    end = (date.fromisoformat(end_value)
           if end_value else date.today())
    start_value = params.get('start_date')
    start = (date.fromisoformat(start_value)
             if start_value else end - timedelta(days=default_days))
    if start > end:
        start, end = end, start
    return start, end
def settings_operations(context, params):
    from packs.core_platform.services.operations import all_settings
    return all_settings()


@domain_query('domain.clinical', 'chat.thread')
def chat_thread(context, params):
    from packs.healthcare.services.chat import room_members
    room = None
    if params.get('room_id'):
        room = db.session.get(ChatRoom, int(params['room_id']))
    patient_id = params.get('patient_id')
    if room is None and patient_id:
        from packs.healthcare.services.encounters import find_open_encounter
        encounter = find_open_encounter(int(patient_id))
        if encounter is not None:
            room = ChatRoom.query.filter_by(encounter_id=encounter.id).first()
        if room is None:
            room = (ChatRoom.query
                    .filter_by(patient_id=int(patient_id))
                    .order_by(ChatRoom.id.desc()).first())
    if room is None:
        return {'room_id': None, 'messages': [], 'members': [],
                'patient_id': int(patient_id) if patient_id else None}
    actor_id = getattr(context.get('actor'), 'id', None)
    messages = [{
        'id': message.id,
        'author': (f'{message.author.first_name} {message.author.last_name}'
                   if message.author else 'System'),
        'body': message.body,
        'type': message.message_type or 'text',
        'when': _value(message.created_at),
        'own': bool(actor_id) and message.user_id == actor_id,
    } for message in room.messages]
    return {
        'room_id': room.id,
        'name': room.name,
        'patient_id': room.patient_id,
        'patient': (patient_display_name(room.patient, context.get('actor'))
                    if room.patient else '—'),
        'encounter': (room.encounter.encounter_number
                      if room.encounter else '—'),
        'members': room_members(room),
        'messages': messages,
        'can_post': bool(actor_id),
        'last_message_at': _value(room.last_message_at),
    }


@domain_query('domain.system', 'reports.patient_activity')
def reports_patient_activity(context, params):
    report_type = params.get('report_type') or 'registrations'
    start, end = _range(params)
    start_dt = datetime.combine(start, datetime.min.time())
    end_dt = datetime.combine(end, datetime.max.time())
    records = []
    previous_count = 0
    if report_type == 'appointments':
        rows = (Appointment.query
                .filter(Appointment.appointment_date >= start_dt,
                        Appointment.appointment_date <= end_dt)
                .order_by(Appointment.appointment_date.desc()).all())
        records = [{
            'date': _value(appt.appointment_date),
            'patient': (patient_display_name(appt.patient, context.get('actor'))
                        if appt.patient else 'Unknown'),
            'clinician': (f'{appt.doctor.first_name} {appt.doctor.last_name}'
                          if appt.doctor else 'Unassigned'),
            'type': appt.appointment_type,
            'status': appt.status or 'scheduled',
        } for appt in rows]
        previous_count = Appointment.query.filter(
            Appointment.appointment_date >= start_dt - (end_dt - start_dt),
            Appointment.appointment_date < start_dt).count()
    elif report_type == 'visits':
        rows = (MedicalRecord.query
                .filter(MedicalRecord.visit_date >= start_dt,
                        MedicalRecord.visit_date <= end_dt)
                .order_by(MedicalRecord.visit_date.desc()).all())
        records = [{
            'date': _value(record.visit_date),
            'patient': (patient_display_name(record.patient, context.get('actor'))
                        if record.patient else 'Unknown'),
            'clinician': (f'{record.doctor.first_name} {record.doctor.last_name}'
                          if record.doctor else 'Unassigned'),
            'complaint': record.chief_complaint,
            'status': 'Completed',
        } for record in rows]
        previous_count = MedicalRecord.query.filter(
            MedicalRecord.visit_date >= start_dt - (end_dt - start_dt),
            MedicalRecord.visit_date < start_dt).count()
    else:
        report_type = 'registrations'
        rows = (Patient.query
                .filter(Patient.registration_date >= start_dt,
                        Patient.registration_date <= end_dt)
                .order_by(Patient.registration_date.desc()).all())
        from hms.utils import get_age_from_dob
        records = [{
            'date': _value(patient.registration_date),
            'patient_number': patient.patient_number,
            'name': patient_display_name(patient, context.get('actor')),
            'age': get_age_from_dob(patient.date_of_birth),
            'gender': patient.gender,
        } for patient in rows]
        previous_count = Patient.query.filter(
            Patient.registration_date >= start_dt - (end_dt - start_dt),
            Patient.registration_date < start_dt).count()
    days = max((end - start).days + 1, 1)
    daily = {}
    for record in records:
        stamp = (record.get('date') or '')[:10]
        if stamp:
            daily[stamp] = daily.get(stamp, 0) + 1
    peak = max(daily, key=daily.get) if daily else 'N/A'
    growth = (round(((len(records) - previous_count) / previous_count) * 100, 1)
              if previous_count else 0)
    return {
        'report_type': report_type,
        'start_date': start.isoformat(),
        'end_date': end.isoformat(),
        'total_count': len(records),
        'daily_average': round(len(records) / days, 1),
        'peak_day': peak,
        'growth_rate': growth,
        'records': records,
    }


@domain_query('domain.system', 'reports.builder')
def reports_builder(context, params):
    from hms.models import MetaTable
    from packs.core_platform.services.dynamic import get_table_data
    table_name = params.get('table')
    if not table_name:
        return {}
    table = MetaTable.query.filter_by(name=table_name, is_active=True).first()
    if table is None:
        return {}
    filters = {}
    if params.get('filter_field') and params.get('filter_value'):
        filters[params['filter_field']] = params['filter_value']
    records, total = get_table_data(table_name, filters,
                                    int(params.get('page') or 1),
                                    int(params.get('per_page') or 100))
    field_names = [field.name for field in table.fields if not field.is_deleted]
    requested = [name.strip() for name in (params.get('fields') or '').split(',')
                 if name.strip()]
    if requested:
        field_names = [name for name in field_names if name in requested]
    rows = []
    for record in records:
        rows.append({name: _value(getattr(record, name, '')) for name in field_names})
    sort_field = params.get('sort_field')
    if sort_field and sort_field in field_names:
        rows.sort(key=lambda row: str(row.get(sort_field, '')),
                  reverse=(params.get('sort_order') or 'ASC').upper() == 'DESC')
    return {'table': table.display_name, 'total': total,
            'filter': params.get('filter_value') or '—',
            'rows': rows}


# ---------------------------------------------------------------------------
# Dynamic table, field and record queries
# ---------------------------------------------------------------------------
def core_table(context, params):
    from hms.models import MetaTable
    table = (db.session.get(MetaTable, int(params.get('table_id')))
             if params.get('table_id') else
             MetaTable.query.filter_by(name=params.get('table')).first())
    if table is None:
        return {}
    return {
        'name': table.name,
        'display_name': table.display_name,
        'module': table.module_name,
        'description': table.description,
        'active': table.is_active,
        'audit_enabled': table.audit_enabled,
        'soft_delete_enabled': table.soft_delete_enabled,
        'system_table': table.is_system_table,
        'fields': len([field for field in table.fields if not field.is_deleted]),
        'created_at': _value(table.created_at),
    }
def core_table_form(context, params):
    from hms.models import MetaTable
    table = db.session.get(MetaTable, int(params.get('table_id'))) if params.get('table_id') else None
    if table is None:
        return {'is_active': 'y', 'audit_enabled': 'y', 'soft_delete_enabled': 'y'}
    return {
        'table_id': table.id,
        'name': table.name,
        'display_name': table.display_name,
        'module_name': table.module_name,
        'description': table.description,
        'is_active': 'y' if table.is_active else '',
        'audit_enabled': 'y' if table.audit_enabled else '',
        'soft_delete_enabled': 'y' if table.soft_delete_enabled else '',
    }
def core_table_options(context, params):
    from hms.models import MetaTable
    return [{'id': table.id, 'name': table.display_name}
            for table in MetaTable.query.filter_by(is_active=True)
            .order_by(MetaTable.display_name).all()]
def core_fields(context, params):
    from hms.models import MetaField, MetaTable
    table = (db.session.get(MetaTable, int(params.get('table_id')))
             if params.get('table_id') else
             MetaTable.query.filter_by(name=params.get('table')).first())
    if table is None:
        return []
    fields = (MetaField.query.filter_by(table_id=table.id)
              .filter(MetaField.is_deleted.is_(False))
              .order_by(MetaField.display_order).all())
    return [{
        'id': field.id,
        'name': field.name,
        'display_name': field.display_name,
        'field_type': field.field_type,
        'required': not field.is_nullable,
        'order': field.display_order,
        'list': field.is_visible_in_list,
        'form': field.is_visible_in_form,
        'searchable': field.is_searchable,
    } for field in fields]


@domain_query('domain.system', 'core.field_form')
def core_field_form(context, params):
    from hms.models import MetaField
    field = db.session.get(MetaField, int(params.get('field_id'))) if params.get('field_id') else None
    if field is None:
        return {'is_nullable': 'y', 'is_searchable': 'y',
                'is_visible_in_list': 'y', 'is_visible_in_form': 'y',
                'display_order': 0}
    config = field.field_config or {}
    return {
        'table_id': field.table_id,
        'field_id': field.id,
        'name': field.name,
        'display_name': field.display_name,
        'field_type': field.field_type,
        'max_length': field.max_length,
        'is_nullable': 'y' if field.is_nullable else '',
        'is_unique': 'y' if field.is_unique else '',
        'default_value': field.default_value,
        'display_order': field.display_order,
        'is_searchable': 'y' if field.is_searchable else '',
        'is_visible_in_list': 'y' if field.is_visible_in_list else '',
        'is_visible_in_form': 'y' if field.is_visible_in_form else '',
        'help_text': field.help_text,
        'related_table_id': field.related_table_id,
        'display_field': field.display_field,
        'relationship_type': field.relationship_type,
        'storage_folder': config.get('storage_folder', 'uploads'),
        'naming_convention': config.get('naming_convention', 'timestamp_uuid'),
        'filename_prefix': config.get('filename_prefix', ''),
        'allowed_extensions': ','.join(config.get('allowed_extensions') or []),
        'max_file_size': config.get('max_file_size', 10),
        'canvas_width': config.get('canvas_width', 800),
        'canvas_height': config.get('canvas_height', 600),
        'drawing_tools': config.get('drawing_tools', ''),
        'base_image_url': config.get('base_image_url', ''),
        'json_fields': (json.dumps(config.get('schema'), indent=2)
                        if config.get('schema') else ''),
    }


@domain_query('domain.system', 'core.foreign_options')
def core_foreign_options(context, params):
    from hms.models import MetaField, MetaTable
    from packs.core_platform.services.dynamic import get_dynamic_model
    table_name = params.get('table_name') or params.get('table')
    display_field = params.get('display_field')
    if not table_name and params.get('field_name'):
        field = MetaField.query.filter_by(name=params['field_name']).first()
        if field and field.related_table:
            table_name = field.related_table.name
            display_field = field.display_field
    if not table_name:
        return []
    table = MetaTable.query.filter_by(name=table_name).first()
    model = get_dynamic_model(table_name)
    if table is None or model is None:
        return []
    fields = [name.strip() for name in (display_field or '').split(',') if name.strip()]
    if not fields:
        fields = [field.name for field in table.fields
                  if field.is_visible_in_list and not field.is_deleted][:2]
    limit = int(params.get('limit') or 500)
    options = []
    for record in model.query.limit(limit).all():
        label = ' · '.join(str(getattr(record, name, '')) for name in fields
                           if getattr(record, name, '') not in (None, ''))
        options.append({'id': record.id, 'label': label or f'#{record.id}'})
    return options


@domain_query('domain.system', 'forms.field_form')
def forms_field_form(context, params):
    from hms.models import FormField
    row = db.session.get(FormField, int(params.get('field_id'))) if params.get('field_id') else None
    if row is None:
        return {'form_id': params.get('form_id'), 'is_visible': 'y',
                'display_order': 0}
    config = row.field_config or {}
    validation = row.validation_rules or {}
    source = config.get('source_table_id')
    source_table = db.session.get(MetaTable, int(source)) if source else None
    return {
        'form_id': row.template_id,
        'table_id': row.template.table_id if row.template else None,
        'field_id': row.id,
        'name': row.name,
        'label': row.label,
        'field_type': row.field_type,
        'placeholder': row.placeholder,
        'help_text': row.help_text,
        'is_required': 'y' if row.is_required else '',
        'display_order': row.display_order,
        'is_visible': 'y' if row.is_visible else '',
        'table_field_mapping': row.table_field_mapping,
        'section_id': row.section_id,
        'min_length': validation.get('min_length'),
        'max_length': validation.get('max_length'),
        'min_value': validation.get('min_value'),
        'max_value': validation.get('max_value'),
        'regex_pattern': validation.get('regex'),
        'default_value': config.get('default_value'),
        'allow_multiple': 'y' if config.get('allow_multiple') else '',
        'file_types': ','.join(config.get('file_types') or []),
        'max_file_size': config.get('max_file_size', 10),
        'dropdown_source_table': source_table.id if source_table else '',
        'dropdown_display_field': config.get('display_field'),
        'dropdown_value_field': config.get('value_field'),
        'dropdown_options': '\n'.join(config.get('options') or []),
        'json_fields': (json.dumps(config.get('json_fields'), indent=2)
                        if config.get('json_fields') else ''),
        'base_image_url': config.get('base_image_url', ''),
        'drawing_tools': ','.join(config.get('drawing_tools') or []),
        'canvas_width': config.get('canvas_width', 800),
        'canvas_height': config.get('canvas_height', 600),
        'stroke_colors': ','.join(config.get('stroke_colors') or []),
    }
def forms_sections(context, params):
    from hms.models import FormSection
    form_id = params.get('form_id')
    if not form_id:
        return []
    return [{'id': row.id, 'name': row.name, 'description': row.description,
             'order': row.display_order, 'fields': len(row.fields)}
            for row in FormSection.query.filter_by(template_id=int(form_id))
            .order_by(FormSection.display_order).all()]
def forms_section_options(context, params):
    from hms.models import FormSection
    if not params.get('form_id'):
        return []
    return [{'id': row.id, 'name': row.name}
            for row in FormSection.query.filter_by(template_id=int(params['form_id']))
            .order_by(FormSection.display_order).all()]
def forms_table_fields(context, params):
    from hms.models import MetaField
    if not params.get('table_id'):
        return []
    return [{'id': field.name, 'name': f'{field.display_name} ({field.name})'}
            for field in MetaField.query.filter_by(table_id=int(params['table_id']))
            .filter(MetaField.is_deleted.is_(False))
            .order_by(MetaField.display_order).all()]


@domain_query('domain.system', 'forms.render_fields')
def forms_render_fields(context, params):
    from hms.models import FormTemplate
    form_id = params.get('form_id')
    template = db.session.get(FormTemplate, int(form_id)) if form_id else None
    if template is None:
        return []
    mapping = {
        'text': 'text', 'email': 'email', 'number': 'number', 'date': 'date',
        'datetime': 'datetime-local', 'textarea': 'textarea', 'checkbox': 'checkbox',
        'radio': 'select', 'dropdown': 'select', 'list_values': 'multiselect',
        'file': 'file', 'image': 'file', 'video': 'file',
        'drawing_annotation': 'textarea', 'json_subform': 'textarea',
    }
    fields = []
    for field in sorted(template.fields, key=lambda item: item.display_order):
        if not field.is_visible:
            continue
        config = field.field_config or {}
        item = {
            'key': field.name,
            'label': field.label,
            'type': mapping.get(field.field_type, 'text'),
            'required': field.is_required,
            'placeholder': field.placeholder,
            'help': field.help_text,
            'value': config.get('default_value'),
            'section': field.section.name if field.section else template.display_name,
            'icon': 'fas fa-file-lines',
        }
        if field.field_type in ('dropdown', 'radio', 'list_values'):
            if config.get('dropdown_type') == 'dynamic' and config.get('source_table_id'):
                source = db.session.get(MetaTable, int(config['source_table_id']))
                if source:
                    item['options_query'] = 'core.foreign_options'
                    item['options_value'] = 'id'
                    item['options_label'] = 'label'
                    item['options_params'] = {
                        'table_name': f'={source.name}',
                        'display_field': f'={config.get("display_field") or ""}',
                    }
            else:
                item['options'] = [{'value': option, 'label': option}
                                   for option in config.get('options') or []]
        fields.append(item)
    return fields
def forms_submissions(context, params):
    from hms.models import FormSubmission
    page = max(int(params.get('page') or 1), 1)
    per_page = int(params.get('per_page') or 25)
    query = FormSubmission.query
    if params.get('form_id'):
        query = query.filter_by(template_id=int(params['form_id']))
    if params.get('status') and params['status'] != 'all':
        query = query.filter_by(status=params['status'])
    total = query.count()
    rows = (query.order_by(FormSubmission.submitted_at.desc())
            .offset((page - 1) * per_page).limit(per_page).all())
    return {
        'rows': [{
            'id': row.id,
            'form': row.template.display_name if row.template else '—',
            'submitted_by': (f'{row.submitter.first_name} {row.submitter.last_name}'
                             if row.submitter else 'Public'),
            'submitted_at': _value(row.submitted_at),
            'status': row.status,
            'record': row.related_record_id,
        } for row in rows],
        'total': total, 'page': page,
        'pages': max((total + per_page - 1) // per_page, 1),
    }
def forms_submission(context, params):
    from hms.models import FormSubmission
    row = db.session.get(FormSubmission, int(params.get('submission_id'))) if params.get('submission_id') else None
    if row is None:
        return {}
    return {
        'form': row.template.display_name if row.template else '—',
        'submitted_by': (f'{row.submitter.first_name} {row.submitter.last_name}'
                         if row.submitter else 'Public'),
        'submitted_at': _value(row.submitted_at),
        'status': row.status,
        'related_record': row.related_record_id,
        'data': row.submission_data,
        'values': [{'field': value.field.label if value.field else '—',
                    'value': value.value,
                    'file': value.file_data}
                   for value in row.field_values],
    }


# ---------------------------------------------------------------------------
# System administration queries
# ---------------------------------------------------------------------------

def _resolve_action(action_type, target):
    if not target:
        return '#'
    if action_type == 'route':
        try:
            return url_for(target)
        except Exception:
            return '#'
    if action_type == 'relative':
        return target if target.startswith('/') else '/' + target
    return target


def _menu_rows():
    from hms.models import MenuItem
    return MenuItem.query.order_by(MenuItem.sort_order, MenuItem.name).all()


def _menu_tree(rows, parent_id=None, depth=0):
    items = []
    for row in rows:
        if row.parent_id != parent_id:
            continue
        items.append({
            'id': row.id,
            'name': row.name,
            'display_name': row.display_name,
            'icon': row.icon,
            'menu_type': row.menu_type,
            'action_type': row.action_type,
            'action_target': row.action_target,
            'permissions': row.permissions,
            'active': row.is_active,
            'url': _resolve_action(row.action_type, row.action_target),
            'children': _menu_tree(rows, row.id, depth + 1),
        })
    return items


@domain_query('domain.system', 'system.menu_items')
def system_menu_items(context, params):
    return {'menu_items': _menu_tree(_menu_rows())}


def system_modules_api(context, params):
    from hms.models import Module
    return [{'id': row.id, 'name': row.name, 'display_name': row.display_name,
             'description': row.description, 'icon': row.icon, 'color': row.color}
            for row in Module.query.filter_by(is_active=True)
            .order_by(Module.sort_order, Module.display_name).all()]


def system_roles_permissions(context, params):
    from hms.models import Role
    return [{'id': row.id, 'name': row.name, 'description': row.description,
             'is_db_admin': row.is_db_admin,
             'permissions': len(row.permissions or {}),
             'tables': len(row.table_permissions or {}),
             'modules': len(row.module_permissions or {})}
            for row in Role.query.order_by(Role.name).all()]


@domain_query('domain.clinical', 'encounter.timeline')
def encounter_timeline(context, params):
    from hms.models import (BloodRequest, EncounterEvent, RadiologyOrder,
                            Referral, ResultView)
    encounter = (db.session.get(Encounter, int(params.get('encounter_id')))
                 if params.get('encounter_id') else None)
    if encounter is None:
        return []
    events = []

    def add(label, detail, when, kind, url=None):
        if when is None:
            return
        events.append({'label': label, 'detail': detail or '',
                       'created_at': _value(when), 'kind': kind, 'url': url})

    for event in (EncounterEvent.query.filter_by(encounter_id=encounter.id)
                  .order_by(EncounterEvent.created_at.desc()).limit(200).all()):
        add(event.event_type.replace('_', ' ').title(), event.message,
            event.created_at, 'event')
    for record in (MedicalRecord.query.filter_by(encounter_id=encounter.id)
                   .order_by(MedicalRecord.visit_date.desc()).all()):
        add('Clinical record', record.chief_complaint, record.visit_date,
            'clinical', url_for('pages.tab', key='clinical.records',
                                tab_key='edit', record_id=record.id))
    for lab in (LaboratoryTest.query.filter_by(encounter_id=encounter.id)
                .order_by(LaboratoryTest.test_date.desc()).all()):
        add(f'Laboratory: {lab.test_type}', f'Status: {lab.status}',
            lab.test_date, 'laboratory',
            url_for('pages.tab', key='clinical.labs', tab_key='results',
                    test_id=lab.id))
    for order in (RadiologyOrder.query.filter_by(encounter_id=encounter.id)
                  .order_by(RadiologyOrder.created_at.desc()).all()):
        add(f'Radiology: {order.modality}', f'{order.body_part} · {order.status}',
            order.created_at, 'radiology',
            url_for('pages.tab', key='clinical.radiology', tab_key='view',
                    radiology_id=order.id))
    for request in (BloodRequest.query.filter_by(encounter_id=encounter.id)
                    .order_by(BloodRequest.created_at.desc()).all()):
        add(f'Blood: {request.blood_type}', f'{request.product} · {request.status}',
            request.created_at, 'blood',
            url_for('pages.tab', key='clinical.bloodbank', tab_key='status',
                    blood_request_id=request.id))
    for bill in (Billing.query.filter_by(encounter_id=encounter.id)
                 .order_by(Billing.created_at.desc()).all()):
        add(f'Invoice {bill.invoice_number}',
            f'{float(bill.total_amount or 0):.2f} · {bill.payment_status}',
            bill.created_at, 'billing',
            url_for('pages.tab', key='financial.billing', tab_key='view',
                    bill_id=bill.id))
    for referral in (Referral.query.filter_by(encounter_id=encounter.id)
                     .order_by(Referral.created_at.desc()).all()):
        add(f'Referral {referral.direction}',
            f'{referral.facility or ""} · {referral.status}',
            referral.created_at, 'referral',
            url_for('pages.tab', key='clinical.referrals', tab_key='view',
                    referral_id=referral.id))
    for view in (ResultView.query.filter_by(encounter_id=encounter.id)
                 .order_by(ResultView.created_at.desc()).all()):
        add('Result viewed' if view.viewed else 'Result ready',
            f'{view.result_type} · {view.result_reference}',
            view.created_at, 'result',
            url_for('pages.tab', key='clinical.results', tab_key='list'))
    events.sort(key=lambda item: item['created_at'] or '', reverse=True)
    return events


# ---------------------------------------------------------------------------
# Workflow and widget queries
# ---------------------------------------------------------------------------

def _workflow_task_fields(task, definition):
    step = (definition or {}).get('steps', {}).get(task.step_key, {})
    existing = task.data or {}
    mapping = {
        'text': 'text', 'textarea': 'textarea', 'number': 'number', 'date': 'date',
        'datetime': 'datetime-local', 'select': 'select', 'checkbox': 'checkbox',
        'file': 'file', 'image': 'file', 'upload': 'file',
        'gallery': 'file', 'annotation': 'textarea', 'viewer': 'text',
        'custom': 'text', 'email': 'email', 'tel': 'tel', 'phone': 'tel',
    }
    fields = []
    widget_mapping = {
        'file_upload': 'file', 'image_upload': 'file', 'gallery': 'file',
        'upload': 'file', 'annotation': 'textarea', 'external_viewer': 'text',
        'custom': 'text', 'checkbox': 'checkbox',
    }
    for index, field in enumerate((step.get('form') or {}).get('fields', [])):
        name = field.get('name') or f'field_{index}'
        widget = field.get('widget')
        field_type = (widget_mapping.get(widget) if widget else None) or \
            mapping.get(field.get('type', 'text'), 'text')
        item = {
            'key': name,
            'label': field.get('label', name.replace('_', ' ').title()),
            'type': field_type,
            'required': field.get('required', False),
            'value': existing.get(name, field.get('default', '')),
            'help': field.get('help'),
            'section': step.get('name') or 'Task',
            'icon': 'fas fa-diagram-project',
        }
        if field.get('options') or field.get('options_source'):
            item['options'] = _workflow_options(field)
            item['type'] = 'select' if item['type'] != 'multiselect' else 'multiselect'
        fields.append(item)
    return fields


def _workflow_options(field):
    if field.get('options'):
        return field['options']
    source = field.get('options_source')
    from hms.models import Clinic, ServiceCatalog
    if source == 'patients':
        return [{'value': item.id,
                 'label': f'{item.first_name} {item.last_name} ({item.patient_number})'}
                for item in Patient.query.filter_by(is_active=True)
                .order_by(Patient.last_name).all()]
    if source == 'clinics':
        return [{'value': item.id, 'label': item.display_name}
                for item in Clinic.query.filter_by(is_active=True)
                .order_by(Clinic.display_name).all()]
    if source == 'doctors':
        return [{'value': item.id, 'label': f'Dr {item.first_name} {item.last_name}'}
                for item in User.query.filter_by(active=True)
                .order_by(User.last_name).all()]
    if source == 'services':
        return [{'value': item.name, 'label': f'{item.name} — {item.unit_price}'}
                for item in ServiceCatalog.query.filter_by(is_active=True)
                .order_by(ServiceCatalog.name).all()]
    return []


@domain_query('domain.system', 'workflow.instance')
def workflow_instance(context, params):
    from hms.models import WorkflowInstance, WorkflowTask
    instance = (db.session.get(WorkflowInstance, int(params.get('instance_id')))
                if params.get('instance_id') else None)
    if instance is None:
        return {}
    task = (WorkflowTask.query.filter_by(instance_id=instance.id, status='pending')
            .order_by(WorkflowTask.id.desc()).first())
    definition = instance.definition.definition or {}
    step = definition.get('steps', {}).get(task.step_key, {}) if task else {}
    return {
        'workflow': instance.definition.name if instance.definition else instance.workflow_key,
        'version': instance.workflow_version,
        'patient': (patient_display_name(instance.patient, context.get('actor'))
                    if instance.patient else '—'),
        'encounter': (instance.encounter.encounter_number
                      if instance.encounter else '—'),
        'current_step': instance.current_step,
        'status': instance.status,
        'task_id': task.id if task else None,
        'task': task.step_key if task else '—',
        'task_name': step.get('name') if task else '—',
        'task_status': task.status if task else '—',
        'context': instance.context,
        'events': [{'when': _value(event.created_at), 'event': event.event_type,
                    'from_step': event.from_step, 'to_step': event.to_step,
                    'payload': event.payload}
                   for event in instance.events],
    }


@domain_query('domain.system', 'workflow.task_fields')
def workflow_task_fields(context, params):
    from hms.models import WorkflowTask
    task = (db.session.get(WorkflowTask, int(params.get('task_id')))
            if params.get('task_id') else None)
    if task is None:
        return []
    definition = task.instance.definition.definition or {}
    return _workflow_task_fields(task, definition)


@domain_query('domain.system', 'workflow.task')
def workflow_task(context, params):
    from hms.models import WorkflowTask
    task = (db.session.get(WorkflowTask, int(params.get('task_id')))
            if params.get('task_id') else None)
    if task is None:
        return {}
    definition = task.instance.definition.definition or {}
    step = definition.get('steps', {}).get(task.step_key, {})
    return {
        'task_id': task.id,
        'instance': task.instance_id,
        'workflow': task.instance.definition.name if task.instance.definition else '—',
        'step': task.step_key,
        'name': step.get('name', task.step_key),
        'role': task.role,
        'instructions': step.get('instructions'),
        'status': task.status,
        'data': task.data,
    }


@domain_query('domain.system', 'workflow.widgets')
def workflow_widgets(context, params):
    from hms.models import QrokflowWidget
    from packs.core_platform.widgets import BUILTIN_WIDGETS
    custom = QrokflowWidget.query.order_by(QrokflowWidget.name).all()
    rows = [{'key': item['key'], 'name': item['name'], 'category': item['category'],
             'description': item.get('description'), 'status': 'builtin'}
            for item in BUILTIN_WIDGETS]
    rows += [{'id': item.id, 'key': item.key, 'name': item.name,
              'category': item.category, 'description': item.description,
              'status': item.status}
             for item in custom]
    return rows


def workflow_widget_preview(context, params):
    from hms.models import QrokflowWidget
    widget = (db.session.get(QrokflowWidget, int(params.get('widget_id')))
              if params.get('widget_id') else None)
    if widget is None:
        return {}
    return {
        'name': widget.name,
        'html': widget.html_template,
        'css': widget.css,
        'js': widget.js,
        'csp': widget.csp,
        'height': widget.height,
        'data': widget.preview_data or {},
    }



# ---------------------------------------------------------------------------
# FMOH feature queries
# ---------------------------------------------------------------------------

@domain_query('domain.clinical', 'radiology.quota')
def radiology_quota(context, params):
    from hms.models import RadiologyExam, RadiologyOrder
    exam = (db.session.get(RadiologyExam, int(params.get('exam_id')))
            if params.get('exam_id') else None)
    if exam is None:
        return {'quota_per_day': 0, 'booked': 0, 'remaining': None}
    day = date.today()
    if params.get('date'):
        try:
            day = date.fromisoformat(params['date'])
        except ValueError:
            pass
    booked = (RadiologyOrder.query
              .filter_by(exam_id=exam.id, appointment_date=day)
              .filter(RadiologyOrder.status != 'cancelled').count())
    quota = exam.quota_per_day or 0
    return {'exam_id': exam.id, 'quota_per_day': quota, 'booked': booked,
            'remaining': max(quota - booked, 0) if quota else None}


@domain_query('domain.clinical', 'radiology.quota')
def radiology_quota(context, params):
    from hms.models import RadiologyExam, RadiologyOrder
    exam = (db.session.get(RadiologyExam, int(params.get('exam_id')))
            if params.get('exam_id') else None)
    if exam is None:
        return {'quota_per_day': 0, 'booked': 0, 'remaining': None}
    day = date.today()
    if params.get('date'):
        try:
            day = date.fromisoformat(params['date'])
        except ValueError:
            pass
    booked = (RadiologyOrder.query
              .filter_by(exam_id=exam.id, appointment_date=day)
              .filter(RadiologyOrder.status != 'cancelled').count())
    quota = exam.quota_per_day or 0
    return {'exam_id': exam.id, 'quota_per_day': quota, 'booked': booked,
            'remaining': max(quota - booked, 0) if quota else None}
def beds_summary(context, params):
    from hms.models import Bed, Room, Ward
    total = Bed.query.count()
    available = Bed.query.filter_by(status='available').count()
    occupied = Bed.query.filter_by(status='occupied').count()
    cleaning = Bed.query.filter_by(status='cleaning').count()
    return {'total': total, 'available': available, 'occupied': occupied,
            'cleaning': cleaning,
            'wards': Ward.query.count(), 'rooms': Room.query.count(),
            'occupancy': f'{round(occupied / total * 100, 1)}%' if total else '0%'}


# ---------------------------------------------------------------------------
# Pharmacy queries
# ---------------------------------------------------------------------------

@domain_query('domain.clinical', 'pharmacy.dispense_form')
def pharmacy_dispense_form(context, params):
    from hms.models import PharmacyDispense, PharmacyStock
    line = (db.session.get(PharmacyDispense, int(params.get('dispense_id')))
            if params.get('dispense_id') else None)
    if line is None:
        return {}
    available = 0
    if line.medication_id:
        available = int(PharmacyStock.query
                        .filter(PharmacyStock.medication_id == line.medication_id,
                                PharmacyStock.quantity > 0)
                        .with_entities(func.coalesce(
                            func.sum(PharmacyStock.quantity), 0)).scalar() or 0)
    remaining = max((line.quantity_ordered or 0) -
                    (line.quantity_dispensed or 0), 0)
    return {
        'dispense_id': line.id,
        'patient': (patient_display_name(line.patient, context.get('actor'))
                    if line.patient else '—'),
        'medication': line.medication_name,
        'dosage': line.dosage,
        'route': line.route or '',
        'frequency': line.frequency,
        'duration': line.duration,
        'instructions': line.instructions or '',
        'ordered': line.quantity_ordered,
        'already_dispensed': line.quantity_dispensed,
        'remaining': remaining,
        'available': available,
        'status': line.status,
        'dispensary': line.dispensary,
        'notes': line.notes,
        'quantity': remaining,
    }


@domain_query('domain.clinical', 'medication.administration_form')
def medication_administration_form(context, params):
    from hms.models import MedicationAdministration, PharmacyDispense
    line = (db.session.get(PharmacyDispense, int(params.get('dispense_id')))
            if params.get('dispense_id') else None)
    if line is None:
        return {}
    history = (MedicationAdministration.query
               .filter_by(dispense_id=line.id)
               .order_by(MedicationAdministration.administered_at.desc())
               .limit(5).all())
    return {
        'dispense_id': line.id,
        'patient': (patient_display_name(line.patient, context.get('actor'))
                    if line.patient else '—'),
        'medication': line.medication_name,
        'dose': line.dosage or '',
        'route': line.route or '',
        'frequency': line.frequency or '',
        'instructions': line.instructions or '',
        'current_status': line.status,
        'recent': ' · '.join(
            f'{row.status.replace("_", " ")} {_value(row.administered_at)}'
            for row in history) or 'No doses recorded yet.',
    }


# ---------------------------------------------------------------------------
# KPI / DHIS2-ready reporting
# ---------------------------------------------------------------------------

def _kpi_period(params):
    period = params.get('period') or 'month'
    today = date.today()
    if period == 'quarter':
        month = 3 * ((today.month - 1) // 3) + 1
        start = date(today.year, month, 1)
        end = today
    elif period == 'year':
        start = date(today.year, 1, 1)
        end = today
    elif period == 'custom':
        try:
            start = date.fromisoformat(params.get('start') or today.isoformat())
            end = date.fromisoformat(params.get('end') or today.isoformat())
        except ValueError:
            start, end = today.replace(day=1), today
    else:
        start = today.replace(day=1)
        end = today
    if end < start:
        start, end = end, start
    return period, start, end


def _kpi_metrics(context, params):
    from hms.models import (Bed, Encounter, LaboratoryTest, MedicalRecord,
                            Payment, PharmacyDispense, RadiologyOrder)
    period, start, end = _kpi_period(params)

    def compute(begin: date, finish: date) -> dict:
        start_dt = datetime.combine(begin, datetime.min.time())
        end_dt = datetime.combine(finish, datetime.max.time())
        new_patients = Patient.query.filter(
            Patient.registration_date >= start_dt,
            Patient.registration_date <= end_dt).count()
        visits = Encounter.query.filter(
            Encounter.created_at >= start_dt, Encounter.created_at <= end_dt,
            Encounter.encounter_type.in_(('outpatient',
                                          'home_consultation'))).count()
        admissions = Encounter.query.filter(
            Encounter.encounter_type == 'inpatient',
            Encounter.admitted_at >= start_dt,
            Encounter.admitted_at <= end_dt).count()
        discharges = Encounter.query.filter(
            Encounter.encounter_type == 'inpatient',
            Encounter.discharged_at >= start_dt,
            Encounter.discharged_at <= end_dt).count()
        lab_orders = LaboratoryTest.query.filter(
            LaboratoryTest.test_date >= start_dt,
            LaboratoryTest.test_date <= end_dt).count()
        radiology_orders = RadiologyOrder.query.filter(
            RadiologyOrder.created_at >= start_dt,
            RadiologyOrder.created_at <= end_dt).count()
        prescriptions = MedicalRecord.query.filter(
            MedicalRecord.created_at >= start_dt,
            MedicalRecord.created_at <= end_dt,
            MedicalRecord.medications.isnot(None)).count()
        units_dispensed = int(PharmacyDispense.query
                              .filter(PharmacyDispense.dispensed_at >= start_dt,
                                      PharmacyDispense.dispensed_at <= end_dt)
                              .with_entities(func.coalesce(
                                  func.sum(PharmacyDispense.quantity_dispensed), 0))
                              .scalar() or 0)
        billed = Billing.query.filter(
            Billing.invoice_date >= begin,
            Billing.invoice_date <= finish).with_entities(
            func.coalesce(func.sum(Billing.total_amount), 0)).scalar() or 0
        collected = Payment.query.filter(
            Payment.direction == 'payment',
            Payment.created_at >= start_dt,
            Payment.created_at <= end_dt).with_entities(
            func.coalesce(func.sum(Payment.amount), 0)).scalar() or 0
        outstanding = Billing.query.filter(
            Billing.invoice_date >= begin,
            Billing.invoice_date <= finish).with_entities(
            func.coalesce(func.sum(Billing.total_amount - Billing.paid_amount), 0)
        ).scalar() or 0
        stays = (Encounter.query
                 .filter(Encounter.encounter_type == 'inpatient',
                         Encounter.admitted_at.isnot(None),
                         Encounter.discharged_at.isnot(None),
                         Encounter.discharged_at >= start_dt,
                         Encounter.discharged_at <= end_dt).all())
        average_stay = (sum((row.discharged_at - row.admitted_at).total_seconds()
                            for row in stays) / len(stays) / 86400
                        if stays else 0)
        return {
            'new_patients': new_patients,
            'outpatient_visits': visits,
            'admissions': admissions,
            'discharges': discharges,
            'laboratory_orders': lab_orders,
            'radiology_orders': radiology_orders,
            'prescriptions': prescriptions,
            'units_dispensed': units_dispensed,
            'revenue_billed': round(float(billed), 2),
            'revenue_collected': round(float(collected), 2),
            'outstanding': round(float(outstanding), 2),
            'average_length_of_stay_days': round(average_stay, 1),
        }

    current = compute(start, end)
    span = (end - start).days + 1
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=span - 1)
    previous = compute(previous_start, previous_end)

    start_dt = datetime.combine(start, datetime.min.time())
    end_dt = datetime.combine(end, datetime.max.time())
    active_admissions = Encounter.query.filter_by(encounter_type='inpatient',
                                                  status='admitted').count()
    total_beds = Bed.query.count()
    occupied_beds = Bed.query.filter_by(status='occupied').count()
    services = (db.session.query(Clinic.display_name, func.count(Encounter.id))
                .join(Encounter, Encounter.department_id == Clinic.id)
                .filter(Encounter.created_at >= start_dt,
                        Encounter.created_at <= end_dt)
                .group_by(Clinic.display_name)
                .order_by(func.count(Encounter.id).desc()).all())
    methods = (db.session.query(Payment.method,
                                func.coalesce(func.sum(Payment.amount), 0))
               .filter(Payment.direction == 'payment',
                       Payment.created_at >= start_dt,
                       Payment.created_at <= end_dt)
               .group_by(Payment.method).order_by(Payment.method).all())

    result = {
        'period': period,
        'period_start': start.isoformat(),
        'period_end': end.isoformat(),
        'previous_period_start': previous_start.isoformat(),
        'previous_period_end': previous_end.isoformat(),
        'active_admissions': active_admissions,
        'bed_occupancy': (f'{round(occupied_beds / total_beds * 100, 1)}%'
                          if total_beds else '0%'),
        'by_service': [{'service': name or 'Unassigned', 'visits': count}
                       for name, count in services],
        'collections_by_method': [{'method': method, 'amount': round(float(amount), 2)}
                                  for method, amount in methods],
        'previous': previous,
    }
    result.update(current)
    return result


@domain_query('domain.system', 'reports.kpis')
def reports_kpis(context, params):
    return _kpi_metrics(context, params)


@domain_query('domain.system', 'reports.kpis_export')
def reports_kpis_export(context, params):
    data = _kpi_metrics(context, params)
    rows = []
    for key, value in data.items():
        if isinstance(value, (list, dict)):
            continue
        rows.append({'metric': key.replace('_', ' ').title(), 'value': value})
    for item in data['by_service']:
        rows.append({'metric': f"Visits · {item['service']}", 'value': item['visits']})
    for item in data['collections_by_method']:
        rows.append({'metric': f"Collected · {item['method']}", 'value': item['amount']})
    return rows
