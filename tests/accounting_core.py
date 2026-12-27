"""Accounting core (E1) end-to-end Qrokflow test.

Runs on an isolated SQLite database under ``/tmp`` and proves the generic
accounting kernel end to end through QF pages, page actions, QF services and
Bend laws:

* QF accounting page renders every tab/subtab and its widgets;
* chart of accounts (hierarchy/types), fiscal periods, currencies/rates, tax
  codes/rules, cost centres and dimensions;
* balanced journal posting, unbalanced/wrong-side refusal, reversal/void,
  period close/lock blocking backdated entries;
* AR/AP invoice, payment, deposit/credit and allocation lifecycles with aging
  and statement output;
* inclusive/exclusive tax calculation and explicit rounding;
* multi-currency conversion and basic FX revaluation;
* trial balance, P&L and balance sheet reconciliation against seeded data.

Run from the repo root::

    BEND_BIN=... .venv/bin/python tests/accounting_core.py
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path('/tmp/accounting-core-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ.setdefault('TZ', 'UTC')
ENV = dict(os.environ)
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services import qf_services  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.qf_permissions import command_permitted  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()


def login(username='admin', password='admin123'):
    return client.post('/auth/login',
                       data={'username': username, 'password': password},
                       follow_redirects=False)


assert login().status_code == 302
PAGE = '/q/accounting.core'


def post_action(action: str, data: dict | None = None, expect_error=False):
    response = client.post(f'{PAGE}/action/{action}', data=data or {},
                           follow_redirects=False)
    if expect_error:
        assert response.status_code in (200, 302), (
            action, response.status_code)
    else:
        assert response.status_code == 302, (
            action, response.status_code, response.get_data(as_text=True)[:400])
    return response


def cmd(name: str, data: dict | None = None):
    with app.test_request_context('/'):
        try:
            result = qf_services.run_command(
                name, {'actor': None, 'session': {}}, data or {})
            db.session.commit()
            return result
        except Exception:
            db.session.rollback()
            raise


def query(name: str, params: dict | None = None):
    with app.test_request_context('/'):
        return qf_services.run_query(
            name, {'actor': None, 'session': {}}, params or {})


def expect_error(function, needle: str | None = None):
    try:
        function()
    except Exception as exc:  # WorkflowError / PageError / ServiceError
        if needle:
            assert needle.lower() in str(exc).lower(), (needle, str(exc))
        return str(exc)
    raise AssertionError('expected the accounting operation to fail closed')


def account_id(code: str) -> int:
    with app.app_context():
        Accounts = get_model('AccountingAccounts')
        return Accounts.query.filter_by(code=code).one().id


def accounts_by_code() -> dict:
    with app.app_context():
        Accounts = get_model('AccountingAccounts')
        return {account.code: account.id for account in Accounts.query.all()}


SKIP = [
    '/overview', '/accounts', '/journals', '/periods', '/receivables',
    '/payables', '/payments', '/reports', '/reports/trial-balance',
    '/reports/pnl', '/reports/balance-sheet', '/reports/ar-aging',
    '/reports/ap-aging', '/reports/customer-statement',
    '/reports/supplier-statement', '/reports/fx-revaluation', '/setup',
    '/setup/tax-codes', '/setup/tax-rules', '/setup/currencies',
    '/setup/fx-rates', '/setup/cost-centres', '/setup/dimensions',
    '/journal-new', '/invoice-new', '/bill-new', '/payment-new',
    '/account-new', '/period-new', '/tax-code-new', '/tax-rule-new',
    '/currency-new', '/rate-new', '/cost-centre-new', '/dimension-new',
    '/account?account_id=9999', '/journal?entry_id=9999',
    '/invoice?invoice_id=9999', '/bill?bill_id=9999',
    '/payment?payment_id=9999',
]
for suffix in SKIP:
    response = client.get(PAGE + suffix)
    assert response.status_code == 200, (suffix, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, suffix
print(f'OK accounting page renders {len(SKIP) + 1} tabs/subtabs and forms')

# ---------------------------------------------------------------------------
# 1. Seed profile + master data (CoA hierarchy, periods, currencies, tax,
#    cost centres and dimensions) through QF page actions.
# ---------------------------------------------------------------------------
response = post_action('accounting.seed_demo')
assert '/q/accounting.core' in response.headers['Location']
dashboard = query('accounting.dashboard')
assert dashboard['accounts'] == 13 and dashboard['journals'] == 0, dashboard
assert dashboard['open_invoices'] == 0 and dashboard['open_bills'] == 0

# Chart of accounts: create a child account and refuse duplicates/unknown types.
post_action('accounting.account.create', {
    'code': '4100', 'name': 'Consulting income', 'account_type': 'income',
    'normal_balance': 'credit', 'parent_id': str(account_id('4000')),
    'currency_code': 'USD', 'is_active': '1'})
accounts = query('accounting.accounts')
by_code = {row['code']: row for row in accounts}
assert by_code['4100']['parent'] == 'Sales Revenue', by_code['4100']
assert by_code['4100']['type_label'] == 'Income · Credit', by_code['4100']
account_detail = query('accounting.account', {
    'account_id': by_code['4100']['account_id']})
assert account_detail['parent_label'].startswith('4000'), account_detail

expect_error(lambda: cmd('accounting.account.create', {
    'code': '4100', 'name': 'Duplicate', 'account_type': 'expense'}), 'exists')
expect_error(lambda: cmd('accounting.account.create', {
    'code': '9999', 'name': 'Bad type', 'account_type': 'bogus'}), 'Bend')
post_action('accounting.account.create', {
    'code': '2150', 'name': 'Accrued liabilities', 'account_type': 'liability',
    'normal_balance': 'credit', 'currency_code': 'USD', 'is_active': '1'})
# Browser form submits an empty parent select for a root account.
post_action('accounting.account.create', {
    'code': '1020', 'name': 'Petty cash', 'account_type': 'asset',
    'normal_balance': '', 'parent_id': '', 'currency_code': 'USD',
    'is_active': '1'})
petty = query('accounting.account', {
    'account_id': next(row for row in query('accounting.accounts')
                       if row['code'] == '1020')['account_id']})
assert petty['parent_id'] is None and petty['normal_balance'] == 'debit', petty
# Parent can be cleared on update, and self-parenting is refused.
cmd('accounting.account.update', {
    'account_id': by_code['4100']['account_id'], 'parent_id': ''})
assert query('accounting.account', {
    'account_id': by_code['4100']['account_id']})['parent_id'] is None
expect_error(lambda: cmd('accounting.account.update', {
    'account_id': by_code['4100']['account_id'],
    'parent_id': by_code['4100']['account_id']}), 'own parent')

# Fiscal periods: current year from the seed + an explicit next-year period.
periods = query('accounting.periods')
assert len(periods) == 1 and periods[0]['status'] == 'open', periods
post_action('accounting.period.create', {
    'name': 'FY2027', 'start_date': '2027-01-01',
    'end_date': '2027-12-31', 'status': 'open'})
expect_error(lambda: cmd('accounting.period.create', {
    'name': 'FY2027', 'start_date': '2027-01-01',
    'end_date': '2027-12-31', 'status': 'open'}), 'already exists')
expect_error(lambda: cmd('accounting.period.create', {
    'name': 'Bad period', 'start_date': '2026-12-31',
    'end_date': '2026-01-01', 'status': 'open'}), 'Bend')

# Currency + dated exchange rate (EUR = 1.25 USD from 2026-01-01).
post_action('accounting.currency.create', {
    'code': 'GBP', 'name': 'Pound Sterling', 'symbol': '£',
    'decimal_places': '2', 'is_active': '1'})
post_action('accounting.exchange_rate.set', {
    'currency_code': 'EUR', 'rate_date': '2026-01-01', 'rate': '1.25'})
rates = query('accounting.exchange_rates', {'currency_code': 'EUR'})
assert rates and rates[0]['currency_code'] == 'EUR', rates
assert abs(rates[0]['rate'] - 1.25) < 1e-9, rates

# Tax code + tax rule + cost centre + dimension.
post_action('accounting.tax_code.create', {
    'code': 'VAT10', 'name': 'VAT 10%', 'rate_percent': '10',
    'kind': 'exclusive', 'rounding': 'half_up',
    'account_id': str(account_id('2200')), 'is_active': '1'})
tax_codes = {row['code']: row for row in query('accounting.tax_codes')}
assert tax_codes['VAT10']['rate_percent'] == 10.0, tax_codes['VAT10']
post_action('accounting.tax_rule.create', {
    'name': 'Standard sales VAT', 'tax_code_id': tax_codes['VAT15']['tax_code_id'],
    'applies_to': 'sales', 'region': 'ET', 'priority': '1', 'is_active': '1'})
assert query('accounting.tax_rules')[0]['tax_code_label'] == 'VAT15'
post_action('accounting.cost_centre.create', {
    'code': 'CC-MAIN', 'name': 'Main operations', 'is_active': '1'})
post_action('accounting.cost_centre.create', {
    'code': 'CC-RETAIL', 'name': 'Retail outlet',
    'parent_id': str(query('accounting.cost_centres')[0]['cost_centre_id']),
    'is_active': '1'})
post_action('accounting.dimension.create', {
    'key': 'branch', 'name': 'Branch', 'dimension_type': 'text',
    'is_active': '1'})
assert len(query('accounting.cost_centres')) == 2
assert query('accounting.dimensions')[0]['key'] == 'branch'

# ---------------------------------------------------------------------------
# 2. Tax calculation: exclusive/inclusive and explicit rounding modes.
# ---------------------------------------------------------------------------
exclusive = query('accounting.tax.calculate', {'amount': 100, 'rate': 15})
assert exclusive['net_amount'] == 100 and exclusive['tax_amount'] == 15
assert exclusive['gross_amount'] == 115, exclusive
inclusive = query('accounting.tax.calculate', {
    'amount': 115, 'rate': 15, 'kind': 'inclusive'})
assert inclusive['net_amount'] == 100 and inclusive['tax_amount'] == 15, inclusive
half_up = query('accounting.tax.calculate', {
    'amount': 100.05, 'rate': 15, 'rounding': 'half_up'})
half_down = query('accounting.tax.calculate', {
    'amount': 100.05, 'rate': 15, 'rounding': 'down'})
assert half_up['tax_amount'] == 15.01, half_up
assert half_down['tax_amount'] == 15.0, half_down
assert round(half_up['net_amount'] + half_up['tax_amount'], 2) == round(
    half_up['gross_amount'], 2)
percent = query('accounting.tax.calculate', {'amount': 50, 'rate_percent': 10})
assert percent['tax_amount'] == 5 and percent['gross_amount'] == 55, percent
expect_error(lambda: cmd('accounting.tax_code.create', {
    'code': 'NEG', 'name': 'Negative', 'rate_percent': -5,
    'kind': 'exclusive', 'rounding': 'half_up'}), 'negative')
assert not any(row['code'] == 'NEG' for row in query('accounting.tax_codes'))
print('OK master data, CoA hierarchy and tax calculation/rounding')

# ---------------------------------------------------------------------------
# 3. Journal engine: balanced posting, unbalanced/wrong-side refusal,
#    draft→post, reversal with coherent report totals, void.
# ---------------------------------------------------------------------------
accounts = accounts_by_code()
cash, ar, inventory = accounts['1000'], accounts['1100'], accounts['1200']
ap, revenue = accounts['2000'], accounts['4000']
expense = accounts['5000']

# Page form action with repeater parallel arrays (line_* arrays).
post_action('accounting.journal.create', {
    'entry_date': '2026-01-10', 'reference': 'SALE-1',
    'description': 'Manual cash sale', 'currency_code': 'USD',
    'exchange_rate': '1', 'status': 'posted',
    'line_account_id[]': [str(cash), str(revenue)],
    'line_debit[]': ['100', '0'], 'line_credit[]': ['0', '100'],
    'line_description[]': ['Cash', 'Sales revenue'],
})
journals = query('accounting.journals')
assert len(journals) == 1 and journals[0]['status'] == 'posted', journals
entry_id = journals[0]['entry_id']
detail = query('accounting.journal', {'entry_id': entry_id})
assert detail['total_debit'] == 100 and detail['total_credit'] == 100
assert detail['lines'][0]['account'].startswith('1000'), detail['lines']
# Malformed/missing parameters return an empty state, not every journal line.
assert query('accounting.journal_lines') == []
assert query('accounting.journal_lines', {'entry_id': 'not-an-id'}) == []

# Unbalanced entry is refused before any row is written.
with app.app_context():
    Entries = get_model('AccountingJournalEntries')
    before = Entries.query.count()
response = post_action('accounting.journal.create', {
    'entry_date': '2026-01-10', 'description': 'Broken',
    'currency_code': 'USD', 'exchange_rate': '1', 'status': 'posted',
    'line_account_id[]': [str(cash), str(revenue)],
    'line_debit[]': ['100', '0'], 'line_credit[]': ['0', '90'],
}, expect_error=True)
with app.app_context():
    assert Entries.query.count() == before
assert 'balance' in response.get_data(as_text=True).lower()

# Malformed numeric input is a form error, never a 500.
response = post_action('accounting.journal.create', {
    'entry_date': '2026-01-10', 'description': 'Malformed id',
    'currency_code': 'USD', 'exchange_rate': '1', 'status': 'posted',
    'line_account_id[]': ['not-an-account', 'not-an-account'],
    'line_debit[]': ['10', '0'], 'line_credit[]': ['0', '10'],
}, expect_error=True)
assert response.status_code == 200 and 'Traceback' not in response.get_data(
    as_text=True)

# A line cannot carry both a debit and a credit.
expect_error(lambda: cmd('accounting.journal.create', {
    'entry_date': '2026-01-10', 'status': 'posted',
    'lines': [{'account_id': cash, 'debit': 50, 'credit': 50},
              {'account_id': revenue, 'debit': 0, 'credit': 50}]}), 'Bend')

# A draft can be posted once, then a second post is refused.
draft = cmd('accounting.journal.create', {
    'entry_date': '2026-01-11', 'description': 'Draft sale',
    'status': 'draft',
    'lines': [{'account_id': ar, 'debit': 40, 'credit': 0},
              {'account_id': revenue, 'debit': 0, 'credit': 40}]})
assert draft['status'] == 'draft', draft
draft_id = draft['entry_id']
post_action('accounting.journal.post', {'entry_id': str(draft_id)})
posted = query('accounting.journal', {'entry_id': draft_id})
assert posted['status'] == 'posted', posted
expect_error(lambda: cmd('accounting.journal.post', {'entry_id': draft_id}),
             'draft')

# Reversal posts a balanced mirror entry and marks the original reversed.
# Reports include both sides so the reversed entry nets to zero (no one-sided
# totals) while voided entries stay excluded.
post_action('accounting.journal.reverse', {
    'entry_id': str(draft_id), 'reversal_date': '2026-01-12'})
reversed_original = query('accounting.journal', {'entry_id': draft_id})
assert reversed_original['status'] == 'reversed', reversed_original
reversal = query('accounting.journals', {'q': 'JE-'})
reversal_ids = [row['entry_id'] for row in reversal
                if row['source_type'] == 'reversal']
assert len(reversal_ids) == 1, reversal
mirror = query('accounting.journal', {'entry_id': reversal_ids[0]})
assert mirror['status'] == 'posted' and mirror['reversal_of_id'] == draft_id
assert mirror['total_debit'] == 40 and mirror['total_credit'] == 40
assert {line['debit'] for line in mirror['lines']} == {0.0, 40.0}
expect_error(lambda: cmd('accounting.journal.reverse', {'entry_id': draft_id}),
             'Only a posted')

trial = query('accounting.trial_balance_report')
assert trial['balanced'] is True
assert trial['total_debit'] == trial['total_credit']
rows = {row['code']: row for row in trial['trial_balance']}
# Cash sale 100 (Dr Cash/Cr Revenue) and the reversed draft (40/40 mirror)
# leave Cash 100, Revenue -100, AR 0.
assert rows['1000']['debit'] == 100 and rows['4000']['credit'] == 140, rows
assert rows['1100']['debit'] == 40 and rows['1100']['credit'] == 40, rows
assert rows['4000']['debit'] == 40 and rows['4000']['credit'] == 140, rows

# Voiding a draft excludes it from reports and cannot be reversed later.
voidable = cmd('accounting.journal.create', {
    'entry_date': '2026-01-11', 'description': 'To void', 'status': 'draft',
    'lines': [{'account_id': cash, 'debit': 25, 'credit': 0},
              {'account_id': revenue, 'debit': 0, 'credit': 25}]})
post_action('accounting.journal.void', {
    'entry_id': str(voidable['entry_id']), 'reason': 'mistake'})
voided = query('accounting.journal', {'entry_id': voidable['entry_id']})
assert voided['status'] == 'voided'
expect_error(lambda: cmd('accounting.journal.post',
                         {'entry_id': voidable['entry_id']}), 'draft')
assert query('accounting.trial_balance')['total_debit'] == trial['total_debit']
print('OK balanced journal, refusal, posting, reversal and void')

# ---------------------------------------------------------------------------
# 4. AR invoice + payment + allocation lifecycle, aging and statement.
# ---------------------------------------------------------------------------
inv1 = cmd('accounting.ar.invoice.create', {
    'customer_name': 'Acme Trading', 'issue_date': '2026-01-05',
    'due_date': '2026-01-31', 'subtotal': 200, 'tax_code': 'VAT15',
    'description': 'Goods supplied'})
assert inv1['subtotal'] == 200 and inv1['tax_amount'] == 30, inv1
assert inv1['total_amount'] == 230 and inv1['status'] == 'open', inv1
inv1_detail = query('accounting.ar_invoice', {'invoice_id': inv1['invoice_id']})
assert inv1_detail['journal_entry']['status'] == 'posted', inv1_detail
assert inv1_detail['journal_number'].startswith('JE-')

# Inclusive tax invoice via the page action and line repeater (blank subtotal:
# the lines carry the 115 gross amount).
post_action('accounting.ar.invoice.create', {
    'customer_name': 'Beta Ltd', 'issue_date': '2026-01-15',
    'due_date': '2026-01-20', 'currency_code': 'USD', 'exchange_rate': '1',
    'tax_code_id': str(next(row for row in query('accounting.tax_codes')
                           if row['code'] == 'VAT15-INCL')['tax_code_id']),
    'subtotal': '', 'description': 'Inclusive invoice',
    'line_description[]': ['Consulting'],
    'line_quantity[]': ['1'], 'line_unit_price[]': ['115'],
    'line_amount[]': ['115']})
invoices = query('accounting.ar_invoices')
beta = next(row for row in invoices if row['customer_name'] == 'Beta Ltd')
assert beta['subtotal'] == 100 and beta['tax_amount'] == 15, beta
assert beta['total_amount'] == 115, beta
# Search matches either the invoice number or the customer name (OR, not AND).
assert [row['invoice_number'] for row in query(
    'accounting.ar_invoices', {'q': 'Beta'})] == ['INV-0002']
assert [row['invoice_number'] for row in query(
    'accounting.ar_invoices', {'q': 'INV-0002'})] == ['INV-0002']

# Customer receipt of 250, then allocate 150 to Acme and 50 automatically to Beta.
post_action('accounting.payment.create', {
    'payment_type': 'receipt', 'partner_name': 'Acme Trading',
    'payment_date': '2026-02-02', 'amount': '150', 'currency_code': 'USD',
    'exchange_rate': '1', 'method': 'bank', 'reference': 'RCPT-1'})
payments = query('accounting.payments')
receipt = next(row for row in payments if row['partner_name'] == 'Acme Trading')
assert receipt['unallocated_amount'] == 150, receipt
post_action('accounting.payment.allocate', {
    'payment_id': str(receipt['payment_id']),
    'invoice_type': 'ar', 'invoice_id': str(inv1['invoice_id']),
    'amount': '150'})
allocated = query('accounting.ar_invoice', {'invoice_id': inv1['invoice_id']})
assert allocated['paid_amount'] == 150 and allocated['status'] == 'partial'
assert allocated['outstanding'] == 80, allocated
receipt_row = query('accounting.payment',
                    {'payment_id': receipt['payment_id']})
assert receipt_row['unallocated_amount'] == 0, receipt_row
assert len(receipt_row['allocations']) == 1

# Over-allocation is refused; a second receipt settles the remaining balance
# without an explicit amount (auto-allocates the smaller balance).
post_action('accounting.payment.create', {
    'payment_type': 'receipt', 'partner_name': 'Acme Trading',
    'payment_date': '2026-02-03', 'amount': '80', 'currency_code': 'USD',
    'exchange_rate': '1', 'method': 'cash'})
payments = query('accounting.payments')
second = next(row for row in payments
              if row['partner_name'] == 'Acme Trading' and row['amount'] == 80)
expect_error(lambda: cmd('accounting.payment.allocate', {
    'payment_id': second['payment_id'], 'invoice_type': 'ar',
    'invoice_id': inv1['invoice_id'], 'amount': 81}), 'cannot exceed')
post_action('accounting.payment.allocate', {
    'payment_id': str(second['payment_id']), 'invoice_type': 'ar',
    'invoice_id': str(inv1['invoice_id'])})
settled = query('accounting.ar_invoice', {'invoice_id': inv1['invoice_id']})
assert settled['paid_amount'] == 230 and settled['outstanding'] == 0
assert settled['status'] == 'paid', settled

# Deposit / credit receipts post to the customer deposit liability account.
deposit = cmd('accounting.payment.create', {
    'payment_type': 'customer_deposit', 'partner_name': 'Beta Ltd',
    'payment_date': '2026-02-04', 'amount': 30, 'method': 'cash'})
assert deposit['status'] == 'posted'
deposit_entry = query('accounting.journal',
                      {'entry_id': deposit['journal_entry_id']})
assert deposit_entry['source_type'] == 'accounting_payment'
deposit_lines = query('accounting.journal_lines', {
    'entry_id': deposit['journal_entry_id']})
deposit_codes = set()
for line in deposit_lines:
    deposit_codes.add(line['account_label'].split(' ')[0])
assert deposit_codes == {'1000', '2300'}, deposit_lines

aging = query('accounting.ar_aging', {'as_of': '2026-03-15'})
assert aging['total_outstanding'] == 115, aging
beta_aging = next(row for row in aging['aging']
                  if row['customer'] == 'Beta Ltd')
assert beta_aging['days_31_60'] == 115, beta_aging
statement = query('accounting.customer_statement',
                  {'customer_name': 'Acme Trading'})
assert statement['total_invoiced'] == 230 and statement['total_paid'] == 230
assert statement['closing_balance'] == 0, statement
base_aging = query('accounting.ar_aging', {'as_of': '2026-02-15'})
assert base_aging['total_outstanding'] == 115, base_aging
print('OK AR invoice, receipt, allocation, deposit, aging and statement')

# ---------------------------------------------------------------------------
# 5. AP bill + payment + allocation + aging/statement.
# ---------------------------------------------------------------------------
bill = cmd('accounting.ap.bill.create', {
    'supplier_name': 'Supplier One', 'bill_date': '2026-01-08',
    'due_date': '2026-02-07', 'subtotal': 100, 'tax_code': 'VAT15',
    'description': 'Raw materials'})
assert bill['subtotal'] == 100 and bill['tax_amount'] == 15, bill
assert bill['total_amount'] == 115 and bill['status'] == 'open'
post_action('accounting.payment.create', {
    'payment_type': 'payment', 'partner_name': 'Supplier One',
    'payment_date': '2026-02-01', 'amount': '50', 'currency_code': 'USD',
    'exchange_rate': '1', 'method': 'bank'})
payment_row = next(row for row in query('accounting.payments')
                   if row['payment_type'] == 'payment')
post_action('accounting.payment.allocate', {
    'payment_id': str(payment_row['payment_id']), 'invoice_type': 'ap',
    'invoice_id': str(bill['bill_id']), 'amount': '50'})
bill_detail = query('accounting.ap_bill', {'bill_id': bill['bill_id']})
assert bill_detail['paid_amount'] == 50 and bill_detail['status'] == 'partial'
assert bill_detail['outstanding'] == 65, bill_detail
ap_aging = query('accounting.ap_aging', {'as_of': '2026-03-15'})
assert ap_aging['total_outstanding'] == 65, ap_aging
supplier_statement = query('accounting.supplier_statement',
                           {'supplier_name': 'Supplier One'})
assert supplier_statement['closing_balance'] == 65, supplier_statement
# Supplier advance posts to the supplier advance asset account.
advance = cmd('accounting.payment.create', {
    'payment_type': 'supplier_deposit', 'partner_name': 'Supplier One',
    'payment_date': '2026-02-05', 'amount': 20, 'method': 'cash'})
advance_lines = query('accounting.journal_lines', {
    'entry_id': advance['journal_entry_id']})
advance_codes = {line['account_label'].split(' ')[0] for line in advance_lines}
assert advance_codes == {'1250', '1000'}, advance_lines
print('OK AP bill, payment, allocation, advance, aging and statement')

# ---------------------------------------------------------------------------
# 6. Multi-currency conversion, FX journal and revaluation basics.
# ---------------------------------------------------------------------------
converted = query('accounting.fx.convert', {
    'amount': 100, 'from_currency': 'EUR', 'to_currency': 'USD',
    'date': '2026-02-01'})
assert converted['converted_amount'] == 125, converted
back = query('accounting.fx.convert', {
    'amount': 100, 'from_currency': 'USD', 'to_currency': 'EUR',
    'date': '2026-02-01'})
assert back['converted_amount'] == 80, back

fx_journal = cmd('accounting.journal.create', {
    'entry_date': '2026-02-02', 'description': 'EUR cash sale',
    'currency_code': 'EUR', 'exchange_rate': 1.2, 'status': 'posted',
    'lines': [{'account_id': cash, 'debit': 100, 'credit': 0},
              {'account_id': revenue, 'debit': 0, 'credit': 100}]})
assert fx_journal['base_total_debit'] == 120, fx_journal
assert fx_journal['base_total_credit'] == 120, fx_journal

cmd('accounting.ar.invoice.create', {
    'customer_name': 'Euro Client', 'issue_date': '2026-02-03',
    'due_date': '2026-03-03', 'currency_code': 'EUR', 'exchange_rate': 1.1,
    'subtotal': 100, 'description': 'Export invoice'})
cmd('accounting.exchange_rate.set', {
    'currency_code': 'EUR', 'rate_date': '2026-02-01', 'rate': 1.25})
revaluation = query('accounting.fx.revaluation', {'as_of': '2026-02-15'})
assert revaluation['net_revaluation'] == 15, revaluation
row = next(item for item in revaluation['rows']
           if item['customer_name'] == 'Euro Client')
assert row['original_base'] == 110 and row['current_base'] == 125, row
assert row['gain_loss'] == 15, row
print('OK multi-currency conversion, FX journal and revaluation')

# ---------------------------------------------------------------------------
# 7. Reports reconcile (trial balance, P&L, balance sheet, date filters).
# ---------------------------------------------------------------------------
trial = query('accounting.trial_balance_report', {
    'start_date': '2026-01-01', 'end_date': '2026-12-31'})
assert trial['balanced'] is True
assert round(trial['total_debit'], 2) == round(trial['total_credit'], 2)
pnl = query('accounting.pnl_report', {
    'start_date': '2026-01-01', 'end_date': '2026-12-31'})
assert pnl['total_income'] > 0 and pnl['total_expenses'] > 0, pnl
assert round(pnl['net_profit'], 2) == round(
    pnl['total_income'] - pnl['total_expenses'], 2)
bs = query('accounting.balance_sheet_report', {'end_date': '2026-12-31'})
assert bs['balanced'] is True, bs
assert round(bs['total_assets'], 2) == round(
    bs['total_liabilities'] + bs['total_equity'], 2), bs
assert round(bs['net_income'], 2) == round(
    pnl['total_income'] - pnl['total_expenses'], 2), (bs, pnl)

# Report pages render actual ledger data.
html = client.get(f'{PAGE}/reports/trial-balance').get_data(as_text=True)
assert '1000' in html and 'Sales Revenue' in html
html = client.get(f'{PAGE}/reports/pnl').get_data(as_text=True)
assert 'Sales Revenue' in html
html = client.get(f'{PAGE}/reports/balance-sheet').get_data(as_text=True)
assert 'Accounts Receivable' in html
print('OK trial balance, P&L and balance sheet reconcile with seeded data')

# ---------------------------------------------------------------------------
# 8. Period close and lock block backdated postings; permissions fail closed.
# ---------------------------------------------------------------------------
periods = query('accounting.periods')
current = next(period for period in periods if period['name'] == 'FY2026')
post_action('accounting.period.close',
            {'period_id': str(current['period_id'])})
assert next(period for period in query('accounting.periods')
            if period['name'] == 'FY2026')['status'] == 'closed'
with app.app_context():
    Entries = get_model('AccountingJournalEntries')
    before = Entries.query.count()
response = post_action('accounting.journal.create', {
    'entry_date': '2026-06-01', 'description': 'Backdated after close',
    'currency_code': 'USD', 'exchange_rate': '1', 'status': 'posted',
    'line_account_id[]': [str(cash), str(revenue)],
    'line_debit[]': ['10', '0'], 'line_credit[]': ['0', '10'],
}, expect_error=True)
with app.app_context():
    assert Entries.query.count() == before
assert 'closed or locked' in response.get_data(as_text=True).lower()
expect_error(lambda: cmd('accounting.journal.create', {
    'entry_date': '2026-06-01', 'description': 'Backdated',
    'status': 'posted',
    'lines': [{'account_id': cash, 'debit': 10, 'credit': 0},
              {'account_id': revenue, 'debit': 0, 'credit': 10}]}), 'closed')
post_action('accounting.period.lock', {'period_id': str(current['period_id'])})
locked = next(period for period in query('accounting.periods')
              if period['name'] == 'FY2026')
assert locked['status'] == 'locked', locked
expect_error(lambda: cmd('accounting.journal.create', {
    'entry_date': '2026-06-01', 'description': 'After lock',
    'status': 'posted',
    'lines': [{'account_id': cash, 'debit': 10, 'credit': 0},
              {'account_id': revenue, 'debit': 0, 'credit': 10}]}), 'locked')

# Next-year period remains open and accepts entries.
cmd('accounting.journal.create', {
    'entry_date': '2027-01-02', 'description': 'Next year sale',
    'status': 'posted',
    'lines': [{'account_id': cash, 'debit': 10, 'credit': 0,
               'cost_centre_id': query(
                   'accounting.cost_centres')[0]['cost_centre_id']},
              {'account_id': revenue, 'debit': 0, 'credit': 10}]})
# Report date filters are applied end to end through the nested query service.
next_year = query('accounting.trial_balance_report', {
    'start_date': '2027-01-01', 'end_date': '2027-12-31'})
assert next_year['total_debit'] == 10 and next_year['total_credit'] == 10,     next_year
next_pnl = query('accounting.pnl_report', {
    'start_date': '2027-01-01', 'end_date': '2027-12-31'})
assert next_pnl['total_income'] == 10 and next_pnl['total_expenses'] == 0,     next_pnl
assert query('accounting.trial_balance', {
    'start_date': '2026-01-01', 'end_date': '2026-12-31'})[
        'total_debit'] > next_year['total_debit']

# Domain permission policy: only manage_data may post; read is view_dashboard.
assert command_permitted({'permission': 'manage_data'}, None) is True
with app.app_context():
    from hms.models import Role, User
    role = Role.query.filter_by(name='Doctor').one()
    permissions = dict(role.permissions or {})
    permissions.pop('manage_data', None)
    role.permissions = permissions
    db.session.commit()
    doctor = User.query.filter_by(username='doctor').one()
    assert command_permitted({'permission': 'manage_data'}, doctor) is False
    assert command_permitted({'permission': 'view_dashboard'}, doctor) is True
client.get('/auth/logout')
assert login('doctor', 'doctor123').status_code == 302
with app.app_context():
    Entries = get_model('AccountingJournalEntries')
    before = Entries.query.count()
response = client.post(f'{PAGE}/action/accounting.journal.create', data={
    'entry_date': '2027-01-03', 'description': 'Doctor attempt',
    'currency_code': 'USD', 'exchange_rate': '1', 'status': 'posted',
    'line_account_id[]': [str(cash), str(revenue)],
    'line_debit[]': ['10', '0'], 'line_credit[]': ['0', '10'],
}, follow_redirects=False)
assert response.status_code == 302 and response.headers['Location'] in (
    '/', '/q/home.dashboard'), response.headers.get('Location')
with app.app_context():
    assert Entries.query.count() == before
print('OK period close/lock refusal, next period openness and permissions')

print('\nACCOUNTING CORE TESTS PASSED')
