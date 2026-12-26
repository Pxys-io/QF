"""Core Python-module purity gate.

The core may contain only infrastructure modules (engine, ORM, auth, I/O,
HTTP/API surface, external connectors). Every vertical/job module must live in
``packs/<name>/``. This gate fails on any unexpected module under ``hms/``.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.qf_module_report import module_purity  # noqa: E402

stats = module_purity()
print('QF CORE MODULE PURITY GATE')
print(f'  core Python modules:    {len(stats["core"])}')
print(f'  allowed infrastructure: {stats["allowed"]}')
print(f'  non-essential modules:  {len(stats["unexpected"])}')
print(f'  pack connector modules: {len(stats["packs"])}')
if stats['unexpected']:
    for rel in stats['unexpected']:
        print(f'  NON-ESSENTIAL: {rel}')
    raise SystemExit('move non-essential modules into packs/<name>/')
print('OK no non-essential Python module in the core')
