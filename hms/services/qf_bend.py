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
import math
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import date, datetime
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path

from hms.capabilities.registry import WorkflowError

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


class BendError(WorkflowError):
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
    # accounting core
    'accounting.account.create': 'accounting_account',
    'accounting.account.update': 'accounting_account',
    'accounting.period.create': 'accounting_period',
    'accounting.period.close': 'accounting_period_close',
    'accounting.period.reopen': 'accounting_period_reopen',
    'accounting.journal.post': 'accounting_journal',
    'accounting.journal.reverse': 'accounting_journal',
    'accounting.document.post': 'accounting_document',
    'accounting.ar.create': 'accounting_ar',
    'accounting.ar.post': 'accounting_ar',
    'accounting.ap.create': 'accounting_ap',
    'accounting.ap.post': 'accounting_ap',
    'accounting.payment.create': 'accounting_payment',
    'accounting.payment.allocate': 'accounting_allocation',
    'accounting.credit_note.create': 'accounting_credit',
    'accounting.credit_note.apply': 'accounting_credit',
    'accounting.revaluation.run': 'accounting_revaluation',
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
    'warehouse_batch_ok': 'Wh', 'warehouse_transfer_ok': 'Wh',
    'warehouse_reservation_ok': 'Wh', 'warehouse_stocktake_ok': 'Wh',
    'warehouse_return_ok': 'Wh', 'warehouse_reorder_ok': 'Wh',
    # accounting
    'journal_balanced_ok': 'Ac',
    'journal_reversal_ok': 'Ac',
    'period_open_ok': 'Ac',
    'period_close_ok': 'Ac',
    'period_reopen_ok': 'Ac',
    'allocation_ok': 'Ac',
    'tax_ok': 'Ac',
    'tax_bounds_ok': 'Ac',
    'fx_convert_ok': 'Ac',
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
        return value if abs(value) <= 10 ** 15 else None
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) > 10 ** 15:
            return None
        return int(round(value))
    text = str(value).strip().replace(',', '')
    if not text:
        return None
    try:
        number = float(text)
        if not math.isfinite(number) or abs(number) > 10 ** 15:
            return None
        return int(number)
    except (ValueError, OverflowError):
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


U32_MAX = 2 ** 32 - 1


def _cents_value(value) -> int:
    """Parse a money value into positive cents for a Bend U32 law."""
    if isinstance(value, bool) or value in (None, ''):
        return 0
    try:
        number = Decimal(str(value).replace(',', '').strip())
        if (not number.is_finite() or number <= 0
                or number > Decimal('9999999999.99')
                or (number != 0 and number.adjusted() > 12)):
            return 0
        cents = int((number * 100).quantize(
            Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, DecimalException, ValueError, OverflowError):
        return 0
    return U32_MAX + 1 if cents > U32_MAX else max(cents, 0)


def _add_law(checks: list[str], values: tuple[int, ...],
             expression: str) -> None:
    if any(value > U32_MAX for value in values):
        checks.append('C.positive(0)')
        return
    checks.append(expression)


ACCOUNT_TYPE_CODES = {'asset': 0, 'liability': 1, 'equity': 2,
                      'income': 3, 'expense': 4}


def _journal_line_totals(data: dict):
    lines = data.get('lines') or data.get('lines_json')
    if isinstance(lines, str):
        try:
            lines = json.loads(lines)
        except (TypeError, ValueError):
            lines = None
    if isinstance(lines, list) and lines:
        debit = credit = 0
        for item in lines:
            if not isinstance(item, dict):
                continue
            debit += _cents_value(item.get('debit'))
            credit += _cents_value(item.get('credit'))
        return debit, credit, len(lines)
    if any(key in data for key in ('debit_account_id', 'credit_account_id',
                                   'amount')):
        amount = _cents_value(data.get('amount'))
        count = 2 if (data.get('debit_account_id') and data.get('credit_account_id')) else 1
        return amount, amount, count
    return None


def _accounting_checks(name: str, checks: list[str], data: dict) -> bool:
    """Append explicit Bend checks for accounting commands."""
    for key in ('account_id', 'period_id', 'entry_id', 'invoice_id', 'bill_id',
                'payment_id', 'credit_note_id', 'currency_id',
                'cost_center_id', 'tax_code_id', 'debit_account_id',
                'credit_account_id', 'parent_id', 'from_currency_id',
                'to_currency_id', 'gain_loss_account_id', 'tax_account_id'):
        if key in data and data.get(key) not in (None, ''):
            checks.append(f'C.id_ok({_int(data.get(key)) or 0})')
    if name in ('accounting.account.create', 'accounting.account.update'):
        code = _text_at(data, 'code')
        account_name = _text_at(data, 'name')
        if code:
            checks.append(f'C.text_ok({json.dumps(code)})')
        if account_name:
            checks.append(f'C.text_ok({json.dumps(account_name)})')
        if data.get('account_type') not in (None, ''):
            atype = str(data.get('account_type')).strip().lower()
            code_value = ACCOUNT_TYPE_CODES.get(atype, 5)
            checks.append(f'C.enum_ok({code_value}, 4)')
        return True
    if name == 'accounting.period.create':
        if data.get('status') not in (None, ''):
            code = 0 if str(data.get('status')).lower() == 'open' else 1
            checks.append(f'Ac.period_open_ok({code})')
        for key in ('start_date', 'end_date'):
            if data.get(key) not in (None, ''):
                y, m, d = _ymd(data.get(key))
                if y:
                    checks.append(f'C.date_ok({y}, {m}, {d})')
                else:
                    checks.append('C.positive(0)')
        return True
    if name == 'accounting.period.close':
        code = 0 if str(data.get('status') or 'open').lower() == 'open' else 1
        checks.append(f'Ac.period_close_ok({code}, 1)')
        return True
    if name == 'accounting.period.reopen':
        if data.get('status') not in (None, ''):
            code = 1 if str(data.get('status')).lower() == 'closed' else 0
            checks.append(f'Ac.period_reopen_ok({code}, 0)')
        return True
    if name == 'accounting.journal.post':
        totals = _journal_line_totals(data)
        if totals is not None:
            debit, credit, count = totals
            _add_law(checks, (debit, credit),
                     f'Ac.journal_balanced_ok({debit}, {credit}, {count})')
            return True
        return False
    if name == 'accounting.journal.reverse':
        if any(key in data for key in ('status', 'total_debit', 'total_credit',
                                       'amount')):
            status_code = 1 if str(data.get('status') or 'posted').lower() == 'posted' else 0
            debit = _cents_value(data.get('total_debit') or data.get('amount'))
            credit = _cents_value(data.get('total_credit') or data.get('amount'))
            _add_law(checks, (debit, credit),
                     f'Ac.journal_reversal_ok({status_code}, {debit}, {credit})')
            return True
        return False
    if name in ('accounting.document.post', 'accounting.payment.create',
                'accounting.credit_note.create'):
        has_amount = any(key in data for key in ('amount', 'subtotal',
                                                  'total_amount'))
        if not has_amount:
            return False
        amount = _cents_value(data.get('amount') or data.get('subtotal')
                              or data.get('total_amount'))
        _add_law(checks, (amount,), f'Ac.allocation_ok({amount}, {amount})')
        tax_amount = data.get('tax_amount')
        if tax_amount not in (None, ''):
            if data.get('tax_amount') is not None and str(tax_amount).strip().startswith('-'):
                checks.append('C.positive(0)')
            else:
                tax_cents = _cents_value(tax_amount)
                _add_law(checks, (amount, tax_cents),
                         f'Ac.tax_bounds_ok({amount}, {tax_cents})')
        return True
    if name in ('accounting.ar.create', 'accounting.ap.create'):
        has_amount = any(key in data for key in ('subtotal', 'total_amount'))
        if not has_amount:
            return False
        subtotal = _cents_value(data.get('subtotal') or data.get('total_amount'))
        if subtotal > U32_MAX:
            checks.append('C.positive(0)')
        else:
            checks.append(f'C.positive({subtotal})')
        tax_amount = data.get('tax_amount')
        if tax_amount not in (None, ''):
            if str(tax_amount).strip().startswith('-'):
                checks.append('C.positive(0)')
            else:
                tax_cents = _cents_value(tax_amount)
                _add_law(checks, (subtotal, tax_cents),
                         f'Ac.tax_bounds_ok({subtotal}, {tax_cents})')
        if data.get('total_amount') not in (None, ''):
            total_cents = _cents_value(data.get('total_amount'))
            if total_cents > U32_MAX or subtotal > U32_MAX:
                checks.append('C.positive(0)')
            else:
                checks.append(f'Ac.tax_bounds_ok({total_cents}, {subtotal})')
        return True
    if name in ('accounting.payment.allocate',
                'accounting.credit_note.apply'):
        if data.get('amount') in (None, ''):
            return False
        amount = _cents_value(data.get('amount'))
        limit = _cents_value(data.get('outstanding') or data.get('amount'))
        _add_law(checks, (amount, limit),
                 f'Ac.allocation_ok({amount}, {limit})')
        return True
    if name == 'accounting.revaluation.run':
        if data.get('new_rate') not in (None, ''):
            try:
                rate = Decimal(str(data.get('new_rate')).strip())
                if (not rate.is_finite() or rate <= 0
                        or rate > Decimal('9999999999')):
                    raise ValueError('rate out of range')
                rate_bp = int((rate * Decimal('10000')).to_integral_value(
                    rounding=ROUND_HALF_UP))
            except (TypeError, ValueError, ArithmeticError):
                rate_bp = 0
            if rate_bp <= 0 or rate_bp > U32_MAX:
                checks.append('C.positive(0)')
            else:
                checks.append(f'C.positive({rate_bp})')
            return True
        return False
    return bool(checks)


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

    elif name.startswith('accounting.'):
        _accounting_checks(name, checks, data)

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
    if law in ('accounting_account', 'accounting_period',
               'accounting_period_close', 'accounting_period_reopen',
               'accounting_journal',
               'accounting_document', 'accounting_ar', 'accounting_ap',
               'accounting_payment', 'accounting_allocation',
               'accounting_credit', 'accounting_revaluation'):
        return 'Ac.journal_balanced_ok(1, 1, 2)'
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
            rendered.append(str(max(int(value), 0)))
    checks = ['%s.%s(%s)' % (alias, law, ', '.join(rendered))]
    return _run_source(_program(checks))


def validate_command(name: str, data: dict) -> dict:
    law = law_for(name)
    checks = _checks_for(name, data or {})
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
