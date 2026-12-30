"""Coarse CRUD permission gate proof.

Run with the project virtualenv::

    .venv/bin/python tests/qf_crud_permissions.py

Proves:
* ``qf/db/permissions/crud.yaml`` covers all 112 tables x 4 operations and 8 roles.
* Each role has allowed and denied sample reads and writes.
* Unknown tables, operations and roles fail closed with ``QFCrudError``.
* Admin breaks the glass for reads/writes; delete stays explicit.
* ``validate()`` catches unknown roles, duplicates, missing operations and
  empty reads.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services.qf_crud import (  # noqa: E402
    OPERATIONS, ROLES, QFCrudError, actor_role, allowed, coverage, load_crud,
    require, validate,
)


class Role:
    def __init__(self, name):
        self.name = name


class User:
    def __init__(self, role_name):
        self.role = Role(role_name)


def expect_error(func, fragment):
    try:
        func()
    except QFCrudError as exc:
        assert fragment in str(exc), (fragment, str(exc))
        return str(exc)
    raise AssertionError(f'expected QFCrudError containing {fragment!r}')


tables = load_crud()

# --- shape and coverage ----------------------------------------------------
assert len(tables) == 92, len(tables)
assert len(tables) == 112, len(tables)
assert len(ROLES) == 8, ROLES
assert OPERATIONS == ('read', 'create', 'update', 'delete')
assert list(tables) == sorted(tables), 'crud.yaml tables must be sorted'
for name, spec in tables.items():
    assert set(spec) == set(OPERATIONS), (name, sorted(spec))
    for operation in OPERATIONS:
        assert isinstance(spec[operation], list), (name, operation)
        assert len(spec[operation]) == len(set(spec[operation])), (name, operation)
    assert spec['read'], f'{name} has no readable role'

errors = validate()
assert errors == [], errors
print(f'OK {len(tables)} tables x {len(OPERATIONS)} operations x {len(ROLES)} roles')

cov = coverage()
assert cov['tables'] == 92, cov
assert cov['roles'] == 8 and cov['operations'] == 4, cov
assert cov['tables_with_operation']['read'] == 92, cov
assert cov['tables'] == 112, cov
assert cov['roles'] == 8 and cov['operations'] == 4, cov
assert cov['tables_with_operation']['read'] == 112, cov
assert all(cov['tables_with_operation'][op] > 0 for op in OPERATIONS), cov
assert cov['unguarded_tables'] == ['audit_logs'], cov['unguarded_tables']
assert cov['allow_pairs'] >= 600, cov
print(f"OK coverage {cov['tables_with_operation']} unguarded={cov['unguarded_tables']}")

# --- actor shapes ----------------------------------------------------------
assert actor_role('Doctor') == 'Doctor'
assert actor_role({'role': 'Nurse'}) == 'Nurse'
assert actor_role({'role': {'name': 'Pharmacist'}}) == 'Pharmacist'
assert actor_role(User('Lab Technician')) == 'Lab Technician'
assert actor_role(None) is None

# --- per-role sample matrix ------------------------------------------------
SAMPLES = {
    'Admin': {
        'allow_read': 'system_settings', 'deny_read': None,
        'allow_write': ('users', 'update'), 'deny_write': None,
    },
    'Doctor': {
        'allow_read': 'patients', 'deny_read': 'system_settings',
        'allow_write': ('medical_records', 'update'),
        'deny_write': ('system_settings', 'update'),
    },
    'Nurse': {
        'allow_read': 'nursing_orders', 'deny_read': 'system_settings',
        'allow_write': ('nursing_orders', 'create'),
        'deny_write': ('medical_records', 'update'),
    },
    'Receptionist': {
        'allow_read': 'billing', 'deny_read': 'medical_records',
        'allow_write': ('billing', 'create'),
        'deny_write': ('medical_records', 'create'),
    },
    'Lab Technician': {
        'allow_read': 'laboratory_tests', 'deny_read': 'billing',
        'allow_write': ('laboratory_tests', 'update'),
        'deny_write': ('patients', 'create'),
    },
    'Blood Bank Doctor': {
        'allow_read': 'blood_requests', 'deny_read': 'laboratory_tests',
        'allow_write': ('blood_requests', 'update'),
        'deny_write': ('medical_records', 'create'),
    },
    'Pharmacist': {
        'allow_read': 'pharmacy_stock', 'deny_read': 'laboratory_tests',
        'allow_write': ('pharmacy_stock', 'update'),
        'deny_write': ('patients', 'create'),
    },
    'User': {
        'allow_read': 'patients', 'deny_read': 'medical_records',
        'allow_write': ('form_submissions', 'create'),
        'deny_write': ('patients', 'create'),
    },
}
for role, sample in SAMPLES.items():
    assert allowed(sample['allow_read'], 'read', role), (role, 'read allow')
    if sample['deny_read']:
        assert not allowed(sample['deny_read'], 'read', role), (role, 'read deny')
    table, operation = sample['allow_write']
    assert allowed(table, operation, role), (role, table, operation, 'write allow')
    if sample['deny_write']:
        table, operation = sample['deny_write']
        assert not allowed(table, operation, role), (role, table, operation, 'write deny')
print('OK all 8 roles have sample allowed and denied reads/writes')

# --- Admin override, with explicit deletes ---------------------------------
admin = User('Admin')
for name in tables:
    for operation in ('read', 'create', 'update'):
        assert allowed(name, operation, admin), (name, operation)
    expected_delete = 'Admin' in tables[name]['delete']
    assert allowed(name, 'delete', admin) is expected_delete, name
assert allowed('patients', 'read', admin)
assert not allowed('patients', 'delete', admin), 'no patient delete path'
assert allowed('catalogs', 'delete', admin), 'explicit catalog delete'
print('OK Admin override for read/create/update; deletes stay explicit')

# --- unknown table / operation / role fail closed --------------------------
assert expect_error(lambda: allowed('ghost_table', 'read', 'Admin'),
                    'unknown table')
assert expect_error(lambda: allowed('patients', 'write', 'Admin'),
                    'unknown operation')
assert expect_error(lambda: allowed('patients', 'read', 'Wizard'),
                    'unknown role')
assert expect_error(lambda: allowed('patients', 'read', None),
                    'actor has no role')
assert expect_error(lambda: require('patients', 'delete', 'Doctor'),
                    'may not delete')
assert require('patients', 'read', 'Doctor') is None
print('OK unknown table/operation/role fail closed; require() raises')

# --- validator catches a broken contract -----------------------------------
with tempfile.TemporaryDirectory() as tmp:
    bad = Path(tmp) / 'crud.yaml'
    bad.write_text(
        'version: 1\n'
        'tables:\n'
        '  patients:\n'
        '    read: [Admin, Wizard, Wizard]\n'
        '    create: [Admin]\n'
        '    delete: []\n'
        '  ghost_table:\n'
        '    read: []\n'
        '    create: []\n'
        '    update: []\n'
        '    delete: []\n',
        encoding='utf-8',
    )
    bad_errors = validate(path=bad)
    joined = '\n'.join(bad_errors)
    assert 'unknown table' in joined, joined
    assert "unknown role 'Wizard'" in joined, joined
    assert "duplicate role 'Wizard'" in joined, joined
    assert 'missing update operation' in joined, joined
    assert 'read must not be empty' in joined, joined
print('OK validate() catches unknown role/table, duplicates, missing op, empty read')

print('\nCRUD COVERAGE:', cov)
print('VALIDATION:', errors or 'clean')
print('QF CRUD PERMISSIONS PASSED')
