"""Bend-backed domain law engine for Qrokflow.

Every mutating QF service has an explicit law in ``COMMAND_LAWS``.  The laws
are pure Bend modules under ``qf/bend/laws``; there is no ``generic`` fallback.
``validate_command`` runs the law for a command before its steps execute, and
``bend_law``/``bend_booking_guard`` run state-aware laws inside a service when
the law needs database state.

Bend is a hard dependency for command writes.  Set ``QF_BEND_REQUIRED=0`` only
for an explicit degraded environment; the default fails closed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BEND_DIR = ROOT / 'qf' / 'bend'
LAWS = BEND_DIR / 'LAWS.bend'
LAW_DIR = BEND_DIR / 'laws'
LAW_FILES = {
    'common': LAW_DIR / 'common.bend',
    'clinical': LAW_DIR / 'clinical.bend',
    'finance': LAW_DIR / 'finance.bend',
    'inventory': LAW_DIR / 'inventory.bend',
    'platform': LAW_DIR / 'platform.bend',
    'warehouse': LAW_DIR / 'warehouse.bend',
    'accounting': LAW_DIR / 'accounting.bend',
}
PROOF = BEND_DIR / 'PROOF.bend'


class BendError(RuntimeError):
    """Bend is missing, failed, or refused a write."""


def bend_bin() -> str | None:
    explicit = os.environ.get('BEND_BIN')
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which('bend')
    if found:
        return found
    home = Path(os.environ.get('BEND_HOME', Path.home() / '.bend')) / 'bin' / 'bend'
    return str(home) if home.is_file() else None


def required() -> bool:
    return os.environ.get('QF_BEND_REQUIRED', '1') != '0'


def available() -> bool:
    return (bend_bin() is not None and LAWS.is_file()
            and all(path.is_file() for path in LAW_FILES.values()))


# ---------------------------------------------------------------------------
# Explicit command -> law registry.  Never add a generic fallback: a command
# with no law is a defect and is refused by ``law_for``.
# ---------------------------------------------------------------------------

COMMAND_LAWS = {
    'appointment.checkin': 'booking',
    'appointment.create': 'booking',
    'appointment.update': 'booking',
    'bed.assign': 'bed',
    'bed.release': 'bed',
    'bed.save': 'bed',
    'billing.create': 'invoice_line',
    'billing.deposit.receive': 'deposit',
    'billing.deposit.refund': 'refund',
    'billing.invoice.create': 'invoice',
    'billing.invoice.payment': 'payment',
    'billing.invoice.update': 'invoice',
    'blood.request': 'blood',
    'chat.message.send': 'chat',
    'chat.patient.start': 'chat',
    'clinic.holiday_add': 'clinic',
    'clinic.save': 'clinic',
    'clinic.schedule': 'clinic',
    'core.field.delete': 'meta_field',
    'core.field.save': 'meta_field',
    'core.record.create': 'meta_record',
    'core.record.delete': 'meta_record',
    'core.record.update': 'meta_record',
    'core.table.save': 'meta_table',
    'core.table.sync': 'meta_table',
    'emergency.admission.create': 'encounter',
    'emergency.admission.discharge': 'encounter_status',
    'emergency.admit': 'encounter',
    'emergency.encounter.create': 'encounter',
    'emergency.order': 'charge',
    'emergency.triage': 'vitals',
    'emergency.visit.create': 'encounter',
    'encounter.discharge': 'encounter_status',
    'encounter.move': 'encounter',
    'encounter.open': 'encounter',
    'encounter.transfer': 'encounter',
    'forms.defaults.create': 'form',
    'forms.field.save': 'form_field',
    'forms.submit': 'form_submission',
    'lab.bulk_create': 'lab',
    'lab.create': 'lab',
    'leave.create': 'leave',
    'medical_record.create': 'record',
    'medical_record.update': 'record',
    'medication.bulk': 'prescription',
    'nursing.order.create': 'nursing',
    'patient.clear_context': 'patient_clear',
    'patient.merge': 'merge',
    'patient.merge.preview': 'merge',
    'patient.profile.save': 'profile',
    'patient.register': 'patient',
    'patient.set_context': 'patient_context',
    'patient.update': 'patient_update',
    'patient.view': 'patient_view',
    'pharmacy.dispense': 'dispense',
    'pharmacy.mark_unavailable': 'dispense_status',
    'pharmacy.stock.adjust': 'stock_movement',
    'pharmacy.stock.receive': 'stock_batch',
    'queue.add': 'queue',
    'radiology.order': 'radiology',
    'rcm.auth.request': 'prior_auth',
    'rcm.claim.charge': 'claim_line',
    'rcm.claim.create': 'claim',
    'rcm.claim.from_bill': 'claim',
    'rcm.claim.invoice': 'claim',
    'rcm.claim.response': 'claim_response',
    'rcm.claim.resubmit': 'claim_transition',
    'rcm.claim.scrub': 'claim_transition',
    'rcm.claim.submit': 'claim_transition',
    'referral.create': 'referral',
    'result.record': 'result_view',
    'room.save': 'room',
    'staff.user.create': 'user',
    'staff.user.reset_password': 'user',
    'staff.user.toggle_status': 'user',
    'staff.user.update': 'user',
    'system.role.permissions': 'role',
    'vitals.record': 'vitals',
    'ward.save': 'ward',
    'workflow.cancel': 'workflow_cancel',
    'workflow.start': 'workflow_start',
    'workflow.task.complete': 'workflow_task',
    'workflow.widget.save': 'widget',
    # accounting kernel (E1)
    'accounting.account.create': 'account_ok',
    'accounting.account.update': 'account_ok',
    'accounting.period.create': 'period_ok',
    'accounting.period.close': 'period_transition_ok',
    'accounting.period.lock': 'period_transition_ok',
    'accounting.currency.create': 'master_data_ok',
    'accounting.exchange_rate.set': 'currency_ok',
    'accounting.tax_code.create': 'tax_ok',
    'accounting.tax_rule.create': 'master_data_ok',
    'accounting.cost_centre.create': 'master_data_ok',
    'accounting.dimension.create': 'master_data_ok',
    'accounting.journal.create': 'journal_balanced',
    'accounting.journal.post': 'journal_balanced',
    'accounting.journal.reverse': 'journal_transition_ok',
    'accounting.journal.void': 'journal_transition_ok',
    'accounting.ar.invoice.create': 'invoice_amount_ok',
    'accounting.ap.bill.create': 'invoice_amount_ok',
    'accounting.payment.create': 'payment_amount_ok',
    'accounting.payment.allocate': 'payment_alloc_ok',
    'accounting.seed_demo': 'master_data_ok',
    'warehouse.accounting.seed_demo': 'master_data_ok',
    'warehouse.accounting.post_sale': 'journal_balanced',
    'warehouse.accounting.post_purchase': 'journal_balanced',
}

# Law name -> module alias used in generated Bend programs.
LAW_MODULE = {
    # common
    'text_ok': 'C', 'id_ok': 'C', 'positive': 'C', 'nonnegative': 'C',
    'amount_ok': 'C', 'range_ok': 'C', 'enum_ok': 'C', 'date_ok': 'C',
    'time_ok': 'C', 'pair_distinct': 'C', 'ratio_ok': 'C', 'at_least': 'C',
    'at_most': 'C',
    # clinical
    'overlaps': 'Cl', 'booking_valid': 'Cl', 'bed_status_ok': 'Cl',
    'bed_free': 'Cl', 'vitals_ok': 'Cl', 'patient_ok': 'Cl',
    'patient_update_ok': 'Cl', 'patient_context_ok': 'Cl',
    'patient_clear_ok': 'Cl', 'merge_ok': 'Cl', 'encounter_ok': 'Cl',
    'encounter_status_ok': 'Cl', 'appointment_status_ok': 'Cl',
    'ward_ok': 'Cl', 'room_ok': 'Cl', 'record_ok': 'Cl',
    'nursing_ok': 'Cl', 'queue_ok': 'Cl', 'chat_ok': 'Cl',
    'referral_ok': 'Cl', 'blood_ok': 'Cl', 'radiology_ok': 'Cl',
    'lab_ok': 'Cl', 'result_view_ok': 'Cl', 'medication_ok': 'Cl',
    'profile_ok': 'Cl', 'leave_ok': 'Cl', 'surgery_ok': 'Cl',
    'dialysis_ok': 'Cl', 'care_admit_ok': 'Cl', 'observation_ok': 'Cl', 'specimen_ok': 'Cl', 'report_ok': 'Cl', 'blood_unit_ok': 'Cl', 'crossmatch_ok': 'Cl',
    # finance
    'payment_ok': 'Fi', 'refund_ok': 'Fi', 'deposit_ok': 'Fi',
    'invoice_ok': 'Fi', 'invoice_line_ok': 'Fi', 'claim_ok': 'Fi',
    'claim_line_ok': 'Fi', 'claim_response_ok': 'Fi',
    'claim_transition_ok': 'Fi', 'prior_auth_ok': 'Fi', 'charge_ok': 'Fi',
    'payer_ok': 'Fi',
    # inventory
    'dispense_ok': 'In', 'stock_ok': 'In', 'batch_ok': 'In',
    'movement_ok': 'In', 'dispense_status_ok': 'In',
    'administration_ok': 'In', 'medication_stock_ok': 'In',
    'prescription_ok': 'In',
    # platform
    'workflow_ok': 'Pl', 'workflow_task_ok': 'Pl',
    'workflow_transition_ok': 'Pl', 'workflow_start_ok': 'Pl',
    'workflow_cancel_ok': 'Pl', 'form_ok': 'Pl', 'form_field_ok': 'Pl',
    'form_submission_ok': 'Pl', 'meta_table_ok': 'Pl', 'meta_field_ok': 'Pl',
    'meta_record_ok': 'Pl', 'role_ok': 'Pl', 'user_ok': 'Pl',
    'setting_ok': 'Pl', 'catalog_ok': 'Pl', 'menu_ok': 'Pl',
    'module_ok': 'Pl', 'widget_ok': 'Pl', 'schema_name_ok': 'Pl',
    'equipment_ok': 'Pl', 'housekeeping_ok': 'Pl', 'page_widget_ok': 'Pl',
    # warehouse
    'warehouse_item_ok': 'Wh', 'warehouse_ok': 'Wh',
    'warehouse_location_ok': 'Wh', 'warehouse_partner_ok': 'Wh',
    'warehouse_stock_ok': 'Wh', 'purchase_order_ok': 'Wh',
    'sales_order_ok': 'Wh', 'shipment_ok': 'Wh',
    'shipment_transition_ok': 'Wh',
    # accounting
    'master_data_ok': 'Ac', 'account_ok': 'Ac', 'period_ok': 'Ac',
    'period_transition_ok': 'Ac', 'journal_balanced': 'Ac',
    'journal_line_ok': 'Ac', 'journal_transition_ok': 'Ac',
    'invoice_amount_ok': 'Ac', 'tax_ok': 'Ac', 'tax_calc_ok': 'Ac',
    'currency_ok': 'Ac', 'payment_amount_ok': 'Ac', 'payment_alloc_ok': 'Ac',
}

BEND_PRELUDE = [
    'import Base',
    'import ./laws/common.bend as C',
    'import ./laws/clinical.bend as Cl',
    'import ./laws/finance.bend as Fi',
    'import ./laws/inventory.bend as In',
    'import ./laws/platform.bend as Pl',
    'import ./laws/warehouse.bend as Wh',
    'import ./laws/accounting.bend as Ac',
    '',
]


def law_for(name: str) -> str:
    """Return the explicit law for a command, refusing unmapped commands."""
    if name not in COMMAND_LAWS:
        raise BendError(f'no Bend law is registered for command {name!r}')
    return COMMAND_LAWS[name]


def command_laws() -> dict[str, str]:
    return dict(COMMAND_LAWS)


# ---------------------------------------------------------------------------
# Value helpers
# ---------------------------------------------------------------------------

def _int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    text = str(value).strip().replace(',', '')
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _int_at(data: dict, *keys, default=None):
    for key in keys:
        if key in (data or {}):
            value = _int(data.get(key))
            if value is not None:
                return value
    return default


def _text_at(data: dict, *keys):
    for key in keys:
        value = (data or {}).get(key)
        if value not in (None, ''):
            return str(value)
    return ''


def _len_at(data: dict, *keys):
    return len(_text_at(data, *keys))


def _count(value):
    if isinstance(value, dict):
        return len(value)
    if isinstance(value, (list, tuple, set)):
        return len(value)
    return _int(value) or 0


def _minutes(value) -> int:
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if isinstance(value, date):
        return 0
    if isinstance(value, str):
        text = value.strip()
        if 'T' in text:
            text = text.split('T', 1)[1]
        if ':' in text:
            try:
                hour, minute = text.split(':')[:2]
                return int(hour) * 60 + int(minute)
            except ValueError:
                return 0
        return _int(text) or 0
    return _int(value) or 0


def _ymd(value):
    if isinstance(value, datetime):
        return value.year, value.month, value.day
    if isinstance(value, date):
        return value.year, value.month, value.day
    if isinstance(value, str):
        text = value.strip()
        if len(text) >= 10 and text[4] == '-' and text[7] == '-':
            try:
                return int(text[0:4]), int(text[5:7]), int(text[8:10])
            except ValueError:
                return 0, 0, 0
    return 0, 0, 0


def _age(value) -> int:
    year, month, day = _ymd(value)
    if not year:
        return 0
    today = date.today()
    age = today.year - year - ((today.month, today.day) < (month, day))
    return max(age, 0)


def _bool(value) -> bool:
    return str(value).lower() in ('1', 'true', 'yes', 'y', 'on')


def _enum(value, mapping, default=0):
    if value is None:
        return default
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return value
    text = str(value).strip().lower().replace('-', '_').replace(' ', '_')
    if text in mapping:
        return mapping[text]
    number = _int(text)
    return number if number is not None else default


BED_STATUS = {'available': 0, 'occupied': 1, 'blocked': 2, 'cleaning': 3}
APPOINTMENT_STATUS = {'scheduled': 0, 'checked_in': 1, 'completed': 2,
                      'cancelled': 3, 'no_show': 4, 'rescheduled': 5}
ENCOUNTER_TYPE = {'outpatient': 0, 'home_consultation': 1, 'er': 2,
                  'emergency': 2, 'inpatient': 3, 'admission': 3,
                  'follow_up': 4}
ENCOUNTER_STATUS = {'active': 0, 'triaged': 1, 'in_consultation': 2,
                    'admitted': 3, 'discharged': 4, 'cancelled': 5,
                    'closed': 6}
PRIORITY = {'routine': 0, 'urgent': 1, 'stat': 2, 'emergency': 3}
NURSING_STATUS = {'ordered': 0, 'acknowledged': 1, 'completed': 2,
                  'cancelled': 3, 'refused': 4}
QUEUE_STATUS = {'waiting': 0, 'called': 1, 'in_service': 2,
                'completed': 3, 'cancelled': 4}
DIRECTION = {'inbound': 0, 'outbound': 1, 'feedback': 2}
BLOOD_TYPE = {'o-': 0, 'o+': 1, 'a-': 2, 'a+': 3, 'b-': 4, 'b+': 5,
              'ab-': 6, 'ab+': 7}
URGENCY = {'routine': 0, 'urgent': 1, 'stat': 2, 'emergency': 3}
CLAIM_STATUS = {'draft': 0, 'ready': 1, 'submitted': 2, 'denied': 3,
                'paid': 4, 'hold': 5, 'void': 6}
TASK_STATUS = {'pending': 0, 'in_progress': 1, 'completed': 2,
               'cancelled': 3, 'skipped': 4}
FORM_TYPE = {'text': 0, 'textarea': 1, 'number': 2, 'date': 3,
             'datetime': 4, 'select': 5, 'checkbox': 6, 'radio': 7,
             'file': 8, 'image': 9, 'video': 10, 'json': 11,
             'signature': 12}
WIDGET_KIND = {'html': 0, 'chart': 1, 'image': 2, 'viewer': 3,
               'upload': 4, 'annotation': 5}
PAGE_WIDGET_KIND = {'metric': 0, 'list': 1, 'chart': 2, 'detail': 3,
                    'quick_actions': 4, 'custom': 5}
ACCOUNT_TYPE = {'asset': 0, 'liability': 1, 'equity': 2, 'income': 3,
                'expense': 4}
ACCOUNT_NORMAL = {'debit': 0, 'credit': 1}
PERIOD_STATUS = {'open': 0, 'closed': 1, 'locked': 2}
JOURNAL_STATUS = {'draft': 0, 'posted': 1, 'reversed': 2, 'voided': 3}
TAX_KIND = {'exclusive': 0, 'inclusive': 1}
TAX_ROUNDING = {'half_up': 0, 'half_even': 1, 'bankers': 1,
                'up': 2, 'ceil': 2, 'down': 3, 'floor': 3, 'truncate': 3}


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _first_value(data: dict, *keys):
    for key in keys:
        value = (data or {}).get(key)
        if not _blank(value):
            return value
    return None


def _money_cents(value) -> int:
    """Round a money amount to half-up cents (negative values are preserved
    so Bend law checks can refuse them rather than silently clamping to 0)."""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
    try:
        amount = Decimal(str(value if not _blank(value) else 0))
        return int((amount * 100).quantize(Decimal('1'),
                                           rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        return 0


def _rate_bps(data: dict) -> int:
    raw = data.get('rate_percent')
    try:
        if not _blank(raw):
            rate = float(raw) / 100.0
        else:
            rate = float(_first_value(data, 'rate', 'tax_rate') or 0)
            if rate > 1:
                rate = rate / 100.0
        return int(round(rate * 10000))
    except (TypeError, ValueError):
        return 0


def _array_values(data: dict, names) -> list:
    for name in names:
        item = (data or {}).get(name)
        if item is None:
            item = (data or {}).get(name + '[]')
        if isinstance(item, (list, tuple)):
            return list(item)
        if not _blank(item):
            return [item]
    return []


def _invoice_lines(data: dict) -> list:
    """Normalise invoice/bill JSON or parallel-array lines for Bend checks."""
    raw = _first_value(data, 'lines', 'lines_json')
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = []
    if isinstance(raw, list) and raw:
        return [item for item in raw if isinstance(item, dict)]
    descriptions = _array_values(
        data, ('line_description', 'lines_description'))
    quantities = _array_values(data, ('line_quantity', 'lines_quantity'))
    prices = _array_values(data, ('line_unit_price', 'lines_unit_price'))
    amounts = _array_values(data, ('line_amount', 'lines_amount'))
    count = max(len(descriptions), len(quantities), len(prices), len(amounts))
    rows = []
    for index in range(count):
        row = {
            'description': descriptions[index] if index < len(descriptions) else None,
            'quantity': quantities[index] if index < len(quantities) else None,
            'unit_price': prices[index] if index < len(prices) else None,
            'amount': amounts[index] if index < len(amounts) else None,
        }
        if all(_blank(value) for value in row.values()):
            continue
        rows.append(row)
    return rows


def _accounting_lines(data: dict) -> list:
    raw = data.get('lines')
    if raw in (None, ''):
        raw = data.get('lines_json')
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = []
    if isinstance(raw, list) and raw:
        return raw
    # Page forms may submit a repeater as parallel arrays.  Normalise those
    # into the same line shape as JSON lines so the Bend law can check them.
    data = data or {}
    for prefix in ('lines_', 'line_'):
        def values(name):
            item = data.get(prefix + name)
            if item is None:
                item = data.get(prefix + name + '[]')
            if isinstance(item, (list, tuple)):
                return list(item)
            return [] if item in (None, '') else [item]
        accounts = values('account_id')
        debits = values('debit')
        credits = values('credit')
        descriptions = values('description')
        if not accounts and not debits and not credits:
            continue
        count = max(len(accounts), len(debits), len(credits)) if (
            accounts or debits or credits) else 0
        rows = []
        for index in range(count):
            row = {
                'account_id': accounts[index] if index < len(accounts) else None,
                'debit': debits[index] if index < len(debits) else 0,
                'credit': credits[index] if index < len(credits) else 0,
            }
            if index < len(descriptions):
                row['description'] = descriptions[index]
            if any(str(value or '').strip() not in ('', '0', '0.0')
                   for key, value in row.items() if key != 'description'):
                rows.append(row)
        if rows:
            return rows
    return []


def _id_checks(checks: list[str], data: dict, *keys):
    for key in keys:
        if key in (data or {}):
            checks.append(f'C.id_ok({_int(data.get(key)) or 0})')


def _range_check(checks, value, lo, hi):
    if value is not None:
        checks.append(f'C.range_ok({value}, {lo}, {hi})')


def _positive_check(checks, value):
    if value is not None:
        checks.append(f'C.positive({value})')


def _checks_for(name: str, data: dict) -> list[str]:
    """Build the Bend checks for one command.

    Only fields present in the payload are asserted here; a service's own
    ``assert`` steps enforce required inputs.  State-dependent laws are also
    asserted inside the YAML via ``bend_law`` where the database row supplies
    the remaining operands.
    """
    data = data or {}
    checks: list[str] = []

    if name in ('appointment.create', 'appointment.update'):
        _id_checks(checks, data, 'patient_id', 'doctor_id', 'appointment_id',
                   'clinic_id')
        doctor = _int_at(data, 'doctor_id', default=0)
        duration = _int_at(data, 'duration_minutes', default=30)
        start_text = _text_at(data, 'appointment_time', 'start')
        if doctor or start_text or 'duration_minutes' in data:
            start = _minutes(start_text) if start_text else 540
            checks.append(f'Cl.booking_valid({doctor or 0}, {start}, {duration})')
        status = data.get('status')
        if status is not None:
            checks.append('Cl.appointment_status_ok(%d)' %
                          _enum(status, APPOINTMENT_STATUS))
    elif name == 'appointment.checkin':
        _id_checks(checks, data, 'appointment_id', 'patient_id')
        checks.append('Cl.appointment_status_ok(%d)' %
                      _enum(data.get('status'), APPOINTMENT_STATUS, 1))

    elif name in ('bed.assign', 'bed.release', 'bed.save'):
        _id_checks(checks, data, 'bed_id', 'patient_id', 'ward_id', 'room_id',
                   'encounter_id')
        if name == 'bed.assign':
            status = _enum(data.get('status'), BED_STATUS, 0)
            same = bool(data.get('patient_id')) and _bool(
                data.get('same_patient', False))
            checks.append(f'Cl.bed_free({status}, {"True{}" if same else "False{}"})')
        elif data.get('status') is not None:
            checks.append('Cl.bed_status_ok(%d)' %
                          _enum(data.get('status'), BED_STATUS))
        if data.get('ward'):
            checks.append(f'C.text_ok({json.dumps(str(data.get("ward")))})')
        if data.get('bed_number'):
            checks.append(f'C.text_ok({json.dumps(str(data.get("bed_number")))})')

    elif name == 'billing.create':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        amount = _int_at(data, 'amount', 'unit_price', 'price', default=0)
        quantity = _int_at(data, 'quantity', default=1)
        total = _int_at(data, 'total', default=amount * max(quantity, 1))
        checks.append(f'Fi.invoice_line_ok({max(quantity, 1)}, {max(amount, 0)}, {max(total, 0)})')

    elif name == 'billing.deposit.receive':
        _id_checks(checks, data, 'patient_id')
        amount = _int_at(data, 'amount', 'payment_amount', default=0)
        checks.append(f'Fi.deposit_ok({max(amount, 0)}, {max(amount, 0)})')

    elif name == 'billing.deposit.refund':
        _id_checks(checks, data, 'patient_id')
        amount = _int_at(data, 'amount', 'payment_amount', default=0)
        balance = _int_at(data, 'balance', 'deposit_balance', default=amount)
        checks.append(f'Fi.refund_ok({max(amount, 0)}, {max(balance, 0)})')

    elif name in ('billing.invoice.create', 'billing.invoice.update'):
        _id_checks(checks, data, 'patient_id', 'bill_id', 'invoice_id')
        names = data.get('service_name') or data.get('service_description')
        amounts = data.get('service_amount') or data.get('unit_price')
        quantities = data.get('service_quantity') or data.get('quantity')
        totals = data.get('service_total') or data.get('total')
        if isinstance(names, list) or isinstance(amounts, list) or isinstance(
                quantities, list):
            names = names if isinstance(names, list) else ([names] if names else [])
            amounts = amounts if isinstance(amounts, list) else ([amounts] if amounts else [])
            quantities = quantities if isinstance(quantities, list) else ([quantities] if quantities else [])
            totals = totals if isinstance(totals, list) else ([totals] if totals else [])
            count = max(len(names), len(amounts), len(quantities))
            for index in range(count):
                amount = _int(amounts[index]) if index < len(amounts) else 0
                quantity = _int(quantities[index]) if index < len(quantities) else 1
                total = (_int(totals[index]) if index < len(totals)
                         else (amount or 0) * max(quantity or 1, 1))
                checks.append('Fi.invoice_line_ok(%d, %d, %d)' % (
                    max(quantity or 1, 1), max(amount or 0, 0), max(total or 0, 0)))
        total = _int_at(data, 'total_amount', 'invoice_total')
        paid = _int_at(data, 'paid_amount', 'invoice_paid', default=0)
        lines = _count(names) if names else _int_at(data, 'line_count', default=0)
        if total is not None:
            checks.append(f'Fi.invoice_ok({max(total, 0)}, {max(paid or 0, 0)}, '
                          f'{max(lines, 0)}, {max(total, 0)})')

    elif name == 'billing.invoice.payment':
        _id_checks(checks, data, 'bill_id', 'invoice_id', 'patient_id')
        amount = _int_at(data, 'payment_amount', 'amount', default=0)
        total = _int_at(data, 'total_amount', 'invoice_total')
        paid = _int_at(data, 'paid_amount', 'invoice_paid')
        if total is not None and paid is not None:
            checks.append(f'Fi.payment_ok({max(amount, 0)}, {max(total, 0)}, '
                          f'{max(paid, 0)})')
        else:
            checks.append(f'Fi.payment_ok({max(amount, 0)}, {max(amount, 0)}, 0)')

    elif name == 'blood.request':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        units = _int_at(data, 'units', 'quantity', default=1)
        blood = _enum(data.get('blood_type'), BLOOD_TYPE)
        checks.append(f'Cl.blood_ok({_int_at(data, "patient_id", default=1)}, '
                      f'{max(units, 0)}, {blood})')

    elif name == 'chat.message.send':
        _id_checks(checks, data, 'room_id')
        body = _text_at(data, 'body', 'message')
        checks.append(f'Cl.chat_ok({_int_at(data, "room_id", default=1)}, {len(body)})')

    elif name == 'chat.patient.start':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        checks.append(f'Cl.patient_context_ok({_int_at(data, "patient_id", default=1)}, True{{}})')

    elif name == 'clinic.holiday_add':
        _id_checks(checks, data, 'clinic_id')
        y, m, d = _ymd(_text_at(data, 'holiday_date', 'date'))
        if y:
            checks.append(f'C.date_ok({y}, {m}, {d})')
        name_text = _text_at(data, 'name', 'display_name')
        if name_text:
            checks.append(f'C.text_ok({json.dumps(name_text)})')

    elif name in ('clinic.save', 'clinic.schedule'):
        _id_checks(checks, data, 'clinic_id', 'id')
        text = _text_at(data, 'name', 'display_name', 'clinic_name')
        if text:
            checks.append(f'C.text_ok({json.dumps(text)})')
        _range_check(checks, _int_at(data, 'slot_minutes'), 5, 240)
        for key in ('open_time', 'close_time'):
            value = _text_at(data, key)
            if ':' in value:
                checks.append(f'C.time_ok({_minutes(value) // 60}, {_minutes(value) % 60})')

    elif name == 'core.field.delete':
        _id_checks(checks, data, 'field_id', 'table_id')

    elif name == 'core.field.save':
        _id_checks(checks, data, 'field_id', 'table_id')
        name_len = _len_at(data, 'name', 'field_name')
        if name_len:
            checks.append(f'Pl.meta_field_ok({name_len}, '
                          f'{_enum(data.get("field_type") or data.get("type"), FORM_TYPE)})')

    elif name in ('core.record.create', 'core.record.update', 'core.record.delete'):
        _id_checks(checks, data, 'table_id', 'record_id')
        table_id = _int_at(data, 'table_id', default=1)
        values = data.get('values') or data.get('data') or {}
        checks.append(f'Pl.meta_record_ok({table_id}, {_count(values)})')

    elif name in ('core.table.save', 'core.table.sync'):
        _id_checks(checks, data, 'table_id')
        name_len = _len_at(data, 'name', 'table_name')
        if name_len:
            fields = data.get('fields') or []
            checks.append(f'Pl.meta_table_ok({name_len}, {_count(fields)})')

    elif name in ('emergency.visit.create', 'emergency.encounter.create'):
        _id_checks(checks, data, 'patient_id')
        checks.append('Cl.encounter_ok(%d, %d, 0)' % (
            _int_at(data, 'patient_id', default=1),
            _enum(data.get('encounter_type'), ENCOUNTER_TYPE, 0)))

    elif name in ('emergency.admit', 'emergency.admission.create'):
        _id_checks(checks, data, 'patient_id', 'encounter_id', 'bed_id')
        checks.append('Cl.encounter_ok(%d, 3, 3)' %
                      _int_at(data, 'patient_id', default=1))

    elif name == 'emergency.admission.discharge':
        _id_checks(checks, data, 'encounter_id')
        checks.append('Cl.encounter_status_ok(4)')

    elif name == 'emergency.triage':
        _id_checks(checks, data, 'encounter_id', 'patient_id')
        systolic = _int_at(data, 'systolic')
        if systolic is not None:
            diastolic = _int_at(data, 'diastolic', default=0)
            pulse = _int_at(data, 'pulse', 'heart_rate', default=60)
            temp = _int_at(data, 'temperature_x10')
            if temp is None:
                temperature = data.get('temperature')
                temp = int(float(temperature) * 10) if temperature not in (None, '') else 370
            spo2 = _int_at(data, 'spo2', 'oxygen_saturation', default=98)
            checks.append('Cl.vitals_ok(%d, %d, %d, %d, %d)' % (
                max(systolic, 0), max(diastolic, 0), max(pulse, 0),
                max(temp, 0), max(spo2, 0)))

    elif name == 'emergency.order':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        amount = _int_at(data, 'amount', 'price', default=0)
        quantity = _int_at(data, 'quantity', default=1)
        checks.append(f'Fi.charge_ok({max(amount, 0)}, {max(quantity, 1)})')

    elif name in ('encounter.open', 'encounter.move', 'encounter.transfer'):
        _id_checks(checks, data, 'patient_id', 'encounter_id', 'bed_id',
                   'ward_id', 'department_id')
        if name == 'encounter.open':
            checks.append('Cl.encounter_ok(%d, %d, 0)' % (
                _int_at(data, 'patient_id', default=1),
                _enum(data.get('encounter_type'), ENCOUNTER_TYPE, 0)))

    elif name == 'encounter.discharge':
        _id_checks(checks, data, 'encounter_id')
        checks.append('Cl.encounter_status_ok(4)')

    elif name == 'forms.defaults.create':
        checks.append('Pl.form_ok(1, 0, 0)')

    elif name == 'forms.field.save':
        _id_checks(checks, data, 'field_id', 'form_id', 'template_id')
        label_len = _len_at(data, 'label', 'name', 'field_name')
        if label_len:
            checks.append('Pl.form_field_ok(%d, %d, %s)' % (
                _enum(data.get('field_type') or data.get('type'), FORM_TYPE),
                label_len, 'True{}' if _bool(data.get('required')) else 'False{}'))

    elif name == 'forms.submit':
        _id_checks(checks, data, 'template_id', 'form_id', 'submission_id')
        values = data.get('values') or data.get('data') or data.get('fields') or {}
        provided = _count(values)
        required = _count(data.get('required')) if data.get('required') is not None else 0
        checks.append('Pl.form_submission_ok(%d, %d, %d)' % (
            _int_at(data, 'template_id', 'form_id', default=1),
            max(provided, 0), max(required, 0)))

    elif name in ('lab.create', 'lab.bulk_create'):
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        patient = _int_at(data, 'patient_id', default=1)
        tests = data.get('test_type') or data.get('tests') or []
        if not isinstance(tests, list):
            tests = [tests]
        if name == 'lab.bulk_create' and tests and isinstance(tests[0], dict):
            for item in tests:
                checks.append('Cl.lab_ok(%d, %d, %d)' % (
                    patient, len(_text_at(item, 'test_type', 'name')),
                    _enum(item.get('urgency'), URGENCY)))
        else:
            test_len = _len_at(data, 'test_type', 'test_name', 'name') or 1
            checks.append('Cl.lab_ok(%d, %d, %d)' % (
                patient, test_len, _enum(data.get('urgency'), URGENCY)))

    elif name == 'leave.create':
        _id_checks(checks, data, 'doctor_id')
        doctor = _int_at(data, 'doctor_id', default=1)
        start_text = _text_at(data, 'start', 'appointment_time', 'start_time')
        start = _minutes(start_text) if start_text else 540
        duration = _int_at(data, 'duration', 'duration_minutes', default=60)
        checks.append(f'Cl.leave_ok({doctor}, {start}, {max(duration, 0)})')

    elif name in ('medical_record.create', 'medical_record.update'):
        _id_checks(checks, data, 'patient_id', 'encounter_id', 'record_id')
        encounter = _int_at(data, 'encounter_id', 'patient_id', default=1)
        diagnosis = data.get('diagnosis') or data.get('diagnoses') or []
        medications = data.get('medications') or data.get('medication_name') or []
        checks.append('Cl.record_ok(%d, %d, %d)' % (
            encounter, min(_count(diagnosis), 100), min(_count(medications), 100)))

    elif name == 'medication.bulk':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        names = data.get('medication_name') or data.get('medications') or []
        if not isinstance(names, list):
            names = [names]
        quantities = data.get('medication_quantity') or []
        if not isinstance(quantities, list):
            quantities = [quantities]
        durations = data.get('medication_duration') or []
        if not isinstance(durations, list):
            durations = [durations]
        if not names:
            checks.append('In.prescription_ok(1, 0)')
        for index, item in enumerate(names):
            quantity = _int(quantities[index]) if index < len(quantities) else 1
            duration = _int(durations[index]) if index < len(durations) else 0
            checks.append('In.prescription_ok(%d, %d)' % (
                max(quantity or 1, 1), max(duration or 0, 0)))

    elif name == 'nursing.order.create':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        checks.append('Cl.nursing_ok(%d, %d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _enum(data.get('priority'), PRIORITY),
            _enum(data.get('status'), NURSING_STATUS)))

    elif name == 'patient.clear_context':
        checks.append('Cl.patient_clear_ok(True{})')

    elif name in ('patient.merge', 'patient.merge.preview'):
        _id_checks(checks, data, 'target', 'duplicate', 'target_id', 'duplicate_id')
        target = _int_at(data, 'target', 'target_id', default=0)
        duplicate = _int_at(data, 'duplicate', 'duplicate_id', default=0)
        checks.append(f'Cl.merge_ok({target}, {duplicate})')

    elif name == 'patient.profile.save':
        _id_checks(checks, data, 'patient_id', 'entry_id')
        value_len = _len_at(data, 'value', 'notes', 'title') or 1
        checks.append('Cl.profile_ok(%d, %d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _enum(data.get('category'), {'note': 0, 'allergy': 1,
                                          'condition': 2, 'family': 3,
                                          'social': 4, 'other': 9}),
            value_len))

    elif name == 'patient.register':
        first = _text_at(data, 'first_name')
        last = _text_at(data, 'last_name')
        name_len = len((first + last).strip()) or _len_at(data, 'name')
        age = _age(_text_at(data, 'date_of_birth', 'dob'))
        if not age:
            age = _int_at(data, 'age', default=0)
        identifier = max(_len_at(data, 'patient_number', 'phone', 'codeword',
                                 'national_id', 'identifier'), 1)
        checks.append('Cl.patient_ok(1, %d, %d, %d, %d)' % (
            name_len, min(age, 130),
            _enum(data.get('gender'), {'male': 0, 'm': 0, 'female': 1,
                                       'f': 1, 'other': 2, 'unknown': 3}),
            identifier))

    elif name == 'patient.set_context':
        _id_checks(checks, data, 'patient_id')
        checks.append(f'Cl.patient_context_ok({_int_at(data, "patient_id", default=1)}, True{{}})')

    elif name == 'patient.update':
        _id_checks(checks, data, 'patient_id')
        name_len = _len_at(data, 'first_name', 'last_name', 'name')
        if name_len:
            age = _age(_text_at(data, 'date_of_birth', 'dob'))
            if not age:
                age = _int_at(data, 'age', default=0)
            checks.append('Cl.patient_update_ok(%d, %d, %d)' % (
                _int_at(data, 'patient_id', default=1), name_len, min(age, 130)))

    elif name == 'patient.view':
        _id_checks(checks, data, 'patient_id')
        checks.append(f'Cl.patient_context_ok({_int_at(data, "patient_id", default=1)}, True{{}})')

    elif name == 'pharmacy.dispense':
        _id_checks(checks, data, 'dispense_id', 'line_id', 'patient_id')
        quantity = _int_at(data, 'quantity', default=0)
        remaining = _int_at(data, 'remaining', default=quantity)
        stock = _int_at(data, 'available', 'stock', default=quantity)
        checks.append('In.dispense_ok(%d, %d, %d)' % (
            max(quantity, 0), max(remaining, 0), max(stock, 0)))

    elif name == 'pharmacy.mark_unavailable':
        _id_checks(checks, data, 'dispense_id', 'line_id')
        ordered = _int_at(data, 'quantity_ordered', 'ordered', default=1)
        checks.append('In.dispense_status_ok(4, 0, %d)' % max(ordered, 0))

    elif name == 'pharmacy.stock.adjust':
        _id_checks(checks, data, 'stock_id', 'medication_id')
        quantity = _int_at(data, 'quantity', 'adjustment', 'delta', default=0)
        resulting = _int_at(data, 'resulting_stock', 'new_quantity', 'stock',
                            default=quantity)
        kind = _enum(data.get('kind') or data.get('movement_type'),
                     {'receive': 0, 'dispense': 1, 'adjust': 2, 'adjustment': 2,
                      'transfer': 3}, 2)
        checks.append('In.movement_ok(%d, %d, %d)' % (
            max(quantity, 0), max(resulting, 0), kind))

    elif name == 'pharmacy.stock.receive':
        _id_checks(checks, data, 'medication_id', 'stock_id')
        quantity = _int_at(data, 'quantity', default=0)
        expiry_year = _ymd(_text_at(data, 'expiry_date', 'expiry'))[0]
        current_year = date.today().year
        reorder = _int_at(data, 'reorder_level', default=0)
        checks.append('In.batch_ok(%d, %d, %d, %d)' % (
            max(quantity, 0), expiry_year or current_year,
            current_year, max(reorder, 0)))

    elif name == 'queue.add':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        checks.append('Cl.queue_ok(%d, %d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _enum(data.get('priority'), PRIORITY),
            _enum(data.get('status'), QUEUE_STATUS)))

    elif name == 'radiology.order':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        checks.append('Cl.radiology_ok(%d, %d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _len_at(data, 'exam_type', 'exam', 'test_type', 'name') or 1,
            _enum(data.get('urgency'), URGENCY)))

    elif name == 'rcm.auth.request':
        _id_checks(checks, data, 'patient_id', 'payer_id')
        checks.append('Fi.prior_auth_ok(%d, %d)' % (
            max(_int_at(data, 'amount', 'total', default=0), 0),
            _enum(data.get('status'), {'pending': 0, 'approved': 1,
                                        'denied': 2, 'expired': 3,
                                        'cancelled': 4})))

    elif name == 'rcm.claim.charge':
        _id_checks(checks, data, 'claim_id', 'patient_id')
        quantity = _int_at(data, 'quantity', default=1)
        unit_price = _int_at(data, 'unit_price', 'amount', default=0)
        total = _int_at(data, 'total', default=(unit_price or 0) * max(quantity or 1, 1))
        checks.append('Fi.claim_line_ok(%d, %d, %d)' % (
            max(quantity or 1, 1), max(unit_price or 0, 0), max(total or 0, 0)))

    elif name in ('rcm.claim.create', 'rcm.claim.from_bill', 'rcm.claim.invoice'):
        _id_checks(checks, data, 'claim_id', 'patient_id', 'bill_id', 'payer_id')
        total = _int_at(data, 'total_amount', 'total', 'amount')
        if total is not None:
            lines = data.get('lines') or data.get('claim_lines') or []
            sum_lines = _int_at(data, 'sum_lines')
            if sum_lines is None:
                sum_lines = total
            approved = _int_at(data, 'approved_amount', 'approved', default=0)
            checks.append(f'Fi.claim_ok({max(total, 0)}, {max(sum_lines, 0)}, '
                          f'{max(approved, 0)})')
        else:
            checks.append('Fi.claim_ok(0, 0, 0)')

    elif name == 'rcm.claim.response':
        _id_checks(checks, data, 'claim_id', 'patient_id')
        approved = _int_at(data, 'approved_amount', 'approved', default=0)
        total = _int_at(data, 'total_amount', 'total', default=approved)
        checks.append('Fi.claim_response_ok(%d, %d, %d)' % (
            max(approved, 0), max(total, 0),
            _enum(data.get('status'), CLAIM_STATUS)))

    elif name in ('rcm.claim.resubmit', 'rcm.claim.submit', 'rcm.claim.scrub'):
        _id_checks(checks, data, 'claim_id', 'patient_id')
        if name == 'rcm.claim.submit':
            before, after = _enum(data.get('from_status'), CLAIM_STATUS, 1), 2
        elif name == 'rcm.claim.scrub':
            before, after = _enum(data.get('from_status'), CLAIM_STATUS, 0), 1
        else:
            before, after = _enum(data.get('from_status'), CLAIM_STATUS, 3), 2
        if data.get('to_status') is not None:
            after = _enum(data.get('to_status'), CLAIM_STATUS, after)
        checks.append(f'Fi.claim_transition_ok({before}, {after})')

    elif name == 'referral.create':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        checks.append('Cl.referral_ok(%d, %d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _enum(data.get('direction'), DIRECTION),
            _len_at(data, 'reason', 'notes', 'description') or 1))

    elif name == 'result.record':
        _id_checks(checks, data, 'patient_id', 'encounter_id', 'result_id',
                   'test_id')
        checks.append('Cl.result_view_ok(%d, %d)' % (
            _int_at(data, 'patient_id', default=1),
            _int_at(data, 'result_id', 'test_id', default=1)))

    elif name == 'room.save':
        _id_checks(checks, data, 'room_id', 'ward_id')
        checks.append('Cl.room_ok(%d, %d)' % (
            _int_at(data, 'ward_id', default=1),
            max(_int_at(data, 'capacity', 'beds', default=1), 0)))

    elif name == 'staff.user.create':
        _id_checks(checks, data, 'user_id', 'role_id')
        checks.append('Pl.user_ok(1, %d, %d)' % (
            _len_at(data, 'username', 'email') or 1,
            max(_count(data.get('roles')) or _int_at(data, 'role_id', default=1), 1)))

    elif name in ('staff.user.update', 'staff.user.reset_password',
                  'staff.user.toggle_status'):
        _id_checks(checks, data, 'user_id')
        user_id = _int_at(data, 'user_id', default=1)
        username_len = _len_at(data, 'username', 'email') or 1
        roles = max(_count(data.get('roles')) or _int_at(data, 'role_id', default=1), 1)
        checks.append(f'Pl.user_ok({user_id}, {username_len}, {roles})')

    elif name == 'system.role.permissions':
        _id_checks(checks, data, 'role_id')
        permissions = data.get('permissions') or data.get('grants') or []
        checks.append('Pl.role_ok(%d, %d)' % (
            _len_at(data, 'name', 'role_name') or 1, _count(permissions)))

    elif name == 'vitals.record':
        _id_checks(checks, data, 'patient_id', 'encounter_id')
        systolic = _int_at(data, 'systolic')
        if systolic is None:
            pressure = _text_at(data, 'blood_pressure')
            if '/' in pressure:
                systolic = _int(pressure.split('/')[0])
        if systolic is not None:
            diastolic = _int_at(data, 'diastolic')
            if diastolic is None:
                pressure = _text_at(data, 'blood_pressure')
                diastolic = _int(pressure.split('/')[1]) if '/' in pressure else 0
            pulse = _int_at(data, 'pulse', 'heart_rate', default=60)
            temp = _int_at(data, 'temperature_x10')
            if temp is None:
                temperature = data.get('temperature')
                temp = int(float(temperature) * 10) if temperature not in (None, '') else 370
            spo2 = _int_at(data, 'spo2', 'oxygen_saturation', default=98)
            checks.append('Cl.vitals_ok(%d, %d, %d, %d, %d)' % (
                max(systolic, 0), max(diastolic, 0), max(pulse, 0),
                max(temp, 0), max(spo2, 0)))

    elif name == 'ward.save':
        _id_checks(checks, data, 'ward_id')
        checks.append('Cl.ward_ok(%d, %d)' % (
            max(_int_at(data, 'capacity', 'beds', default=1), 1),
            max(_int_at(data, 'occupied', default=0), 0)))
        if data.get('name'):
            checks.append(f'C.text_ok({json.dumps(str(data.get("name")))})')

    elif name == 'workflow.cancel':
        _id_checks(checks, data, 'instance_id')
        checks.append(f'Pl.workflow_cancel_ok({_int_at(data, "instance_id", default=1)})')

    elif name == 'workflow.start':
        _id_checks(checks, data, 'patient_id', 'definition_id')
        key_len = _len_at(data, 'key', 'workflow_key', 'definition_key') or 1
        checks.append('Pl.workflow_start_ok(%d, %d)' % (
            _int_at(data, 'patient_id', default=1), key_len))

    elif name == 'workflow.task.complete':
        _id_checks(checks, data, 'task_id', 'instance_id')
        checks.append('Pl.workflow_task_ok(%d)' %
                      _enum(data.get('status'), TASK_STATUS, 2))

    elif name == 'workflow.widget.save':
        _id_checks(checks, data, 'widget_id')
        checks.append('Pl.widget_ok(%d, %d)' % (
            _len_at(data, 'name', 'title') or 1,
            _enum(data.get('kind') or data.get('widget_type'), WIDGET_KIND)))

    elif name in ('accounting.account.create', 'accounting.account.update'):
        if name == 'accounting.account.update':
            _id_checks(checks, data, 'account_id')
        parent_ref = data.get('parent_id')
        if not _blank(parent_ref) and str(parent_ref).strip() not in ('0', '0.0'):
            _id_checks(checks, data, 'parent_id')
        if name == 'accounting.account.update' and not all(
                key in data for key in ('code', 'name', 'account_type')):
            # Partial updates are completed from the stored row inside the
            # service steps, which then re-run the full Bend account law.
            checks.append('Ac.account_ok(1, 1, 0, 0)')
        else:
            normal_balance = data.get('normal_balance')
            if _blank(normal_balance):
                account_type = str(data.get('account_type') or '').strip().lower()
                normal_balance = ('credit' if account_type in (
                    'liability', 'equity', 'income') else 'debit')
            checks.append('Ac.account_ok(%d, %d, %d, %d)' % (
                _len_at(data, 'code'),
                _len_at(data, 'name'),
                _enum(data.get('account_type'), ACCOUNT_TYPE, 99),
                _enum(normal_balance, ACCOUNT_NORMAL, 99)))
    elif name == 'accounting.period.create':
        def _real_ymd(value):
            text = str(value or '')[:10]
            try:
                parsed = date.fromisoformat(text)
                return parsed.year, parsed.month, parsed.day
            except ValueError:
                return 0, 0, 0
        sy, sm, sd = _real_ymd(_text_at(data, 'start_date', 'start'))
        ey, em, ed = _real_ymd(_text_at(data, 'end_date', 'end'))
        checks.append('Ac.period_ok(%d, %d, %d, %d, %d, %d, %d)' % (
            sy, sm, sd, ey, em, ed,
            _enum(data.get('status') or 'open', PERIOD_STATUS, 99)))
    elif name in ('accounting.period.close', 'accounting.period.lock'):
        if name == 'accounting.period.close':
            default_from, default_to = 0, 1
        else:
            default_from, default_to = 1, 2
        from_value = data.get('from_status')
        to_value = data.get('to_status')
        from_code = (_enum(from_value, PERIOD_STATUS, default_from)
                     if not _blank(from_value) else default_from)
        to_code = (_enum(to_value, PERIOD_STATUS, default_to)
                   if not _blank(to_value) else default_to)
        checks.append('Ac.period_transition_ok(%d, %d)' % (
            from_code, to_code))
    elif name == 'accounting.currency.create':
        checks.append('Ac.master_data_ok(%d, %d)' % (
            _len_at(data, 'code'), _len_at(data, 'name')))
    elif name == 'accounting.exchange_rate.set':
        checks.append('Ac.currency_ok(%d)' % _rate_bps(data))
    elif name == 'accounting.tax_code.create':
        checks.append('Ac.tax_ok(%d, %d, %d)' % (
            _rate_bps(data),
            _enum(data.get('kind') or 'exclusive', TAX_KIND, 99),
            _enum(data.get('rounding') or 'half_up', TAX_ROUNDING, 99)))
    elif name in ('accounting.tax_rule.create', 'accounting.cost_centre.create',
                  'accounting.dimension.create'):
        checks.append('Ac.master_data_ok(%d, %d)' % (
            _len_at(data, 'code', 'key') or 1, _len_at(data, 'name') or 1))
    elif name in ('accounting.journal.create', 'accounting.journal.post'):
        lines = _accounting_lines(data)
        if lines:
            total_debit = total_credit = 0
            for item in lines:
                item = item if isinstance(item, dict) else {}
                debit = _money_cents(item.get('debit'))
                credit = _money_cents(item.get('credit'))
                total_debit += debit
                total_credit += credit
                checks.append('Ac.journal_line_ok(%d, %d)' % (debit, credit))
            checks.append('Ac.journal_balanced(%d, %d, %d)' % (
                total_debit, total_credit, len(lines)))
        elif name == 'accounting.journal.post' and data.get('entry_id'):
            checks.append('Ac.journal_balanced(1, 1, 2)')
        else:
            checks.append('Ac.journal_balanced(0, 0, 0)')
    elif name in ('accounting.journal.reverse', 'accounting.journal.void'):
        if name == 'accounting.journal.reverse':
            default_from, default_to = 1, 2
        else:
            default_from, default_to = 1, 3
        checks.append('Ac.journal_transition_ok(%d, %d)' % (
            _enum(data.get('from_status'), JOURNAL_STATUS, default_from),
            _enum(data.get('to_status'), JOURNAL_STATUS, default_to)))
    elif name in ('accounting.ar.invoice.create', 'accounting.ap.bill.create'):
        subtotal_v = _first_value(data, 'subtotal', 'amount', 'net_amount')
        tax_v = _first_value(data, 'tax_amount', 'tax')
        total_v = _first_value(data, 'total_amount', 'total')
        paid_v = _first_value(data, 'paid_amount', 'paid')
        if subtotal_v is None:
            lines = _invoice_lines(data)
            subtotal_cents = 0
            for line in lines:
                amount = line.get('amount')
                if _blank(amount):
                    try:
                        amount = (float(line.get('quantity') or 1)
                                  * float(line.get('unit_price') or 0))
                    except (TypeError, ValueError):
                        amount = 0
                subtotal_cents += _money_cents(amount)
        else:
            subtotal_cents = _money_cents(subtotal_v)
        tax_cents = 0 if tax_v is None else _money_cents(tax_v)
        total_cents = None if total_v is None else _money_cents(total_v)
        if total_cents is None:
            total_cents = subtotal_cents + tax_cents
        if tax_v is None and total_v is not None:
            tax_cents = total_cents - subtotal_cents
        paid_cents = 0 if paid_v is None else _money_cents(paid_v)
        checks.append('Ac.invoice_amount_ok(%d, %d, %d, %d)' % (
            subtotal_cents, tax_cents, total_cents, paid_cents))
    elif name == 'accounting.payment.create':
        checks.append('Ac.payment_amount_ok(%d)' % _money_cents(
            data.get('amount') if data.get('amount') is not None else data.get('payment_amount')))
    elif name == 'accounting.payment.allocate':
        # An omitted amount means "allocate the smaller of the outstanding
        # balance and the unallocated payment".  The state-aware law inside the
        # service runs on the resolved values; the upfront check only refuses
        # an explicitly supplied invalid amount.
        if data.get('amount') in (None, ''):
            checks.append('Ac.payment_alloc_ok(1, 1, 1)')
        else:
            amount = _money_cents(data.get('amount'))
            outstanding = data.get('outstanding')
            unallocated = data.get('unallocated')
            if outstanding is None:
                outstanding = data.get('outstanding_amount', data.get('amount'))
            if unallocated is None:
                unallocated = data.get('unallocated_amount', data.get('amount'))
            checks.append('Ac.payment_alloc_ok(%d, %d, %d)' % (
                amount, _money_cents(outstanding), _money_cents(unallocated)))
    elif name == 'accounting.seed_demo':
        checks.append('Ac.master_data_ok(1, 1)')
    elif name == 'warehouse.accounting.seed_demo':
        checks.append('Ac.master_data_ok(1, 1)')
    elif name in ('warehouse.accounting.post_sale',
                  'warehouse.accounting.post_purchase'):
        total = data.get('total_amount', data.get('amount'))
        if total in (None, ''):
            checks.append('Ac.journal_balanced(1, 1, 2)')
        else:
            cents = _money_cents(total)
            checks.append('Ac.journal_balanced(%d, %d, 2)' % (cents, cents))

    if not checks:
        checks.append(_fallback_for(name))
    return checks


def _fallback_for(name: str) -> str:
    """A domain identity check when a payload carries no domain operands."""
    law = COMMAND_LAWS[name]
    if law in ('booking', 'appointment_status'):
        return 'Cl.appointment_status_ok(0)'
    if law in ('bed',):
        return 'Cl.bed_status_ok(0)'
    if law in ('encounter', 'encounter_status'):
        return 'Cl.encounter_status_ok(0)'
    if law in ('vitals',):
        return 'Cl.vitals_ok(120, 80, 76, 372, 98)'
    if law in ('payment', 'refund', 'deposit', 'invoice', 'invoice_line',
               'claim', 'claim_line', 'claim_response', 'claim_transition',
               'prior_auth', 'charge'):
        return 'Fi.claim_ok(0, 0, 0)'
    if law in ('dispense', 'stock_batch', 'stock_movement', 'dispense_status',
               'prescription'):
        return 'In.stock_ok(0)'
    if law in ('workflow_task', 'workflow_start', 'workflow_cancel', 'form',
               'form_field', 'form_submission', 'meta_table', 'meta_field',
               'meta_record', 'role', 'user', 'setting', 'catalog', 'menu',
               'module', 'widget'):
        return 'Pl.form_ok(1, 0, 0)'
    if law in ('patient', 'patient_update', 'patient_context', 'patient_clear',
               'patient_view', 'merge', 'profile'):
        return 'Cl.patient_clear_ok(True{})'
    return 'C.nonnegative(0)'


# ---------------------------------------------------------------------------
# Bend execution
# ---------------------------------------------------------------------------

def _render(candidate: dict, existing: list[dict]) -> str:
    lines = [
        'import Base',
        'import ./laws/clinical.bend as Cl',
        '',
    ]
    params = ', '.join(f'b{i}: Cl.Booking' for i in range(len(existing)))
    header = 'def check(+c: Cl.Booking'
    if params:
        header += ', ' + params
    header += ') -> Bool:'
    lines.append(header)
    if not existing:
        lines.append('  False{}')
    elif len(existing) == 1:
        lines.append('  Cl.overlaps(c, b0)')
    else:
        current = []
        index = 0
        while index + 1 < len(existing):
            left = f'x{index}'
            right = f'x{index + 1}'
            lines.append(f'  {left} {right} = Cl.overlaps(c, b{index}) '
                         f'Cl.overlaps(c, b{index + 1})')
            current.append((left, right))
            index += 2
        if index < len(existing):
            lines.append(f'  x{index} = Cl.overlaps(c, b{index})')
            current.append((f'x{index}', None))
        level = 0
        while len(current) > 1:
            next_level = []
            i = 0
            while i + 1 < len(current):
                left = f'y{level}_{i}'
                right = f'y{level}_{i + 1}'
                l1, l2 = current[i]
                r1, r2 = current[i + 1]
                left_expr = f'Bool.or({l1}, {l2})' if l2 else l1
                right_expr = f'Bool.or({r1}, {r2})' if r2 else r1
                lines.append(f'  {left} {right} = {left_expr} {right_expr}')
                next_level.append((left, right))
                i += 2
            if i < len(current):
                next_level.append(current[i])
            current = next_level
            level += 1
        left, right = current[0]
        lines.append(f'  Bool.or({left}, {right})' if right else f'  {left}')
    lines.extend([
        '',
        'def report(clash: Bool) -> IO(Unit):',
        '  match clash:',
        '    case True{}:',
        '      do IO<Unit>:',
        '        IO.print("CONFLICT")',
        '    case False{}:',
        '      do IO<Unit>:',
        '        IO.print("FREE")',
        '',
        'def main() -> IO(Unit):',
        '  do IO<Unit>:',
    ])
    args = [f'Cl.Booking{{{candidate["doctor"]}, {candidate["start"]}, '
            f'{candidate["duration"]}}}']
    for item in existing:
        args.append(f'Cl.Booking{{{item["doctor"]}, {item["start"]}, '
                    f'{item["duration"]}}}')
    lines.append('    clash : Bool = check(' + ', '.join(args) + ')')
    lines.append('    report(clash)')
    return '\n'.join(lines) + '\n'


def check_booking(candidate: dict, existing: list[dict]) -> bool:
    """Return True when the candidate is free, False when it conflicts."""
    binary = bend_bin()
    if binary is None:
        if required():
            raise BendError('Bend is not installed; booking writes are blocked.')
        return True
    source = _render(candidate, existing)
    path = BEND_DIR / f'.guard-{uuid.uuid4().hex}.bend'
    path.write_text(source, encoding='utf-8')
    try:
        result = subprocess.run(
            [binary, str(path)], cwd=BEND_DIR, capture_output=True, text=True,
            timeout=30, env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
        output = (result.stdout or '') + '\n' + (result.stderr or '')
        if result.returncode != 0 or 'PROOFS FAIL' in output:
            raise BendError(f'Bend booking check failed: {output.strip()[:500]}')
        lines = [line.strip() for line in (result.stdout or '').splitlines()
                 if line.strip()]
        if not lines or lines[-1] not in ('FREE', 'CONFLICT'):
            raise BendError(f'Bend returned no verdict: {output.strip()[:500]}')
        return lines[-1] == 'FREE'
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def assert_free(candidate: dict, existing: list[dict]) -> dict:
    if not check_booking(candidate, existing):
        raise BendError('That clinician already has an appointment in this slot.')
    return {'ok': True, 'checked': len(existing), 'bend': True}


def _program(checks: list[str]) -> str:
    expression = 'True{}'
    for check in checks:
        expression = 'Bool.and(%s, %s)' % (check, expression)
    lines = list(BEND_PRELUDE)
    lines.extend([
        'def report(ok: Bool) -> IO(Unit):',
        '  match ok:',
        '    case True{}:',
        '      do IO<Unit>:',
        '        IO.print("VALID")',
        '    case False{}:',
        '      do IO<Unit>:',
        '        IO.print("INVALID")',
        '',
        'def main() -> IO(Unit):',
        '  do IO<Unit>:',
        '    ok : Bool = %s' % expression,
        '    report(ok)',
    ])
    return '\n'.join(lines) + '\n'


@lru_cache(maxsize=8192)
def _run_source(source: str) -> bool:
    binary = bend_bin()
    if binary is None:
        if required():
            raise BendError('Bend is not installed; writes are blocked.')
        return True
    path = BEND_DIR / ('.law-%s.bend' % uuid.uuid4().hex)
    path.write_text(source, encoding='utf-8')
    try:
        result = subprocess.run(
            [binary, str(path)], cwd=BEND_DIR, capture_output=True, text=True,
            timeout=30, env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
        output = (result.stdout or '') + '\n' + (result.stderr or '')
        if result.returncode != 0 or 'PROOFS FAIL' in output:
            raise BendError('Bend law failed: ' + output.strip()[:500])
        lines = [line.strip() for line in (result.stdout or '').splitlines()
                 if line.strip()]
        if not lines or lines[-1] not in ('VALID', 'INVALID'):
            raise BendError('Bend returned no verdict: ' + output.strip()[:500])
        return lines[-1] == 'VALID'
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def check_law(law: str, args: list[tuple[str, object]]) -> bool:
    alias = LAW_MODULE.get(law)
    if alias is None:
        raise BendError(f'no Bend law named {law!r}')
    rendered = []
    for kind, value in args:
        if kind == 'bool':
            rendered.append('True{}' if value else 'False{}')
        elif kind == 'str':
            rendered.append(json.dumps(str(value)))
        else:
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise BendError(
                    f'Bend law {law!r} needs an integer argument') from exc
            if number < 0:
                raise BendError(
                    f'Bend law {law!r} refused a negative value ({number})')
            rendered.append(str(number))
    checks = ['%s.%s(%s)' % (alias, law, ', '.join(rendered))]
    return _run_source(_program(checks))


def validate_command(name: str, data: dict) -> dict:
    law = law_for(name)
    checks = _checks_for(name, data or {})
    for check in checks:
        if re.search(r'(?<![\w.])-\d', check):
            raise BendError(
                f'Bend validation refused {name}: negative values are not allowed.')
    if not _run_source(_program(checks)):
        raise BendError('Bend validation refused ' + name + '.')
    return {'ok': True, 'law': law, 'checks': len(checks)}


def status() -> dict:
    return {
        'available': available(),
        'required': required(),
        'binary': bend_bin(),
        'laws': str(LAWS),
        'modules': {key: str(path) for key, path in LAW_FILES.items()},
        'commands': len(COMMAND_LAWS),
        'law_families': sorted(set(COMMAND_LAWS.values())),
    }
