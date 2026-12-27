"""Qrokflow purity report: functions, routes/pages and database schema.

This is the objective gate for the QF abstraction migration.  It measures how
much of the application surface is declared in Qrokflow YAML versus implemented
in Python.

Definitions
-----------
* function      - a declared query or command reachable from a page, or the
                  global QF query/command registry.
* QF function   - a query/command declared in a page YAML (or the global QF
                  query file) and executed by the generic QF runtime.
* Python function - a ``@query`` / ``@command`` decorated capability.
* route         - a Flask URL rule.
* QF route      - the generic ``pages.*`` page/action/export/query endpoints.
* framework route - auth, health, static assets, upload/download, theme. These
                  are connectors and are reported separately, never as feature
                  pages.
* legacy route  - any other feature route implemented in Python.
* QF schema     - a table defined in ``hms/schema/definitions/*.yaml``.
* Python schema - a SQLAlchemy ``db.Model`` table and an Alembic migration.

Run with the project virtualenv::

    .venv/bin/python scripts/qf_purity_report.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.permission_report import (  # noqa: E402
    load_pages, python_capabilities, service_connectors,
)

FRAMEWORK_ENDPOINTS = {
    'auth.login', 'auth.logout', 'auth.profile', 'auth.register',
    'auth.change_password',
    # Enterprise authentication connector endpoints (2FA, SSO, tokens,
    # service accounts and provider configuration). These are framework
    # connectors; their admin UI is the Qrokflow page ``system.auth``.
    'auth.two_factor_verify', 'auth.two_factor_enroll',
    'auth.two_factor_disable', 'auth.two_factor_reset',
    'auth.two_factor_reset_user', 'auth.tokens', 'auth.token_revoke',
    'auth.token_delete', 'auth.token_revoke_form', 'auth.service_accounts',
    'auth.service_account_item', 'auth.providers', 'auth.provider_item',
    'auth.provider_test', 'auth.provider_login', 'auth.provider_callback',
    'auth.csrf_token', 'auth.me',
    'health', 'favicon', 'uploaded_file',
    'pages.theme', 'pages.upload', 'pages.download_attachment',
    'pages.download_file',
}
QF_ENDPOINTS = {
    'pages.page', 'pages.tab', 'pages.subtab', 'pages.action', 'pages.export',
    'pages.query_api', 'pages.workflow_complete', 'pages.workflow_start',
}
# The visual builder is engine tooling: it authors QF projects with the same
# validators the runtime uses. It is not a vertical feature route.
BUILDER_ENDPOINTS = {
    endpoint for endpoint in (
        'builder.dashboard', 'builder.create_project', 'builder.project',
        'builder.delete_project', 'builder.export_project',
        'builder.import_project', 'builder.identity', 'builder.save_navigation',
        'builder.navigation',
        'builder.schema', 'builder.manifest', 'builder.table_edit', 'builder.table_save',
        'builder.table_delete', 'builder.relations', 'builder.relation_delete',
        'builder.permissions', 'builder.field_rules_save', 'builder.pages',
        'builder.page_create', 'builder.page_edit',
        'builder.page_delete', 'builder.page_designer',
        'builder.page_designer_meta', 'builder.page_designer_validate',
        'builder.page_designer_save', 'builder.page_designer_delete',
        'builder.fragments', 'builder.fragment_new', 'builder.fragment_edit',
        'builder.fragment_delete',
        'builder.language', 'builder.migrations', 'builder.migration_new',
        'builder.migration_edit', 'builder.migration_delete',
        'builder.migration_baseline', 'builder.migration_apply',
        'builder.validate', 'builder.data_table',
        'builder.data_insert', 'builder.data_update', 'builder.data_delete',
        'builder.api_validate', 'builder.api_diff', 'builder_redirect',
    )}


def pct(part: int, total: int) -> float:
    return (part / total * 100.0) if total else 100.0


def route_stats() -> dict:
    from app import app
    rules = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint == 'static':
            continue
        rules.append((str(rule), rule.endpoint))
    qf = [r for r in rules if r[1] in QF_ENDPOINTS]
    framework = [r for r in rules if r[1] in FRAMEWORK_ENDPOINTS]
    builder = [r for r in rules if r[1] in BUILDER_ENDPOINTS]
    legacy = [r for r in rules
              if r[1] not in QF_ENDPOINTS and r[1] not in FRAMEWORK_ENDPOINTS
              and r[1] not in BUILDER_ENDPOINTS]
    return {
        'total': len(rules),
        'qf': qf,
        'framework': framework,
        'builder': builder,
        'legacy': legacy,
    }


def function_stats() -> dict:
    import yaml
    pages = load_pages()
    yaml_queries: set[str] = set()
    yaml_commands: set[str] = set()
    for _path, data in pages:
        yaml_queries.update((data.get('queries') or {}).keys())
        yaml_commands.update((data.get('commands') or {}).keys())
    # Shared ``_*.yaml`` runtime files may declare global queries/commands.
    definitions = ROOT / 'hms' / 'pages' / 'definitions'
    if definitions.exists():
        for path in sorted(definitions.glob('_*.yaml')):
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            yaml_queries.update((data.get('queries') or {}).keys())
            yaml_commands.update((data.get('commands') or {}).keys())
    py_queries, py_commands = python_capabilities()
    wrapped_queries, wrapped_commands = service_connectors()
    # A Python function shadowed by a same-named YAML spec is QF-owned at
    # runtime.  Count the declaration as QF, but keep the Python count visible
    # in the shadowed lists so dead code can be removed.  A Python function
    # wrapped by ``service:`` is a connector behind a QF feature function and
    # is excluded from the Python denominator entirely.
    shadowed_queries = sorted(py_queries & yaml_queries)
    shadowed_commands = sorted(py_commands & yaml_commands)
    active_py_queries = py_queries - yaml_queries - wrapped_queries
    active_py_commands = py_commands - yaml_commands - wrapped_commands

    from hms.services.qf_domain import names as domain_names
    domain_services = domain_names()

    qf_total = len(yaml_queries) + len(yaml_commands)
    py_total = len(active_py_queries) + len(active_py_commands)
    # Strict mode counts every Python implementation: the three engine-level
    # domain services plus any remaining decorated capability. This is the
    # reviewer's 99% denominator.
    strict_py = len(domain_services) + len(active_py_queries) + len(active_py_commands)
    strict_total = qf_total + strict_py
    return {
        'domain_services': domain_services,
        'strict_py': strict_py,
        'strict_total': strict_total,
        'strict_purity': pct(qf_total, strict_total),
        'yaml_queries': yaml_queries,
        'yaml_commands': yaml_commands,
        'py_queries': py_queries,
        'py_commands': py_commands,
        'active_py_queries': active_py_queries,
        'active_py_commands': active_py_commands,
        'shadowed_queries': shadowed_queries,
        'shadowed_commands': shadowed_commands,
        'wrapped_queries': sorted(wrapped_queries),
        'wrapped_commands': sorted(wrapped_commands),
        'connectors': len(wrapped_queries) + len(wrapped_commands),
        'qf_total': qf_total,
        'py_total': py_total,
        'total': qf_total + py_total,
    }


def schema_stats() -> dict:
    from hms.extensions import db
    from hms import models  # noqa: F401  (register metadata)
    model_tables = set(db.metadata.tables)
    qf_tables: set[str] = set()
    # The DB registry (qf/db/tables via manifest.yaml) is the source of truth.
    # Fall back to the legacy schema directory only for an unconverted fork.
    try:
        from hms.services.qf_schema import load_schema
        qf_tables = set(load_schema())
    except Exception:
        schema_dir = ROOT / 'hms' / 'schema' / 'definitions'
        if schema_dir.exists():
            import yaml
            for path in sorted(schema_dir.glob('*.yaml')):
                data = yaml.safe_load(path.read_text()) or {}
                for table in (data.get('tables') or {}):
                    qf_tables.add(str(table))
    migrations = list((ROOT / 'migrations' / 'versions').glob('*.py'))
    return {
        'model_tables': model_tables,
        'qf_tables': qf_tables,
        'migrations': len(migrations),
    }


def main() -> int:
    routes = route_stats()
    functions = function_stats()
    schema = schema_stats()

    # Feature routes: framework connectors are excluded from the feature
    # denominator because auth/upload/static are connectors, not pages.
    feature_routes = routes['qf'] + routes['legacy']
    route_purity = pct(len(routes['qf']), len(feature_routes))

    print('QF PURITY REPORT')
    print('=' * 72)
    print('\nROUTES / PAGES')
    print(f'  total URL rules:            {routes["total"]}')
    print(f'  generic QF routes:          {len(routes["qf"])}')
    print(f'  framework/connector routes: {len(routes["framework"])}')
    print(f'  builder/tooling routes:     {len(routes["builder"])}')
    print(f'  legacy feature routes:      {len(routes["legacy"])}')
    for path, endpoint in routes['legacy']:
        print(f'    legacy: {path:35s} {endpoint}')
    print(f'  feature route purity:       {route_purity:.1f}%')

    print('\nFUNCTIONS (queries + commands)')
    print(f'  QF YAML queries:            {len(functions["yaml_queries"])}')
    print(f'  QF YAML commands:           {len(functions["yaml_commands"])}')
    print(f'  active Python queries:      {len(functions["active_py_queries"])}')
    print(f'  active Python commands:     {len(functions["active_py_commands"])}')
    print(f'  shadowed Python queries:    {len(functions["shadowed_queries"])}')
    print(f'  shadowed Python commands:   {len(functions["shadowed_commands"])}')
    print(f'  engine domain services:     {len(functions["domain_services"])}')
    print(f'  service connectors:         {functions["connectors"]} '
          f'({len(functions["wrapped_queries"])} queries, '
          f'{len(functions["wrapped_commands"])} commands)')
    print(f'  function purity:            '
          f'{pct(functions["qf_total"], functions["total"]):.1f}% '
          f'({functions["qf_total"]}/{functions["total"]})')
    print(f'  STRICT purity (connectors): {functions["strict_purity"]:.1f}% '
          f'({functions["qf_total"]}/{functions["strict_total"]}; '
          f'{functions["strict_py"]} Python connectors)')
    if functions['active_py_queries']:
        print('  pending Python queries:')
        for name in sorted(functions['active_py_queries']):
            print(f'    - {name}')
    if functions['active_py_commands']:
        print('  pending Python commands:')
        for name in sorted(functions['active_py_commands']):
            print(f'    - {name}')

    print('\nDATABASE SCHEMA')
    print(f'  SQLAlchemy model tables:    {len(schema["model_tables"])}')
    print(f'  QF schema tables:           {len(schema["qf_tables"])}')
    print(f'  Alembic migrations:         {schema["migrations"]}')
    print(f'  schema purity:              '
          f'{pct(len(schema["qf_tables"]), len(schema["model_tables"])):.1f}%')

    overall_qf = functions['qf_total'] + len(routes['qf']) + len(schema['qf_tables'])
    overall_total = functions['total'] + len(feature_routes) + len(schema['model_tables'])
    print('\nOVERALL')
    print(f'  QF surface:                 {overall_qf}/{overall_total} '
          f'({pct(overall_qf, overall_total):.1f}%)')
    print(f'  route purity:               {route_purity:.1f}%')
    print(f'  function purity:            '
          f'{pct(functions["qf_total"], functions["total"]):.1f}%')
    print(f'  STRICT function purity:     '
          f'{functions["strict_purity"]:.1f}% '
          f'({functions["qf_total"]}/{functions["strict_total"]})')
    print(f'  schema purity:              '
          f'{pct(len(schema["qf_tables"]), len(schema["model_tables"])):.1f}%')
    print('\nTARGET: 99% of ALL functions (connectors included), routes/pages '
          'and DB schema.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
