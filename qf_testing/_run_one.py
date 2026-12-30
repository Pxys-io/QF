"""Run a single QF YAML spec (used by subprocess isolation)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qf_testing.runner import SpecRunner, _green, _red


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('spec')
    parser.add_argument('--update-golden', action='store_true')
    parser.add_argument('--verbose', '-v', action='store_true')
    args = parser.parse_args(argv)

    spec_path = Path(args.spec).resolve()
    runner = SpecRunner(spec_path, update_golden=args.update_golden)
    results = runner.run()
    total = len(results)
    failed = 0
    for r in results:
        if r.ok:
            if args.verbose:
                print(_green(f"  PASS  {r.name}"))
            else:
                print(f"  PASS  {r.name}")
        else:
            failed += 1
            print(_red(f"  FAIL  {r.name}"))
            print(f"        {r.location}")
            for line in (r.message or '').splitlines():
                print(f"        {line}")
    passed = total - failed
    print(f"  -- {passed}/{total} passed")
    print(f"QF_SPEC_RESULT total={total} failed={failed}")
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
