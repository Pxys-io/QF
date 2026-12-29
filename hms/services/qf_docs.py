"""Generated QF DSL reference/spec export.

This module is the single source for the machine-readable QF language spec and
the generated offline reference. It is built from runtime registries plus small
curated descriptions/examples. The drift test fails when runtime vocabulary is
undocumented or curated docs name unknown keys.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MD = ROOT / 'docs' / 'qf-reference.md'
DEFAULT_JSON = ROOT / 'docs' / 'qf-reference.json'
DEFAULT_HTML = ROOT / 'docs' / 'qf-reference' / 'index.html'


def _import_builder():
    from hms.services import qf_builder
    return qf_builder

def _runtime_view_types():
    # Import lazily; pages.py pulls Flask/db, so fall back to source parsing.
    try:
        from hms.services.pages import VIEW_TYPES as runtime
        return tuple(sorted(runtime))
    except Exception:
        return _parse_set_constant(ROOT / 'hms/services/pages.py', 'VIEW_TYPES')

def _widget_types():
    try:
        from hms.services.qf_language import WIDGET_TYPES
        return tuple(WIDGET_TYPES)
    except Exception:
        return _parse_tuple_constant(ROOT / 'hms/services/qf_language.py', 'WIDGET_TYPES')

def _expression_functions():
    try:
        from hms.services.qf_language import EXPRESSION_FUNCTIONS
        return dict(EXPRESSION_FUNCTIONS)
    except Exception:
        # Parse keys from source (names only).
        names = _parse_dict_keys(ROOT / 'hms/services/qf_language.py', 'EXPRESSION_FUNCTIONS')
        return {name: None for name in names}

def _schema_constants():
    try:
        from hms.services.qf_schema import COLUMN_KEYS, FOREIGN_KEY_KEYS, INDEX_KEYS, TABLE_KEYS, TYPE_NAMES
        return {
            'COLUMN_KEYS': set(COLUMN_KEYS), 'FOREIGN_KEY_KEYS': set(FOREIGN_KEY_KEYS),
            'INDEX_KEYS': set(INDEX_KEYS), 'TABLE_KEYS': set(TABLE_KEYS), 'TYPE_NAMES': set(TYPE_NAMES),
        }
    except Exception:
        return {
            'COLUMN_KEYS': set(_parse_set_constant(ROOT / 'hms/services/qf_schema.py', 'COLUMN_KEYS')),
            'FOREIGN_KEY_KEYS': set(_parse_set_constant(ROOT / 'hms/services/qf_schema.py', 'FOREIGN_KEY_KEYS')),
            'INDEX_KEYS': set(_parse_set_constant(ROOT / 'hms/services/qf_schema.py', 'INDEX_KEYS')),
            'TABLE_KEYS': set(_parse_set_constant(ROOT / 'hms/services/qf_schema.py', 'TABLE_KEYS')),
            'TYPE_NAMES': set(_parse_set_constant(ROOT / 'hms/services/qf_schema.py', 'TYPE_NAMES')),
        }

def _parse_tuple_or_set_source(path: Path, name: str) -> str:
    import re
    text = path.read_text(encoding='utf-8')
    # match NAME = (...) or NAME = {...} possibly multiline
    pattern = re.compile(r'^' + re.escape(name) + r'\s*=\s*', re.MULTILINE)
    m = pattern.search(text)
    if not m:
        return ''
    i = m.end()
    if i >= len(text) or text[i] not in '({':
        return ''
    open_ch = text[i]
    close_ch = ')' if open_ch == '(' else '}'
    depth = 0
    for j in range(i, len(text)):
        ch = text[j]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[i:j+1]
    return ''

def _parse_tuple_constant(path: Path, name: str):
    import ast
    src = _parse_tuple_or_set_source(path, name)
    if not src:
        return ()
    return tuple(ast.literal_eval(src))

def _parse_set_constant(path: Path, name: str):
    import ast
    src = _parse_tuple_or_set_source(path, name)
    if not src:
        # frozenset({...})
        import re
        text = path.read_text(encoding='utf-8')
        m = re.search(r'^' + re.escape(name) + r'\s*=\s*frozenset\((\{.*?\})\)', text, re.MULTILINE | re.DOTALL)
        if not m:
            return ()
        src = m.group(1)
    val = ast.literal_eval(src)
    return tuple(sorted(val))

def _parse_dict_keys(path: Path, name: str):
    import ast, re
    text = path.read_text(encoding='utf-8')
    m = re.search(r'^' + re.escape(name) + r'\s*=\s*\{', text, re.MULTILINE)
    if not m:
        return []
    # extract balanced dict literal
    i = m.end() - 1
    depth = 0
    src = ''
    for j in range(i, len(text)):
        ch = text[j]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                src = text[i:j+1]
                break
    if not src:
        return []
    try:
        val = ast.literal_eval(src)
        if isinstance(val, dict):
            return list(val.keys())
    except Exception:
        pass
    # fallback: regex key names
    keys = re.findall(r"^\s*'([^']+)'\s*:", src, re.MULTILINE)
    return keys


# ---------------------------------------------------------------------------
# Spec collection
# ---------------------------------------------------------------------------


# Curated descriptions for vocabulary values. Keys must match runtime exactly.
VIEW_TYPE_DOCS = {
    'dashboard': 'Dashboard container that renders a set of widgets/sections.',
    'list': 'Tabular/query-backed list with search, filters, columns and row actions.',
    'detail': 'Read-only detail view for one record.',
    'timeline': 'Chronological event/record timeline.',
    'board': 'Lane/column board grouped by a field or query lane spec.',
    'report': 'Report view combining scalar metrics and tabular sections.',
    'custom': 'Custom registered view rendered by a named Python/view hook.',
    'workflow': 'Workflow/state-machine view driven by a workflow definition.',
    'form': 'Form view that submits to a QF action/command.',
    'related': 'Related-record list/detail block embedded in another view.',
    'print': 'Print-friendly record/document view.',
    'widget': 'Single widget view.',
    'chart': 'Chart/series visualization view.',
    'thread': 'Conversation/thread view.',
    'patient_chart': 'Patient chart composite view.',
    'grouped': 'Grouped/sectioned record view.',
    'page_index': 'Index of pages/links for a section.',
}
FIELD_TYPE_DOCS = {
    'text': 'Single-line text input.', 'textarea': 'Multi-line text input.', 'number': 'Numeric input.',
    'email': 'Email input.', 'tel': 'Telephone input.', 'url': 'URL input.', 'password': 'Password input.',
    'date': 'Date input.', 'time': 'Time input.', 'datetime-local': 'Local date/time input.',
    'select': 'Single-select dropdown (catalog/options/query backed).', 'multiselect': 'Multi-select input.',
    'autocomplete': 'Searchable autocomplete backed by a query.', 'checkbox': 'Boolean checkbox.',
    'checkbox_group': 'Group of checkbox options.', 'radio': 'Radio-button choice group.', 'file': 'File upload input.',
    'repeater': 'Repeatable child-row editor.', 'selection_rows': 'Selectable row picker.',
    'static': 'Read-only static/display field.', 'hidden': 'Hidden value field.',
}
QUERY_MODE_DOCS = {
    'rows': 'List rows from a model with projection, filters, search, order and pagination.',
    'single': 'Load one record by lookup/context/defaults for detail/edit views.',
    'summary': 'Aggregate counts/sums/expressions for KPIs and reports.',
    'compose': 'Compose named sub-query sections into one payload.',
    'switch': 'Select a query spec by parameter/context case.',
    'series': 'Build chart series points from records.',
    'union': 'Merge rows from multiple model/query sources.',
    'board': 'Group records into lanes with item projection/stats.',
    'expand': 'Expand options/rows from a model/value cross-product.',
    'aggregate': 'Group and aggregate rows (count/sum/avg).',
    'context': 'Resolve page context label/value/meta for a record.',
    'constant': 'Return constant/setting-derived data.',
    'service': 'Bridge to a registered Python query capability after QF contract checks.',
    'dynamic_fields': 'Project dynamic/meta-driven form fields and values.',
}
FILTER_OP_DOCS = {
    'eq': 'Equals value.', 'ne': 'Not equal to value.', 'like': 'Case-insensitive contains/LIKE match.',
    'in': 'Value is in a list/set.', 'gte': 'Greater than or equal.', 'lte': 'Less than or equal.',
    'gt': 'Greater than.', 'lt': 'Less than.', 'period': 'Named period window (today/week/upcoming).',
    'in_query': 'Value is in a subquery result.', 'exists': 'Related rows exist (relation existence filter).',
    'empty': 'Related rows do not exist / relation is empty.',
}
COMMAND_OP_DOCS = {
    'create': 'Create a new record.', 'update': 'Update an existing record resolved by lookup.',
    'upsert': 'Create or update by lookup/unique/upsert key.', 'delete': 'Delete a record.',
    'soft_delete': 'Mark a record inactive/deleted without hard delete.',
    'settings': 'Upsert declared system settings keys/values.',
    'service': 'Bridge to a registered Python command capability after QF contract checks.',
}
ACTION_TYPE_DOCS = {'command': 'Submit to a QF command/action spec.', 'link': 'Navigate to a page/tab with params.', 'route': 'Navigate to a named route/endpoint.', 'endpoint': 'Call/render a named endpoint.', 'menu': 'Menu/navigation action.', 'modal': 'Open a modal action target.'}
WIDGET_TYPE_DOCS = {'metric': 'Headline KPI metric from a summary query value/expression.', 'list': 'Compact list/table widget.', 'chart': 'Chart widget from query series/rows.', 'detail': 'Record detail card widget.', 'quick_actions': 'Action button group.', 'custom': 'Sandboxed custom widget rendered by published widget key.'}
PAGE_STATUS_DOCS = {'draft': 'Draft page; not treated as published.', 'published': 'Published page available to users.', 'archived': 'Archived/inactive page definition.'}
COLUMN_TYPE_DOCS = {
    'integer': 'Integer column.', 'bigint': 'Big integer column.', 'string': 'Variable-length string (default length).',
    'string(40)': 'String up to 40 chars.', 'string(80)': 'String up to 80 chars.', 'string(120)': 'String up to 120 chars.',
    'string(255)': 'String up to 255 chars.', 'text': 'Long text column.', 'boolean': 'Boolean column.',
    'date': 'Date column.', 'time': 'Time column.', 'timestamp': 'Timestamp column.', 'datetime': 'Date/time column.',
    'float': 'Floating point number.', 'numeric': 'Numeric/decimal column.', 'numeric(12,2)': 'Numeric(12,2) money/amount column.',
    'json': 'JSON column.', 'blob': 'Binary blob column.',
}

TAB_KEY_DOCS = {'key':'Stable tab identifier used in URLs/params.','label':'Human label shown in the tab bar.','icon':'Optional icon class/name.','view':'View id rendered by this tab.','permission':'Permission required to see/use the tab.','default':'Marks the default active tab.','hidden':'Hides tab from navigation (still routable when allowed).','subtabs':'Nested subtabs under this tab.','params':'Static params merged when opening tab.','badge':'Badge/count config for the tab label.','description':'Optional description/help text.'}
VIEW_KEY_DOCS = {'type':'View type (see View types).','query':'Query id providing view data.','action':'Action id used by form submissions.','start_action':'Action id used to start a workflow/process.','permission':'Permission required to render the view.','title':'View title/heading.','layout':'Layout variant/hint.','group_by':'Field used to group rows/items.','group_unit':'Grouping unit (e.g. date grouping).','summary_query':'Query id for summary/metric strip.','summary_layout':'Layout for summary strip.','search':'Search config/fields.','filters':'Filter definitions for the view.','columns':'Column definitions for list/table rendering.','fields':'Field definitions for forms/details.','details':'Declarative row/detail expansion config.','card':'Card template/config for board/timeline items.','row_page':'Target page for row navigation.','row_endpoint':'Target endpoint for row navigation.','row_tab':'Target tab for row navigation.','row_param':'Query param name carrying row identity.','row_key':'Row field used as row identity value.','row_label':'Label for row action/link.','row_actions':'Per-row actions.','row_links':'Per-row links.','empty':'Empty-state text.','submit':'Submit button label.','cancel_page':'Page to navigate to on cancel.','hidden':'Hides view from normal navigation.','context':'Context binding requirements/labels.','context_values':'Static/derived context values.','charts':'Chart configs for report/dashboard views.','series':'Series config for chart views.','lanes':'Lane definitions for board views.','sections':'Section blocks inside composite views.','tabs':'Nested tabs inside a view (where supported).','permission_message':'Message shown when permission is missing.','actions':'View-level actions.','options':'View options/config.','banner':'Banner/message config.','description':'Description/help text.','expandable':'Enables row/detail expansion.','metrics':'Metric widget/list config.','back_page':'Back-navigation target page.','action_url':'Explicit action URL.','item_label':'Label for item links.','item_page':'Target page for item links.','item_param':'Param name for item links.','summary':'Summary config block.','chart':'Single chart config.','table':'Table config block.','widgets':'Widget refs/defs rendered by the view.','widget':'Single widget ref/def rendered by the view.'}
FIELD_KEY_DOCS = {'key':'Field key / payload name.','label':'Human label.','type':'Field type (see Field types).','required':'Field is required.','col':'Column width (grid span).','section':'Form section/group label.','icon':'Icon hint.','help':'Help text.','value':'Default/static value.','placeholder':'Placeholder text.','rows':'Textarea rows.','options':'Static options or catalog/options spec.','options_query':'Query id providing options.','options_value':'Option value field.','options_label':'Option label field.','options_params':'Params passed to options query.','depends_on':'Field dependency for dynamic options.','free_text':'Allow free-text entry alongside options.','live':'Live/auto-submit behavior.','fill':'Auto-fill mapping.','permission':'Permission required for field visibility/use.','edit_permission':'Permission required to edit.','required_permission':'Permission that makes field required.','fixed_by_permission':'Permission that fixes/locks value.','readonly_by_permission':'Permission that makes field read-only.','required_by_permission':'Permission that controls required state.','options_by_permission':'Permission-filtered options mapping.','options_permission':'Permission for options loading.','field_rules':'Declarative rule constraints.','access':'Access control config.','hidden':'Hide field.','readonly':'Read-only field.','multiple':'Allow multiple values.','size':'Input size hint.','name':'HTML/input name override.','name_prefix':'Name prefix for repeated inputs.','fields':'Nested field definitions (repeater/selection rows).','row_inputs':'Row input config for selection rows.','label_column':'Label column key.','search_placeholder':'Search input placeholder.','format':'Display format.','width':'Column width hint.','align':'Alignment hint.','sortable':'Sortable column.','default':'Default value.','filter':'Filter config.','empty':'Empty-state text.','banner':'Banner config.','expandable':'Expandable row/detail config.','group_unit':'Grouping unit.','metrics':'Metrics config.','back_page':'Back page target.','action_url':'Action URL.','item_label':'Item label.','item_page':'Item page target.','item_param':'Item param name.','summary_layout':'Summary layout.','chart':'Chart config.','table':'Table config.','row_endpoint':'Row endpoint target.'}
QUERY_KEY_DOCS = {'permission':'Permission required to run the query.','model':'Model/table name (or dynamic model spec).','service':'Registered Python service/query name for service bridge.','service_name':'Alternate service name key.','rows':'Row projection mapping for list rows.','single':'Single-record lookup/default spec.','summary':'Summary aggregate spec.','compose':'Named composed sub-query specs.','switch':'Case-switched query specs.','series':'Series/chart query spec.','union':'Union source specs.','board':'Board lanes/grouping spec.','expand':'Option/row expansion spec.','aggregate':'Grouping/aggregation spec.','context':'Context resolution spec.','constant':'Constant payload spec.','filters':'Declarative filters.','search':'Searchable fields.','search_param':'Request param name for search term.','search_from':'Fields used to derive search options.','order':'Order clauses.','limit':'Max rows/points.','offset':'Offset for pagination.','paginate':'Enable pagination (or false to disable).','rows_only':'Return rows array only.','distinct':'Distinct/dedupe spec.','lookups':'Related lookups to attach per row/record.','relations':'Relation projections/aggregates.','counts':'Count aggregates.','relation_aggregates':'Relation aggregate specs.','computed':'Computed field expressions.','chips':'Chip/badge projection spec.','dynamic':'Dynamic/meta-driven behavior.','row_class':'Row CSS/class expression mapping.','prepend_rows':'Static rows prepended to results.','extra_rows':'Static rows appended to results.','post_filters':'Filters applied after row projection.','fallback':'Fallback query spec when primary is empty/missing.','fallback_when':'Condition for fallback.','ensure':'Seeder/dictionary ensure hook before query.','group_by':'Grouping field(s).','key':'Key field name.','index':'Index/key config.','dynamic_fields':'Dynamic form field projection spec.'}
COMMAND_KEY_DOCS = {'operation':'Command operation (see Command operations).','model':'Target model/table.','service':'Registered Python command service for service bridge.','service_name':'Alternate service name key.','permission':'Permission required to run command.','all_permissions':'All listed permissions required.','any_permissions':'Any listed permission required.','fields':'Field mappings/transforms written to model.','set':'Static/expr values set on model.','defaults':'Default values applied when missing.','required':'Required input field names.','validate':'Validation rules/expressions.','validate_fields':'Field-level validation specs.','key':'Generated key/slug spec.','unique':'Uniqueness constraints.','unique_error':'Error message for uniqueness violation.','upsert':'Enable upsert behavior.','upsert_key':'Tuple/key fields for upsert lookup.','lookup':'Lookup spec for target record.','related':'Related record writes.','children':'Child record creation specs.','audit':'Audit record config.','events':'Domain events to emit.','session':'Session set/clear side effects.','result':'Result payload mapping.','settings':'Settings entries for settings operation.','not_found':'Not-found error message.','active_field':'Field used for soft-delete active flag.','expression_fields':'Fields evaluated as expressions.'}
ACTION_KEY_DOCS = {'command':'Command id to execute.','command_spec':'Inline command spec.','permission':'Permission required.','all_permissions':'All listed permissions required.','any_permissions':'Any listed permission required.','required':'Required params/inputs.','message':'Success/message text.','redirect':'Redirect target after action.','type':'Action type.','label':'Action label.','icon':'Action icon.','variant':'Visual variant.','page':'Target page key.','tab':'Target tab key.','params':'Params passed to target.','url':'External/internal URL.','endpoint':'Endpoint name.','confirm':'Confirmation prompt.','success_url':'URL after success.','hidden':'Hide action.','context':'Context requirements.','method':'HTTP method.','style':'Style hint.'}
EXPORT_KEY_DOCS = {'query':'Query id providing export rows.','format':'Export format (e.g. csv).','filename':'Download filename.','permission':'Permission required to export.','title':'Export title.','columns':'Export columns.'}
WIDGET_COMMON_KEY_DOCS = {'type':'Widget type.','title':'Widget title.','subtitle':'Widget subtitle.','description':'Widget description.','icon':'Icon.','col':'Grid column span (1-12).','permission':'Permission required to view widget.','params':'Params passed to widget/query.','link':'Target page link.','url':'External/internal URL.'}
WIDGET_TYPE_KEY_DOCS = {
    'metric': {'query':'Summary query id.','value':'Field/key in query result to display.','expr':'Expression to compute value.','format':'Display format.','variant':'Visual variant.','empty':'Empty-state value/text.'},
    'list': {'query':'Rows query id.','columns':'Columns to display.','limit':'Max rows.','row_page':'Row target page.','row_tab':'Row target tab.','row_param':'Row param name.','row_key':'Row key field.','empty':'Empty-state text.'},
    'chart': {'query':'Series/rows query id.','x':'X-axis field.','y':'Y-axis field.'},
    'detail': {'query':'Single-record query id.','fields':'Detail fields to render.','empty':'Empty-state text.'},
    'quick_actions': {'actions':'Action buttons/links.'},
    'custom': {'key':'Published custom widget key.','query':'Optional query id for widget data.'},
}
FORMATTER_DOCS = {'money':'Format number as money (2 decimals).','number':'Format number with trimming of trailing zeros.','date':'Format date/datetime as YYYY-MM-DD.','datetime':'Format datetime as ISO-like display string.','title':'Title-case/label formatting.','bool':'Render boolean as Yes/No.','patient':'Render patient display name with privacy-aware context.','choices':'Map raw value through a choices mapping.','catalog':'Resolve code/value to catalog item label.'}
EXPRESSION_FUNCTION_DOCS = {'abs':'Absolute value.','action_url':'Build an action URL.','age':'Age in years from a date/dob value.','all':'True if all items are truthy.','any':'True if any item is truthy.','audit_detail':'Render audit detail payload as readable text.','bool':'Coerce to boolean.','chips':'Build chip/label structures from rows.','coalesce':'Return first non-empty value.','collect':'Collect prefixed input fields into a dict.','date':'Parse/coerce to date.','datetime':'Combine/parse datetime values.','days':'Parse day schedule expressions (alias).','days_ago':'Date N days ago.','days_between':'Whole-day difference between two dates.','decimal':'Parse decimal or raise WorkflowError.','deposit_balance':'Compute deposit/balance value.','elapsed':'Human elapsed time from a datetime.','enabled_keys':'Extract enabled keys from a mapping/list.','first_where':'Return first item matching condition.','flatten_dict':'Flatten nested dict into prefixed keys.','float':'Coerce to float.','int':'Coerce to int.','isinstance':'Type check (restricted).','join':'Join values with separator.','join_parts':'Join non-empty parts.','join_with':'Join values with separator, skipping empties.','len':'Length of value.','list':'Coerce to list.','lower':'Lowercase string.','max':'Maximum value.','max_priority':'Pick highest priority value.','medication_summary':'Summarize medication lines.','metric_rows':'Build metric rows for dashboard/report payloads.','min':'Minimum value.','minutes_since':'Minutes since datetime.','money':'Format number as money string.','now':'Current datetime.','number_series':'Generate next prefixed number/series value.','page_url':'Build a QF page URL.','parse_days':'Parse day schedule expressions.','period_range':'Resolve a named period to start/end range.','pluck':'Pluck field values from rows.','round':'Round number.','setting':'Read a system setting value.','sorted':'Sort values.','split_list':'Split string into list.','str':'Coerce to string.','sum':'Sum numeric values.','summary':'Render summary text.','timedelta':'Create timedelta.','title':'Title-case string.','to_datetime':'Coerce to datetime.','to_json':'Serialize value to JSON string.','today':'Current date.','upper':'Uppercase string.','user_name':'Render user display name.'}
def _vocab(name, values, docs, *, consumed_by, value_kind='string'):
    items = []
    for value in values:
        if value not in docs:
            raise KeyError(f'{name} missing curated doc for {value!r}')
        items.append({'name': value, 'kind': value_kind, 'description': docs[value], 'consumed_by': consumed_by})
    return items


def _keys(name, keys, docs, *, consumed_by, defaults=None, types=None):
    defaults = defaults or {}
    types = types or {}
    items = []
    for key in keys:
        if key not in docs:
            raise KeyError(f'{name} missing curated doc for {key!r}')
        items.append({'name': key, 'type': types.get(key, 'any'), 'default': defaults.get(key, 'omitted'),
                      'description': docs[key], 'consumed_by': consumed_by})
    return items


def _builder_manifest_from_source() -> dict:
    src = ROOT / 'hms/services/qf_builder.py'
    view_types = list(_parse_tuple_constant(src, 'VIEW_TYPES'))
    field_types = list(_parse_tuple_constant(src, 'FIELD_TYPES'))
    query_modes = list(_parse_tuple_constant(src, 'QUERY_MODES'))
    filter_ops = list(_parse_tuple_constant(src, 'FILTER_OPS'))
    command_operations = list(_parse_tuple_constant(src, 'COMMAND_OPERATIONS'))
    page_statuses = list(_parse_tuple_constant(src, 'PAGE_STATUSES'))
    action_types = list(_parse_tuple_constant(src, 'ACTION_TYPES'))
    widget_types = list(_parse_tuple_constant(src, 'WIDGET_TYPES') or _widget_types())
    table_column_types = list(_parse_tuple_constant(src, 'TABLE_COLUMN_TYPES'))
    tab_keys = list(_parse_tuple_constant(src, 'TAB_KEYS'))
    view_keys = list(_parse_tuple_constant(src, 'VIEW_KEYS'))
    query_keys = list(_parse_tuple_constant(src, 'QUERY_KEYS'))
    command_keys = list(_parse_tuple_constant(src, 'COMMAND_KEYS'))
    action_keys = list(_parse_tuple_constant(src, 'ACTION_KEYS'))
    export_keys = list(_parse_tuple_constant(src, 'EXPORT_KEYS'))
    field_keys = list(_parse_tuple_constant(src, 'FIELD_KEYS'))
    widget_common = list(_parse_tuple_constant(src, 'WIDGET_KEYS'))
    # widget type keys
    import ast, re
    text = src.read_text(encoding='utf-8')
    m = re.search(r'^WIDGET_TYPE_KEYS\s*=\s*\{(.*?)\n\}', text, re.MULTILINE | re.DOTALL)
    widget_type_keys = {}
    if m:
        # parse simple dict of tuples
        for line in m.group(1).split('\n'):
            mm = re.match(r"\s*'([^']+)'\s*:\s*\((.*?)\)\s*,?\s*$", line)
            if mm:
                widget_type_keys[mm.group(1)] = [x.strip().strip("'") for x in mm.group(2).split(',') if x.strip()]
    return {
        'view_types': view_types, 'field_types': field_types, 'query_modes': query_modes,
        'filter_ops': filter_ops, 'command_operations': command_operations,
        'column_types': table_column_types, 'page_statuses': page_statuses,
        'action_types': action_types, 'widget_types': widget_types,
        'tab_keys': tab_keys, 'view_keys': view_keys, 'query_keys': query_keys,
        'command_keys': command_keys, 'action_keys': action_keys, 'export_keys': export_keys,
        'field_keys': field_keys, 'widget_keys': widget_common,
        'widget_type_keys': widget_type_keys,
        'parity_errors': [],
    }

def collect_spec() -> dict:
    try:
        qf_builder = _import_builder()
        manifest = qf_builder.language_manifest()
    except Exception:
        manifest = _builder_manifest_from_source()
    runtime_views = _runtime_view_types()
    builder_views = tuple(manifest['view_types'])
    sc = _schema_constants()

    vocabularies = {
        'view_types': _vocab('view_types', runtime_views, VIEW_TYPE_DOCS, consumed_by='hms.services.pages.VIEW_TYPES / qf_builder.language_manifest'),
        'builder_view_types': _vocab('builder_view_types', builder_views, VIEW_TYPE_DOCS, consumed_by='hms.services.qf_builder.VIEW_TYPES'),
        'field_types': _vocab('field_types', manifest['field_types'], FIELD_TYPE_DOCS, consumed_by='hms.services.qf_builder.FIELD_TYPES / form rendering'),
        'query_modes': _vocab('query_modes', manifest['query_modes'], QUERY_MODE_DOCS, consumed_by='hms.services.qf_language.run_query_spec / qf_builder.QUERY_MODES'),
        'filter_ops': _vocab('filter_ops', manifest['filter_ops'], FILTER_OP_DOCS, consumed_by='hms.services.qf_language filter ops / qf_builder.FILTER_OPS'),
        'command_operations': _vocab('command_operations', manifest['command_operations'], COMMAND_OP_DOCS, consumed_by='hms.services.qf_language.run_command_spec / qf_builder.COMMAND_OPERATIONS'),
        'action_types': _vocab('action_types', manifest['action_types'], ACTION_TYPE_DOCS, consumed_by='hms.services.pages / qf_builder.ACTION_TYPES'),
        'widget_types': _vocab('widget_types', manifest['widget_types'], WIDGET_TYPE_DOCS, consumed_by='hms.services.qf_language.WIDGET_TYPES / pages.resolve_widgets'),
        'page_statuses': _vocab('page_statuses', manifest['page_statuses'], PAGE_STATUS_DOCS, consumed_by='hms.services.pages.sync_pages / qf_builder.PAGE_STATUSES'),
        'column_types': _vocab('column_types', manifest['column_types'], COLUMN_TYPE_DOCS, consumed_by='hms.services.qf_schema.parse_type / qf_builder.TABLE_COLUMN_TYPES'),
    }

    key_groups = {
        'page': _keys('page', ['key','version','status','name','description','page','views','queries','commands','actions','widgets','exports','field_sets','definitions'], {
            'key': 'Stable page key (dot-namespaced).', 'version': 'Definition version number.', 'status': 'Page status (draft/published/archived).',
            'name': 'Human page name.', 'description': 'Page description.', 'page': 'Page shell config (title, actions, tabs, header_widgets).',
            'views': 'Map of view id to view definition.', 'queries': 'Map of query id to declarative query spec.', 'commands': 'Map of command id to declarative command spec.',
            'actions': 'Map of action id to action definition.', 'widgets': 'Map of widget name to widget definition.', 'exports': 'Map of export id to export definition.',
            'field_sets': 'Reusable named field lists.', 'definitions': 'Reusable local definitions for use/with expansion.',
        }, consumed_by='hms.services.pages.load_page_file/validate_page',
            types={'key':'string','version':'int','status':'enum','name':'string','description':'string','page':'object','views':'map','queries':'map','commands':'map','actions':'map','widgets':'map','exports':'map','field_sets':'map','definitions':'map'},
            defaults={'status':'draft (published by sync)','version':'required'}),
        'tab': _keys('tab', manifest['tab_keys'], TAB_KEY_DOCS, consumed_by='hms.services.pages / qf_builder.TAB_KEYS',
                     types={'key':'string','label':'string','icon':'string','view':'string','permission':'string|object','default':'bool','hidden':'bool','subtabs':'list','params':'object','badge':'object','description':'string'},
                     defaults={'default':'false','hidden':'false'}),
        'view': _keys('view', manifest['view_keys'], VIEW_KEY_DOCS, consumed_by='hms.services.pages._render_view/validate_page / qf_builder.VIEW_KEYS',
                      types={'type':'enum','widgets':'list','fields':'list','columns':'list','filters':'list|object'}),
        'field': _keys('field', manifest['field_keys'], FIELD_KEY_DOCS, consumed_by='pages/qf_permissions/qf_language / qf_builder.FIELD_KEYS',
                       types={'key':'string','label':'string','type':'enum','required':'bool|object','col':'int','options':'list|object'}),
        'query': _keys('query', manifest['query_keys'], QUERY_KEY_DOCS, consumed_by='hms.services.qf_language.run_query_spec / qf_builder.QUERY_KEYS',
                       types={'model':'string|object','filters':'list','rows':'object','search':'list','order':'list','paginate':'bool','limit':'int'}),
        'command': _keys('command', manifest['command_keys'], COMMAND_KEY_DOCS, consumed_by='hms.services.qf_language.run_command_spec / qf_builder.COMMAND_KEYS',
                         types={'operation':'enum','fields':'object','required':'list','upsert':'bool','children':'list','events':'list'}),
        'action': _keys('action', manifest['action_keys'], ACTION_KEY_DOCS, consumed_by='hms.services.pages action resolution / qf_builder.ACTION_KEYS',
                        types={'type':'enum','params':'object','hidden':'bool'}),
        'export': _keys('export', manifest['export_keys'], EXPORT_KEY_DOCS, consumed_by='hms.services.pages.run_page_export / qf_builder.EXPORT_KEYS',
                        types={'columns':'list'}),
        'widget_common': _keys('widget_common', manifest['widget_keys'], {**WIDGET_COMMON_KEY_DOCS,
            'query':'Query id used by the widget.','value':'Metric value key/expression selector.','expr':'Expression for computed metric value.',
            'format':'Display format.','variant':'Visual variant.','empty':'Empty-state text/value.','columns':'Columns displayed by list widget.',
            'limit':'Max rows/items.','row_page':'Row navigation target page.','row_tab':'Row navigation target tab.','row_param':'Row navigation param name.',
            'row_key':'Row identity key.','x':'Chart x field.','y':'Chart y field.','fields':'Detail fields list.','actions':'Quick-action items.','key':'Custom widget registry key.'},
            consumed_by='hms.services.pages._validate_widget_mapping/resolve_widgets / qf_builder.WIDGET_KEYS',
            types={'col':'int','params':'object','actions':'list','columns':'list','limit':'int'}),
    }

    widget_type_keys = {}
    for wtype, keys in (manifest.get('widget_type_keys') or {}).items():
        docs = WIDGET_TYPE_KEY_DOCS.get(wtype, {})
        widget_type_keys[wtype] = _keys(f'widget.{wtype}', keys, docs, consumed_by='hms.services.pages.resolve_widgets / qf_builder.WIDGET_TYPE_KEYS')

    expr_funcs = []
    for name in sorted(_expression_functions().keys()):
        expr_funcs.append({'name': name, 'description': EXPRESSION_FUNCTION_DOCS.get(name, 'Expression helper function.'), 'consumed_by': 'hms.services.qf_language.safe_eval / EXPRESSION_FUNCTIONS'})

    formatters = [{'name': name, 'description': desc, 'consumed_by': 'hms.services.qf_language._format_value'} for name, desc in FORMATTER_DOCS.items()]

    schema = {
        'type_names': sorted(sc['TYPE_NAMES']),
        'column_keys': sorted(sc['COLUMN_KEYS']),
        'table_keys': sorted(sc['TABLE_KEYS']),
        'index_keys': sorted(sc['INDEX_KEYS']),
        'foreign_key_keys': sorted(sc['FOREIGN_KEY_KEYS']),
        'consumed_by': 'hms.services.qf_schema / qf_db manifest+tables+relations+permissions',
    }

    examples = example_snippets()
    catalogs = collect_catalogs()
    return {
        'spec_version': 'qf-docs-1',
        'source': {
            'builder_manifest': 'hms.services.qf_builder.language_manifest()',
            'runtime_view_types': 'hms.services.pages.VIEW_TYPES',
            'widget_types': 'hms.services.qf_language.WIDGET_TYPES',
            'expression_functions': 'hms.services.qf_language.EXPRESSION_FUNCTIONS',
            'schema_types': 'hms.services.qf_schema.TYPE_NAMES/COLUMN_KEYS',
        },
        'manifest_parity_errors': manifest.get('parity_errors') or [],
        'vocabularies': vocabularies,
        'key_groups': key_groups,
        'widget_type_keys': widget_type_keys,
        'expression_functions': expr_funcs,
        'formatters': formatters,
        'schema': schema,
        'catalogs': catalogs,
        'examples': examples,
    }


def collect_catalogs() -> dict:
    pages_dir = ROOT / 'hms' / 'pages' / 'definitions'
    page_rows = []
    if pages_dir.is_dir():
        for path in sorted(pages_dir.glob('*.yaml')):
            if path.name.startswith('_'):
                continue
            try:
                data = _load_yaml(path)
            except Exception:
                data = {}
            page_rows.append({'file': path.name, 'key': (data or {}).get('key',''), 'name': (data or {}).get('name',''),
                              'status': (data or {}).get('status',''), 'views': len(((data or {}).get('views') or {})),
                              'queries': len(((data or {}).get('queries') or {})), 'commands': len(((data or {}).get('commands') or {}))})
    fragments = []
    if pages_dir.is_dir():
        for path in sorted(pages_dir.glob('_*.yaml')):
            try:
                data = _load_yaml(path)
            except Exception:
                data = {}
            fragments.append({'file': path.name, 'definitions': len(((data or {}).get('definitions') or {})),
                              'widgets': len(((data or {}).get('widgets') or {})), 'queries': len(((data or {}).get('queries') or {})),
                              'commands': len(((data or {}).get('commands') or {}))})
    table_rows = []
    tables_dir = ROOT / 'qf' / 'db' / 'tables'
    if tables_dir.is_dir():
        for path in sorted(tables_dir.rglob('*.yaml')):
            try:
                data = _load_yaml(path)
            except Exception:
                data = {}
            for tname, tspec in (((data or {}).get('tables') or {}).items()):
                table_rows.append({'table': tname, 'file': str(path.relative_to(ROOT)), 'columns': len(((tspec or {}).get('columns') or {}))})
    examples = []
    for name in ('warehouse_erp', 'oncoengine'):
        base = ROOT / 'examples' / name
        if not base.exists():
            continue
        page_files = sorted((base / 'pages').glob('*.yaml')) if (base / 'pages').is_dir() else []
        table_files = sorted((base / 'qf' / 'db' / 'tables').glob('*.yaml')) if (base / 'qf' / 'db' / 'tables').is_dir() else []
        examples.append({'name': name, 'path': str(base.relative_to(ROOT)), 'page_files': [p.name for p in page_files], 'table_files': [p.name for p in table_files]})
    return {'hms_pages': {'count': len(page_rows), 'items': page_rows}, 'shared_fragments': {'count': len(fragments), 'items': fragments},
            'schema_tables': {'count': len(table_rows), 'items': table_rows}, 'examples': examples}


def _load_yaml(path: Path):
    import yaml
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    return yaml.load(path.read_text(encoding='utf-8'), Loader=loader) or {}


def example_snippets() -> list[dict]:
    return [
        {'id': 'page-minimal', 'title': 'Minimal page with list and form views', 'kind': 'page',
         'description': 'A complete page definition with tabs, a list view, a form view, native query and command.',
         'yaml': """key: demo.items
version: 1
status: published
name: Items
page:
  title: Items
  actions:
    - {type: link, label: New item, page: demo.items, tab: new, permission: manage_data}
  tabs:
    - {key: list, label: Items, view: items.list, default: true, permission: view_dashboard}
    - {key: new, label: New item, view: items.new, hidden: true, permission: manage_data}
views:
  items.list:
    type: list
    query: demo.items
    columns:
      - {key: name, label: Name}
      - {key: is_active, label: Active, format: bool}
    empty: No items yet.
  items.new:
    type: form
    action: demo.item.create
    submit: Create item
    cancel_page: demo.items
    fields:
      - {key: name, label: Name, type: text, required: true}
      - {key: is_active, label: Active, type: checkbox, value: '1'}
queries:
  demo.items:
    model: Item
    rows:
      id: id
      name: name
      is_active: is_active
    order: [{field: name, dir: asc}]
commands:
  demo.item.create:
    operation: create
    model: Item
    required: [name]
    fields:
      name: {field: name, transform: strip}
      is_active: {field: is_active, transform: bool}
actions:
  demo.item.create:
    command: demo.item.create
    permission: manage_data
    message: Item created.
    redirect: {page: demo.items}
"""},
        {'id': 'widget-dashboard', 'title': 'Dashboard widgets', 'kind': 'page-fragment',
         'description': 'Dashboard view with metric/list/chart/quick_actions widgets.',
         'yaml': """widgets:
  kpi_items:
    type: metric
    title: Active items
    col: 3
    query: demo.dashboard
    value: items
    format: number
  recent_items:
    type: list
    title: Recent items
    col: 6
    query: demo.items
    columns:
      - {key: name, label: Name}
    limit: 5
    empty: No items yet.
  stock_chart:
    type: chart
    title: Stock by item
    col: 12
    query: demo.stock
    x: item_name
    y: quantity
  actions:
    type: quick_actions
    title: Quick actions
    col: 12
    actions:
      - {label: New item, page: demo.items, tab: new, variant: primary, permission: manage_data}
views:
  demo.overview:
    type: dashboard
    widgets: [kpi_items, recent_items, stock_chart, actions]
"""},
        {'id': 'query-modes', 'title': 'Query modes', 'kind': 'query',
         'description': 'Examples of common query modes (rows, single, summary, aggregate).',
         'yaml': """queries:
  demo.items:
    model: Item
    rows:
      id: id
      name: name
    filters:
      - {param: q, field: name, op: like}
    search: [name]
    order: [{field: name, dir: asc}]
  demo.item:
    model: Item
    single:
      lookup: {param: item_id, field: id}
  demo.dashboard:
    summary:
      items: {model: Item, where: {is_active: true}}
  demo.stock_by_item:
    aggregate:
      model: StockLevel
      group_by: item_name
      sum: {quantity: quantity}
      rows:
        item_name: item_name
        quantity: quantity
"""},
        {'id': 'command-spec', 'title': 'Command spec', 'kind': 'command',
         'description': 'Declarative create command with required fields, defaults, key generation and audit.',
         'yaml': """commands:
  demo.item.create:
    operation: create
    model: Item
    required: [name]
    key: {field: code, from: name, transform: slug}
    fields:
      name: {field: name, transform: strip}
      is_active: {field: is_active, transform: bool}
    defaults:
      is_active: true
    audit: {table: items, fields: [name, is_active]}
    result: {item_id: id}
"""},
    ]


def check_drift(spec: dict | None = None) -> list[str]:
    spec = spec or collect_spec()
    errors = []
    try:
        qf_builder = _import_builder()
        manifest = qf_builder.language_manifest()
    except Exception:
        manifest = _builder_manifest_from_source()
    for err in manifest.get('parity_errors') or []:
        errors.append(f'manifest parity: {err}')

    checks = [
        ('view_types', list(_runtime_view_types()), [x['name'] for x in spec['vocabularies']['view_types']]),
        ('field_types', manifest['field_types'], [x['name'] for x in spec['vocabularies']['field_types']]),
        ('query_modes', manifest['query_modes'], [x['name'] for x in spec['vocabularies']['query_modes']]),
        ('filter_ops', manifest['filter_ops'], [x['name'] for x in spec['vocabularies']['filter_ops']]),
        ('command_operations', manifest['command_operations'], [x['name'] for x in spec['vocabularies']['command_operations']]),
        ('action_types', manifest['action_types'], [x['name'] for x in spec['vocabularies']['action_types']]),
        ('widget_types', list(_widget_types()), [x['name'] for x in spec['vocabularies']['widget_types']]),
        ('page_statuses', manifest['page_statuses'], [x['name'] for x in spec['vocabularies']['page_statuses']]),
        ('column_types', manifest['column_types'], [x['name'] for x in spec['vocabularies']['column_types']]),
    ]
    for name, runtime, documented in checks:
        for v in runtime:
            if v not in documented:
                errors.append(f'{name}: runtime value {v!r} is not documented')
        for v in documented:
            if v not in runtime:
                errors.append(f'{name}: documented value {v!r} is not in runtime')

    key_checks = [
        ('tab', manifest['tab_keys']), ('view', manifest['view_keys']), ('field', manifest['field_keys']),
        ('query', manifest['query_keys']), ('command', manifest['command_keys']), ('action', manifest['action_keys']),
        ('export', manifest['export_keys']), ('widget_common', manifest['widget_keys']),
    ]
    for name, runtime in key_checks:
        documented = [x['name'] for x in spec['key_groups'][name]]
        for v in runtime:
            if v not in documented:
                errors.append(f'{name} keys: runtime key {v!r} is not documented')
        for v in documented:
            if v not in runtime:
                errors.append(f'{name} keys: documented key {v!r} is not in runtime')

    for wtype, runtime_keys in (manifest.get('widget_type_keys') or {}).items():
        documented = [x['name'] for x in spec['widget_type_keys'].get(wtype, [])]
        for v in runtime_keys:
            if v not in documented:
                errors.append(f'widget.{wtype} keys: runtime key {v!r} is not documented')
        for v in documented:
            if v not in runtime_keys:
                errors.append(f'widget.{wtype} keys: documented key {v!r} is not in runtime')

    runtime_funcs = sorted(_expression_functions().keys())
    documented_funcs = [x['name'] for x in spec['expression_functions']]
    for v in runtime_funcs:
        if v not in documented_funcs:
            errors.append(f'expression_functions: runtime function {v!r} is not documented')
    for v in documented_funcs:
        if v not in runtime_funcs:
            errors.append(f'expression_functions: documented function {v!r} is not in runtime')

    sc = _schema_constants()
    runtime_types = sorted(sc['TYPE_NAMES'])
    documented_types = spec['schema']['type_names']
    for v in runtime_types:
        if v not in documented_types:
            errors.append(f'schema_types: runtime type {v!r} is not documented')
    for v in documented_types:
        if v not in runtime_types:
            errors.append(f'schema_types: documented type {v!r} is not in runtime')

    import yaml
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    for ex in spec.get('examples') or []:
        try:
            yaml.load(ex['yaml'], Loader=loader)
        except Exception as e:
            errors.append(f"example {ex['id']}: YAML parse error: {e}")
    return errors


def render_html(spec: dict) -> str:
    data_json = json.dumps(spec, ensure_ascii=False, separators=(',', ':'))
    return """<!doctype html>
<html lang=\"en\">
<head>
  <meta charset=\"utf-8\">
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
  <title>QF DSL Reference</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; margin: 0; line-height: 1.4; color: #1f2937; }
    header { padding: 16px 20px; background: #111827; color: #fff; position: sticky; top: 0; }
    header h1 { margin: 0 0 8px 0; font-size: 20px; }
    header .meta { font-size: 13px; color: #d1d5db; }
    main { padding: 20px; max-width: 1400px; margin: 0 auto; }
    input[type=search] { width: 100%; max-width: 520px; padding: 8px 10px; font-size: 14px; border: 1px solid #9ca3af; border-radius: 6px; }
    .layout { display: grid; grid-template-columns: 280px 1fr; gap: 20px; align-items: start; }
    nav { position: sticky; top: 92px; max-height: calc(100vh - 110px); overflow: auto; border: 1px solid #e5e7eb; padding: 12px; border-radius: 8px; background: #fafafa; }
    nav a { display: block; padding: 3px 0; color: #1d4ed8; text-decoration: none; font-size: 13px; }
    section { margin-bottom: 28px; }
    h2 { margin-top: 0; border-bottom: 1px solid #e5e7eb; padding-bottom: 6px; }
    table { border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0 16px; }
    th, td { border: 1px solid #e5e7eb; padding: 6px 8px; vertical-align: top; text-align: left; }
    th { background: #f3f4f6; }
    code { background: #f3f4f6; padding: 1px 4px; border-radius: 4px; font-size: 12px; }
    pre { background: #f8fafc; border: 1px solid #e5e7eb; padding: 12px; overflow: auto; border-radius: 6px; }
    .count { color: #6b7280; font-weight: normal; font-size: 13px; }
    @media (max-width: 900px) { .layout { grid-template-columns: 1fr; } nav { position: static; max-height: none; } }
  </style>
</head>
<body>
<header>
  <h1>QF DSL Reference</h1>
  <div class=\"meta\">Generated from runtime registries. Offline, no CDN. Build: <code>python manage.py docs-build</code></div>
  <div style=\"margin-top:10px;\"><input id=\"q\" type=\"search\" placeholder=\"Search keys, types, operators, functions, examples...\" aria-label=\"Search reference\"></div>
</header>
<main class=\"layout\">
  <nav><strong>Contents</strong>
    <a href=\"#vocabularies\">Vocabularies</a><a href=\"#key-groups\">Key groups</a><a href=\"#widget-type-keys\">Widget type keys</a>
    <a href=\"#expression-functions\">Expression functions</a><a href=\"#formatters\">Formatters</a><a href=\"#schema\">Schema vocabulary</a>
    <a href=\"#catalogs\">Catalogs</a><a href=\"#examples\">Examples</a>
  </nav>
  <div id=\"content\"></div>
</main>
<script>
const SPEC = """ + data_json + """;
function esc(s) { return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\"/g,'&quot;'); }
function table(headers, rows) { return '<table><thead><tr>' + headers.map(h=>'<th>'+esc(h)+'</th>').join('') + '</tr></thead><tbody>' + rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('') + '</tbody></table>'; }
function render() {
  const q = document.getElementById('q').value.toLowerCase().trim();
  const match = (obj) => !q || JSON.stringify(obj).toLowerCase().includes(q);
  let html = '';
  html += '<section id="vocabularies"><h2>Vocabularies</h2>';
  for (const [name, items] of Object.entries(SPEC.vocabularies)) { const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description), '<code>'+esc(it.consumed_by)+'</code>']); if (!rows.length) continue;
    html += '<h3>'+esc(name)+' <span class="count">('+rows.length+')</span></h3>' + table(['Name','Description','Consumed by'], rows); }
  html += '</section><section id="key-groups"><h2>Key groups</h2>';
  for (const [name, items] of Object.entries(SPEC.key_groups)) { const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>','<code>'+esc(it.type)+'</code>','<code>'+esc(it.default)+'</code>',esc(it.description),'<code>'+esc(it.consumed_by)+'</code>']); if (!rows.length) continue;
    html += '<h3>'+esc(name)+' <span class="count">('+rows.length+')</span></h3>' + table(['Key','Type','Default','Description','Consumed by'], rows); }
  html += '</section><section id="widget-type-keys"><h2>Widget type keys</h2>';
  for (const [name, items] of Object.entries(SPEC.widget_type_keys)) { const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>','<code>'+esc(it.type)+'</code>','<code>'+esc(it.default)+'</code>',esc(it.description)]); if (!rows.length) continue;
    html += '<h3>'+esc(name)+' <span class="count">('+rows.length+')</span></h3>' + table(['Key','Type','Default','Description'], rows); }
  html += '</section><section id="expression-functions"><h2>Expression functions</h2>';
  html += table(['Function','Description'], SPEC.expression_functions.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description)]));
  html += '</section><section id="formatters"><h2>Formatters</h2>';
  html += table(['Formatter','Description'], SPEC.formatters.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description)]));
  html += '</section><section id="schema"><h2>Schema vocabulary</h2>';
  for (const k of ['type_names','column_keys','table_keys','index_keys','foreign_key_keys']) { const vals = SPEC.schema[k].filter(v => !q || v.toLowerCase().includes(q)); if (!vals.length) continue; html += '<h3>'+esc(k)+'</h3><p>'+vals.map(v=>'<code>'+esc(v)+'</code>').join(' ')+'</p>'; }
  html += '</section><section id="catalogs"><h2>Catalogs</h2>';
  const pages = SPEC.catalogs.hms_pages.items.filter(match); html += '<h3>HMS pages <span class="count">('+pages.length+')</span></h3>' + table(['File','Key','Name','Status','Views','Queries','Commands'], pages.map(it=>['<code>'+esc(it.file)+'</code>','<code>'+esc(it.key)+'</code>',esc(it.name),'<code>'+esc(it.status)+'</code>',esc(it.views),esc(it.queries),esc(it.commands)]));
  const frags = SPEC.catalogs.shared_fragments.items.filter(match); html += '<h3>Shared fragments <span class="count">('+frags.length+')</span></h3>' + table(['File','Definitions','Widgets','Queries','Commands'], frags.map(it=>['<code>'+esc(it.file)+'</code>',esc(it.definitions),esc(it.widgets),esc(it.queries),esc(it.commands)]));
  const tables = SPEC.catalogs.schema_tables.items.filter(match); html += '<h3>Schema tables <span class="count">('+tables.length+')</span></h3>' + table(['Table','Columns','File'], tables.map(it=>['<code>'+esc(it.table)+'</code>',esc(it.columns),'<code>'+esc(it.file)+'</code>']));
  html += '<h3>Example apps</h3><ul>'; for (const ex of (SPEC.catalogs.examples||[]).filter(match)) { html += '<li><code>'+esc(ex.name)+'</code> (<code>'+esc(ex.path)+'</code>) pages='+esc(ex.page_files.length)+' tables='+esc(ex.table_files.length)+'</li>'; } html += '</ul>';
  html += '</section><section id="examples"><h2>Examples</h2>';
  for (const ex of SPEC.examples.filter(match)) { html += '<h3>'+esc(ex.title)+' <span class="count">('+esc(ex.id)+')</span></h3><p>'+esc(ex.description)+'</p><pre><code>'+esc(ex.yaml)+'</code></pre>'; }
  html += '</section>';
  document.getElementById('content').innerHTML = html;
}
document.getElementById('q').addEventListener('input', render); render();
</script>
</body>
</html>"""
def _md_escape(text):
    return str(text).replace('|', '\\|').replace('\n', ' ')


def render_markdown(spec: dict) -> str:
    lines = []
    lines.append('# QF DSL Reference')
    lines.append('')
    lines.append('Generated from runtime registries. Do not hand-edit; run `python manage.py docs-build`.')
    lines.append('')
    lines.append('## Sources')
    lines.append('')
    for k, v in spec['source'].items():
        lines.append(f'- `{k}`: `{v}`')
    lines.append('')
    lines.append('## Vocabularies')
    lines.append('')
    for name, items in spec['vocabularies'].items():
        lines.append(f'### {name}')
        lines.append('')
        lines.append('| Name | Description | Consumed by |')
        lines.append('|---|---|---|')
        for item in items:
            lines.append(f"| `{_md_escape(item['name'])}` | {_md_escape(item['description'])} | `{_md_escape(item['consumed_by'])}` |")
        lines.append('')

    lines.append('## Key groups')
    lines.append('')
    for name, items in spec['key_groups'].items():
        lines.append(f'### {name}')
        lines.append('')
        lines.append('| Key | Type | Default | Description | Consumed by |')
        lines.append('|---|---|---|---|---|')
        for item in items:
            lines.append(f"| `{_md_escape(item['name'])}` | `{_md_escape(item['type'])}` | `{_md_escape(item['default'])}` | {_md_escape(item['description'])} | `{_md_escape(item['consumed_by'])}` |")
        lines.append('')

    lines.append('## Widget type keys')
    lines.append('')
    for wtype, items in spec['widget_type_keys'].items():
        lines.append(f'### {wtype}')
        lines.append('')
        lines.append('| Key | Type | Default | Description |')
        lines.append('|---|---|---|---|')
        for item in items:
            lines.append(f"| `{_md_escape(item['name'])}` | `{_md_escape(item['type'])}` | `{_md_escape(item['default'])}` | {_md_escape(item['description'])} |")
        lines.append('')

    lines.append('## Expression functions')
    lines.append('')
    lines.append('| Function | Description |')
    lines.append('|---|---|')
    for item in spec['expression_functions']:
        lines.append(f"| `{_md_escape(item['name'])}` | {_md_escape(item['description'])} |")
    lines.append('')

    lines.append('## Formatters')
    lines.append('')
    lines.append('| Formatter | Description |')
    lines.append('|---|---|')
    for item in spec['formatters']:
        lines.append(f"| `{_md_escape(item['name'])}` | {_md_escape(item['description'])} |")
    lines.append('')

    lines.append('## Schema vocabulary')
    lines.append('')
    lines.append(f"- Type names: {', '.join('`'+t+'`' for t in spec['schema']['type_names'])}")
    lines.append(f"- Column keys: {', '.join('`'+t+'`' for t in spec['schema']['column_keys'])}")
    lines.append(f"- Table keys: {', '.join('`'+t+'`' for t in spec['schema']['table_keys'])}")
    lines.append(f"- Index keys: {', '.join('`'+t+'`' for t in spec['schema']['index_keys'])}")
    lines.append(f"- Foreign key keys: {', '.join('`'+t+'`' for t in spec['schema']['foreign_key_keys'])}")
    lines.append('')

    lines.append('## Catalogs')
    lines.append('')
    lines.append(f"### HMS pages ({spec['catalogs']['hms_pages']['count']})")
    lines.append('')
    lines.append('| File | Key | Name | Status | Views | Queries | Commands |')
    lines.append('|---|---|---|---|---:|---:|---:|')
    for item in spec['catalogs']['hms_pages']['items']:
        lines.append(f"| `{item['file']}` | `{_md_escape(item['key'])}` | {_md_escape(item['name'])} | `{_md_escape(item['status'])}` | {item['views']} | {item['queries']} | {item['commands']} |")
    lines.append('')

    lines.append(f"### Shared fragments ({spec['catalogs']['shared_fragments']['count']})")
    lines.append('')
    lines.append('| File | Definitions | Widgets | Queries | Commands |')
    lines.append('|---|---:|---:|---:|---:|')
    for item in spec['catalogs']['shared_fragments']['items']:
        lines.append(f"| `{item['file']}` | {item['definitions']} | {item['widgets']} | {item['queries']} | {item['commands']} |")
    lines.append('')

    lines.append(f"### Schema tables ({spec['catalogs']['schema_tables']['count']})")
    lines.append('')
    lines.append('| Table | Columns | File |')
    lines.append('|---|---:|---|')
    for item in spec['catalogs']['schema_tables']['items']:
        lines.append(f"| `{_md_escape(item['table'])}` | {item['columns']} | `{_md_escape(item['file'])}` |")
    lines.append('')

    lines.append('### Example apps')
    lines.append('')
    for ex in spec['catalogs'].get('examples') or []:
        lines.append(f"- `{ex['name']}` (`{ex['path']}`): pages={len(ex['page_files'])}, tables={len(ex['table_files'])}")
        if ex['page_files']:
            lines.append(f"  - pages: {', '.join('`'+p+'`' for p in ex['page_files'])}")
        if ex['table_files']:
            lines.append(f"  - tables: {', '.join('`'+p+'`' for p in ex['table_files'])}")
    lines.append('')

    lines.append('## Examples')
    lines.append('')
    for ex in spec['examples']:
        lines.append(f"### {ex['title']} ({ex['id']})")
        lines.append('')
        lines.append(ex['description'])
        lines.append('')
        lines.append('```yaml')
        lines.append(ex['yaml'].rstrip())
        lines.append('```')
        lines.append('')

    lines.append('## Build / drift workflow')
    lines.append('')
    lines.append('- Regenerate: `python manage.py docs-build`')
    lines.append('- Drift check (CI/test): `python manage.py docs-check` or `tests/qf_docs.py`')
    lines.append('- The generator is offline and deterministic; no CDN or external service is used.')
    lines.append('- When adding a QF primitive/key/type/operator/formatter/expression function, update runtime registries and the curated descriptions in `hms/services/qf_docs.py`, then regenerate.')
    lines.append('')
    return '\n'.join(lines)


def render_html(spec: dict) -> str:
    data_json = json.dumps(spec, ensure_ascii=False, separators=(',', ':'))
    # minimal static HTML with inline search
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>QF DSL Reference</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; line-height: 1.4; color: #1f2937; }}
    header {{ padding: 16px 20px; background: #111827; color: #fff; position: sticky; top: 0; }}
    header h1 {{ margin: 0 0 8px 0; font-size: 20px; }}
    header .meta {{ font-size: 13px; color: #d1d5db; }}
    main {{ padding: 20px; max-width: 1400px; margin: 0 auto; }}
    input[type=search] {{ width: 100%; max-width: 520px; padding: 8px 10px; font-size: 14px; border: 1px solid #9ca3af; border-radius: 6px; }}
    .layout {{ display: grid; grid-template-columns: 280px 1fr; gap: 20px; align-items: start; }}
    nav {{ position: sticky; top: 92px; max-height: calc(100vh - 110px); overflow: auto; border: 1px solid #e5e7eb; padding: 12px; border-radius: 8px; background: #fafafa; }}
    nav a {{ display: block; padding: 3px 0; color: #1d4ed8; text-decoration: none; font-size: 13px; }}
    nav a:hover {{ text-decoration: underline; }}
    section {{ margin-bottom: 28px; }}
    h2 {{ margin-top: 0; border-bottom: 1px solid #e5e7eb; padding-bottom: 6px; }}
    h3 {{ margin-bottom: 8px; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0 16px; }}
    th, td {{ border: 1px solid #e5e7eb; padding: 6px 8px; vertical-align: top; text-align: left; }}
    th {{ background: #f3f4f6; }}
    code {{ background: #f3f4f6; padding: 1px 4px; border-radius: 4px; font-size: 12px; }}
    pre {{ background: #f8fafc; border: 1px solid #e5e7eb; padding: 12px; overflow: auto; border-radius: 6px; }}
    .muted {{ color: #6b7280; }}
    .hidden {{ display: none !important; }}
    .count {{ color: #6b7280; font-weight: normal; font-size: 13px; }}
    @media (max-width: 900px) {{ .layout {{ grid-template-columns: 1fr; }} nav {{ position: static; max-height: none; }} }}
  </style>
</head>
<body>
<header>
  <h1>QF DSL Reference</h1>
  <div class="meta">Generated from runtime registries. Offline, no CDN. Build: <code>python manage.py docs-build</code></div>
  <div style="margin-top:10px;"><input id="q" type="search" placeholder="Search keys, types, operators, functions, examples..." aria-label="Search reference"></div>
</header>
<main class="layout">
  <nav id="nav">
    <strong>Contents</strong>
    <a href="#vocabularies">Vocabularies</a>
    <a href="#key-groups">Key groups</a>
    <a href="#widget-type-keys">Widget type keys</a>
    <a href="#expression-functions">Expression functions</a>
    <a href="#formatters">Formatters</a>
    <a href="#schema">Schema vocabulary</a>
    <a href="#catalogs">Catalogs</a>
    <a href="#examples">Examples</a>
  </nav>
  <div id="content"></div>
</main>
<script>
const SPEC = {data_json};
function esc(s) {{ return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }}
function table(headers, rows) {{
  return '<table><thead><tr>' + headers.map(h=>'<th>'+esc(h)+'</th>').join('') + '</tr></thead><tbody>' +
    rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('') + '</tbody></table>';
}}
function linkId(s) {{ return String(s).toLowerCase().replace(/[^a-z0-9]+/g,'-'); }}
function render() {{
  const q = document.getElementById('q').value.toLowerCase().trim();
  const match = (obj) => !q || JSON.stringify(obj).toLowerCase().includes(q);
  let html = '';
  html += '<section id="vocabularies" data-searchable><h2>Vocabularies</h2>';
  for (const [name, items] of Object.entries(SPEC.vocabularies)) {{
    const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description), '<code>'+esc(it.consumed_by)+'</code>']);
    if (!rows.length) continue;
    html += '<h3 id="vocab-'+esc(linkId(name))+'">'+esc(name)+' <span class="count">('+rows.length+')</span></h3>';
    html += table(['Name','Description','Consumed by'], rows);
  }}
  html += '</section>';
  html += '<section id="key-groups" data-searchable><h2>Key groups</h2>';
  for (const [name, items] of Object.entries(SPEC.key_groups)) {{
    const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>','<code>'+esc(it.type)+'</code>','<code>'+esc(it.default)+'</code>',esc(it.description),'<code>'+esc(it.consumed_by)+'</code>']);
    if (!rows.length) continue;
    html += '<h3 id="keys-'+esc(linkId(name))+'">'+esc(name)+' <span class="count">('+rows.length+')</span></h3>';
    html += table(['Key','Type','Default','Description','Consumed by'], rows);
  }}
  html += '</section>';
  html += '<section id="widget-type-keys" data-searchable><h2>Widget type keys</h2>';
  for (const [name, items] of Object.entries(SPEC.widget_type_keys)) {{
    const rows = items.filter(match).map(it => ['<code>'+esc(it.name)+'</code>','<code>'+esc(it.type)+'</code>','<code>'+esc(it.default)+'</code>',esc(it.description)]);
    if (!rows.length) continue;
    html += '<h3 id="wkeys-'+esc(linkId(name))+'">'+esc(name)+' <span class="count">('+rows.length+')</span></h3>';
    html += table(['Key','Type','Default','Description'], rows);
  }}
  html += '</section>';
  html += '<section id="expression-functions" data-searchable><h2>Expression functions</h2>';
  const fnRows = SPEC.expression_functions.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description)]);
  html += table(['Function','Description'], fnRows);
  html += '</section>';
  html += '<section id="formatters" data-searchable><h2>Formatters</h2>';
  html += table(['Formatter','Description'], SPEC.formatters.filter(match).map(it => ['<code>'+esc(it.name)+'</code>', esc(it.description)]));
  html += '</section>';
  html += '<section id="schema" data-searchable><h2>Schema vocabulary</h2>';
  for (const k of ['type_names','column_keys','table_keys','index_keys','foreign_key_keys']) {{
    const vals = SPEC.schema[k].filter(v => !q || v.toLowerCase().includes(q));
    if (!vals.length) continue;
    html += '<h3>'+esc(k)+'</h3><p>'+vals.map(v=>'<code>'+esc(v)+'</code>').join(' ')+'</p>';
  }}
  html += '</section>';
  html += '<section id="catalogs" data-searchable><h2>Catalogs</h2>';
  const pages = SPEC.catalogs.hms_pages.items.filter(match);
  html += '<h3>HMS pages <span class="count">('+pages.length+')</span></h3>';
  html += table(['File','Key','Name','Status','Views','Queries','Commands'], pages.map(it=>['<code>'+esc(it.file)+'</code>','<code>'+esc(it.key)+'</code>',esc(it.name),'<code>'+esc(it.status)+'</code>',esc(it.views),esc(it.queries),esc(it.commands)]));
  const frags = SPEC.catalogs.shared_fragments.items.filter(match);
  html += '<h3>Shared fragments <span class="count">('+frags.length+')</span></h3>';
  html += table(['File','Definitions','Widgets','Queries','Commands'], frags.map(it=>['<code>'+esc(it.file)+'</code>',esc(it.definitions),esc(it.widgets),esc(it.queries),esc(it.commands)]));
  const tables = SPEC.catalogs.schema_tables.items.filter(match);
  html += '<h3>Schema tables <span class="count">('+tables.length+')</span></h3>';
  html += table(['Table','Columns','File'], tables.map(it=>['<code>'+esc(it.table)+'</code>',esc(it.columns),'<code>'+esc(it.file)+'</code>']));
  html += '<h3>Example apps</h3><ul>';
  for (const ex of (SPEC.catalogs.examples||[]).filter(match)) {{
    html += '<li><code>'+esc(ex.name)+'</code> (<code>'+esc(ex.path)+'</code>) pages='+esc(ex.page_files.length)+' tables='+esc(ex.table_files.length)+'</li>';
  }}
  html += '</ul></section>';
  html += '<section id="examples" data-searchable><h2>Examples</h2>';
  for (const ex of SPEC.examples.filter(match)) {{
    html += '<h3 id="ex-'+esc(ex.id)+'">'+esc(ex.title)+' <span class="count">('+esc(ex.id)+')</span></h3>';
    html += '<p>'+esc(ex.description)+'</p><pre><code>'+esc(ex.yaml)+'</code></pre>';
  }}
  html += '</section>';
  document.getElementById('content').innerHTML = html;
}}
document.getElementById('q').addEventListener('input', render);
render();
</script>
</body>
</html>"""


def build_reference(root: Path | None = None) -> dict:
    """Generate docs/qf-reference.{md,json} and docs/qf-reference/index.html."""
    root = Path(root) if root else ROOT
    spec = collect_spec()
    errors = check_drift(spec)
    if errors:
        raise ValueError('QF docs drift:\n' + '\n'.join(errors))

    md = render_markdown(spec)
    html = render_html(spec)
    json_text = json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=False) + '\n'

    md_path = root / 'docs' / 'qf-reference.md'
    json_path = root / 'docs' / 'qf-reference.json'
    html_path = root / 'docs' / 'qf-reference' / 'index.html'
    html_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)

    md_path.write_text(md, encoding='utf-8')
    json_path.write_text(json_text, encoding='utf-8')
    html_path.write_text(html, encoding='utf-8')
    return {
        'markdown': str(md_path),
        'json': str(json_path),
        'html': str(html_path),
        'errors': errors,
    }


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Build or check QF DSL reference docs')
    parser.add_argument('command', choices=['build', 'check'])
    parser.add_argument('--root', default=str(ROOT))
    args = parser.parse_args(argv)
    root = Path(args.root)
    if args.command == 'check':
        spec = collect_spec()
        # When checking, compare generated output would be nice but spec drift is primary.
        errors = check_drift(spec)
        if errors:
            for err in errors:
                print(f'ERROR: {err}')
            return 1
        print('QF docs: OK (no drift)')
        return 0
    result = build_reference(root)
    print(f"Wrote {result['markdown']}")
    print(f"Wrote {result['json']}")
    print(f"Wrote {result['html']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
