"""Accounting core (E1) proof.

Covers:
- balanced journal posting / unbalanced refusal (fail closed)
- period close blocks backdated posting
- AR/AP invoice + payment + allocation lifecycle + aging
- trial balance / P&L / balance sheet reconcile with seeded data
- Bend accounting law invariants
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

os.environ.setdefault('DATABASE_URL', f'sqlite:///{DB}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env={**os.environ}, check=True, capture_output=True)

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services import qf_bend, qf_services  # noqa: E402
from hms.services.qf_services import run_command, run_query  # noqa: E402

# ---------------------------------------------------------------------------
# 1. Bend law proof covers accounting invariants.
# ---------------------------------------------------------------------------
binary = qf_bend.bend_bin()
assert binary, 'Bend is required: install it with the bend-lang.com installer'
assert qf_bend.available(), qf_bend.status()
assert qf_bend.LAW_MODULE.get('journal_balanced') == 'Ac'
assert qf_bend.LAW_MODULE.get('period_open_for_posting') == 'Ac'
assert qf_bend.LAW_MODULE.get('allocation_ok') == 'Ac'
assert qf_bend.LAW_MODULE.get('tax_exclusive_ok') == 'Ac'
assert qf_bend.LAW_MODULE.get('currency_convert_ok') == 'Ac'

proof = subprocess.run([binary, 'PROOF.bend'], cwd=ROOT / 'qf' / 'bend',
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
assert proof.returncode == 0, (proof.stdout, proof.stderr)
assert 'PROOF OK' in proof.stdout, proof.stdout
print('OK Bend accounting proof')

law_cases = [
    ('journal_line_ok', [('u32', 10000), ('u32', 0)], True),
    ('journal_line_ok', [('u32', 0), ('u32', 10000)], True),
    ('journal_line_ok', [('u32', 10000), ('u32', 10000)], False),
    ('journal_line_ok', [('u32', 0), ('u32', 0)], False),
    ('journal_balanced', [('u32', 10000), ('u32', 10000), ('u32', 2)], True),
    ('journal_balanced', [('u32', 10000), ('u32', 9999), ('u32', 2)], False),
    ('journal_balanced', [('u32', 10000), ('u32', 10000), ('u32', 1)], False),
    ('period_open_for_posting', [('u32', 0)], True),
    ('period_open_for_posting', [('u32', 1)], False),
    ('period_open_for_posting', [('u32', 2)], False),
    ('period_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('period_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('allocation_ok', [('u32', 5000), ('u32', 10000), ('u32', 8000)], True),
    ('allocation_ok', [('u32', 8001), ('u32', 10000), ('u32', 8000)], False),
    ('allocation_ok', [('u32', 5001), ('u32', 5000), ('u32', 8000)], False),
    ('document_totals_ok', [('u32', 10000), ('u32', 1500), ('u32', 11500), ('u32', 5000), ('u32', 6500)], True),
    ('document_totals_ok', [('u32', 10000), ('u32', 1500), ('u32', 11600), ('u32', 5000), ('u32', 6600)], False),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 1000), ('u32', 1000)], True),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 1000), ('u32', 999)], False),
    ('currency_convert_ok', [('u32', 10000), ('u32', 11000), ('u32', 11000)], True),
    ('currency_convert_ok', [('u32', 10000), ('u32', 11000), ('u32', 10999)], False),
    ('revaluation_ok', [('u32', 500), ('u32', 500), ('u32', 500)], True),
    ('revaluation_ok', [('u32', 500), ('u32', 500), ('u32', 400)], False),
]
for law, args, expected in law_cases:
    observed = qf_bend.check_law(law, args)
    assert observed is expected, (law, args, observed, expected)
print(f'OK {len(law_cases)} accounting law checks')

# ---------------------------------------------------------------------------
# 2. Seed demo accounting data.
# ---------------------------------------------------------------------------
with app.app_context():
    from hms.models import User
    admin = User.query.filter_by(username='admin').first()
    ctx = {'actor': admin, 'session': {}}

    usd = run_command('accounting.currency.create', ctx, {
        'code': 'USD', 'name': 'US Dollar', 'symbol': '$', 'is_base': '1'})
    usd_id = usd['currency_id']
    eur = run_command('accounting.currency.create', ctx, {
        'code': 'EUR', 'name': 'Euro', 'symbol': 'EUR', 'is_base': '0'})
    eur_id = eur['currency_id']

    run_command('accounting.exchange_rate.create', ctx, {
        'from_currency_id': eur_id, 'to_currency_id': usd_id,
        'rate': 1.1, 'rate_date': '2026-01-10', 'source': 'manual'})

    period_open = run_command('accounting.period.create', ctx, {
        'name': '2026-01', 'year_name': '2026', 'period_no': 1,
        'start_date': '2026-01-01', 'end_date': '2026-01-31', 'status': 'open'})
    period_open_id = period_open['period_id']
    period_closed = run_command('accounting.period.create', ctx, {
        'name': '2025-12', 'year_name': '2025', 'period_no': 12,
        'start_date': '2025-12-01', 'end_date': '2025-12-31', 'status': 'open'})
    period_closed_id = period_closed['period_id']

    accounts = {}
    for code, name, atype in [
        ('1000', 'Cash', 'asset'),
        ('1200', 'Accounts Receivable', 'asset'),
        ('2000', 'Accounts Payable', 'liability'),
        ('3000', 'Equity', 'equity'),
        ('4000', 'Sales Revenue', 'income'),
        ('5000', 'Cost of Goods Sold', 'expense'),
        ('2100', 'Tax Payable', 'liability'),
    ]:
        res = run_command('accounting.account.create', ctx, {
            'code': code, 'name': name, 'account_type': atype})
        accounts[code] = res['account_id']

    tax = run_command('accounting.tax.create', ctx, {
        'code': 'VAT15', 'name': 'VAT 15%', 'rate': 15, 'tax_type': 'exclusive'})
    tax_id = tax['tax_code_id']

    cc = run_command('accounting.cost_center.create', ctx, {
        'code': 'OPS', 'name': 'Operations'})
    cc_id = cc['cost_center_id']
    print('OK seeded accounting demo data')

    # -----------------------------------------------------------------------
    # 3. Balanced posting works; unbalanced fails closed.
    # -----------------------------------------------------------------------
    posted = run_command('accounting.journal.post', ctx, {
        'entry_number': 'JE-0001',
        'entry_date': '2026-01-05',
        'period_id': period_open_id,
        'memo': 'Opening cash sale',
        'lines': [
            {'line_no': 1, 'account_id': accounts['1000'], 'debit': 100.00, 'credit': 0, 'description': 'Cash'},
            {'line_no': 2, 'account_id': accounts['4000'], 'debit': 0, 'credit': 100.00, 'description': 'Revenue'},
        ],
    })
    assert posted['status'] == 'posted'
    assert float(posted['total_debit']) == 100.00
    assert float(posted['total_credit']) == 100.00

    posted2 = run_command('accounting.journal.post', ctx, {
        'entry_number': 'JE-0002',
        'entry_date': '2026-01-06',
        'period_id': period_open_id,
        'memo': 'COGS',
        'lines': [
            {'line_no': 1, 'account_id': accounts['5000'], 'debit': 40.00, 'credit': 0},
            {'line_no': 2, 'account_id': accounts['1000'], 'debit': 0, 'credit': 40.00},
        ],
    })
    assert posted2['status'] == 'posted'

    # Unbalanced must fail closed
    try:
        run_command('accounting.journal.post', ctx, {
            'entry_number': 'JE-BAD',
            'entry_date': '2026-01-06',
            'period_id': period_open_id,
            'memo': 'Unbalanced',
            'lines': [
                {'line_no': 1, 'account_id': accounts['1000'], 'debit': 100.00, 'credit': 0},
                {'line_no': 2, 'account_id': accounts['4000'], 'debit': 0, 'credit': 90.00},
            ],
        })
    except Exception as exc:
        assert 'balanced' in str(exc).lower() or 'Bend refused' in str(exc), exc
        print('OK unbalanced journal refused')
    else:
        raise AssertionError('unbalanced journal must fail closed')

    # One-sided line must fail
    try:
        run_command('accounting.journal.post', ctx, {
            'entry_number': 'JE-BAD2',
            'entry_date': '2026-01-06',
            'period_id': period_open_id,
            'memo': 'Bad line',
            'lines': [
                {'line_no': 1, 'account_id': accounts['1000'], 'debit': 10.00, 'credit': 10.00},
                {'line_no': 2, 'account_id': accounts['4000'], 'debit': 0, 'credit': 0},
            ],
        })
    except Exception as exc:
        print('OK invalid journal line refused')
    else:
        raise AssertionError('invalid journal line must fail closed')

    # -----------------------------------------------------------------------
    # 4. Period close blocks backdated posting.
    # -----------------------------------------------------------------------
    close = run_command('accounting.period.close', ctx, {'period_id': period_closed_id})
    assert close['status'] == 'closed'

    try:
        run_command('accounting.journal.post', ctx, {
            'entry_number': 'JE-LATE',
            'entry_date': '2025-12-15',
            'period_id': period_closed_id,
            'memo': 'Backdated',
            'lines': [
                {'line_no': 1, 'account_id': accounts['1000'], 'debit': 10.00, 'credit': 0},
                {'line_no': 2, 'account_id': accounts['4000'], 'debit': 0, 'credit': 10.00},
            ],
        })
    except Exception as exc:
        assert 'not open' in str(exc).lower() or 'closed' in str(exc).lower() or 'period' in str(exc).lower(), exc
        print('OK closed period blocks backdated posting')
    else:
        raise AssertionError('closed period must block posting')

    # -----------------------------------------------------------------------
    # 5. AR lifecycle: invoice + payment + allocation + aging.
    # -----------------------------------------------------------------------
    inv = run_command('accounting.ar.invoice.create', ctx, {
        'invoice_number': 'ARINV-0001',
        'customer_id': 1,
        'invoice_date': '2026-01-07',
        'due_date': '2026-02-06',
        'subtotal': 100.00,
        'tax_amount': 15.00,
        'total_amount': 115.00,
        'currency_id': usd_id,
    })
    assert inv['balance_due'] == 115.0

    pmt = run_command('accounting.ar.payment.create', ctx, {
        'payment_number': 'ARPMT-0001',
        'customer_id': 1,
        'payment_date': '2026-01-08',
        'amount': 115.00,
        'currency_id': usd_id,
        'method': 'cash',
    })
    assert pmt['unallocated_amount'] == 115.0

    alloc = run_command('accounting.ar.allocate', ctx, {
        'payment_id': pmt['ar_payment_id'],
        'invoice_id': inv['ar_invoice_id'],
        'amount': 115.00,
        'allocation_date': '2026-01-08',
    })
    assert alloc['invoice_balance_due'] == 0.0
    assert alloc['payment_unallocated'] == 0.0

    aging = run_query('accounting.ar.aging', ctx, {})
    # fully paid invoice should not appear in open aging
    assert all(r['invoice_number'] != 'ARINV-0001' for r in aging), aging
    print('OK AR invoice/payment/allocation lifecycle + aging')

    # over-allocation must fail
    inv2 = run_command('accounting.ar.invoice.create', ctx, {
        'invoice_number': 'ARINV-0002',
        'customer_id': 1,
        'invoice_date': '2026-01-09',
        'due_date': '2026-02-08',
        'subtotal': 50.00,
        'tax_amount': 0.00,
        'total_amount': 50.00,
    })
    pmt2 = run_command('accounting.ar.payment.create', ctx, {
        'payment_number': 'ARPMT-0002',
        'customer_id': 1,
        'payment_date': '2026-01-09',
        'amount': 30.00,
    })
    try:
        run_command('accounting.ar.allocate', ctx, {
            'payment_id': pmt2['ar_payment_id'],
            'invoice_id': inv2['ar_invoice_id'],
            'amount': 40.00,
        })
    except Exception:
        print('OK over-allocation refused')
    else:
        raise AssertionError('over-allocation must fail')

    aging2 = run_query('accounting.ar.aging', ctx, {})
    open_inv2 = [r for r in aging2 if r['invoice_number'] == 'ARINV-0002']
    assert len(open_inv2) == 1 and float(open_inv2[0]['balance_due']) == 50.0, aging2

    # -----------------------------------------------------------------------
    # 6. AP lifecycle.
    # -----------------------------------------------------------------------
    bill = run_command('accounting.ap.bill.create', ctx, {
        'bill_number': 'APBILL-0001',
        'supplier_id': 1,
        'bill_date': '2026-01-07',
        'due_date': '2026-02-06',
        'subtotal': 200.00,
        'tax_amount': 0.00,
        'total_amount': 200.00,
    })
    ap_pmt = run_command('accounting.ap.payment.create', ctx, {
        'payment_number': 'APPMT-0001',
        'supplier_id': 1,
        'payment_date': '2026-01-08',
        'amount': 80.00,
    })
    ap_alloc = run_command('accounting.ap.allocate', ctx, {
        'payment_id': ap_pmt['ap_payment_id'],
        'bill_id': bill['ap_bill_id'],
        'amount': 80.00,
    })
    assert ap_alloc['bill_balance_due'] == 120.0
    ap_aging = run_query('accounting.ap.aging', ctx, {})
    open_bill = [r for r in ap_aging if r['bill_number'] == 'APBILL-0001']
    assert len(open_bill) == 1 and float(open_bill[0]['balance_due']) == 120.0, ap_aging
    print('OK AP bill/payment/allocation lifecycle + aging')

    # -----------------------------------------------------------------------
    # 7. Reversal.
    # -----------------------------------------------------------------------
    rev = run_command('accounting.journal.reverse', ctx, {
        'journal_entry_id': posted2['journal_entry_id'],
        'entry_date': '2026-01-07',
        'period_id': period_open_id,
    })
    assert rev['status'] == 'posted'
    # Original is voided
    from hms.services.qf_models import get_model
    JE = get_model('JournalEntries')
    original = db.session.get(JE, posted2['journal_entry_id'])
    assert original.status == 'voided'
    assert original.reversed_by_id == rev['journal_entry_id']
    print('OK journal reversal')

    # -----------------------------------------------------------------------
    # 8. Reports reconcile with seeded data.
    # -----------------------------------------------------------------------
    tb = run_query('accounting.trial_balance_report', ctx, {})
    posted_ids = set(tb['posted_entry_ids'])
    lines = [l for l in tb['lines'] if l['journal_entry_id'] in posted_ids]
    total_debit = round(sum(float(l['debit'] or 0) for l in lines), 2)
    total_credit = round(sum(float(l['credit'] or 0) for l in lines), 2)
    assert total_debit == total_credit, (total_debit, total_credit)
    # Posted entries: JE-0001 (100/100) + JE-0002 (40/40) + reversal (40/40) = 180
    assert total_debit == 180.00, total_debit
    print(f'OK trial balance reconciles (debit={total_debit} credit={total_credit})')

    # P&L
    pnl = run_query('accounting.pnl_report', ctx, {})
    pnl_lines = [l for l in pnl['lines'] if l['journal_entry_id'] in posted_ids]
    pnl_accounts = {a['id']: a for a in pnl['accounts']}
    income = 0.0
    expense = 0.0
    for l in pnl_lines:
        a = pnl_accounts.get(l['account_id'])
        if not a:
            continue
        if a['account_type'] == 'income':
            income += float(l['credit'] or 0) - float(l['debit'] or 0)
        elif a['account_type'] == 'expense':
            expense += float(l['debit'] or 0) - float(l['credit'] or 0)
    income = round(income, 2)
    expense = round(expense, 2)
    # Revenue 100, COGS 40 posted then reversed (net 0) => net income 100
    assert income == 100.00, income
    assert expense == 0.00, expense
    print(f'OK P&L reconciles (income={income} expense={expense} net={round(income-expense,2)})')

    # Balance sheet
    bs = run_query('accounting.balance_sheet_report', ctx, {})
    bs_lines = [l for l in bs['lines'] if l['journal_entry_id'] in posted_ids]
    bs_accounts = {a['id']: a for a in bs['accounts']}
    assets = liabilities = equity = 0.0
    for l in bs_lines:
        a = bs_accounts.get(l['account_id'])
        if not a:
            continue
        bal = float(l['debit'] or 0) - float(l['credit'] or 0)
        if a['account_type'] == 'asset':
            assets += bal
        elif a['account_type'] == 'liability':
            liabilities += -bal
        elif a['account_type'] == 'equity':
            equity += -bal
    assets, liabilities, equity = round(assets, 2), round(liabilities, 2), round(equity, 2)
    # Cash: +100 (sale) -40 (cogs) +40 (reversal) = 100
    assert assets == 100.00, assets
    assert liabilities == 0.00, liabilities
    assert equity == 0.00, equity
    # balance sheet equation: assets = liabilities + equity + retained earnings (net income)
    retained = round(income - expense, 2)
    assert round(assets, 2) == round(liabilities + equity + retained, 2), (assets, liabilities, equity, retained)
    print(f'OK balance sheet reconciles (assets={assets} liabilities={liabilities} equity={equity} retained={retained})')

    # Multi-currency / tax sanity
    from hms.services.qf_bend import check_law
    # 15% tax on 100.00 = 15.00
    assert check_law('tax_exclusive_ok', [('u32', 10000), ('u32', 1500), ('u32', 1500)]) is True
    # EUR 100.00 * 1.1000 = USD 110.00
    assert check_law('currency_convert_ok', [('u32', 10000), ('u32', 11000), ('u32', 11000)]) is True
    print('OK tax calc / multi-currency conversion checks')

print('\nACCOUNTING CORE TEST PASSED')
