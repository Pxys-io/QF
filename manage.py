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


def _core_seed(name):
    from packs.core_platform import seed as core_seed
    return getattr(core_seed, name)()


def seed_modules():
    return _core_seed('seed_modules')


def seed_menu():
    return _core_seed('seed_menu')


def seed_quick_actions():
    return _core_seed('seed_quick_actions')


def seed_meta_tables():
    from packs.healthcare import seed as healthcare_seed
    return healthcare_seed.seed_meta_tables()


def seed_clinics():
    from packs.healthcare import seed as healthcare_seed
    return healthcare_seed.seed_clinics()


def seed_demo_doctor():
    from packs.healthcare import seed as healthcare_seed
    return healthcare_seed.seed_demo_doctor()


def seed_workflows():
    return _core_seed('seed_workflows')


def seed_pages():
    return _core_seed('seed_pages')


def seed_all():
    """Seed auth baseline plus the active pack-owned seed profile.

    Profiles are registered by connector packs (``core_platform``,
    ``healthcare``, generic ``project``/``warehouse``/``oncology``). The
    default follows the enabled packs: healthcare only when that pack loads.
    """
    import os
    profile = os.environ.get('QF_SEED_PROFILE', '').strip().lower()
    seed_roles()
    seed_admin()
    if profile:
        aliases = {'core': 'core_platform', 'hms': 'healthcare'}
        name = aliases.get(profile, profile)
    else:
        from hms.services.qf_connectors import configured_packs
        name = ('healthcare' if 'healthcare' in configured_packs()
                else 'core_platform')
    from hms.services.qf_seeders import SEED_PROFILES, run_seed_profile
    if name in SEED_PROFILES:
        run_seed_profile(name)
    else:
        print(f"  seed profile: {name!r} is not available for the active packs; skipped")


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
