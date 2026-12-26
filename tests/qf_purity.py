"""QF purity gate: 99% declarative functions, routes and schema.

Run with the project virtualenv::

    .venv/bin/python tests/qf_purity.py

The gate is intentionally strict. It fails while the migration is in progress;
the lead adds it to ``tests/run_all.sh`` only when the fleet reaches the target.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.qf_purity_report import (  # noqa: E402
    function_stats, pct, route_stats, schema_stats,
)

TARGET = 99.0
FAILURES: list[str] = []


def fail(message: str) -> None:
    FAILURES.append(message)


def main() -> int:
    routes = route_stats()
    functions = function_stats()
    schema = schema_stats()

    feature_routes = routes['qf'] + routes['legacy']
    route_purity = pct(len(routes['qf']), len(feature_routes))
    function_purity = pct(functions['qf_total'], functions['total'])
    schema_purity = pct(len(schema['qf_tables']), len(schema['model_tables']))
    overall_qf = (functions['qf_total'] + len(routes['qf'])
                  + len(schema['qf_tables']))
    overall_total = (functions['total'] + len(feature_routes)
                     + len(schema['model_tables']))
    overall = pct(overall_qf, overall_total)

    print('QF PURITY GATE')
    print(f'  feature routes: {len(routes["qf"])}/{len(feature_routes)} '
          f'({route_purity:.1f}%)')
    print(f'  functions:      {functions["qf_total"]}/{functions["total"]} '
          f'({function_purity:.1f}%)')
    print(f'  strict:         {functions["qf_total"]}/{functions["strict_total"]} '
          f'({functions["strict_purity"]:.1f}%)')
    print(f'  schema:         {len(schema["qf_tables"])}/'
          f'{len(schema["model_tables"])} ({schema_purity:.1f}%)')
    print(f'  overall:        {overall_qf}/{overall_total} ({overall:.1f}%)')

    if route_purity < TARGET:
        fail(f'feature route purity {route_purity:.1f}% < {TARGET}%')
        for path, endpoint in routes['legacy']:
            fail(f'  legacy route: {path} ({endpoint})')
    strict_purity = functions['strict_purity']
    if strict_purity < TARGET:
        fail(f'strict function purity {strict_purity:.1f}% < {TARGET}%')
        for name in sorted(functions['active_py_queries']):
            fail(f'  Python query: {name}')
        for name in sorted(functions['active_py_commands']):
            fail(f'  Python command: {name}')
        fail(f'  engine domain services: {len(functions["domain_services"])} '
             '(target <= 3)')
    if schema_purity < TARGET:
        fail(f'schema purity {schema_purity:.1f}% < {TARGET}%')
        missing = schema['model_tables'] - schema['qf_tables']
        for table in sorted(missing)[:20]:
            fail(f'  table not in QF schema: {table}')

    if FAILURES:
        print('\nFAILURES:')
        for item in FAILURES:
            print('  - ' + item)
        print(f'\n{len(FAILURES)} purity failure(s).')
        return 1
    print('\nOK 99% QF purity: functions, feature routes and schema.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
