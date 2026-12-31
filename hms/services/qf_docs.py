"""Generated Qrokflow DSL reference and drift checks.

This module is the single source of truth for the checked-in QF reference docs.
It extracts runtime vocabulary deterministically from source files (AST/string
parsing) so generation does not depend on Flask being importable, then can be
cross-checked against live runtime objects in tests.

It intentionally fails on drift: a new runtime primitive without curated docs,
an unknown curated doc key, or stale generated output is an error.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / 'docs'
REFERENCE_JSON = DOCS_DIR / 'qf-reference.json'
REFERENCE_MD = DOCS_DIR / 'qf-reference.md'
REFERENCE_HTML = DOCS_DIR / 'qf-reference' / 'index.html'


# ---------------------------------------------------------------------------
# Source extraction (deterministic, no Flask import)
# ---------------------------------------------------------------------------

def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def _ast_assign_dict_keys(source: str, name: str) -> list[str]:
    """Return string keys from `NAME = {...}` and `NAME.update({...})`."""
    tree = ast.parse(source)
    keys: list[str] = []
    seen: set[str] = set()

    def add(key: str) -> None:
        if key not in seen:
            seen.add(key)
            keys.append(key)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name and isinstance(node.value, ast.Dict):
                    for k in node.value.keys:
                        if isinstance(k, ast.Constant) and isinstance(k.value, str):
                            add(k.value)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            func = call.func
            if (isinstance(func, ast.Attribute) and func.attr == 'update'
                    and isinstance(func.value, ast.Name) and func.value.id == name
                    and call.args and isinstance(call.args[0], ast.Dict)):
                for k in call.args[0].keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        add(k.value)
    return keys


def _ast_tuple_strings(source: str, name: str) -> list[str]:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    try:
                        value = ast.literal_eval(node.value)
                    except Exception:
                        return []
                    if isinstance(value, (tuple, list)):
                        return [str(v) for v in value]
    return []


def _ast_dict_keys(source: str, name: str) -> list[str]:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    value = node.value
                    if isinstance(value, ast.Dict):
                        return [k.value for k in value.keys
                                if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    return []


def _ast_dict_of_lists(source: str, name: str) -> dict[str, list[str]]:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    try:
                        value = ast.literal_eval(node.value)
                    except Exception:
                        return {}
                    if isinstance(value, dict):
                        return {str(k): [str(v) for v in vals] for k, vals in value.items()}
    return {}


def _formatters_from_source(source: str) -> list[str]:
    # Extract fmt == 'name' comparisons from _format_value.
    tree = ast.parse(source)
    names: list[str] = []
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == '_format_value':
            for child in ast.walk(node):
                if isinstance(child, ast.Compare):
                    # fmt == 'x'
                    if (isinstance(child.left, ast.Name) and child.left.id == 'fmt'
                            and len(child.ops) == 1 and isinstance(child.ops[0], ast.Eq)
                            and len(child.comparators) == 1
                            and isinstance(child.comparators[0], ast.Constant)
                            and isinstance(child.comparators[0].value, str)):
                        name = child.comparators[0].value
                        if name not in seen:
                            seen.add(name)
                            names.append(name)
    return names


def _source_vocab() -> dict[str, Any]:
    lang = _read('hms/services/qf_language.py')
    builder = _read('hms/services/qf_builder.py')
    schema = _read('hms/services/qf_schema.py')
    pages = _read('hms/services/pages.py')

    widget_types = _ast_tuple_strings(lang, 'WIDGET_TYPES')
    if not widget_types:
        # fallback: try builder local/runtime constant
        widget_types = _ast_tuple_strings(builder, '_LOCAL_WIDGET_TYPES')

    expression_functions = _ast_assign_dict_keys(lang, 'EXPRESSION_FUNCTIONS')
    formatters = _formatters_from_source(lang)

    # Builder vocabularies
    view_types = _ast_tuple_strings(pages, 'VIEW_TYPES') or _ast_tuple_strings(builder, 'VIEW_TYPES')
    field_types = _ast_tuple_strings(builder, 'FIELD_TYPES')
    query_modes = _ast_tuple_strings(builder, 'QUERY_MODES')
    filter_ops = _ast_tuple_strings(builder, 'FILTER_OPS')
    command_operations = _ast_tuple_strings(builder, 'COMMAND_OPERATIONS')
    page_statuses = _ast_tuple_strings(builder, 'PAGE_STATUSES')
    action_types = _ast_tuple_strings(builder, 'ACTION_TYPES')
    widget_common_keys = _ast_tuple_strings(builder, 'WIDGET_COMMON_KEYS')
    widget_type_keys = _ast_dict_of_lists(builder, 'WIDGET_TYPE_KEYS')
    widget_keys = _ast_tuple_strings(builder, 'WIDGET_KEYS')
    if not widget_keys and widget_common_keys and widget_type_keys:
        seen = []
        for name in list(widget_common_keys) + [n for names in widget_type_keys.values() for n in names]:
            if name not in seen:
                seen.append(name)
        widget_keys = seen
    tab_keys = _ast_tuple_strings(builder, 'TAB_KEYS')
    view_keys = _ast_tuple_strings(builder, 'VIEW_KEYS')
    query_keys = _ast_tuple_strings(builder, 'QUERY_KEYS')
    command_keys = _ast_tuple_strings(builder, 'COMMAND_KEYS')
    action_keys = _ast_tuple_strings(builder, 'ACTION_KEYS')
    export_keys = _ast_tuple_strings(builder, 'EXPORT_KEYS')
    field_keys = _ast_tuple_strings(builder, 'FIELD_KEYS')

    # Schema vocab
    type_names = sorted(set(_ast_dict_keys(schema, 'TYPE_NAMES') or _ast_tuple_strings(schema, 'TYPE_NAMES') or []))
    # TYPE_NAMES is a set literal in source; handle that.
    if not type_names:
        m = re.search(r"TYPE_NAMES\s*=\s*\{([^}]+)\}", schema, re.DOTALL)
        if m:
            type_names = sorted(set(re.findall(r"'([^']+)'", m.group(1))))
    column_keys = _parse_set_literal(schema, 'COLUMN_KEYS')
    table_keys = _parse_set_literal(schema, 'TABLE_KEYS')
    index_keys = _parse_set_literal(schema, 'INDEX_KEYS')
    unique_keys = _parse_set_literal(schema, 'UNIQUE_KEYS')
    foreign_key_keys = _parse_set_literal(schema, 'FOREIGN_KEY_KEYS')

    # Runtime filter ops/modes actually handled (from qf_language source) for docs.
    runtime_filter_ops = _runtime_filter_ops(lang)
    runtime_filter_modes = _runtime_filter_modes(lang)

    return {
        'widget_types': widget_types,
        'expression_functions': expression_functions,
        'formatters': formatters,
        'view_types': view_types,
        'field_types': field_types,
        'query_modes': query_modes,
        'filter_ops': filter_ops,
        'runtime_filter_ops': runtime_filter_ops,
        'runtime_filter_modes': runtime_filter_modes,
        'command_operations': command_operations,
        'page_statuses': page_statuses,
        'action_types': action_types,
        'widget_keys': widget_keys,
        'widget_common_keys': widget_common_keys,
        'widget_type_keys': widget_type_keys,
        'tab_keys': tab_keys,
        'view_keys': view_keys,
        'query_keys': query_keys,
        'command_keys': command_keys,
        'action_keys': action_keys,
        'export_keys': export_keys,
        'field_keys': field_keys,
        'schema_type_names': type_names,
        'schema_column_keys': column_keys,
        'schema_table_keys': table_keys,
        'schema_index_keys': index_keys,
        'schema_unique_keys': unique_keys,
        'schema_foreign_key_keys': foreign_key_keys,
    }


def _parse_set_literal(source: str, name: str) -> list[str]:
    m = re.search(rf"{re.escape(name)}\s*=\s*\{{([^}}]+)\}}", source, re.DOTALL)
    if not m:
        return []
    return sorted(set(re.findall(r"'([^']+)'", m.group(1))))


def _runtime_filter_ops(lang_source: str) -> list[str]:
    # Collect op string literals compared in filter handling.
    ops: set[str] = set()
    patterns = [
        r"op\s*==\s*'([^']+)'",
        r"op\s+in\s+\(([^)]+)\)",
        r"item\.get\('op'\)\s*==\s*'([^']+)'",
        r"item\.get\('op'\)\s+in\s+\(([^)]+)\)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, lang_source):
            chunk = m.group(1)
            names = re.findall(r"'([^']+)'", chunk)
            if names:
                for name in names:
                    ops.add(name)
            else:
                ops.add(chunk)
    allowed = {'eq', 'ne', 'like', 'in', 'gte', 'lte', 'gt', 'lt', 'period',
              'within', 'column_lte', 'column_gte', 'date', 'date_eq', 'in_query'}
    return sorted(ops & allowed)


def _runtime_filter_modes(lang_source: str) -> list[str]:
    modes = set()
    for m in re.finditer(r"mode'\)\s*==\s*'([^']+)'", lang_source):
        modes.add(m.group(1))
    for m in re.finditer(r"mode'\)\s+in\s+\(([^)]+)\)", lang_source):
        for name in re.findall(r"'([^']+)'", m.group(1)):
            modes.add(name)
    return sorted(modes)


# ---------------------------------------------------------------------------
# Curated documentation (must cover every runtime item)
# ---------------------------------------------------------------------------

WIDGET_TYPE_DOCS = {
    'metric': {'description': 'Single KPI/value card backed by a query or expression.', 'example': {'type': 'metric', 'query': 'app.summary', 'value': 'count'}},
    'list': {'description': 'Compact table/list of rows from a query.', 'example': {'type': 'list', 'query': 'items.recent', 'columns': [{'key': 'name', 'label': 'Name'}]}},
    'chart': {'description': 'Chart visualization bound to query series data.', 'example': {'type': 'chart', 'query': 'sales.series', 'x': 'label', 'y': 'total'}},
    'detail': {'description': 'Read-only key/value detail block from a single-record query.', 'example': {'type': 'detail', 'query': 'item.one', 'fields': [{'key': 'name', 'label': 'Name'}]}},
    'quick_actions': {'description': 'Action button group for common navigation or commands.', 'example': {'type': 'quick_actions', 'actions': [{'label': 'New', 'page': 'items', 'tab': 'new'}]}},
    'custom': {'description': 'Extension point for a registered custom widget key.', 'example': {'type': 'custom', 'key': 'my_widget'}},
    'search': {'description': 'Global/local search widget that routes to a search query/page.', 'example': {'type': 'search', 'query': 'global.search', 'title': 'Search'}},
}

# Expression function docs. Every runtime function must have an entry.
EXPRESSION_FUNCTION_DOCS = {
    'abs': 'Absolute numeric value.',
    'action_url': 'Build an action URL for a page/action target.',
    'age': 'Compute age in years from a date/datetime value.',
    'all': 'True when all items in an iterable are truthy.',
    'any': 'True when any item in an iterable is truthy.',
    'audit_detail': 'Render an audit/details mapping as readable text.',
    'bool': 'Convert a value to boolean.',
    'chips': 'Build chip objects from rows with label/variant mapping.',
    'coalesce': 'Return the first non-empty value.',
    'collect': 'Collect prefixed keys from a mapping into a nested dict/list structure.',
    'date': 'Parse/coerce a value to a date.',
    'datetime': 'Combine/parse a date and time into a datetime.',
    'days': 'Expand schedule/day expressions (alias of parse_days).',
    'days_ago': 'Number of days since a date/datetime.',
    'days_between': 'Number of days between two dates.',
    'decimal': 'Parse a decimal number; raises WorkflowError on invalid input.',
    'deposit_balance': 'Compute deposit/balance value for billing context.',
    'elapsed': 'Human-readable elapsed time since a datetime.',
    'enabled_keys': 'Return enabled keys from a settings/feature mapping.',
    'first_where': 'Return first row matching a field/value condition.',
    'flatten_dict': 'Flatten nested dict keys with a prefix.',
    'float': 'Convert a value to float.',
    'format_date': 'Format a date for a locale.',
    'format_money': 'Format a money value for a locale/currency.',
    'format_number': 'Format a number for a locale.',
    'int': 'Convert a value to integer.',
    'is_rtl': 'Return True when locale direction is RTL.',
    'isinstance': 'Type check (restricted to safe runtime use).',
    'join': 'Join iterable values with a separator.',
    'join_parts': 'Join non-empty parts with a separator.',
    'join_with': 'Join values with separator, skipping empty values.',
    'len': 'Length of a string/list/dict.',
    'list': 'Convert value to a list.',
    'lower': 'Lowercase a string value.',
    'max': 'Maximum value.',
    'max_priority': 'Return highest priority from rows/values.',
    'medication_summary': 'Summarize medication rows for display.',
    'metric_rows': 'Build metric rows for dashboard/report rendering.',
    'min': 'Minimum value.',
    'minutes_since': 'Minutes elapsed since a datetime.',
    'money': 'Format a numeric value as money text.',
    'now': 'Current datetime.',
    'number_series': 'Generate the next dated/numbered series value.',
    'page_url': 'Build a QF page URL with params/tab.',
    'parse_days': 'Expand schedule/day expressions (D/W ranges) into day numbers.',
    'period_range': 'Resolve a named period into start/end range.',
    'pluck': 'Extract a field from each row/item.',
    'round': 'Round a numeric value.',
    'setting': 'Read a system setting value.',
    'sorted': 'Return sorted values.',
    'split_list': 'Split text into a cleaned list.',
    'str': 'Convert value to string.',
    'sum': 'Sum numeric values.',
    'summary': 'Build a compact text summary from a row/value.',
    't': 'Translate an i18n key (alias of translate).',
    'timedelta': 'Construct a timedelta for date arithmetic.',
    'title': 'Title-case a string value.',
    'to_datetime': 'Coerce value to datetime.',
    'to_json': 'Serialize a value to JSON text.',
    'today': 'Current date.',
    'translate': 'Translate an i18n key.',
    'upper': 'Uppercase a string value.',
    'user_name': 'Resolve a user id/object to display name.',
}

FORMATTER_DOCS = {
    'money': 'Format numeric values as fixed money text.',
    'number': 'Format numeric values with grouping/trimmed decimals.',
    'date': 'Format date/datetime values as YYYY-MM-DD.',
    'datetime': 'Format datetime values for display.',
    'title': 'Title-case string values.',
    'bool': 'Render boolean values as Yes/No.',
    'patient': 'Render a patient record/id as patient display name.',
    'choices': 'Map a raw value through a choices mapping.',
    'catalog': 'Resolve a code/value through a named catalog.',
}

FILTER_OP_DOCS = {
    'eq': 'Equals comparison.',
    'ne': 'Not-equals comparison.',
    'like': 'Case-insensitive contains/LIKE match.',
    'in': 'Membership in a list of values.',
    'gte': 'Greater than or equal.',
    'lte': 'Less than or equal.',
    'gt': 'Greater than.',
    'lt': 'Less than.',
    'period': 'Named period window (today/week/upcoming).',
    'in_query': 'Membership via a subquery spec.',
    'exists': 'Relation existence filter (mode exists).',
    'empty': 'Relation emptiness filter (mode empty).',
    'within': 'Relative datetime window (e.g. 24h/7d/30d).',
    'column_lte': 'Compare a column to another column (<=).',
    'column_gte': 'Compare a column to another column (>=).',
    'date': 'Compare date part of a datetime column to a date/today.',
    'date_eq': 'Compare date part of a datetime column to a date/today (alias).',
}

FILTER_MODE_DOCS = {
    'exists': 'Match rows where a relation has at least one matching related row.',
    'empty': 'Match rows where a relation has no matching related rows.',
}

COMMAND_OPERATION_DOCS = {
    'create': 'Insert a new record.',
    'update': 'Update an existing record.',
    'upsert': 'Create or update based on lookup/upsert key.',
    'delete': 'Delete a record.',
    'soft_delete': 'Mark a record inactive/deleted without hard delete.',
    'settings': 'Upsert system settings values.',
    'service': 'Dispatch command to a registered service/connector.',
    'session': 'Read/write session context values.',
}

QUERY_MODE_DOCS = {
    'rows': 'List/query rows from a model with filters/search/order/pagination.',
    'single': 'Load one record by id/lookup/resolve.',
    'summary': 'Aggregate summary/count metrics.',
    'compose': 'Compose named sub-query sections into one payload.',
    'switch': 'Select a query spec by parameter value.',
    'series': 'Build chart series points from rows.',
    'union': 'Merge rows from multiple source specs.',
    'board': 'Group rows into board lanes with stats.',
    'expand': 'Expand model rows into generated option/value rows.',
    'aggregate': 'Group and aggregate rows (count/sum/avg).',
    'context': 'Resolve page/context label/value metadata.',
    'constant': 'Return a constant payload.',
    'service': 'Dispatch query to a registered service/connector.',
    'dynamic_fields': 'Generate form fields/options dynamically from data.',
}

VIEW_TYPE_DOCS = {
    'dashboard': 'Dashboard container that renders widgets/metrics.',
    'list': 'Tabular list view backed by a query.',
    'detail': 'Read-only detail view for one record.',
    'timeline': 'Chronological/timeline rendering of rows.',
    'board': 'Lane/column board view.',
    'report': 'Report view with summary/chart/table sections.',
    'custom': 'Custom registered view renderer.',
    'workflow': 'Stateful workflow view.',
    'form': 'Form view that submits to an action/command.',
    'related': 'Related-record list/detail composition.',
    'print': 'Print-friendly record/report rendering.',
    'widget': 'Single widget view.',
    'chart': 'Chart-focused view.',
    'thread': 'Conversation/thread view.',
    'patient_chart': 'Patient chart composite view.',
    'grouped': 'Rows grouped by a field/value.',
    'page_index': 'Index/navigation view for child pages.',
}


def _doc_map(names: list[str], docs: dict[str, str] | dict[str, dict], kind: str) -> list[dict[str, Any]]:
    items = []
    for name in names:
        if name not in docs:
            # Do not silently fallback; include explicit marker so drift fails.
            items.append({'name': name, 'description': f'MISSING CURATED DOC FOR {kind}: {name}', 'missing_doc': True})
            continue
        entry = docs[name]
        if isinstance(entry, str):
            items.append({'name': name, 'description': entry})
        else:
            row = {'name': name, **entry}
            row.setdefault('description', f'MISSING CURATED DOC FOR {kind}: {name}')
            if 'description' not in entry:
                row['missing_doc'] = True
            items.append(row)
    return items


def _simple_doc_map(names: list[str], docs: dict[str, str], kind: str) -> list[dict[str, Any]]:
    rows = []
    for name in names:
        desc = docs.get(name)
        row = {'name': name, 'description': desc or f'MISSING CURATED DOC FOR {kind}: {name}'}
        if desc is None:
            row['missing_doc'] = True
        rows.append(row)
    return rows


def collect_schema_catalog() -> dict[str, Any]:
    # Load through qf_db/qf_schema metadata model when available; fall back to YAML.
    tables = {}
    errors = []
    try:
        from hms.services import qf_db
        manifest = qf_db.load_manifest()
        raw_tables = qf_db.load_tables(manifest)
        for name, spec in sorted(raw_tables.items()):
            if not isinstance(spec, dict):
                continue
            cols = []
            for col_name, col_spec in (spec.get('columns') or {}).items():
                if isinstance(col_spec, str):
                    col_spec = {'type': col_spec}
                cols.append({'name': col_name, **{k: v for k, v in (col_spec or {}).items()}})
            indexes = []
            for idx in (spec.get('indexes') or []):
                if isinstance(idx, dict):
                    indexes.append(idx)
            uniques = []
            for uq in (spec.get('unique_constraints') or []):
                if isinstance(uq, dict):
                    uniques.append(uq)
            fks = []
            for fk in (spec.get('foreign_keys') or []):
                if isinstance(fk, dict):
                    fks.append(fk)
            tables[name] = {
                'description': spec.get('description', ''),
                'columns': cols,
                'indexes': indexes,
                'unique_constraints': uniques,
                'foreign_keys': fks,
            }
    except Exception as exc:
        errors.append(f'schema load fallback: {exc}')
        # Minimal fallback: parse YAML files directly.
        try:
            import yaml
            manifest = yaml.safe_load((ROOT / 'qf/db/manifest.yaml').read_text(encoding='utf-8')) or {}
            for _pack, cfg in (manifest.get('packs') or {}).items():
                for rel in (cfg.get('tables') or []):
                    path = ROOT / 'qf/db/tables' / rel
                    if not path.exists():
                        continue
                    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
                    for name, spec in (data.get('tables') or {}).items():
                        tables[name] = spec
        except Exception as exc2:
            errors.append(str(exc2))
    return {
        'table_count': len(tables),
        'tables': dict(sorted(tables.items())),
        'errors': errors,
    }


def collect_pages() -> list[dict[str, Any]]:
    pages_dir = ROOT / 'hms/pages/definitions'
    rows = []
    if not pages_dir.is_dir():
        return rows
    import yaml
    for path in sorted(pages_dir.glob('*.yaml')):
        name = path.name
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        if name.startswith('_'):
            rows.append({
                'file': name,
                'kind': 'fragment',
                'definitions': sorted((data.get('definitions') or {}).keys()) if isinstance(data, dict) else [],
                'widgets': sorted((data.get('widgets') or {}).keys()) if isinstance(data, dict) else [],
                'queries': sorted((data.get('queries') or {}).keys()) if isinstance(data, dict) else [],
                'commands': sorted((data.get('commands') or {}).keys()) if isinstance(data, dict) else [],
            })
            continue
        page = (data.get('page') or {}) if isinstance(data, dict) else {}
        rows.append({
            'file': name,
            'kind': 'page',
            'key': data.get('key'),
            'name': data.get('name') or page.get('title'),
            'status': data.get('status'),
            'tabs': [t.get('key') for t in (page.get('tabs') or []) if isinstance(t, dict)],
            'views': sorted((data.get('views') or {}).keys()) if isinstance(data, dict) else [],
            'queries': sorted((data.get('queries') or {}).keys()) if isinstance(data, dict) else [],
            'commands': sorted((data.get('commands') or {}).keys()) if isinstance(data, dict) else [],
            'actions': sorted((data.get('actions') or {}).keys()) if isinstance(data, dict) else [],
            'widgets': sorted((data.get('widgets') or {}).keys()) if isinstance(data, dict) else [],
        })
    return rows


def collect_examples() -> list[dict[str, Any]]:
    examples_dir = ROOT / 'examples'
    rows = []
    if not examples_dir.is_dir():
        return rows
    import yaml
    for child in sorted(examples_dir.iterdir()):
        if not child.is_dir():
            continue
        app = {}
        nav = {}
        app_file = child / 'qf' / 'app.yaml'
        nav_file = child / 'qf' / 'navigation.yaml'
        if app_file.exists():
            loaded = yaml.safe_load(app_file.read_text(encoding='utf-8')) or {}
            app = (loaded.get('app') or loaded) if isinstance(loaded, dict) else {}
        if nav_file.exists():
            loaded = yaml.safe_load(nav_file.read_text(encoding='utf-8')) or {}
            nav = loaded if isinstance(loaded, dict) else {}
        pages = []
        pages_dir = child / 'pages'
        if pages_dir.is_dir():
            for p in sorted(pages_dir.glob('*.yaml')):
                data = yaml.safe_load(p.read_text(encoding='utf-8')) or {}
                pages.append({
                    'file': p.name,
                    'key': (data or {}).get('key'),
                    'name': (data or {}).get('name'),
                })
        tables = []
        manifest_path = child / 'qf' / 'db' / 'manifest.yaml'
        if manifest_path.exists():
            manifest = yaml.safe_load(manifest_path.read_text(encoding='utf-8')) or {}
            for _pack, cfg in (manifest.get('packs') or {}).items():
                for rel in (cfg.get('tables') or []):
                    tpath = child / 'qf' / 'db' / 'tables' / rel
                    if tpath.exists():
                        tdata = yaml.safe_load(tpath.read_text(encoding='utf-8')) or {}
                        tables.extend(sorted((tdata.get('tables') or {}).keys()))
        rows.append({
            'name': child.name,
            'app_name': app.get('name') or child.name,
            'tagline': app.get('tagline', ''),
            'navigation_groups': [g.get('label') for g in ((nav.get('navigation') or {}).get('groups') or []) if isinstance(g, dict)],
            'pages': pages,
            'tables': sorted(set(tables)),
        })
    return rows


def collect_spec() -> dict[str, Any]:
    vocab = _source_vocab()
    schema = collect_schema_catalog()
    pages = collect_pages()
    examples = collect_examples()
    spec = {
        'format': 'qf-dsl-reference-v1',
        'source': {
            'language': 'hms/services/qf_language.py',
            'builder': 'hms/services/qf_builder.py',
            'schema': 'hms/services/qf_schema.py',
            'manifest': 'qf/db/manifest.yaml',
        },
        'vocabulary': {
            'widget_types': _doc_map(vocab['widget_types'], WIDGET_TYPE_DOCS, 'widget_type'),
            'widget_common_keys': vocab['widget_common_keys'],
            'widget_keys': vocab['widget_keys'],
            'widget_type_keys': vocab['widget_type_keys'],
            'view_types': _simple_doc_map(vocab['view_types'], VIEW_TYPE_DOCS, 'view_type'),
            'field_types': vocab['field_types'],
            'query_modes': _simple_doc_map(vocab['query_modes'], QUERY_MODE_DOCS, 'query_mode'),
            'filter_ops': _simple_doc_map(vocab['filter_ops'], FILTER_OP_DOCS, 'filter_op'),
            'runtime_filter_ops': _simple_doc_map(vocab['runtime_filter_ops'], FILTER_OP_DOCS, 'runtime_filter_op'),
            'runtime_filter_modes': _simple_doc_map(vocab['runtime_filter_modes'], FILTER_MODE_DOCS, 'filter_mode'),
            'command_operations': _simple_doc_map(vocab['command_operations'], COMMAND_OPERATION_DOCS, 'command_operation'),
            'page_statuses': vocab['page_statuses'],
            'action_types': vocab['action_types'],
            'tab_keys': vocab['tab_keys'],
            'view_keys': vocab['view_keys'],
            'query_keys': vocab['query_keys'],
            'command_keys': vocab['command_keys'],
            'action_keys': vocab['action_keys'],
            'export_keys': vocab['export_keys'],
            'field_keys': vocab['field_keys'],
            'expression_functions': _simple_doc_map(vocab['expression_functions'], EXPRESSION_FUNCTION_DOCS, 'expression_function'),
            'formatters': _simple_doc_map(vocab['formatters'], FORMATTER_DOCS, 'formatter'),
            'schema': {
                'type_names': vocab['schema_type_names'],
                'column_keys': vocab['schema_column_keys'],
                'table_keys': vocab['schema_table_keys'],
                'index_keys': vocab['schema_index_keys'],
                'unique_keys': vocab['schema_unique_keys'],
                'foreign_key_keys': vocab['schema_foreign_key_keys'],
            },
        },
        'schema_catalog': schema,
        'page_catalog': pages,
        'examples_catalog': examples,
    }
    return spec


def _collect_missing_docs(spec: dict[str, Any]) -> list[str]:
    errors = []
    vocab = spec['vocabulary']
    for section in ('widget_types', 'view_types', 'query_modes', 'filter_ops',
                    'runtime_filter_ops', 'runtime_filter_modes',
                    'command_operations', 'expression_functions', 'formatters'):
        for item in vocab.get(section) or []:
            if item.get('missing_doc'):
                errors.append(f'{section} missing curated doc for {item.get("name")!r}')
    return errors


def _collect_extra_docs(vocab: dict[str, Any]) -> list[str]:
    errors = []
    checks = [
        ('widget_types', vocab['widget_types'], WIDGET_TYPE_DOCS),
        ('view_types', vocab['view_types'], VIEW_TYPE_DOCS),
        ('query_modes', vocab['query_modes'], QUERY_MODE_DOCS),
        ('command_operations', vocab['command_operations'], COMMAND_OPERATION_DOCS),
        ('expression_functions', vocab['expression_functions'], EXPRESSION_FUNCTION_DOCS),
        ('formatters', vocab['formatters'], FORMATTER_DOCS),
    ]
    for section, runtime_items, docs in checks:
        runtime_names = {item['name'] for item in runtime_items}
        for name in sorted(docs.keys()):
            if name not in runtime_names:
                errors.append(f'{section} has curated doc for unknown runtime item {name!r}')
    # Filter ops/modes share some naming across builder/runtime/mode concepts.
    builder_ops = {item['name'] for item in vocab['filter_ops']}
    runtime_ops = {item['name'] for item in vocab['runtime_filter_ops']}
    mode_names = {item['name'] for item in vocab['runtime_filter_modes']}
    for name in sorted(FILTER_OP_DOCS.keys()):
        if name not in builder_ops and name not in runtime_ops and name not in mode_names:
            errors.append(f'filter_ops has curated doc for unknown runtime item {name!r}')
    for name in sorted(FILTER_MODE_DOCS.keys()):
        if name not in mode_names:
            errors.append(f'runtime_filter_modes has curated doc for unknown runtime item {name!r}')
    # Ensure runtime filter ops are covered by builder filter_ops/docs surface.
    for item in vocab['runtime_filter_ops']:
        if item['name'] not in builder_ops:
            errors.append(f"builder filter_ops missing runtime filter op {item['name']!r}")
    # Ensure runtime modes are represented in builder filter ops surface too (exists/empty).
    for item in vocab['runtime_filter_modes']:
        if item['name'] not in builder_ops:
            errors.append(f"builder filter_ops missing runtime filter mode {item['name']!r}")
    return errors


def _schema_key_drift(vocab: dict[str, Any]) -> list[str]:
    errors = []
    actual = vocab['schema']
    expected = {
        'type_names': _parse_set_literal(_read('hms/services/qf_schema.py'), 'TYPE_NAMES') or actual['type_names'],
        'column_keys': _parse_set_literal(_read('hms/services/qf_schema.py'), 'COLUMN_KEYS'),
        'table_keys': _parse_set_literal(_read('hms/services/qf_schema.py'), 'TABLE_KEYS'),
        'index_keys': _parse_set_literal(_read('hms/services/qf_schema.py'), 'INDEX_KEYS'),
        'unique_keys': _parse_set_literal(_read('hms/services/qf_schema.py'), 'UNIQUE_KEYS'),
        'foreign_key_keys': _parse_set_literal(_read('hms/services/qf_schema.py'), 'FOREIGN_KEY_KEYS'),
    }
    # type_names may be stored as set literal; normalize.
    if not expected['type_names']:
        m = re.search(r"TYPE_NAMES\s*=\s*\{([^}]+)\}", _read('hms/services/qf_schema.py'), re.DOTALL)
        if m:
            expected['type_names'] = sorted(set(re.findall(r"'([^']+)'", m.group(1))))
    for key, want in expected.items():
        got = actual.get(key) or []
        if sorted(got) != sorted(want):
            errors.append(f'schema.{key} drift: runtime={sorted(want)} spec={sorted(got)}')
    return errors


def check_drift(spec: dict[str, Any] | None = None) -> list[str]:
    spec = spec or collect_spec()
    errors = []
    errors.extend(_collect_missing_docs(spec))
    errors.extend(_collect_extra_docs(spec['vocabulary']))
    errors.extend(_schema_key_drift(spec['vocabulary']))

    # Checked-in generated docs must match current generator output.
    expected_json = render_json(spec)
    expected_md = render_markdown(spec)
    expected_html = render_html(spec)
    for path, expected in ((REFERENCE_JSON, expected_json), (REFERENCE_MD, expected_md), (REFERENCE_HTML, expected_html)):
        if not path.exists():
            errors.append(f'missing generated file: {path.relative_to(ROOT)}')
            continue
        actual = path.read_text(encoding='utf-8')
        if actual != expected:
            errors.append(f'stale generated file: {path.relative_to(ROOT)} (run manage.py docs-build)')
    return errors


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def render_json(spec: dict[str, Any]) -> str:
    return json.dumps(spec, indent=2, ensure_ascii=False, sort_keys=False) + '\n'


def _md_table(rows: list[dict[str, Any]], cols: list[str]) -> str:
    if not rows:
        return '_None._\n'
    out = ['| ' + ' | '.join(cols) + ' |', '| ' + ' | '.join(['---'] * len(cols)) + ' |']
    for row in rows:
        vals = []
        for col in cols:
            val = row.get(col, '')
            if isinstance(val, (list, dict)):
                val = '`' + json.dumps(val, ensure_ascii=False) + '`'
            val = str(val).replace('\n', '<br>').replace('|', '\\|')
            vals.append(val)
        out.append('| ' + ' | '.join(vals) + ' |')
    return '\n'.join(out) + '\n'


def render_markdown(spec: dict[str, Any]) -> str:
    v = spec['vocabulary']
    lines = []
    lines.append('# Qrokflow DSL Reference')
    lines.append('')
    lines.append('Generated from runtime/source-of-truth registries. Do not hand-edit this file.')
    lines.append('Regenerate with `python manage.py docs-build` and verify with `python manage.py docs-check`.')
    lines.append('')
    lines.append('## Contents')
    lines.append('')
    for section in ['Widget types', 'View types', 'Query modes', 'Filter operators', 'Runtime filter modes',
                    'Command operations', 'Expression functions', 'Formatters', 'Field types',
                    'Page/action keys', 'Schema vocabulary', 'Schema catalog', 'Page catalog', 'Examples catalog']:
        anchor = section.lower().replace(' ', '-').replace('/', '')
        lines.append(f'- [{section}](#{anchor})')
    lines.append('')

    lines.append('## Widget types')
    lines.append('')
    lines.append(_md_table(v['widget_types'], ['name', 'description']))
    lines.append('### Widget keys')
    lines.append('')
    lines.append('- Common keys: ' + ', '.join(f'`{k}`' for k in v['widget_common_keys']))
    lines.append('- All widget keys: ' + ', '.join(f'`{k}`' for k in v['widget_keys']))
    lines.append('')
    for name, keys in (v.get('widget_type_keys') or {}).items():
        lines.append(f'- `{name}` keys: ' + ', '.join(f'`{k}`' for k in keys))
    lines.append('')

    lines.append('## View types')
    lines.append('')
    lines.append(_md_table(v['view_types'], ['name', 'description']))
    lines.append('## Query modes')
    lines.append('')
    lines.append(_md_table(v['query_modes'], ['name', 'description']))
    lines.append('## Filter operators')
    lines.append('')
    lines.append('Builder-declared filter operators:')
    lines.append('')
    lines.append(_md_table(v['filter_ops'], ['name', 'description']))
    lines.append('Runtime-handled filter operators (from `qf_language`):')
    lines.append('')
    lines.append(_md_table(v['runtime_filter_ops'], ['name', 'description']))
    lines.append('## Runtime filter modes')
    lines.append('')
    lines.append('`exists`/`empty` are relation filter modes (`mode:`), not comparison `op` values.')
    lines.append('')
    lines.append(_md_table(v['runtime_filter_modes'], ['name', 'description']))

    lines.append('## Command operations')
    lines.append('')
    lines.append(_md_table(v['command_operations'], ['name', 'description']))
    lines.append('## Expression functions')
    lines.append('')
    lines.append(_md_table(v['expression_functions'], ['name', 'description']))
    lines.append('## Formatters')
    lines.append('')
    lines.append(_md_table(v['formatters'], ['name', 'description']))

    lines.append('## Field types')
    lines.append('')
    lines.append(', '.join(f'`{x}`' for x in v['field_types']))
    lines.append('')
    lines.append('## Page/action keys')
    lines.append('')
    lines.append('### Page statuses')
    lines.append('')
    lines.append(', '.join(f'`{x}`' for x in v['page_statuses']))
    lines.append('')
    lines.append('### Action types')
    lines.append('')
    lines.append(', '.join(f'`{x}`' for x in v['action_types']))
    lines.append('')
    for label, key in [('Tab keys', 'tab_keys'), ('View keys', 'view_keys'), ('Query keys', 'query_keys'),
                       ('Command keys', 'command_keys'), ('Action keys', 'action_keys'),
                       ('Export keys', 'export_keys'), ('Field keys', 'field_keys')]:
        lines.append(f'### {label}')
        lines.append('')
        lines.append(', '.join(f'`{x}`' for x in v[key]))
        lines.append('')

    lines.append('## Schema vocabulary')
    lines.append('')
    sv = v['schema']
    for label, key in [('Type names', 'type_names'), ('Column keys', 'column_keys'), ('Table keys', 'table_keys'),
                       ('Index keys', 'index_keys'), ('Unique constraint keys', 'unique_keys'),
                       ('Foreign key keys', 'foreign_key_keys')]:
        lines.append(f'### {label}')
        lines.append('')
        lines.append(', '.join(f'`{x}`' for x in sv[key]))
        lines.append('')

    lines.append('## Schema catalog')
    lines.append('')
    schema = spec['schema_catalog']
    lines.append(f'Tables: **{schema["table_count"]}**')
    lines.append('')
    for name, table in (schema.get('tables') or {}).items():
        lines.append(f'### `{name}`')
        lines.append('')
        if table.get('description'):
            lines.append(str(table['description']))
            lines.append('')
        cols = table.get('columns') or []
        col_rows = []
        for col in cols:
            if isinstance(col, dict):
                col_rows.append({
                    'name': col.get('name', ''),
                    'type': col.get('type', ''),
                    'nullable': col.get('nullable', True),
                    'primary_key': col.get('primary_key', False),
                    'default': col.get('default', col.get('server_default', '')),
                })
        lines.append(_md_table(col_rows, ['name', 'type', 'nullable', 'primary_key', 'default']))
        if table.get('foreign_keys'):
            lines.append('Foreign keys: ' + ', '.join(f"`{fk.get('columns')}` -> `{fk.get('target')}`" for fk in table['foreign_keys']))
            lines.append('')
        if table.get('indexes'):
            lines.append('Indexes: ' + ', '.join(f"`{idx.get('name') or idx.get('columns')}`" for idx in table['indexes']))
            lines.append('')
        if table.get('unique_constraints'):
            lines.append('Unique constraints: ' + ', '.join(f"`{uq.get('name') or uq.get('columns')}`" for uq in table['unique_constraints']))
            lines.append('')

    lines.append('## Page catalog')
    lines.append('')
    page_rows = []
    for p in spec['page_catalog']:
        if p.get('kind') == 'fragment':
            page_rows.append({'file': p['file'], 'kind': 'fragment', 'key': '', 'name': '', 'tabs': '', 'views': len(p.get('widgets', []))})
        else:
            page_rows.append({'file': p['file'], 'kind': 'page', 'key': p.get('key', ''), 'name': p.get('name', ''), 'tabs': ','.join(p.get('tabs') or []), 'views': len(p.get('views') or [])})
    lines.append(_md_table(page_rows, ['file', 'kind', 'key', 'name', 'tabs', 'views']))
    lines.append('### HMS page details')
    lines.append('')
    for p in spec['page_catalog']:
        if p.get('kind') != 'page':
            continue
        lines.append(f'- `{p.get("file")}` ({p.get("key")}): views={len(p.get("views") or [])}, queries={len(p.get("queries") or [])}, commands={len(p.get("commands") or [])}, actions={len(p.get("actions") or [])}')
    lines.append('')

    lines.append('## Examples catalog')
    lines.append('')
    for ex in spec['examples_catalog']:
        lines.append(f'### `{ex["name"]}`')
        lines.append('')
        lines.append(f'- App: {ex.get("app_name")}')
        if ex.get('tagline'):
            lines.append(f'- Tagline: {ex.get("tagline")}')
        lines.append(f'- Navigation groups: {", ".join(ex.get("navigation_groups") or []) or "(none)"}')
        lines.append(f'- Tables ({len(ex.get("tables") or [])}): ' + ', '.join(f'`{t}`' for t in (ex.get('tables') or [])))
        lines.append(f'- Pages ({len(ex.get("pages") or [])}):')
        for pg in ex.get('pages') or []:
            lines.append(f"  - `{pg.get('file')}` ({pg.get('key') or ''}) {pg.get('name') or ''}".rstrip())
        lines.append('')

    lines.append('## Validated snippets')
    lines.append('')
    lines.append('The following minimal snippets are validated by `tests/qf_docs.py` against the real runtime/parser.')
    lines.append('')
    lines.append('```yaml')
    lines.append(SNIPPET_PAGE_YAML.strip())
    lines.append('```')
    lines.append('')
    lines.append('```yaml')
    lines.append(SNIPPET_TABLE_YAML.strip())
    lines.append('```')
    lines.append('')
    return '\n'.join(lines).rstrip() + '\n'

SNIPPET_PAGE_YAML = """
key: docs.sample
version: 1
status: published
name: Sample
page:
  title: Sample
  tabs:
    - key: main
      label: Main
      view: sample.list
      default: true
views:
  sample.list:
    type: list
    query: sample.rows
    columns:
      - {key: name, label: Name}
    empty: No rows.
queries:
  sample.rows:
    model: User
    rows: [id, name]
    order: [{field: id, dir: asc}]
    limit: 10
commands: {}
actions: {}
"""

SNIPPET_TABLE_YAML = """
version: 1
tables:
  sample_item:
    description: Sample table for docs validation.
    columns:
      id: {type: integer, primary_key: true}
      name: {type: string(120), nullable: false}
      is_active: {type: boolean, default: true}
    indexes:
      - {name: ix_sample_item_name, columns: [name]}
"""


def render_html(spec: dict[str, Any]) -> str:
    data = json.dumps(spec, ensure_ascii=False)
    # Offline single-file HTML with tiny client-side search/render.
    template = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Qrokflow DSL Reference</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; margin: 0; background: #f7f7f8; color: #1f2937; }
    header { background: #111827; color: white; padding: 20px 24px; position: sticky; top: 0; }
    header h1 { margin: 0 0 8px 0; font-size: 22px; }
    header p { margin: 0 0 12px 0; color: #d1d5db; }
    #q { width: 100%; max-width: 520px; padding: 10px 12px; border-radius: 8px; border: 1px solid #374151; }
    main { padding: 20px 24px 40px; max-width: 1400px; margin: 0 auto; }
    .section { background: white; border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px; margin-bottom: 16px; }
    h2 { margin-top: 0; }
    table { border-collapse: collapse; width: 100%; font-size: 14px; }
    th, td { border: 1px solid #e5e7eb; padding: 8px; vertical-align: top; text-align: left; }
    th { background: #f3f4f6; }
    code { background: #f3f4f6; padding: 1px 4px; border-radius: 4px; }
    .muted { color: #6b7280; }
    .count { color: #6b7280; font-weight: normal; font-size: 14px; }
    .hidden { display: none !important; }
    pre { background: #f9fafb; border: 1px solid #e5e7eb; padding: 12px; overflow: auto; border-radius: 8px; }
  </style>
</head>
<body>
  <header>
    <h1>Qrokflow DSL Reference</h1>
    <p>Generated from runtime/source-of-truth registries. Offline, no CDN dependencies.</p>
    <input id="q" type="search" placeholder="Search keys, functions, tables, pages, examples..." />
  </header>
  <main id="app"></main>
  <script>
  const SPEC = __DATA__;
  const SPEC_SNIPPETS = {page: __PAGE__, table: __TABLE__};
  const app = document.getElementById('app');
  const q = document.getElementById('q');
  function esc(s) { return String(s ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'); }
  function table(rows, cols) {
    if (!rows || !rows.length) return '<p class="muted">None.</p>';
    return '<table><thead><tr>' + cols.map(c=>'<th>'+esc(c)+'</th>').join('') + '</tr></thead><tbody>' +
      rows.map(r=>'<tr>' + cols.map(c=>'<td>'+esc(typeof r[c]==='object' ? JSON.stringify(r[c]) : (r[c] ?? ''))+'</td>').join('') + '</tr>').join('') +
      '</tbody></table>';
  }
  function list(items) { return '<p>' + (items||[]).map(x=>'<code>'+esc(x)+'</code>').join(' ') + '</p>'; }
  function section(id, title, body, count) {
    return `<section class="section" data-section id="${id}"><h2>${esc(title)} ${count!=null?`<span class="count">(${count})</span>`:''}</h2>${body}</section>`;
  }
  function render() {
    const v = SPEC.vocabulary;
    const schema = SPEC.schema_catalog;
    const pages = SPEC.page_catalog || [];
    const examples = SPEC.examples_catalog || [];
    let html = '';
    html += section('widget-types', 'Widget types', table(v.widget_types, ['name','description']), v.widget_types.length);
    html += section('widget-keys', 'Widget keys', `<p><strong>Common:</strong></p>${list(v.widget_common_keys)}<p><strong>All:</strong></p>${list(v.widget_keys)}` + Object.entries(v.widget_type_keys||{}).map(([k,vals])=>`<p><strong>${esc(k)}:</strong> ${(vals||[]).map(x=>'<code>'+esc(x)+'</code>').join(' ')}</p>`).join(''));
    html += section('view-types', 'View types', table(v.view_types, ['name','description']), v.view_types.length);
    html += section('query-modes', 'Query modes', table(v.query_modes, ['name','description']), v.query_modes.length);
    html += section('filter-ops', 'Filter operators', '<h3>Builder-declared</h3>' + table(v.filter_ops, ['name','description']) + '<h3>Runtime-handled</h3>' + table(v.runtime_filter_ops, ['name','description']));
    html += section('filter-modes', 'Runtime filter modes', '<p class="muted">Relation existence modes use <code>mode</code>, not <code>op</code>.</p>' + table(v.runtime_filter_modes, ['name','description']));
    html += section('command-ops', 'Command operations', table(v.command_operations, ['name','description']), v.command_operations.length);
    html += section('expr', 'Expression functions', table(v.expression_functions, ['name','description']), v.expression_functions.length);
    html += section('formatters', 'Formatters', table(v.formatters, ['name','description']), v.formatters.length);
    html += section('field-types', 'Field types', list(v.field_types), v.field_types.length);
    html += section('keys', 'Page/action keys', ['tab_keys','view_keys','query_keys','command_keys','action_keys','export_keys','field_keys'].map(k=>`<h3>${esc(k)}</h3>${list(v[k]||[])}`).join('') + `<h3>page_statuses</h3>${list(v.page_statuses||[])}<h3>action_types</h3>${list(v.action_types||[])}`);
    const sv = v.schema || {};
    html += section('schema-vocab', 'Schema vocabulary', Object.entries(sv).map(([k,vals])=>`<h3>${esc(k)}</h3>${list(vals||[])}`).join(''));
    html += section('schema-catalog', 'Schema catalog', `<p><strong>Tables:</strong> ${schema.table_count || 0}</p>` + Object.entries(schema.tables||{}).map(([name,t])=>`<details data-searchable><summary><code>${esc(name)}</code> — ${esc((t.columns||[]).length)} columns</summary>${t.description?`<p>${esc(t.description)}</p>`:''}${table((t.columns||[]).map(c=>({name:c.name,type:c.type,nullable:c.nullable,primary_key:c.primary_key})), ['name','type','nullable','primary_key'])}</details>`).join(''), schema.table_count || 0);
    html += section('pages', 'Page catalog', table(pages.map(p=>({file:p.file,kind:p.kind,key:p.key||'',name:p.name||'',views:(p.views||[]).length||'',queries:(p.queries||[]).length||'',commands:(p.commands||[]).length||''})), ['file','kind','key','name','views','queries','commands']), pages.length);
    html += section('examples', 'Examples catalog', examples.map(ex=>`<details data-searchable open><summary><code>${esc(ex.name)}</code> — ${esc(ex.app_name||'')} (${(ex.pages||[]).length} pages, ${(ex.tables||[]).length} tables)</summary><p>${esc(ex.tagline||'')}</p><p><strong>Tables:</strong> ${(ex.tables||[]).map(t=>'<code>'+esc(t)+'</code>').join(' ') || '<span class="muted">none</span>'}</p><p><strong>Pages:</strong></p><ul>${(ex.pages||[]).map(p=>`<li><code>${esc(p.file)}</code> ${esc(p.key||'')} ${esc(p.name||'')}</li>`).join('')}</ul></details>`).join('') || '<p class="muted">No examples found.</p>', examples.length);
    html += section('snippets', 'Validated snippets', '<p class="muted">Validated by <code>tests/qf_docs.py</code>.</p><h3>Page snippet</h3><pre>' + esc(SPEC_SNIPPETS.page) + '</pre><h3>Table snippet</h3><pre>' + esc(SPEC_SNIPPETS.table) + '</pre>');
    app.innerHTML = html;
    applyFilter();
  }
  function applyFilter() {
    const needle = q.value.trim().toLowerCase();
    document.querySelectorAll('[data-section]').forEach(sec => {
      if (!needle) { sec.classList.remove('hidden'); sec.querySelectorAll('[data-searchable]').forEach(x=>x.classList.remove('hidden')); return; }
      const text = sec.textContent.toLowerCase();
      sec.classList.toggle('hidden', !text.includes(needle));
      sec.querySelectorAll('[data-searchable]').forEach(x=>x.classList.toggle('hidden', !x.textContent.toLowerCase().includes(needle)));
    });
  }
  q.addEventListener('input', applyFilter);
  render();
  </script>
</body>
</html>
"""
    html = template.replace('__DATA__', data).replace('__PAGE__', json.dumps(SNIPPET_PAGE_YAML)).replace('__TABLE__', json.dumps(SNIPPET_TABLE_YAML))
    return html


def build_docs() -> dict[str, Any]:
    spec = collect_spec()
    real_errors = [e for e in check_drift(spec)
                   if not e.startswith('missing generated file:') and not e.startswith('stale generated file:')]
    if real_errors:
        raise ValueError('Cannot build docs with drift errors:\n- ' + '\n- '.join(real_errors))
    REFERENCE_JSON.parent.mkdir(parents=True, exist_ok=True)
    REFERENCE_HTML.parent.mkdir(parents=True, exist_ok=True)
    REFERENCE_JSON.write_text(render_json(spec), encoding='utf-8')
    REFERENCE_MD.write_text(render_markdown(spec), encoding='utf-8')
    REFERENCE_HTML.write_text(render_html(spec), encoding='utf-8')
    return {
        'json': str(REFERENCE_JSON.relative_to(ROOT)),
        'markdown': str(REFERENCE_MD.relative_to(ROOT)),
        'html': str(REFERENCE_HTML.relative_to(ROOT)),
        'widget_types': len(spec['vocabulary']['widget_types']),
        'expression_functions': len(spec['vocabulary']['expression_functions']),
        'tables': spec['schema_catalog']['table_count'],
        'pages': len([p for p in spec['page_catalog'] if p.get('kind') == 'page']),
        'examples': len(spec['examples_catalog']),
    }
