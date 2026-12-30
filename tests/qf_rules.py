"""Regression gate for qf/db permission rule equations.

Run with the project virtualenv (no database is required)::

    .venv/bin/python tests/qf_rules.py

The gate proves:

* every registry table declares all four operations and parses safely;
* every field rule points at a real ``table.column``;
* the representative role/field decisions match Plan 17/18;
* unknown tables/operations, unknown fields and broken expressions deny; and
* the evaluator never falls back to Python ``eval``/``exec``.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import packs.healthcare.permissions  # noqa: F401  (register pack capabilities)
from hms.services.qf_permission_catalog import ALL_PERMISSIONS, DEFAULT_ROLE_PERMISSIONS
from hms.services import qf_rules
from hms.services.qf_rules import (OPERATIONS, allowed, coverage, evaluate,
                                   field_allowed, load_rules, table_registry,
                                   validate)

FAILURES: list[str] = []
CHECKS = 0


def check(label: str, condition: bool) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILURES.append(label)


def actor(role: str, ident: int = 1, is_db_admin: bool = False,
          permissions=None):
    bundle = (set(DEFAULT_ROLE_PERMISSIONS[role])
              if permissions is None else set(permissions))
    return SimpleNamespace(
        id=ident,
        role=SimpleNamespace(
            name=role,
            permissions={name: True for name in bundle},
            table_permissions={},
            module_permissions={},
            is_db_admin=is_db_admin,
        ),
    )


def main() -> int:
    rules = load_rules()
    registry = table_registry()
    table_rules = rules.get('rules') or {}
    field_rules = rules.get('fields') or {}

    # --- Registry coverage --------------------------------------------------
    check(f'expected 92 registry tables, found {len(registry)}',
          len(registry) == 92)
    check(f'expected 112 registry tables, found {len(registry)}',
          len(registry) == 112)
    check('rule tables must match the registry',
          set(table_rules) == set(registry))
    for table in sorted(registry):
        spec = table_rules.get(table) or {}
        for operation in OPERATIONS:
            expression = spec.get(operation)
            check(f'{table}.{operation} missing', bool(expression))

    errors = validate()
    check(f'validate() reported {len(errors)} errors: {errors[:5]}', not errors)

    summary = coverage()
    check('coverage table count', summary['tables'] == len(registry))
    check('coverage has no missing tables', not summary['missing_tables'])
    check('coverage read/create/update/delete',
          summary['operations'] == {op: len(registry) for op in OPERATIONS})
    check('coverage reports fields', summary['fields'] == len(field_rules))
    check('coverage is valid', summary['valid'] is True)
    print(f'coverage: {len(registry)} tables x {len(OPERATIONS)} operations; '
          f'{len(field_rules)} field rules '
          f"({summary['field_modes']['read']} read / "
          f"{summary['field_modes']['write']} write)")

    # Every capability named in an equation must exist in the catalogue.
    source = (ROOT / 'qf' / 'db' / 'permissions' / 'rules.yaml').read_text(
        encoding='utf-8')
    named = set(re.findall(r"actor\.has\('([^']+)'\)", source))
    unknown_permissions = sorted(named - set(ALL_PERMISSIONS))
    check(f'unknown capabilities in rules: {unknown_permissions}',
          not unknown_permissions)
    print(f'capabilities referenced: {len(named)}')

    # Every field rule must point at table.column and define a mode.
    for key, spec in field_rules.items():
        table, _, column = key.partition('.')
        check(f'{key}: table {table!r} not in registry', table in registry)
        check(f'{key}: column {column!r} missing',
              column in (registry.get(table) or frozenset()))
        check(f'{key}: no read/write mode',
              isinstance(spec, dict) and bool(set(spec) & {'read', 'write'}))
        for mode in spec:
            check(f'{key}: unknown mode {mode!r}', mode in ('read', 'write'))

    # --- Representative row decisions --------------------------------------
    doctor = actor('Doctor', 11)
    nurse = actor('Nurse', 12)
    reception = actor('Receptionist', 13)
    lab_tech = actor('Lab Technician', 14)
    blood_doctor = actor('Blood Bank Doctor', 15)
    admin = actor('Admin', 16, is_db_admin=True)

    # Patients: edit is ownership-scoped for non-admins.
    own = SimpleNamespace(created_by=11)
    other = SimpleNamespace(created_by=99)
    check('doctor may update a patient they registered',
          allowed('patients', 'update', doctor, own) is True)
    check('doctor may not update another clinician\'s patient',
          allowed('patients', 'update', doctor, other) is False)
    check('admin may update any patient',
          allowed('patients', 'update', admin, other) is True)
    check('receptionist may register patients',
          allowed('patients', 'create', reception) is True)
    check('receptionist may not delete patients',
          allowed('patients', 'delete', reception) is False)

    # Lab technician can work the blood bank; doctor can read but not edit.
    check('lab technician reads blood requests',
          allowed('blood_requests', 'read', lab_tech) is True)
    check('lab technician updates availability',
          field_allowed('blood_requests', 'availability', 'write',
                        lab_tech) is True)
    check('doctor reads blood requests',
          allowed('blood_requests', 'read', doctor) is True)
    check('doctor cannot update blood availability',
          field_allowed('blood_requests', 'availability', 'write',
                        doctor) is False)
    check('blood bank doctor updates availability',
          field_allowed('blood_requests', 'availability', 'write',
                        blood_doctor) is True)
    check('nurse cannot update blood availability',
          field_allowed('blood_requests', 'availability', 'write',
                        nurse) is False)

    # Prescribing is doctor-only at the field level even when the nurse may
    # create a medical record.
    check('nurse may create a medical record',
          allowed('medical_records', 'create', nurse) is True)
    check('nurse cannot write prescribed medications',
          field_allowed('medical_records', 'medications', 'write',
                        nurse) is False)
    check('doctor may write prescribed medications',
          field_allowed('medical_records', 'medications', 'write',
                        doctor) is True)
    check('nurse cannot read the medication list',
          field_allowed('medical_records', 'medications', 'read',
                        nurse) is False)

    # Payments: receptionist takes money; doctor has read-only billing.
    check('receptionist may create a payment',
          allowed('payments', 'create', reception) is True)
    check('receptionist may write paid_amount',
          field_allowed('billing', 'paid_amount', 'write',
                        reception) is True)
    check('doctor may not create a payment',
          allowed('payments', 'create', doctor) is False)
    check('doctor may not write paid_amount',
          field_allowed('billing', 'paid_amount', 'write', doctor) is False)
    check('doctor may read paid_amount',
          field_allowed('billing', 'paid_amount', 'read', doctor) is True)
    check('payments are immutable after creation',
          allowed('payments', 'update', reception) is False)
    check('a paid invoice is locked',
          allowed('billing', 'update', reception,
                  SimpleNamespace(payment_status='paid')) is False)
    check('an unpaid invoice is editable',
          allowed('billing', 'update', reception,
                  SimpleNamespace(payment_status='unpaid')) is True)

    # Codeword, role matrix and account status.
    check('doctor reads the patient codeword',
          field_allowed('patients', 'codeword', 'read', doctor) is True)
    check('receptionist cannot read the patient codeword',
          field_allowed('patients', 'codeword', 'read', reception) is False)
    check('lab technician cannot write the patient codeword',
          field_allowed('patients', 'codeword', 'write', lab_tech) is False)
    check('receptionist cannot write role_id',
          field_allowed('users', 'role_id', 'write', reception) is False)
    check('admin may write role_id',
          field_allowed('users', 'role_id', 'write', admin) is True)
    check('doctor may read role_id (staff directory)',
          field_allowed('users', 'role_id', 'read', doctor) is True)
    check('receptionist cannot deactivate a user account',
          field_allowed('users', 'active', 'write', reception) is False)
    check('password hashes are never readable',
          field_allowed('users', 'password_hash', 'read', admin) is False)
    check('admin may reset a password hash with reset_password',
          field_allowed('users', 'password_hash', 'write', admin) is True)
    check('non-admin cannot rewrite the role permission matrix',
          field_allowed('roles', 'permissions', 'write', doctor) is False)

    # Accounting core: master data is admin-only, operations follow billing
    # permissions, and reports are read-only for clinicians.
    check('receptionist may create an AR invoice',
          allowed('ar_invoices', 'create', reception) is True)
    check('receptionist may post a journal',
          allowed('journal_entries', 'create', reception) is True)
    check('receptionist may create a payment',
          allowed('gl_payments', 'create', reception) is True)
    check('receptionist cannot create a GL account',
          allowed('gl_accounts', 'create', reception) is False)
    check('receptionist cannot create a fiscal period',
          allowed('fiscal_periods', 'create', reception) is False)
    check('receptionist cannot create a tax code',
          allowed('tax_codes', 'create', reception) is False)
    check('doctor may read the chart of accounts',
          allowed('gl_accounts', 'read', doctor) is True)
    check('doctor cannot create a journal',
          allowed('journal_entries', 'create', doctor) is False)
    check('doctor cannot create a payment',
          allowed('gl_payments', 'create', doctor) is False)
    check('standard user cannot read the chart of accounts',
          allowed('gl_accounts', 'read', actor('User', 17)) is False)
    check('admin may create a chart of accounts entry',
          allowed('gl_accounts', 'create', admin) is True)

    # Triage / emergency fields.
    check('nurse may triage',
          field_allowed('encounters', 'triage_level', 'write', nurse) is True)
    check('receptionist may not triage',
          field_allowed('encounters', 'triage_level', 'write',
                        reception) is False)

    # Admin override.
    for table in ('patients', 'billing', 'blood_requests', 'system_settings',
                  'qrokflow_pages'):
        check(f'admin may read {table}', allowed(table, 'read', admin) is True)
        check(f'admin may delete {table}', allowed(table, 'delete', admin) is True)
    check('admin may write every checked field',
          all(field_allowed('billing', field, 'write', admin)
              for field in ('paid_amount', 'total_amount', 'services')))

    # --- Fail closed --------------------------------------------------------
    check('unknown table denies', allowed('not_a_table', 'read', admin) is False)
    check('unknown operation denies',
          allowed('patients', 'explode', admin) is False)
    check('empty operation denies', allowed('patients', '', admin) is False)
    check('invalid field mode denies',
          field_allowed('billing', 'paid_amount', 'delete', admin) is False)
    check('unknown field denies',
          field_allowed('billing', 'not_a_column', 'write', admin) is False)
    check('unknown table field denies',
          field_allowed('not_a_table', 'paid_amount', 'write',
                        admin) is False)

    broken = {'rules': {'patients': {'read': 'actor.has(',
                                    'create': "actor.has('create_patient')",
                                    'update': "actor.has('edit_patient')",
                                    'delete': "actor.role == 'Admin'"}},
              'fields': {}}
    check('broken expression denies',
          allowed('patients', 'read', admin, rules=broken) is False)
    check('broken expression is reported by validate',
          any('patients.read' in error for error in validate(broken)))
    check('runtime exception denies',
          evaluate("1 / 0", admin) is False)
    check('unknown function denies',
          evaluate("evil('x')", admin) is False)
    check('unknown name is reported by validate',
          any('unknown name' in error for error in validate({
              'rules': {'patients': {'read': 'actr.has(1)',
                                     'create': "actor.has('create_patient')",
                                     'update': "actor.has('edit_patient')",
                                     'delete': "actor.role == 'Admin'"}},
              'fields': {}})))

    # validate() must catch structural drift.
    drift = copy.deepcopy(rules)
    drift['rules']['patients'].pop('delete')
    drift['rules']['patients']['read'] = 'actor.has('
    drift['rules']['ghost_table'] = dict(drift['rules']['patients'])
    drift['fields']['patients.not_a_column'] = {'write': "actor.has('x')"}
    drift['fields']['ghost_table.codeword'] = {'read': "actor.has('x')"}
    drift['fields']['patients.codeword']['delete'] = "actor.has('x')"
    drift_errors = validate(drift)
    labels = ' | '.join(drift_errors)
    check('validate reports a missing operation',
          'patients: missing delete rule' in labels)
    check('validate reports a broken expression',
          'patients.read' in labels)
    check('validate reports an unknown table', 'ghost_table' in labels)
    check('validate reports an unknown column', 'not_a_column' in labels)
    check('validate reports an unknown field mode',
          'patients.codeword: unknown field mode' in labels)

    # --- No arbitrary Python execution -------------------------------------
    evaluator_source = Path(qf_rules.__file__).read_text(encoding='utf-8')
    check('evaluator must not call eval()',
          re.search(r'\beval\s*\(', evaluator_source) is None)
    check('evaluator must not call exec()',
          re.search(r'\bexec\s*\(', evaluator_source) is None)
    for forbidden in ('__import__', 'importlib', 'subprocess', 'os.system'):
        check(f'evaluator must not reference {forbidden}',
              forbidden not in evaluator_source)
    check('evaluator delegates to qf_language.safe_eval',
          'safe_eval' in evaluator_source)
    check('actor.has resolves without Python exposure',
          qf_rules.RuleActor(admin).has('view_patients') is True
          and qf_rules.RuleActor(doctor).has('not_a_permission') is False)

    print(f'checks: {CHECKS}')
    if FAILURES:
        print(f'FAILED ({len(FAILURES)}):')
        for failure in FAILURES:
            print(f'  - {failure}')
        return 1
    print('OK: qf/db permission rules')
    return 0


if __name__ == '__main__':
    sys.exit(main())
