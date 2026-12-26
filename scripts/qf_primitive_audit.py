"""Audit QF primitives for delegation to domain connectors/services.

A service may only rely on the QF language and generic primitives. Any import
of ``packs.*.connectors`` or a vertical ``packs.*.services`` module inside the
primitive layer is migration debt: the project file is only a wrapper around
old Python domain code.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / 'hms' / 'services' / 'qf_steps.py'
FORBIDDEN_PREFIXES = (
    'packs.healthcare.connectors',
    'packs.core_platform.connectors',
    'packs.healthcare.services',
    'packs.core_platform.services',
)


def main() -> int:
    tree = ast.parse(TARGET.read_text(encoding='utf-8'))
    rows = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for item in ast.walk(node):
                if isinstance(item, ast.ImportFrom) and item.module:
                    if item.module.startswith(FORBIDDEN_PREFIXES):
                        rows.append((node.name, node.lineno, item.module,
                                     ', '.join(alias.name for alias in item.names)))
                elif isinstance(item, ast.Import):
                    for alias in item.names:
                        if alias.name.startswith(FORBIDDEN_PREFIXES):
                            rows.append((node.name, node.lineno, alias.name, ''))
    if rows:
        print(f'{len(rows)} forbidden domain delegation(s) in {TARGET.name}:')
        for function, line, module, names in rows:
            print(f'  line {line:4} {function:28} {module} ({names})')
        return 1
    print('OK no QF primitive imports a domain connector/service module')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
