"""Run declarative QF test specs.

Usage:
    python -m qf.testing examples/warehouse_erp/tests
    python -m qf.testing tests/qf_warehouse_erp.yaml --update-goldens
"""
from qf.testing.cli import main

raise SystemExit(main())
