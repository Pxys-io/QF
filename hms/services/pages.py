"""Qrokflow page, tab, view and action engine."""
from __future__ import annotations

import os
from urllib.parse import urlencode

import yaml
from markupsafe import Markup

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
from flask import has_request_context, request, session, url_for

from hms.services.qf_queries import QUERIES, QueryError, run_query
from hms.capabilities.registry import COMMANDS, WorkflowError, run_command
from hms.services.qf_language import (
    QFLanguageError, LibraryDefinitions, WIDGET_TYPES, _format_value,
    _lookup, apply_catalog_options, build_details, load_library_definitions,
    resolve_document, run_command_spec, run_query_spec, safe_eval,
)
from hms.services.qf_permissions import (
    enforce_payload, filter_view, item_permitted,
)
try:
    from hms.services import qf_reporting  # noqa: F401
except Exception:
    qf_reporting = None

from hms.extensions import db
from hms.utils import has_permission

_DEFAULT_PAGE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'pages',
    'definitions',
)
PAGE_DIRS = [
    part for part in os.environ.get('QF_PAGES_DIR', '').replace(
        os.pathsep, ',').split(',') if part.strip()
] or [_DEFAULT_PAGE_DIR]
PAGE_DIR = PAGE_DIRS[0]


def _merged_library() -> LibraryDefinitions:
    definitions = {}
    widgets = {}
    for directory in PAGE_DIRS:
        library = load_library_definitions(directory)
        definitions.update(library)
        widgets.update(getattr(library, 'widgets', None) or {})
    return LibraryDefinitions(definitions, widgets)

VIEW_TYPES = {
    'dashboard', 'list', 'detail', 'timeline', 'board', 'report', 'custom',
    'workflow', 'form', 'related', 'print', 'board', 'widget', 'chart',
    'thread', 'page_index', 'patient_chart', 'grouped',
}


class PageError(Exception):
    """A Qrokflow page definition or lookup is invalid."""


def _cache_key(name: str, params: dict, actor) -> str:
    import hashlib, json
    actor_id = getattr(actor, 'id', None)
    raw = json.dumps({'q': name, 'p': params or {}, 'a': actor_id}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _run_query_spec_cached(name: str, spec: dict, context: dict, params: dict):
    cache = spec.get('cache')
    if not isinstance(cache, dict) or not cache.get('ttl_seconds'):
        return run_query_spec(spec, context, params)
    ttl = int(cache.get('ttl_seconds') or 0)
    if ttl <= 0:
        return run_query_spec(spec, context, params)
    try:
        from hms.services.qf_models import get_model
        Cache = get_model('QfReportCache')
        if Cache is None:
            return run_query_spec(spec, context, params)
        key = _cache_key(name, params or {}, (context or {}).get('actor'))
        now = __import__('datetime').datetime.utcnow()
        row = Cache.query.filter_by(cache_key=key).first()
        if row and row.expires_at and row.expires_at > now and row.payload is not None:
            return row.payload
        result = run_query_spec(spec, context, params)
        if row is None:
            row = Cache(cache_key=key, query_name=name, params_hash=key[:128],
                        payload=result, created_at=now,
                        expires_at=now + __import__('datetime').timedelta(seconds=ttl))
            db.session.add(row)
        else:
            row.payload = result
            row.created_at = now
            row.expires_at = now + __import__('datetime').timedelta(seconds=ttl)
            row.query_name = name
        try:
            db.session.flush()
        except Exception:
            db.session.rollback()
        return result
    except Exception:
        return run_query_spec(spec, context, params)


def _register_document_runtime(data: dict) -> None:
    """Register QF-native queries and commands declared by a page."""
    for name, spec in (data.get('queries') or {}).items():
        def _query(context, params, _spec=spec, _name=name):
            return _run_query_spec_cached(_name, _spec, context, params)
        QUERIES[name] = _query
    for name, spec in (data.get('commands') or {}).items():
        def _command(context, payload, _spec=spec):
            return run_command_spec(_spec, context, payload)
        COMMANDS[name] = _command


def load_page_file(path: str) -> dict:
    with open(path, encoding='utf-8') as handle:
        data = yaml.load(handle, Loader=_YAML_LOADER) or {}
    library = _merged_library()
    data = resolve_document(data, library)
    _register_document_runtime(data)
    validate_page(data)
    return data


def page_files() -> list[str]:
    files = []
    for directory in PAGE_DIRS:
        if not os.path.isdir(directory):
            continue
        files.extend(os.path.join(directory, name)
                     for name in os.listdir(directory)
                     if name.endswith(('.yaml', '.yml'))
                     and not name.startswith('_'))
    return sorted(files)


def global_runtime_files() -> list[str]:
    """Shared ``_*.yaml`` files that may declare global queries/commands."""
    files = []
    for directory in PAGE_DIRS:
        if not os.path.isdir(directory):
            continue
        files.extend(os.path.join(directory, name)
                     for name in os.listdir(directory)
                     if name.endswith(('.yaml', '.yml'))
                     and name.startswith('_'))
    return sorted(files)


def register_page_runtime() -> list[dict]:
    """Register QF-native queries and commands on every application start.

    This is deliberately independent of the database: a fresh database has no
    synced page rows yet, but its definitions must still be executable.
    """
    library = _merged_library()
    # Global queries/commands live in shared ``_*.yaml`` files. Register them
    # first so a page can reuse a global spec without declaring it twice.
    for path in global_runtime_files():
        with open(path, encoding='utf-8') as handle:
            shared = yaml.load(handle, Loader=_YAML_LOADER) or {}
        if shared.get('queries') or shared.get('commands'):
            _register_document_runtime(shared)
    documents = []
    for path in page_files():
        with open(path, encoding='utf-8') as handle:
            raw = yaml.load(handle, Loader=_YAML_LOADER) or {}
        documents.append(resolve_document(raw, library))
    for document in documents:
        _register_document_runtime(document)
    for document in documents:
        validate_page(document)
    return documents


# ---------------------------------------------------------------------------
# Declarative page widgets: validation and runtime resolution
# ---------------------------------------------------------------------------

def _declared_page_queries() -> set:
    """Query names declared in any page/shared YAML under ``PAGE_DIRS``.

    Used only when a widget references a query not yet in the live registry so
    loading one page does not fail merely because its widget (or a shared
    widget) uses a query declared in another page or global file.
    """
    names = set()
    for directory in PAGE_DIRS:
        if not os.path.isdir(directory):
            continue
        try:
            entries = os.listdir(directory)
        except OSError:
            continue
        for entry in entries:
            if not entry.endswith(('.yaml', '.yml')):
                continue
            try:
                with open(os.path.join(directory, entry), encoding='utf-8') as handle:
                    document = yaml.load(handle, Loader=_YAML_LOADER) or {}
            except Exception:
                continue
            if isinstance(document, dict) and isinstance(document.get('queries'), dict):
                names.update(str(name) for name in document['queries'])
    return names


def _validate_widget_col(label: str, col) -> None:
    if isinstance(col, bool) or not isinstance(col, int) or not 1 <= col <= 12:
        raise PageError(
            f'{label} has invalid col {col!r}; col must be an integer from 1 to 12.')


def _validate_widget_mapping(label: str, widget, known_queries) -> None:
    if not isinstance(widget, dict):
        raise PageError(f'{label} must be a mapping.')
    widget_type = widget.get('type')
    if not widget_type or widget_type not in WIDGET_TYPES:
        raise PageError(
            f'{label} has unsupported widget type {widget_type!r}. '
            f'Expected one of {", ".join(WIDGET_TYPES)}.')
    if 'col' in widget:
        _validate_widget_col(label, widget.get('col'))
    permission = widget.get('permission')
    if permission is not None and not isinstance(permission, (str, list, dict)):
        raise PageError(f'{label} has an invalid permission value.')
    params = widget.get('params')
    if params is not None and not isinstance(params, dict):
        raise PageError(f'{label} params must be a mapping.')
    link = widget.get('link')
    if link is not None and not isinstance(link, (dict, str)):
        raise PageError(f'{label} link must be a page key or mapping.')
    if widget.get('url') is not None and not isinstance(widget.get('url'), str):
        raise PageError(f'{label} url must be a string.')
    for text_key in ('title', 'subtitle', 'description', 'icon', 'variant',
                     'empty'):
        if widget.get(text_key) is not None and not isinstance(widget.get(text_key), str):
            raise PageError(f'{label} {text_key} must be a string.')

    query_name = widget.get('query')
    if widget_type in ('metric', 'list', 'chart', 'detail') and not query_name:
        raise PageError(f'{label} of type {widget_type!r} needs a query.')
    if query_name is not None:
        if not isinstance(query_name, str) or not query_name:
            raise PageError(f'{label} query must be a non-empty string.')
        if (known_queries is not None and query_name not in known_queries
                and query_name not in _declared_page_queries()):
            raise PageError(f'{label} references unknown query {query_name!r}.')

    if widget_type == 'metric':
        if widget.get('value') is not None and not isinstance(widget.get('value'), str):
            raise PageError(f'{label} value must be a field path string.')
        if widget.get('expr') is not None and not isinstance(widget.get('expr'), str):
            raise PageError(f'{label} expr must be a string expression.')
        if widget.get('format') is not None and not isinstance(widget.get('format'), str):
            raise PageError(f'{label} format must be a string.')
    elif widget_type == 'list':
        limit = widget.get('limit')
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                raise PageError(f'{label} has invalid limit {limit!r}; expected a positive integer.')
        columns = widget.get('columns')
        if columns is not None:
            if not isinstance(columns, list):
                raise PageError(f'{label} columns must be a list.')
            for column in columns:
                if isinstance(column, str):
                    if not column:
                        raise PageError(f'{label} has an empty column key.')
                elif isinstance(column, dict):
                    if not column.get('key') and not column.get('field'):
                        raise PageError(f'{label} column mapping needs a key.')
                else:
                    raise PageError(f'{label} columns must be strings or mappings.')
    elif widget_type == 'detail':
        fields = widget.get('fields')
        if fields is not None:
            if not isinstance(fields, list):
                raise PageError(f'{label} fields must be a list.')
            for field in fields:
                if isinstance(field, str):
                    if not field:
                        raise PageError(f'{label} has an empty field key.')
                elif isinstance(field, dict):
                    if not field.get('field') and not field.get('key'):
                        raise PageError(f'{label} field mapping needs a field.')
                else:
                    raise PageError(f'{label} fields must be strings or mappings.')
    elif widget_type == 'quick_actions':
        actions = widget.get('actions')
        if actions is None:
            raise PageError(f'{label} of type {widget_type!r} needs an actions list.')
        if not isinstance(actions, list):
            raise PageError(f'{label} actions must be a list.')
        for action in actions:
            if not isinstance(action, dict):
                raise PageError(f'{label} actions must be mappings.')
    elif widget_type == 'custom':
        key = widget.get('key')
        if not key:
            raise PageError(f'{label} of type {widget_type!r} needs a key.')
        if not isinstance(key, str):
            raise PageError(f'{label} key must be a string.')


def _validate_widget_ref(ref, label: str, definitions: dict,
                         known_queries) -> None:
    if isinstance(ref, str):
        if not ref or ref not in definitions:
            raise PageError(f'{label} references unknown widget {ref!r}.')
        _validate_widget_mapping(label, definitions.get(ref), known_queries)
        return
    if isinstance(ref, dict):
        if 'widget' in ref:
            name = ref.get('widget')
            if not isinstance(name, str) or not name:
                raise PageError(f'{label} has an invalid widget reference.')
            if name not in definitions:
                raise PageError(f'{label} references unknown widget {name!r}.')
            base = definitions.get(name)
            if not isinstance(base, dict):
                raise PageError(f'Widget {name!r} must be a mapping.')
            merged = dict(base)
            for override_key, value in ref.items():
                if override_key == 'widget':
                    continue
                if override_key == 'params':
                    if not isinstance(value, dict):
                        raise PageError(f'{label} params override must be a mapping.')
                    params = dict(merged.get('params') or {})
                    params.update(value)
                    merged['params'] = params
                else:
                    merged[override_key] = value
            _validate_widget_mapping(label, merged, known_queries)
            return
        if 'type' in ref:
            _validate_widget_mapping(label, ref, known_queries)
            return
        raise PageError(
            f'{label} must reference a widget (widget: name) or declare a type.')
    raise PageError(f'{label} must be a widget name or mapping.')


def _resolve_widget_params(mapping, params: dict) -> dict:
    resolved = {}
    for key, source in (mapping or {}).items():
        if isinstance(source, str) and source.startswith('$'):
            resolved[key] = (params or {}).get(source[1:])
        elif isinstance(source, str) and source.startswith('='):
            resolved[key] = source[1:]
        else:
            resolved[key] = source
    return resolved


def _markup_url(url):
    """Sanitise a widget URL and mark it safe for an href attribute.

    Only http(s) and root-relative URLs are allowed (no javascript:/data: and
    no quote/angle characters).  Marking the checked URL safe keeps query
    ampersands readable in the rendered HTML just like ``url_for`` output.
    """
    if not isinstance(url, str):
        return None
    value = url.strip()
    if not value or value == '#':
        return None
    lowered = value.lower()
    if lowered.startswith(('javascript:', 'data:', 'vbscript:')):
        return None
    if any(character in value for character in ('"', "'", '<', '>', '\n', '\r', '\t')):
        return None
    if not (value.startswith('/') or value.startswith('http://')
            or value.startswith('https://')):
        if ':' in value.split('/')[0]:
            return None
    return Markup(value)


def _safe_widget_link(item: dict, params: dict) -> str | None:
    if not isinstance(item, dict):
        return None
    try:
        url = _link(item, params)
    except Exception:
        return None
    return _markup_url(url)


def _widget_url(definition: dict, params: dict) -> str | None:
    if definition.get('url'):
        return _markup_url(str(definition['url']))
    link = definition.get('link')
    if isinstance(link, str) and link:
        # Shorthand: ``link: page.key`` links the whole widget to that page.
        return _safe_widget_link({'page': link}, params)
    if isinstance(link, dict):
        return _safe_widget_link(link, params)
    return None


def _widget_definitions(page_def: dict) -> dict:
    if not isinstance(page_def, dict):
        return {}
    widgets = page_def.get('widgets')
    if isinstance(widgets, dict):
        return widgets
    # Be forgiving when callers pass just the named widget mapping.
    if page_def and all(isinstance(value, dict) for value in page_def.values()):
        if any(value.get('type') in WIDGET_TYPES for value in page_def.values()):
            return page_def
    return {}


def _resolve_widget_ref(ref, definitions: dict):
    if isinstance(ref, str):
        definition = definitions.get(ref)
        if isinstance(definition, dict):
            return ref, dict(definition)
        return None, None
    if isinstance(ref, dict):
        if 'widget' in ref:
            name = ref.get('widget')
            definition = definitions.get(name) if isinstance(name, str) else None
            if not isinstance(definition, dict):
                return None, None
            merged = dict(definition)
            for key, value in ref.items():
                if key == 'widget':
                    continue
                if key == 'params':
                    if isinstance(value, dict):
                        params = dict(merged.get('params') or {})
                        params.update(value)
                        merged['params'] = params
                else:
                    merged[key] = value
            return name, merged
        if 'type' in ref:
            return ref.get('name'), dict(ref)
    return None, None


def _widget_label(key: str) -> str:
    return str(key).replace('_', ' ').title()


def _build_metric_widget(widget: dict, definition: dict, query_context: dict,
                         widget_params: dict, query_result) -> None:
    result = query_result
    value = None
    if definition.get('expr'):
        rows = result if isinstance(result, list) else []
        if isinstance(result, dict):
            data = result
        else:
            data = {'rows': rows, 'count': len(rows)}
        value = safe_eval(definition.get('expr'), {
            'record': result, 'data': data, 'params': widget_params,
        })
    elif definition.get('value'):
        path = definition.get('value')
        target = result
        if isinstance(result, list):
            target = result[0] if result and isinstance(result[0], dict) else None
        if isinstance(target, dict):
            value = (_lookup(target, path) if '.' in str(path)
                     else target.get(path))
        elif target is not None:
            value = getattr(target, str(path), None)
    elif isinstance(result, dict):
        if 'value' in result:
            value = result.get('value')
        else:
            numeric = None
            fallback = None
            for item in result.values():
                if isinstance(item, bool):
                    continue
                if isinstance(item, (int, float)) or item.__class__.__name__ == 'Decimal':
                    numeric = item
                    break
                if fallback is None and item is not None and not isinstance(
                        item, (dict, list, tuple, set)):
                    fallback = item
            value = numeric if numeric is not None else fallback
    elif isinstance(result, list):
        value = len(result)
    elif result is not None:
        value = result

    widget['value'] = value
    if value is None or value == '':
        widget['empty'] = True
        widget['display'] = definition.get('empty') or '—'
    else:
        widget['display'] = _format_value(
            value, definition.get('format'), definition, query_context)


def _build_list_widget(widget: dict, definition: dict, query_context: dict,
                       actor, query_result) -> None:
    raw = query_result
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict) and isinstance(raw.get('rows'), list):
        rows = raw.get('rows')
    else:
        rows = []
    source_rows = []
    for row in rows:
        if isinstance(row, dict):
            source_rows.append(row)
        else:
            source_rows.append({'value': row})
    limit = definition.get('limit', 5)
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 5
    if limit > 0:
        source_rows = source_rows[:limit]

    columns_spec = definition.get('columns')
    if not columns_spec and source_rows:
        first = source_rows[0]
        derived = []
        for key, value in first.items():
            if str(key).startswith('_'):
                continue
            if isinstance(value, (dict, list, tuple, set)):
                continue
            derived.append(str(key))
            if len(derived) >= 6:
                break
        columns_spec = derived
    columns = []
    for column in columns_spec or []:
        if isinstance(column, str):
            columns.append({'key': column, 'label': _widget_label(column),
                            'format': None})
        elif isinstance(column, dict):
            key = column.get('key') or column.get('field')
            if not key:
                continue
            columns.append({
                'key': key,
                'label': column.get('label') or _widget_label(key),
                'format': column.get('format'),
            })

    row_page = definition.get('row_page')
    row_tab = definition.get('row_tab')
    row_param = definition.get('row_param') or 'id'
    row_key = definition.get('row_key') or 'id'
    rendered_rows = []
    for row in source_rows:
        row_url = None
        if row_page and has_request_context():
            value = (_lookup(row, row_key) if isinstance(row_key, str) and '.' in row_key
                     else row.get(row_key))
            if value is not None:
                try:
                    args = {row_param: value}
                    if row_tab:
                        row_url = url_for('pages.tab', key=row_page,
                                          tab_key=row_tab, **args)
                    else:
                        row_url = url_for('pages.page', key=row_page, **args)
                except Exception:
                    row_url = None
            row_url = _markup_url(row_url)
        if row_url is None and isinstance(row.get('_url'), str) and row.get('_url') != '#':
            row_url = _markup_url(row.get('_url'))
        cells = []
        entry = {}
        for column in columns:
            key = column.get('key')
            value = (_lookup(row, key) if isinstance(key, str) and '.' in key
                     else row.get(key))
            formatted = _format_value(value, column.get('format'), column,
                                      query_context)
            if formatted is None:
                formatted = ''
            cells.append(formatted)
            entry[key] = formatted
        entry['cells'] = cells
        if row_url:
            entry['_url'] = row_url
        rendered_rows.append(entry)

    widget['columns'] = columns
    widget['rows'] = rendered_rows
    widget['empty'] = definition.get('empty') or 'No data.'
    widget['_url'] = _widget_url(definition, widget.get('params') or {})


def _build_chart_widget(widget: dict, definition: dict, query_result) -> None:
    raw = query_result
    series = []
    palette = ['#0d6efd', '#198754', '#fd7e14', '#dc3545', '#6f42c1', '#20c997']
    if isinstance(raw, dict) and isinstance(raw.get('series'), list):
        for index, item in enumerate(raw.get('series') or []):
            if not isinstance(item, dict):
                continue
            points_raw = item.get('points') if isinstance(item.get('points'), list) else []
            points = []
            for point in points_raw:
                if isinstance(point, dict):
                    points.append({'x': point.get('x'), 'y': point.get('y')})
                elif isinstance(point, (list, tuple)) and len(point) >= 2:
                    points.append({'x': point[0], 'y': point[1]})
                else:
                    points.append({'x': index, 'y': point})
            series.append({
                'label': item.get('label') or definition.get('title') or widget.get('name') or 'Series',
                'points': points,
                'unit': item.get('unit') or '',
                'color': item.get('color') or palette[index % len(palette)],
            })
    else:
        rows = raw if isinstance(raw, list) else (
            raw.get('rows') if isinstance(raw, dict) and isinstance(raw.get('rows'), list) else [])
        points = []
        color = definition.get('color')
        x_field = definition.get('x') or 'x'
        y_field = definition.get('y') or 'y'
        for row in rows:
            if not isinstance(row, dict):
                continue
            has_x = x_field in row or 'x' in row
            has_y = y_field in row or 'y' in row
            if not (has_x or has_y):
                continue
            x_value = row.get(x_field) if x_field in row else row.get('x')
            y_value = row.get(y_field) if y_field in row else row.get('y')
            points.append({'x': x_value, 'y': y_value})
            if not color and row.get('color'):
                color = row.get('color')
        if points:
            series.append({
                'label': definition.get('title') or widget.get('name') or 'Series',
                'points': points,
                'unit': definition.get('unit') or '',
                'color': color or palette[0],
            })
    widget['series'] = series if any(item['points'] for item in series) else []
    widget['chart_type'] = definition.get('chart_type') or 'line'
    widget['empty'] = definition.get('empty') or 'No chart data.'


def _build_detail_widget(widget: dict, definition: dict, query_context: dict,
                         query_result) -> None:
    raw = query_result
    if isinstance(raw, list):
        record = raw[0] if raw and isinstance(raw[0], dict) else None
    elif isinstance(raw, dict):
        record = raw
    else:
        record = None
    if not record:
        widget['record'] = {}
        widget['fields'] = []
        widget['empty'] = definition.get('empty') or 'No record.'
        return
    fields_spec = definition.get('fields')
    if not fields_spec:
        derived = []
        for key, value in record.items():
            if str(key).startswith('_') or isinstance(value, (dict, list, tuple, set)):
                continue
            derived.append({'field': key, 'label': _widget_label(key)})
            if len(derived) >= 6:
                break
        fields_spec = derived
    resolved = []
    for field in fields_spec or []:
        if isinstance(field, str):
            field = {'field': field}
        if not isinstance(field, dict):
            continue
        field_key = field.get('field') or field.get('key')
        if not field_key:
            continue
        value = (_lookup(record, field_key)
                 if isinstance(field_key, str) and '.' in field_key
                 else record.get(field_key))
        formatted = _format_value(value, field.get('format'), field, query_context)
        if formatted is None or formatted == '':
            formatted = '—'
        resolved.append({
            'label': field.get('label') or _widget_label(field_key),
            'field': field_key,
            'value': formatted,
        })
    widget['record'] = record
    widget['fields'] = resolved
    widget['empty'] = definition.get('empty') or 'No record.'


def _build_quick_actions(widget: dict, definition: dict, actor,
                         params: dict) -> bool:
    resolved = []
    for action in definition.get('actions') or []:
        if not isinstance(action, dict):
            continue
        if not _permitted(action, actor):
            continue
        if not action.get('label'):
            continue
        url = _safe_widget_link(action, params)
        if not url:
            continue
        resolved.append({
            'label': str(action.get('label')),
            'icon': action.get('icon') or '',
            'url': url,
            'variant': action.get('variant') or definition.get('variant')
            or 'outline-primary',
        })
    if not resolved:
        return False
    widget['actions'] = resolved
    return True


def _build_custom_widget(widget: dict, definition: dict, query_context: dict,
                         widget_params: dict) -> bool:
    key = definition.get('key')
    from hms.services.qf_models import get_model
    Widget = get_model('QrokflowWidget')
    record = None
    if Widget is not None and key:
        try:
            record = Widget.query.filter_by(key=str(key), status='published').first()
        except Exception:
            record = None
    if record is None:
        widget['missing'] = True
        widget['empty'] = definition.get('empty') or 'Widget unavailable.'
        return True
    payload = None
    if definition.get('query'):
        payload = run_query(definition['query'], query_context, widget_params)
    from hms.widgets import prepare_custom_widget
    widget['custom'] = prepare_custom_widget(record, data=payload,
                                             params=widget_params)
    return True


def resolve_widgets(page_def: dict, widget_refs, actor, context: dict,
                    params: dict) -> list[dict]:
    """Resolve declarative widget references into template view-models.

    Permission-denied widgets and unauthorized quick actions are omitted so
    no dead controls are ever rendered. Query/language failures degrade into
    an ``error`` view-model instead of raising a 500.
    """
    definitions = _widget_definitions(page_def)
    if widget_refs is None:
        return []
    if isinstance(widget_refs, (str, dict)):
        refs = [widget_refs]
    elif isinstance(widget_refs, list):
        refs = widget_refs
    else:
        return []
    params = params or {}
    context = context if isinstance(context, dict) else {}
    if 'session' in context:
        session_value = context.get('session')
    else:
        try:
            session_value = session if has_request_context() else {}
        except Exception:
            session_value = {}
    query_context = dict(context)
    query_context.update({'actor': actor, 'session': session_value})

    resolved = []
    index = 0
    for ref in refs:
        index += 1
        name, definition = _resolve_widget_ref(ref, definitions)
        if not isinstance(definition, dict):
            continue
        if not _permitted(definition, actor):
            continue
        widget_type = definition.get('type')
        if widget_type not in WIDGET_TYPES:
            continue
        widget_params = _resolve_widget_params(definition.get('params'), params)
        col = definition.get('col', 4)
        if isinstance(col, bool) or not isinstance(col, int) or not 1 <= col <= 12:
            col = 4
        widget = {
            'name': name or definition.get('title') or f'widget-{index}',
            'uid': f'w{index}',
            'type': widget_type,
            'title': definition.get('title') or '',
            'subtitle': definition.get('subtitle') or definition.get('description') or '',
            'icon': definition.get('icon') or '',
            'col': col,
            'variant': definition.get('variant') or 'primary',
            'params': widget_params,
            'empty': definition.get('empty') or '',
            '_url': _widget_url(definition, params),
        }
        if widget_type == 'quick_actions':
            try:
                keep = _build_quick_actions(widget, definition, actor, params)
            except (QueryError, QFLanguageError, WorkflowError) as exc:
                widget['error'] = str(exc) or 'Unable to load actions.'
                keep = True
            if not keep:
                continue
            resolved.append(widget)
            continue
        if widget_type == 'custom':
            try:
                keep = _build_custom_widget(widget, definition, query_context,
                                            widget_params)
            except (QueryError, QFLanguageError, WorkflowError) as exc:
                widget['error'] = str(exc) or 'Unable to load custom widget.'
                keep = True
            except Exception as exc:
                widget['error'] = str(exc) or 'Unable to load custom widget.'
                keep = True
            if not keep:
                continue
            resolved.append(widget)
            continue

        query_name = definition.get('query')
        try:
            query_result = run_query(query_name, query_context, widget_params)
        except (QueryError, QFLanguageError, WorkflowError) as exc:
            widget['error'] = str(exc) or 'Unable to load widget data.'
            resolved.append(widget)
            continue
        try:
            if widget_type == 'metric':
                _build_metric_widget(widget, definition, query_context,
                                     widget_params, query_result)
            elif widget_type == 'list':
                _build_list_widget(widget, definition, query_context, actor,
                                   query_result)
            elif widget_type == 'chart':
                _build_chart_widget(widget, definition, query_result)
            elif widget_type == 'detail':
                _build_detail_widget(widget, definition, query_context,
                                     query_result)
        except (QueryError, QFLanguageError, WorkflowError) as exc:
            widget['error'] = str(exc) or 'Unable to load widget data.'
        resolved.append(widget)
    return resolved


def validate_page(data: dict, extra_queries=None,
                  extra_commands=None) -> None:
    for field in ('key', 'name', 'version', 'page', 'views'):
        if field not in data:
            raise PageError(f'Page definition is missing {field!r}.')
    page = data['page']
    if not isinstance(page, dict) or not isinstance(page.get('tabs'), list):
        raise PageError('Page definition needs a page.tabs list.')
    known_queries = set(QUERIES) | set(extra_queries or ())
    if isinstance(data.get('queries'), dict):
        known_queries |= set(data['queries'])
    known_commands = set(COMMANDS) | set(extra_commands or ())
    actions = data.get('actions') or {}
    views = data.get('views') or {}
    if not isinstance(views, dict):
        raise PageError('Page views must be a map.')
    if not isinstance(actions, dict):
        raise PageError('Page actions must be a map.')
    widgets = data.get('widgets')
    if widgets is None:
        widgets = {}
    if not isinstance(widgets, dict):
        raise PageError('Page widgets must be a map.')
    for widget_name, widget_def in widgets.items():
        if not isinstance(widget_name, str) or not widget_name:
            raise PageError('Widget names must be non-empty strings.')
        _validate_widget_mapping(f'Widget {widget_name!r}', widget_def,
                                 known_queries)
    for key, action in actions.items():
        command = action.get('command')
        if command and command not in known_commands and not action.get('command_spec'):
            raise PageError(f'Action {key!r} references unknown command {command!r}.')
        if action.get('command_spec') and not action.get('command'):
            action['command'] = f'@{key}'
    exports = data.get('exports') or {}
    if not isinstance(exports, dict):
        raise PageError('Page exports must be a map.')
    for key, export in exports.items():
        query_name = export.get('query')
        if not query_name or query_name not in known_queries:
            raise PageError(f'Export {key!r} references unknown query {query_name!r}.')
    tab_keys = set()
    for tab in page['tabs']:
        key = tab.get('key')
        if not key or key in tab_keys:
            raise PageError('Every tab needs a unique key.')
        tab_keys.add(key)
        if tab.get('view') not in views:
            raise PageError(f'Tab {key!r} references an unknown view.')
        for sub in tab.get('subtabs') or []:
            if sub.get('view') not in views:
                raise PageError(f'Subtab {sub.get("key")!r} references an unknown view.')
    for key, view in views.items():
        view_type = view.get('type', 'detail')
        if view_type not in VIEW_TYPES:
            raise PageError(f'View {key!r} has unsupported type {view_type!r}.')
        query_name = view.get('query')
        if query_name and query_name not in known_queries:
            raise PageError(f'View {key!r} references unknown query {query_name!r}.')
        action_name = view.get('action')
        if action_name and action_name not in actions:
            raise PageError(f'View {key!r} references unknown action {action_name!r}.')
        start_action = view.get('start_action')
        if start_action and start_action not in actions:
            raise PageError(f'View {key!r} references unknown action {start_action!r}.')
        if view_type == 'form' and not action_name:
            raise PageError(f'Form view {key!r} needs an action.')
        view_widgets = view.get('widgets')
        if view_widgets is not None:
            if not isinstance(view_widgets, list):
                raise PageError(f'View {key!r} widgets must be a list.')
            for widget_index, widget_ref in enumerate(view_widgets):
                _validate_widget_ref(
                    widget_ref,
                    f'View {key!r} widget {widget_index + 1}',
                    widgets, known_queries)
        if view.get('widget') is not None:
            _validate_widget_ref(view.get('widget'), f'View {key!r} widget',
                                 widgets, known_queries)
    header_refs = (page.get('header_widgets')
                   if page.get('header_widgets') is not None
                   else page.get('header_widget'))
    if header_refs is not None:
        if isinstance(header_refs, list):
            for index, widget_ref in enumerate(header_refs):
                _validate_widget_ref(
                    widget_ref, f'Page header widget {index + 1}',
                    widgets, known_queries)
        else:
            _validate_widget_ref(header_refs, 'Page header widget',
                                 widgets, known_queries)


def sync_pages(actor_id: int | None = None):
    from hms.services.qf_models import get_model
    QrokflowPage = get_model('QrokflowPage')
    pages = []
    for data in register_page_runtime():
        page = QrokflowPage.query.filter_by(key=data['key'], version=int(data['version'])).first()
        if page is None:
            page = QrokflowPage(key=data['key'], version=int(data['version']),
                                created_by=actor_id)
            db.session.add(page)
        page.name = data['name']
        page.description = data.get('description')
        page.status = data.get('status', 'published')
        page.definition = data
        pages.append(page)
    db.session.flush()
    return pages


def published_page(key: str):
    from hms.services.qf_models import get_model
    QrokflowPage = get_model('QrokflowPage')
    if QrokflowPage is None:
        return None
    return (QrokflowPage.query
            .filter_by(key=key, status='published')
            .order_by(QrokflowPage.version.desc())
            .first())


def _permitted(item: dict, actor) -> bool:
    return item_permitted(item, actor)


def _link(item: dict, params: dict) -> str | None:
    """Build a Qrokflow or Flask link from a declarative action/tab entry."""
    if not has_request_context():
        return None
    if item.get('url'):
        return str(item['url'])
    page_key = item.get('page') or item.get('target_page')
    endpoint = item.get('endpoint') or item.get('target_endpoint')
    values = {}
    for key, source in (item.get('params') or {}).items():
        if isinstance(source, str) and source.startswith('$'):
            values[key] = params.get(source[1:])
        elif isinstance(source, str) and source.startswith('='):
            values[key] = source[1:]
        else:
            values[key] = source
    if page_key:
        if item.get('tab'):
            return url_for('pages.tab', key=page_key, tab_key=item['tab'], **values)
        return url_for('pages.page', key=page_key, **values)
    if endpoint:
        return url_for(endpoint, **values)
    return None



def _resolve_link(link, row: dict, params: dict) -> str | None:
    """Resolve a declarative drill-down link against a row/current params."""
    if not link:
        return None
    if isinstance(link, str):
        return link
    if not isinstance(link, dict):
        return None
    if link.get('url'):
        return link['url']
    page = link.get('page')
    if not page:
        return None
    values = {}
    for key, source in (link.get('params') or {}).items():
        if isinstance(source, str) and source.startswith('$'):
            name = source[1:]
            if isinstance(row, dict) and name in row and row[name] not in (None, ''):
                values[key] = row[name]
            elif params.get(name) not in (None, ''):
                values[key] = params.get(name)
        elif isinstance(source, str) and source.startswith('='):
            values[key] = source[1:]
        else:
            values[key] = source
    for name in (link.get('preserve') or []):
        if name in params and params[name] not in (None, '') and name not in values:
            values[name] = params[name]
    if not has_request_context():
        return None
    if link.get('tab'):
        if link.get('subtab'):
            return url_for('pages.subtab', key=page, tab_key=link['tab'], subtab_key=link['subtab'], **values)
        return url_for('pages.tab', key=page, tab_key=link['tab'], **values)
    return url_for('pages.page', key=page, **values)


def _normalize_report_view(view: dict, view_data, params: dict) -> None:
    """Normalize report sections: resolve drill-down links, compute totals."""
    sections = view.get('sections') or []
    if not isinstance(sections, list):
        sections = []
    data = view_data if isinstance(view_data, dict) else {}
    if not sections:
        metrics = view.get('metrics') or []
        if metrics:
            sections.append({'type': 'metrics', 'metrics': metrics})
        if isinstance(data, dict):
            for key, rows in data.items():
                if key == 'previous':
                    continue
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    sections.append({'type': 'table', 'title': key.replace('_', ' ').title(),
                                     'key': key, 'rows_key': key})
        view['sections'] = sections
    for section in sections:
        if not isinstance(section, dict):
            continue
        stype = section.get('type', 'table')
        if stype == 'table':
            rows = section.get('rows')
            if rows is None and isinstance(data, dict):
                rows = data.get(section.get('rows_key') or section.get('key') or 'rows', [])
            if not isinstance(rows, list):
                rows = []
            section['rows'] = rows
            cols = section.get('columns') or []
            if not cols and rows and isinstance(rows[0], dict):
                cols = [{'key': k, 'label': k.replace('_', ' ').title()}
                        for k in rows[0].keys() if not str(k).startswith('_')]
                section['columns'] = cols
            norm_cols = []
            for col in cols:
                if isinstance(col, str):
                    col = {'key': col, 'label': col.replace('_', ' ').title()}
                if isinstance(col, dict):
                    norm_cols.append(dict(col))
            section['columns'] = norm_cols
            for row in rows:
                if not isinstance(row, dict):
                    continue
                for col in norm_cols:
                    link = col.get('link') or col.get('drill_down')
                    if isinstance(link, dict) and link.get('page'):
                        href = _resolve_link(link, row, params)
                        if href:
                            row.setdefault('_links', {})[col['key']] = href
                row_link = section.get('drill_down') or section.get('row_link')
                if isinstance(row_link, dict) and row_link.get('page'):
                    href = _resolve_link(row_link, row, params)
                    if href:
                        row['_row_url'] = href
            totals_spec = section.get('totals')
            if isinstance(totals_spec, list):
                totals = {}
                for tkey in totals_spec:
                    total = 0.0
                    seen = False
                    for row in rows:
                        if isinstance(row, dict) and row.get(tkey) not in (None, ''):
                            try:
                                total += float(row.get(tkey) or 0)
                                seen = True
                            except Exception:
                                pass
                    totals[tkey] = round(total, 2) if seen else ''
                section['totals'] = totals
        elif stype == 'chart':
            rows = section.get('rows')
            if rows is None and isinstance(data, dict):
                rows = data.get(section.get('rows_key') or section.get('key') or 'rows', [])
            section['rows'] = rows if isinstance(rows, list) else []

def _normalise_rows(view: dict, view_data, params: dict, actor=None, action_permissions=None) -> None:
    """Add declarative row links to list results."""
    if not view_data:
        return
    rows = view_data.get('rows') if isinstance(view_data, dict) else view_data
    if not isinstance(rows, list):
        return
    row_page = view.get('row_page')
    row_endpoint = view.get('row_endpoint')
    row_links = view.get('row_links') or []
    row_actions = view.get('row_actions') or []
    if not row_page and not row_endpoint and not row_links and not row_actions:
        return
    key = view.get('row_key', 'id')
    param = view.get('row_param', 'id')
    tab = view.get('row_tab')
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = row.get(key)
        links = []
        if row_page and value is not None:
            args = {param: value}
            for name, source in (view.get('row_extra') or {}).items():
                if isinstance(source, str) and source.startswith('$'):
                    args[name] = params.get(source[1:])
                elif isinstance(source, str) and source.startswith('='):
                    args[name] = source[1:]
                elif isinstance(source, str) and source in row:
                    args[name] = row.get(source)
                else:
                    args[name] = source
            if tab:
                row['_url'] = url_for('pages.tab', key=row_page, tab_key=tab, **args)
            else:
                row['_url'] = url_for('pages.page', key=row_page, **args)
        elif row_endpoint and value is not None:
            row['_url'] = url_for(row_endpoint, **{param: value})
        for link in row_links:
            field = link.get('field', 'id')
            link_value = row.get(field)
            if link_value is None:
                continue
            args = {link.get('param', field): link_value}
            for name, source in (link.get('extra') or {}).items():
                if isinstance(source, str) and source.startswith('$'):
                    args[name] = params.get(source[1:])
                elif isinstance(source, str) and source.startswith('='):
                    args[name] = source[1:]
                elif isinstance(source, str) and source in row:
                    args[name] = row.get(source)
                else:
                    args[name] = source
            if link.get('tab'):
                url = url_for('pages.tab', key=link['page'], tab_key=link['tab'], **args)
            else:
                url = url_for('pages.page', key=link['page'], **args)
            links.append({'label': link.get('label', 'Open'), 'url': url,
                          'variant': link.get('variant', 'outline-secondary')})
        if links:
            row['_links'] = links
        if row_actions:
            resolved_actions = []
            for action in row_actions:
                permission = action.get('permission') or (action_permissions or {}).get(action.get('action'))
                if actor is not None and permission and not _permitted({'permission': permission}, actor):
                    continue
                resolved = {}
                for name, source in (action.get('params') or {}).items():
                    if isinstance(source, str) and source.startswith('$'):
                        resolved[name] = params.get(source[1:])
                    elif isinstance(source, str) and source.startswith('='):
                        resolved[name] = source[1:]
                    elif isinstance(source, str) and source in row:
                        resolved[name] = row.get(source)
                    else:
                        resolved[name] = source
                resolved_actions.append({
                    'label': action.get('label', 'Run'),
                    'action': action.get('action'),
                    'params': resolved,
                    'variant': action.get('variant', 'outline-secondary'),
                })
            row['_actions'] = resolved_actions


def _page_actions(page_def: dict, actions: dict, actor, params: dict) -> list[dict]:
    result = []
    for entry in page_def.get('actions') or []:
        if entry.get('render') is False:
            continue
        if not _permitted(entry, actor):
            continue
        required_when = entry.get('when') or []
        if any(not params.get(name) for name in required_when):
            continue
        item = dict(entry)
        kind = item.get('type', 'link')
        if kind == 'command':
            action_key = item.get('action')
            if not action_key or action_key not in actions:
                continue
            item['action_key'] = action_key
            resolved = {}
            for key, source in (item.get('params') or {}).items():
                if isinstance(source, str) and source.startswith('$'):
                    resolved[key] = params.get(source[1:])
                elif isinstance(source, str) and source.startswith('='):
                    resolved[key] = source[1:]
                else:
                    resolved[key] = source
            item['_params'] = resolved
        else:
            item['_url'] = _link(item, params)
            if not item['_url']:
                continue
        result.append(item)
    return result


def build_page_context(key: str, actor, tab_key: str | None = None,
                       subtab_key: str | None = None,
                       params: dict | None = None) -> dict:
    page = published_page(key)
    if page is None:
        raise PageError(f'Qrokflow page {key!r} is not published.')

    definition = page.definition or {}
    page_def = definition.get('page') or {}
    views = definition.get('views') or {}
    actions = definition.get('actions') or {}
    params = params or {}

    allowed_tabs = []
    for tab in page_def.get('tabs', []):
        if not _permitted(tab, actor):
            if tab_key and tab.get('key') == tab_key:
                raise PageError('You do not have permission to view this tab.')
            continue
        item = dict(tab)
        item['subtabs'] = []
        for sub in tab.get('subtabs', []):
            if _permitted(sub, actor):
                item['subtabs'].append(sub)
            elif subtab_key and sub.get('key') == subtab_key:
                raise PageError('You do not have permission to view this subtab.')
        allowed_tabs.append(item)

    if not allowed_tabs:
        raise PageError('No tabs are available for this user.')
    nav_tabs = [tab for tab in allowed_tabs if not tab.get('hidden')]

    active_tab = next((tab for tab in allowed_tabs if tab.get('key') == tab_key), None)
    if active_tab is None:
        active_tab = next((tab for tab in allowed_tabs if tab.get('default')),
                          nav_tabs[0] if nav_tabs else allowed_tabs[0])

    context_params = set(page_def.get('context_params') or [])
    for tab in allowed_tabs:
        keep = set(tab.get('context_params') or [])
        pairs = []
        for key, values in request.args.lists():
            if key in context_params and key not in keep:
                continue
            for value in values:
                pairs.append((key, value))
        tab['_qs'] = ('?' + urlencode(pairs)) if pairs else ''
        for sub in tab.get('subtabs') or []:
            sub['_qs'] = tab['_qs']

    active_subtab = None
    if active_tab.get('subtabs'):
        active_subtab = next(
            (sub for sub in active_tab['subtabs'] if sub.get('key') == subtab_key),
            active_tab['subtabs'][0])

    view_key = (active_subtab or active_tab).get('view')
    view = dict(views.get(view_key) or {})
    # Accept simple string column names on list views as well as mappings.
    if isinstance(view.get('columns'), list):
        view['columns'] = [
            {'key': column, 'label': _widget_label(column)}
            if isinstance(column, str) else column
            for column in view['columns']
        ]
    apply_catalog_options(view)
    apply_catalog_options(page_def)
    view_data = None
    if view.get('type') == 'page_index':
        from hms.services.qf_models import get_model
        QrokflowPage = get_model('QrokflowPage')
        rows = []
        seen = set()
        if QrokflowPage is not None:
            for item in (QrokflowPage.query
                         .filter_by(status='published')
                         .order_by(QrokflowPage.name).all()):
                if item.key in seen:
                    continue
                seen.add(item.key)
                definition = item.definition or {}
                page_part = definition.get('page') or {}
                rows.append({
                    'key': item.key,
                    'name': item.name,
                    'description': item.description or '',
                    'status': item.status,
                    'version': item.version,
                    'tabs': len(page_part.get('tabs') or []),
                    'views': len(definition.get('views') or {}),
                    '_url': url_for('pages.page', key=item.key),
                })
        view_data = {'rows': rows, 'total': len(rows)}
    elif view.get('query'):
        try:
            view_data = run_query(view['query'], {'actor': actor, 'session': session}, params)
        except (QueryError, QFLanguageError):
            view_data = None

    if view.get('details') and view_data:
        rows = (view_data.get('rows') if isinstance(view_data, dict)
                else view_data)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and '_details' not in row:
                    row['_details'] = build_details(
                        view['details'], row,
                        {'actor': actor, 'session': session}, params)

    view_chips = None
    if view.get('chips_query'):
        try:
            view_chips = run_query(view['chips_query'],
                                   {'actor': actor, 'session': session}, params)
        except (QueryError, QFLanguageError):
            view_chips = None

    view_summary = None
    if view.get('summary_query'):
        try:
            view_summary = run_query(view['summary_query'],
                                     {'actor': actor, 'session': session}, params)
        except (QueryError, QFLanguageError):
            view_summary = None

    selection_context = None
    if page_def.get('context_query'):
        try:
            selection_context = run_query(page_def['context_query'],
                                          {'actor': actor, 'session': session},
                                          params)
        except (QueryError, QFLanguageError):
            selection_context = None

    if view.get('columns_query'):
        try:
            columns = run_query(view['columns_query'],
                                {'actor': actor, 'session': session}, params)
            if isinstance(columns, list):
                view['columns'] = columns
        except (QueryError, QFLanguageError):
            pass

    workflow_context = None
    if view.get('type') == 'workflow':
        from hms.services.qf_models import get_model
        WorkflowInstance = get_model('WorkflowInstance')
        from hms.services.qf_workflow import current_task, published_definition
        wf_key = view.get('workflow')
        definition = published_definition(wf_key) if wf_key else None
        if definition is None:
            raise PageError(f'Workflow {wf_key!r} is not published.')
        instance = (db.session.get(WorkflowInstance, int(params['instance_id']))
                    if params.get('instance_id') else None)
        task = current_task(instance) if instance else None
        workflow_context = {'definition': definition, 'instance': instance,
                            'task': task}
        hidden = {'workflow_key': wf_key, '_tab': active_tab['key']}
        if params.get('patient_id'):
            hidden['patient_id'] = params['patient_id']
        if instance:
            view['action_url'] = url_for('pages.workflow_complete', key=key)
            if task:
                try:
                    view['fields'] = run_query(
                        'workflow.task_fields',
                        {'actor': actor, 'session': session},
                        {'task_id': task.id})
                except (QueryError, QFLanguageError):
                    view['fields'] = []
                hidden['task_id'] = task.id
                hidden['_instance'] = instance.id
                view['submit'] = 'Complete task'
            else:
                view['fields'] = []
            view['hidden'] = hidden
        else:
            view['fields'] = []
            view['hidden'] = hidden
            view['submit'] = 'Start workflow'
            view['action_url'] = url_for('pages.workflow_start', key=key)

    if view.get('fields_query'):
        try:
            extra = run_query(view['fields_query'], {'actor': actor, 'session': session}, params)
            if isinstance(extra, dict) and view.get('fields_path'):
                extra = extra.get(view['fields_path'])
            if isinstance(extra, list):
                view['fields'] = extra + list(view.get('fields') or [])
        except (QueryError, QFLanguageError):
            pass

    option_params = dict(params)
    if isinstance(view_data, dict):
        option_params.update({key: value for key, value in view_data.items()
                              if value not in (None, '')})
    if view.get('banner_query'):
        banner_params = dict(option_params)
        for name, value in (view.get('banner_params') or {}).items():
            if isinstance(value, str) and value.startswith('$'):
                banner_params[name] = option_params.get(value[1:])
            elif isinstance(value, str) and value.startswith('='):
                banner_params[name] = value[1:]
            else:
                banner_params[name] = value
        try:
            view['banner'] = run_query(view['banner_query'],
                                       {'actor': actor, 'session': session},
                                       banner_params)
        except (QueryError, QFLanguageError):
            view['banner'] = None
    for filter_item in view.get('filters') or []:
        query_name = filter_item.get('options_query')
        if not query_name:
            continue
        filter_params = dict(option_params)
        for name, value in (filter_item.get('options_params') or {}).items():
            if isinstance(value, str) and value.startswith('$'):
                filter_params[name] = option_params.get(value[1:])
            elif isinstance(value, str) and value.startswith('='):
                filter_params[name] = value[1:]
            else:
                filter_params[name] = value
        try:
            options = run_query(query_name, {'actor': actor, 'session': session},
                                filter_params)
        except (QueryError, QFLanguageError):
            continue
        if isinstance(options, list):
            resolved = [
                option if not isinstance(option, dict) else
                {'value': option.get(filter_item.get('options_value', 'id'),
                                     option.get('id', '')),
                 'label': option.get(filter_item.get('options_label', 'name'),
                                     option.get('name', ''))}
                for option in options]
            if filter_item.get('include_all'):
                resolved.insert(0, {
                    'value': filter_item.get('all_value', 'all'),
                    'label': filter_item.get('all_label', 'All'),
                })
            filter_item['options'] = resolved

    def resolve_options(field: dict) -> None:
        """Resolve a field's ``options_query`` (including repeater sub-fields).

        Extra keys returned by the query are preserved under ``data`` so an
        autocomplete can fill sibling fields (for example, picking an ICD-10
        description also fills its code).
        """
        query_name = field.get('options_query')
        if query_name:
            field_params = dict(option_params)
            for name, value in (field.get('options_params') or {}).items():
                if isinstance(value, str) and value.startswith('$'):
                    field_params[name] = option_params.get(value[1:])
                elif isinstance(value, str) and value.startswith('='):
                    field_params[name] = value[1:]
                else:
                    field_params[name] = value
            try:
                options = run_query(query_name, {'actor': actor, 'session': session},
                                    field_params)
            except (QueryError, QFLanguageError):
                options = None
            if isinstance(options, list):
                value_key = (field.get('options_value') or field.get('value_field')
                             or 'id')
                label_key = (field.get('options_label') or field.get('label_field')
                             or 'name')
                normalised = []
                for option in options:
                    if isinstance(option, dict):
                        normalised.append({
                            'value': option.get(value_key, option.get('id', '')),
                            'label': option.get(label_key, option.get('name', '')),
                            'data': {key: item for key, item in option.items()
                                     if key not in (value_key, label_key)
                                     and item is not None
                                     and not isinstance(item, (dict, list))},
                        })
                    else:
                        normalised.append({'value': option, 'label': option})
                if normalised:
                    field['options'] = normalised
        for sub in field.get('fields') or []:
            if isinstance(sub, dict):
                resolve_options(sub)

    for field in view.get('fields') or []:
        resolve_options(field)

    filter_view(view, actor)
    _normalise_rows(view, view_data, params, actor,
                    {key: entry.get('permission') for key, entry in actions.items()})

    # Report sections: normalize drill-down links and compute totals server-side.
    if view.get('type') == 'report':
        _normalize_report_view(view, view_data, params)

    # Declarative page widgets: active view refs resolved for this request.
    widget_refs = (view.get('widgets') if view.get('widgets') is not None
                   else view.get('widget'))
    widgets = (resolve_widgets(definition, widget_refs, actor,
                               {'session': session}, params)
               if widget_refs is not None else [])
    header_refs = (page_def.get('header_widgets')
                   if page_def.get('header_widgets') is not None
                   else page_def.get('header_widget'))
    header_widgets = (resolve_widgets(definition, header_refs, actor,
                                      {'session': session}, params)
                      if header_refs is not None else [])

    patient_context = None
    patient_id = params.get('patient_id')
    if not patient_id and isinstance(view_data, dict):
        patient_id = view_data.get('patient_id')
    if not patient_id:
        try:
            patient_id = session.get('patient_context_id')
        except RuntimeError:
            patient_id = None
    if patient_id:
        try:
            from hms.services.qf_models import get_model
            Patient = get_model('Patient') or get_model('Patients')
            patient = db.session.get(Patient, int(patient_id)) if Patient else None
        except (TypeError, ValueError):
            patient = None
        if patient is not None:
            from hms.services.qf_context import get_provider
            provider = get_provider('patient_encounter')
            encounter = provider(patient.id) if provider else None
            from hms.services.qf_app import load_app_config
            config = load_app_config()
            chart_page = config.get('patient_page') or 'patient.workspace'
            from datetime import date as _date
            age = None
            if getattr(patient, 'date_of_birth', None):
                age = (_date.today() - patient.date_of_birth).days // 365
            patient_context = {
                'id': patient.id,
                'name': f'{patient.first_name} {patient.last_name}',
                'number': patient.patient_number,
                'age': age,
                'gender': getattr(patient, 'gender', '') or '',
                'url': url_for('pages.page', key=chart_page, patient_id=patient.id),
                'encounter_id': encounter.id if encounter else None,
                'encounter_number': encounter.encounter_number if encounter else None,
                'encounter_status': encounter.status if encounter else None,
                'encounter_type': encounter.encounter_type if encounter else None,
            }
            view['context_values'] = {'patient_id': patient.id}
            if encounter is not None:
                view['context_values']['encounter_id'] = encounter.id

    return {
        'page': page,
        'page_def': page_def,
        'tabs': nav_tabs,
        'active_tab': active_tab,
        'subtabs': active_tab.get('subtabs', []),
        'active_subtab': active_subtab,
        'view': view,
        'view_data': view_data,
        'view_summary': view_summary,
        'view_chips': view_chips,
        'selection_context': selection_context,
        'workflow_context': workflow_context,
        'view_action': actions.get(view.get('action')) if view.get('action') else None,
        'page_actions': _page_actions(page_def, actions, actor, params),
        'params': params,
        'patient_context': patient_context,
        'widgets': widgets,
        'header_widgets': header_widgets,
    }


def run_page_action(key: str, action_key: str, actor, data: dict) -> tuple[dict, dict]:
    """Execute a declarative page action through exactly one registered command."""
    page = published_page(key)
    if page is None:
        raise PageError(f'Qrokflow page {key!r} is not published.')
    definition = page.definition or {}
    action = (definition.get('actions') or {}).get(action_key)
    if action is None:
        raise PageError(f'Qrokflow page {key!r} has no action {action_key!r}.')
    if not _permitted(action, actor):
        raise PageError('You do not have permission to perform this action.')
    command_name = action.get('command')
    if action.get('command_spec'):
        if not command_name:
            action['command'] = f'@{action_key}'
    if not action.get('command_spec') and (not command_name or
                                           command_name not in COMMANDS):
        raise PageError(f'Action {action_key!r} has no registered command.')
    # A form's field policy is authoritative on submit as well as on render.
    # Several forms may share one action (for example referral in/out/feedback).
    # Pick the submitted form by explicit hint, hidden constants, then field match.
    form_views = [(view_key, view) for view_key, view in
                  (definition.get('views') or {}).items()
                  if action_key in (view.get('action'), view.get('start_action'))]
    chosen_view = None
    if action.get('form_view'):
        chosen_view = (definition.get('views') or {}).get(action['form_view'])
    elif len(form_views) == 1:
        chosen_view = form_views[0][1]
    elif form_views:
        def _score(candidate):
            _, view = candidate
            score = 0
            for name, source in (view.get('hidden') or {}).items():
                if isinstance(source, str) and source.startswith('='):
                    if str(data.get(name)) == source[1:]:
                        score += 100
                elif isinstance(source, str) and source.startswith('$'):
                    if str(data.get(name)) == str(data.get(source[1:])):
                        score += 10
            for field in view.get('fields') or []:
                key = field.get('key')
                payload_key = (field.get('name') or key or '').replace('[]', '')
                if (key and key in data) or (payload_key and payload_key in data):
                    score += 1
            return score
        chosen_view = max(form_views, key=_score)[1]
    if chosen_view:
        errors = enforce_payload(chosen_view, data, actor)
        if errors:
            raise WorkflowError(' '.join(errors))
    if action.get('required'):
        missing = [field for field in action['required'] if not data.get(field)]
        if missing:
            raise WorkflowError(
                'Missing required fields: ' + ', '.join(missing) + '.')
    from flask import request
    context = {'actor': actor, 'files': request.files if has_request_context() else {}}
    if action.get('command_spec'):
        result = run_command_spec(action['command_spec'], context, data)
    else:
        result = run_command(command_name, context, data)
    return action, result


def run_page_export(key: str, export_key: str, actor, params: dict):
    """Resolve a declarative CSV export to its specification and rows."""
    page = published_page(key)
    if page is None:
        raise PageError(f'Qrokflow page {key!r} is not published.')
    export = ((page.definition or {}).get('exports') or {}).get(export_key)
    if export is None:
        raise PageError(f'Qrokflow page {key!r} has no export {export_key!r}.')
    if not _permitted(export, actor):
        raise PageError('You do not have permission to export this data.')
    try:
        data = run_query(export['query'],
                         {'actor': actor, 'session': session}, params)
    except (QueryError, QFLanguageError) as exc:
        raise PageError('You do not have permission to export this data.') from exc
    rows = data
    if isinstance(data, dict):
        rows = data.get(export.get('rows_key', 'rows'), [])
    if not isinstance(rows, list):
        rows = []
    return export, rows


def redirect_for(action: dict, result: dict, fallback: str, next_url: str | None = None):
    """Resolve the action redirect into a Flask URL."""
    if next_url and next_url.startswith('/') and not next_url.startswith('//'):
        return next_url
    target = action.get('redirect') or {}
    if not target:
        return url_for('pages.page', key=fallback)
    page_key = target.get('page', fallback)
    values = {}
    for key, source in (target.get('params') or {}).items():
        value = result.get(source[1:] if isinstance(source, str) and
                           source.startswith('$') else source)
        if value is not None:
            values[key] = value
    if target.get('tab'):
        return url_for('pages.tab', key=page_key, tab_key=target['tab'], **values)
    return url_for('pages.page', key=page_key, **values)
