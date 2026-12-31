#!/usr/bin/env python3
"""Development management commands for HealthOS / HMS.

Usage:
    python manage.py init-db            # create schema + seed baseline data
    python manage.py reset-db           # DROP everything, recreate and seed
    python manage.py seed               # auto-migrate, then seed baseline data
    python manage.py seed --list        # list declarative seed profiles
    python manage.py seed --profile demo [--seed 42] [--dry-run]
    python manage.py seed --profile demo --reset-project [--dry-run]
    python manage.py schema-check       # diff QF YAML against the database
    python manage.py schema-sync        # apply safe QF schema changes
    python manage.py schema-migration-status   # applied/pending migration specs
    python manage.py schema-migrate     # apply pending migration specs
    python manage.py search-reindex     # rebuild QF search indexes
    python manage.py search-status      # show QF search index health
    python manage.py create-admin       # create (or reset) the admin account
    python manage.py shell              # open a Python shell with the app context
"""

import argparse
import json
import os
import sys
from pathlib import Path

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
        return
    seed_clinics()
    seed_demo_doctor()
    seed_modules()
    seed_menu()
    seed_quick_actions()
    seed_meta_tables()
    seed_workflows()
    seed_pages()


def _parse_seed_vars(items):
    params = {}
    for item in items or []:
        if '=' not in item:
            raise ValueError(f'--var expects key=value, got {item!r}')
        key, raw = item.split('=', 1)
        key = key.strip()
        if not key:
            raise ValueError(f'--var expects key=value, got {item!r}')
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            value = raw
        params[key] = value
    return params


def seed_profiles_command(args):
    """Handle declarative seed profile CLI options; returns exit code.

    Returns ``None`` when the command should fall back to the legacy
    ``seed_all`` baseline (no profile options supplied).
    """
    from hms.services import qf_seeds

    if args.list:
        rows = qf_seeds.list_profiles(args.seed_dir)
        if args.json:
            print(json.dumps({'profiles': rows}, indent=2, default=str))
        else:
            if not rows:
                print('No seed profiles found.')
            for row in rows:
                chain = f" extends {row['extends']}" if row.get('extends') else ''
                dev = ' [dev-only]' if row.get('dev_only') else ''
                print(f"  {row['name']:<16} {row['records']:>3} records{chain}{dev}  {row['description']}")
        return 0

    if args.reset_project:
        db_url = os.environ.get('DATABASE_URL') or ''
        offline_dry = bool(args.dry_run) and db_url.startswith('sqlite:///')
        if offline_dry:
            db_file = db_url[len('sqlite:///'):]
            if db_file and db_file != ':memory:' and not Path(db_file).is_file():
                # A read-only reset preview must not create an empty SQLite
                # database file just to report zero tracked rows.
                report = qf_seeds.reset_project(
                    engine=None, directory=args.seed_dir,
                    profile=args.profile, dry_run=True,
                    project_key=args.project_key, tenant_key=args.tenant)
            else:
                offline_dry = False
        if not offline_dry:
            with create_app(auto_migrate=False).app_context():
                try:
                    report = qf_seeds.reset_project(
                        engine=db.engine, directory=args.seed_dir,
                        profile=args.profile, dry_run=args.dry_run,
                        project_key=args.project_key, tenant_key=args.tenant)
                except qf_seeds.QFSeedError as exc:
                    print(f'Error: {exc}', file=sys.stderr)
                    return 1
        if args.json:
            print(json.dumps(report, indent=2, default=str))
        else:
            mode = 'Would delete' if args.dry_run else 'Deleted'
            print(f"  seed reset ({report['project_key']} / {report['tenant_key']}): "
                  f"{mode.lower()} {report['deleted']} row(s) "
                  f"from {report['ledger_rows']} ledger entr(y/ies)")
            for table, count in sorted(report['by_table'].items()):
                print(f"    - {table}: {count}")
            if report.get('stale_ledger_rows'):
                print(f"    ! {report['stale_ledger_rows']} stale ledger row(s)")
        return 0

    if not args.profile:
        return None

    try:
        params = _parse_seed_vars(args.var)
    except ValueError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 2
    with create_app(auto_migrate=False).app_context():
        if not args.dry_run:
            from hms.services.qf_schema import auto_migrate
            result = auto_migrate(db.engine)
            if result['applied'] and not args.json:
                print(f"  schema: {result['applied']} change(s) applied")
        run_engine = db.engine
        if args.dry_run and run_engine.url.get_backend_name() == 'sqlite':
            db_file = run_engine.url.database
            if db_file and db_file != ':memory:' and not Path(db_file).is_file():
                # Offline dry-run: do not create an empty SQLite file just to
                # report the planned record counts.
                run_engine = None
        try:
            report = qf_seeds.run_profile(
                args.profile, engine=run_engine, directory=args.seed_dir,
                seed=args.seed, dry_run=args.dry_run,
                project_key=args.project_key, tenant_key=args.tenant,
                allow_dev_users=True if args.allow_dev_users else None,
                params=params or None)
        except qf_seeds.QFSeedError as exc:
            print(f'Error: {exc}', file=sys.stderr)
            return 1
        if not args.dry_run:
            # Declarative profiles own their data rows; keep the QF page and
            # workflow definitions synced so the seeded baseline stays usable.
            # Use no actor reference so reset-project can remove seeded users
            # without unrelated definition rows blocking FK deletion.
            from hms.services.pages import sync_pages
            from hms.services.qf_workflow import sync_definitions
            sync_definitions(actor_id=None)
            sync_pages(actor_id=None)
            db.session.commit()
        if args.json:
            print(json.dumps(report, indent=2, default=str))
        else:
            mode = 'Dry run' if args.dry_run else 'Seeded'
            print(f"  {mode}: profile {report['profile']} "
                  f"(chain: {' -> '.join(report['chain'])}, seed: {report['seed']})")
            print(f"  created: {report['created']}, updated: {report['updated']}, "
                  f"skipped: {report['skipped']}")
            for table, counts in sorted(report['tables'].items()):
                print(f"    - {table}: {counts['created']} created, "
                      f"{counts['updated']} updated, {counts['skipped']} skipped")
            if report['dev_users_seeded']:
                print(f"  dev-only users seeded: {report['dev_users_seeded']} "
                      f"(password hashes were stored; change them before production)")
        return 0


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


def main():
    parser = argparse.ArgumentParser(description='HealthOS development commands')
    parser.add_argument('command', choices=[
        'init-db', 'reset-db', 'seed', 'schema-check', 'schema-sync',
        'schema-migrate', 'schema-migration-status',
        'search-reindex', 'search-status',
        'create-admin', 'shell',
        'pack-validate', 'pack-install', 'pack-upgrade', 'pack-uninstall',
        'pack-disable', 'pack-enable', 'pack-list', 'pack-lock',
        'pack-export', 'pack-plan',
    ])
    parser.add_argument('--destructive', action='store_true',
                        help='schema-sync / schema-migrate: allow SQLite table '
                             'rebuilds (never drops data without this flag)')
    parser.add_argument('--source', help='Pack source (path/URL/name) for pack commands')
    parser.add_argument('--name', help='Pack name for pack commands')
    parser.add_argument('--root', help='Project root (defaults to CWD / QF_PROJECT_ROOT)')
    parser.add_argument('--out', help='Output path for pack-export')
    parser.add_argument('--fmt', default='zip', help='Archive format for pack-export (zip/tar.gz)')
    parser.add_argument('--force', action='store_true', help='Force pack install/replace')
    parser.add_argument('--keep-data', action='store_true', help='Keep owned data/tables on uninstall/disable')
    parser.add_argument('--drop-data', action='store_true', help='Drop owned tables on uninstall when safe')
    parser.add_argument('--refresh', action='store_true', help='Rebuild lockfile from disk')
    parser.add_argument('--profile', help='Declarative seed profile (for seed / seed --reset-project)')
    parser.add_argument('--list', action='store_true', help='seed: list available seed profiles')
    parser.add_argument('--reset-project', action='store_true',
                        help='seed: remove only rows tracked in the project seed ledger')
    parser.add_argument('--seed', type=int, default=None,
                        help='seed: override deterministic random seed')
    parser.add_argument('--dry-run', action='store_true',
                        help='seed: validate/report without writing or deleting data')
    parser.add_argument('--json', action='store_true', help='seed: print JSON output')
    parser.add_argument('--seed-dir', help='seed: directory containing profile YAML files')
    parser.add_argument('--tenant', help='seed: tenant_key scope (default env/default)')
    parser.add_argument('--project-key', help='seed: project identity for the seed ledger')
    parser.add_argument('--allow-dev-users', action='store_true',
                        help='seed: allow dev-only password profiles in production')
    parser.add_argument('--var', action='append', default=[],
                        help='seed: profile parameter key=value (repeatable)')
    args = parser.parse_args()

    if args.command == 'init-db':
        init_db(reset=False)
    elif args.command == 'reset-db':
        init_db(reset=True)
    elif args.command == 'seed':
        code = seed_profiles_command(args)
        if code is None:
            with create_app(auto_migrate=False).app_context():
                from hms.services.qf_schema import auto_migrate

                result = auto_migrate(db.engine)
                if result['applied']:
                    print(f"  schema: {result['applied']} change(s) applied")
                seed_all()
        else:
            return code
    elif args.command == 'schema-check':
        return schema_check()
    elif args.command == 'schema-sync':
        return schema_sync(destructive=args.destructive)
    elif args.command == 'schema-migrate':
        return schema_migrate(destructive=args.destructive)
    elif args.command == 'schema-migration-status':
        return schema_migration_status()
    elif args.command == 'search-reindex':
        with create_app(auto_migrate=False).app_context():
            from hms.services.pages import register_page_runtime
            from hms.services.qf_search import rebuild_index, status as search_status
            register_page_runtime()
            result = rebuild_index()
            print(f"  rebuilt: {result.get('total', 0)} document(s)")
            for key, count in (result.get('rebuilt') or {}).items():
                print(f"    - {key}: {count}")
            st = search_status()
            print(f"  indexes: {len(st.get('indexes') or [])}, documents: {st.get('documents', 0)}")
        return 0
    elif args.command == 'search-status':
        with create_app(auto_migrate=False).app_context():
            from hms.services.pages import register_page_runtime
            from hms.services.qf_search import status as search_status
            register_page_runtime()
            st = search_status()
            print(f"  sqlite_fts5: {st.get('sqlite_fts5')}")
            print(f"  registered indexes: {st.get('registered', 0)}")
            print(f"  documents: {st.get('documents', 0)}")
            for row in (st.get('by_index') or []):
                print(f"    - {row.get('index_key')}: {row.get('n')}")
        return 0
    elif args.command == 'create-admin':
        with create_app(auto_migrate=False).app_context():
            seed_admin()
    elif args.command == 'shell':
        import code
        with create_app(auto_migrate=False).app_context():
            code.interact(local={'app': create_app(auto_migrate=False), 'db': db})
    elif args.command.startswith('pack-'):
        from pathlib import Path
        from hms.services import qf_packs
        root = Path(args.root or os.environ.get('QF_PROJECT_ROOT') or os.getcwd()).resolve()
        signing_key = os.environ.get('QF_PACK_SIGNING_KEY')
        cmd = args.command
        if cmd == 'pack-validate':
            source = args.source or args.name
            if not source:
                print('pack-validate requires --source <path|archive>')
                return 2
            result = qf_packs.validate_pack(source, signing_key=signing_key)
            print(json.dumps(result, indent=2, default=str))
            return 0 if result.get('ok') else 1
        if cmd == 'pack-plan':
            source = args.source or args.name
            if not source:
                print('pack-plan requires --source <path|url|name>')
                return 2
            result = qf_packs.plan_install(source, root=root, signing_key=signing_key)
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-install':
            source = args.source or args.name
            if not source:
                print('pack-install requires --source <path|url|name>')
                return 2
            result = qf_packs.install_pack(source, root=root, signing_key=signing_key, force=args.force)
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-upgrade':
            source = args.source or args.name
            if not source:
                print('pack-upgrade requires --source <path|url|name>')
                return 2
            result = qf_packs.upgrade_pack(source, root=root, signing_key=signing_key)
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-uninstall':
            name = args.name or args.source
            if not name:
                print('pack-uninstall requires --name <pack>')
                return 2
            result = qf_packs.uninstall_pack(root, name, keep_data=args.keep_data, drop_data=args.drop_data)
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-disable':
            name = args.name or args.source
            if not name:
                print('pack-disable requires --name <pack>')
                return 2
            result = qf_packs.disable_pack(root, name, keep_data=(not args.drop_data))
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-enable':
            name = args.name or args.source
            if not name:
                print('pack-enable requires --name <pack>')
                return 2
            result = qf_packs.enable_pack(root, name, signing_key=signing_key)
            print(json.dumps(result, indent=2, default=str))
            return 0
        if cmd == 'pack-list':
            rows = qf_packs.list_installed_packs(root)
            print(json.dumps({'packs': rows}, indent=2, default=str))
            return 0
        if cmd == 'pack-lock':
            lock = qf_packs.build_lockfile(root, refresh=args.refresh)
            print(json.dumps(lock, indent=2, default=str))
            return 0
        if cmd == 'pack-export':
            source = args.source or args.name
            if not source:
                print('pack-export requires --source <pack-dir>')
                return 2
            out = args.out
            if not out:
                print('pack-export requires --out <archive-path>')
                return 2
            result = qf_packs.export_pack(source, out=out, fmt=args.fmt, signing_key=signing_key)
            print(json.dumps(result, indent=2, default=str))
            return 0
        print(f'Unknown pack command: {cmd}')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
