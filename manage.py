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
    python manage.py search-reindex     # rebuild QF search indexes
    python manage.py search-status      # show QF search index health
    python manage.py create-admin       # create (or reset) the admin account
    python manage.py shell              # open a Python shell with the app context
"""

import argparse
import json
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


def _ensure_default_tenant():
    from hms.services.qf_tenancy import ensure_default_tenant
    tenant = ensure_default_tenant()
    db.session.commit()
    print(f"  Tenant: {tenant.slug} (id={tenant.id})")
    return tenant


def _default_tenant_id():
    try:
        from hms.services.qf_tenancy import current_tenant_id, _single_active_tenant
        tid = current_tenant_id()
        if tid is not None:
            return tid
        t = _single_active_tenant()
        return t.id if t else None
    except Exception:
        return None


def seed_roles(tenant_id=None):
    from hms.models import Role
    from hms.services.qf_permission_catalog import (DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS,
                             DB_ADMIN_ROLES)

    tid = tenant_id or _default_tenant_id()
    created = 0
    for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        q = Role.query.filter_by(name=name)
        if tid is not None and hasattr(Role, 'tenant_id'):
            q = q.filter_by(tenant_id=tid)
        role = q.first()
        if not role:
            role = Role(name=name, is_system_role=True,
                        table_permissions={}, module_permissions={})
            if tid is not None and hasattr(role, 'tenant_id'):
                role.tenant_id = tid
            db.session.add(role)
            created += 1
        role.description = ROLE_DESCRIPTIONS.get(name, role.description)
        role.permissions = {permission: True for permission in sorted(permission_names)}
        role.is_db_admin = name in DB_ADMIN_ROLES
        role.is_system_role = True
        if tid is not None and hasattr(role, 'tenant_id') and role.tenant_id is None:
            role.tenant_id = tid
    db.session.commit()
    print(f"  roles: {created} created, {len(DEFAULT_ROLE_PERMISSIONS)} total (permissions synced)")


def seed_admin(tenant_id=None):
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash

    tid = tenant_id or _default_tenant_id()
    rq = Role.query.filter_by(name='Admin')
    if tid is not None and hasattr(Role, 'tenant_id'):
        rq = rq.filter_by(tenant_id=tid)
    role = rq.first()
    if not role:
        raise RuntimeError('Admin role missing; run seed first')

    uq = User.query.filter_by(username=DEFAULT_ADMIN_USERNAME)
    if tid is not None and hasattr(User, 'tenant_id'):
        uq = uq.filter_by(tenant_id=tid)
    user = uq.first()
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
        if tid is not None and hasattr(user, 'tenant_id'):
            user.tenant_id = tid
        db.session.add(user)
        print(f"  admin user: created ({DEFAULT_ADMIN_USERNAME} / {DEFAULT_ADMIN_PASSWORD})")
    else:
        user.password_hash = generate_password_hash(DEFAULT_ADMIN_PASSWORD)
        user.active = True
        user.role_id = role.id
        if tid is not None and hasattr(user, 'tenant_id') and user.tenant_id is None:
            user.tenant_id = tid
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


def backfill_default_tenant(tenant_id):
    """Backfill tenant_id for existing single-tenant rows (idempotent)."""
    try:
        from hms.services.qf_tenancy import bypass_tenant_enforcement
    except Exception:
        from contextlib import nullcontext as bypass_tenant_enforcement
    with bypass_tenant_enforcement():
        try:
            from hms.services.qf_models import MODELS
            models = list(MODELS.values())
        except Exception:
            models = []
        # also include core models
        try:
            from hms.models import User, Role
            models = [User, Role] + [m for m in models if m not in (User, Role)]
        except Exception:
            pass
        seen = set()
        updated = 0
        for model in models:
            tname = getattr(model, '__tablename__', None)
            if not tname or tname in seen or tname == 'tenants':
                continue
            seen.add(tname)
            mapper = getattr(model, '__mapper__', None)
            cols = {c.key for c in mapper.column_attrs} if mapper else set()
            if 'tenant_id' not in cols:
                continue
            try:
                n = db.session.query(model).filter(getattr(model, 'tenant_id').is_(None)).update(
                    {getattr(model, 'tenant_id'): tenant_id}, synchronize_session=False)
                updated += (n or 0)
            except Exception:
                db.session.rollback()
        db.session.commit()
        print(f"  tenant backfill: updated {updated} rows -> tenant_id={tenant_id}")


def seed_all():
    import os
    profile = os.environ.get('QF_SEED_PROFILE', '')
    tenant = _ensure_default_tenant()
    tid = tenant.id
    # backfill legacy rows
    backfill_default_tenant(tid)
    # make tenant context available during seeding
    try:
        from hms.services.qf_tenancy import tenant_context
        ctx = tenant_context(tenant_id=tid)
        ctx.__enter__()
    except Exception:
        ctx = None
    try:
        seed_roles(tid)
        seed_admin(tid)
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
        # ensure catalogs are seeded for default tenant
        try:
            from packs.core_platform.services.catalogs import ensure_catalogs
            ensure_catalogs(tenant_id=tid)
        except Exception:
            pass
        # backfill again for any rows created during seed
        backfill_default_tenant(tid)
    finally:
        if ctx is not None:
            try:
                ctx.__exit__(None, None, None)
            except Exception:
                pass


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
        from hms.services.qf_migrations import (
            apply as apply_migrations, load_migrations,
        )
        if load_migrations():
            migration_result = apply_migrations(db.engine)
            print(f"Migration version: {len(migration_result['applied'])} "
                  f"migration(s) recorded")
            if migration_result['failed']:
                print("Migration failures:", migration_result['failed'])
                return 1
        else:
            print("Migration version: 0 migration(s) recorded")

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
        try:
            tenant = _ensure_default_tenant()
            backfill_default_tenant(tenant.id)
        except Exception as exc:
            print(f'  tenant backfill: skipped ({exc})')
        if not result['applied']:
            print('QF schema is already in sync.')
        return 0


def schema_migrate(destructive=False, dry_run=False):
    """Apply pending declarative migrations through the QF engine."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_migrations import apply

        result = apply(db.engine, allow_destructive=destructive, dry_run=dry_run)
        print(f'  database: {db.engine.url}')
        if dry_run:
            print('  DRY RUN — no changes applied')
            print(f'  would apply: {len(result["applied"])} migration(s)')
            for migration_id in result['applied']:
                print(f'    ~ {migration_id}')
            for change in result['changes']:
                print(f'      plan {change["id"]}: {change.get("planned")}')
                if change.get('data'):
                    for row in change['data']:
                        print(f'      backfill {row["table"]}: '
                              f'matched={row["matched"]} '
                              f'would_update={row["would_update"]}')
            return 0 if not result['failed'] else 1
        print(f'  applied: {len(result["applied"])} migration(s)')
        for migration_id in result['applied']:
            print(f'    + {migration_id}')
        for data_change in result.get('data_changes') or []:
            print(f'    ~ backfill {data_change["table"]}: '
                  f'matched={data_change["matched"]} '
                  f'updated={data_change["updated"]}')
        for skipped in result['skipped']:
            print(f'    ~ skipped {skipped["id"]}: {skipped["reason"]}')
        for failed in result['failed']:
            print(f'    ! failed {failed["id"]}: {failed["error"]}')
        if not result['applied'] and not result['failed'] and not result['skipped']:
            print('All migration specs are already applied.')
        # Auto-backfill tenant_id for single-tenant upgrades.
        try:
            tenant = _ensure_default_tenant()
            backfill_default_tenant(tenant.id)
        except Exception as exc:
            print(f'  tenant backfill: skipped ({exc})')
        if result['failed']:
            return 1
        if result['skipped']:
            print('Pending destructive migration not applied; pass '
                  '--destructive to rebuild affected tables.')
        return 0


def db_version_cmd():
    """Print the database schema/migration version summary."""
    with create_app(auto_migrate=False).app_context():
        from hms.services.qf_migrations import db_version

        info = db_version(db.engine)
        print(f'  database: {db.engine.url}')
        print(f'  current:  {info["current"] or "(empty)"}')
        print(f'  head:     {info["head"]}')
        print(f'  applied:  {info["applied_count"]}/{info["total"]}')
        if info['pending']:
            print(f'  pending:  {", ".join(info["pending"])}')
        if info['failed']:
            print(f'  failed:   {", ".join(info["failed"])}')
        if info['checksum_mismatches']:
            print('  checksum mismatches (applied migration files changed): '
                  + ', '.join(info['checksum_mismatches']))
        if info['in_sync']:
            print('  database is at migration head and checksums match.')
            return 0
        print('  database is NOT in sync; run `manage.py schema-migrate`'
              ' (inspect with `--dry-run`).')
        return 1


def schema_migration_new_cmd(slug: str, description: str | None = None):
    """Create the next numbered migration spec file."""
    from hms.services.qf_migrations import create_migration

    try:
        path = create_migration(slug, description=description)
    except Exception as exc:
        print(f'  error: {exc}')
        return 1
    print(f'  created: {path}')
    print('  add operations to the file, then validate with '
          '`schema-migrate --dry-run` and apply with `schema-migrate`.')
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
        for row in report['migrations']:
            if not row.get('checksum_ok', True):
                print(f'  checksum mismatch: {row["id"]} (applied file changed)')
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
        'schema-migrate', 'schema-migration-status', 'schema-migration-new',
        'db-version', 'schema-version',
        'search-reindex', 'search-status',
        'create-admin', 'tenant-create', 'tenant-backfill', 'shell',
        'pack-validate', 'pack-install', 'pack-upgrade', 'pack-uninstall',
        'pack-disable', 'pack-enable', 'pack-list', 'pack-lock',
        'pack-export', 'pack-plan',
    ])
    parser.add_argument('--destructive', action='store_true',
                        help='schema-sync / schema-migrate: allow SQLite table '
                             'rebuilds (never drops data without this flag)')
    parser.add_argument('--dry-run', action='store_true',
                        help='schema-migrate: report planned changes without applying')
    parser.add_argument('--slug', help='schema-migration-new: migration slug (lowercase-hyphens)')
    parser.add_argument('--description', help='schema-migration-new: migration description')
    parser.add_argument('--source', help='Pack source (path/URL/name) for pack commands')
    parser.add_argument('--name', help='Pack name for pack commands')
    parser.add_argument('--root', help='Project root (defaults to CWD / QF_PROJECT_ROOT)')
    parser.add_argument('--out', help='Output path for pack-export')
    parser.add_argument('--fmt', default='zip', help='Archive format for pack-export (zip/tar.gz)')
    parser.add_argument('--force', action='store_true', help='Force pack install/replace')
    parser.add_argument('--keep-data', action='store_true', help='Keep owned data/tables on uninstall/disable')
    parser.add_argument('--drop-data', action='store_true', help='Drop owned tables on uninstall when safe')
    parser.add_argument('--refresh', action='store_true', help='Rebuild lockfile from disk')
    parser.add_argument('--slug', help='Tenant slug for tenant-create')
    parser.add_argument('--tenant-name', help='Tenant display name for tenant-create')
    parser.add_argument('--admin-username', help='Tenant admin username')
    parser.add_argument('--admin-email', help='Tenant admin email')
    parser.add_argument('--admin-password', help='Tenant admin password')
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
        return schema_migrate(destructive=args.destructive, dry_run=args.dry_run)
    elif args.command == 'schema-migration-status':
        return schema_migration_status()
    elif args.command in ('db-version', 'schema-version'):
        return db_version_cmd()
    elif args.command == 'schema-migration-new':
        return schema_migration_new_cmd(args.slug or '', args.description)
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
    elif args.command == 'tenant-create':
        with create_app(auto_migrate=False).app_context():
            from hms.services.qf_tenancy import ensure_default_tenant
            from hms.models import Role, User
            from werkzeug.security import generate_password_hash
            slug = (args.slug or '').strip()
            name = (args.tenant_name or args.name or slug or 'Tenant').strip()
            if not slug:
                print('tenant-create requires --slug')
                return 2
            from hms.services.qf_tenancy import _get_tenant_by_slug
            existing = _get_tenant_by_slug(slug)
            if existing:
                tenant = existing
                print(f"  tenant exists: {tenant.slug} (id={tenant.id})")
            else:
                from hms.services.qf_models import get_model
                Tenant = get_model('Tenant')
                tenant = Tenant(slug=slug, name=name, is_active=True, settings={})
                db.session.add(tenant)
                db.session.flush()
                print(f"  tenant created: {tenant.slug} (id={tenant.id})")
            db.session.commit()
            # seed roles/catalogs/admin for this tenant
            seed_roles(tenant.id)
            try:
                from packs.core_platform.services.catalogs import ensure_catalogs
                ensure_catalogs(tenant_id=tenant.id)
            except Exception:
                pass
            admin_username = (args.admin_username or f'admin.{slug}').strip()
            admin_email = (args.admin_email or f'{admin_username}@local.test').strip()
            admin_password = args.admin_password or DEFAULT_ADMIN_PASSWORD
            rq = Role.query.filter_by(name='Admin')
            if hasattr(Role, 'tenant_id'):
                rq = rq.filter_by(tenant_id=tenant.id)
            role = rq.first()
            uq = User.query.filter_by(username=admin_username)
            if hasattr(User, 'tenant_id'):
                uq = uq.filter_by(tenant_id=tenant.id)
            user = uq.first()
            if not user:
                user = User(username=admin_username, email=admin_email,
                            password_hash=generate_password_hash(admin_password),
                            first_name='Tenant', last_name='Admin',
                            employee_id=f'EMP-{slug[:8].upper()}-001',
                            role_id=role.id if role else None, active=True)
                if hasattr(user, 'tenant_id'):
                    user.tenant_id = tenant.id
                db.session.add(user)
                print(f"  tenant admin: created ({admin_username})")
            else:
                if hasattr(user, 'tenant_id') and user.tenant_id is None:
                    user.tenant_id = tenant.id
                print(f"  tenant admin: exists ({admin_username})")
            db.session.commit()
            return 0
    elif args.command == 'tenant-backfill':
        with create_app(auto_migrate=False).app_context():
            tenant = _ensure_default_tenant()
            backfill_default_tenant(tenant.id)
            return 0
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
