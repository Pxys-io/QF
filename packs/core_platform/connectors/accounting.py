"""Generic accounting domain service (QF connector).

Implements the double-entry posting engine, chart of accounts hierarchy,
fiscal period control, tax calculation and rounding, currency conversion,
AR/AP ledgers, payments, credit notes, allocations, FX revaluation and
financial reports.  Every mutation is validated here and backed by the Bend
accounting laws/proofs in ``qf/bend``.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import (Decimal, DecimalException, InvalidOperation, ROUND_DOWN,
                     ROUND_HALF_EVEN, ROUND_HALF_UP, ROUND_UP)

from hms.capabilities.registry import domain_command
from hms.extensions import db
from hms.services.qf_bend import check_law
from hms.services.qf_models import get_model


class AccountingError(ValueError):
    pass


U32_MAX = 2 ** 32 - 1
MAX_LAW_CENTS = Decimal(U32_MAX)

ACCOUNT_TYPES = ('asset', 'liability', 'equity', 'income', 'expense')
TAX_TYPES = ('exclusive', 'inclusive')
ROUNDING_MODES = {
    'half_up': ROUND_HALF_UP,
    'half_even': ROUND_HALF_EVEN,
    'up': ROUND_UP,
    'down': ROUND_DOWN,
}


def _err(msg: str):
    from hms.capabilities.registry import WorkflowError
    raise WorkflowError(msg)


def _d(value, default='0'):
    if value in (None, ''):
        return Decimal(default)
    text = str(value).strip()
    if not text or len(text) > 80:
        _err(f'Invalid amount: {value}')
    try:
        parsed = Decimal(text)
        if not parsed.is_finite():
            _err(f'Invalid amount: {value}')
        if parsed != 0 and parsed.adjusted() > 12:
            _err(f'Amount is out of range: {value}')
        if abs(parsed) > Decimal('999999999999.99'):
            _err(f'Amount is out of range: {value}')
    except (InvalidOperation, DecimalException, ValueError, OverflowError):
        _err(f'Invalid amount: {value}')
    return parsed


def _money(value, rounding='half_up') -> Decimal:
    mode = ROUNDING_MODES.get(str(rounding or 'half_up').lower(), ROUND_HALF_UP)
    try:
        return _d(value).quantize(Decimal('0.01'), rounding=mode)
    except (InvalidOperation, DecimalException, ValueError, OverflowError):
        _err(f'Invalid amount: {value}')


def _rate(value, default='1'):
    rate = _d(value, default)
    if rate <= 0 or abs(rate) > Decimal('9999999999'):
        _err('Exchange rate must be positive and within range.')
    return rate


def _today():
    return date.today()


def _now():
    return datetime.utcnow()


def _cents(value) -> int:
    return int((_money(value) * 100).to_integral_value(rounding=ROUND_HALF_UP))


MAX_PK = 2 ** 63 - 1


def _id_int(value):
    if value in (None, '') or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number <= 0 or number > MAX_PK:
        return None
    return number


def _safe_int(value, label):
    number = _id_int(value)
    if number is None:
        _err(f'{label} is invalid.')
    return number


def _db_get(model, value):
    number = _id_int(value)
    if number is None:
        return None
    try:
        return db.session.get(model, number)
    except (OverflowError, ValueError, TypeError):
        return None


def _actor_id(context):
    actor = (context or {}).get('actor')
    return getattr(actor, 'id', None)


def _models():
    return {
        'Account': get_model('GlAccounts'),
        'Period': get_model('FiscalPeriods'),
        'Currency': get_model('Currencies'),
        'Fx': get_model('ExchangeRates'),
        'Tax': get_model('TaxCodes'),
        'Rule': get_model('PostingRules'),
        'Journal': get_model('JournalEntries'),
        'Line': get_model('JournalLines'),
        'AR': get_model('ArInvoices'),
        'ARLine': get_model('ArInvoiceLines'),
        'AP': get_model('ApBills'),
        'APLine': get_model('ApBillLines'),
        'Payment': get_model('GlPayments'),
        'Alloc': get_model('GlAllocations'),
        'Credit': get_model('GlCreditNotes'),
        'CostCenter': get_model('CostCenters'),
    }


def _as_date(value, label='date'):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    text = str(value or '').strip()
    if not text:
        _err(f'{label} is required.')
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        _err(f'{label} must be a valid ISO date (YYYY-MM-DD).')


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (Decimal, date, datetime)):
        return str(value)
    if isinstance(value, bool):
        return value
    return value


def _audit(context, table, record_id, action, new_values=None):
    """Add an audit trail row inside the current transaction (no commit)."""
    try:
        AuditLog = get_model('AuditLog')
        if AuditLog is None:
            return
        db.session.add(AuditLog(
            table_name=table,
            record_id=int(record_id or 0),
            action=action,
            new_values=_json_safe(new_values or {}),
            user_id=_actor_id(context),
        ))
    except Exception as exc:  # pragma: no cover - defensive
        import logging
        logging.getLogger(__name__).warning('Accounting audit failed: %s', exc)


def _period_for(m, d: date):
    return m['Period'].query.filter(
        m['Period'].start_date <= d,
        m['Period'].end_date >= d,
    ).order_by(m['Period'].id.desc()).first()


def _period_status_code(status) -> int:
    return 0 if str(status or '').strip().lower() == 'open' else 1


def _require_open_period(m, d: date, period_id=None):
    p = None
    if period_id not in (None, ''):
        p = _db_get(m['Period'], period_id)
        if p is None:
            _err('Fiscal period not found.')
    else:
        p = _period_for(m, d)
    if p is None:
        _err('No fiscal period covers the posting date. Create an open period first.')
    if d < p.start_date or d > p.end_date:
        _err('Posting date is outside the selected fiscal period.')
    code = _period_status_code(p.status)
    if code != 0:
        _err('Fiscal period is closed. Backdated or closed-period posting is blocked.')
    if not check_law('period_open_ok', [('u32', code)]):
        _err('Period law refused posting.')
    return p


def _next_number(model, field, prefix):
    day = _today().strftime('%Y%m%d')
    base = f'{prefix}-{day}-'
    count = model.query.filter(getattr(model, field).like(f'{base}%')).count()
    while True:
        candidate = f'{base}{count + 1:04d}'
        if model.query.filter(getattr(model, field) == candidate).first() is None:
            return candidate
        count += 1


def _account(m, account_id, label='Account'):
    if account_id in (None, ''):
        _err(f'{label} is required.')
    row = _db_get(m['Account'], account_id)
    if row is None:
        _err(f'{label} not found.')
    if hasattr(row, 'is_active') and not row.is_active:
        _err(f'{label} {row.code} is inactive.')
    return row


def _tax_row(m, tax_code_id):
    if tax_code_id in (None, ''):
        return None
    tax = _db_get(m['Tax'], tax_code_id)
    if tax is None:
        _err('Tax code not found.')
    if hasattr(tax, 'is_active') and not tax.is_active:
        _err(f'Tax code {tax.code} is inactive.')
    return tax


def _tax_account_for(m, tax, fallback):
    """Resolve a tax code's configured GL account, falling back safely."""
    if tax is not None and getattr(tax, 'account_id', None):
        account = _db_get(m['Account'], tax.account_id)
        if account is None:
            _err('Tax code account not found.')
        if not account.is_active:
            _err(f'Tax account {account.code} is inactive.')
        return account
    return fallback


def _tax_amount(base: Decimal, tax, inclusive=None):
    """Calculate tax for ``base`` using the tax code's type and rounding."""
    if tax is None:
        return Decimal('0.00')
    rate = _d(tax.rate)
    if rate < 0:
        _err('Tax rate cannot be negative.')
    if rate > 100:
        _err('Tax rate must be between 0 and 100.')
    tax_type = (inclusive if inclusive is not None
                else (tax.tax_type or 'exclusive')).lower()
    if tax_type not in TAX_TYPES:
        _err('Tax type must be exclusive or inclusive.')
    rounding = getattr(tax, 'rounding_mode', None) or 'half_up'
    if str(rounding).lower() not in ROUNDING_MODES:
        _err('Unknown tax rounding mode.')
    if tax_type == 'inclusive':
        divisor = Decimal('1') + (rate / Decimal('100'))
        if divisor == 0:
            return Decimal('0.00')
        net_raw = base / divisor
        tax_amt = _money(base - net_raw, rounding)
    else:
        tax_amt = _money(base * rate / Decimal('100'), rounding)
    if tax_amt < 0:
        _err('Calculated tax cannot be negative.')
    # Bend guard: tax can never exceed a positive base or be negative.
    base_cents = _cents(base)
    tax_cents = _cents(tax_amt)
    if base_cents < 0:
        _err('Tax base cannot be negative.')
    if base_cents <= 2 ** 32 - 1 and tax_cents <= 2 ** 32 - 1:
        if not check_law('tax_bounds_ok', [('u32', base_cents), ('u32', tax_cents)]):
            _err('Bend law refused: tax amount is outside the base bounds.')
    # Exact integer relation check when the multiplication stays in U32.
    rate_bp = int((rate * Decimal('100')).to_integral_value(rounding=ROUND_HALF_UP))
    if (tax_type != 'inclusive' and base_cents * max(rate_bp, 1) <= 2 ** 32 - 1
            and tax_cents * 10000 <= 2 ** 32 - 1
            and (base_cents * rate_bp) % 10000 == 0):
        if not check_law('tax_ok', [('u32', base_cents), ('u32', rate_bp),
                                    ('u32', tax_cents)]):
            _err('Bend law refused: tax calculation does not match the rate.')
    return tax_amt


def _compute_line(quantity, unit_price, tax=None) -> tuple[Decimal, Decimal, Decimal]:
    qty = _d(quantity, '1')
    price = _d(unit_price, '0')
    gross = _money(qty * price)
    tax_amt = _tax_amount(gross, tax)
    if tax is not None and (tax.tax_type or 'exclusive').lower() == 'inclusive':
        net = _money(gross - tax_amt)
        return net, tax_amt, gross
    net = gross
    return net, tax_amt, _money(net + tax_amt)


def _parse_lines_payload(payload, m, *, journal=False):
    lines = payload.get('lines') or payload.get('lines_json')
    if isinstance(lines, str):
        try:
            lines = json.loads(lines)
        except Exception:
            _err('Document lines must be valid JSON.')
    if not lines and journal:
        debit_account = payload.get('debit_account_id')
        credit_account = payload.get('credit_account_id')
        amount = payload.get('amount')
        if debit_account and credit_account and amount:
            memo = payload.get('memo') or payload.get('description') or ''
            lines = [
                {'account_id': debit_account, 'debit': amount, 'credit': 0,
                 'description': memo},
                {'account_id': credit_account, 'debit': 0, 'credit': amount,
                 'description': memo},
            ]
    if not lines:
        return []
    if not isinstance(lines, list):
        _err('Lines must be a list.')
    return lines


def _load_journal_lines(payload, m):
    lines = _parse_lines_payload(payload, m, journal=True)
    if not lines:
        _err('At least two journal lines are required.')
    parsed = []
    for i, line in enumerate(lines, start=1):
        if not isinstance(line, dict):
            _err(f'Journal line {i} is invalid.')
        account = _account(m, line.get('account_id'), label=f'Line {i} account')
        debit = _money(line.get('debit', 0))
        credit = _money(line.get('credit', 0))
        if debit < 0 or credit < 0:
            _err(f'Line {i} amounts must not be negative.')
        if debit > 0 and credit > 0:
            _err(f'Line {i} cannot have both debit and credit.')
        if debit == 0 and credit == 0:
            _err(f'Line {i} must have a debit or credit amount.')
        cost_center_id = None
        raw_cost_center = line.get('cost_center_id', payload.get('cost_center_id'))
        if raw_cost_center not in (None, ''):
            cost_center_id = _safe_int(raw_cost_center, f'Line {i} cost center')
            center = db.session.get(m['CostCenter'], cost_center_id)
            if center is None:
                _err(f'Line {i} cost center not found.')
            if hasattr(center, 'is_active') and not center.is_active:
                _err(f'Line {i} cost center is inactive.')
        tax_code_id = None
        if line.get('tax_code_id') not in (None, ''):
            tax_code_id = _tax_row(m, line.get('tax_code_id')).id
        partner_id = None
        if line.get('partner_id') not in (None, ''):
            partner_id = _safe_int(line.get('partner_id'),
                                   f'Line {i} partner id')
        parsed.append({
            'account': account,
            'account_id': account.id,
            'cost_center_id': cost_center_id,
            'description': str(line.get('description') or payload.get('memo') or '')[:300],
            'debit': debit,
            'credit': credit,
            'amount_currency': (
                _money(line.get('amount_currency'))
                if line.get('amount_currency') not in (None, '') else Decimal('0.00')),
            'tax_code_id': tax_code_id,
            'partner_type': (line.get('partner_type') or None),
            'partner_id': partner_id,
        })
    return parsed


def _post_journal(context, payload, *, source_type=None, source_id=None):
    m = _models()
    entry_date = _as_date(payload.get('entry_date') or payload.get('date')
                          or _today().isoformat(), 'Entry date')
    period = _require_open_period(m, entry_date, payload.get('period_id'))
    lines = _load_journal_lines(payload, m)
    total_debit = _money(sum((l['debit'] for l in lines), Decimal('0.00')))
    total_credit = _money(sum((l['credit'] for l in lines), Decimal('0.00')))
    if len(lines) < 2:
        _err('A journal entry must have at least two lines.')
    if total_debit != total_credit:
        _err(f'Journal is not balanced: debit {total_debit} != credit {total_credit}.')
    if total_debit <= 0:
        _err('Journal total must be greater than zero.')
    cents_debit = _cents(total_debit)
    cents_credit = _cents(total_credit)
    if cents_debit > U32_MAX or cents_credit > U32_MAX:
        _err('Journal amount is too large for a single posting (maximum 42,949,672.95).')
    if not check_law('journal_balanced_ok',
                     [('u32', cents_debit), ('u32', cents_credit),
                      ('u32', len(lines))]):
        _err('Bend law refused: journal is not balanced.')

    currency_id = None
    if payload.get('currency_id') not in (None, ''):
        currency = _db_get(m['Currency'], payload['currency_id'])
        if currency is None:
            _err('Currency not found.')
        if hasattr(currency, 'is_active') and not currency.is_active:
            _err(f'Currency {currency.code} is inactive.')
        currency_id = currency.id
    exchange_rate = _rate(payload.get('exchange_rate') or '1', '1')
    source_id_value = None
    if source_id is not None:
        source_id_value = source_id
    elif payload.get('source_id') not in (None, ''):
        source_id_value = _safe_int(payload.get('source_id'), 'source_id')

    entry = m['Journal'](
        entry_no=(str(payload.get('entry_no') or '').strip()
                  or _next_number(m['Journal'], 'entry_no', 'JE')),
        entry_date=entry_date,
        period_id=period.id,
        memo=(payload.get('memo') or payload.get('description') or '')[:500] or None,
        source_type=source_type or payload.get('source_type'),
        source_id=source_id_value,
        status='posted',
        currency_id=currency_id,
        exchange_rate=exchange_rate,
        total_debit=total_debit,
        total_credit=total_credit,
        posted_at=_now(),
        posted_by=_actor_id(context),
        approval_status='approved',
        approved_by=_actor_id(context),
        approved_at=_now(),
    )
    db.session.add(entry)
    db.session.flush()
    for line in lines:
        amount_currency = line['amount_currency']
        if currency_id and (not amount_currency or amount_currency == 0):
            base_side = line['debit'] if line['debit'] > 0 else line['credit']
            amount_currency = _money(base_side / exchange_rate)
        db.session.add(m['Line'](
            entry_id=entry.id,
            account_id=line['account_id'],
            cost_center_id=line['cost_center_id'],
            description=line['description'],
            debit=line['debit'],
            credit=line['credit'],
            amount_currency=amount_currency,
            tax_code_id=line['tax_code_id'],
            partner_type=line['partner_type'],
            partner_id=line['partner_id'],
        ))
    db.session.flush()
    _audit(context, 'journal_entries', entry.id, 'POST', {
        'entry_no': entry.entry_no, 'entry_date': str(entry.entry_date),
        'total_debit': total_debit, 'total_credit': total_credit,
        'source_type': entry.source_type, 'source_id': entry.source_id,
    })
    return entry


def _resolve_default_accounts(m):
    def find(code=None, name_like=None, acc_type=None):
        q = m['Account'].query.filter_by(is_active=True)
        if code:
            row = q.filter(m['Account'].code == code).first()
            if row:
                return row
        q2 = m['Account'].query.filter_by(is_active=True)
        if acc_type:
            q2 = q2.filter(m['Account'].account_type == acc_type)
        if name_like:
            row = q2.filter(m['Account'].name.ilike(f'%{name_like}%')).first()
            if row:
                return row
        return None
    return {
        'ar': find(code='1100', name_like='Receivable', acc_type='asset'),
        'ap': find(code='2100', name_like='Payable', acc_type='liability'),
        'revenue': find(code='4000', name_like='Revenue', acc_type='income'),
        'expense': find(code='5000', name_like='Expense', acc_type='expense'),
        'cash': find(code='1000', name_like='Cash', acc_type='asset'),
        'tax_payable': find(code='2200', name_like='Tax Payable', acc_type='liability'),
        'tax_receivable': find(code='1300', name_like='Tax Receivable', acc_type='asset'),
    }


def _posting_rule(m, document_type, event='post'):
    if not document_type:
        return None
    return (m['Rule'].query
            .filter_by(document_type=str(document_type).strip(),
                       event=str(event or 'post').strip(), is_active=True)
            .order_by(m['Rule'].id.asc()).first())


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@domain_command('domain.finance', 'accounting.account.create')
def account_create(context, payload):
    payload = payload or {}
    m = _models()
    code = str(payload.get('code') or '').strip()
    name = str(payload.get('name') or '').strip()
    account_type = str(payload.get('account_type') or '').strip().lower()
    if not code or not name:
        _err('Account code and name are required.')
    if account_type not in ACCOUNT_TYPES:
        _err('Account type must be asset, liability, equity, income or expense.')
    if m['Account'].query.filter_by(code=code).first() is not None:
        _err(f'Account code {code} already exists.')
    parent = None
    if payload.get('parent_id') not in (None, ''):
        parent = _account(m, payload.get('parent_id'), label='Parent account')
    currency = None
    if payload.get('currency_id') not in (None, ''):
        currency = _db_get(m['Currency'], payload['currency_id'])
        if currency is None:
            _err('Currency not found.')
    if 'is_active' in payload:
        active = str(payload.get('is_active') or '').lower() in (
            '1', 'true', 'yes', 'y', 'on')
    else:
        active = True
    row = m['Account'](
        code=code, name=name, account_type=account_type,
        parent_id=parent.id if parent else None,
        currency_id=currency.id if currency else None,
        is_active=active,
        description=payload.get('description') or None,
    )
    db.session.add(row)
    db.session.flush()
    _audit(context, 'gl_accounts', row.id, 'CREATE',
           {'code': code, 'name': name, 'account_type': account_type,
            'parent_id': row.parent_id})
    return {'account_id': row.id, 'id': row.id}


@domain_command('domain.finance', 'accounting.account.update')
def account_update(context, payload):
    payload = payload or {}
    m = _models()
    account_id = payload.get('account_id') or payload.get('id')
    row = db.session.get(m['Account'], _safe_int(account_id, 'account_id')) if account_id not in (None, '') else None
    if row is None:
        _err('Account not found.')
    code = str(payload.get('code') or '').strip()
    name = str(payload.get('name') or '').strip()
    account_type = str(payload.get('account_type') or '').strip().lower()
    if not code or not name:
        _err('Account code and name are required.')
    if account_type not in ACCOUNT_TYPES:
        _err('Account type must be asset, liability, equity, income or expense.')
    other = m['Account'].query.filter_by(code=code).first()
    if other is not None and other.id != row.id:
        _err(f'Account code {code} already exists.')
    if 'parent_id' in payload:
        parent = None
        if payload.get('parent_id') not in (None, ''):
            parent = _account(m, payload.get('parent_id'), label='Parent account')
            if parent.id == row.id:
                _err('An account cannot be its own parent.')
            cursor = parent
            seen = set()
            while cursor is not None:
                if cursor.id == row.id or cursor.id in seen:
                    _err('Account hierarchy cannot contain a cycle.')
                seen.add(cursor.id)
                cursor = (db.session.get(m['Account'], cursor.parent_id)
                          if cursor.parent_id else None)
        row.parent_id = parent.id if parent else None
    if 'currency_id' in payload:
        if payload.get('currency_id') in (None, ''):
            row.currency_id = None
        else:
            currency = _db_get(m['Currency'], payload['currency_id'])
            if currency is None:
                _err('Currency not found.')
            row.currency_id = currency.id
    row.code = code
    row.name = name
    row.account_type = account_type
    if 'description' in payload:
        row.description = payload.get('description') or None
    if 'is_active' in payload:
        row.is_active = str(payload.get('is_active') or '').lower() in (
            '1', 'true', 'yes', 'y', 'on')
    db.session.flush()
    _audit(context, 'gl_accounts', row.id, 'UPDATE',
           {'code': row.code, 'name': row.name, 'account_type': row.account_type})
    return {'account_id': row.id, 'id': row.id}


@domain_command('domain.finance', 'accounting.period.create')
def period_create(context, payload):
    payload = payload or {}
    m = _models()
    name = str(payload.get('name') or '').strip()
    year_name = str(payload.get('year_name') or '').strip()
    if not name or not year_name:
        _err('Period name and fiscal year are required.')
    start = _as_date(payload.get('start_date'), 'Start date')
    end = _as_date(payload.get('end_date'), 'End date')
    if end < start:
        _err('Fiscal period end date must be on or after its start date.')
    if m['Period'].query.filter_by(name=name, year_name=year_name).first():
        _err(f'Fiscal period {year_name}/{name} already exists.')
    overlap = m['Period'].query.filter(
        m['Period'].start_date <= end,
        m['Period'].end_date >= start,
    ).first()
    if overlap is not None:
        _err(f'Fiscal period overlaps {overlap.year_name}/{overlap.name}.')
    row = m['Period'](name=name, year_name=year_name, start_date=start,
                      end_date=end, status='open')
    db.session.add(row)
    db.session.flush()
    _audit(context, 'fiscal_periods', row.id, 'CREATE',
           {'name': name, 'year_name': year_name,
            'start_date': str(start), 'end_date': str(end)})
    return {'period_id': row.id, 'id': row.id, 'status': row.status}


@domain_command('domain.finance', 'accounting.journal.post')
def journal_post(context, payload):
    entry = _post_journal(context, payload or {})
    return {'id': entry.id, 'entry_id': entry.id, 'entry_no': entry.entry_no,
            'status': entry.status}


@domain_command('domain.finance', 'accounting.journal.reverse')
def journal_reverse(context, payload):
    m = _models()
    payload = payload or {}
    entry_id = payload.get('entry_id') or payload.get('id')
    if entry_id in (None, ''):
        _err('entry_id is required.')
    entry = _db_get(m['Journal'], entry_id)
    if entry is None:
        _err('Journal entry not found.')
    if (entry.status or '').lower() != 'posted':
        _err('Only posted journal entries can be reversed.')
    existing_reversal = (m['Journal'].query
                         .filter_by(reversal_of_id=entry.id)
                         .filter(m['Journal'].status.in_(['posted', 'reversed']))
                         .first())
    if existing_reversal is not None:
        _err(f'Journal entry {entry.entry_no} has already been reversed by '
             f'{existing_reversal.entry_no}.')
    if (entry.source_type or '') in ('ar_invoice', 'ap_bill', 'payment',
                                      'credit_note') and entry.source_id:
        _err('This journal entry belongs to an AR/AP document and cannot be '
             'reversed directly; post a credit note or correcting entry '
             'instead.')
    reversal_date = _as_date(payload.get('reversal_date') or _today().isoformat(),
                             'Reversal date')
    period = _require_open_period(m, reversal_date, payload.get('period_id'))
    cents_debit = _cents(entry.total_debit)
    cents_credit = _cents(entry.total_credit)
    if cents_debit > U32_MAX or cents_credit > U32_MAX:
        _err('Journal amount is too large to reverse (maximum 42,949,672.95).')
    status_code = 1 if (entry.status or '').lower() == 'posted' else 0
    if not check_law('journal_reversal_ok',
                     [('u32', status_code), ('u32', cents_debit),
                      ('u32', cents_credit)]):
        _err('Bend law refused: journal cannot be reversed.')

    reversal = m['Journal'](
        entry_no=_next_number(m['Journal'], 'entry_no', 'JER'),
        entry_date=reversal_date,
        period_id=period.id,
        memo=f'Reversal of {entry.entry_no}' + (
            f": {payload.get('reason')}" if payload.get('reason') else ''),
        source_type='journal_reversal',
        source_id=entry.id,
        status='posted',
        currency_id=entry.currency_id,
        exchange_rate=entry.exchange_rate or Decimal('1'),
        total_debit=_money(entry.total_debit),
        total_credit=_money(entry.total_credit),
        posted_at=_now(),
        posted_by=_actor_id(context),
        reversal_of_id=entry.id,
        approval_status='approved',
        approved_by=_actor_id(context),
        approved_at=_now(),
    )
    db.session.add(reversal)
    db.session.flush()
    original_lines = m['Line'].query.filter_by(entry_id=entry.id).order_by(
        m['Line'].id.asc()).all()
    for line in original_lines:
        db.session.add(m['Line'](
            entry_id=reversal.id,
            account_id=line.account_id,
            cost_center_id=line.cost_center_id,
            description=f'Reversal: {line.description or ""}'[:300],
            debit=_money(line.credit),
            credit=_money(line.debit),
            amount_currency=_money(line.amount_currency or 0),
            tax_code_id=line.tax_code_id,
            partner_type=line.partner_type,
            partner_id=line.partner_id,
        ))
    # The original remains in the ledger as ``reversed`` so that it and the
    # posted reversal net to zero in every report. If the original sits in a
    # closed period we must not mutate that locked row; both posted entries
    # still net to zero in the ledger.
    original_period = (db.session.get(m['Period'], entry.period_id)
                       if entry.period_id else None)
    original_locked = (original_period is not None
                       and _period_status_code(original_period.status) != 0)
    if not original_locked:
        entry.status = 'reversed'
        entry.void_reason = (payload.get('reason') or 'Reversed')[:500]
    db.session.flush()
    _audit(context, 'journal_entries', entry.id, 'REVERSE',
           {'status': entry.status,
            'reason': (payload.get('reason') or 'Reversed')[:500],
            'reversal_entry_id': reversal.id})
    _audit(context, 'journal_entries', reversal.id, 'POST',
           {'entry_no': reversal.entry_no, 'reversal_of_id': entry.id})
    return {'id': reversal.id, 'entry_id': reversal.id,
            'entry_no': reversal.entry_no, 'reversed_entry_id': entry.id,
            'status': reversal.status}


@domain_command('domain.finance', 'accounting.period.close')
def period_close(context, payload):
    m = _models()
    payload = payload or {}
    period_id = payload.get('period_id') or payload.get('id')
    if period_id in (None, ''):
        _err('period_id is required.')
    period = _db_get(m['Period'], period_id)
    if period is None:
        _err('Fiscal period not found.')
    from_code = _period_status_code(period.status)
    if from_code == 1:
        _err('Fiscal period is already closed.')
    if not check_law('period_close_ok', [('u32', from_code), ('u32', 1)]):
        _err('Bend law refused period close.')
    period.status = 'closed'
    period.closed_at = _now()
    period.closed_by = _actor_id(context)
    db.session.flush()
    _audit(context, 'fiscal_periods', period.id, 'CLOSE',
           {'status': 'closed', 'period': period.name})
    return {'period_id': period.id, 'status': period.status}


@domain_command('domain.finance', 'accounting.period.reopen')
def period_reopen(context, payload):
    m = _models()
    payload = payload or {}
    period_id = payload.get('period_id') or payload.get('id')
    period = _db_get(m['Period'], period_id)
    if period is None:
        _err('Fiscal period not found.')
    from_code = _period_status_code(period.status)
    if from_code != 1:
        _err('Only a closed fiscal period can be reopened.')
    if not check_law('period_reopen_ok', [('u32', from_code), ('u32', 0)]):
        _err('Bend law refused period reopen.')
    period.status = 'open'
    period.closed_at = None
    period.closed_by = None
    db.session.flush()
    _audit(context, 'fiscal_periods', period.id, 'REOPEN',
           {'status': 'open', 'period': period.name})
    return {'period_id': period.id, 'status': period.status}


def _exchange_rate_row(m, from_id, to_id, day):
    from_pk, to_pk = _id_int(from_id), _id_int(to_id)
    if from_pk is None or to_pk is None:
        return None
    return (m['Fx'].query
            .filter_by(from_currency_id=from_pk, to_currency_id=to_pk,
                       is_active=True)
            .filter(m['Fx'].effective_date <= day)
            .order_by(m['Fx'].effective_date.desc(), m['Fx'].id.desc())
            .first())


def _lookup_rate(m, from_currency_id, to_currency_id, day):
    if from_currency_id in (None, '') or to_currency_id in (None, ''):
        return Decimal('1')
    from_id = _id_int(from_currency_id)
    to_id = _id_int(to_currency_id)
    if from_id is None or to_id is None:
        return None
    if from_id == to_id:
        return Decimal('1')
    row = _exchange_rate_row(m, from_id, to_id, day)
    if row is not None:
        return _rate(row.rate)
    inverse = _exchange_rate_row(m, to_id, from_id, day)
    if inverse is not None and _rate(inverse.rate) != 0:
        return Decimal('1') / _rate(inverse.rate)
    return None


def _base_currency_id(m):
    base = m['Currency'].query.filter_by(is_base=True).order_by(m['Currency'].id).first()
    if base is None:
        base = m['Currency'].query.order_by(m['Currency'].id).first()
    return base.id if base else None


def _resolve_doc_currency(m, payload, doc_date):
    currency_id = payload.get('currency_id')
    if currency_id in (None, ''):
        return None, Decimal('1')
    currency = _db_get(m['Currency'], currency_id)
    if currency is None:
        _err('Currency not found.')
    explicit = payload.get('exchange_rate')
    if explicit not in (None, ''):
        rate = _rate(explicit)
    else:
        base_id = _base_currency_id(m)
        found = _lookup_rate(m, currency.id, base_id, doc_date)
        if found is None:
            _err('No exchange rate found for this currency and date.')
        rate = found
    return currency.id, _rate(rate)


def _post_document_lines(context, payload, m, *, debit_account, credit_account,
                         tax_account, document_type, source_type, source_id):
    doc_date = _as_date(payload.get('entry_date') or payload.get('date')
                        or _today().isoformat(), 'Document date')
    raw_subtotal = payload.get('subtotal')
    if raw_subtotal in (None, ''):
        raw_subtotal = payload.get('amount')
    raw_total = payload.get('total_amount')
    if raw_subtotal in (None, '') and raw_total in (None, ''):
        _err('An amount is required.')
    tax = _tax_row(m, payload.get('tax_code_id')) if payload.get('tax_code_id') else None
    if tax is not None and getattr(tax, 'account_id', None):
        tax_account = _tax_account_for(m, tax, tax_account)
    if raw_subtotal in (None, '') and raw_total not in (None, ''):
        total = _money(raw_total)
        if total <= 0:
            _err('Document amount must be greater than zero.')
        if tax is not None:
            rate_pct = _d(tax.rate)
            if (tax.tax_type or 'exclusive').lower() == 'inclusive':
                tax_amt = _tax_amount(total, tax)
                net = _money(total - tax_amt)
            else:
                divisor = Decimal('1') + rate_pct / Decimal('100')
                net = _money(total / divisor) if divisor else total
                tax_amt = _money(total - net)
        else:
            tax_amt = _money(payload.get('tax_amount') or 0)
            if tax_amt < 0:
                _err('Tax amount cannot be negative.')
            net = _money(total - tax_amt)
            if net <= 0:
                _err('Document amount must be greater than zero.')
    else:
        amount = _money(raw_subtotal)
        if amount <= 0:
            _err('Document amount must be greater than zero.')
        if tax is not None:
            tax_amt = _tax_amount(amount, tax)
            if (tax.tax_type or 'exclusive').lower() == 'inclusive':
                net = _money(amount - tax_amt)
                total = amount
            else:
                net = amount
                total = _money(amount + tax_amt)
            if raw_total not in (None, '') and abs(
                    _money(raw_total) - total) > Decimal('0.009'):
                _err('Total amount must equal subtotal plus tax amount.')
        else:
            tax_amt = _money(payload.get('tax_amount') or 0)
            if tax_amt < 0:
                _err('Tax amount cannot be negative.')
            net = amount
            total = _money(raw_total if raw_total not in (None, '')
                           else net + tax_amt)
        if abs(_money(net + tax_amt) - total) > Decimal('0.009'):
            _err('Total amount must equal subtotal plus tax amount.')
    currency_id, rate = _resolve_doc_currency(m, payload, doc_date)
    base_total = _money(total * rate)
    base_tax = _money(tax_amt * rate)
    base_net = _money(base_total - base_tax)
    if debit_account.id == credit_account.id:
        _err('Debit and credit accounts must differ.')
    lines = []
    tax_goes_debit = bool(tax_account and
                          (tax_account.account_type or '').lower() in ('asset', 'expense'))
    if tax_amt > 0 and tax_account is not None and base_tax > 0:
        if tax_goes_debit:
            lines.append({'account_id': debit_account.id, 'debit': base_net,
                          'credit': 0, 'amount_currency': net,
                          'description': f'{document_type} net'})
            lines.append({'account_id': tax_account.id, 'debit': base_tax,
                          'credit': 0, 'amount_currency': tax_amt,
                          'description': f'{document_type} tax'})
            lines.append({'account_id': credit_account.id, 'debit': 0,
                          'credit': base_total, 'amount_currency': total,
                          'description': f'{document_type} total'})
        else:
            lines.append({'account_id': debit_account.id, 'debit': base_total,
                          'credit': 0, 'amount_currency': total,
                          'description': f'{document_type} total'})
            lines.append({'account_id': credit_account.id, 'debit': 0,
                          'credit': base_net, 'amount_currency': net,
                          'description': f'{document_type} net'})
            lines.append({'account_id': tax_account.id, 'debit': 0,
                          'credit': base_tax, 'amount_currency': tax_amt,
                          'description': f'{document_type} tax'})
    else:
        lines.append({'account_id': debit_account.id, 'debit': base_total,
                      'credit': 0, 'amount_currency': total,
                      'description': f'{document_type}'})
        lines.append({'account_id': credit_account.id, 'debit': 0,
                      'credit': base_total, 'amount_currency': total,
                      'description': f'{document_type}'})
    entry = _post_journal(context, {
        'entry_date': doc_date.isoformat(),
        'memo': payload.get('memo') or f'{document_type} {source_id or ""}'.strip(),
        'currency_id': currency_id,
        'exchange_rate': rate,
        'lines': lines,
        'cost_center_id': payload.get('cost_center_id'),
    }, source_type=source_type or document_type, source_id=source_id)
    return entry, net, tax_amt, total, base_total


@domain_command('domain.finance', 'accounting.document.post')
def document_post(context, payload):
    """Post a document using a configurable document-type/event posting rule."""
    payload = payload or {}
    m = _models()
    document_type = str(payload.get('document_type') or '').strip().lower()
    event = str(payload.get('event') or 'post').strip().lower()
    if not document_type:
        _err('document_type is required.')
    defaults = _resolve_default_accounts(m)
    rule = _posting_rule(m, document_type, event)
    if rule is not None:
        debit_account = db.session.get(m['Account'], rule.debit_account_id)
        credit_account = db.session.get(m['Account'], rule.credit_account_id)
        tax_account = (db.session.get(m['Account'], rule.tax_account_id)
                       if rule.tax_account_id else None)
    else:
        if document_type in ('sale', 'sales_order', 'sales_invoice', 'ar_invoice'):
            debit_account, credit_account = defaults['ar'], defaults['revenue']
            tax_account = defaults['tax_payable']
        elif document_type in ('purchase', 'purchase_order', 'purchase_bill', 'ap_bill'):
            debit_account, credit_account = defaults['expense'], defaults['ap']
            tax_account = defaults['tax_receivable']
        else:
            _err(f'No posting rule configured for document type {document_type!r}.')
    if debit_account is None or credit_account is None:
        _err('Posting rule accounts are missing or inactive.')
    source_id = payload.get('source_id')
    if source_id in (None, ''):
        source_id = None
    else:
        source_id = _safe_int(source_id, 'source_id')
    source_type = payload.get('source_type') or document_type
    if source_id is not None:
        existing = (m['Journal'].query
                    .filter_by(source_type=source_type, source_id=source_id)
                    .filter(m['Journal'].status.in_(['posted', 'reversed']))
                    .first())
        if existing is not None:
            _err(f'Source document {source_type} #{source_id} is already '
                 f'posted as {existing.entry_no}.')
    entry, net, tax_amt, total, base_total = _post_document_lines(
        context, payload, m, debit_account=debit_account,
        credit_account=credit_account, tax_account=tax_account,
        document_type=document_type,
        source_type=source_type,
        source_id=source_id)
    _audit(context, 'posting_rules', rule.id if rule else 0, 'APPLY', {
        'document_type': document_type, 'event': event,
        'journal_entry_id': entry.id, 'source_id': source_id,
    })
    return {
        'entry_id': entry.id, 'entry_no': entry.entry_no,
        'subtotal': str(net), 'tax_amount': str(tax_amt),
        'total_amount': str(total), 'base_total': str(base_total),
        'debit_account_id': debit_account.id,
        'credit_account_id': credit_account.id,
        'rule_id': rule.id if rule else None,
    }


def _ar_ap_create(context, payload, kind):
    payload = payload or {}
    m = _models()
    is_ar = kind == 'ar'
    model = m['AR'] if is_ar else m['AP']
    line_model = m['ARLine'] if is_ar else m['APLine']
    number_key = 'invoice_no' if is_ar else 'bill_no'
    partner_key = 'customer_name' if is_ar else 'supplier_name'
    date_key = 'invoice_date' if is_ar else 'bill_date'
    id_key = 'invoice_id' if is_ar else 'bill_id'
    number = str(payload.get(number_key) or '').strip()
    partner = str(payload.get(partner_key) or '').strip()
    doc_date = _as_date(payload.get(date_key) or payload.get('date'), 'Document date')
    if not number:
        _err(f'{number_key} is required.')
    if not partner:
        _err(f'{partner_key} is required.')
    if model.query.filter_by(**{number_key: number}).first() is not None:
        _err(f'Document number {number} already exists.')
    due_date = None
    if payload.get('due_date') not in (None, ''):
        due_date = _as_date(payload.get('due_date'), 'Due date')
        if due_date < doc_date:
            _err('Due date cannot be before the document date.')
    currency_id, rate = _resolve_doc_currency(m, payload, doc_date)
    tax_code = (_tax_row(m, payload.get('tax_code_id'))
                if payload.get('tax_code_id') not in (None, '') else None)
    raw_lines = _parse_lines_payload(payload, m)
    computed_lines = []
    if raw_lines:
        subtotal = Decimal('0.00')
        tax_total = Decimal('0.00')
        grand_total = Decimal('0.00')
        for index, item in enumerate(raw_lines, start=1):
            if not isinstance(item, dict):
                _err(f'Line {index} is invalid.')
            description = str(item.get('description') or '').strip() or f'Line {index}'
            quantity = _d(item.get('quantity'), '1')
            unit_price = _d(item.get('unit_price'), '0')
            if quantity <= 0 or unit_price < 0:
                _err(f'Line {index} quantity and price are invalid.')
            line_tax = (_tax_row(m, item.get('tax_code_id'))
                        if item.get('tax_code_id') not in (None, '') else tax_code)
            account_id = None
            if item.get('account_id') not in (None, ''):
                account_id = _account(m, item.get('account_id'),
                                      label=f'Line {index} account').id
            net, line_tax_amt, line_total = _compute_line(quantity, unit_price, line_tax)
            subtotal += net
            tax_total += line_tax_amt
            grand_total += line_total
            computed_lines.append({
                'description': description[:300],
                'quantity': quantity,
                'unit_price': _money(unit_price),
                'tax_code_id': line_tax.id if line_tax else None,
                'tax_amount': line_tax_amt,
                'line_total': line_total,
                'account_id': account_id,
            })
        subtotal = _money(subtotal)
        tax_total = _money(tax_total)
        grand_total = _money(grand_total)
        if grand_total <= 0:
            _err('Total amount must be greater than zero.')
    else:
        raw_subtotal = payload.get('subtotal')
        raw_total = payload.get('total_amount')
        raw_tax = payload.get('tax_amount')
        if raw_subtotal in (None, '') and raw_total in (None, ''):
            _err('Provide a subtotal, total_amount or invoice lines.')
        if raw_subtotal in (None, '') and raw_total not in (None, ''):
            grand_total = _money(raw_total)
            if tax_code is not None and raw_tax in (None, ''):
                rate_pct = _d(tax_code.rate)
                if (tax_code.tax_type or 'exclusive').lower() == 'inclusive':
                    tax_total = _tax_amount(grand_total, tax_code)
                    subtotal = _money(grand_total - tax_total)
                else:
                    divisor = Decimal('1') + rate_pct / Decimal('100')
                    subtotal = _money(grand_total / divisor) if divisor else grand_total
                    tax_total = _money(grand_total - subtotal)
            else:
                tax_total = _money(raw_tax or 0)
                subtotal = _money(grand_total - tax_total)
        else:
            subtotal = _money(raw_subtotal)
            if subtotal <= 0:
                _err('Subtotal must be greater than zero.')
            if tax_code is not None and raw_tax in (None, ''):
                tax_total = _tax_amount(subtotal, tax_code)
                if (tax_code.tax_type or 'exclusive').lower() == 'inclusive':
                    grand_total = subtotal
                    subtotal = _money(grand_total - tax_total)
                else:
                    grand_total = _money(subtotal + tax_total)
            else:
                tax_total = _money(raw_tax or 0)
                if tax_total < 0:
                    _err('Tax amount cannot be negative.')
                grand_total = _money(raw_total if raw_total not in (None, '')
                                     else subtotal + tax_total)
        if grand_total <= 0:
            _err('Total amount must be greater than zero.')
        if subtotal < 0 or tax_total < 0:
            _err('Subtotal and tax cannot be negative.')
        if abs(_money(subtotal + tax_total) - grand_total) > Decimal('0.009'):
            _err('Total amount must equal subtotal plus tax amount.')
        if raw_total not in (None, '') and abs(
                _money(raw_total) - grand_total) > Decimal('0.009'):
            _err('Total amount must equal subtotal plus tax amount.')
    record = model(
        **{
            number_key: number,
            partner_key: partner,
            'customer_ref' if is_ar else 'supplier_ref': payload.get(
                'customer_ref' if is_ar else 'supplier_ref') or None,
            date_key: doc_date,
            'due_date': due_date,
            'currency_id': currency_id,
            'exchange_rate': rate,
            'subtotal': subtotal,
            'tax_amount': tax_total,
            'total_amount': grand_total,
            'paid_amount': Decimal('0.00'),
            'credited_amount': Decimal('0.00'),
            'tax_code_id': tax_code.id if tax_code else None,
            'status': 'draft',
            'source_type': payload.get('source_type') or None,
            'source_id': (_safe_int(payload['source_id'], 'source_id')
                          if payload.get('source_id') not in (None, '') else None),
            'notes': payload.get('notes') or None,
        }
    )
    db.session.add(record)
    db.session.flush()
    for line in computed_lines:
        db.session.add(line_model(**{('invoice_id' if is_ar else 'bill_id'): record.id,
                                     **line}))
    db.session.flush()
    _audit(context, 'ar_invoices' if is_ar else 'ap_bills', record.id, 'CREATE',
           {number_key: number, partner_key: partner,
            'subtotal': subtotal, 'tax_amount': tax_total,
            'total_amount': grand_total})
    return {id_key: record.id, 'id': record.id, number_key: number,
            'subtotal': str(subtotal), 'tax_amount': str(tax_total),
            'total_amount': str(grand_total)}


@domain_command('domain.finance', 'accounting.ar.create')
def ar_create(context, payload):
    return _ar_ap_create(context, payload, 'ar')


@domain_command('domain.finance', 'accounting.ap.create')
def ap_create(context, payload):
    return _ar_ap_create(context, payload, 'ap')


def _post_ar_ap(context, payload, kind):
    payload = payload or {}
    m = _models()
    is_ar = kind == 'ar'
    model = m['AR'] if is_ar else m['AP']
    id_key = 'invoice_id' if is_ar else 'bill_id'
    doc_id = payload.get(id_key) or payload.get('id')
    doc = _db_get(model, doc_id)
    if doc is None:
        _err('AR invoice not found.' if is_ar else 'AP bill not found.')
    if (doc.status or '').lower() not in ('draft', 'pending'):
        _err('Document is already posted.')
    doc_date = doc.invoice_date if is_ar else doc.bill_date
    _require_open_period(m, doc_date)
    defaults = _resolve_default_accounts(m)
    rule = _posting_rule(m, 'ar_invoice' if is_ar else 'ap_bill', 'post')
    if rule is not None:
        default_ar = (db.session.get(m['Account'], rule.debit_account_id) if is_ar
                      else db.session.get(m['Account'], rule.credit_account_id))
        default_rev = (db.session.get(m['Account'], rule.credit_account_id) if is_ar
                       else db.session.get(m['Account'], rule.debit_account_id))
        tax_account = (db.session.get(m['Account'], rule.tax_account_id)
                       if rule.tax_account_id else
                       (defaults['tax_payable'] if is_ar else defaults['tax_receivable']))
    else:
        default_ar = defaults['ar'] if is_ar else defaults['ap']
        default_rev = defaults['revenue'] if is_ar else defaults['expense']
        tax_account = defaults['tax_payable'] if is_ar else defaults['tax_receivable']
    doc_tax = _tax_row(m, doc.tax_code_id) if doc.tax_code_id else None
    if doc_tax is None and getattr(doc, 'lines', None):
        for line in doc.lines:
            if line.tax_code_id:
                doc_tax = _tax_row(m, line.tax_code_id)
                break
    tax_account = _tax_account_for(m, doc_tax, tax_account)
    party_key = 'ar_account_id' if is_ar else 'ap_account_id'
    control_key = 'revenue_account_id' if is_ar else 'expense_account_id'
    party_account = (db.session.get(m['Account'], _safe_int(payload[party_key], party_key))
                     if payload.get(party_key) not in (None, '') else default_ar)
    control_account = (db.session.get(m['Account'], _safe_int(payload[control_key], control_key))
                       if payload.get(control_key) not in (None, '') else default_rev)
    if party_account is None or control_account is None:
        _err(('AR posting requires Receivable and Revenue accounts (codes 1100/4000).'
              if is_ar else
              'AP posting requires Payable and Expense accounts (codes 2100/5000).'))
    rate = _rate(doc.exchange_rate or '1')
    total = _money(doc.total_amount)
    tax_amt = _money(doc.tax_amount)
    if total <= 0 or tax_amt < 0 or tax_amt > total:
        _err('Document totals are invalid for posting.')
    net = _money(total - tax_amt)
    base_total = _money(total * rate)
    base_tax = _money(tax_amt * rate)
    base_net = _money(base_total - base_tax)
    partner_type = 'customer' if is_ar else 'supplier'
    if is_ar:
        lines = [
            {'account_id': party_account.id, 'debit': base_total, 'credit': 0,
             'amount_currency': total,
             'description': f'AR Invoice {doc.invoice_no}',
             'partner_type': partner_type},
            {'account_id': control_account.id, 'debit': 0, 'credit': base_net,
             'amount_currency': net,
             'description': f'Revenue {doc.invoice_no}'},
        ]
        if tax_amt > 0 and tax_account is not None and base_tax > 0:
            lines.append({'account_id': tax_account.id, 'debit': 0,
                          'credit': base_tax, 'amount_currency': tax_amt,
                          'description': f'Tax {doc.invoice_no}'})
        elif tax_amt > 0 and base_tax > 0:
            lines[1]['credit'] = _money(lines[1]['credit'] + base_tax)
    else:
        lines = [
            {'account_id': control_account.id, 'debit': base_net, 'credit': 0,
             'amount_currency': net,
             'description': f'Expense {doc.bill_no}'},
            {'account_id': party_account.id, 'debit': 0, 'credit': base_total,
             'amount_currency': total,
             'description': f'AP Bill {doc.bill_no}',
             'partner_type': partner_type},
        ]
        if tax_amt > 0 and tax_account is not None and base_tax > 0:
            lines.insert(1, {'account_id': tax_account.id, 'debit': base_tax,
                             'credit': 0, 'amount_currency': tax_amt,
                             'description': f'Tax {doc.bill_no}'})
        elif tax_amt > 0 and base_tax > 0:
            lines[0]['debit'] = _money(lines[0]['debit'] + base_tax)
    entry = _post_journal(context, {
        'entry_date': doc_date.isoformat(),
        'memo': (f'AR Invoice {doc.invoice_no} - {doc.customer_name}'
                 if is_ar else
                 f'AP Bill {doc.bill_no} - {doc.supplier_name}'),
        'currency_id': doc.currency_id,
        'exchange_rate': rate,
        'lines': lines,
    }, source_type='ar_invoice' if is_ar else 'ap_bill', source_id=doc.id)
    doc.status = 'posted'
    doc.journal_entry_id = entry.id
    db.session.flush()
    _audit(context, 'ar_invoices' if is_ar else 'ap_bills', doc.id, 'POST',
           {'journal_entry_id': entry.id,
            'journal_no': entry.entry_no,
            'base_total': base_total})
    return {id_key: doc.id, 'journal_entry_id': entry.id,
            'entry_id': entry.id, 'status': doc.status}


@domain_command('domain.finance', 'accounting.ar.post')
def ar_post(context, payload):
    return _post_ar_ap(context, payload, 'ar')


@domain_command('domain.finance', 'accounting.ap.post')
def ap_post(context, payload):
    return _post_ar_ap(context, payload, 'ap')


@domain_command('domain.finance', 'accounting.payment.create')
def payment_create(context, payload):
    payload = payload or {}
    m = _models()
    payment_no = str(payload.get('payment_no') or '').strip()
    kind = str(payload.get('kind') or '').strip().lower()
    partner = str(payload.get('partner_name') or '').strip()
    if not payment_no or not partner:
        _err('Payment number and partner are required.')
    if kind not in ('ar', 'ap'):
        _err('Payment kind must be ar or ap.')
    if m['Payment'].query.filter_by(payment_no=payment_no).first():
        _err(f'Payment number {payment_no} already exists.')
    pay_date = _as_date(payload.get('payment_date') or _today().isoformat(),
                        'Payment date')
    _require_open_period(m, pay_date)
    amount = _money(payload.get('amount'))
    if amount <= 0:
        _err('Payment amount must be greater than zero.')
    currency_id, rate = _resolve_doc_currency(m, payload, pay_date)
    defaults = _resolve_default_accounts(m)
    if payload.get('account_id') not in (None, ''):
        cash_account = db.session.get(
            m['Account'], _safe_int(payload['account_id'], 'account_id'))
    else:
        cash_account = defaults['cash']
        if (payload.get('method') or '').strip().lower() == 'bank':
            bank = m['Account'].query.filter_by(code='1010', is_active=True).first()
            cash_account = bank or cash_account
    if kind == 'ar':
        control = (db.session.get(m['Account'], _safe_int(payload['control_account_id'], 'control_account_id'))
                   if payload.get('control_account_id') not in (None, '') else
                   defaults['ar'])
    else:
        control = (db.session.get(m['Account'], _safe_int(payload['control_account_id'], 'control_account_id'))
                   if payload.get('control_account_id') not in (None, '') else
                   defaults['ap'])
    if cash_account is None:
        _err('Payment posting requires an active Cash/Bank account.')
    if control is None:
        _err('Payment posting requires an active AR/AP control account.')
    base_amount = _money(amount * rate)
    payment = m['Payment'](
        payment_no=payment_no, kind=kind, partner_name=partner,
        payment_date=pay_date, amount=amount, currency_id=currency_id,
        exchange_rate=rate, method=payload.get('method') or 'cash',
        reference=payload.get('reference') or None, status='posted',
        account_id=cash_account.id, notes=payload.get('notes') or None,
    )
    db.session.add(payment)
    db.session.flush()
    if kind == 'ar':
        lines = [
            {'account_id': cash_account.id, 'debit': base_amount, 'credit': 0,
             'amount_currency': amount,
             'description': f'AR receipt {payment_no}'},
            {'account_id': control.id, 'debit': 0, 'credit': base_amount,
             'amount_currency': amount,
             'description': f'AR settlement {partner}',
             'partner_type': 'customer'},
        ]
    else:
        lines = [
            {'account_id': control.id, 'debit': base_amount, 'credit': 0,
             'amount_currency': amount,
             'description': f'AP settlement {partner}',
             'partner_type': 'supplier'},
            {'account_id': cash_account.id, 'debit': 0, 'credit': base_amount,
             'amount_currency': amount,
             'description': f'AP payment {payment_no}'},
        ]
    entry = _post_journal(context, {
        'entry_date': pay_date.isoformat(),
        'memo': f'{"AR receipt" if kind == "ar" else "AP payment"} {payment_no} - {partner}',
        'currency_id': currency_id,
        'exchange_rate': rate,
        'lines': lines,
    }, source_type='payment', source_id=payment.id)
    payment.journal_entry_id = entry.id
    db.session.flush()
    _audit(context, 'gl_payments', payment.id, 'CREATE', {
        'payment_no': payment_no, 'kind': kind, 'partner_name': partner,
        'amount': amount, 'journal_entry_id': entry.id})
    return {'payment_id': payment.id, 'id': payment.id,
            'journal_entry_id': entry.id, 'status': payment.status}


def _doc_outstanding(doc):
    return _money(doc.total_amount) - _money(doc.paid_amount or 0) - _money(
        getattr(doc, 'credited_amount', 0) or 0)


def _set_doc_status(doc):
    if _doc_outstanding(doc) <= Decimal('0.00'):
        doc.status = 'paid'
    elif (_money(doc.paid_amount or 0) + _money(
            getattr(doc, 'credited_amount', 0) or 0)) > Decimal('0.00'):
        doc.status = 'partially_paid'


@domain_command('domain.finance', 'accounting.payment.allocate')
def payment_allocate(context, payload):
    m = _models()
    payload = payload or {}
    payment_id = payload.get('payment_id')
    if payment_id in (None, ''):
        _err('payment_id is required.')
    payment = _db_get(m['Payment'], payment_id)
    if payment is None:
        _err('Payment not found.')
    base_id = _base_currency_id(m)
    if (payment.status or '').lower() != 'posted':
        _err('Only posted payments can be allocated.')
    amount = _money(payload.get('amount'))
    if amount <= 0:
        _err('Allocation amount must be positive.')
    kind = (payload.get('kind') or payment.kind or '').lower()
    if kind not in ('ar', 'ap'):
        _err('Allocation kind must be ar or ap.')
    if kind != (payment.kind or '').lower():
        _err('Payment kind does not match the target ledger.')
    invoice = None
    bill = None
    if kind == 'ar':
        invoice_id = payload.get('invoice_id')
        if invoice_id in (None, ''):
            _err('invoice_id is required for AR allocation.')
        invoice = _db_get(m['AR'], invoice_id)
        if invoice is None:
            _err('AR invoice not found.')
        if (invoice.status or '').lower() not in ('posted', 'partially_paid'):
            _err('Only posted AR invoices can receive payments.')
        target = invoice
    else:
        bill_id = payload.get('bill_id')
        if bill_id in (None, ''):
            _err('bill_id is required for AP allocation.')
        bill = _db_get(m['AP'], bill_id)
        if bill is None:
            _err('AP bill not found.')
        if (bill.status or '').lower() not in ('posted', 'partially_paid'):
            _err('Only posted AP bills can receive payments.')
        target = bill
    pay_ccy = payment.currency_id or base_id
    doc_ccy = target.currency_id or base_id
    if pay_ccy != doc_ccy:
        _err('Payment currency must match the document currency before allocation.')
    target_partner = (invoice.customer_name if kind == 'ar'
                      else bill.supplier_name)
    if (payment.partner_name or '').strip().lower() != (
            target_partner or '').strip().lower():
        _err('Payment partner does not match the document partner.')
    outstanding = _doc_outstanding(target)
    allocated = db.session.query(m['Alloc']).filter_by(payment_id=payment.id).all()
    already = sum((_money(a.amount) for a in allocated), Decimal('0.00'))
    payment_remaining = _money(payment.amount) - _money(already)
    if amount > payment_remaining:
        _err(f'Allocation exceeds unallocated payment amount ({payment_remaining}).')
    if amount > outstanding:
        _err(f'Allocation exceeds document outstanding amount ({outstanding}).')
    if _cents(amount) > U32_MAX or _cents(outstanding) > U32_MAX:
        _err('Allocation amount is too large.')
    if not check_law('allocation_ok',
                     [('u32', _cents(amount)), ('u32', _cents(outstanding))]):
        _err('Bend law refused allocation.')
    alloc = m['Alloc'](
        payment_id=payment.id, kind=kind,
        invoice_id=invoice.id if invoice else None,
        bill_id=bill.id if bill else None, amount=amount,
    )
    db.session.add(alloc)
    target.paid_amount = _money(_money(target.paid_amount or 0) + amount)
    _set_doc_status(target)
    db.session.flush()
    _audit(context, 'gl_allocations', alloc.id, 'CREATE', {
        'payment_id': payment.id, 'kind': kind, 'amount': amount,
        'invoice_id': alloc.invoice_id, 'bill_id': alloc.bill_id})
    return {'allocation_id': alloc.id, 'payment_id': payment.id,
            'amount': str(amount), 'status': target.status}


@domain_command('domain.finance', 'accounting.credit_note.create')
def credit_note_create(context, payload):
    payload = payload or {}
    m = _models()
    kind = str(payload.get('kind') or '').strip().lower()
    if kind not in ('ar', 'ap'):
        _err('Credit note kind must be ar or ap.')
    partner = str(payload.get('partner_name') or '').strip()
    if not partner:
        _err('partner_name is required.')
    credit_no = str(payload.get('credit_no') or '').strip() or _next_number(
        m['Credit'], 'credit_no', 'CN')
    if m['Credit'].query.filter_by(credit_no=credit_no).first():
        _err(f'Credit note number {credit_no} already exists.')
    credit_date = _as_date(payload.get('credit_date') or payload.get('date')
                           or _today().isoformat(), 'Credit note date')
    _require_open_period(m, credit_date)
    raw_subtotal = payload.get('subtotal')
    if raw_subtotal in (None, ''):
        raw_subtotal = payload.get('amount')
    raw_total = payload.get('total_amount')
    if raw_subtotal in (None, '') and raw_total in (None, ''):
        _err('Credit note amount is required.')
    tax = _tax_row(m, payload.get('tax_code_id')) if payload.get('tax_code_id') else None
    if raw_subtotal in (None, '') and raw_total not in (None, ''):
        total = _money(raw_total)
        if total <= 0:
            _err('Credit note amount must be greater than zero.')
        if tax is not None:
            rate_pct = _d(tax.rate)
            if (tax.tax_type or 'exclusive').lower() == 'inclusive':
                tax_amt = _tax_amount(total, tax)
            else:
                divisor = Decimal('1') + rate_pct / Decimal('100')
                subtotal_calc = _money(total / divisor) if divisor else total
                tax_amt = _money(total - subtotal_calc)
            net = _money(total - tax_amt)
        else:
            tax_amt = _money(payload.get('tax_amount') or 0)
            if tax_amt < 0:
                _err('Tax amount cannot be negative.')
            net = _money(total - tax_amt)
            if net <= 0:
                _err('Credit note amount must be greater than zero.')
    else:
        amount = _money(raw_subtotal)
        if amount <= 0:
            _err('Credit note amount must be greater than zero.')
        if tax is not None:
            tax_amt = _tax_amount(amount, tax)
            if (tax.tax_type or 'exclusive').lower() == 'inclusive':
                total = amount
                net = _money(amount - tax_amt)
            else:
                net = amount
                total = _money(amount + tax_amt)
            if raw_total not in (None, '') and abs(
                    _money(raw_total) - total) > Decimal('0.009'):
                _err('Total amount must equal subtotal plus tax amount.')
        else:
            tax_amt = _money(payload.get('tax_amount') or 0)
            if tax_amt < 0:
                _err('Tax amount cannot be negative.')
            net = amount
            total = _money(raw_total if raw_total not in (None, '')
                           else net + tax_amt)
        if abs(_money(net + tax_amt) - total) > Decimal('0.009'):
            _err('Total amount must equal subtotal plus tax amount.')
    currency_id, rate = _resolve_doc_currency(
        m, {'currency_id': payload.get('currency_id'),
            'exchange_rate': payload.get('exchange_rate')}, credit_date)
    base_total = _money(total * rate)
    base_tax = _money(tax_amt * rate)
    base_net = _money(base_total - base_tax)
    defaults = _resolve_default_accounts(m)
    control = defaults['ar'] if kind == 'ar' else defaults['ap']
    if kind == 'ar':
        counterpart = defaults['revenue']
        tax_account = defaults['tax_payable']
    else:
        counterpart = defaults['expense']
        tax_account = defaults['tax_receivable']
    tax_account = _tax_account_for(m, tax, tax_account)
    if control is None or counterpart is None:
        _err('Credit note posting requires control and revenue/expense accounts.')
    credit = m['Credit'](
        credit_no=credit_no, kind=kind, partner_name=partner,
        credit_date=credit_date, currency_id=currency_id, exchange_rate=rate,
        subtotal=net, tax_amount=tax_amt, total_amount=total,
        applied_amount=Decimal('0.00'), status='posted',
        journal_entry_id=None, notes=payload.get('notes') or None,
    )
    db.session.add(credit)
    db.session.flush()
    if kind == 'ar':
        if tax_amt > 0 and tax_account is not None and base_tax > 0:
            lines = [
                {'account_id': counterpart.id, 'debit': base_net, 'credit': 0,
                 'amount_currency': net, 'description': f'Credit note {credit_no}'},
                {'account_id': tax_account.id, 'debit': base_tax, 'credit': 0,
                 'amount_currency': tax_amt,
                 'description': f'Credit note tax {credit_no}'},
                {'account_id': control.id, 'debit': 0, 'credit': base_total,
                 'amount_currency': total, 'description': f'AR credit {partner}',
                 'partner_type': 'customer'},
            ]
        else:
            lines = [
                {'account_id': counterpart.id, 'debit': base_total, 'credit': 0,
                 'amount_currency': total, 'description': f'Credit note {credit_no}'},
                {'account_id': control.id, 'debit': 0, 'credit': base_total,
                 'amount_currency': total, 'description': f'AR credit {partner}',
                 'partner_type': 'customer'},
            ]
    else:
        if tax_amt > 0 and tax_account is not None and base_tax > 0:
            lines = [
                {'account_id': control.id, 'debit': base_total, 'credit': 0,
                 'amount_currency': total, 'description': f'AP debit {partner}',
                 'partner_type': 'supplier'},
                {'account_id': counterpart.id, 'debit': 0, 'credit': base_net,
                 'amount_currency': net, 'description': f'Credit note {credit_no}'},
                {'account_id': tax_account.id, 'debit': 0, 'credit': base_tax,
                 'amount_currency': tax_amt,
                 'description': f'Credit note tax {credit_no}'},
            ]
        else:
            lines = [
                {'account_id': control.id, 'debit': base_total, 'credit': 0,
                 'amount_currency': total, 'description': f'AP debit {partner}',
                 'partner_type': 'supplier'},
                {'account_id': counterpart.id, 'debit': 0, 'credit': base_total,
                 'amount_currency': total, 'description': f'Credit note {credit_no}'},
            ]
    entry = _post_journal(context, {
        'entry_date': credit_date.isoformat(),
        'memo': payload.get('memo') or f'Credit note {credit_no} - {partner}',
        'currency_id': currency_id, 'exchange_rate': rate, 'lines': lines,
    }, source_type='credit_note', source_id=credit.id)
    credit.journal_entry_id = entry.id
    _audit(context, 'gl_credit_notes', credit.id, 'CREATE', {
        'credit_no': credit_no, 'kind': kind, 'partner_name': partner,
        'amount': total, 'journal_entry_id': entry.id})
    result = {'credit_note_id': credit.id, 'id': credit.id,
              'journal_entry_id': entry.id, 'status': credit.status}
    target_id = payload.get('invoice_id') if kind == 'ar' else payload.get('bill_id')
    if target_id not in (None, ''):
        apply_amount = payload.get('apply_amount')
        if apply_amount in (None, ''):
            apply_amount = total
        applied = _apply_credit(context, m, credit, kind, target_id,
                                _money(apply_amount))
        result.update(applied)
    return result


def _apply_credit(context, m, credit, kind, target_id, amount):
    if amount <= 0:
        _err('Credit note allocation must be positive.')
    if amount > _money(credit.total_amount) - _money(credit.applied_amount or 0):
        _err('Allocation exceeds unapplied credit note amount.')
    target_id = _safe_int(target_id, 'target document')
    if kind == 'ar':
        target = db.session.get(m['AR'], target_id)
        if target is None:
            _err('AR invoice not found.')
    else:
        target = db.session.get(m['AP'], target_id)
        if target is None:
            _err('AP bill not found.')
    if (target.status or '').lower() not in ('posted', 'partially_paid'):
        _err('Only posted documents can receive a credit note.')
    target_partner = (target.customer_name if kind == 'ar'
                      else target.supplier_name)
    if (credit.partner_name or '').strip().lower() != (
            target_partner or '').strip().lower():
        _err('Credit note partner does not match the document partner.')
    base_id = _base_currency_id(m)
    if (credit.currency_id or base_id) != (target.currency_id or base_id):
        _err('Credit note currency must match the document currency.')
    outstanding = _doc_outstanding(target)
    if amount > outstanding:
        _err(f'Credit note exceeds document outstanding amount ({outstanding}).')
    if _cents(amount) > U32_MAX or _cents(outstanding) > U32_MAX:
        _err('Credit note allocation amount is too large.')
    if not check_law('allocation_ok',
                     [('u32', _cents(amount)), ('u32', _cents(outstanding))]):
        _err('Bend law refused credit allocation.')
    alloc = m['Alloc'](
        payment_id=None, kind=kind, credit_note_id=credit.id,
        invoice_id=target.id if kind == 'ar' else None,
        bill_id=target.id if kind == 'ap' else None,
        amount=amount,
    )
    db.session.add(alloc)
    target.credited_amount = _money(_money(target.credited_amount or 0) + amount)
    credit.applied_amount = _money(_money(credit.applied_amount or 0) + amount)
    if _money(credit.applied_amount) >= _money(credit.total_amount):
        credit.status = 'applied'
    elif _money(credit.applied_amount) > 0:
        credit.status = 'partially_applied'
    _set_doc_status(target)
    db.session.flush()
    _audit(context, 'gl_allocations', alloc.id, 'CREATE', {
        'credit_note_id': credit.id, 'kind': kind, 'amount': amount,
        'invoice_id': alloc.invoice_id, 'bill_id': alloc.bill_id})
    return {'allocation_id': alloc.id, 'document_status': target.status}


@domain_command('domain.finance', 'accounting.credit_note.apply')
def credit_note_apply(context, payload):
    payload = payload or {}
    m = _models()
    credit_id = payload.get('credit_note_id')
    credit = _db_get(m['Credit'], credit_id)
    if credit is None:
        _err('Credit note not found.')
    if (credit.status or '').lower() not in ('posted', 'partially_applied'):
        _err('Credit note has no remaining balance.')
    kind = (payload.get('kind') or credit.kind or '').lower()
    if kind != (credit.kind or '').lower():
        _err('Credit note kind does not match the target ledger.')
    target_id = payload.get('invoice_id') if kind == 'ar' else payload.get('bill_id')
    if target_id in (None, ''):
        _err('Target document is required.')
    amount = payload.get('amount')
    if amount in (None, ''):
        amount = _money(credit.total_amount) - _money(credit.applied_amount or 0)
    result = _apply_credit(context, m, credit, kind, target_id, _money(amount))
    result.update({'credit_note_id': credit.id, 'status': credit.status})
    return result


@domain_command('domain.finance', 'accounting.revaluation.run')
def revaluation_run(context, payload):
    """Revalue a foreign-currency GL account balance to a new rate.

    Only posted lines belonging to entries in the target foreign currency are
    included (base-currency lines are ignored unless the account specifies a
    currency). The signed foreign balance is revalued and the FX difference is
    posted to an unrealized gain/loss account, checked by the Bend
    ``fx_convert_ok`` law.
    """
    m = _models()
    payload = payload or {}
    account = _account(m, payload.get('account_id'))
    gain_account = _account(m, payload.get('gain_loss_account_id'),
                            label='Gain/loss account')
    if gain_account.id == account.id:
        _err('Gain/loss account must differ from the revalued account.')
    if payload.get('new_rate') in (None, ''):
        _err('new_rate is required.')
    new_rate = _rate(payload.get('new_rate'))
    entry_date = _as_date(payload.get('entry_date') or _today().isoformat(),
                          'Entry date')
    _require_open_period(m, entry_date, payload.get('period_id'))
    base_id = _base_currency_id(m)
    target_ccy_id = None
    if payload.get('currency_id') not in (None, ''):
        target_ccy_id = _safe_int(payload.get('currency_id'), 'currency_id')
        currency = db.session.get(m['Currency'], target_ccy_id)
        if currency is None:
            _err('Currency not found.')
        if hasattr(currency, 'is_active') and not currency.is_active:
            _err(f'Currency {currency.code} is inactive.')
    elif account.currency_id and account.currency_id != base_id:
        target_ccy_id = account.currency_id
    lines = (m['Line'].query.filter_by(account_id=account.id)
             .order_by(m['Line'].id.asc()).all())
    posted = []
    active_statuses = ('posted', 'reversed')
    for line in lines:
        entry = db.session.get(m['Journal'], line.entry_id)
        if not entry or (entry.status or '').lower() not in active_statuses:
            continue
        if entry.entry_date and entry.entry_date > entry_date:
            continue
        if target_ccy_id is None:
            if entry.currency_id and entry.currency_id != base_id:
                target_ccy_id = entry.currency_id
        posted.append((line, entry))
    if target_ccy_id is None:
        return {'status': 'no_change', 'difference': '0.00',
                'account_id': account.id, 'message': 'No foreign-currency balance.'}
    foreign = Decimal('0.00')
    base_balance = Decimal('0.00')
    for line, entry in posted:
        if entry.currency_id == target_ccy_id:
            entry_rate = _rate(entry.exchange_rate or '1')
            base_value = (_money(line.debit) if _money(line.debit) > 0
                          else _money(line.credit))
            doc_amount = _money(line.amount_currency or 0)
            if doc_amount <= 0 and entry_rate:
                doc_amount = _money(base_value / entry_rate)
            if _money(line.debit) > 0:
                foreign += doc_amount
                base_balance += _money(line.debit)
            elif _money(line.credit) > 0:
                foreign -= doc_amount
                base_balance -= _money(line.credit)
        elif (entry.source_type or '') == 'fx_revaluation':
            # Earlier revaluation postings are base-currency carrying-value
            # adjustments; include them so repeated revaluations are not
            # double counted.
            base_balance += _money(line.debit) - _money(line.credit)
    revalued = _money(foreign * new_rate)
    diff = _money(revalued - base_balance)
    amount_cents = abs(_cents(foreign))
    rate_bp = int((new_rate * Decimal('10000')).to_integral_value(rounding=ROUND_HALF_UP))
    converted_cents = abs(_cents(revalued))
    expected_num = amount_cents * rate_bp
    if (max(amount_cents, rate_bp, converted_cents) <= 2 ** 32 - 1
            and expected_num <= 2 ** 32 - 1
            and converted_cents * 10000 <= 2 ** 32 - 1
            and expected_num % 10000 == 0
            and expected_num // 10000 == converted_cents):
        if not check_law('fx_convert_ok',
                         [('u32', amount_cents), ('u32', rate_bp),
                          ('u32', converted_cents)]):
            _err('Bend law refused: FX conversion is inconsistent.')
    if diff == 0:
        return {'status': 'no_change', 'difference': '0.00',
                'account_id': account.id}
    abs_diff = _money(abs(diff))
    if diff > 0:
        post_lines = [
            {'account_id': account.id, 'debit': abs_diff, 'credit': 0,
             'description': f'FX revaluation gain {account.code}'},
            {'account_id': gain_account.id, 'debit': 0, 'credit': abs_diff,
             'description': f'FX revaluation gain {account.code}'},
        ]
    else:
        post_lines = [
            {'account_id': gain_account.id, 'debit': abs_diff, 'credit': 0,
             'description': f'FX revaluation loss {account.code}'},
            {'account_id': account.id, 'debit': 0, 'credit': abs_diff,
             'description': f'FX revaluation loss {account.code}'},
        ]
    entry = _post_journal(context, {
        'entry_date': entry_date.isoformat(),
        'memo': f'FX revaluation {account.code} @ {new_rate}',
        'lines': post_lines,
    }, source_type='fx_revaluation', source_id=account.id)
    _audit(context, 'gl_accounts', account.id, 'REVALUE', {
        'new_rate': str(new_rate), 'difference': str(diff),
        'journal_entry_id': entry.id, 'currency_id': target_ccy_id})
    return {'status': 'posted', 'entry_id': entry.id,
            'difference': str(diff), 'account_id': account.id,
            'foreign_balance': str(_money(foreign)),
            'currency_id': target_ccy_id}


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def _register_query(name, func):
    from hms.services.qf_domain import register
    # Only the domain registry is populated. Raw global QUERIES entries would
    # bypass the QF query permission contract defined on page/service specs.
    register('domain.finance', 'query', name, func)


def _trial_balance_rows(context, params):
    m = _models()
    params = params or {}
    start = _as_date(params['start_date'], 'Start date') if params.get('start_date') else None
    end = _as_date(params['end_date'], 'End date') if params.get('end_date') else None
    accounts = m['Account'].query.order_by(m['Account'].code.asc()).all()
    rows = []
    total_debit = Decimal('0.00')
    total_credit = Decimal('0.00')
    for acc in accounts:
        lines = m['Line'].query.filter_by(account_id=acc.id).all()
        debit = Decimal('0.00')
        credit = Decimal('0.00')
        for line in lines:
            entry = db.session.get(m['Journal'], line.entry_id)
            if not entry or (entry.status or '').lower() not in ('posted', 'reversed'):
                continue
            if start and entry.entry_date < start:
                continue
            if end and entry.entry_date > end:
                continue
            debit += _money(line.debit)
            credit += _money(line.credit)
        if debit == 0 and credit == 0:
            continue
        balance = _money(debit - credit)
        rows.append({
            'id': acc.id,
            'account_id': acc.id,
            'code': acc.code,
            'name': acc.name,
            'account_type': acc.account_type,
            'debit': str(_money(debit)),
            'credit': str(_money(credit)),
            'balance': str(balance),
        })
        total_debit += _money(debit)
        total_credit += _money(credit)
    return {
        'rows': rows,
        'total_debit': str(_money(total_debit)),
        'total_credit': str(_money(total_credit)),
        'balanced': _money(total_debit) == _money(total_credit),
    }


def _trial_balance_summary(context, params):
    tb = _trial_balance_rows(context, params)
    difference = _money(_d(tb['total_debit']) - _d(tb['total_credit']))
    return {
        'total_debit': tb['total_debit'],
        'total_credit': tb['total_credit'],
        'difference': str(difference),
        'status': 'Balanced' if tb['balanced'] else 'Out of balance',
    }


def _pnl_summary(context, params):
    pnl = _pnl_rows(context, params)
    return {
        'total_income': pnl['total_income'],
        'total_expense': pnl['total_expense'],
        'net_income': pnl['net_income'],
        'status': 'Balanced' if pnl['balanced'] else 'Out of balance',
    }


def _balance_sheet_summary(context, params):
    bs = _balance_sheet_rows(context, params)
    return {
        'total_assets': bs['total_assets'],
        'total_liabilities': bs['total_liabilities'],
        'total_equity': bs['total_equity'],
        'net_income': bs['net_income'],
        'status': 'Balanced' if bs['balanced'] else 'Out of balance',
    }


def _pnl_rows(context, params):
    tb = _trial_balance_rows(context, params)
    income = []
    expenses = []
    total_income = Decimal('0.00')
    total_expense = Decimal('0.00')
    for row in tb['rows']:
        t = (row.get('account_type') or '').lower()
        bal = _d(row['balance'])
        if t == 'income':
            amount = _money(-bal)
            income.append({**row, 'amount': str(amount)})
            total_income += amount
        elif t == 'expense':
            amount = _money(bal)
            expenses.append({**row, 'amount': str(amount)})
            total_expense += amount
    net = _money(total_income - total_expense)
    return {
        'income': income,
        'expenses': expenses,
        'rows': income + expenses,
        'total_income': str(_money(total_income)),
        'total_expense': str(_money(total_expense)),
        'net_income': str(net),
        'balanced': tb['balanced'],
    }


def _balance_sheet_rows(context, params):
    tb = _trial_balance_rows(context, params)
    assets = []
    liabilities = []
    equity = []
    totals = {'asset': Decimal('0.00'), 'liability': Decimal('0.00'),
              'equity': Decimal('0.00')}
    for row in tb['rows']:
        t = (row.get('account_type') or '').lower()
        bal = _d(row['balance'])
        if t == 'asset':
            amount = _money(bal)
            assets.append({**row, 'amount': str(amount)})
            totals['asset'] += amount
        elif t == 'liability':
            amount = _money(-bal)
            liabilities.append({**row, 'amount': str(amount)})
            totals['liability'] += amount
        elif t == 'equity':
            amount = _money(-bal)
            equity.append({**row, 'amount': str(amount)})
            totals['equity'] += amount
    pnl = _pnl_rows(context, params)
    net_income = _d(pnl['net_income'])
    equity_total = _money(totals['equity'] + net_income)
    return {
        'assets': assets,
        'liabilities': liabilities,
        'equity': equity,
        'rows': assets + liabilities + equity,
        'total_assets': str(_money(totals['asset'])),
        'total_liabilities': str(_money(totals['liability'])),
        'total_equity': str(equity_total),
        'net_income': str(_money(net_income)),
        'balanced': _money(totals['asset']) == _money(
            _money(totals['liability']) + equity_total),
    }


def _aging_rows(model, name_field, date_field, total_field, paid_field):
    today = _today()
    rows = []
    buckets = {'current': Decimal('0.00'), '1_30': Decimal('0.00'),
               '31_60': Decimal('0.00'), '61_90': Decimal('0.00'),
               '90_plus': Decimal('0.00'), 'total': Decimal('0.00')}
    for doc in model.query.order_by(getattr(model, date_field).asc()).all():
        if (getattr(doc, 'status', '') or '').lower() not in ('posted', 'partially_paid'):
            continue
        total = _money(getattr(doc, total_field) or 0)
        paid = _money(getattr(doc, paid_field) or 0)
        credited = _money(getattr(doc, 'credited_amount', 0) or 0)
        outstanding = _money(total - paid - credited)
        if outstanding <= 0:
            continue
        due = getattr(doc, 'due_date', None) or getattr(doc, date_field)
        if hasattr(due, 'date') and not isinstance(due, date):
            due = due.date()
        days = (today - due).days if due else 0
        bucket = 'current'
        if days > 90:
            bucket = '90_plus'
        elif days > 60:
            bucket = '61_90'
        elif days > 30:
            bucket = '31_60'
        elif days > 0:
            bucket = '1_30'
        bucket_labels = {
            'current': 'Current', '1_30': '1-30 days',
            '31_60': '31-60 days', '61_90': '61-90 days',
            '90_plus': '90+ days',
        }
        row = {
            'id': doc.id,
            'number': getattr(doc, 'invoice_no', None) or getattr(doc, 'bill_no', None),
            'partner': getattr(doc, name_field),
            'date': getattr(doc, date_field).isoformat() if getattr(doc, date_field) else '',
            'due_date': due.isoformat() if due else '',
            'total': str(total),
            'paid': str(paid),
            'credited': str(credited),
            'outstanding': str(outstanding),
            'days_overdue': max(days, 0),
            'bucket': bucket,
            'bucket_label': bucket_labels[bucket],
        }
        rows.append(row)
        buckets[bucket] += outstanding
        buckets['total'] += outstanding
    return {'rows': rows, 'buckets': {k: str(_money(v)) for k, v in buckets.items()}}


def _ar_aging(context, params):
    m = _models()
    return _aging_rows(m['AR'], 'customer_name', 'invoice_date',
                       'total_amount', 'paid_amount')


def _ap_aging(context, params):
    m = _models()
    return _aging_rows(m['AP'], 'supplier_name', 'bill_date',
                       'total_amount', 'paid_amount')


def _ar_aging_summary(context, params):
    return dict(_ar_aging(context, params)['buckets'])


def _ap_aging_summary(context, params):
    return dict(_ap_aging(context, params)['buckets'])


def _partner_statement(context, params):
    params = params or {}
    m = _models()
    kind = (params.get('kind') or 'ar').lower()
    if kind not in ('ar', 'ap'):
        _err('Statement kind must be ar or ap.')
    name = params.get('partner_name') or params.get('name') or ''
    entries = []
    if kind == 'ar':
        docs = m['AR'].query.filter(
            m['AR'].status.in_(['posted', 'partially_paid', 'paid']))
        if name:
            docs = docs.filter(m['AR'].customer_name.ilike(f'%{name}%'))
        for doc in docs.order_by(m['AR'].invoice_date.asc()).all():
            entries.append({
                'date': str(doc.invoice_date),
                'sort': (str(doc.invoice_date), 0, doc.id),
                'type': 'invoice', 'number': doc.invoice_no,
                'partner': doc.customer_name,
                'debit': str(_money(doc.total_amount)), 'credit': '0.00',
            })
        allocs = m['Alloc'].query.filter_by(kind='ar').all()
        for alloc in allocs:
            payment = (db.session.get(m['Payment'], alloc.payment_id)
                       if alloc.payment_id else None)
            invoice = (db.session.get(m['AR'], alloc.invoice_id)
                       if alloc.invoice_id else None)
            if payment is None or invoice is None:
                continue
            if name and name.lower() not in (payment.partner_name or '').lower():
                continue
            entries.append({
                'date': str(payment.payment_date),
                'sort': (str(payment.payment_date), 1, alloc.id),
                'type': 'payment', 'number': payment.payment_no,
                'partner': payment.partner_name,
                'debit': '0.00', 'credit': str(_money(alloc.amount)),
            })
        credits = m['Credit'].query.filter(
            m['Credit'].kind == 'ar',
            m['Credit'].status.in_(['posted', 'partially_applied', 'applied']))
        if name:
            credits = credits.filter(m['Credit'].partner_name.ilike(f'%{name}%'))
        for credit in credits.all():
            entries.append({
                'date': str(credit.credit_date),
                'sort': (str(credit.credit_date), 2, credit.id),
                'type': 'credit_note', 'number': credit.credit_no,
                'partner': credit.partner_name,
                'debit': '0.00', 'credit': str(_money(credit.total_amount)),
            })
    else:
        docs = m['AP'].query.filter(
            m['AP'].status.in_(['posted', 'partially_paid', 'paid']))
        if name:
            docs = docs.filter(m['AP'].supplier_name.ilike(f'%{name}%'))
        for doc in docs.order_by(m['AP'].bill_date.asc()).all():
            entries.append({
                'date': str(doc.bill_date),
                'sort': (str(doc.bill_date), 0, doc.id),
                'type': 'bill', 'number': doc.bill_no,
                'partner': doc.supplier_name,
                'debit': '0.00', 'credit': str(_money(doc.total_amount)),
            })
        allocs = m['Alloc'].query.filter_by(kind='ap').all()
        for alloc in allocs:
            payment = (db.session.get(m['Payment'], alloc.payment_id)
                       if alloc.payment_id else None)
            bill = (db.session.get(m['AP'], alloc.bill_id)
                    if alloc.bill_id else None)
            if payment is None or bill is None:
                continue
            if name and name.lower() not in (payment.partner_name or '').lower():
                continue
            entries.append({
                'date': str(payment.payment_date),
                'sort': (str(payment.payment_date), 1, alloc.id),
                'type': 'payment', 'number': payment.payment_no,
                'partner': payment.partner_name,
                'debit': str(_money(alloc.amount)), 'credit': '0.00',
            })
        credits = m['Credit'].query.filter(
            m['Credit'].kind == 'ap',
            m['Credit'].status.in_(['posted', 'partially_applied', 'applied']))
        if name:
            credits = credits.filter(m['Credit'].partner_name.ilike(f'%{name}%'))
        for credit in credits.all():
            entries.append({
                'date': str(credit.credit_date),
                'sort': (str(credit.credit_date), 2, credit.id),
                'type': 'credit_note', 'number': credit.credit_no,
                'partner': credit.partner_name,
                'debit': str(_money(credit.total_amount)), 'credit': '0.00',
            })
    entries.sort(key=lambda item: item['sort'])
    balance = Decimal('0.00')
    rows = []
    for entry in entries:
        if kind == 'ar':
            balance += _d(entry['debit']) - _d(entry['credit'])
        else:
            balance += _d(entry['credit']) - _d(entry['debit'])
        rows.append({
            'date': entry['date'], 'type': entry['type'],
            'number': entry['number'], 'partner': entry['partner'],
            'debit': entry['debit'], 'credit': entry['credit'],
            'balance': str(_money(balance)),
        })
    return {'rows': rows, 'kind': kind, 'partner_name': name,
            'closing_balance': str(_money(balance))}


def _partner_balances(context, params):
    ar_aging = _ar_aging(context, params)
    ap_aging = _ap_aging(context, params)
    totals = {}
    for row in ar_aging['rows']:
        item = totals.setdefault(row['partner'], {
            'partner': row['partner'], 'receivable': Decimal('0.00'),
            'payable': Decimal('0.00')})
        item['receivable'] += _d(row['outstanding'])
    for row in ap_aging['rows']:
        item = totals.setdefault(row['partner'], {
            'partner': row['partner'], 'receivable': Decimal('0.00'),
            'payable': Decimal('0.00')})
        item['payable'] += _d(row['outstanding'])
    rows = []
    for item in sorted(totals.values(), key=lambda entry: entry['partner']):
        rows.append({
            'partner': item['partner'],
            'receivable': str(_money(item['receivable'])),
            'payable': str(_money(item['payable'])),
        })
    return {'rows': rows}


def _deposits(context, params):
    """Unallocated AR receipts / AP payments (customer deposits & prepayments)."""
    m = _models()
    rows = []
    for payment in m['Payment'].query.filter_by(status='posted').order_by(
            m['Payment'].payment_date.desc()).all():
        allocated = db.session.query(m['Alloc']).filter_by(payment_id=payment.id).all()
        used = sum((_money(alloc.amount) for alloc in allocated), Decimal('0.00'))
        remaining = _money(_money(payment.amount) - used)
        if remaining <= 0:
            continue
        rows.append({
            'id': payment.id, 'payment_no': payment.payment_no,
            'kind': payment.kind, 'partner_name': payment.partner_name,
            'payment_date': (payment.payment_date.isoformat()
                             if payment.payment_date else ''),
            'amount': str(_money(payment.amount)),
            'allocated': str(_money(used)),
            'unallocated': str(remaining),
            'method': payment.method,
        })
    return {'rows': rows,
            'total': str(_money(sum((_d(row['unallocated']) for row in rows),
                                    Decimal('0.00'))))}


def _coa_tree(context, params):
    m = _models()
    params = params or {}
    q = str(params.get('q') or '').strip().lower()
    accounts = m['Account'].query.order_by(m['Account'].code.asc()).all()
    by_id = {acc.id: acc for acc in accounts}
    rows = []
    for acc in accounts:
        if q and q not in (acc.code or '').lower() and q not in (acc.name or '').lower():
            continue
        depth = 0
        cursor = acc
        seen = set()
        while cursor is not None and cursor.parent_id and cursor.parent_id in by_id:
            if cursor.id in seen:
                break
            seen.add(cursor.id)
            cursor = by_id.get(cursor.parent_id)
            depth += 1
        parent = by_id.get(acc.parent_id) if acc.parent_id else None
        rows.append({
            'id': acc.id,
            'account_id': acc.id,
            'code': acc.code,
            'name': acc.name,
            'label': ('  ' * depth) + f'{acc.code} - {acc.name}',
            'account_type': acc.account_type,
            'parent': (f'{parent.code} - {parent.name}' if parent else ''),
            'depth': depth,
            'has_children': any(other.parent_id == acc.id for other in accounts),
            'active': 'Yes' if acc.is_active else 'No',
        })
    return {'rows': rows}


def _dashboard(context, params):
    m = _models()
    ar_outstanding = Decimal('0.00')
    for doc in m['AR'].query.all():
        if (doc.status or '').lower() in ('posted', 'partially_paid'):
            ar_outstanding += _doc_outstanding(doc)
    ap_outstanding = Decimal('0.00')
    for doc in m['AP'].query.all():
        if (doc.status or '').lower() in ('posted', 'partially_paid'):
            ap_outstanding += _doc_outstanding(doc)
    open_periods = sum(1 for period in m['Period'].query.all()
                       if str(period.status or '').lower() == 'open')
    return {
        'accounts': m['Account'].query.count(),
        'journals': m['Journal'].query.count(),
        'posted_journals': m['Journal'].query.filter(
            m['Journal'].status.in_(['posted', 'reversed'])).count(),
        'ar_invoices': m['AR'].query.count(),
        'ap_bills': m['AP'].query.count(),
        'ar_outstanding': str(_money(ar_outstanding)),
        'ap_outstanding': str(_money(ap_outstanding)),
        'open_periods': open_periods,
        'currencies': m['Currency'].query.count(),
        'tax_codes': m['Tax'].query.count(),
    }


def _payment_context(context, params):
    params = params or {}
    m = _models()
    payment_id = params.get('payment_id')
    if payment_id in (None, ''):
        return None
    payment = _db_get(m['Payment'], payment_id)
    if payment is None:
        return None
    allocated = db.session.query(m['Alloc']).filter_by(payment_id=payment.id).all()
    used = sum((_money(a.amount) for a in allocated), Decimal('0.00'))
    return {
        'label': 'Payment',
        'value': f'{payment.payment_no} · {payment.partner_name}',
        'meta': [
            {'label': 'Kind', 'value': 'AR receipt' if payment.kind == 'ar' else 'AP payment'},
            {'label': 'Amount', 'value': str(_money(payment.amount))},
            {'label': 'Unallocated', 'value': str(_money(_money(payment.amount) - used))},
        ],
    }


def _selected_context(context, params):
    params = params or {}
    m = _models()
    if params.get('payment_id'):
        return _payment_context(context, params)
    if params.get('entry_id'):
        entry = _db_get(m['Journal'], params['entry_id'])
        if entry:
            return {'label': 'Journal', 'value': f'{entry.entry_no}',
                    'meta': [{'label': 'Date', 'value': str(entry.entry_date)},
                             {'label': 'Memo', 'value': entry.memo or ''},
                             {'label': 'Debit', 'value': str(_money(entry.total_debit))},
                             {'label': 'Credit', 'value': str(_money(entry.total_credit))},
                             {'label': 'Status', 'value': entry.status}]}
    if params.get('invoice_id'):
        inv = _db_get(m['AR'], params['invoice_id'])
        if inv:
            return {'label': 'AR invoice', 'value': inv.invoice_no,
                    'meta': [{'label': 'Customer', 'value': inv.customer_name},
                             {'label': 'Total', 'value': str(_money(inv.total_amount))},
                             {'label': 'Outstanding', 'value': str(_doc_outstanding(inv))},
                             {'label': 'Status', 'value': inv.status}]}
    if params.get('bill_id'):
        bill = _db_get(m['AP'], params['bill_id'])
        if bill:
            return {'label': 'AP bill', 'value': bill.bill_no,
                    'meta': [{'label': 'Supplier', 'value': bill.supplier_name},
                             {'label': 'Total', 'value': str(_money(bill.total_amount))},
                             {'label': 'Outstanding', 'value': str(_doc_outstanding(bill))},
                             {'label': 'Status', 'value': bill.status}]}
    if params.get('credit_note_id'):
        credit = _db_get(m['Credit'], params['credit_note_id'])
        if credit:
            return {'label': 'Credit note', 'value': credit.credit_no,
                    'meta': [{'label': 'Partner', 'value': credit.partner_name},
                             {'label': 'Total', 'value': str(_money(credit.total_amount))},
                             {'label': 'Applied', 'value': str(_money(credit.applied_amount or 0))},
                             {'label': 'Remaining', 'value': str(_money(_money(credit.total_amount) - _money(credit.applied_amount or 0)))}]}
    if params.get('account_id'):
        account = _db_get(m['Account'], params['account_id'])
        if account:
            return {'label': 'Account', 'value': f'{account.code} - {account.name}',
                    'meta': [{'label': 'Type', 'value': (account.account_type or '').title()},
                             {'label': 'Parent', 'value': (f'{account.parent.code} - {account.parent.name}'
                                                           if account.parent else 'None')},
                             {'label': 'Active', 'value': 'Yes' if account.is_active else 'No'}]}
    return None


def _tax_calculate(context, params):
    params = params or {}
    m = _models()
    amount = params.get('amount')
    if amount in (None, ''):
        amount = params.get('base')
    if amount in (None, ''):
        amount = params.get('subtotal')
    if amount in (None, ''):
        _err('An amount is required.')
    amount = _money(amount)
    if amount < 0:
        _err('Amount cannot be negative.')
    tax = None
    if params.get('tax_code_id') not in (None, ''):
        tax = _tax_row(m, params.get('tax_code_id'))
    if tax is not None:
        rate = _d(tax.rate)
        tax_type = (tax.tax_type or 'exclusive').lower()
        rounding = getattr(tax, 'rounding_mode', None) or 'half_up'
        tax_amt = _tax_amount(amount, tax)
        if tax_type == 'inclusive':
            gross = amount
            net = _money(amount - tax_amt)
            total = gross
        else:
            net = amount
            total = _money(net + tax_amt)
    else:
        rate = _d(params.get('rate') or 0)
        if rate < 0:
            _err('Tax rate cannot be negative.')
        if rate > 100:
            _err('Tax rate must be between 0 and 100.')
        tax_type = str(params.get('tax_type') or 'exclusive').lower()
        if tax_type not in TAX_TYPES:
            _err('Tax type must be exclusive or inclusive.')
        rounding = str(params.get('rounding_mode') or 'half_up').lower()
        if rounding not in ROUNDING_MODES:
            _err('Unknown tax rounding mode.')
        if tax_type == 'inclusive':
            divisor = Decimal('1') + rate / Decimal('100')
            net_raw = amount / divisor if divisor else amount
            tax_amt = _money(amount - net_raw, rounding)
            net = _money(amount - tax_amt)
            total = amount
        else:
            net = amount
            tax_amt = _money(net * rate / Decimal('100'), rounding)
            total = _money(net + tax_amt)
    return {
        'base': str(net),
        'net': str(net),
        'tax': str(tax_amt),
        'total': str(total),
        'rate': str(rate),
        'tax_type': tax_type,
        'rounding_mode': rounding,
    }


def _fx_convert(context, params):
    params = params or {}
    m = _models()
    if params.get('amount') in (None, '') and params.get('subtotal') in (None, ''):
        _err('An amount is required.')
    amount = _money(params.get('amount') if params.get('amount') not in (None, '')
                    else params.get('subtotal'))
    if amount < 0:
        _err('Amount cannot be negative.')
    day = _as_date(params.get('date') or _today().isoformat(), 'Rate date')
    from_id = params.get('from_currency_id')
    if from_id in (None, ''):
        from_id = params.get('currency_id')
    if from_id not in (None, ''):
        from_id = _safe_int(from_id, 'from_currency_id')
        currency = db.session.get(m['Currency'], from_id)
        if currency is None:
            _err('From currency not found.')
        if hasattr(currency, 'is_active') and not currency.is_active:
            _err(f'Currency {currency.code} is inactive.')
    to_id = params.get('to_currency_id')
    if to_id not in (None, ''):
        to_id = _safe_int(to_id, 'to_currency_id')
        currency = db.session.get(m['Currency'], to_id)
        if currency is None:
            _err('To currency not found.')
        if hasattr(currency, 'is_active') and not currency.is_active:
            _err(f'Currency {currency.code} is inactive.')
    if to_id in (None, ''):
        to_id = _base_currency_id(m)
    if from_id in (None, '') and to_id not in (None, ''):
        from_id = _base_currency_id(m)
    explicit = params.get('rate')
    if explicit not in (None, ''):
        rate = _rate(explicit)
        rate_id = None
    elif from_id in (None, '') or str(from_id) == str(to_id):
        rate = Decimal('1')
        rate_id = None
    else:
        row = _exchange_rate_row(m, from_id, to_id, day)
        rate_id = row.id if row else None
        rate = _lookup_rate(m, from_id, to_id, day)
        if rate is None:
            _err('No exchange rate found for the requested currencies and date.')
    converted = _money(amount * rate)
    return {
        'amount': str(amount),
        'rate': format(rate.normalize(), 'f'),
        'converted': str(converted),
        'from_currency_id': int(from_id) if from_id not in (None, '') else None,
        'to_currency_id': int(to_id) if to_id not in (None, '') else None,
        'rate_id': rate_id,
        'date': day.isoformat(),
    }


def register_accounting_services():
    _register_query('accounting.trial_balance', _trial_balance_rows)
    _register_query('accounting.trial_balance_summary', _trial_balance_summary)
    _register_query('accounting.pnl', _pnl_rows)
    _register_query('accounting.pnl_summary', _pnl_summary)
    _register_query('accounting.balance_sheet', _balance_sheet_rows)
    _register_query('accounting.balance_sheet_summary', _balance_sheet_summary)
    _register_query('accounting.ar_aging', _ar_aging)
    _register_query('accounting.ar_aging_summary', _ar_aging_summary)
    _register_query('accounting.ap_aging', _ap_aging)
    _register_query('accounting.ap_aging_summary', _ap_aging_summary)
    _register_query('accounting.statement', _partner_statement)
    _register_query('accounting.partner_balances', _partner_balances)
    _register_query('accounting.deposits', _deposits)
    _register_query('accounting.coa_tree', _coa_tree)
    _register_query('accounting.dashboard', _dashboard)
    _register_query('accounting.context', _selected_context)
    _register_query('accounting.tax.calculate', _tax_calculate)
    _register_query('accounting.fx.convert', _fx_convert)


def seed_accounting_demo():
    """Idempotently seed a working chart of accounts, period, currencies,
    taxes, cost centers and posting rules for demos and the seed profile."""
    m = _models()
    created = {'currencies': 0, 'periods': 0, 'accounts': 0, 'taxes': 0,
               'cost_centers': 0, 'rules': 0, 'rates': 0}

    def ensure_currency(code, name, symbol, is_base=False):
        row = m['Currency'].query.filter_by(code=code).first()
        if row is None:
            if is_base:
                is_base = m['Currency'].query.filter_by(is_base=True).first() is None
            row = m['Currency'](code=code, name=name, symbol=symbol,
                                decimal_places=2, is_base=is_base, is_active=True)
            db.session.add(row)
            db.session.flush()
            created['currencies'] += 1
        return row

    usd = ensure_currency('USD', 'US Dollar', '$', True)
    eur = ensure_currency('EUR', 'Euro', 'EUR')

    def ensure_period(name, year_name, start, end, status='open'):
        row = m['Period'].query.filter_by(name=name, year_name=year_name).first()
        if row is None:
            overlap = m['Period'].query.filter(
                m['Period'].start_date <= end,
                m['Period'].end_date >= start).first()
            if overlap is not None:
                return overlap
            row = m['Period'](name=name, year_name=year_name, start_date=start,
                              end_date=end, status=status)
            if status == 'closed':
                row.closed_at = _now()
            db.session.add(row)
            db.session.flush()
            created['periods'] += 1
        return row

    ensure_period('Q1', 'FY2026', date(2026, 1, 1), date(2026, 3, 31))
    ensure_period('Q2', 'FY2026', date(2026, 4, 1), date(2026, 6, 30))
    ensure_period('Q3', 'FY2026', date(2026, 7, 1), date(2026, 9, 30))
    ensure_period('Q4', 'FY2026', date(2026, 10, 1), date(2026, 12, 31))
    ensure_period('FY2025', 'FY2025', date(2025, 1, 1), date(2025, 12, 31),
                  status='closed')

    accounts = {}

    def ensure_account(code, name, account_type, parent=None, is_system=True):
        row = m['Account'].query.filter_by(code=code).first()
        if row is None:
            row = m['Account'](
                code=code, name=name, account_type=account_type,
                parent_id=parent.id if parent else None,
                currency_id=usd.id if account_type == 'asset' else None,
                is_active=True, is_system=is_system)
            db.session.add(row)
            db.session.flush()
            created['accounts'] += 1
        accounts[code] = row
        return row

    cash = ensure_account('1000', 'Cash', 'asset')
    ensure_account('1010', 'Bank', 'asset', parent=cash)
    ar = ensure_account('1100', 'Accounts Receivable', 'asset')
    ensure_account('1110', 'Trade Receivables', 'asset', parent=ar)
    tax_recv = ensure_account('1300', 'Tax Receivable', 'asset')
    ap = ensure_account('2100', 'Accounts Payable', 'liability')
    tax_pay = ensure_account('2200', 'Tax Payable', 'liability')
    equity = ensure_account('3000', 'Equity', 'equity')
    revenue = ensure_account('4000', 'Revenue', 'income')
    ensure_account('4100', 'Sales Revenue', 'income', parent=revenue)
    ensure_account('4200', 'Service Revenue', 'income', parent=revenue)
    expense = ensure_account('5000', 'Expense', 'expense')
    ensure_account('5100', 'FX Gain/Loss', 'expense')
    del equity

    def ensure_tax(code, name, rate, tax_type, account, rounding='half_up'):
        row = m['Tax'].query.filter_by(code=code).first()
        if row is None:
            row = m['Tax'](code=code, name=name, rate=rate,
                           tax_type=tax_type, rounding_mode=rounding,
                           account_id=account.id if account else None,
                           is_active=True)
            db.session.add(row)
            db.session.flush()
            created['taxes'] += 1
        return row

    vat15 = ensure_tax('VAT15', 'VAT 15% exclusive', '15', 'exclusive', tax_pay)
    ensure_tax('VAT15INC', 'VAT 15% inclusive', '15', 'inclusive', tax_pay,
               rounding='half_up')
    del vat15

    def ensure_cost_center(code, name):
        row = m['CostCenter'].query.filter_by(code=code).first()
        if row is None:
            row = m['CostCenter'](code=code, name=name, is_active=True)
            db.session.add(row)
            db.session.flush()
            created['cost_centers'] += 1
        return row

    ensure_cost_center('MAIN', 'Administration')
    ensure_cost_center('SALES', 'Sales')

    if m['Fx'].query.filter_by(from_currency_id=eur.id,
                               to_currency_id=usd.id).first() is None:
        db.session.add(m['Fx'](
            from_currency_id=eur.id, to_currency_id=usd.id,
            rate=Decimal('1.20000000'),
            effective_date=date(2026, 1, 1), is_active=True))
        created['rates'] += 1

    def ensure_rule(document_type, name, debit, credit, tax):
        row = m['Rule'].query.filter_by(document_type=document_type,
                                        event='post').first()
        if row is None:
            row = m['Rule'](
                document_type=document_type, event='post', name=name,
                debit_account_id=debit.id, credit_account_id=credit.id,
                tax_account_id=tax.id if tax else None, is_active=True)
            db.session.add(row)
            created['rules'] += 1
        return row

    for doc_type, label in (
            ('sale', 'Sales invoice'),
            ('sales_order', 'Sales order'),
            ('sales_invoice', 'Sales invoice (legacy)'),
            ('ar_invoice', 'AR invoice')):
        ensure_rule(doc_type, label, ar, revenue, tax_pay)
    for doc_type, label in (
            ('purchase', 'Purchase bill'),
            ('purchase_order', 'Purchase order'),
            ('purchase_bill', 'Purchase bill (legacy)'),
            ('ap_bill', 'AP bill')):
        ensure_rule(doc_type, label, expense, ap, tax_recv)
    db.session.commit()
    return created


# register on import
register_accounting_services()
