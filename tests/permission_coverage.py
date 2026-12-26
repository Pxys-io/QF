"""Durable Qrokflow permission coverage audit.

This test is deliberately pure metadata: it reads every page YAML and the
permission catalogue, never the database and never a feature module.  It is the
regression gate for Plan 17 and the numbers quoted in Plan 18.

Run with the project virtualenv::

    .venv/bin/python tests/permission_coverage.py

It fails with a readable list when a sensitive field loses its guard, when a
key policy (blood availability, prescribing, payment, role matrix) is weakened,
or when a page action/command stops declaring a permission.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services.qf_permission_catalog import (  # noqa: E402
    ALL_PERMISSIONS, DEFAULT_ROLE_PERMISSIONS, PERMISSION_GROUPS,
)
from scripts.permission_report import (  # noqa: E402
    SENSITIVE, collect, guard_names, has_guard, iter_fields, load_pages,
    spec_names,
)

from hms.services.qf_connectors import load_packs  # noqa: E402
load_packs()

ROLE_ORDER = (
    'Admin', 'Doctor', 'Nurse', 'Receptionist', 'Lab Technician',
    'Blood Bank Doctor', 'Pharmacist', 'User',
)

# Baseline at the time this gate was introduced.  Counts may grow; they may not
# silently fall.  Improve the definitions and then raise the baseline.
BASELINE = {
    'pages': 33,
    'views': 208,
    'fields': 761,
    'guarded_fields': 243,
    'sensitive_fields': 71,
    'page_actions': 134,
    'guarded_actions': 134,
    'native_commands': 36,
    'guarded_commands': 36,
    'query_specs': 155,
    'guarded_queries': 155,
}

FAILURES: list[str] = []
COUNTS = {
    'sensitive': 0,
    'sensitive_guarded': 0,
    'prescription_fields': 0,
    'blood_fields': 0,
    'payment_fields': 0,
    'role_matrix_fields': 0,
}


def fail(message: str) -> None:
    FAILURES.append(message)


def field_permissions(field: dict) -> set[str]:
    return guard_names(field)


def check_field_policy(field: dict, inherited_perms: frozenset[str],
                       expected: str, label: str) -> bool:
    perms = set(inherited_perms) | field_permissions(field)
    if expected not in perms:
        fail(f'{label}: field {field.get("key")!r} does not require {expected} '
             f'(declares {sorted(perms) or "no permission"})')
        return False
    return True


def audit_sensitive(pages) -> None:
    for path, data in pages:
        for view_key, view in (data.get('views') or {}).items():
            for field, guarded, perms, field_path in iter_fields(
                    view.get('fields')):
                key = str(field.get('key') or '')
                if key not in SENSITIVE:
                    continue
                COUNTS['sensitive'] += 1
                if guarded:
                    COUNTS['sensitive_guarded'] += 1
                else:
                    fail(f'sensitive field unguarded: '
                         f'{path.name}:{view_key}:{".".join(field_path)}')


def audit_actions_and_commands(pages) -> None:
    for path, data in pages:
        for name, action in (data.get('actions') or {}).items():
            if not has_guard(action):
                fail(f'page action unguarded: {path.name}:{name}')
        for name, spec in (data.get('commands') or {}).items():
            if not has_guard(spec):
                fail(f'native command unguarded: {path.name}:{name}')
        for name, spec in (data.get('queries') or {}).items():
            if not has_guard(spec):
                fail(f'page query unguarded: {path.name}:{name}')


def audit_blood_availability(pages) -> None:
    """Blood availability is editable only with manage_blood_availability."""
    for path, data in pages:
        if path.name != 'clinical_bloodbank.yaml':
            continue
        for view_key, view in (data.get('views') or {}).items():
            for field, _guarded, perms, field_path in iter_fields(
                    view.get('fields')):
                if field.get('key') != 'availability':
                    continue
                COUNTS['blood_fields'] += 1
                check_field_policy(field, perms, 'manage_blood_availability',
                                   f'blood availability {view_key}:'
                                   f'{".".join(field_path)}')
    if COUNTS['blood_fields'] == 0:
        fail('blood availability policy: no availability field found')


def audit_prescribing(pages) -> None:
    """Prescription entry fields require prescribe_medication."""
    scope = {'clinical_records.yaml', 'clinical_medications.yaml'}
    for path, data in pages:
        if path.name not in scope:
            continue
        for view_key, view in (data.get('views') or {}).items():
            for field, _guarded, perms, field_path in iter_fields(
                    view.get('fields')):
                key = str(field.get('key') or '')
                is_prescription = 'medications' in field_path or \
                    key.startswith('medication_')
                if not is_prescription:
                    continue
                COUNTS['prescription_fields'] += 1
                check_field_policy(field, perms, 'prescribe_medication',
                                   f'prescribing {path.name}:{view_key}:'
                                   f'{".".join(field_path)}')
    if COUNTS['prescription_fields'] == 0:
        fail('prescribing policy: no prescription field found')


def audit_payment(pages) -> None:
    """Payment amount/method are editable only with process_payment."""
    for path, data in pages:
        if path.name != 'financial_billing.yaml':
            continue
        views = data.get('views') or {}
        checks = (
            ('billing.payment', {'payment_amount', 'payment_method'}),
            ('billing.edit', {'paid_amount'}),
        )
        for view_key, keys in checks:
            for field, _guarded, perms, field_path in iter_fields(
                    (views.get(view_key) or {}).get('fields')):
                if field.get('key') not in keys:
                    continue
                COUNTS['payment_fields'] += 1
                check_field_policy(field, perms, 'process_payment',
                                   f'payment {view_key}:'
                                   f'{".".join(field_path)}')
    if COUNTS['payment_fields'] == 0:
        fail('payment policy: no payment amount field found')


def audit_role_matrix(pages) -> None:
    """Role and permission administration requires manage_roles."""
    for path, data in pages:
        if path.name not in {'system_admin.yaml', 'staff_directory.yaml'}:
            continue
        views = data.get('views') or {}
        tabs = (data.get('page') or {}).get('tabs') or []
        for tab in tabs:
            view_key = str(tab.get('view') or '')
            if view_key in ('system.permissions', 'system.roles',
                            'staff.role_new', 'staff.role_edit'):
                names = set(spec_names(tab.get('permission'))) | \
                    set(spec_names(tab.get('permissions'))) | \
                    set(spec_names(tab.get('all_permissions')))
                if 'manage_roles' not in names:
                    fail(f'role matrix tab {path.name}:{tab.get("key")} '
                         f'does not require manage_roles')
        for action_key, action in (data.get('actions') or {}).items():
            if action_key in ('system.role.permissions', 'staff.role.create',
                              'staff.role.update'):
                names = set(spec_names(action.get('permission'))) | \
                    set(spec_names(action.get('permissions'))) | \
                    set(spec_names(action.get('all_permissions')))
                if 'manage_roles' not in names:
                    fail(f'role matrix action {path.name}:{action_key} '
                         f'does not require manage_roles')
        for view_key in ('system.permissions', 'staff.role_new', 'staff.role_edit'):
            for field, _guarded, perms, field_path in iter_fields(
                    (views.get(view_key) or {}).get('fields')):
                if field.get('key') not in ('permissions', 'role_id'):
                    continue
                COUNTS['role_matrix_fields'] += 1
                check_field_policy(field, perms, 'manage_roles',
                                   f'role matrix {view_key}:'
                                   f'{".".join(field_path)}')
    if COUNTS['role_matrix_fields'] == 0:
        fail('role matrix policy: no permission/role field found')


def print_file_coverage(stats: dict) -> None:
    print('  per-file coverage:')
    for fname, counts in sorted(stats['files'].items(),
                                key=lambda item: item[0]):
        if not counts['fields']:
            continue
        pct = counts['guarded'] / counts['fields'] * 100
        print(f"    {fname:42s} guarded {counts['guarded']:3d}/"
              f"{counts['fields']:3d} ({pct:5.1f}%)  "
              f"sensitive {counts['sensitive']:2d}")


def print_role_coverage(stats: dict) -> None:
    print('  per-role coverage (default role bundles):')
    total = len(ALL_PERMISSIONS)
    for role in ROLE_ORDER:
        perms = DEFAULT_ROLE_PERMISSIONS[role]
        pages = len(stats['role_pages'][role])
        groups = ', '.join(
            f'{group}={sum(1 for name in names if name in perms)}'
            for group, names in PERMISSION_GROUPS.items()
            if any(name in perms for name in names)
        )
        print(f'    {role:18s} {len(perms):3d}/{total} capabilities '
              f'({len(perms) / total * 100:5.1f}%), pages {pages}/'
              f'{stats["pages"]}')
        print(f'      {groups}')


def main() -> int:
    pages = load_pages()
    stats = collect()

    audit_sensitive(pages)
    audit_actions_and_commands(pages)
    audit_blood_availability(pages)
    audit_prescribing(pages)
    audit_payment(pages)
    audit_role_matrix(pages)

    for key, minimum in BASELINE.items():
        actual = stats[key]
        if actual < minimum:
            fail(f'coverage regressed: {key} is {actual}, baseline is {minimum}')

    if stats['sensitive_unguarded']:
        for item in stats['sensitive_unguarded']:
            fail(f'sensitive field unguarded: {item}')

    print('QROKFLOW PERMISSION COVERAGE TEST')
    print(f"  pages parsed: {stats['pages']} "
          f"(+ shared library)   views: {stats['views']}")
    print(f"  fields: {stats['fields']}   guarded: {stats['guarded_fields']} "
          f"({stats['guarded_fields'] / stats['fields'] * 100:.1f}%)")
    print(f"  sensitive field guards: {COUNTS['sensitive_guarded']}/"
          f"{COUNTS['sensitive']}")
    print(f"  page actions guarded: {stats['guarded_actions']}/"
          f"{stats['page_actions']}")
    print(f"  native commands guarded: {stats['guarded_commands']}/"
          f"{stats['native_commands']}")
    print(f"  page queries guarded: {stats['guarded_queries']}/"
          f"{stats['query_specs']}")
    print(f"  key policy fields: blood {COUNTS['blood_fields']}, "
          f"prescribing {COUNTS['prescription_fields']}, "
          f"payment {COUNTS['payment_fields']}, "
          f"role matrix {COUNTS['role_matrix_fields']}")
    print_file_coverage(stats)
    print_role_coverage(stats)

    if FAILURES:
        print('\nFAILURES:')
        for item in FAILURES:
            print('  - ' + item)
        print(f'\n{len(FAILURES)} permission coverage failure(s).')
        return 1
    print('\nOK permission coverage, key policies and action/command guards')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
