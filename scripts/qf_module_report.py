"""Core Python-module purity report.

The objective is that no non-essential module lives in Python. The core may
contain only:

* **auth** — authentication, session, User/Role mapping, login forms
* **I/O** — file storage, upload/download, object storage, data/config loaders
* **HTTP/API** — the Flask app factory and the generic QF page/action/query routes
* **QF engine** — the interpreter, schema/DB engine, page runtime, dynamic
  MetaTable engine, workflow engine and the permission catalogue
* **external connector packs** — `packs/<name>/` (explicitly allowed)

Vertical/job modules must live in packs. This report prints the category of
every allowed core module, so the boundary is visible rather than hidden.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# module -> (category, reason)
ALLOWED_CORE = {
    # auth
    'hms/views/auth.py': ('auth', 'login/logout/register/profile'),
    'hms/models.py': ('auth', 'User/Role auth ORM + core_platform re-export'),
    'hms/webforms.py': ('auth', 'LoginForm/UserForm only'),
    # I/O
    'hms/services/storage.py': ('io', 'local file storage'),
    'hms/services/i18n.py': ('io', 'i18n loader'),
    'hms/services/locale.py': ('io', 'locale loader'),
    'hms/services/localization.py': ('io', 'localization loader'),
    'hms/services/translation.py': ('io', 'translation loader'),
    'hms/services/r2.py': ('io', 'object-storage connector'),
    'hms/services/media.py': ('io', 'media processing'),
    'hms/services/storage_adapters/__init__.py': ('io', 'storage adapter package'),
    'hms/services/storage_adapters/interface.py': ('io', 'storage adapter interface'),
    'hms/services/storage_adapters/local.py': ('io', 'local storage adapter'),
    'hms/services/storage_adapters/memory.py': ('io', 'in-memory storage adapter'),
    'hms/services/storage_adapters/s3.py': ('io', 's3 storage adapter'),
    'hms/services/storage_adapters/manager.py': ('io', 'storage manager'),
    'hms/services/storage_adapters/migration.py': ('io', 'storage migration'),
    'hms/services/storage_adapters/quota.py': ('io', 'storage quota'),
    'hms/services/catalogs.py': ('io', 'generic catalog data loader'),
    'hms/services/operations.py': ('io', 'settings/threshold loader'),
    # HTTP/API
    'hms/__init__.py': ('api', 'application factory'),
    'hms/config.py': ('api', 'configuration'),
    'hms/extensions.py': ('api', 'Flask extension wiring'),
    'hms/views/pages.py': ('api', 'QF page/action/query HTTP surface'),
    'hms/views/builder.py': ('api', 'QF visual builder UI/API surface'),
    'hms/views/api.py': ('api', 'QF api surface'),
    'hms/i18n/__init__.py': ('engine', 'i18n package'),
    # QF engine
    'hms/utils.py': ('engine', 'generic helpers + audit writer'),
    'hms/permissions.py': ('engine', 'permission catalogue + registration API'),
    'hms/capabilities/__init__.py': ('engine', 'capability package exports'),
    'hms/capabilities/registry.py': ('engine', 'generic command registry'),
    'hms/services/pages.py': ('engine', 'QF page runtime'),
    'hms/services/qf_connectors.py': ('engine', 'pack loader'),
    'hms/services/qf_context.py': ('engine', 'context-provider registry'),
    'hms/services/qf_crud.py': ('engine', 'CRUD permission engine'),
    'hms/services/qf_db.py': ('engine', 'qf/db tables/relations loader'),
    'hms/services/qf_domain.py': ('engine', 'domain-service registry'),
    'hms/services/qf_language.py': ('engine', 'QF language interpreter'),
    'hms/services/qf_migrations.py': ('engine', 'migration engine'),
    'hms/services/qf_models.py': ('engine', 'core/pack model registry'),
    'hms/services/qf_permissions.py': ('engine', 'permission engine'),
    'hms/services/qf_queries.py': ('engine', 'query registry'),
    'hms/services/qf_predicates.py': ('engine', 'declarative view predicate evaluator'),
    'hms/services/qf_rules.py': ('engine', 'rule-equation engine'),
    'hms/services/qf_schema.py': ('engine', 'schema/auto-migration engine'),
    'hms/services/qf_seeders.py': ('engine', 'seeder registry'),
    'hms/services/qf_app.py': ('engine', 'QF app identity/navigation loader'),
    'hms/services/qf_builder.py': ('engine', 'QF visual builder engine'),
    'hms/services/qf_services.py': ('engine', 'declarative service registry/runtime'),
    'hms/services/qf_steps.py': ('engine', 'QF declarative step engine and primitives'),
    'hms/services/qf_bend.py': ('engine', 'Bend booking proof and runtime guard'),
    'hms/services/qf_catalogs.py': ('engine', 'catalog-provider hook'),
    'hms/services/qf_access.py': ('engine', 'access control hook'),
    'hms/services/qf_api.py': ('engine', 'api hook'),
    'hms/services/qf_i18n.py': ('engine', 'i18n hook'),
    'hms/services/qf_locale.py': ('engine', 'locale hook'),
    'hms/services/qf_localization.py': ('engine', 'localization hook'),
    'hms/services/qf_metering.py': ('engine', 'metering hook'),
    'hms/services/qf_packs.py': ('engine', 'packs hook'),
    'hms/services/qf_search.py': ('engine', 'search hook'),
    'hms/services/qf_translation.py': ('engine', 'translation hook'),
    'hms/services/qf_settings.py': ('engine', 'settings I/O hook'),
    'hms/services/qf_dynamic.py': ('engine', 'dynamic MetaTable provider hook'),
    'hms/services/qf_workflow.py': ('engine', 'workflow provider hook'),
    'hms/services/qf_permission_catalog.py': ('engine', 'permission catalogue + registration API'),
    'hms/services/events.py': ('engine', 'generic event writer'),
    'hms/services/dynamic.py': ('engine', 'MetaTable dynamic-model engine'),
    'hms/services/workflow.py': ('engine', 'workflow state machine'),
    'hms/widgets/__init__.py': ('engine', 'generic widget renderer'),
    'hms/services/qf_jobs.py': ('engine', 'report job queue and status'),
    'hms/services/qf_reporting.py': ('engine', 'reporting platform primitives'),
}


def module_purity() -> dict:
    core = sorted(p for p in (ROOT / 'hms').rglob('*.py')
                  if '__pycache__' not in p.parts)
    packs = sorted(p for p in (ROOT / 'packs').rglob('*.py')
                   if '__pycache__' not in p.parts)
    unexpected = []
    categories: dict[str, list[str]] = {}
    for path in core:
        rel = str(path.relative_to(ROOT))
        if rel not in ALLOWED_CORE:
            unexpected.append(rel)
        else:
            category = ALLOWED_CORE[rel][0]
            categories.setdefault(category, []).append(rel)
    allowed = len(core) - len(unexpected)
    return {
        'core': core,
        'packs': packs,
        'allowed': allowed,
        'unexpected': unexpected,
        'categories': categories,
        'purity': (allowed / len(core) * 100.0) if core else 100.0,
    }


def main() -> int:
    stats = module_purity()
    print('QF CORE MODULE PURITY')
    print(f'  core Python modules:       {len(stats["core"])}')
    print(f'  allowed infrastructure:    {stats["allowed"]}')
    print(f'  non-essential modules:     {len(stats["unexpected"])}')
    print(f'  pack connector modules:    {len(stats["packs"])}')
    print(f'  core purity:               {stats["purity"]:.1f}%')
    print('\n  boundary categories:')
    for category in ('auth', 'io', 'api', 'engine'):
        names = stats['categories'].get(category, [])
        print(f'    {category:8s} {len(names):2d}  ' + ', '.join(
            Path(name).name for name in names))
    if stats['unexpected']:
        print('\n  NON-ESSENTIAL CORE MODULES:')
        for rel in stats['unexpected']:
            print(f'    - {rel}')
        print('\nFAIL: move these into packs/<name>/ as external connectors.')
        return 1
    print('\nOK no non-essential Python module in the core')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
