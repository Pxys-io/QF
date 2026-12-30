"""QF declarative app testing SDK.

Public API:
    QFAppHarness        - isolated temp app/DB harness
    Actor               - login/permission actor helper
    freeze_time         - deterministic clock context manager
    run_yaml_specs      - load and run declarative YAML test specs
    run_permission_matrix - generate/assert permission matrix
    SnapshotStore       - golden/contract snapshot storage
"""
from .harness import QFAppHarness, Actor, freeze_time
from .runner import run_yaml_specs, run_permission_matrix, SnapshotStore, TestFailure

__all__ = [
    'QFAppHarness', 'Actor', 'freeze_time',
    'run_yaml_specs', 'run_permission_matrix', 'SnapshotStore', 'TestFailure',
]
