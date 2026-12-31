"""QF declarative app testing SDK.

Public API:
    QFAppHarness      - isolated app builder / test client
    Actor             - authenticated actor (role/permissions)
    run_spec_file     - run a declarative YAML test spec
    run_specs         - run spec files/dirs
    freeze_time       - deterministic clock context manager
    assert_golden     - golden snapshot assertion
    permission_matrix_cases - generate fail-closed permission cases
"""
from qf.testing.harness import Actor, QFAppHarness, freeze_time
from qf.testing.golden import assert_golden
from qf.testing.matrix import permission_matrix_cases
from qf.testing.spec import run_spec_file, run_specs

__all__ = [
    'Actor', 'QFAppHarness', 'freeze_time',
    'assert_golden', 'permission_matrix_cases',
    'run_spec_file', 'run_specs',
]
