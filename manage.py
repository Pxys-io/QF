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
"""

import argparse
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

        from hms.services import qf_packs
        try:
            pack_report = qf_packs.apply_installed_packs(
                database_url=str(db.engine.url))
        except Exception as exc:
            print(f"  pack apply failed: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        for pack_name, pack_result in pack_report.items():
            if pack_result.get('migrations'):
                print(f"  pack {pack_name}: applied migrations "
                      f"{', '.join(pack_result['migrations'])}")
            if pack_result.get('seeds'):
                seeded = sum(item.get('inserted', 0)
                             for item in pack_result['seeds'])
                print(f"  pack {pack_name}: seeded {seeded} row(s)")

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


# ---------------------------------------------------------------------------
# Pack CLI (issue #4 / 5.2)
# ---------------------------------------------------------------------------

def _pack_root(args):
    return getattr(args, 'root', None) or os.getcwd()


def cmd_pack_list(args):
    from hms.services import qf_packs
    root = _pack_root(args)
    packs = qf_packs.list_packs(root)
    if getattr(args, 'json', False):
        import json
        print(json.dumps({'root': str(Path(root).resolve()),
                          'packs': packs,
                          'lockfile': str(qf_packs.lockfile_path(root))},
                         indent=2, default=str))
        return 0
    if not packs:
        print(f'No packs installed under {root}/packs')
        return 0
    lock = qf_packs.read_lockfile(root)
    print(f'{"NAME":<20} {"VERSION":<10} {"ENABLED":<8} {"LOCK":<9} {"STATE":<8} PATH')
    for item in packs:
        lock_state = 'pinned' if item['locked'] else 'missing'
        state = 'ok' if item['valid'] and (
            not item['locked'] or (
                item['lock_version'] == item['version'] and
                item['lock_checksum'] == item['checksum'])) else 'drift'
        print(f'{item["name"]:<20} {item["version"]:<10} '
              f'{("yes" if item["enabled"] else "no"):<8} '
              f'{lock_state:<9} {state:<8} {item["path"]}')
    print(f'Lockfile: {qf_packs.lockfile_path(root)}')
    return 0


def cmd_pack_validate(args):
    from hms.services import qf_packs
    root = _pack_root(args)
    targets = list(getattr(args, 'args', []) or [])
    if not targets:
        report = qf_packs.validate_installation(root)
        if report['ok']:
            print(f"OK {len(report['packs'])} installed pack(s) valid")
            for pack in report['packs']:
                print(f"  {pack['name']} {pack['version']} {pack['checksum']}")
            return 0
        for error in report['errors']:
            print(f'ERROR: {error}', file=sys.stderr)
        return 1
    status = 0
    for target in targets:
        try:
            report = qf_packs.validate_pack(target, root=root)
        except Exception as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            status = 1
            continue
        if report['ok']:
            print(f"OK {report['name']} {report['version']} {report['checksum']}")
        else:
            status = 1
            for error in report['errors']:
                print(f'ERROR: {error}', file=sys.stderr)
        for warning in report['warnings']:
            print(f'WARN: {warning}', file=sys.stderr)
    return status


def cmd_pack_install(args):
    from hms.services import qf_packs
    sources = list(getattr(args, 'args', []) or [])
    source = sources[0] if sources else None
    if getattr(args, 'url', None):
        source = args.url
    if not source and getattr(args, 'source', None):
        source = args.source[-1]
    if not source:
        print('ERROR: pack-install needs a local path, archive or URL', file=sys.stderr)
        return 2
    result = qf_packs.install_pack(
        source,
        root=_pack_root(args),
        name=None,
        version=getattr(args, 'version', None),
        force=bool(getattr(args, 'force', False)),
        registry=getattr(args, 'registry', None),
        checksum=getattr(args, 'checksum', None),
        signing_key=getattr(args, 'signing_key', None),
        apply=not bool(getattr(args, 'no_apply', False)),
        database_url=getattr(args, 'database_url', None),
        allow_destructive=bool(getattr(args, 'destructive', False)),
    )
    print(f"Installed: {', '.join(result.get('installed', [])) or 'none'}"
          f"{'; unchanged: ' + ', '.join(result.get('unchanged', [])) if result.get('unchanged') else ''}")
    for pack in result.get('resolved', []):
        print(f"  locked {pack['name']} {pack['version']} {pack['checksum']}")
    if result.get('migrations'):
        for name, migrations in result['migrations'].items():
            print(f"  {name} migrations: {', '.join(migrations)}")
    if result.get('seeds'):
        for name, seeds in result['seeds'].items():
            total = sum(item.get('inserted', 0) for item in seeds)
            print(f"  {name} seeds: {total} row(s) inserted")
    print(f"Lockfile: {result['lockfile']}")
    return 0


def cmd_pack_upgrade(args):
    from hms.services import qf_packs
    values = list(getattr(args, 'args', []) or [])
    if not values:
        print('ERROR: pack-upgrade needs a pack name', file=sys.stderr)
        return 2
    name = values[0]
    source = values[1] if len(values) > 1 else None
    if getattr(args, 'url', None):
        source = args.url
    result = qf_packs.upgrade_pack(
        name, source, root=_pack_root(args),
        force=bool(getattr(args, 'force', False)),
        version=getattr(args, 'version', None),
        registry=getattr(args, 'registry', None),
        apply=not bool(getattr(args, 'no_apply', False)),
        database_url=getattr(args, 'database_url', None),
        checksum=getattr(args, 'checksum', None),
        signing_key=getattr(args, 'signing_key', None),
        allow_destructive=bool(getattr(args, 'destructive', False)),
    )
    print(f"Upgraded {name}: {result.get('previous_version')} -> {result.get('version')}")
    print(f"Lockfile: {result['lockfile']}")
    return 0


def cmd_pack_uninstall(args):
    from hms.services import qf_packs
    values = list(getattr(args, 'args', []) or [])
    if not values:
        print('ERROR: pack-uninstall needs a pack name', file=sys.stderr)
        return 2
    result = qf_packs.uninstall_pack(
        values[0], root=_pack_root(args),
        keep_data=bool(getattr(args, 'keep_data', False)),
        drop_data=bool(getattr(args, 'drop_data', False)),
        force=bool(getattr(args, 'force', False)),
        database_url=getattr(args, 'database_url', None),
    )
    print(f"Removed pack {result['removed']} {result['version']}"
          + (' (data kept)' if result.get('kept_data') else ''))
    if result.get('dropped_tables'):
        print(f"  dropped tables: {', '.join(result['dropped_tables'])}")
    return 0


def cmd_pack_toggle(args, enabled: bool):
    from hms.services import qf_packs
    values = list(getattr(args, 'args', []) or [])
    if not values:
        print('ERROR: pack enable/disable needs a pack name', file=sys.stderr)
        return 2
    if enabled:
        result = qf_packs.enable_pack(values[0], root=_pack_root(args))
    else:
        result = qf_packs.disable_pack(
            values[0], root=_pack_root(args),
            force=bool(getattr(args, 'force', False)))
    print(f"Pack {result['name']} {'enabled' if result['enabled'] else 'disabled'}")
    return 0


def cmd_pack_lock(args):
    from hms.services import qf_packs
    path = qf_packs.lock_packs(_pack_root(args))
    lock = qf_packs.read_lockfile(_pack_root(args))
    print(f"Locked {len(lock['packs'])} pack(s) -> {path}")
    for name, entry in lock['packs'].items():
        print(f"  {name} {entry['version']} {entry['checksum']}")
    return 0


def cmd_pack_sync(args):
    from hms.services import qf_packs
    result = qf_packs.sync_from_lock(
        _pack_root(args),
        sources=getattr(args, 'source', None) or [],
        registry=getattr(args, 'registry', None),
        database_url=getattr(args, 'database_url', None),
        apply=not bool(getattr(args, 'no_apply', False)),
    )
    print(f"Synced lockfile: installed {', '.join(result['installed'])}"
          + (f"; removed {', '.join(result['removed'])}" if result['removed'] else ''))
    return 0


def cmd_pack_export(args):
    from hms.services import qf_packs
    values = list(getattr(args, 'args', []) or [])
    if not values:
        print('ERROR: pack-export needs a pack name or path', file=sys.stderr)
        return 2
    path = qf_packs.export_pack(
        values[0], output=getattr(args, 'output', None),
        root=_pack_root(args), format=getattr(args, 'format', None),
        signing_key=getattr(args, 'signing_key', None))
    print(f'Exported pack -> {path}')
    return 0


def cmd_pack_import(args):
    from hms.services import qf_packs
    values = list(getattr(args, 'args', []) or [])
    if not values:
        print('ERROR: pack-import needs an archive path or URL', file=sys.stderr)
        return 2
    result = qf_packs.import_pack(
        values[0], root=_pack_root(args),
        force=bool(getattr(args, 'force', False)),
        checksum=getattr(args, 'checksum', None),
        signing_key=getattr(args, 'signing_key', None),
        database_url=getattr(args, 'database_url', None),
        apply=not bool(getattr(args, 'no_apply', False)))
    print(f"Imported pack(s): {', '.join(result.get('installed', []))}")
    print(f"Lockfile: {result['lockfile']}")
    return 0


def cmd_pack_registry_list(args):
    from hms.services import qf_packs
    registry = qf_packs.get_registry(getattr(args, 'registry', None))
    if registry is None:
        print('ERROR: --registry is required', file=sys.stderr)
        return 2
    for name in registry.list_packs():
        versions = registry.versions(name)
        print(f'{name}: {", ".join(versions)}')
    return 0


def main():
    parser = argparse.ArgumentParser(description='HealthOS development commands')
    parser.add_argument('command', choices=[
        'init-db', 'reset-db', 'seed', 'schema-check', 'schema-sync',
        'schema-migrate', 'schema-migration-status',
        'create-admin', 'shell',
        'pack-list', 'pack-validate', 'pack-install', 'pack-upgrade',
        'pack-uninstall', 'pack-enable', 'pack-disable', 'pack-lock',
        'pack-sync', 'pack-export', 'pack-import', 'pack-registry-list',
    ])
    parser.add_argument('args', nargs='*',
                        help='command arguments (pack name, source path, URL or archive)')
    parser.add_argument('--root', default=None,
                        help='project root for pack commands (default: cwd)')
    parser.add_argument('--destructive', action='store_true',
                        help='schema-sync / schema-migrate: allow SQLite table '
                             'rebuilds (never drops data without this flag); '
                             'pack install/upgrade: allow destructive migrations')
    parser.add_argument('--force', action='store_true',
                        help='pack commands: force reinstall/replace or bypass '
                             'non-safety disable checks')
    parser.add_argument('--keep-data', action='store_true',
                        help='pack-uninstall: keep pack-owned tables and data')
    parser.add_argument('--drop-data', action='store_true',
                        help='pack-uninstall: explicitly drop pack-owned tables')
    parser.add_argument('--registry', default=None,
                        help='pack registry directory, HTTP index or github:owner/repo')
    parser.add_argument('--database-url', default=None,
                        help='database URL for pack migrations/seeds')
    parser.add_argument('--source', action='append', default=None,
                        help='pack-sync: source directory/archive to search')
    parser.add_argument('--version', default=None,
                        help='pack-install/upgrade: exact pack version')
    parser.add_argument('--url', default=None,
                        help='pack-install/upgrade: pack archive URL')
    parser.add_argument('--checksum', default=None,
                        help='expected sha256 checksum for install/import')
    parser.add_argument('--signing-key', default=None,
                        help='HMAC key to verify a signed pack archive')
    parser.add_argument('--no-apply', action='store_true',
                        help='install/upgrade/sync: do not apply migrations/seeds')
    parser.add_argument('--output', default=None,
                        help='pack-export: output archive path')
    parser.add_argument('--format', default=None,
                        help='pack-export: zip or tar.gz')
    parser.add_argument('--json', action='store_true',
                        help='pack-list: JSON output')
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
    elif args.command in ('pack-list', 'pack-validate', 'pack-install',
                          'pack-upgrade', 'pack-uninstall', 'pack-enable',
                          'pack-disable', 'pack-lock', 'pack-sync',
                          'pack-export', 'pack-import', 'pack-registry-list'):
        from hms.services.qf_packs import PackError
        handlers = {
            'pack-list': lambda: cmd_pack_list(args),
            'pack-validate': lambda: cmd_pack_validate(args),
            'pack-install': lambda: cmd_pack_install(args),
            'pack-upgrade': lambda: cmd_pack_upgrade(args),
            'pack-uninstall': lambda: cmd_pack_uninstall(args),
            'pack-enable': lambda: cmd_pack_toggle(args, True),
            'pack-disable': lambda: cmd_pack_toggle(args, False),
            'pack-lock': lambda: cmd_pack_lock(args),
            'pack-sync': lambda: cmd_pack_sync(args),
            'pack-export': lambda: cmd_pack_export(args),
            'pack-import': lambda: cmd_pack_import(args),
            'pack-registry-list': lambda: cmd_pack_registry_list(args),
        }
        try:
            return handlers[args.command]()
        except PackError as exc:
            print(f'ERROR: {exc}', file=sys.stderr)
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
