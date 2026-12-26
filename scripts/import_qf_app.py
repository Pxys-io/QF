"""Import the repository's QF application into the visual builder.

Usage:
    .venv/bin/python scripts/import_qf_app.py --slug healthos --overwrite
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_builder  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', default=str(ROOT))
    parser.add_argument('--slug', default='healthos')
    parser.add_argument('--name', default='HealthOS QF')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    result = qf_builder.import_qf_app(args.source, name=args.name,
                                     slug=args.slug,
                                     overwrite=args.overwrite)
    summary = result['summary']
    validation = result['validation']
    print(f"Imported {summary['name']} as {summary['slug']}: "
          f"{summary['tables']} tables, {summary['relations']} relations, "
          f"{summary['pages']} pages, {summary['services']} services")
    if validation['ok']:
        print('VALIDATION: clean')
        return 0
    print('VALIDATION ERRORS:')
    for error in validation['errors']:
        print(' -', error)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
