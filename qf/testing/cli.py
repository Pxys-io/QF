"""CLI for QF declarative test runner."""
from __future__ import annotations

import argparse
import os
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='qf test', description='Run declarative QF test specs')
    parser.add_argument('paths', nargs='+', help='Spec files or directories to run')
    parser.add_argument('--update-goldens', action='store_true',
                        help='Approve/update golden snapshots')
    parser.add_argument('--golden-dir', default=None,
                        help='Directory for golden snapshots (default: <spec dir>/goldens)')
    args = parser.parse_args(argv)

    if args.update_goldens:
        os.environ['QF_UPDATE_GOLDENS'] = '1'

    from qf.testing.spec import run_specs
    return run_specs(args.paths, golden_dir=args.golden_dir,
                     update_goldens=args.update_goldens)
