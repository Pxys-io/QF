#!/usr/bin/env python3
"""Development management commands for HealthOS / HMS.

Usage:
    python manage.py init-db            # create schema + seed baseline data
    python manage.py reset-db           # DROP everything, recreate and seed
    python manage.py seed               # auto-migrate, then seed baseline data
    python manage.py schema-check       # diff QF YAML against the database
    python manage.py schema-sync        # apply safe QF schema changes
    python manage.py schema-migration-status   # applied/pending migration specs
    python manage.py schema-migrate     # apply pending migration specs
    python manage.py create-admin       # create (or reset) the admin account
    python manage.py shell              # open a Python shell with the app context

    python manage.py pack-list --root <project>
    python manage.py pack-install <path|archive|url|name> --root <project>
    python manage.py pack-validate [path|--root <project>]
    python manage.py pack-lock --root <project>
    python manage.py pack-uninstall <name> --root <project> [--keep-data|--drop-data]
    python manage.py pack-upgrade <name> --root <project> [--version <constraint>]
    python manage.py pack-export <name|pack-dir> --output <archive>
    python manage.py pack-import <archive> --root <project>
    python manage.py pack-enable|pack-disable <name> --root <project>
    python manage.py pack-registry-list [--registry <dir|url>]
"""

import argparse
import os
import sys

from hms import create_app
from hms.extensions import db

DEFAULT_ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin')
DEFAULT_ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', 'admin123')
DEFAULT_ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', 'admin@healthos.local')


DEFAULT_MODULES = [
    ('core', 'Core', 'Dynamic tables, metadata and system administration', 'fas fa-database', '#0d6efd'),
    ('patient_management', 'Patient Management', 'Patient registration and records', 'fas fa-users', '#198754'),
    ('clinical_operations', 'Clinical Operations', 'Appointments, medical records and labs', 'fas fa-stethoscope', '#dc3545'),
    ('staff_management', 'Staff Management', 'Users, roles and permissions', 'fas fa-user-md', '#6f42c1'),
    ('financial_management', 'Financial Management', 'Billing, payments and invoices', 'fas fa-dollar-sign', '#fd7e14'),
    ('reporting', 'Reporting', 'Operational and financial reports', 'fas fa-chart-bar', '#20c997'),
    ('forms', 'Forms', 'Dynamic form builder and submissions', 'fas fa-file-alt', '#0dcaf0'),
    ('system_management', 'System Management', 'Modules, menus and quick actions', 'fas fa-cog', '#6c757d'),
]

DEFAULT_MENU = [
    {
        'name': 'dashboard', 'display_name': 'Dashboard', 'icon': 'fas fa-tachometer-alt',
        'menu_type': 'link', 'action_type': 'route', 'action_target': 'dashboard', 'sort_order': 0,
    },
    {
        'name': 'patients', 'display_name': 'Patients', 'icon': 'fas fa-users',
        'menu_type': 'dropdown', 'sort_order': 1,
        'children': [
            {'name': 'patient_list', 'display_name': 'Patient List', 'icon': 'fas fa-list', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'patients.list_patients'},
            {'name': 'new_patient', 'display_name': 'New Patient', 'icon': 'fas fa-plus', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'patients.create_patient'},
        ],
    },
    {
        'name': 'clinical', 'display_name': 'Clinical', 'icon': 'fas fa-stethoscope',
        'menu_type': 'dropdown', 'sort_order': 2,
        'children': [
            {'name': 'appointments', 'display_name': 'Appointments', 'icon': 'fas fa-calendar-alt', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.appointments'},
            {'name': 'medical_records', 'display_name': 'Medical Records', 'icon': 'fas fa-file-medical', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.medical_records'},
            {'name': 'lab_tests', 'display_name': 'Lab Tests', 'icon': 'fas fa-vial', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.lab_tests'},
        ],
    },
    {
        'name': 'staff', 'display_name': 'Staff', 'icon': 'fas fa-user-md',
        'menu_type': 'dropdown', 'sort_order': 3,
        'children': [
            {'name': 'staff_list', 'display_name': 'Staff List', 'icon': 'fas fa-users', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_users'},
            {'name': 'roles', 'display_name': 'Roles & Permissions', 'icon': 'fas fa-user-tag', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_roles'},
        ],
    },
    {
        'name': 'financial', 'display_name': 'Financial', 'icon': 'fas fa-dollar-sign',
        'menu_type': 'dropdown', 'sort_order': 4,
        'children': [
            {'name': 'billing', 'display_name': 'Billing', 'icon': 'fas fa-file-invoice-dollar', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'financial.billing'},
        ],
    },
    {
        'name': 'reports', 'display_name': 'Reports', 'icon': 'fas fa-chart-bar',
        'menu_type': 'dropdown', 'sort_order': 5,
        'children': [
            {'name': 'all_reports', 'display_name': 'All Reports', 'icon': 'fas fa-chart-bar', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.reports'},
            {'name': 'financial_report', 'display_name': 'Financial Report', 'icon': 'fas fa-chart-line', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.financial_report'},
            {'name': 'patient_activity', 'display_name': 'Patient Reports', 'icon': 'fas fa-users', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.patient_activity'},
        ],
    },
    {
        'name': 'forms', 'display_name': 'Forms', 'icon': 'fas fa-file-alt',
        'menu_type': 'dropdown', 'sort_order': 6,
        'children': [
            {'name': 'all_forms', 'display_name': 'All Forms', 'icon': 'fas fa-list', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'forms.forms_list'},
            {'name': 'create_form', 'display_name': 'Create Form', 'icon': 'fas fa-plus', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'forms.create_form'},
        ],
    },
    {
        'name': 'administration', 'display_name': 'Administration', 'icon': 'fas fa-cog',
        'menu_type': 'dropdown', 'sort_order': 7,
        'children': [
            {'name': 'table_builder', 'display_name': 'Table Builder', 'icon': 'fas fa-magic', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'core.table_builder'},
            {'name': 'dynamic_tables', 'display_name': 'Dynamic Tables', 'icon': 'fas fa-table', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'core.meta_tables'},
            {'name': 'user_roles', 'display_name': 'User Roles', 'icon': 'fas fa-user-shield', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'staff.list_roles'},
            {'name': 'module_management', 'display_name': 'Module Management', 'icon': 'fas fa-cubes', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.list_modules'},
            {'name': 'quick_actions', 'display_name': 'Quick Actions', 'icon': 'fas fa-bolt', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.manage_quick_actions'},
            {'name': 'menu_management', 'display_name': 'Menu Management', 'icon': 'fas fa-bars', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'system.manage_menu_items'},
        ],
    },
]


DEFAULT_CLINICS = [
    ('general_medicine', 'General Medicine', '09:00', '17:00', 30, '0,1,2,3,4'),
    ('pediatrics', 'Pediatrics', '09:00', '16:00', 30, '0,1,2,3,4'),
    ('cardiology', 'Cardiology', '10:00', '16:00', 45, '0,1,3,4'),
    ('dermatology', 'Dermatology', '09:30', '15:30', 20, '1,2,3,4'),
    ('orthopedics', 'Orthopedics', '08:30', '15:00', 30, '0,2,4'),
]

DEFAULT_QUICK_ACTIONS = [
    ('new_patient', 'New Patient', 'fas fa-user-plus', 'primary', 'route', 'patients.create_patient', 0),
    ('new_appointment', 'New Appointment', 'fas fa-calendar-plus', 'success', 'route', 'clinical.create_appointment', 1),
    ('new_bill', 'New Bill', 'fas fa-file-invoice-dollar', 'warning', 'route', 'financial.create_bill', 2),
    ('create_form', 'Create Form', 'fas fa-file-alt', 'info', 'route', 'forms.create_form', 3),
]


def seed_roles():
    from hms.models import Role
    from hms.services.qf_permission_catalog import (DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS,
                             DB_ADMIN_ROLES)

    created = 0
    for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=name).first()
        if not role:
            role = Role(name=name, is_system_role=True,
                        table_permissions={}, module_permissions={})
            db.session.add(role)
            created += 1
        role.description = ROLE_DESCRIPTIONS.get(name, role.description)
        role.permissions = {permission: True for permission in sorted(permission_names)}
        role.is_db_admin = name in DB_ADMIN_ROLES
        role.is_system_role = True
    db.session.commit()
    print(f"  roles: {created} created, {len(DEFAULT_ROLE_PERMISSIONS)} total (permissions synced)")


def seed_admin():
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash

    role = Role.query.filter_by(name='Admin').first()
    if not role:
        raise RuntimeError('Admin role missing; run seed first')

    user = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME).first()
    if not user:
        user = User(
            username=DEFAULT_ADMIN_USERNAME,
            email=DEFAULT_ADMIN_EMAIL,
            password_hash=generate_password_hash(DEFAULT_ADMIN_PASSWORD),
            first_name='System',
            last_name='Administrator',
            employee_id='EMP-0001',
            role_id=role.id,
            active=True,
        )
        db.session.add(user)
        print(f"  admin user: created ({DEFAULT_ADMIN_USERNAME} / {DEFAULT_ADMIN_PASSWORD})")
    else:
        user.password_hash = generate_password_hash(DEFAULT_ADMIN_PASSWORD)
        user.active = True
        user.role_id = role.id
        print(f"  admin user: password reset ({DEFAULT_ADMIN_USERNAME} / {DEFAULT_ADMIN_PASSWORD})")
    db.session.commit()


def seed_modules():
    from hms.models import Module

    created = 0
    for order, (name, display_name, description, icon, color) in enumerate(DEFAULT_MODULES):
        if not Module.query.filter_by(name=name).first():
            db.session.add(Module(
                name=name, display_name=display_name, description=description,
                icon=icon, color=color, sort_order=order, is_active=True,
            ))
            created += 1
    db.session.commit()
    print(f"  modules: {created} created, {len(DEFAULT_MODULES)} total")


def seed_menu():
    from hms.models import MenuItem

    if MenuItem.query.count():
        print("  menu: already populated, skipped")
        return

    def add_item(data, parent_id=None, order=0):
        item = MenuItem(
            name=data['name'],
            display_name=data['display_name'],
            icon=data.get('icon', 'fas fa-circle'),
            menu_type=data['menu_type'],
            action_type=data.get('action_type'),
            action_target=data.get('action_target'),
            parent_id=parent_id,
            sort_order=data.get('sort_order', order),
            is_active=True,
        )
        db.session.add(item)
        db.session.flush()
        for child_order, child in enumerate(data.get('children', [])):
            add_item(child, parent_id=item.id, order=child_order)

    for order, item in enumerate(DEFAULT_MENU):
        add_item(item, order=order)
    db.session.commit()
    print(f"  menu: {MenuItem.query.count()} items created")


def seed_quick_actions():
    from hms.models import QuickAction

    if QuickAction.query.count():
        print("  quick actions: already populated, skipped")
        return

    for order, (name, display_name, icon, color, action_type, target, sort_order) in enumerate(DEFAULT_QUICK_ACTIONS):
        db.session.add(QuickAction(
            name=name, display_name=display_name, icon=icon, color=color,
            action_type=action_type, action_target=target, sort_order=sort_order,
            is_active=True,
        ))
    db.session.commit()
    print(f"  quick actions: {len(DEFAULT_QUICK_ACTIONS)} created")


def seed_meta_tables():
    from hms.services.qf_dynamic import ensure_meta_tables_exist
    ensure_meta_tables_exist()
    print("  meta tables: ensured")



def seed_clinics():
    from hms.models import Clinic
    created = 0
    for name, display_name, open_time, close_time, slot, days in DEFAULT_CLINICS:
        clinic = Clinic.query.filter_by(name=name).first()
        if not clinic:
            clinic = Clinic(name=name, display_name=display_name,
                            open_time=open_time, close_time=close_time,
                            slot_minutes=slot, working_days=days, is_active=True)
            db.session.add(clinic)
            created += 1
    db.session.commit()
    print(f"  clinics: {created} created, {len(DEFAULT_CLINICS)} total")


def seed_demo_doctor():
    from hms.models import Clinic, Role, User
    from werkzeug.security import generate_password_hash

    role = Role.query.filter_by(name='Doctor').first()
    if not role:
        return
    clinic = Clinic.query.filter_by(name='general_medicine').first()
    doctor_role_users = User.query.filter_by(role_id=role.id).all()
    if doctor_role_users:
        for user in doctor_role_users:
            if not user.department_id and clinic:
                user.department_id = clinic.id
            if not user.doctor_level:
                user.doctor_level = 'specialist'
        db.session.commit()
        print("  doctor: existing doctor profile updated")
        return
    user = User(
        username='doctor', email='doctor@hms.local',
        password_hash=generate_password_hash('doctor123'),
        first_name='Demo', last_name='Doctor', employee_id='EMP-0002',
        role_id=role.id, department_id=clinic.id if clinic else None,
        doctor_level='consultant', active=True,
    )
    db.session.add(user)
    db.session.commit()
    print("  doctor: created demo doctor (doctor / doctor123)")


def seed_workflows():
    from hms.models import User
    from hms.services.qf_workflow import sync_definitions

    admin = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME).first()
    definitions = sync_definitions(actor_id=admin.id if admin else None)
    db.session.commit()
    print(f"  workflows: {len(definitions)} definitions synced")


def seed_pages():
    from hms.models import User
    from hms.services.pages import sync_pages

    admin = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME).first()
    pages = sync_pages(actor_id=admin.id if admin else None)
    db.session.commit()
    print(f"  Qrokflow pages: {len(pages)} definitions synced")


def seed_all():
    import os
    profile = os.environ.get('QF_SEED_PROFILE', '')
    seed_roles()
    seed_admin()
    if profile in ('warehouse', 'oncology'):
        # Vertical-neutral demo: no healthcare clinics, patients or clinical
        # meta tables. The QF-only project supplies its own pages/schema.
        seed_modules()
        seed_menu()
        seed_quick_actions()
        seed_workflows()
        seed_pages()
        _apply_installed_pack_seeds()
        return
    seed_clinics()
    seed_demo_doctor()
    seed_modules()
    seed_menu()
    seed_quick_actions()
    seed_meta_tables()
    seed_workflows()
    seed_pages()
    _apply_installed_pack_seeds()


def init_db(reset=False):
    import hms.models  # noqa: F401 - register metadata

    with create_app(auto_migrate=False).app_context():
        from sqlalchemy import inspect

        from hms.services.qf_schema import ensure_schema

        if reset:
            print("Dropping all tables...")
            # SQLite enforces FKs per connection; disable them for the drop so
            # parent tables can be removed before children.
            with db.engine.begin() as conn:
                if db.engine.dialect.name == 'sqlite':
                    conn.exec_driver_sql('PRAGMA foreign_keys=OFF')
                db.metadata.drop_all(bind=conn)
                # Dynamic tables and engine bookkeeping live outside
                # db.metadata, so remove leftovers.
                remaining = inspect(conn).get_table_names()
                for table_name in remaining:
                    conn.exec_driver_sql(f'DROP TABLE IF EXISTS "{table_name}"')
                if db.engine.dialect.name == 'sqlite':
                    conn.exec_driver_sql('PRAGMA foreign_keys=ON')

        result = ensure_schema(db.engine)
        print(f"QF schema: {len(result['tables_created'])} table(s) created, "
              f"{len(result['indexes_created'])} index(es) created")

        print("Seeding baseline data...")
        seed_all()
        print("\nDone.")
        print(f"  database: {db.engine.url}")
        print(f"  login:    {DEFAULT_ADMIN_USERNAME} / {DEFAULT_ADMIN_PASSWORD}")


def schema_check():
    """Diff the YAML schema against the configured database."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_schema import diff_schema, load_schema

        diff = diff_schema(db.engine, load_schema())
        print(f'  database: {db.engine.url}')
        print(f'  missing tables:             {len(diff["missing_tables"])}')
        print(f'  extra tables:               {len(diff["extra_tables"])}')
        print(f'  tables with missing cols:   {len(diff["missing_columns"])}')
        print(f'  tables with extra cols:     {len(diff["extra_columns"])}')
        print(f'  missing indexes:            {len(diff["missing_indexes"])}')
        print(f'  missing unique constraints: '
              f'{len(diff["missing_unique_constraints"])}')
        print(f'  type mismatches:            {len(diff["type_mismatches"])}')
        print(f'  nullability mismatches:     '
              f'{len(diff["nullability_mismatches"])}')
        dirty = any((
            diff['missing_tables'], diff['missing_columns'],
            diff['missing_indexes'], diff['missing_unique_constraints'],
            diff['type_mismatches'], diff['nullability_mismatches'],
        ))
        if dirty:
            print('QF schema is out of sync; run `manage.py schema-sync`.')
            return 1
        print('QF schema is in sync.')
        return 0


def schema_sync(destructive=False):
    """Apply safe QF schema changes; never drops application data."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_schema import auto_migrate

        result = auto_migrate(db.engine, allow_destructive=destructive)
        print(f'  applied: {result["applied"]} change(s)')
        for change in result['changes']:
            print(f'    + {change}')
        for skipped in result['skipped']:
            print(f'    ! skipped: {skipped}')
        if not result['applied']:
            print('QF schema is already in sync.')
        return 0


def schema_migrate(destructive=False):
    """Apply pending declarative migrations through the QF engine."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_migrations import apply

        result = apply(db.engine, allow_destructive=destructive)
        print(f'  database: {db.engine.url}')
        print(f'  applied: {len(result["applied"])} migration(s)')
        for migration_id in result['applied']:
            print(f'    + {migration_id}')
        for skipped in result['skipped']:
            print(f'    ~ skipped {skipped["id"]}: {skipped["reason"]}')
        for failed in result['failed']:
            print(f'    ! failed {failed["id"]}: {failed["error"]}')
        if not result['applied'] and not result['failed'] and not result['skipped']:
            print('All migration specs are already applied.')
        if result['failed']:
            return 1
        if result['skipped']:
            print('Pending destructive migration not applied; pass '
                  '--destructive to rebuild affected tables.')
        return 0


def schema_migration_status():
    """Print applied / pending / failed migration specs."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_migrations import status

        report = status(db.engine)
        print(f'  database: {db.engine.url}')
        for row in report['migrations']:
            detail = ''
            if row['applied_at']:
                detail = f"  (applied {row['applied_at']})"
            destructive = ' [destructive]' if row['destructive'] else ''
            print(f'  {row["id"]:<32} {row["state"]:<8}{destructive}{detail}')
        print(f'  total: {report["total"]}, applied: {len(report["applied"])}, '
              f'pending: {len(report["pending"])}, failed: '
              f'{len(report["failed"])}')
        if report['in_sync']:
            print('Migration registry is in sync.')
            return 0
        print('Migration registry has pending/failed specs; run '
              '`manage.py schema-migrate` (add --destructive for rebuilds).')
        return 1


def _apply_installed_pack_seeds():
    """Apply declarative seeds for packs installed in the active QF project."""
    import os as _os
    if not _os.environ.get('QF_APP_DIR') and not _os.environ.get('QF_DB_DIR'):
        return
    try:
        from hms.services.qf_packs import apply_installed_seeds
        result = apply_installed_seeds(engine=db.engine)
        if result.get('packs'):
            print(f"  pack seeds: {result['packs']} pack(s), "
                  f"{result['inserted']} inserted, {result['skipped']} skipped")
    except Exception as exc:  # a broken seed must be visible, not silent
        print(f"  pack seeds failed: {exc}")
        raise


def _pack_cli(args):
    from hms.services import qf_packs
    command = args.command
    root = args.root or args.target or '.'
    if command == 'pack-list':
        rows = qf_packs.list_installed_packs(root)
        if args.json:
            print(__import__('json').dumps(rows, indent=2, default=str))
            return 0
        for row in rows:
            state = 'enabled' if row.get('enabled', True) else 'disabled'
            checksum = row.get('checksum') or '-'
            print(f"{row['name']:<24} {str(row.get('version') or '-'):<10} "
                  f"{state:<8} {checksum}  {row.get('path') or '-'}")
        if not rows:
            print('No packs installed.')
        return 0
    if command == 'pack-validate':
        target = args.target or args.root
        if target:
            candidate = __import__('pathlib').Path(target)
            if candidate.is_file() or (candidate.is_dir() and
                                       (candidate / qf_packs.PACK_FILE).is_file()):
                report = qf_packs.validation_report(candidate)
                if args.json:
                    print(__import__('json').dumps(report, indent=2, default=str))
                elif report['ok']:
                    manifest = report['manifest']
                    print(f"OK {manifest['name']} {manifest['version']} "
                          f"(qf {manifest['qf']})")
                else:
                    for error in report['errors']:
                        print(f'ERROR {error}')
                return 0 if report['ok'] else 1
            if candidate.is_dir():
                pack_paths = qf_packs.discover_pack_paths(candidate)
                if pack_paths:
                    reports = []
                    ok_all = True
                    for pack_path in pack_paths:
                        report = qf_packs.validation_report(pack_path)
                        reports.append({'path': str(pack_path), **report})
                        if not report['ok']:
                            ok_all = False
                    if args.json:
                        print(__import__('json').dumps(
                            {'ok': ok_all, 'packs': reports}, indent=2,
                            default=str))
                    else:
                        for report in reports:
                            path = report['path']
                            if report['ok']:
                                manifest = report['manifest']
                                print(f"OK {path}: {manifest['name']} "
                                      f"{manifest['version']}")
                            else:
                                for error in report['errors']:
                                    print(f'ERROR {path}: {error}')
                    return 0 if ok_all else 1
                report = qf_packs.validate_installed_project(candidate)
                if args.json:
                    print(__import__('json').dumps(report, indent=2, default=str))
                elif report['ok']:
                    print(f'OK project packs valid ({candidate})')
                else:
                    for error in report['errors']:
                        print(f'ERROR {error}')
                return 0 if report['ok'] else 1
        report = qf_packs.validate_installed_project(root)
        if args.json:
            print(__import__('json').dumps(report, indent=2, default=str))
        elif report['ok']:
            print(f'OK project packs valid ({root})')
        else:
            for error in report['errors']:
                print(f'ERROR {error}')
        return 0 if report['ok'] else 1
    try:
        if command == 'pack-install':
            source = args.target or args.source or args.name
            if not source:
                print('ERROR pack-install requires a pack path, archive, URL or name')
                return 2
            if args.dry_run:
                resolved = qf_packs.resolve_dependencies(
                    root, source, registry=args.registry or None,
                    version=args.version)
                if args.json:
                    print(__import__('json').dumps(resolved, indent=2, default=str))
                else:
                    for item in resolved['packs']:
                        print(f"{item['name']} {item['version']}"
                              f"{' (installed)' if item.get('installed') else ''}")
                return 0
            result = qf_packs.install_pack(
                root, source, version=args.version,
                registry=args.registry or None, apply=args.apply,
                database=args.database, force=args.force,
                signing_key=args.signing_key)
            if args.json:
                print(__import__('json').dumps(result, indent=2, default=str))
                return 0
            for item in result['installed']:
                migrations = (item.get('migrations') or {}).get('applied') or []
                seeds = item.get('seeds') or {}
                print(f"OK installed {item['name']} {item['version']} "
                      f"({item['checksum']})")
                if migrations:
                    print('   migrations: ' + ', '.join(migrations))
                if seeds.get('inserted'):
                    print(f"   seeds: {seeds['inserted']} inserted, "
                          f"{seeds.get('skipped', 0)} skipped")
            print(f"Lockfile: {result['lockfile']}")
            return 0
        if command == 'pack-uninstall':
            name = args.target or args.name
            if not name:
                print('ERROR pack-uninstall requires a pack name')
                return 2
            result = qf_packs.uninstall_pack(
                root, name, keep_data=args.keep_data,
                drop_data=args.drop_data, database=args.database,
                force=args.force)
            if args.json:
                print(__import__('json').dumps(result, indent=2, default=str))
            else:
                mode = 'kept data' if result.get('kept_data') else (
                    'dropped tables: ' + ', '.join(result.get('dropped_tables') or [])
                    if result.get('dropped_tables') else 'removed')
                print(f"OK uninstalled {name} ({mode})")
            return 0
        if command == 'pack-upgrade':
            name = args.target or args.name
            if not name and args.source:
                import pathlib as _pl
                src = _pl.Path(args.source)
                if src.is_dir() and (src / qf_packs.PACK_FILE).is_file():
                    name = qf_packs.load_manifest_file(src)['name']
            if not name:
                print('ERROR pack-upgrade requires a pack name')
                return 2
            result = qf_packs.upgrade_pack(
                root, name, version=args.version, source=args.source,
                registry=args.registry or None, apply=args.apply,
                database=args.database, force=args.force,
                signing_key=args.signing_key)
            if args.json:
                print(__import__('json').dumps(result, indent=2, default=str))
            elif result.get('changed', True):
                print(f"OK upgraded {name}: {result.get('from_version')} -> "
                      f"{result.get('to_version')}")
            else:
                print(f"OK {name} already at {result.get('version')}")
            return 0
        if command == 'pack-lock':
            lock = qf_packs.lock_project(root)
            path = qf_packs.lockfile_path(root)
            if args.json:
                print(__import__('json').dumps(lock, indent=2, default=str))
            else:
                for name, entry in sorted((lock.get('packs') or {}).items()):
                    print(f"{name} {entry.get('version')} {entry.get('checksum')}")
                print(f"Lockfile: {path}")
            return 0
        if command == 'pack-export':
            target = args.target or args.name
            if not target:
                print('ERROR pack-export requires a pack name or directory')
                return 2
            candidate = __import__('pathlib').Path(target)
            if candidate.exists():
                source = candidate
            else:
                name = qf_packs.validate_pack_name(target)
                installed = qf_packs._installed_pack_dirs(root)
                source = installed.get(name)
                if source is None:
                    print(f'ERROR pack {name!r} is not installed in {root}')
                    return 1
            manifest = qf_packs.load_manifest_file(source)
            output = args.output
            if output is None:
                ext = 'tar.gz' if args.format in ('tar.gz', 'tgz') else (
                    'tar' if args.format == 'tar' else 'zip')
                output = f"{manifest['name']}-{manifest['version']}.{ext}"
            data = qf_packs.export_pack(
                source, output=output, fmt=args.format,
                signing_key=args.signing_key)
            print(f"Exported {manifest['name']} {manifest['version']} "
                  f"-> {output} ({len(data)} bytes)")
            return 0
        if command == 'pack-import':
            source = args.target
            if not source:
                print('ERROR pack-import requires an archive path or URL')
                return 2
            result = qf_packs.install_pack(
                root, source, version=args.version,
                registry=args.registry or None, apply=args.apply,
                database=args.database, force=args.force,
                signing_key=args.signing_key)
            if args.json:
                print(__import__('json').dumps(result, indent=2, default=str))
            else:
                for item in result['installed']:
                    print(f"OK imported {item['name']} {item['version']} "
                          f"({item['checksum']})")
                print(f"Lockfile: {result['lockfile']}")
            return 0
        if command == 'pack-enable':
            name = args.target or args.name
            if not name:
                print('ERROR pack-enable requires a pack name')
                return 2
            result = qf_packs.enable_pack(root, name, apply=args.apply,
                                          database=args.database)
            print(f"OK enabled {result['name']}")
            return 0
        if command == 'pack-disable':
            name = args.target or args.name
            if not name:
                print('ERROR pack-disable requires a pack name')
                return 2
            result = qf_packs.disable_pack(root, name)
            print(f"OK disabled {result['name']}")
            return 0
        if command == 'pack-registry-list':
            rows = qf_packs.registry_listing(
                args.registry or None, project_root=root)
            if args.json:
                print(__import__('json').dumps(rows, indent=2, default=str))
            else:
                for row in rows:
                    print(f"{row['name']:<24} {row['version']:<10} "
                          f"{row.get('description') or ''}")
            return 0
    except qf_packs.PackError as exc:
        if getattr(args, 'json', False):
            print(__import__('json').dumps(
                {'ok': False, 'error': str(exc)}, indent=2))
        else:
            print(f'ERROR {exc}')
        return 1
    return 2


def main():
    parser = argparse.ArgumentParser(description='HealthOS development commands')
    parser.add_argument('command', choices=[
        'init-db', 'reset-db', 'seed', 'schema-check', 'schema-sync',
        'schema-migrate', 'schema-migration-status',
        'create-admin', 'shell',
        'pack-list', 'pack-validate', 'pack-install', 'pack-uninstall',
        'pack-upgrade', 'pack-lock', 'pack-export', 'pack-import',
        'pack-enable', 'pack-disable', 'pack-registry-list',
    ])
    parser.add_argument('target', nargs='?',
                        help='pack source/name/archive for pack commands')
    parser.add_argument('--root', default='.', help='QF project root')
    parser.add_argument('--registry', action='append',
                        help='pack registry directory, URL, or github:owner/repo')
    parser.add_argument('--version', help='pack version constraint')
    parser.add_argument('--source', help='upgrade/install source override')
    parser.add_argument('--name', help='pack name for lifecycle commands')
    parser.add_argument('--database', help='project database path or SQLAlchemy URL')
    parser.add_argument('--apply', action=argparse.BooleanOptionalAction,
                        default=True, help='apply schema/migrations/seeds')
    parser.add_argument('--keep-data', action='store_true',
                        help='uninstall: keep database tables and rows')
    parser.add_argument('--drop-data', action='store_true',
                        help='uninstall: explicitly drop pack tables and rows')
    parser.add_argument('--force', action='store_true',
                        help='allow replacing/ reinstalling a pack')
    parser.add_argument('--dry-run', action='store_true',
                        help='resolve without mutating the project')
    parser.add_argument('--format', default=None,
                        help='export archive format: zip, tar or tar.gz')
    parser.add_argument('-o', '--output', default=None,
                        help='export output path')
    parser.add_argument('--signing-key', default=os.environ.get(
        'QF_PACK_SIGNING_KEY'),
                        help='optional HMAC key for signing pack checksums')
    parser.add_argument('--json', action='store_true',
                        help='print JSON output')
    parser.add_argument('--destructive', action='store_true',
                        help='schema-sync / schema-migrate: allow SQLite table '
                             'rebuilds (never drops data without this flag)')
    args = parser.parse_args()

    if args.command == 'init-db':
        init_db(reset=False)
    elif args.command == 'reset-db':
        init_db(reset=True)
    elif args.command == 'seed':
        with create_app(auto_migrate=False).app_context():
            from hms.services.qf_schema import auto_migrate

            result = auto_migrate(db.engine)
            if result['applied']:
                print(f"  schema: {result['applied']} change(s) applied")
            seed_all()
    elif args.command == 'schema-check':
        return schema_check()
    elif args.command == 'schema-sync':
        return schema_sync(destructive=args.destructive)
    elif args.command == 'schema-migrate':
        return schema_migrate(destructive=args.destructive)
    elif args.command == 'schema-migration-status':
        return schema_migration_status()
    elif args.command == 'create-admin':
        with create_app(auto_migrate=False).app_context():
            seed_admin()
    elif args.command == 'shell':
        import code
        with create_app(auto_migrate=False).app_context():
            code.interact(local={'app': create_app(auto_migrate=False), 'db': db})
    elif args.command.startswith('pack-'):
        try:
            return _pack_cli(args)
        except Exception as exc:
            if getattr(args, 'json', False):
                print(__import__('json').dumps(
                    {'ok': False, 'error': str(exc)}, indent=2))
            else:
                print(f'ERROR {exc}')
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
