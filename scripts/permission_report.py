"""Print Qrokflow permission coverage across page definitions and roles.

The report is deliberately read-only: it parses YAML page definitions and the
Python capability catalogue without touching the database.  It is the human
readable companion to ``tests/permission_coverage.py``.
"""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hms.services.qf_permission_catalog import (  # noqa: E402
    ALL_PERMISSIONS, DEFAULT_ROLE_PERMISSIONS, PERMISSION_GROUPS,
)

from hms.services.qf_connectors import load_packs
load_packs()

def _page_dirs():
    env = [p for p in os.environ.get('QF_PAGES_DIR', '').replace(os.pathsep, ',').split(',') if p.strip()]
    if env:
        return [Path(p) for p in env]
    dirs = []
    for name in [n.strip() for n in os.environ.get('QF_PACKS', 'core_platform,healthcare').split(',') if n.strip()]:
        d = ROOT / 'packs' / name / 'pages'
        if d.is_dir():
            dirs.append(d)
    legacy = ROOT / 'hms' / 'pages' / 'definitions'
    if not dirs and legacy.is_dir():
        dirs.append(legacy)
    return dirs or [legacy]

PAGE_DIRS = _page_dirs()
PAGE_DIR = PAGE_DIRS[0]  # backward compat
CAPABILITY_DIR = ROOT / 'hms' / 'capabilities'

GUARD_KEYS = (
    'permission', 'view_permission', 'edit_permission', 'required_permission',
    'options_permission', 'options_by_permission', 'fixed_by_permission',
    'required_by_permission', 'readonly_by_permission', 'field_rules', 'access',
    'all_permissions', 'permissions',
)
SENSITIVE = {
    'availability', 'status', 'role_id', 'is_active', 'paid_amount',
    'payment_amount', 'payment_method', 'amount', 'total_amount',
    'approved_amount', 'password', 'permissions', 'triage_level', 'zone',
    'disposition', 'medication_name', 'medications', 'blood_type', 'units',
}
GROUP_SHORT = {
    'General': 'Gen', 'Administration': 'Admin', 'Patients': 'Pat',
    'Clinical': 'Clin', 'Financial': 'Fin', 'Reporting': 'Rep',
    'Forms': 'Forms', 'Workflows': 'Wkfl',
}


def page_files() -> list[Path]:
    files = []
    for d in PAGE_DIRS:
        if d.is_dir():
            files.extend(d.glob('*.yaml'))
    # dedupe by name, keep first
    seen = {}
    for p in files:
        seen.setdefault(p.name, p)
    return sorted(seen.values(), key=lambda p: p.name)


def load_pages() -> list[tuple[Path, dict]]:
    pages = []
    for path in page_files():
        pages.append((path, yaml.safe_load(path.read_text(encoding='utf-8')) or {}))
    return pages


def spec_names(spec) -> list[str]:
    """Flatten a permission spec (string, list, ``{any: []}``, ``{all: []}``)."""
    if not spec:
        return []
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, dict):
        if 'any' in spec:
            return spec_names(spec.get('any'))
        if 'all' in spec:
            return spec_names(spec.get('all'))
        return [str(key) for key, value in spec.items() if value]
    return [str(name) for name in spec if name]


def _rule_names(rule: dict) -> list[str]:
    return spec_names(rule.get('permission') or rule.get('permissions')
                      or rule.get('all_permissions'))


def guard_names(item: dict) -> set[str]:
    """Every permission named by a field/action/command policy key."""
    found: set[str] = set()
    for key in ('permission', 'view_permission', 'edit_permission',
                'required_permission', 'options_permission', 'all_permissions'):
        found.update(spec_names(item.get(key)))
    for key in ('options_by_permission', 'fixed_by_permission',
                'required_by_permission', 'readonly_by_permission'):
        value = item.get(key)
        if isinstance(value, dict):
            found.update(str(name) for name in value)
        elif isinstance(value, list):
            for entry in value:
                if isinstance(entry, dict):
                    found.update(_rule_names(entry))
    for rule in item.get('field_rules') or []:
        if isinstance(rule, dict):
            found.update(_rule_names(rule))
    access = item.get('access') or {}
    if isinstance(access, dict):
        for key in ('view', 'edit', 'required', 'options', 'fixed',
                    'required_by', 'readonly_by'):
            found.update(spec_names(access.get(key)))
        for rule in access.get('rules') or []:
            if isinstance(rule, dict):
                found.update(_rule_names(rule))
    return found


def has_guard(item: dict) -> bool:
    return any(key in item for key in GUARD_KEYS)


def iter_fields(fields, inherited_guarded: bool = False,
                inherited_perms: frozenset[str] = frozenset(),
                path: tuple[str, ...] = ()):
    """Yield ``(field, guarded, permission_names, path)`` for nested fields."""
    for field in fields or []:
        if not isinstance(field, dict):
            continue
        key = str(field.get('key') or '')
        field_path = path + (key,)
        guarded = inherited_guarded or has_guard(field)
        perms = frozenset(inherited_perms | guard_names(field))
        yield field, guarded, perms, field_path
        if field.get('fields'):
            yield from iter_fields(field['fields'], guarded, perms, field_path)


def python_capabilities() -> tuple[set[str], set[str]]:
    """Names registered by ``@query(...)`` / ``@command(...)`` decorators."""
    queries: set[str] = set()
    commands: set[str] = set()
    for path in sorted(CAPABILITY_DIR.glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                if not isinstance(decorator.func, ast.Name):
                    continue
                if decorator.func.id not in ('query', 'command'):
                    continue
                if not decorator.args or not isinstance(decorator.args[0], ast.Constant):
                    continue
                target = queries if decorator.func.id == 'query' else commands
                target.add(str(decorator.args[0].value))
    return queries, commands


def service_connectors() -> tuple[set[str], set[str]]:
    """Python query/command names wrapped by a QF ``service:`` spec.

    Such a capability is a connector behind a QF-owned feature function, not a
    page-facing Python function. The report excludes it from the Python
    denominator.
    """
    queries: set[str] = set()
    commands: set[str] = set()
    sources: list[dict] = []
    for path, data in load_pages():
        sources.append(data)
    for _page_dir in PAGE_DIRS:
        if not _page_dir.is_dir():
            continue
        for path in sorted(_page_dir.glob('_*.yaml')):
            sources.append(yaml.safe_load(path.read_text(encoding='utf-8')) or {})
    for data in sources:
        for name, spec in (data.get('queries') or {}).items():
            service = (spec or {}).get('service')
            if service:
                queries.add(str(service))
        for name, spec in (data.get('commands') or {}).items():
            service = (spec or {}).get('service')
            if service:
                commands.add(str(service))
    return queries, commands


def permitted(role_perms: set[str], item: dict) -> bool:
    if not item:
        return True
    if item.get('all_permissions'):
        names = spec_names(item['all_permissions'])
        return bool(names) and all(name in role_perms for name in names)
    spec = item.get('permissions') or item.get('permission')
    if not spec:
        return True
    return any(name in role_perms for name in spec_names(spec))


def collect() -> dict:
    pages = load_pages()
    view_query_names: list[str] = []
    action_command_names: list[str] = []
    stats = {
        'pages': 0, 'views': 0, 'fields': 0, 'guarded_fields': 0,
        'sensitive_fields': 0, 'sensitive_unguarded': [],
        'page_actions': 0, 'guarded_actions': 0, 'unguarded_actions': [],
        'native_commands': 0, 'guarded_commands': 0, 'unguarded_commands': [],
        'query_specs': 0, 'guarded_queries': 0, 'unguarded_queries': [],
        'files': {}, 'role_pages': {role: set() for role in DEFAULT_ROLE_PERMISSIONS},
        'view_queries': {'yaml': 0, 'python': 0, 'unknown': 0},
        'action_commands': {'yaml': 0, 'python': 0, 'unknown': 0},
        'yaml_queries': set(), 'yaml_commands': set(),
    }
    for path, data in pages:
        fname = path.name
        is_page = not fname.startswith('_')
        if is_page:
            stats['pages'] += 1
        file_stats = stats['files'].setdefault(
            fname, {'fields': 0, 'guarded': 0, 'sensitive': 0})
        views = data.get('views') or {}
        for view_key, view in views.items():
            stats['views'] += 1
            for field, guarded, perms, _field_path in iter_fields(
                    view.get('fields')):
                stats['fields'] += 1
                file_stats['fields'] += 1
                if guarded:
                    stats['guarded_fields'] += 1
                    file_stats['guarded'] += 1
                key = str(field.get('key') or '')
                if key in SENSITIVE:
                    stats['sensitive_fields'] += 1
                    file_stats['sensitive'] += 1
                    if not guarded:
                        stats['sensitive_unguarded'].append(
                            f'{fname}:{view_key}:{key}')
            query_name = view.get('query')
            if isinstance(query_name, str):
                view_query_names.append(query_name)
        for action_key, action in (data.get('actions') or {}).items():
            stats['page_actions'] += 1
            if has_guard(action):
                stats['guarded_actions'] += 1
            else:
                stats['unguarded_actions'].append(f'{fname}:{action_key}')
            command_name = action.get('command')
            if isinstance(command_name, str):
                action_command_names.append(command_name)
        for name, spec in (data.get('commands') or {}).items():
            stats['native_commands'] += 1
            if has_guard(spec):
                stats['guarded_commands'] += 1
            else:
                stats['unguarded_commands'].append(f'{fname}:{name}')
            stats['yaml_commands'].add(name)
        for name, spec in (data.get('queries') or {}).items():
            stats['query_specs'] += 1
            if has_guard(spec):
                stats['guarded_queries'] += 1
            else:
                stats['unguarded_queries'].append(f'{fname}:{name}')
            stats['yaml_queries'].add(name)
        tabs = (data.get('page') or {}).get('tabs') or []
        if is_page:
            for role, role_perms in DEFAULT_ROLE_PERMISSIONS.items():
                if any(permitted(role_perms, tab) for tab in tabs):
                    stats['role_pages'][role].add(str(data.get('key') or fname))

    py_queries, py_commands = python_capabilities()
    connector_queries, connector_commands = service_connectors()
    stats['python_queries'] = py_queries
    stats['python_commands'] = py_commands
    stats['connector_queries'] = connector_queries
    stats['connector_commands'] = connector_commands
    for name in view_query_names:
        if name in stats['yaml_queries']:
            stats['view_queries']['yaml'] += 1
        elif name in py_queries:
            stats['view_queries']['python'] += 1
        else:
            stats['view_queries']['unknown'] += 1
    for name in action_command_names:
        if name in stats['yaml_commands']:
            stats['action_commands']['yaml'] += 1
        elif name in py_commands:
            stats['action_commands']['python'] += 1
        else:
            stats['action_commands']['unknown'] += 1
    return stats


def _percent(part: int, whole: int) -> float:
    return part / whole * 100 if whole else 0.0


def print_report(stats: dict) -> None:
    print('QROKFLOW PERMISSION COVERAGE')
    print(f"  pages: {stats['pages']}")
    print(f"  views: {stats['views']}")
    print(f"  fields: {stats['fields']} (including repeater children)")
    print(f"  guarded fields: {stats['guarded_fields']} "
          f"({_percent(stats['guarded_fields'], stats['fields']):.1f}%)")
    print(f"  sensitive fields: {stats['sensitive_fields']}")
    print(f"  sensitive fields without guard: {len(stats['sensitive_unguarded'])}")
    print(f"  page actions: {stats['page_actions']}, "
          f"guarded: {stats['guarded_actions']}")
    print(f"  native commands: {stats['native_commands']}, "
          f"guarded: {stats['guarded_commands']}")
    print(f"  page queries: {stats['query_specs']}, "
          f"guarded: {stats['guarded_queries']}")
    print('  roles: ' + ', '.join(
        f'{name}={len(perms)}' for name, perms in DEFAULT_ROLE_PERMISSIONS.items()))
    print(f"  permission catalogue: {len(ALL_PERMISSIONS)} capabilities "
          f"in {len(PERMISSION_GROUPS)} groups")

    yaml_q, yaml_c = stats['yaml_queries'], stats['yaml_commands']
    py_q = stats['python_queries'] - stats['connector_queries'] - yaml_q
    py_c = stats['python_commands'] - stats['connector_commands'] - yaml_c
    print('\n  migration: YAML-native vs Python capabilities')
    print(f"    queries declared: YAML {len(yaml_q)}, Python {len(py_q)}, "
          f"connectors {len(stats['connector_queries'])} "
          f"({_percent(len(yaml_q), len(yaml_q) + len(py_q)):.1f}% YAML)")
    print(f"    commands declared: YAML {len(yaml_c)}, Python {len(py_c)}, "
          f"connectors {len(stats['connector_commands'])} "
          f"({_percent(len(yaml_c), len(yaml_c) + len(py_c)):.1f}% YAML)")
    usage = stats['view_queries']
    print(f"    view queries resolved: YAML {usage['yaml']}, "
          f"Python {usage['python']}, unknown {usage['unknown']}")
    usage = stats['action_commands']
    print(f"    action commands resolved: YAML {usage['yaml']}, "
          f"Python {usage['python']}, unknown {usage['unknown']}")

    roles = list(DEFAULT_ROLE_PERMISSIONS)
    groups = list(PERMISSION_GROUPS)
    header = '  role capability matrix (counts):'
    print('\n' + header)
    print('    ' + 'role'.ljust(18) + 'total   '
          + ' '.join(GROUP_SHORT.get(group, group[:5]).rjust(5) for group in groups)
          + '  pages')
    total_caps = len(ALL_PERMISSIONS)
    for role in roles:
        perms = DEFAULT_ROLE_PERMISSIONS[role]
        by_group = [sum(1 for name in PERMISSION_GROUPS[group] if name in perms)
                    for group in groups]
        print(f'    {role:18s}{len(perms):3d}/{total_caps:<3d} '
              + ' '.join(str(count).rjust(5) for count in by_group)
              + f'  {len(stats["role_pages"][role]):2d}/{stats["pages"]}')

    print('\n  guarded fields by file:')
    for fname, counts in sorted(stats['files'].items(),
                                key=lambda item: (-item[1]['guarded'], item[0])):
        print(f"    {fname:42s} {counts['guarded']:3d}/{counts['fields']:3d}"
              f"  sensitive {counts['sensitive']:2d}")
    print('\n  unguarded page actions: '
          + (', '.join(stats['unguarded_actions']) or 'none'))
    print('  unguarded native commands: '
          + (', '.join(stats['unguarded_commands']) or 'none'))
    print('  unguarded page queries: '
          + (', '.join(stats['unguarded_queries']) or 'none'))
    if stats['sensitive_unguarded']:
        print('\n  sensitive fields still unguarded:')
        for item in stats['sensitive_unguarded']:
            print('    ' + item)


def main() -> int:
    stats = collect()
    print_report(stats)
    return 1 if stats['sensitive_unguarded'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
