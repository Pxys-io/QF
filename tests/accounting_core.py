"""Accounting core (E1) acceptance test.

Covers: chart of accounts, periods, currencies/exchange rates, tax codes,
double-entry journals (balanced/refused), period lock, AR/AP lifecycle,
allocations, aging, statement, reversal, multi-currency revaluation, and
trial balance / P&L / balance sheet reconciliation. Also proves the
warehouse/ERP demo can post a sale/purchase to GL via the generic service.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/accounting-core-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

for _key in ('QF_APP_DIR', 'QF_PAGES_DIR', 'QF_DB_DIR', 'QF_SERVICES_DIR',
             'QF_SEED_PROFILE'):
    os.environ.pop(_key, None)
ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
os.environ.update(ENV)

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.qf_domain import call as domain_call  # noqa: E402
from hms.capabilities.registry import WorkflowError  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

# Login
login = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
assert login.status_code == 302, login.status_code

# Page boots and renders every tab (including dashboard, forms, settings and reports)
TABS = ['overview', 'accounts', 'account_new', 'account_edit', 'journals', 'post',
        'journal', 'ar', 'ar_new', 'ap', 'ap_new', 'payments', 'payment_new',
        'allocate', 'credit_notes', 'credit_new', 'credit_apply', 'deposits',
        'reports', 'pnl', 'balance_sheet', 'ar_aging', 'ap_aging', 'statements',
        'statement', 'settings', 'period_new', 'currencies', 'currency_new',
        'exchange_rates', 'exchange_rate_new', 'taxes', 'tax_new', 'cost_centers',
        'cost_center_new', 'posting_rules', 'posting_rule_new', 'revaluation_new']
for tab in TABS:
    r = client.get(f'/q/accounting.core/{tab}')
    assert r.status_code == 200, (tab, r.status_code)
    assert '500' not in r.get_data(as_text=True)[:200]
overview_html = client.get('/q/accounting.core').get_data(as_text=True)
for needle in ('Accounts', 'Posted journals', 'AR outstanding', 'AP outstanding',
               'Quick actions', 'Trial balance'):
    assert needle in overview_html, needle
assert 'All tabs' not in overview_html
print('OK accounting page renders all tabs and overview widgets')

# Seed reference data via QF actions
def post_action(action, data, ok=True):
    r = client.post(f'/q/accounting.core/action/{action}', data=data, follow_redirects=False)
    if ok:
        assert r.status_code == 302, (action, r.status_code, r.get_data(as_text=True)[:300])
    return r

post_action('accounting.currency.create', {'code': 'USD', 'name': 'US Dollar', 'symbol': '$', 'decimal_places': '2', 'is_base': '1'})
post_action('accounting.currency.create', {'code': 'EUR', 'name': 'Euro', 'symbol': 'E', 'decimal_places': '2'})
post_action('accounting.period.create', {'name': 'P1', 'year_name': '2026', 'start_date': '2026-01-01', 'end_date': '2026-12-31'})
# closed period for lock test
post_action('accounting.period.create', {'name': 'CLOSED', 'year_name': '2025', 'start_date': '2025-01-01', 'end_date': '2025-12-31'})

# Chart of accounts
accounts = [
    ('1000', 'Cash', 'asset'),
    ('1100', 'Accounts Receivable', 'asset'),
    ('1300', 'Tax Receivable', 'asset'),
    ('2100', 'Accounts Payable', 'liability'),
    ('2200', 'Tax Payable', 'liability'),
    ('3000', 'Equity', 'equity'),
    ('4000', 'Revenue', 'income'),
    ('5000', 'Expense', 'expense'),
    ('5100', 'FX Gain/Loss', 'expense'),
]
for code, name, atype in accounts:
    post_action('accounting.account.create', {'code': code, 'name': name, 'account_type': atype, 'is_active': '1'})
print('OK seeded currencies/periods/accounts')

Account = get_model('GlAccounts')
Period = get_model('FiscalPeriods')
Journal = get_model('JournalEntries')
Line = get_model('JournalLines')
AR = get_model('ArInvoices')
AP = get_model('ApBills')
Payment = get_model('GlPayments')
Alloc = get_model('GlAllocations')
Currency = get_model('Currencies')
Fx = get_model('ExchangeRates')
Tax = get_model('TaxCodes')
GlCreditNotes = get_model('GlCreditNotes')

with app.app_context():
    cash = Account.query.filter_by(code='1000').one()
    ar = Account.query.filter_by(code='1100').one()
    ap = Account.query.filter_by(code='2100').one()
    revenue = Account.query.filter_by(code='4000').one()
    expense = Account.query.filter_by(code='5000').one()
    tax_payable = Account.query.filter_by(code='2200').one()
    fx_account = Account.query.filter_by(code='5100').one()
    open_period = Period.query.filter_by(name='P1').one()
    closed_period = Period.query.filter_by(name='CLOSED').one()
    closed_period_id = closed_period.id
    usd = Currency.query.filter_by(code='USD').one()
    eur = Currency.query.filter_by(code='EUR').one()
print('OK reference records exist')

# 1) Balanced posting works
post_action('accounting.journal.post', {
    'entry_date': '2026-06-01', 'memo': 'Test balanced entry',
    'debit_account_id': str(cash.id), 'credit_account_id': str(revenue.id), 'amount': '150.00',
})
with app.app_context():
    j = Journal.query.filter_by(memo='Test balanced entry').one()
    assert float(j.total_debit) == 150.0
    assert float(j.total_credit) == 150.0
    assert j.status == 'posted'
    lines = Line.query.filter_by(entry_id=j.id).all()
    assert len(lines) == 2
    assert sum(float(l.debit) for l in lines) == 150.0
    assert sum(float(l.credit) for l in lines) == 150.0
print('OK balanced posting')

# 2) Unbalanced refusal (direct service call)
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    try:
        domain_call('domain.finance', 'command', 'accounting.journal.post', ctx, {
            'entry_date': '2026-06-02', 'memo': 'Bad',
            'lines': [
                {'account_id': cash.id, 'debit': '100.00', 'credit': '0'},
                {'account_id': revenue.id, 'debit': '0', 'credit': '90.00'},
            ],
        })
        db.session.commit()
    except WorkflowError as e:
        db.session.rollback()
        msg = str(e).lower()
        assert 'not balanced' in msg or 'refused' in msg, msg
    else:
        raise AssertionError('unbalanced journal was accepted')
print('OK unbalanced refusal')

# 3) Period lock refusal
# close the 2025 period
post_action('accounting.period.close', {'period_id': str(closed_period_id)})
with app.app_context():
    closed_period = db.session.get(Period, closed_period_id)
    assert closed_period.status == 'closed' and closed_period.closed_at is not None
    ctx = {'actor': None, 'session': {}}
    try:
        domain_call('domain.finance', 'command', 'accounting.journal.post', ctx, {
            'entry_date': '2025-06-01', 'memo': 'Backdated should fail',
            'debit_account_id': cash.id, 'credit_account_id': revenue.id, 'amount': '50.00',
        })
        db.session.commit()
    except WorkflowError as e:
        db.session.rollback()
        msg = str(e).lower()
        assert 'closed' in msg and ('blocked' in msg or 'period' in msg), msg
    else:
        raise AssertionError('closed period posting was accepted')
    # Closed period blocks document, payment, credit note and reversal dates too.
    for name, payload in [
        ('accounting.document.post', {'document_type': 'sale',
                                      'amount': '50.00', 'entry_date': '2025-06-01'}),
        ('accounting.payment.create', {'payment_no': 'CLOSED-1', 'kind': 'ar',
                                       'partner_name': 'Acme Corp',
                                       'payment_date': '2025-06-01',
                                       'amount': '10.00'}),
        ('accounting.credit_note.create', {'kind': 'ar',
                                            'partner_name': 'Acme Corp',
                                            'credit_date': '2025-06-01',
                                            'amount': '10.00'}),
    ]:
        try:
            domain_call('domain.finance', 'command', name, ctx, payload)
            db.session.commit()
        except WorkflowError as exc:
            db.session.rollback()
            assert 'closed' in str(exc).lower(), (name, exc)
        else:
            raise AssertionError(f'{name} accepted a closed-period date')
    assert Payment.query.filter_by(payment_no='CLOSED-1').count() == 0
    assert GlCreditNotes.query.filter_by(partner_name='Acme Corp',
                                         credit_date=date(2025, 6, 1)).count() == 0
# also blocked via action (form post)
r = client.post('/q/accounting.core/action/accounting.journal.post', data={
    'entry_date': '2025-06-01', 'memo': 'Backdated action',
    'debit_account_id': str(cash.id), 'credit_account_id': str(revenue.id), 'amount': '10.00',
}, follow_redirects=False, )
assert r.status_code != 500
with app.app_context():
    assert Journal.query.filter_by(memo='Backdated action').count() == 0
    # A draft invoice dated in a closed period can exist, but posting is refused.
    draft = domain_call('domain.finance', 'command', 'accounting.ar.create',
                        {'actor': None, 'session': {}}, {
        'invoice_no': 'AR-CLOSED-DRAFT', 'customer_name': 'Closed Co',
        'invoice_date': '2025-06-02', 'subtotal': '25.00',
    })
    db.session.commit()
    draft_id = draft['invoice_id']
    try:
        domain_call('domain.finance', 'command', 'accounting.ar.post',
                    {'actor': None, 'session': {}}, {'invoice_id': draft_id})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'closed' in str(exc).lower(), exc
    else:
        raise AssertionError('draft in closed period posted')
    assert db.session.get(AR, draft_id).status == 'draft'
# Reopen, post and close again so later tests prove lock enforcement only.
post_action('accounting.period.reopen', {'period_id': str(closed_period_id)})
with app.app_context():
    try:
        domain_call('domain.finance', 'command', 'accounting.period.reopen',
                    {'actor': None, 'session': {}}, {'period_id': closed_period_id})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'closed' in str(exc).lower(), exc
    else:
        raise AssertionError('open period reopened')
post_action('accounting.journal.post', {
    'entry_date': '2025-06-03', 'memo': 'After reopen',
    'debit_account_id': str(cash.id), 'credit_account_id': str(revenue.id),
    'amount': '5.00',
})
post_action('accounting.period.close', {'period_id': str(closed_period_id)})
with app.app_context():
    assert Journal.query.filter_by(memo='After reopen').count() == 1
    assert db.session.get(Period, closed_period_id).status == 'closed'
    closed_entry_id = Journal.query.filter_by(memo='After reopen').one().id
# Reversing a closed-period original posts in an open period without mutating
# the locked row, and a second reversal is refused.
post_action('accounting.journal.reverse', {
    'entry_id': str(closed_entry_id), 'reversal_date': '2026-06-05',
    'reason': 'reverse closed original in open period',
})
with app.app_context():
    original = db.session.get(Journal, closed_entry_id)
    assert original.status == 'posted'
    reversed_by = Journal.query.filter_by(reversal_of_id=closed_entry_id).all()
    assert len(reversed_by) == 1 and reversed_by[0].status == 'posted'
    assert reversed_by[0].entry_date == date(2026, 6, 5)
    try:
        domain_call('domain.finance', 'command', 'accounting.journal.reverse',
                    {'actor': None, 'session': {}},
                    {'entry_id': closed_entry_id, 'reversal_date': '2026-06-06'})
    except WorkflowError as exc:
        assert 'already been reversed' in str(exc).lower(), exc
    else:
        raise AssertionError('closed-period journal reversed twice')
    assert Journal.query.filter_by(reversal_of_id=closed_entry_id).count() == 1
print('OK period lock refusal across journals/documents/payments/credits/reopen')

# 4) AR/AP lifecycle + posting to GL + payment + allocation
post_action('accounting.ar.create', {
    'invoice_no': 'AR-100', 'customer_name': 'Acme Corp',
    'invoice_date': '2026-06-10', 'due_date': '2026-07-10',
    'subtotal': '200.00', 'tax_amount': '30.00', 'total_amount': '230.00',
})
post_action('accounting.ap.create', {
    'bill_no': 'AP-100', 'supplier_name': 'SupplyCo',
    'bill_date': '2026-06-11', 'due_date': '2026-07-11',
    'subtotal': '100.00', 'tax_amount': '15.00', 'total_amount': '115.00',
})
with app.app_context():
    ar_inv = AR.query.filter_by(invoice_no='AR-100').one()
    ap_bill = AP.query.filter_by(bill_no='AP-100').one()
    assert float(ar_inv.total_amount) == 230.0
    assert ar_inv.status == 'draft'
    assert float(ap_bill.total_amount) == 115.0
print('OK AR/AP created')

# Post to GL
post_action('accounting.ar.post', {'invoice_id': str(ar_inv.id)})
post_action('accounting.ap.post', {'bill_id': str(ap_bill.id)})
with app.app_context():
    ar_inv = db.session.get(AR, ar_inv.id)
    ap_bill = db.session.get(AP, ap_bill.id)
    assert ar_inv.status == 'posted'
    assert ar_inv.journal_entry_id is not None
    assert ap_bill.status == 'posted'
    assert ap_bill.journal_entry_id is not None
    ar_je = db.session.get(Journal, ar_inv.journal_entry_id)
    ap_je = db.session.get(Journal, ap_bill.journal_entry_id)
    assert float(ar_je.total_debit) == 230.0
    assert float(ar_je.total_credit) == 230.0
    assert float(ap_je.total_debit) == 115.0
    assert float(ap_je.total_credit) == 115.0
    def entry_lines(entry):
        return {db.session.get(Account, l.account_id).code: (float(l.debit), float(l.credit))
                for l in Line.query.filter_by(entry_id=entry.id).all()}
    ar_lines = entry_lines(ar_je)
    assert ar_lines['1100'] == (230.0, 0.0), ar_lines
    assert ar_lines['4000'] == (0.0, 200.0), ar_lines
    assert ar_lines['2200'] == (0.0, 30.0), ar_lines
    ap_lines = entry_lines(ap_je)
    assert ap_lines['5000'] == (100.0, 0.0), ap_lines
    assert ap_lines['1300'] == (15.0, 0.0), ap_lines
    assert ap_lines['2100'] == (0.0, 115.0), ap_lines
    # Journal reversal of a document-linked entry is refused so the subledger
    # and GL can never diverge.
    try:
        domain_call('domain.finance', 'command', 'accounting.journal.reverse',
                    {'actor': None, 'session': {}}, {'entry_id': ar_je.id})
        db.session.commit()
    except WorkflowError as exc:
        assert 'document' in str(exc).lower(), exc
    else:
        raise AssertionError('linked AR journal reversed directly')
    assert db.session.get(Journal, ar_je.id).status == 'posted'
print('OK AR/AP posted to GL with balanced control/revenue/tax lines')

# Payments + allocation
post_action('accounting.payment.create', {
    'payment_no': 'RCPT-1', 'kind': 'ar', 'partner_name': 'Acme Corp',
    'payment_date': '2026-06-15', 'amount': '230.00', 'method': 'bank',
})
post_action('accounting.payment.create', {
    'payment_no': 'PMT-1', 'kind': 'ap', 'partner_name': 'SupplyCo',
    'payment_date': '2026-06-16', 'amount': '115.00', 'method': 'bank',
})
with app.app_context():
    rcpt = Payment.query.filter_by(payment_no='RCPT-1').one()
    pmt = Payment.query.filter_by(payment_no='PMT-1').one()
post_action('accounting.payment.allocate', {'payment_id': str(rcpt.id), 'kind': 'ar', 'invoice_id': str(ar_inv.id), 'amount': '230.00'})
post_action('accounting.payment.allocate', {'payment_id': str(pmt.id), 'kind': 'ap', 'bill_id': str(ap_bill.id), 'amount': '115.00'})
with app.app_context():
    ar_inv = db.session.get(AR, ar_inv.id)
    ap_bill = db.session.get(AP, ap_bill.id)
    assert float(ar_inv.paid_amount) == 230.0
    assert ar_inv.status == 'paid'
    assert float(ap_bill.paid_amount) == 115.0
    assert ap_bill.status == 'paid'
    assert Alloc.query.filter_by(payment_id=rcpt.id).count() == 1
    rcpt_je = db.session.get(Journal, rcpt.journal_entry_id)
    pmt_je = db.session.get(Journal, pmt.journal_entry_id)
    assert rcpt_je.source_type == 'payment' and pmt_je.source_type == 'payment'
    rcpt_lines = entry_lines(rcpt_je)
    pmt_lines = entry_lines(pmt_je)
    assert rcpt_lines['1000'] == (230.0, 0.0), rcpt_lines
    assert rcpt_lines['1100'] == (0.0, 230.0), rcpt_lines
    assert pmt_lines['2100'] == (115.0, 0.0), pmt_lines
    assert pmt_lines['1000'] == (0.0, 115.0), pmt_lines
# Partial allocation, over-allocation, wrong-kind and draft refusals.
post_action('accounting.ar.create', {
    'invoice_no': 'AR-PART', 'customer_name': 'Partial Co',
    'invoice_date': '2026-06-12', 'subtotal': '100.00',
})
with app.app_context():
    part_inv_id = AR.query.filter_by(invoice_no='AR-PART').one().id
post_action('accounting.ar.post', {'invoice_id': str(part_inv_id)})
post_action('accounting.payment.create', {
    'payment_no': 'RCPT-PART', 'kind': 'ar', 'partner_name': 'Partial Co',
    'payment_date': '2026-06-13', 'amount': '150.00', 'method': 'bank',
})
with app.app_context():
    part_pay_id = Payment.query.filter_by(payment_no='RCPT-PART').one().id
    alloc_before = Alloc.query.count()
# Allocate 40: partially paid, 60 outstanding, 110 payment unallocated.
post_action('accounting.payment.allocate', {
    'payment_id': str(part_pay_id), 'kind': 'ar',
    'invoice_id': str(part_inv_id), 'amount': '40.00',
})
with app.app_context():
    inv = db.session.get(AR, part_inv_id)
    assert float(inv.paid_amount) == 40.0 and inv.status == 'partially_paid'
    # Over-allocation against outstanding (60) is refused by connector + Bend.
    try:
        domain_call('domain.finance', 'command', 'accounting.payment.allocate',
                    {'actor': None, 'session': {}}, {
            'payment_id': part_pay_id, 'kind': 'ar',
            'invoice_id': part_inv_id, 'amount': '70.00'})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'exceeds' in str(exc).lower(), exc
    else:
        raise AssertionError('over-allocation accepted')
    # Wrong ledger kind is refused.
    try:
        domain_call('domain.finance', 'command', 'accounting.payment.allocate',
                    {'actor': None, 'session': {}}, {
            'payment_id': part_pay_id, 'kind': 'ap', 'bill_id': 1,
            'amount': '10.00'})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'kind' in str(exc).lower(), exc
    else:
        raise AssertionError('wrong-kind allocation accepted')
    # Duplicate payment number is refused.
    try:
        domain_call('domain.finance', 'command', 'accounting.payment.create',
                    {'actor': None, 'session': {}}, {
            'payment_no': 'RCPT-PART', 'kind': 'ar', 'partner_name': 'Partial Co',
            'payment_date': '2026-06-14', 'amount': '5.00'})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'already exists' in str(exc).lower(), exc
    else:
        raise AssertionError('duplicate payment accepted')
    assert Alloc.query.count() == alloc_before + 1
# Allocate the remaining 60: invoice becomes paid; 50 stays as customer deposit.
post_action('accounting.payment.allocate', {
    'payment_id': str(part_pay_id), 'kind': 'ar',
    'invoice_id': str(part_inv_id), 'amount': '60.00',
})
with app.app_context():
    inv = db.session.get(AR, part_inv_id)
    assert inv.status == 'paid' and float(inv.paid_amount) == 100.0
    deposits = domain_call('domain.finance', 'query', 'accounting.deposits',
                           {'actor': None, 'session': {}}, {})
    assert deposits['total'] == '50.00', deposits
print('OK AR/AP payment allocation lifecycle, over-allocation and wrong-kind refusal')

# 5) Aging / statement
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    today = date.today()
    def add_ar(number, due_days, customer='Aging Co', total=100, status='posted'):
        row = AR(invoice_no=number, customer_name=customer,
                 invoice_date=today - timedelta(days=max(due_days, 0) + 10),
                 due_date=today - timedelta(days=due_days),
                 subtotal=total, tax_amount=0, total_amount=total,
                 paid_amount=0, status=status)
        db.session.add(row)
        return row
    add_ar('AR-AGE-90', 120)
    add_ar('AR-AGE-45', 45)
    add_ar('AR-AGE-15', 15)
    add_ar('AR-AGE-CUR', -5)
    add_ar('AR-AGE-DRAFT', 120, status='draft')
    inv2 = AR(invoice_no='AR-200', customer_name='Acme Corp',
              invoice_date=date(2026, 1, 1), due_date=date(2026, 1, 15),
              subtotal=100, tax_amount=0, total_amount=100, paid_amount=0,
              status='posted')
    db.session.add(inv2)
    ap2 = AP(bill_no='AP-AGE-45', supplier_name='Aging Supplier',
             bill_date=today - timedelta(days=55),
             due_date=today - timedelta(days=45), subtotal=50,
             tax_amount=0, total_amount=50, paid_amount=0, status='posted')
    db.session.add(ap2)
    db.session.commit()
    aging = domain_call('domain.finance', 'query', 'accounting.ar_aging', ctx, {})
    rows = {r['number']: r for r in aging['rows']}
    assert rows['AR-AGE-90']['bucket'] == '90_plus' and rows['AR-AGE-90']['days_overdue'] >= 120
    assert rows['AR-AGE-45']['bucket'] == '31_60'
    assert rows['AR-AGE-15']['bucket'] == '1_30'
    assert rows['AR-AGE-CUR']['bucket'] == 'current'
    assert 'AR-AGE-DRAFT' not in rows
    assert rows['AR-200']['bucket'] == '90_plus'
    assert aging['buckets']['current'] == '100.00'
    assert aging['buckets']['1_30'] == '100.00'
    assert aging['buckets']['31_60'] == '100.00'
    assert aging['buckets']['90_plus'] == '200.00'
    assert aging['buckets']['total'] == '500.00'
    ap_aging = domain_call('domain.finance', 'query', 'accounting.ap_aging', ctx, {})
    ap_rows = {r['number']: r for r in ap_aging['rows']}
    assert ap_rows['AP-AGE-45']['bucket'] == '31_60'
    assert ap_aging['buckets']['31_60'] == '50.00'
    summary = domain_call('domain.finance', 'query', 'accounting.ar_aging_summary', ctx, {})
    assert summary['total'] == '500.00' and summary['31_60'] == '100.00'
    stmt = domain_call('domain.finance', 'query', 'accounting.statement', ctx,
                       {'kind': 'ar', 'partner_name': 'Acme'})
    assert any(r['number'] == 'AR-100' for r in stmt['rows'])
    assert any(r['number'] == 'AR-200' for r in stmt['rows'])
print('OK aging buckets, draft exclusion, AP aging and statement')

# 6) Reversal
with app.app_context():
    j = Journal.query.filter_by(memo='Test balanced entry').one()
    jid = j.id
    ctx = {'actor': None, 'session': {}}
    before_tb = domain_call('domain.finance', 'query', 'accounting.trial_balance', ctx, {})
    before = {r['code']: r['balance'] for r in before_tb['rows']}
post_action('accounting.journal.reverse', {'entry_id': str(jid), 'reason': 'test reversal'})
with app.app_context():
    orig = db.session.get(Journal, jid)
    assert orig.status == 'reversed', orig.status
    assert orig.void_reason == 'test reversal'
    rev = Journal.query.filter_by(reversal_of_id=jid).one()
    assert rev.status == 'posted'
    assert float(rev.total_debit) == float(orig.total_debit)
    rev_lines = Line.query.filter_by(entry_id=rev.id).all()
    # debits/credits swapped
    orig_lines = Line.query.filter_by(entry_id=jid).all()
    assert sum(float(l.debit) for l in rev_lines) == sum(float(l.credit) for l in orig_lines)
    after_tb = domain_call('domain.finance', 'query', 'accounting.trial_balance', ctx, {})
    after = {r['code']: r['balance'] for r in after_tb['rows']}
    # The original + its reversal must cancel in every account, so the ledger
    # returns to what it would be without the original 150.00 entry.
    assert float(after['1000']) == float(before['1000']) - 150.0, (before, after)
    assert float(after['4000']) == float(before['4000']) + 150.0, (before, after)
    pair = Line.query.filter(Line.entry_id.in_([jid, rev.id])).all()
    by_account = {}
    for line in pair:
        by_account[line.account_id] = (by_account.get(line.account_id, 0.0)
                                       + float(line.debit) - float(line.credit))
    assert all(abs(net) < 0.001 for net in by_account.values()), by_account
    # Reversing a non-posted entry (already reversed original) is refused.
    try:
        domain_call('domain.finance', 'command', 'accounting.journal.reverse',
                    ctx, {'entry_id': jid})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        assert 'posted' in str(exc).lower() or 'already been reversed' in str(exc).lower(), exc
    else:
        raise AssertionError('reversed entry reversed again')
    AuditLog = get_model('AuditLog')
    assert AuditLog.query.filter_by(table_name='journal_entries', record_id=jid,
                                    action='REVERSE').count() == 1
print('OK reversal keeps ledger net zero and records audit')

# 7) Multi-currency revaluation (sequential, not double counted)
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    domain_call('domain.finance', 'command', 'accounting.journal.post', ctx, {
        'entry_date': '2026-06-20', 'memo': 'EUR receipt',
        'currency_id': eur.id, 'exchange_rate': '1.0',
        'lines': [
            {'account_id': cash.id, 'debit': '100.00', 'credit': '0', 'amount_currency': '100.00'},
            {'account_id': revenue.id, 'debit': '0', 'credit': '100.00', 'amount_currency': '100.00'},
        ],
    })
    db.session.commit()
    res = domain_call('domain.finance', 'command', 'accounting.revaluation.run', ctx, {
        'account_id': cash.id, 'gain_loss_account_id': fx_account.id,
        'new_rate': '1.2', 'entry_date': '2026-06-30',
    })
    db.session.commit()
    assert res['status'] == 'posted', res
    assert res['difference'] == '20.00', res
    assert res['foreign_balance'] == '100.00', res
    reval = db.session.get(Journal, res['entry_id'])
    assert reval.status == 'posted'
    assert float(reval.total_debit) == float(reval.total_credit) == 20.0
    rev_lines = Line.query.filter_by(entry_id=reval.id).all()
    by_acc = {l.account_id: (float(l.debit), float(l.credit)) for l in rev_lines}
    assert by_acc[cash.id] == (20.0, 0.0), by_acc
    assert by_acc[fx_account.id] == (0.0, 20.0), by_acc
    # A second revaluation to 1.3 must post only the incremental 10.00.
    res2 = domain_call('domain.finance', 'command', 'accounting.revaluation.run', ctx, {
        'account_id': cash.id, 'gain_loss_account_id': fx_account.id,
        'new_rate': '1.3', 'entry_date': '2026-06-30',
    })
    db.session.commit()
    assert res2['status'] == 'posted' and res2['difference'] == '10.00', res2
    # Re-running at the same rate is a no-op.
    res3 = domain_call('domain.finance', 'command', 'accounting.revaluation.run', ctx, {
        'account_id': cash.id, 'gain_loss_account_id': fx_account.id,
        'new_rate': '1.3', 'entry_date': '2026-06-30',
    })
    db.session.commit()
    assert res3['status'] == 'no_change' and res3['difference'] == '0.00', res3
print('OK multi-currency revaluation is incremental and idempotent')

# 8) Trial balance / P&L / Balance sheet reconcile
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    tb = domain_call('domain.finance', 'query', 'accounting.trial_balance', ctx, {})
    assert tb['balanced'] is True, tb
    assert float(tb['total_debit']) == float(tb['total_credit'])
    assert float(tb['total_debit']) > 0 and len(tb['rows']) > 0
    tb_sum = domain_call('domain.finance', 'query', 'accounting.trial_balance_summary', ctx, {})
    assert tb_sum['status'] == 'Balanced'
    assert tb_sum['total_debit'] == tb['total_debit']
    assert tb_sum['total_credit'] == tb['total_credit']
    assert tb_sum['difference'] == '0.00'
    # Date range filters exclude entries outside the range.
    limited = domain_call('domain.finance', 'query', 'accounting.trial_balance', ctx,
                          {'start_date': '2026-06-01', 'end_date': '2026-06-30'})
    assert limited['balanced'] is True and limited['rows']
    # P&L values reconcile with trial balance income/expense balances.
    pnl = domain_call('domain.finance', 'query', 'accounting.pnl', ctx, {})
    assert pnl['balanced'] is True
    income_bal = sum(float(r['balance']) for r in tb['rows']
                     if r['account_type'] == 'income')
    expense_bal = sum(float(r['balance']) for r in tb['rows']
                      if r['account_type'] == 'expense')
    assert abs(float(pnl['total_income']) - (-income_bal)) < 0.01, (pnl, income_bal)
    assert abs(float(pnl['total_expense']) - expense_bal) < 0.01, (pnl, expense_bal)
    assert abs(float(pnl['net_income'])
               - (float(pnl['total_income']) - float(pnl['total_expense']))) < 0.01
    pnl_sum = domain_call('domain.finance', 'query', 'accounting.pnl_summary', ctx, {})
    assert pnl_sum['net_income'] == pnl['net_income']
    bs = domain_call('domain.finance', 'query', 'accounting.balance_sheet', ctx, {})
    assert bs['balanced'] is True, bs
    assert abs(float(bs['total_assets'])
               - (float(bs['total_liabilities']) + float(bs['total_equity']))) < 0.01
    assert abs(float(bs['total_equity'])
               - (sum(float(r['balance']) * -1 for r in tb['rows']
                      if r['account_type'] == 'equity')
                  + float(bs['net_income']))) < 0.01
    bs_sum = domain_call('domain.finance', 'query', 'accounting.balance_sheet_summary', ctx, {})
    assert bs_sum['status'] == 'Balanced'
    assert bs_sum['total_assets'] == bs['total_assets']
print('OK trial balance / P&L / balance sheet reconcile with exact totals')

# 9) Warehouse demo: sale/purchase posting to GL via generic service
# Run a mini warehouse-like flow using the same accounting service (reusable).
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    # Simulate a purchase (expense/cash) and a sale (cash/revenue) posting.
    domain_call('domain.finance', 'command', 'accounting.journal.post', ctx, {
        'entry_date': '2026-07-01', 'memo': 'Warehouse purchase PO-1',
        'debit_account_id': expense.id, 'credit_account_id': cash.id, 'amount': '75.00',
        'source_type': 'purchase_order', 'source_id': 1,
    })
    domain_call('domain.finance', 'command', 'accounting.journal.post', ctx, {
        'entry_date': '2026-07-02', 'memo': 'Warehouse sale SO-1',
        'debit_account_id': cash.id, 'credit_account_id': revenue.id, 'amount': '120.00',
        'source_type': 'sales_order', 'source_id': 1,
    })
    db.session.commit()
    purchase_je = Journal.query.filter_by(memo='Warehouse purchase PO-1').one()
    sale_je = Journal.query.filter_by(memo='Warehouse sale SO-1').one()
    assert purchase_je.status == 'posted'
    assert sale_je.status == 'posted'
    assert float(purchase_je.total_debit) == 75.0
    assert float(sale_je.total_debit) == 120.0
print('OK warehouse/ERP sale+purchase posting to GL')

# 10) Chart of accounts hierarchy, cycle refusal and CoA tree
with app.app_context():
    revenue_id = revenue.id
    ar_id = ar.id
    cash_id = cash.id
    expense_id = expense.id
    fx_account_id = fx_account.id
    tax_payable_id = tax_payable.id
post_action('accounting.account.create', {
    'code': '4100', 'name': 'Sales Revenue', 'account_type': 'income',
    'parent_id': str(revenue_id), 'is_active': '1',
})
with app.app_context():
    child = Account.query.filter_by(code='4100').one()
    assert child.parent_id == revenue_id
    child_id = child.id
# Cycle: setting 4000's parent to its child 4100 must be refused
r = client.post('/q/accounting.core/action/accounting.account.update', data={
    'account_id': str(revenue_id), 'code': '4000', 'name': 'Revenue',
    'account_type': 'income', 'parent_id': str(child_id), 'is_active': '1',
}, follow_redirects=False)
assert r.status_code != 302, r.status_code
with app.app_context():
    assert db.session.get(Account, revenue_id).parent_id is None
    tree = domain_call('domain.finance', 'query', 'accounting.coa_tree',
                       {'actor': None, 'session': {}}, {})
    rows = {row['code']: row for row in tree['rows']}
    assert rows['4100']['depth'] == 1
    assert rows['4100']['has_children'] is False
    assert rows['4000']['has_children'] is True
    filtered = domain_call('domain.finance', 'query', 'accounting.coa_tree',
                           {'actor': None, 'session': {}}, {'q': 'Sales Revenue'})
    assert {row['code'] for row in filtered['rows']} == {'4100'}
accounts_html = client.get('/q/accounting.core/accounts').get_data(as_text=True)
assert 'Sales Revenue' in accounts_html
print('OK account hierarchy, cycle refusal and CoA tree')

# 11) Fiscal period validation and overlap refusal
r = client.post('/q/accounting.core/action/accounting.period.create', data={
    'name': 'OVERLAP', 'year_name': '2026', 'start_date': '2026-06-01',
    'end_date': '2026-12-31',
}, follow_redirects=False)
assert r.status_code != 302
with app.app_context():
    assert Period.query.filter_by(name='OVERLAP').count() == 0
    ctx = {'actor': None, 'session': {}}
    try:
        domain_call('domain.finance', 'command', 'accounting.period.create', ctx, {
            'name': 'BAD', 'year_name': '2027', 'start_date': '2027-12-31',
            'end_date': '2027-01-01'})
    except WorkflowError as exc:
        db.session.rollback()
        assert 'end date' in str(exc).lower(), exc
    else:
        raise AssertionError('reversed period accepted')
print('OK fiscal period overlap and date validation')

# 12) Tax codes: exclusive/inclusive calculation and rounding
post_action('accounting.tax.create', {
    'code': 'VAT15', 'name': 'VAT 15%', 'rate': '15', 'tax_type': 'exclusive',
    'rounding_mode': 'half_up', 'account_id': str(tax_payable_id),
})
post_action('accounting.tax.create', {
    'code': 'VAT15INC', 'name': 'VAT 15% inclusive', 'rate': '15',
    'tax_type': 'inclusive', 'rounding_mode': 'half_up',
    'account_id': str(tax_payable_id),
})
post_action('accounting.tax.create', {
    'code': 'ROUND75', 'name': 'Round 7.5%', 'rate': '7.5',
    'tax_type': 'exclusive', 'rounding_mode': 'half_up',
})
with app.app_context():
    vat = Tax.query.filter_by(code='VAT15').one()
    vat_inc = Tax.query.filter_by(code='VAT15INC').one()
    round_tax = Tax.query.filter_by(code='ROUND75').one()
    vat_id, vat_inc_id, round_tax_id = vat.id, vat_inc.id, round_tax.id
    ctx = {'actor': None, 'session': {}}
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '200.00', 'tax_code_id': vat_id})
    assert res['tax'] == '30.00' and res['total'] == '230.00', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '115.00', 'tax_code_id': vat_inc_id})
    assert res['net'] == '100.00' and res['tax'] == '15.00', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.33', 'tax_code_id': round_tax_id})
    assert res['tax'] == '0.02', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.34', 'tax_code_id': round_tax_id})
    assert res['tax'] == '0.03', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.34', 'rate': '7.5', 'tax_type': 'exclusive',
                       'rounding_mode': 'down'})
    assert res['tax'] == '0.02', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.60', 'rate': '7.5', 'tax_type': 'exclusive',
                       'rounding_mode': 'half_even'})
    assert res['tax'] == '0.04', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.60', 'rate': '7.5', 'tax_type': 'exclusive',
                       'rounding_mode': 'half_up'})
    assert res['tax'] == '0.05', res
    res = domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx,
                      {'amount': '0.33', 'rate': '7.5', 'tax_type': 'exclusive',
                       'rounding_mode': 'up'})
    assert res['tax'] == '0.03', res
    for bad in (
            {'amount': '100', 'rate': '150', 'tax_type': 'exclusive'},
            {'amount': '100', 'rate': '15', 'tax_type': 'bogus'},
            {'amount': '100', 'rate': '15', 'tax_type': 'exclusive',
             'rounding_mode': 'bogus'}):
        try:
            domain_call('domain.finance', 'query', 'accounting.tax.calculate', ctx, bad)
        except WorkflowError as exc:
            assert 'tax' in str(exc).lower() or 'round' in str(exc).lower(), exc
        else:
            raise AssertionError(f'invalid tax calc accepted: {bad}')
# Tax create with a rate above 100 is refused through the QF action.
r = client.post('/q/accounting.core/action/accounting.tax.create', data={
    'code': 'BADRATE', 'name': 'Bad rate', 'rate': '150', 'tax_type': 'exclusive',
    'rounding_mode': 'half_up',
}, follow_redirects=False)
assert r.status_code != 500
with app.app_context():
    assert Tax.query.filter_by(code='BADRATE').count() == 0
print('OK tax calculation, inclusive/exclusive, all rounding modes and bounds')

# 13) AR invoice from lines: tax rules applied and stored
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    res = domain_call('domain.finance', 'command', 'accounting.ar.create', ctx, {
        'invoice_no': 'AR-LINES', 'customer_name': 'Lines Corp',
        'invoice_date': '2026-06-18', 'due_date': '2026-07-18',
        'lines': [
            {'description': 'Widget', 'quantity': 2, 'unit_price': '50.00',
             'tax_code_id': vat_id},
            {'description': 'Service', 'quantity': 1, 'unit_price': '115.00',
             'tax_code_id': vat_inc_id},
        ],
    })
    db.session.commit()
    inv = AR.query.filter_by(invoice_no='AR-LINES').one()
    assert float(inv.subtotal) == 200.0, inv.subtotal
    assert float(inv.tax_amount) == 30.0, inv.tax_amount
    assert float(inv.total_amount) == 230.0, inv.total_amount
    assert len(inv.lines) == 2
    assert all(float(line.line_total) > 0 for line in inv.lines)
    line_inv_id = inv.id
    assert str(res['total_amount']) == '230.00'
r = client.post('/q/accounting.core/action/accounting.ar.post',
                data={'invoice_id': str(line_inv_id)}, follow_redirects=False)
assert r.status_code == 302
with app.app_context():
    inv = db.session.get(AR, line_inv_id)
    assert inv.status == 'posted' and inv.journal_entry_id
# A tax code's configured GL account is used on posting.
post_action('accounting.account.create', {
    'code': '2250', 'name': 'VAT Clearing', 'account_type': 'liability',
    'is_active': '1',
})
with app.app_context():
    tax_acc_id = Account.query.filter_by(code='2250').one().id
post_action('accounting.tax.create', {
    'code': 'VATCUSTOM', 'name': 'VAT 10% custom account', 'rate': '10',
    'tax_type': 'exclusive', 'rounding_mode': 'half_up',
    'account_id': str(tax_acc_id),
})
with app.app_context():
    custom_tax_id = Tax.query.filter_by(code='VATCUSTOM').one().id
post_action('accounting.ar.create', {
    'invoice_no': 'AR-TAXACC', 'customer_name': 'Tax Account Co',
    'invoice_date': '2026-06-18', 'due_date': '2026-07-18',
    'subtotal': '100.00', 'tax_code_id': str(custom_tax_id),
})
with app.app_context():
    taxacc_inv = AR.query.filter_by(invoice_no='AR-TAXACC').one()
    assert float(taxacc_inv.total_amount) == 110.0
    taxacc_id = taxacc_inv.id
post_action('accounting.ar.post', {'invoice_id': str(taxacc_id)})
with app.app_context():
    taxacc_inv = db.session.get(AR, taxacc_id)
    entry = db.session.get(Journal, taxacc_inv.journal_entry_id)
    entries = {db.session.get(Account, l.account_id).code:
               (float(l.debit), float(l.credit))
               for l in Line.query.filter_by(entry_id=entry.id).all()}
    assert entries['2250'] == (0.0, 10.0), entries
    assert entries['4000'] == (0.0, 100.0), entries
    assert entries['1100'] == (110.0, 0.0), entries
# Conflicting explicit total with a tax code is refused.
with app.app_context():
    try:
        domain_call('domain.finance', 'command', 'accounting.ar.create',
                    {'actor': None, 'session': {}}, {
            'invoice_no': 'AR-BADTOTAL', 'customer_name': 'Bad Total',
            'invoice_date': '2026-06-18', 'subtotal': '100.00',
            'tax_code_id': vat_id, 'total_amount': '999.00'})
    except WorkflowError as exc:
        assert 'total amount' in str(exc).lower(), exc
    else:
        raise AssertionError('conflicting explicit total accepted')
    assert AR.query.filter_by(invoice_no='AR-BADTOTAL').count() == 0
print('OK AR invoice from taxed lines and tax-account/conflicting-total handling')

# 14) Posting rules by document type/event, currency lookup and conversion
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    post_action('accounting.exchange_rate.create', {
        'from_currency_id': str(eur.id), 'to_currency_id': str(usd.id),
        'rate': '1.25', 'effective_date': '2026-01-01',
    })
    conv = domain_call('domain.finance', 'query', 'accounting.fx.convert', ctx,
                       {'amount': '100.00', 'from_currency_id': eur.id,
                        'to_currency_id': usd.id, 'date': '2026-06-01'})
    assert conv['converted'] == '125.00' and conv['rate'] == '1.25', conv
    post_action('accounting.posting_rule.create', {
        'document_type': 'custom_sale', 'event': 'post', 'name': 'Custom sale',
        'debit_account_id': str(ar_id), 'credit_account_id': str(revenue_id),
        'tax_account_id': str(tax_payable_id),
    })
    res = domain_call('domain.finance', 'command', 'accounting.document.post', ctx, {
        'document_type': 'custom_sale', 'event': 'post', 'amount': '100.00',
        'tax_code_id': vat_id, 'entry_date': '2026-06-19',
        'source_type': 'sales_order', 'source_id': 77, 'memo': 'Rule sale',
    })
    assert res['subtotal'] == '100.00' and res['tax_amount'] == '15.00'
    assert res['total_amount'] == '115.00' and res['base_total'] == '115.00'
    entry = db.session.get(Journal, res['entry_id'])
    assert entry.status == 'posted' and entry.total_debit == entry.total_credit
    assert entry.approval_status == 'approved'
    # EUR invoice converts to base using the effective exchange rate.
    inv_res = domain_call('domain.finance', 'command', 'accounting.ar.create', ctx, {
        'invoice_no': 'AR-EUR', 'customer_name': 'Euro Client',
        'invoice_date': '2026-06-20', 'subtotal': '100.00',
        'currency_id': eur.id,
    })
    inv = db.session.get(AR, inv_res['invoice_id'])
    assert float(inv.exchange_rate) == 1.25
    posted = domain_call('domain.finance', 'command', 'accounting.ar.post', ctx,
                         {'invoice_id': inv.id})
    je = db.session.get(Journal, posted['journal_entry_id'])
    assert float(je.total_debit) == 125.0 and float(je.total_credit) == 125.0
    # total_amount-only with a tax code reverse-solves tax (no double tax).
    doc_total = domain_call('domain.finance', 'command', 'accounting.document.post', ctx, {
        'document_type': 'sale', 'total_amount': '115.00', 'tax_code_id': vat_id,
        'entry_date': '2026-06-20', 'source_type': 'sale_total_only',
        'source_id': 901, 'memo': 'Total-only sale',
    })
    assert doc_total['subtotal'] == '100.00' and doc_total['tax_amount'] == '15.00'
    assert doc_total['total_amount'] == '115.00', doc_total
    # Negative tax and inconsistent totals are refused.
    for bad_payload, fragment in (
            ({'document_type': 'sale', 'amount': '100.00',
              'tax_amount': '-20.00', 'entry_date': '2026-06-20'}, 'negative'),
            ({'document_type': 'sale', 'subtotal': '100.00',
              'tax_amount': '15.00', 'total_amount': '100.00',
              'entry_date': '2026-06-20'}, 'total amount')):
        try:
            domain_call('domain.finance', 'command', 'accounting.document.post',
                        ctx, bad_payload)
            db.session.commit()
        except WorkflowError as exc:
            assert fragment in str(exc).lower(), (fragment, exc)
        else:
            raise AssertionError(f'bad document accepted: {bad_payload}')
    # Effective-date selection, inverse lookup and missing-rate refusal.
    post_action('accounting.exchange_rate.create', {
        'from_currency_id': str(eur.id), 'to_currency_id': str(usd.id),
        'rate': '1.10', 'effective_date': '2025-01-01',
    })
    post_action('accounting.exchange_rate.create', {
        'from_currency_id': str(eur.id), 'to_currency_id': str(usd.id),
        'rate': '1.40', 'effective_date': '2026-07-01',
    })
    conv_early = domain_call('domain.finance', 'query', 'accounting.fx.convert', ctx,
                             {'amount': '100.00', 'from_currency_id': eur.id,
                              'to_currency_id': usd.id, 'date': '2025-06-01'})
    assert conv_early['converted'] == '110.00' and conv_early['rate'] == '1.1', conv_early
    conv_late = domain_call('domain.finance', 'query', 'accounting.fx.convert', ctx,
                            {'amount': '100.00', 'from_currency_id': eur.id,
                             'to_currency_id': usd.id, 'date': '2026-08-01'})
    assert conv_late['converted'] == '140.00', conv_late
    inverse = domain_call('domain.finance', 'query', 'accounting.fx.convert', ctx,
                          {'amount': '140.00', 'from_currency_id': usd.id,
                           'to_currency_id': eur.id, 'date': '2026-08-01'})
    assert inverse['converted'] == '100.00', inverse
    try:
        domain_call('domain.finance', 'query', 'accounting.fx.convert', ctx,
                    {'amount': '100.00', 'from_currency_id': eur.id,
                     'to_currency_id': usd.id, 'date': '2024-01-01'})
    except WorkflowError as exc:
        assert 'exchange rate' in str(exc).lower(), exc
    else:
        raise AssertionError('conversion without a rate accepted')
# Cost center dimension persists on journal lines and renders in details.
post_action('accounting.cost_center.create', {'code': 'OPS', 'name': 'Operations',
                                               'is_active': '1'})
with app.app_context():
    cc = get_model('CostCenters').query.filter_by(code='OPS').one()
    cc_id = cc.id
post_action('accounting.journal.post', {
    'entry_date': '2026-06-22', 'memo': 'Cost center entry',
    'debit_account_id': str(expense.id), 'credit_account_id': str(cash.id),
    'amount': '12.34', 'cost_center_id': str(cc_id),
})
with app.app_context():
    cc_entry = Journal.query.filter_by(memo='Cost center entry').one()
    cc_lines = Line.query.filter_by(entry_id=cc_entry.id).all()
    assert len(cc_lines) == 2 and all(l.cost_center_id == cc_id for l in cc_lines)
j_html = client.get('/q/accounting.core/journals').get_data(as_text=True)
assert 'Cost center entry' in j_html
print('OK posting rules, effective-dated FX, conversion and cost center dimensions')

# 15) Credit notes, partial/full application and deposits
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    cn = domain_call('domain.finance', 'command', 'accounting.credit_note.create', ctx, {
        'kind': 'ar', 'partner_name': 'Acme Corp', 'credit_date': '2026-06-25',
        'amount': '40.00',
    })
    assert cn['status'] == 'posted'
    cn_id = cn['credit_note_id']
with app.app_context():
    # create a fresh posted invoice to exercise credit note application
    ctx = {'actor': None, 'session': {}}
    inv_res = domain_call('domain.finance', 'command', 'accounting.ar.create', ctx, {
        'invoice_no': 'AR-CREDIT', 'customer_name': 'Credit Customer',
        'invoice_date': '2026-06-21', 'due_date': '2026-07-21',
        'subtotal': '100.00', 'tax_amount': '0', 'total_amount': '100.00',
    })
    domain_call('domain.finance', 'command', 'accounting.ar.post', ctx,
                {'invoice_id': inv_res['invoice_id']})
    db.session.commit()
    inv_id = inv_res['invoice_id']
    cn_res = domain_call('domain.finance', 'command', 'accounting.credit_note.create', ctx, {
        'kind': 'ar', 'credit_no': 'CN-CREDIT-1', 'partner_name': 'Credit Customer',
        'credit_date': '2026-06-25', 'amount': '100.00', 'invoice_id': inv_id,
        'apply_amount': '40.00',
    })
    db.session.commit()
    inv = db.session.get(AR, inv_id)
    credit = db.session.get(GlCreditNotes, cn_res['credit_note_id'])
    assert float(inv.credited_amount) == 40.0, inv.credited_amount
    assert inv.status == 'partially_paid', inv.status
    assert credit.status == 'partially_applied', credit.status
    assert float(credit.applied_amount) == 40.0
    domain_call('domain.finance', 'command', 'accounting.credit_note.apply', ctx, {
        'credit_note_id': credit.id, 'kind': 'ar',
        'invoice_id': inv_id, 'amount': '60.00',
    })
    db.session.commit()
    inv = db.session.get(AR, inv_id)
    credit = db.session.get(GlCreditNotes, credit.id)
    assert float(inv.credited_amount) == 100.0
    assert inv.status == 'paid', inv.status
    assert credit.status == 'applied', credit.status
    assert abs(float(inv.total_amount) - float(inv.paid_amount)
               - float(inv.credited_amount)) < 0.01
    # Unallocated AR receipt is a customer deposit
    dep = domain_call('domain.finance', 'command', 'accounting.payment.create', ctx, {
        'payment_no': 'RCPT-DEP', 'kind': 'ar', 'partner_name': 'Credit Customer',
        'payment_date': '2026-06-27', 'amount': '25.00', 'method': 'cash',
    })
    db.session.commit()
    deposits = domain_call('domain.finance', 'query', 'accounting.deposits', ctx, {})
    assert any(row['payment_no'] == 'RCPT-DEP' and row['unallocated'] == '25.00'
               for row in deposits['rows']), deposits
    assert deposits['total'] == '75.00', deposits
    # Both credit notes posted balanced GL entries.
    for credit_row in GlCreditNotes.query.all():
        assert credit_row.journal_entry_id is not None
        cj = db.session.get(Journal, credit_row.journal_entry_id)
        assert cj.status == 'posted' and cj.total_debit == cj.total_credit
    # Payment creation posted a balanced GL entry hitting cash and AR control.
    pay = db.session.get(Payment, dep['payment_id'])
    assert pay.journal_entry_id is not None
    pay_je = db.session.get(Journal, pay.journal_entry_id)
    assert pay_je.total_debit == pay_je.total_credit and pay_je.source_type == 'payment'
    pay_je_lines = Line.query.filter_by(entry_id=pay_je.id).all()
    assert any(db.session.get(Account, l.account_id).code == '1000'
               and float(l.debit) == 25.0 for l in pay_je_lines)
    assert any(db.session.get(Account, l.account_id).code == '1100'
               and float(l.credit) == 25.0 for l in pay_je_lines)
print('OK credit notes, partial/full application, deposits and payment GL posting')

# 16) Statements, partner balances and aging buckets
with app.app_context():
    ctx = {'actor': None, 'session': {}}
    stmt = domain_call('domain.finance', 'query', 'accounting.statement', ctx,
                       {'kind': 'ar', 'partner_name': 'Credit Customer'})
    numbers = {row['number'] for row in stmt['rows']}
    rows = {row['number']: row for row in stmt['rows']}
    assert 'AR-CREDIT' in numbers and 'CN-CREDIT-1' in numbers, numbers
    assert rows['AR-CREDIT']['debit'] == '100.00' and rows['AR-CREDIT']['credit'] == '0.00'
    assert rows['CN-CREDIT-1']['debit'] == '0.00' and rows['CN-CREDIT-1']['credit'] == '100.00'
    assert rows['AR-CREDIT']['balance'] == '100.00'
    assert rows['CN-CREDIT-1']['balance'] == '0.00'
    assert float(stmt['closing_balance']) == 0.0, stmt['closing_balance']
    ap_stmt = domain_call('domain.finance', 'query', 'accounting.statement', ctx,
                          {'kind': 'ap', 'partner_name': 'SupplyCo'})
    ap_numbers = {row['number'] for row in ap_stmt['rows']}
    assert 'AP-100' in ap_numbers and 'PMT-1' in ap_numbers, ap_numbers
    assert float(ap_stmt['closing_balance']) == 0.0, ap_stmt['closing_balance']
    balances = domain_call('domain.finance', 'query', 'accounting.partner_balances', ctx, {})
    partners = {row['partner']: row for row in balances['rows']}
    assert partners['Acme Corp']['receivable'] == '100.00', partners.get('Acme Corp')
    assert 'Partial Co' not in partners or partners['Partial Co']['receivable'] == '0.00', partners.get('Partial Co')
    assert partners['Aging Co']['receivable'] == '400.00', partners.get('Aging Co')
    assert partners['Aging Supplier']['payable'] == '50.00', partners.get('Aging Supplier')
    aging = domain_call('domain.finance', 'query', 'accounting.ar_aging', ctx, {})
    row = next(entry for entry in aging['rows'] if entry['number'] == 'AR-200')
    assert row['bucket'] == '90_plus' and row['days_overdue'] > 90, row
print('OK statements, partner balances and aging buckets')

# 17) Audit trail and permission gate
with app.app_context():
    AuditLog = get_model('AuditLog')
    assert AuditLog.query.filter_by(table_name='journal_entries').count() > 0
    assert AuditLog.query.filter_by(table_name='gl_accounts').count() > 0
    assert AuditLog.query.filter_by(table_name='fiscal_periods').count() > 0
    # Create a limited 'User' role account and prove posting is denied.
    from werkzeug.security import generate_password_hash
    Role = get_model('Role')
    User = get_model('User')
    user_role = Role.query.filter_by(name='User').first()
    if user_role is None:
        user_role = Role(name='User', permissions={'view_dashboard': True},
                         is_system_role=True)
        db.session.add(user_role)
        db.session.flush()
    restricted = User.query.filter_by(username='accounting_viewer').first()
    if restricted is None:
        restricted = User(username='accounting_viewer',
                          email='viewer@example.test',
                          password_hash=generate_password_hash('viewer123'),
                          first_name='Accounting', last_name='Viewer',
                          role_id=user_role.id, active=True)
        db.session.add(restricted)
    db.session.commit()
viewer = app.test_client()
assert viewer.post('/auth/login',
                   data={'username': 'accounting_viewer', 'password': 'viewer123'},
                   follow_redirects=False).status_code == 302
with app.app_context():
    before = Journal.query.count()
    audit_tables = {row[0] for row in db.session.query(AuditLog.table_name).distinct()}
    for expected_table in ('journal_entries', 'gl_accounts', 'fiscal_periods',
                           'ar_invoices', 'ap_bills', 'gl_payments',
                           'gl_credit_notes', 'gl_allocations', 'currencies',
                           'exchange_rates', 'tax_codes', 'cost_centers',
                           'posting_rules'):
        assert expected_table in audit_tables, (expected_table, audit_tables)
    assert AuditLog.query.filter(AuditLog.user_id.isnot(None)).count() > 0
    assert AuditLog.query.filter_by(table_name='journal_entries',
                                    action='POST').first().new_values
    refusal_before = AuditLog.query.count()
r = viewer.post('/q/accounting.core/action/accounting.journal.post', data={
    'entry_date': '2026-06-28', 'memo': 'Viewer should not post',
    'debit_account_id': str(cash_id), 'credit_account_id': str(revenue_id),
    'amount': '10.00',
}, follow_redirects=False)
assert r.status_code in (302, 403)
with app.app_context():
    assert Journal.query.count() == before
    assert AuditLog.query.count() == refusal_before
# Viewer cannot open accounting pages or read queries.
assert viewer.get('/q/accounting.core').status_code in (302, 403)
assert viewer.get('/q/accounting.core/reports').status_code in (302, 403)
assert viewer.get('/q/api/query/accounting.tax_calculate?amount=100&rate=5').status_code == 404
assert viewer.get('/q/api/query/accounting.tax.calculate?amount=100&rate=5').status_code in (403, 404)
# Viewer cannot create master data through page actions either.
for action_name, payload in [
    ('accounting.account.create', {'code': 'VIEWER', 'name': 'Viewer', 'account_type': 'asset'}),
    ('accounting.period.create', {'name': 'VIEWER', 'year_name': '2030',
                                  'start_date': '2030-01-01', 'end_date': '2030-12-31'}),
    ('accounting.tax.create', {'code': 'VIEWER', 'name': 'Viewer', 'rate': '5'}),
    ('accounting.currency.create', {'code': 'ZZZ', 'name': 'Viewer'}),
]:
    viewer.post(f'/q/accounting.core/action/{action_name}', data=payload,
                follow_redirects=False)
with app.app_context():
    assert Account.query.filter_by(code='VIEWER').count() == 0
    assert Period.query.filter_by(name='VIEWER').count() == 0
    assert Tax.query.filter_by(code='VIEWER').count() == 0
    assert Currency.query.filter_by(code='ZZZ').count() == 0
# Doctor can view finance reports but row links for restricted tabs are hidden.
doctor = app.test_client()
assert doctor.post('/auth/login', data={'username': 'doctor',
                                        'password': 'doctor123'},
                   follow_redirects=False).status_code == 302
accounts_html = doctor.get('/q/accounting.core/accounts')
assert accounts_html.status_code == 200
assert 'account_edit?account_id' not in accounts_html.get_data(as_text=True)
payments_html = doctor.get('/q/accounting.core/payments')
assert payments_html.status_code == 200
assert '/q/accounting.core/allocate?payment_id' not in payments_html.get_data(as_text=True)
credits_html = doctor.get('/q/accounting.core/credit_notes')
assert credits_html.status_code == 200
assert '/q/accounting.core/credit_apply?credit_note_id' not in credits_html.get_data(as_text=True)
print('OK audit trail and role permission gates')

# 18) Malformed input never 500s
with app.app_context():
    malformed_counts = {
        'accounts': Account.query.count(),
        'taxes': Tax.query.count(),
        'rates': Fx.query.count(),
        'allocations': Alloc.query.count(),
        'journals': Journal.query.count(),
    }
for path, payload in [
    ('/q/accounting.core/action/accounting.journal.post', {
        'entry_date': 'not-a-date', 'memo': 'Bad date',
        'debit_account_id': 'abc', 'credit_account_id': str(revenue_id),
        'amount': 'not-a-number'}),
    ('/q/accounting.core/action/accounting.account.create', {
        'code': 'BADTYPE', 'name': 'Bad', 'account_type': 'not-a-type'}),
    ('/q/accounting.core/action/accounting.exchange_rate.create', {
        'from_currency_id': str(eur.id), 'to_currency_id': str(usd.id),
        'rate': 'not-a-number', 'effective_date': 'bad-date'}),
    ('/q/accounting.core/action/accounting.exchange_rate.create', {
        'from_currency_id': 'abc', 'to_currency_id': str(usd.id),
        'rate': '1.2', 'effective_date': '2026-06-01'}),
    ('/q/accounting.core/action/accounting.payment.allocate', {
        'payment_id': 'abc', 'kind': 'ar', 'amount': '5.00'}),
    ('/q/accounting.core/action/accounting.journal.reverse', {
        'entry_id': 'abc'}),
    ('/q/accounting.core/action/accounting.period.close', {
        'period_id': 'abc'}),
    ('/q/accounting.core/action/accounting.credit_note.create', {
        'kind': 'bogus', 'partner_name': 'X', 'credit_date': '2026-06-01',
        'amount': '5.00'}),
    ('/q/accounting.core/action/accounting.revaluation.run', {
        'account_id': str(cash_id), 'gain_loss_account_id': str(fx_account_id),
        'new_rate': 'not-a-number', 'entry_date': '2026-06-30'}),
    ('/q/accounting.core/action/accounting.currency.create', {
        'code': 'BADCCY', 'name': 'Bad', 'decimal_places': 'abc'}),
    ('/q/accounting.core/action/accounting.tax.create', {
        'code': 'NANTAX', 'name': 'NaN', 'rate': 'NaN'}),
    ('/q/accounting.core/action/accounting.posting_rule.create', {
        'document_type': 'badrule', 'name': 'Bad rule',
        'debit_account_id': 'abc', 'credit_account_id': 'abc'}),
    ('/q/accounting.core/action/accounting.ar.create', {
        'invoice_no': '', 'customer_name': '', 'invoice_date': 'bad-date',
        'subtotal': 'abc'}),
]:
    r = client.post(path, data=payload, follow_redirects=True)
    assert r.status_code == 200, (path, r.status_code, r.get_data(as_text=True)[:300])
    body = r.get_data(as_text=True)
    assert 'Traceback' not in body, path
with app.app_context():
    assert Account.query.count() == malformed_counts['accounts']
    assert Tax.query.count() == malformed_counts['taxes']
    assert Fx.query.count() == malformed_counts['rates']
    assert Alloc.query.count() == malformed_counts['allocations']
    assert Journal.query.count() == malformed_counts['journals']
    assert Currency.query.filter_by(code='BADCCY').count() == 0
    assert Tax.query.filter_by(code='NANTAX').count() == 0
# Malformed query/filter params render a friendly empty state, not a 500 or
# redirect loop.
for url in [
    '/q/accounting.core/journal?entry_id=not-an-id',
    '/q/accounting.core/allocate?payment_id=abc',
    '/q/accounting.core/credit_apply?credit_note_id=abc',
    '/q/accounting.core/account_edit?account_id=abc',
    '/q/accounting.core/ar?invoice_id=abc',
    '/q/accounting.core/reports?start_date=bad',
    '/q/accounting.core/reports?end_date=bad',
    '/q/accounting.core/statement?kind=bogus',
]:
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    body = r.get_data(as_text=True)
    assert 'Traceback' not in body, url
assert 'No posted journal lines' in client.get(
    '/q/accounting.core/journal?entry_id=not-an-id').get_data(as_text=True)
# Huge numeric exponents and oversized IDs must fail closed or render a
# friendly empty state, never overflow into a 500.
for path in (
        '/q/accounting.core/journal?entry_id=999999999999999999999999',
        '/q/accounting.core/allocate?payment_id=999999999999999999999999',
        '/q/accounting.core/account_edit?account_id=999999999999999999999999',
        '/q/accounting.core/statement?kind=ar&partner_name=x'):
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code)
    assert 'Traceback' not in r.get_data(as_text=True), path
ctx_huge = client.get(
    '/q/api/query/accounting.context?invoice_id=999999999999999999999999')
assert ctx_huge.status_code == 200, ctx_huge.status_code
assert client.get(
    '/q/api/query/accounting.tax.calculate?amount=1e1000000&rate=5'
).status_code == 400
assert client.get(
    '/q/api/query/accounting.tax.calculate?tax_code_id=999999999999999999999999'
).status_code == 400
for path, payload in [
    ('/q/accounting.core/action/accounting.account.create', {
        'code': 'INFID', 'name': 'Inf id', 'account_type': 'asset',
        'parent_id': 'inf'}),
    ('/q/accounting.core/action/accounting.revaluation.run', {
        'account_id': str(cash_id), 'gain_loss_account_id': str(fx_account_id),
        'new_rate': 'inf', 'entry_date': '2026-06-30'}),
    ('/q/accounting.core/action/accounting.journal.post', {
        'entry_date': '2026-06-01', 'memo': 'Huge',
        'debit_account_id': str(cash_id), 'credit_account_id': str(revenue_id),
        'amount': '1e1000000'}),
    ('/q/accounting.core/action/accounting.ar.create', {
        'invoice_no': 'HUGE-1', 'customer_name': 'Huge',
        'invoice_date': '2026-06-01', 'subtotal': '1e1000000'}),
]:
    r = client.post(path, data=payload, follow_redirects=True)
    assert r.status_code == 200, (path, r.status_code)
    assert 'Traceback' not in r.get_data(as_text=True), path
with app.app_context():
    assert Account.query.filter_by(code='INFID').count() == 0
    assert Journal.query.filter_by(memo='Huge').count() == 0
    assert AR.query.filter_by(invoice_no='HUGE-1').count() == 0
# API query permission and malformed input handling (documented service names).
admin_api = client.get('/q/api/query/accounting.tax.calculate?amount=100&rate=15&tax_type=exclusive')
assert admin_api.status_code == 200 and admin_api.get_json()['tax'] == '15.00', admin_api.data
assert client.get('/q/api/query/accounting.tax.calculate?amount=bad&rate=15').status_code == 400
assert client.get('/q/api/query/accounting.fx.convert?amount=100&rate=1.2').status_code == 200
assert client.get('/q/api/query/accounting.tax_calculate?amount=100&rate=5').status_code == 404
assert client.get('/q/api/query/accounting.statement?kind=bogus').status_code == 400
print('OK malformed/huge accounting input never 500s and side effects are unchanged')

# 19) Overview renders populated data and meaningful drill-down details
journals_html = client.get('/q/accounting.core/journals').get_data(as_text=True)
assert 'Test balanced entry' in journals_html or 'Rule sale' in journals_html
assert 'Lines' in journals_html and 'Cost center' in journals_html
ar_html = client.get('/q/accounting.core/ar').get_data(as_text=True)
assert 'AR-100' in ar_html and 'AR-LINES' in ar_html
for needle in ('Customer', 'Subtotal', 'Tax', 'Total', 'Paid', 'Credited',
               'Outstanding', 'Invoice lines', 'Payments and credits',
               'RCPT-1', 'Widget', 'Service'):
    assert needle in ar_html, needle
ap_html = client.get('/q/accounting.core/ap').get_data(as_text=True)
assert 'AP-100' in ap_html and 'Payments and credits' in ap_html and 'PMT-1' in ap_html
assert 'Supplier' in ap_html and 'Outstanding' in ap_html
report_html = client.get('/q/accounting.core/reports').get_data(as_text=True)
assert 'Balanced' in report_html and 'total debit' in report_html
pnl_html = client.get('/q/accounting.core/pnl').get_data(as_text=True)
assert 'net income' in pnl_html and 'total income' in pnl_html
bs_html = client.get('/q/accounting.core/balance_sheet').get_data(as_text=True)
assert 'total assets' in bs_html and 'Balanced' in bs_html
aging_html = client.get('/q/accounting.core/ar_aging').get_data(as_text=True)
assert '90 plus' in aging_html and 'Total' in aging_html
assert '90+ days' in aging_html and 'Aging Co' in aging_html
empty_detail = client.get('/q/accounting.core/journal').get_data(as_text=True)
assert 'No posted journal lines' in empty_detail
assert 'Test balanced entry' not in empty_detail
ar_opts = client.get('/q/api/query/accounting.ar_invoice_options?q=Lines%20Corp')
assert ar_opts.status_code == 200 and any(
    'AR-LINES' in str(row.get('label', '')) for row in ar_opts.get_json())
ar_opts_num = client.get('/q/api/query/accounting.ar_invoice_options?q=AR-LINES')
assert any('AR-LINES' in str(row.get('label', ''))
           for row in ar_opts_num.get_json())
ap_opts = client.get('/q/api/query/accounting.ap_bill_options?q=Aging%20Supplier')
assert ap_opts.status_code == 200 and any(
    'AP-AGE-45' in str(row.get('label', '')) for row in ap_opts.get_json())
ap_aging_html = client.get('/q/accounting.core/ap_aging').get_data(as_text=True)
assert 'Aging Supplier' in ap_aging_html
stmt_html = client.get('/q/accounting.core/statement?kind=ar&partner_name=Credit%20Customer').get_data(as_text=True)
assert 'AR-CREDIT' in stmt_html and 'CN-CREDIT-1' in stmt_html
# Context bars, selected record forms and raw-ID hygiene.
journal_body = client.get('/q/accounting.core/journal?entry_id=1').get_data(as_text=True)
assert 'selection-context-bar' in journal_body
assert ' #' not in journal_body and 'partner_id' not in journal_body
with app.app_context():
    inv_id = AR.query.filter_by(invoice_no='AR-LINES').one().id
    pay_id = Payment.query.filter_by(payment_no='RCPT-1').one().id
    credit_id = GlCreditNotes.query.filter_by(credit_no='CN-CREDIT-1').one().id
ctx_api = client.get(f'/q/api/query/accounting.context?invoice_id={inv_id}')
assert ctx_api.status_code == 200 and ctx_api.get_json()['label'] == 'AR invoice'
assert ctx_api.get_json()['value'] == 'AR-LINES'
assert any(m['label'] == 'Outstanding' for m in ctx_api.get_json()['meta'])
ctx_pay = client.get(f'/q/api/query/accounting.context?payment_id={pay_id}').get_json()
assert ctx_pay['label'] == 'Payment' and 'RCPT-1' in ctx_pay['value']
ctx_credit = client.get(f'/q/api/query/accounting.context?credit_note_id={credit_id}').get_json()
assert ctx_credit['label'] == 'Credit note' and ctx_credit['value'] == 'CN-CREDIT-1'
ctx_account = client.get(f'/q/api/query/accounting.context?account_id={cash_id}').get_json()
assert ctx_account['label'] == 'Account' and 'Cash' in ctx_account['value']
account_edit_html = client.get(f'/q/accounting.core/account_edit?account_id={cash_id}').get_data(as_text=True)
assert 'selection-context-bar' in account_edit_html and f'name="account_id" value="{cash_id}"' in account_edit_html
allocate_html = client.get(f'/q/accounting.core/allocate?payment_id={pay_id}').get_data(as_text=True)
assert 'selection-context-bar' in allocate_html and f'name="payment_id" value="{pay_id}"' in allocate_html
credit_apply_html = client.get(f'/q/accounting.core/credit_apply?credit_note_id={credit_id}').get_data(as_text=True)
assert 'selection-context-bar' in credit_apply_html and f'name="credit_note_id" value="{credit_id}"' in credit_apply_html
credit_list_html = client.get('/q/accounting.core/credit_notes').get_data(as_text=True)
assert 'Applications' in credit_list_html and 'CN-CREDIT-1' in credit_list_html
deposits_html = client.get('/q/accounting.core/deposits').get_data(as_text=True)
assert 'RCPT-DEP' in deposits_html and 'RCPT-PART' in deposits_html
periods_html = client.get('/q/accounting.core/settings').get_data(as_text=True)
assert 'return confirm(' in periods_html
# No accounting list should fall back to a raw field dump expansion.
for tab in ('accounts', 'reports', 'pnl', 'balance_sheet', 'ar_aging',
            'ap_aging', 'statements', 'currencies', 'settings', 'taxes',
            'cost_centers', 'posting_rules', 'deposits'):
    body = client.get(f'/q/accounting.core/{tab}').get_data(as_text=True)
    assert 'data-details-toggle' not in body or tab in ('ar', 'ap', 'payments'), tab
print('OK accounting views, details, context bars and reports render populated data')

# 20) Seed profile 'accounting' creates an idempotent demo chart/periods/rules
seed_db = Path('/tmp/accounting-seed-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(seed_db) + suffix).unlink(missing_ok=True)
seed_env = {**os.environ, 'DATABASE_URL': f'sqlite:///{seed_db}',
            'QF_AUTO_MIGRATE': '0', 'QF_SEED_PROFILE': 'accounting', 'TZ': 'UTC'}
run_seed = subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
                          cwd=ROOT, env=seed_env, capture_output=True, text=True)
assert run_seed.returncode == 0, (run_seed.stdout, run_seed.stderr)
assert 'accounting:' in run_seed.stdout
import sqlite3
conn = sqlite3.connect(seed_db)
counts = {table: conn.execute(f'select count(*) from {table}').fetchone()[0]
          for table in ('currencies', 'fiscal_periods', 'gl_accounts', 'tax_codes',
                        'cost_centers', 'posting_rules', 'exchange_rates')}
assert counts == {'currencies': 2, 'fiscal_periods': 5, 'gl_accounts': 13,
                  'tax_codes': 2, 'cost_centers': 2, 'posting_rules': 8,
                  'exchange_rates': 1}, counts
assert conn.execute("select count(*) from currencies where code='USD' and is_base=1").fetchone()[0] == 1
assert conn.execute("select count(*) from currencies where code='EUR' and is_base=0").fetchone()[0] == 1
assert conn.execute("select count(*) from fiscal_periods where status='open'").fetchone()[0] == 4
assert conn.execute("select count(*) from fiscal_periods where name='FY2025' and status='closed'").fetchone()[0] == 1
assert conn.execute("select count(*) from tax_codes where code='VAT15' and tax_type='exclusive' and rate=15").fetchone()[0] == 1
assert conn.execute("select count(*) from tax_codes where code='VAT15INC' and tax_type='inclusive' and rate=15").fetchone()[0] == 1
rule_types = {row[0] for row in conn.execute("select document_type from posting_rules where event='post'")}
assert rule_types == {'sale', 'sales_order', 'sales_invoice', 'ar_invoice',
                      'purchase', 'purchase_order', 'purchase_bill', 'ap_bill'}, rule_types
rate = conn.execute("select rate, effective_date from exchange_rates where from_currency_id=(select id from currencies where code='EUR') and to_currency_id=(select id from currencies where code='USD')").fetchone()
assert float(rate[0]) == 1.2 and rate[1] == '2026-01-01', rate
conn.close()
# Re-running seed on the same DB must be idempotent and create nothing new.
run_seed2 = subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'seed'],
                           cwd=ROOT, env=seed_env, capture_output=True, text=True)
assert run_seed2.returncode == 0, (run_seed2.stdout, run_seed2.stderr)
assert "accounting: {'currencies': 0, 'periods': 0, 'accounts': 0" in run_seed2.stdout
conn = sqlite3.connect(seed_db)
counts2 = {table: conn.execute(f'select count(*) from {table}').fetchone()[0]
           for table in counts}
conn.close()
assert counts2 == counts, (counts, counts2)
# The seeded database boots the real accounting page with demo data.
probe = subprocess.run(
    [sys.executable, '-c', (
        "from app import app\n"
        "app.config['WTF_CSRF_ENABLED'] = False\n"
        "c = app.test_client()\n"
        "assert c.post('/auth/login', data={'username':'admin','password':'admin123'}, follow_redirects=False).status_code == 302\n"
        "r = c.get('/q/accounting.core')\n"
        "assert r.status_code == 200\n"
        "assert 'Cash' in c.get('/q/accounting.core/accounts').get_data(as_text=True)\n"
        "print('SEED PAGE OK')\n")],
    cwd=ROOT, env=seed_env, capture_output=True, text=True, timeout=120)
assert probe.returncode == 0, (probe.stdout, probe.stderr)
assert 'SEED PAGE OK' in probe.stdout
print('OK accounting seed profile is populated, exact and idempotent')

# 21) Bend law refusal proofs (when the binary is available)
from hms.services import qf_bend  # noqa: E402
assert qf_bend.check_law('journal_balanced_ok', [('u32', 100), ('u32', 100), ('u32', 2)])
assert not qf_bend.check_law('journal_balanced_ok', [('u32', 100), ('u32', 90), ('u32', 2)])
assert qf_bend.check_law('period_open_ok', [('u32', 0)])
assert not qf_bend.check_law('period_open_ok', [('u32', 1)])
assert qf_bend.check_law('period_close_ok', [('u32', 0), ('u32', 1)])
assert not qf_bend.check_law('period_close_ok', [('u32', 1), ('u32', 1)])
assert qf_bend.check_law('period_reopen_ok', [('u32', 1), ('u32', 0)])
assert not qf_bend.check_law('period_reopen_ok', [('u32', 0), ('u32', 0)])
assert qf_bend.check_law('allocation_ok', [('u32', 50), ('u32', 100)])
assert not qf_bend.check_law('allocation_ok', [('u32', 101), ('u32', 100)])
assert qf_bend.check_law('tax_bounds_ok', [('u32', 1000), ('u32', 150)])
assert not qf_bend.check_law('tax_bounds_ok', [('u32', 1000), ('u32', 1001)])
assert qf_bend.check_law('tax_ok', [('u32', 1000), ('u32', 1500), ('u32', 150)])
assert not qf_bend.check_law('tax_ok', [('u32', 1000), ('u32', 1500), ('u32', 151)])
assert qf_bend.check_law('fx_convert_ok', [('u32', 100), ('u32', 15000), ('u32', 150)])
assert not qf_bend.check_law('fx_convert_ok', [('u32', 100), ('u32', 15000), ('u32', 151)])
print('OK Bend accounting law checks')

# 10) Bend proof (if binary installed)
bend_path = qf_bend.bend_bin()
if bend_path:
    proof = subprocess.run([bend_path, 'PROOF.bend'], cwd=ROOT/'qf'/'bend',
                           capture_output=True, text=True, timeout=120,
                           env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
    assert proof.returncode == 0, (proof.stdout[-500:], proof.stderr[-500:])
    assert 'PROOF OK' in proof.stdout
    print('OK Bend accounting proof')
else:
    print('SKIP Bend binary not installed (Bend law checks unavailable)')

print('ACCOUNTING CORE: ALL PASS')
