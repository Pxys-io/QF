"""Bend accounting law harness.

Proves the accounting domain laws (journal balance, period controls, AR/AP
allocation, tax, multi-currency conversion/revaluation) and confirms the
existing command law registry remains unchanged.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_bend  # noqa: E402

BEND_DIR = ROOT / 'qf' / 'bend'
binary = qf_bend.bend_bin()
assert binary, 'Bend is required: install it with the bend-lang.com installer'
assert qf_bend.available(), qf_bend.status()
assert qf_bend.LAW_FILES.get('accounting') == BEND_DIR / 'laws' / 'accounting.bend'
for law in ('journal_line_ok', 'journal_balanced', 'period_status_ok',
            'period_open_for_posting', 'period_transition_ok',
            'journal_status_ok', 'journal_transition_ok', 'allocation_ok',
            'payment_amount_ok', 'document_totals_ok', 'tax_exclusive_ok',
            'currency_convert_ok', 'revaluation_ok'):
    assert qf_bend.LAW_MODULE.get(law) == 'Ac', law
print('OK accounting law module registered')

proof = subprocess.run([binary, 'PROOF.bend'], cwd=BEND_DIR,
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, 'BEND_NO_TELEMETRY': '1'})
assert proof.returncode == 0, (proof.stdout, proof.stderr)
assert 'PROOF OK' in proof.stdout, proof.stdout
print('OK Bend proof includes accounting laws')

cases = [
    ('journal_line_ok', [('u32', 10000), ('u32', 0)], True),
    ('journal_line_ok', [('u32', 0), ('u32', 10000)], True),
    ('journal_line_ok', [('u32', 10000), ('u32', 10000)], False),
    ('journal_line_ok', [('u32', 0), ('u32', 0)], False),
    ('journal_balanced', [('u32', 10000), ('u32', 10000), ('u32', 2)], True),
    ('journal_balanced', [('u32', 25050), ('u32', 25050), ('u32', 4)], True),
    ('journal_balanced', [('u32', 10000), ('u32', 9999), ('u32', 2)], False),
    ('journal_balanced', [('u32', 0), ('u32', 0), ('u32', 2)], False),
    ('journal_balanced', [('u32', 10000), ('u32', 10000), ('u32', 1)], False),
    ('period_status_ok', [('u32', 0)], True),
    ('period_status_ok', [('u32', 2)], True),
    ('period_status_ok', [('u32', 3)], False),
    ('period_open_for_posting', [('u32', 0)], True),
    ('period_open_for_posting', [('u32', 1)], False),
    ('period_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('period_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('period_transition_ok', [('u32', 2), ('u32', 2)], True),
    ('period_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('period_transition_ok', [('u32', 0), ('u32', 2)], False),
    ('journal_status_ok', [('u32', 0)], True),
    ('journal_status_ok', [('u32', 2)], True),
    ('journal_status_ok', [('u32', 3)], False),
    ('journal_transition_ok', [('u32', 0), ('u32', 1)], True),
    ('journal_transition_ok', [('u32', 1), ('u32', 2)], True),
    ('journal_transition_ok', [('u32', 1), ('u32', 0)], False),
    ('allocation_ok', [('u32', 5000), ('u32', 10000), ('u32', 8000)], True),
    ('allocation_ok', [('u32', 5000), ('u32', 5000), ('u32', 5000)], True),
    ('allocation_ok', [('u32', 0), ('u32', 10000), ('u32', 8000)], False),
    ('allocation_ok', [('u32', 5001), ('u32', 5000), ('u32', 8000)], False),
    ('allocation_ok', [('u32', 8001), ('u32', 10000), ('u32', 8000)], False),
    ('payment_amount_ok', [('u32', 1)], True),
    ('payment_amount_ok', [('u32', 0)], False),
    ('document_totals_ok', [('u32', 10000), ('u32', 1500), ('u32', 11500), ('u32', 5000), ('u32', 6500)], True),
    ('document_totals_ok', [('u32', 10000), ('u32', 0), ('u32', 10000), ('u32', 10000), ('u32', 0)], True),
    ('document_totals_ok', [('u32', 10000), ('u32', 1500), ('u32', 11600), ('u32', 5000), ('u32', 6600)], False),
    ('document_totals_ok', [('u32', 10000), ('u32', 1500), ('u32', 11500), ('u32', 12000), ('u32', 0)], False),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 1000), ('u32', 1000)], True),
    ('tax_exclusive_ok', [('u32', 9999), ('u32', 1500), ('u32', 1500)], True),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 0), ('u32', 0)], True),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 1000), ('u32', 999)], False),
    ('tax_exclusive_ok', [('u32', 10000), ('u32', 1000), ('u32', 1001)], False),
    ('currency_convert_ok', [('u32', 10000), ('u32', 11000), ('u32', 11000)], True),
    ('currency_convert_ok', [('u32', 3333), ('u32', 12345), ('u32', 4115)], True),
    ('currency_convert_ok', [('u32', 10000), ('u32', 11000), ('u32', 10999)], False),
    ('currency_convert_ok', [('u32', 10000), ('u32', 0), ('u32', 0)], False),
    ('revaluation_ok', [('u32', 500), ('u32', 500), ('u32', 500)], True),
    ('revaluation_ok', [('u32', 0), ('u32', 0), ('u32', 0)], False),
    ('revaluation_ok', [('u32', 500), ('u32', 500), ('u32', 400)], False),
]
for law, args, expected in cases:
    observed = qf_bend.check_law(law, args)
    assert observed is expected, (law, args, observed, expected)
print(f'OK {len(cases)} accounting law checks match proof outcomes')

# Existing command registry unchanged.
assert len(qf_bend.COMMAND_LAWS) == 98, len(qf_bend.COMMAND_LAWS)
status = qf_bend.status()
assert status['commands'] == 98 and status['available'] is True
print('OK existing 98-command law registry is unaffected')
print('BEND ACCOUNTING TEST PASSED')
