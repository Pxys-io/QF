"""Report project service definitions and their provider status."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_services  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--dir', default=None)
    args = parser.parse_args()
    services = qf_services.load_services(args.dir)
    errors = qf_services.validate(args.dir)
    qf = [name for name, entry in services.items()
          if entry.get('provider', 'qf') == 'qf']
    connector = [name for name, entry in services.items()
                 if entry.get('provider') == 'connector']
    external = [name for name, entry in services.items()
                if entry.get('provider') == 'connector'
                and qf_services.is_external(name, entry)]
    internal = [name for name in connector if name not in external]
    print(f'services: {len(services)}')
    print(f'  declarative (qf): {len(qf)}')
    print(f'  external connectors (allowed): {len(external)}')
    print(f'  internal services still in Python: {len(internal)}')
    if qf:
        print('\nDeclarative:')
        for name in sorted(qf):
            print('  ', name)
    if internal:
        print('\nInternal services to migrate:')
        for name in sorted(internal):
            print('  ', name)
    if errors:
        print('\nERRORS:')
        for error in errors:
            print('  -', error)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
