"""Qrokflow 1.1 language runtime.

This module turns the declarative Qrokflow language into behaviour without a
Python function per screen. It provides five primitives:

* reusable definitions (``definitions`` + ``use``/``with``)
* native catalog-backed choices (``options: {catalog: ...}``)
* safe expressions for computed values and conditions
* declarative row details (summary, related tables, notes)
* declarative query and command specifications

Definitions remain data. The runtime is generic and is shared by every page.
"""
from __future__ import annotations

import ast
import re
from copy import deepcopy
from datetime import date, datetime, time, timedelta

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

from hms.capabilities.registry import WorkflowError
from hms.extensions import db


class QFLanguageError(WorkflowError):
    """A Qrokflow 1.1 definition is invalid or cannot be executed."""


# Declarative page-widget types supported by the language/runtime.
WIDGET_TYPES = ('metric', 'list', 'chart', 'detail', 'quick_actions', 'custom', 'search')


class LibraryDefinitions(dict):
    """Shared definition map that also carries shared page widget libraries.

    ``load_library_definitions`` historically returned a plain mapping of
    reusable definitions.  Keeping it a mapping subclass preserves that
    contract for existing callers while ``resolve_document`` can still find
    shared top-level ``widgets:`` declared in ``_*.yaml`` files.
    """

    def __init__(self, definitions=None, widgets=None):
        super().__init__(definitions or {})
        self.widgets = dict(widgets or {})


# ---------------------------------------------------------------------------
# Reusable definitions
# ---------------------------------------------------------------------------

_PARAM_RE = re.compile(r'^\s*\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}\s*$')
_INLINE_RE = re.compile(r'\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}')


def _lookup(mapping: dict, dotted: str):
    value = mapping
    for part in dotted.split('.'):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            value = getattr(value, part, None)
        if value is None:
            return None
    return value


def interpolate(value, params: dict):
    """Substitute ``{{ name }}`` placeholders, preserving native types."""
    if isinstance(value, str):
        exact = _PARAM_RE.match(value)
        if exact:
            return _lookup(params, exact.group(1))
        return _INLINE_RE.sub(
            lambda match: str(_lookup(params, match.group(1)) or ''), value)
    if isinstance(value, list):
        return [interpolate(item, params) for item in value]
    if isinstance(value, dict):
        return {key: interpolate(item, params) for key, item in value.items()}
    return value


def load_library_definitions(page_dir: str) -> dict:
    """Load ``_*.yaml`` files as a shared definition + widget library."""
    import os
    definitions = {}
    widgets = {}
    if not os.path.isdir(page_dir):
        return LibraryDefinitions(definitions, widgets)
    for name in sorted(os.listdir(page_dir)):
        if not name.endswith(('.yaml', '.yml')) or not name.startswith('_'):
            continue
        with open(os.path.join(page_dir, name), encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_YAML_LOADER) or {}
        if not isinstance(data, dict):
            continue
        for key, definition in (data.get('definitions') or {}).items():
            definitions[key] = definition
        for key, widget in (data.get('widgets') or {}).items():
            widgets[key] = widget
    return LibraryDefinitions(definitions, widgets)


def _definition_value(definition: dict):
    if isinstance(definition, dict) and 'value' in definition:
        return definition['value']
    if isinstance(definition, dict):
        return {key: value for key, value in definition.items()
                if key not in ('description', 'params')}
    return definition


def _merge(base: dict, override: dict) -> dict:
    result = deepcopy(base)
    for key, value in override.items():
        if (isinstance(result.get(key), dict) and isinstance(value, dict)):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _expand_use(item: dict, definitions: dict, stack: tuple):
    key = item['use']
    if key in stack:
        raise QFLanguageError(
            f'Reusable definition cycle: {" -> ".join(stack + (key,))}.')
    definition = definitions.get(key)
    if definition is None:
        raise QFLanguageError(f'Unknown reusable definition {key!r}.')
    params = dict(definition.get('params') or {})
    params.update(item.get('with') or {})
    value = interpolate(_definition_value(definition), params)
    overrides = {name: val for name, val in item.items()
                 if name not in ('use', 'with')}
    if overrides:
        overrides = resolve_uses(overrides, definitions, stack + (key,))
        if isinstance(value, dict):
            value = _merge(value, overrides)
        else:
            value = overrides
    return resolve_uses(value, definitions, stack + (key,))


def resolve_uses(node, definitions: dict, stack: tuple = ()):
    """Expand ``use: fragment`` entries recursively.

    Both list items (``- use: fragment``) and mapping values
    (``widget_name: {use: fragment, with: {...}}``) are expanded so reusable
    definitions work inside top-level widget libraries as well as view lists.
    """
    if isinstance(node, list):
        resolved = []
        for item in node:
            if isinstance(item, dict) and isinstance(item.get('use'), str) and item.get('use'):
                expanded = _expand_use(item, definitions, stack)
                if isinstance(expanded, list):
                    resolved.extend(expanded)
                else:
                    resolved.append(expanded)
            else:
                resolved.append(resolve_uses(item, definitions, stack))
        return resolved
    if isinstance(node, dict):
        if isinstance(node.get('use'), str) and node.get('use'):
            return _expand_use(node, definitions, stack)
        return {key: (value if key == 'definitions'
                      else resolve_uses(value, definitions, stack))
                for key, value in node.items()}
    return node


def resolve_document(data: dict, library: dict | None = None) -> dict:
    """Merge the shared library and expand reusable definitions."""
    definitions = dict(library or {})
    definitions.update(data.get('definitions') or {})
    resolved = resolve_uses({key: value for key, value in data.items()
                             if key not in ('definitions', 'widgets')},
                            definitions)
    resolved['definitions'] = definitions
    # Shared widget definitions are merged first; page widgets override keys.
    shared_widgets = dict(getattr(library, 'widgets', None) or {})
    page_widgets = data.get('widgets')
    if page_widgets is None:
        widgets = shared_widgets
    elif isinstance(page_widgets, dict):
        widgets = shared_widgets
        widgets.update(page_widgets)
    else:
        raise QFLanguageError(
            'Page widgets must be a mapping of widget name to definition.')
    resolved['widgets'] = resolve_uses(widgets, definitions)
    resolved.setdefault('spec_version', '1.1')
    return resolved


# ---------------------------------------------------------------------------
# Native catalogs
# ---------------------------------------------------------------------------

def catalog_choices(spec: dict) -> list[dict]:
    from hms.services.qf_catalogs import ensure_catalogs
    ensure_catalogs()
    key = spec.get('catalog') or spec.get('key')
    from hms.services.qf_models import get_model
    Catalog = get_model('Catalog')
    catalog = None
    if Catalog:
        q = Catalog.query.filter_by(key=key)
        try:
            from hms.services.qf_tenancy import tenant_owned, current_tenant_id
            if tenant_owned(Catalog):
                tid = current_tenant_id()
                if tid is None:
                    return []
                q = q.filter_by(tenant_id=tid)
        except Exception:
            pass
        catalog = q.first()
    if catalog is None:
        return []
    use_code = str(spec.get('use_code', False)).lower() in ('1', 'true', 'yes', 'on')
    choices = [{
        'value': (item.code or item.name) if use_code else item.name,
        'label': item.name,
    } for item in catalog.items if item.is_active]
    if spec.get('all_label') is not None or spec.get('include_all'):
        choices.insert(0, {
            'value': spec.get('all_value', 'all'),
            'label': spec.get('all_label', 'All'),
        })
    return choices


def apply_catalog_options(node) -> None:
    """Resolve ``options: {catalog: key}`` anywhere in a definition."""
    if isinstance(node, list):
        for item in node:
            apply_catalog_options(item)
        return
    if not isinstance(node, dict):
        return
    options = node.get('options')
    if isinstance(options, dict) and options.get('catalog'):
        node['options'] = catalog_choices(options)
    for value in node.values():
        apply_catalog_options(value)


# ---------------------------------------------------------------------------
# Safe expressions
# ---------------------------------------------------------------------------

_ALLOWED_NODES = (
    ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Attribute,
    ast.Subscript, ast.Slice, ast.BinOp, ast.Add, ast.Sub, ast.Mult,
    ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.UnaryOp, ast.USub,
    ast.UAdd, ast.Not, ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.Eq,
    ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.IfExp, ast.Call, ast.Tuple, ast.List, ast.Dict,
    ast.Is, ast.IsNot, ast.keyword,
)


def _money(value) -> str:
    try:
        return f'{float(value or 0):,.2f}'
    except (TypeError, ValueError):
        return str(value or '')


def _title(value) -> str:
    return str(value or '').replace('_', ' ').title()


def _as_date(value):
    if isinstance(value, (date, datetime)):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _days_between(first, second=None) -> int | None:
    start = _as_date(first)
    end = _as_date(second) or date.today()
    if start is None:
        return None
    return (end - start).days


def _minutes_since(value) -> int:
    moment = value
    if isinstance(moment, str):
        try:
            moment = datetime.fromisoformat(moment)
        except ValueError:
            moment = None
    if isinstance(moment, date) and not isinstance(moment, datetime):
        moment = datetime.combine(moment, datetime.min.time())
    if not isinstance(moment, datetime):
        return 0
    return max(int((datetime.now() - moment).total_seconds() / 60), 0)


def _deposit_balance(patient_id):
    if patient_id in (None, ''):
        return 0
    from hms.services.qf_queries import _deposit_balance as balance
    return balance(patient_id)


def _period_range(period='month', start=None, end=None):
    today = date.today()
    period = (period or 'month').lower()
    if period == 'custom':
        first = _as_date(start) or today
        last = _as_date(end) or first
        return {'start': first.isoformat(), 'end': last.isoformat()}
    if period == 'quarter':
        first = date(today.year, ((today.month - 1) // 3) * 3 + 1, 1)
    elif period == 'year':
        first = date(today.year, 1, 1)
    else:
        first = date(today.year, today.month, 1)
    return {'start': first.isoformat(), 'end': today.isoformat()}


def _metric_rows(data):
    rows = []
    for key, value in (data or {}).items():
        if isinstance(value, (list, dict)):
            continue
        rows.append({'metric': key.replace('_', ' ').title(), 'value': value})
    for item in (data or {}).get('by_service') or []:
        rows.append({'metric': 'Visits · ' + str(item.get('service')),
                     'value': item.get('visits')})
    for item in (data or {}).get('collections_by_method') or []:
        rows.append({'metric': 'Collected · ' + str(item.get('method')),
                     'value': item.get('amount')})
    return rows


def _pluck(items, key):
    values = []
    for item in items or []:
        if isinstance(item, dict):
            values.append(item.get(key))
        else:
            values.append(getattr(item, key, None))
    return values


def _max_priority(values):
    values = [str(value or 'routine').lower() for value in values]
    if 'stat' in values or 'emergency' in values:
        return 'stat'
    if 'urgent' in values:
        return 'urgent'
    return 'routine'


def _user_name(user_id):
    if not user_id:
        return 'System'
    from hms.models import User
    user = db.session.get(User, int(user_id))
    return f'{user.first_name} {user.last_name}' if user else 'System'


def _setting(key, default=None):
    from hms.services.qf_models import get_model
    from hms.services.qf_tenancy import tenant_owned, current_tenant_id
    SystemSetting = get_model('SystemSetting')
    q = SystemSetting.query.filter_by(key=key)
    if tenant_owned(SystemSetting):
        tid = current_tenant_id()
        if tid is None:
            return default
        q = q.filter_by(tenant_id=tid)
    row = q.first()
    return row.value if row is not None and row.value not in (None, '') else default


def _join_parts(*values) -> str:
    return ' / '.join(str(value) for value in values if value) or '—'


def _split_list(value) -> list:
    return [part.strip() for part in str(value or '').split(',')
            if part.strip()]


def _action_url(action_type, target):
    from hms.services.qf_queries import _resolve_action
    return _resolve_action(action_type, target)


def _first_where(items, key, value):
    for item in items or []:
        if isinstance(item, dict) and item.get(key) == value:
            return item
    return {}


def _summary_text(value):
    from hms.services.qf_queries import _summary
    return _summary(value)


def _medication_summary(items):
    parts = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = item.get('name') or ''
        if not name:
            continue
        extras = ' '.join(str(item.get(field) or '').strip()
                          for field in ('dosage', 'route', 'frequency'))
        duration = item.get('duration') or ''
        parts.append(f'{name} {extras}'.strip()
                     + (f' × {duration}' if duration else ''))
    return '; '.join(parts)


def _coalesce(*values):
    for value in values:
        if value not in (None, ''):
            return value
    return None


def _sum(values):
    total = 0
    for value in values or []:
        try:
            total += float(value or 0)
        except (TypeError, ValueError):
            continue
    return total


def _collect(data, prefix=''):
    return {key[len(prefix):]: value
            for key, value in (data or {}).items()
            if key.startswith(prefix) and value not in (None, '')}


def _flatten_dict(value, prefix=''):
    result = {}
    for key, item in (value or {}).items():
        name = f'{prefix}{key}'
        if isinstance(item, dict):
            result.update(_flatten_dict(item, f'{name}_'))
        else:
            result[name] = item
    return result


def _enabled_keys(value):
    """Keys of a permission map whose value is truthy."""
    return [key for key, item in (value or {}).items() if item]


def _enabled_keys(value):
    return [key for key, item in (value or {}).items() if item]


def _expand_format(template, values: dict):
    try:
        return str(template).format(**values)
    except (KeyError, IndexError, ValueError):
        return str(template)


def _sequence_id(sequence_key, idempotency_key=None, scope=None):
    from hms.services.qf_sequences import sequence_expression
    return sequence_expression(sequence_key, idempotency_key=idempotency_key,
                               scope=scope)


def _number_series(prefix, model_name=None, field='number', width=4):
    moment = datetime.now()
    base = f'{prefix}-{moment:%Y%m%d}'
    if not model_name:
        return f'{base}-{int(moment.timestamp() * 1000) % 100000:05d}'
    model = _model(model_name)
    column = getattr(model, field, None)
    if column is None:
        return base
    q = model.query.filter(column.like(f'{base}%'))
    try:
        from hms.services.qf_tenancy import tenant_owned, current_tenant_id
        if tenant_owned(model):
            tid = current_tenant_id()
            if tid is not None:
                q = q.filter(getattr(model, 'tenant_id') == tid)
            else:
                # fail closed - no tenant means no sequence
                raise QFLanguageError('Tenant context is required to generate numbers.')
    except QFLanguageError:
        raise
    except Exception:
        pass
    count = q.count()
    return f'{base}-{count + 1:0{width}d}'


def _to_json(value, indent=None):
    import json
    try:
        return json.dumps(value, indent=indent or None, ensure_ascii=False,
                          default=str, sort_keys=True)
    except (TypeError, ValueError):
        return str(value or '')


def _decimal(value, label='Value'):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise WorkflowError(f'{label} must be a number.') from exc


def _age(value):
    """Whole years between a date of birth and today."""
    born = _as_date(value)
    if born is None:
        return None
    today = date.today()
    years = today.year - born.year
    if (today.month, today.day) < (born.month, born.day):
        years -= 1
    return max(years, 0)


def _page_url(page_key, values=None, tab=None):
    """Build a Qrokflow page or tab URL inside a safe expression."""
    from flask import url_for
    query = {key: value for key, value in (values or {}).items()
             if value not in (None, '')}
    try:
        if tab:
            return url_for('pages.tab', key=page_key, tab_key=tab, **query)
        return url_for('pages.page', key=page_key, **query)
    except Exception:
        return '#'


def _audit_detail(values, limit=4):
    """Readable one-line summary of an audit row's new values."""
    if not isinstance(values, dict):
        return ''
    bits = [f'{key.replace("_", " ")}: {value}'
            for key, value in values.items()
            if not isinstance(value, (dict, list, tuple))]
    return ' · '.join(bits[:limit])


def _join_with(separator, values):
    return str(separator).join(str(value) for value in (values or [])
                               if value not in (None, '')) or '—'


def _elapsed(value):
    """Human duration since a datetime, e.g. ``2 h 14 min``."""
    minutes = _minutes_since(value)
    if minutes < 60:
        return f'{minutes} min'
    hours = minutes // 60
    if hours < 24:
        return f'{hours} h {minutes % 60} min'
    days = hours // 24
    return f'{days} day{"" if days == 1 else "s"}'


def _days_ago(days=0):
    return date.today() - timedelta(days=int(days or 0))


def _chips(items, label_field='name', variants=None, variant_field='category',
           max_len=24):
    """Turn related records into expandable-looking chip dictionaries."""
    chips = []
    for item in items or []:
        label = str(item.get(label_field) or '')
        if not label:
            continue
        if max_len and len(label) > max_len:
            label = label[:max_len - 1] + '…'
        chips.append({
            'label': label,
            'variant': (variants or {}).get(item.get(variant_field), 'light'),
        })
    return chips


def _to_datetime(value):
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return _as_date(value)


def _combine_datetime(date_value, time_value, label='Date and time'):
    day = _as_date(date_value)
    if isinstance(time_value, time):
        clock = time_value
    else:
        try:
            clock = time.fromisoformat(str(time_value))
        except (TypeError, ValueError):
            clock = None
    if day is None or clock is None:
        raise WorkflowError(f'{label} must be a valid date and time.')
    return datetime.combine(day, clock)


def _parse_days(value):
    """Expand CTH-style schedules: D1, D1-D5, D1,D8, D1,D2-5, W1,W2."""
    if value in (None, ''):
        return []
    text = re.sub(r'\(.*?\)', '', str(value).upper().replace(' ', ''))
    days = set()
    for part in re.split(r'[,;]+', text):
        if not part:
            continue
        week = re.match(r'^W(\d+)(?:-W?(\d+))?$', part)
        if week:
            start = int(week.group(1))
            end = int(week.group(2) or start)
            for index in range(min(start, end), max(start, end) + 1):
                days.update(range((index - 1) * 7 + 1, index * 7 + 1))
            continue
        day = re.match(r'^D?(\d+)(?:-D?(\d+))?$', part)
        if day:
            start = int(day.group(1))
            end = int(day.group(2) or start)
            days.update(range(min(start, end), max(start, end) + 1))
    return sorted(days)


EXPRESSION_FUNCTIONS = {
    'abs': abs, 'action_url': _action_url, 'age': _age,
    'parse_days': _parse_days, 'days': _parse_days,
    'audit_detail': _audit_detail, 'bool': bool, 'chips': _chips,
    'coalesce': _coalesce, 'collect': _collect, 'date': _as_date,
    'datetime': _combine_datetime, 'to_datetime': _to_datetime, 'decimal': _decimal,
    'days_ago': _days_ago,
    'days_between': _days_between, 'deposit_balance': _deposit_balance,
    'elapsed': _elapsed,
    'enabled_keys': _enabled_keys,
    'first_where': _first_where, 'flatten_dict': _flatten_dict, 'float': float, 'int': int,
    'join_parts': _join_parts, 'join_with': _join_with, 'len': len, 'list': list,
    'lower': lambda value: str(value or '').lower(),
    'max': max, 'medication_summary': _medication_summary,
    'min': min, 'minutes_since': _minutes_since,
    'money': _money, 'now': datetime.now, 'number_series': _number_series,
    'sequence': _sequence_id,
    'round': round,
    'isinstance': isinstance, 'sorted': sorted, 'timedelta': timedelta,
    'any': any, 'all': all,
    'join': lambda separator, values: separator.join(str(v) for v in values),
    'page_url': _page_url,
    'summary': _summary_text,
    'setting': _setting, 'split_list': _split_list, 'str': str,
    'sum': _sum, 'title': _title, 'to_json': _to_json,
    'today': date.today,
    'upper': lambda value: str(value or '').upper(),
    'user_name': _user_name, 'max_priority': _max_priority, 'pluck': _pluck,
    'period_range': _period_range, 'metric_rows': _metric_rows,
}


def safe_eval(expression, scope: dict | None = None):
    """Evaluate a small, deterministic expression with no Python imports."""
    if expression is None or isinstance(expression, (int, float, bool, date,
                                                     datetime, list, dict)):
        return expression
    if not isinstance(expression, str):
        return expression
    scope = scope or {}
    text = expression.strip()
    if not text:
        return None
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError as exc:
        raise QFLanguageError(f'Invalid expression {expression!r}: {exc.msg}') from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise QFLanguageError(
                f'Expression {expression!r} uses unsupported syntax.')
        if isinstance(node, ast.Call) and not isinstance(
                node.func, (ast.Name, ast.Attribute)):
            raise QFLanguageError(
                f'Expression {expression!r} has an unsupported call.')

    def resolve_name(name):
        if name in scope:
            return scope[name]
        if name in EXPRESSION_FUNCTIONS:
            return EXPRESSION_FUNCTIONS[name]
        return None

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return resolve_name(node.id)
        if isinstance(node, ast.Attribute):
            base = evaluate(node.value)
            if isinstance(base, dict):
                return base.get(node.attr)
            return getattr(base, node.attr, None)
        if isinstance(node, ast.Subscript):
            base = evaluate(node.value)
            key = evaluate(node.slice)
            try:
                return base[key]
            except (KeyError, IndexError, TypeError):
                return None
        if isinstance(node, ast.Slice):
            lower = evaluate(node.lower) if node.lower else None
            upper = evaluate(node.upper) if node.upper else None
            return slice(lower, upper)
        if isinstance(node, ast.List):
            return [evaluate(item) for item in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(evaluate(item) for item in node.elts)
        if isinstance(node, ast.Dict):
            return {evaluate(key): evaluate(value)
                    for key, value in zip(node.keys, node.values)}
        if isinstance(node, ast.UnaryOp):
            value = evaluate(node.operand)
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.UAdd):
                return +value
            if isinstance(node.op, ast.Not):
                return not value
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                result = True
                for item in node.values:
                    result = evaluate(item)
                    if not result:
                        return result
                return result
            result = False
            for item in node.values:
                result = evaluate(item)
                if result:
                    return result
            return result
        if isinstance(node, ast.BinOp):
            left = evaluate(node.left)
            right = evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
            if isinstance(node.op, ast.Pow):
                return left ** right
        if isinstance(node, ast.Compare):
            left = evaluate(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = evaluate(comparator)
                if isinstance(op, ast.Eq):
                    ok = left == right
                elif isinstance(op, ast.NotEq):
                    ok = left != right
                elif isinstance(op, ast.Lt):
                    ok = left < right
                elif isinstance(op, ast.LtE):
                    ok = left <= right
                elif isinstance(op, ast.Gt):
                    ok = left > right
                elif isinstance(op, ast.GtE):
                    ok = left >= right
                elif isinstance(op, ast.In):
                    ok = left in right
                elif isinstance(op, ast.NotIn):
                    ok = left not in right
                elif isinstance(op, ast.Is):
                    ok = left is right
                elif isinstance(op, ast.IsNot):
                    ok = left is not right
                else:
                    ok = False
                if not ok:
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return evaluate(node.body) if evaluate(node.test) else evaluate(node.orelse)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                func = resolve_name(node.func.id)
                if func not in EXPRESSION_FUNCTIONS.values():
                    raise QFLanguageError(
                        f'Expression {expression!r} calls an unknown function.')
            else:
                base = evaluate(node.func.value)
                allowed_methods = {
                    'replace', 'title', 'lower', 'upper', 'strip', 'lstrip',
                    'rstrip', 'startswith', 'endswith', 'split', 'join',
                    'capitalize', 'casefold', 'index', 'count', 'get',
                    'keys', 'values', 'items', 'isoformat', 'strftime',
                }
                if (not isinstance(base, (str, list, dict, tuple, date, datetime))
                        or node.func.attr not in allowed_methods):
                    raise QFLanguageError(
                        f'Expression {expression!r} calls an unsupported method.')
                func = getattr(base, node.func.attr)
            return func(*[evaluate(arg) for arg in node.args],
                        **{kw.arg: evaluate(kw.value) for kw in node.keywords})
        return None

    return evaluate(tree)


def expression_scope(row: dict | None = None, data: dict | None = None,
                    params: dict | None = None, context: dict | None = None) -> dict:
    scope = dict(row or {})
    scope.update({'row': row or {}, 'data': data or {},
                  'params': params or {}, 'context': context or {}})
    return scope


# ---------------------------------------------------------------------------
# i18n expression helpers
# ---------------------------------------------------------------------------

def _i18n_t(key, *args, **kwargs):
    from hms.services.qf_i18n import translate
    return translate(key, *args, **kwargs)


def _i18n_translate(key, *args, **kwargs):
    from hms.services.qf_i18n import translate
    return translate(key, *args, **kwargs)


def _i18n_is_rtl(locale=None):
    from hms.services.qf_i18n import is_rtl
    return is_rtl(locale)


def _i18n_format_date(value, locale=None, fmt=None):
    from hms.services.qf_i18n import format_date
    return format_date(value, locale=locale, fmt=fmt)


def _i18n_format_number(value, locale=None):
    from hms.services.qf_i18n import format_number
    return format_number(value, locale=locale)


def _i18n_format_money(value, locale=None, currency=None):
    from hms.services.qf_i18n import format_money
    return format_money(value, locale=locale, currency=currency)


EXPRESSION_FUNCTIONS.update({
    't': _i18n_t,
    'translate': _i18n_translate,
    'is_rtl': _i18n_is_rtl,
    'format_date': _i18n_format_date,
    'format_number': _i18n_format_number,
    'format_money': _i18n_format_money,
})


# ---------------------------------------------------------------------------
# Declarative row details
# ---------------------------------------------------------------------------

def _format_value(value, fmt: str | None, spec: dict, context: dict | None):
    if fmt == 'money':
        return _money(value)
    if fmt == 'number':
        try:
            return f'{float(value):,.2f}'.rstrip('0').rstrip('.')
        except (TypeError, ValueError):
            return value
    if fmt == 'date':
        if isinstance(value, (datetime, date)):
            return value.isoformat()[:10]
        return value[:10] if isinstance(value, str) else value
    if fmt == 'datetime':
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        return value[:16].replace('T', ' ') if isinstance(value, str) else value
    if fmt == 'title':
        return _title(value)
    if fmt == 'bool':
        return 'Yes' if value else 'No'
    if fmt == 'patient':
        from hms.utils import patient_display_name
        from hms.services.qf_models import get_model
        Patient = get_model('Patient')
        if isinstance(value, Patient):
            return patient_display_name(value, (context or {}).get('actor'))
        return value or '—'
    if fmt == 'choices':
        return (spec.get('choices') or {}).get(str(value), value)
    if fmt == 'catalog':
        from hms.services.qf_catalogs import ensure_catalogs
        from hms.services.qf_models import get_model
        CatalogItem = get_model('CatalogItem')
        ensure_catalogs()
        key = spec.get('catalog')
        from hms.services.qf_models import get_model
        Catalog = get_model('Catalog')
        catalog = Catalog.query.filter_by(key=key).first() if Catalog else None
        if catalog is None:
            return value
        item = next((entry for entry in catalog.items
                     if str(entry.code or entry.name) == str(value)), None)
        return item.name if item else value
    return value


def _detail_value(item: dict, row: dict, context: dict, params: dict):
    if 'expr' in item:
        value = safe_eval(item['expr'], expression_scope(
            row, params=params, context=context))
        return _format_value(value, item.get('format'), item, context)
    field = item.get('field')
    value = _lookup(row, field) if field else item.get('value')
    if value in (None, '') and 'default' in item:
        value = item.get('default')
    return _format_value(value, item.get('format'), item, context)


def _detail_params(mapping: dict | None, row: dict, params: dict) -> dict:
    values = {}
    for key, source in (mapping or {}).items():
        if isinstance(source, str) and source.startswith('$'):
            values[key] = params.get(source[1:])
        elif isinstance(source, str) and source.startswith('='):
            values[key] = source[1:]
        elif isinstance(source, str) and '.' in source:
            values[key] = _lookup(row, source)
        elif isinstance(source, str) and source in row:
            values[key] = row.get(source)
        else:
            values[key] = source
    return values


def build_details(spec: dict, row: dict, context: dict, params: dict) -> dict:
    """Build the expandable detail payload from a declarative spec."""
    details = {}
    summary = []
    for item in spec.get('summary') or []:
        if isinstance(item, str):
            item = {'label': _title(item), 'field': item}
        value = _detail_value(item, row, context, params)
        summary.append({'label': item.get('label', ''),
                        'value': value})
    if summary:
        details['summary'] = summary

    tables = []
    for table in spec.get('tables') or []:
        if table.get('query'):
            from hms.services.qf_queries import QueryError, run_query
            try:
                rows = run_query(
                    table['query'], context,
                    _detail_params(table.get('params'), row, params))
            except (QueryError, QFLanguageError):
                rows = []
        elif table.get('dict'):
            data = _lookup(row, table['dict']) or {}
            references = _lookup(row, table['references']) if table.get('references') else {}
            if not isinstance(references, dict):
                references = {}
            rows = [{'field': key.replace('_', ' ').title(),
                     'value': value,
                     'reference': references.get(key, '')}
                    for key, value in (data.items()
                                       if isinstance(data, dict) else [])]
        else:
            rows = _lookup(row, table.get('rows')) if table.get('rows') else []
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            rows = []
        columns = table.get('columns') or []
        rendered = []
        for source in rows:
            if not isinstance(source, dict):
                continue
            rendered.append({
                column.get('key') or column.get('field'): _format_value(
                    _lookup(source, column.get('field')) if column.get('field')
                    else source.get(column.get('key')),
                    column.get('format'), column, context)
                for column in columns
            })
        if rendered:
            tables.append({'title': table.get('title', ''),
                           'columns': columns, 'rows': rendered})
    if tables:
        details['tables'] = tables

    lines = []
    for item in spec.get('text') or []:
        if isinstance(item, str):
            item = {'label': _title(item), 'field': item}
        value = _detail_value(item, row, context, params)
        if value not in (None, ''):
            lines.append(f'{item.get("label")}: {value}'
                         if item.get('label') else str(value))
    if spec.get('text_expr'):
        value = safe_eval(spec['text_expr'],
                          expression_scope(row, params=params, context=context))
        if value:
            lines.append(str(value))
    if lines:
        details['text'] = '\n'.join(lines)
    return details


# ---------------------------------------------------------------------------
# Query specifications
# ---------------------------------------------------------------------------

def _model(name: str):
    from hms.services.qf_models import get_model
    model = get_model(name)
    if model is None:
        raise QFLanguageError(f'Unknown Qrokflow model {name!r}.')
    return model


def _table_for_spec(spec):
    """Resolve a spec's model name to its physical table, if declarative."""
    name = spec.get('model')
    if not isinstance(name, str):
        return None
    from hms.services.qf_models import get_model
    model = get_model(name)
    return getattr(model, '__tablename__', None) if model else None


def _actor_has_role(actor) -> bool:
    if actor is None:
        return False
    from hms.services.qf_crud import actor_role
    try:
        return bool(actor_role(actor))
    except Exception:
        return False


def _db_crud_guard(spec, context, operation):
    """Coarse table CRUD gate from ``qf/db/permissions/crud.yaml``."""
    if (spec.get('service') or spec.get('db_guard') is False
            or not _actor_has_role(context.get('actor'))):
        return
    table = _table_for_spec(spec)
    if not table:
        return
    from hms.services.qf_crud import allowed as crud_allowed
    try:
        ok = crud_allowed(table, operation, context['actor'])
    except Exception as exc:  # unknown table/operation/role: fail closed
        raise QFLanguageError(f'DB permission error: {exc}') from exc
    if not ok:
        raise QFLanguageError(
            f'You do not have permission to {operation} {table}.')


def _db_rule_guard(spec, context, operation, resource=None, data=None):
    """Row-level equation gate from ``qf/db/permissions/rules.yaml``."""
    if (spec.get('service') or spec.get('db_guard') is False
            or not _actor_has_role(context.get('actor'))):
        return
    table = _table_for_spec(spec)
    if not table:
        return
    from hms.services.qf_rules import allowed as rule_allowed
    try:
        ok = rule_allowed(table, operation, context['actor'], resource, data)
    except Exception as exc:  # broken/unknown rule: fail closed
        raise QFLanguageError(f'DB rule error: {exc}') from exc
    if not ok:
        raise QFLanguageError(
            f'You do not have permission to {operation} {table}.')


def _tenant_context(context):
    ctx = dict(context or {})
    try:
        from hms.services.qf_tenancy import resolve_tenant_context
        t = resolve_tenant_context(ctx.get('actor'))
        ctx['tenant_id'] = t.tenant_id
        ctx['tenant_slug'] = t.tenant_slug
        ctx['org_id'] = t.org_id
        ctx['facility_id'] = t.facility_id
        ctx['tenant'] = t.as_dict()
    except Exception:
        ctx['tenant_id'] = None
        ctx['tenant_slug'] = None
        ctx['org_id'] = None
        ctx['facility_id'] = None
        ctx['tenant'] = None
    return ctx


def _tenant_id(context):
    ctx = _tenant_context(context)
    return ctx.get('tenant_id')


def _apply_tenant_scope(query, model, context, operation='read'):
    try:
        from hms.services.qf_tenancy import tenant_owned, current_tenant_id, resolve_tenant_context
    except Exception:
        return query
    if not tenant_owned(model):
        return query
    actor = (context or {}).get('actor')
    # Prefer explicit authoritative context tenant_id if already bound; else resolve from actor.
    tid = (context or {}).get('tenant_id')
    if tid in (None, '', 0, '0'):
        tid = resolve_tenant_context(actor).tenant_id
    if tid in (None, '', 0, '0'):
        # Fail closed.
        return query.filter(getattr(model, 'tenant_id') == -1)
    return query.filter(getattr(model, 'tenant_id') == int(tid))


def _require_tenant_for_model(model, context, operation='write'):
    try:
        from hms.services.qf_tenancy import tenant_owned
    except Exception:
        return
    if not tenant_owned(model):
        return
    tid = (context or {}).get('tenant_id')
    if tid in (None, '', 0, '0'):
        from hms.services.qf_tenancy import resolve_tenant_context
        tid = resolve_tenant_context((context or {}).get('actor')).tenant_id
    if tid in (None, '', 0, '0'):
        raise QFLanguageError(f'Tenant context is required to {operation} this record.')


def _stamp_tenant(model, values, context):
    try:
        from hms.services.qf_tenancy import tenant_owned
    except Exception:
        return values
    if not tenant_owned(model):
        return values
    if values.get('tenant_id') not in (None, '', 0, '0'):
        # Never trust caller-supplied tenant_id; overwrite with resolved tenant.
        pass
    tid = (context or {}).get('tenant_id')
    if tid in (None, '', 0, '0'):
        from hms.services.qf_tenancy import resolve_tenant_context
        tid = resolve_tenant_context((context or {}).get('actor')).tenant_id
    if tid in (None, '', 0, '0'):
        raise QFLanguageError('Tenant context is required to create this record.')
    values['tenant_id'] = int(tid)
    return values


def _assert_record_tenant(record, context, operation='read'):
    if record is None:
        return
    try:
        from hms.services.qf_tenancy import tenant_owned
    except Exception:
        return
    if not tenant_owned(record.__class__):
        return
    tid = (context or {}).get('tenant_id')
    if tid in (None, '', 0, '0'):
        from hms.services.qf_tenancy import resolve_tenant_context
        tid = resolve_tenant_context((context or {}).get('actor')).tenant_id
    if tid in (None, '', 0, '0'):
        raise QFLanguageError(f'Tenant context is required to {operation} this record.')
    rec_tid = getattr(record, 'tenant_id', None)
    if rec_tid in (None, '', 0, '0'):
        raise QFLanguageError(f'Record has no tenant scope and cannot be {operation}d.')
    if int(rec_tid) != int(tid):
        raise QFLanguageError('Record not found.')


def _db_scope_guard(query, model, spec, context, operation='read'):
    # Tenant isolation is always enforced for tenant-owned models.
    query = _apply_tenant_scope(query, model, context, operation)
    # Apply record-scope / ACL constraints (P1.28).
    if spec.get('db_guard') is False or spec.get('skip_scope'):
        return query
    actor = (context or {}).get('actor')
    if actor is None or not getattr(actor, 'role', None):
        return query
    table = _table_for_spec(spec)
    if not table:
        return query
    try:
        from hms.services.qf_permissions import apply_scope_to_query
        return apply_scope_to_query(query, model, spec, actor, table)
    except QFLanguageError:
        raise
    except Exception:
        if (spec or {}).get('scope'):
            raise QFLanguageError('Record scope check failed.')
        return query


def _db_record_access_guard(spec, context, record, operation='read'):
    # Tenant isolation is always enforced for tenant-owned records.
    _assert_record_tenant(record, context, operation)
    # Enforce scope/ACL on a concrete record (commands/detail reads).
    if spec.get('db_guard') is False or spec.get('skip_scope'):
        return
    actor = (context or {}).get('actor')
    if actor is None or not getattr(actor, 'role', None):
        return
    table = _table_for_spec(spec)
    if not table:
        return
    from hms.services.qf_permissions import record_accessible
    if not record_accessible(actor, spec, record, table, action=operation):
        raise QFLanguageError(f'You do not have permission to {operation} this record.')


def _db_field_guard(spec, context, attribute, resource, data):
    """Field write rule, only when the registry defines one for this column."""
    if spec.get('service') or not _actor_has_role(context.get('actor')):
        return
    table = _table_for_spec(spec)
    if not table:
        return
    from hms.services.qf_rules import field_allowed, load_rules
    fields = (load_rules().get('fields') or {})
    if f'{table}.{attribute}' not in fields:
        return
    try:
        ok = field_allowed(table, attribute, 'write', context['actor'],
                           resource, data)
    except Exception as exc:
        raise QFLanguageError(f'DB field rule error: {exc}') from exc
    if not ok:
        raise QFLanguageError(
            f'You do not have permission to write {table}.{attribute}.')


def _meta_table(spec, params: dict):
    """Resolve a MetaTable from a table-name/id parameter or a spec value."""
    from hms.services.qf_models import get_model
    MetaTable = get_model('MetaTable')
    name = None
    table_id = None
    if isinstance(spec, dict):
        name = params.get(spec.get('param', 'table'))
        table_id = params.get(spec.get('id_param', 'table_id'))
        if not name:
            name = spec.get('name')
    else:
        name = params.get('table') or params.get('table_name')
        table_id = params.get('table_id')
    if not name and table_id not in (None, ''):
        try:
            row = db.session.get(MetaTable, int(table_id))
            if row is not None:
                try:
                    from hms.services.qf_tenancy import tenant_owned, current_tenant_id
                    if tenant_owned(MetaTable):
                        tid = current_tenant_id()
                        if tid is None or getattr(row, 'tenant_id', None) != tid:
                            row = None
                except Exception:
                    pass
            name = row.name if row else None
        except (TypeError, ValueError):
            name = None
    if not name:
        return None
    q = MetaTable.query.filter_by(name=name)
    try:
        from hms.services.qf_tenancy import tenant_owned, current_tenant_id
        if tenant_owned(MetaTable):
            tid = current_tenant_id()
            if tid is None:
                return None
            q = q.filter_by(tenant_id=tid)
    except Exception:
        pass
    return q.first()


def _resolve_model(spec, params: dict):
    """Resolve a static model name or a ``{dynamic: true}`` meta table."""
    if isinstance(spec, dict):
        if spec.get('dynamic'):
            from hms.services.qf_dynamic import get_dynamic_model
            table = _meta_table(spec, params)
            return get_dynamic_model(table.name) if table is not None else None
        spec = spec.get('name')
    if not spec:
        return None
    return _model(spec)


def _field_rows(table, flag):
    if table is None:
        return []
    return [field for field in table.fields
            if not getattr(field, 'is_deleted', False)
            and getattr(field, flag, False)]


def _lookup_record(model_name: str, lookup: dict, params: dict, context: dict | None = None):
    """Resolve a single record from a lookup spec, tolerating bad ids."""
    value = params.get(lookup.get('param', 'id'))
    if value in (None, ''):
        return None
    try:
        model = _model(model_name)
        record = db.session.get(model, int(value))
    except (TypeError, ValueError):
        return None
    if record is not None and context is not None:
        try:
            _assert_record_tenant(record, context, 'read')
        except QFLanguageError:
            return None
    elif record is not None:
        try:
            from hms.services.qf_tenancy import tenant_owned
            if tenant_owned(record.__class__):
                return None
        except Exception:
            return None
    return record


def _dedupe_records(records, spec):
    """Keep one row per key, optionally preferring a field value."""
    key_name = spec if isinstance(spec, str) else spec.get('by')
    prefer = {} if isinstance(spec, str) else (spec.get('prefer') or {})
    seen = {}
    order = []
    for record in records:
        key = _path(record, key_name)
        current = seen.get(key)
        if current is None:
            seen[key] = record
            order.append(key)
            continue
        if not prefer:
            continue
        preferred = all(getattr(record, field, None) == value
                        for field, value in prefer.items())
        current_preferred = all(getattr(current, field, None) == value
                                for field, value in prefer.items())
        if preferred and not current_preferred:
            seen[key] = record
    return [seen[key] for key in order]


def _row_lookup(source: dict, record, context: dict, params: dict) -> dict:
    """Resolve one latest related record for a list row."""
    model = _model(source['model'])
    query = db.session.query(model)
    for field_name, row_field in (source.get('match') or {}).items():
        value = (_path(record, row_field) if isinstance(row_field, str)
                 else row_field)
        query = query.filter(getattr(model, field_name) == value)
    for condition in source.get('where') or []:
        column = getattr(model, condition.get('field'), None)
        if column is None:
            continue
        value = condition.get('value')
        if value is None and condition.get('param'):
            value = params.get(condition['param'])
        query = query.filter(_compare(column, condition.get('op', 'eq'), value))
    prefer = source.get('prefer')
    if prefer and prefer.get('field'):
        from sqlalchemy import case
        column = getattr(model, prefer['field'], None)
        if column is not None:
            order_values = prefer.get('order') or []
            query = query.order_by(case(
                {value: index for index, value in enumerate(order_values)},
                value=column, else_=len(order_values)))
    for order in source.get('order') or []:
        column = getattr(model, order.get('field'), None)
        if column is not None:
            query = query.order_by(
                column.desc() if str(order.get('dir', 'desc')).lower() == 'desc'
                else column.asc())
    found = query.first()
    if found is None:
        return {}
    return _project_fields(found, source.get('fields') or {}, context, params)


def _project_fields(record, fields: dict, context: dict, params: dict) -> dict:
    """Map one record into a plain dict using field/expr/default specs."""
    row = {}
    for out_key, field_spec in fields.items():
        if isinstance(field_spec, str):
            row[out_key] = _path(record, field_spec)
        elif isinstance(field_spec, dict):
            if 'expr' in field_spec:
                scope = expression_scope(row, params=params, context=context)
                scope['record'] = record
                row[out_key] = safe_eval(field_spec['expr'], scope)
            elif 'count' in field_spec:
                relation = getattr(record, field_spec.get('count'), []) or []
                where = field_spec.get('where') or {}
                row[out_key] = sum(
                    1 for item in relation
                    if all(getattr(item, name, None) == value
                           for name, value in where.items()))
            elif 'relation' in field_spec:
                row[out_key] = _relation_rows(field_spec, record, context,
                                              params)
            else:
                value = _path(record, field_spec.get('field'))
                if value in (None, '') and 'default' in field_spec:
                    value = field_spec['default']
                row[out_key] = _format_value(value, field_spec.get('format'),
                                             field_spec, context)
        else:
            row[out_key] = field_spec
    return row


def _relation_select(record, source: dict) -> list:
    relation = getattr(record, source.get('relation'), []) or []
    where = source.get('where')
    if not where:
        return list(relation)
    if isinstance(where, dict):
        where = [{'field': key, 'op': 'eq', 'value': value}
                 for key, value in where.items()]
    selected = []
    for item in relation:
        matched = True
        for condition in where:
            value = getattr(item, condition.get('field'), None)
            target = condition.get('value')
            op = condition.get('op', 'eq')
            if op == 'ne':
                ok = value != target
            elif op == 'in':
                ok = value in (target or [])
            elif op == 'gte':
                ok = value is not None and value >= target
            elif op == 'lte':
                ok = value is not None and value <= target
            elif op == 'gt':
                ok = value is not None and value > target
            elif op == 'lt':
                ok = value is not None and value < target
            else:
                ok = value == target
            if not ok:
                matched = False
                break
        if matched:
            selected.append(item)
    return selected


def _relation_aggregate(record, source: dict, context: dict | None = None,
                        params: dict | None = None):
    items = _relation_select(record, source)
    aggregate = str(source.get('aggregate', 'count')).lower()
    if aggregate == 'count' and not source.get('expr'):
        return len(items)
    field_name = source.get('field')
    expression = source.get('expr')
    numbers = []
    for item in items:
        if expression:
            scope = expression_scope(params=params, context=context)
            scope['record'] = item
            value = safe_eval(expression, scope)
        else:
            value = getattr(item, field_name, None) if field_name else None
        try:
            numbers.append(float(value or 0))
        except (TypeError, ValueError):
            continue
    if aggregate == 'sum':
        return sum(numbers)
    if aggregate == 'avg':
        return sum(numbers) / len(numbers) if numbers else 0
    return len(numbers) if expression else len(items)


def _relation_rows(source: dict, record, context: dict, params: dict) -> list:
    """Project a filtered, ordered slice of a related record list."""
    relation = getattr(record, source.get('relation', ''), []) or []
    where = source.get('where')
    if isinstance(where, dict):
        where = [{'field': key, 'op': 'eq', 'value': value}
                 for key, value in where.items()]
    selected = []
    for item in relation:
        matched = True
        for condition in where or []:
            value = getattr(item, condition.get('field'), None)
            target = condition.get('value')
            if target is None and condition.get('param'):
                target = params.get(condition['param'])
            op = condition.get('op', 'eq')
            if op == 'in':
                ok = value in (target or [])
            elif op == 'ne':
                ok = value != target
            elif op == 'gte':
                ok = value is not None and value >= target
            elif op == 'lte':
                ok = value is not None and value <= target
            elif op == 'gt':
                ok = value is not None and value > target
            elif op == 'lt':
                ok = value is not None and value < target
            else:
                ok = value == target
            if not ok:
                matched = False
                break
        if matched:
            selected.append(item)
    if source.get('order'):
        for order in reversed(source['order']):
            field_name = order.get('field', 'id')
            selected.sort(
                key=lambda item: (getattr(item, field_name, None) is None,
                                  getattr(item, field_name, None)),
                reverse=str(order.get('dir', 'asc')).lower() == 'desc')
    if source.get('limit'):
        selected = selected[:int(source['limit'])]
    return [_project_fields(item, source.get('fields') or {}, context, params)
            for item in selected]


def _path(value, dotted: str):
    return _lookup(value, dotted) if dotted else value


def _dynamic_value(value, scope: dict):
    """Resolve one field-template node against a dynamic item scope."""
    if isinstance(value, dict):
        if 'expr' in value:
            return safe_eval(value['expr'], scope)
        return {key: _dynamic_value(item, scope) for key, item in value.items()}
    if isinstance(value, list):
        return [_dynamic_value(item, scope) for item in value]
    if isinstance(value, str) and '{{' in value:
        return interpolate(value, {'item': scope.get('item'),
                                   'record': scope.get('record'),
                                   'params': scope.get('params')})
    return value


def _dynamic_fields(spec: dict, record, context: dict, params: dict):
    """Build form fields and values from a record's list source.

    ``through`` resolves a configuration row that holds the list; ``source``
    names the list attribute; ``fields`` is a per-item template and ``append``
    holds trailing fields. ``values`` maps output keys to item expressions.
    """
    if record is None:
        return [], {}
    container = record
    through = spec.get('through')
    if through:
        model = _model(through['model'])
        match_field = through.get('match_field', 'name')
        record_field = through.get('record_field')
        lookup_value = getattr(record, record_field, None) if record_field else None
        if lookup_value not in (None, ''):
            container = model.query.filter(
                getattr(model, match_field) == lookup_value).first()
        else:
            container = None
    items = []
    if container is not None and spec.get('source'):
        source = getattr(container, spec['source'], None)
        items = source if isinstance(source, list) else []
    if not items and spec.get('default'):
        items = list(spec['default'])

    fields = []
    values = {}
    for item in items:
        item = item if isinstance(item, dict) else {'value': item}
        scope = expression_scope(params=params, context=context)
        scope.update({'record': record, 'item': item, 'items': items})
        for template in spec.get('fields') or []:
            fields.append(_dynamic_value(template, scope))
        for entry in spec.get('values') or []:
            key = _dynamic_value(entry.get('key'), scope)
            if key:
                values[key] = _dynamic_value(entry.get('source'), scope)
    append_scope = expression_scope(params=params, context=context)
    append_scope.update({'record': record, 'item': {}, 'items': items})
    for template in spec.get('append') or []:
        fields.append(_dynamic_value(template, append_scope))
    return fields, values


def _relation_clause(model, field_name: str, build):
    """Build a filter clause for ``model`` or a one-level relation path."""
    parts = field_name.split('.')
    if len(parts) == 1:
        column = getattr(model, parts[0], None)
        return build(column) if column is not None else None
    relation = getattr(model, parts[0], None)
    if relation is None or not hasattr(relation, 'property'):
        return None
    related = relation.property.mapper.class_
    column = getattr(related, parts[1], None)
    if column is None:
        return None
    return relation.has(build(column))


def _compare(column, op: str, value):
    if op == 'ne':
        return column != value
    if op == 'like':
        return column.ilike(f'%{value}%')
    if op == 'in':
        values = value if isinstance(value, list) else [value]
        return column.in_(values)
    if op == 'gte':
        return column >= value
    if op == 'lte':
        return column <= value
    if op == 'gt':
        return column > value
    if op == 'lt':
        return column < value
    return column == value


def _relation_exists_clause(model, item: dict, params: dict):
    relation = getattr(model, item.get('field'), None)
    if relation is None or not hasattr(relation, 'property'):
        return None
    related = relation.property.mapper.class_
    clauses = []
    for condition in item.get('where') or []:
        column = getattr(related, condition.get('field'), None)
        if column is None:
            continue
        value = condition.get('value')
        if value is None and condition.get('param'):
            value = params.get(condition['param'])
        clauses.append(_compare(column, condition.get('op', 'eq'), value))
    from sqlalchemy import and_
    predicate = and_(*clauses) if clauses else True
    if item.get('mode') == 'empty':
        return ~relation.any(predicate)
    return relation.any(predicate)


def _filter_clause(item: dict, model, context: dict, params: dict):
    """Build one filter clause, or ``None`` when the filter is inactive."""
    if item.get('mode') in ('exists', 'empty'):
        return _relation_exists_clause(model, item, params)
    field_name = item.get('field')
    if not field_name:
        return None
    if len(field_name.split('.')) == 1:
        column = _path(model, field_name)
        if column is None:
            return None
    if item.get('op') in ('column_lte', 'column_gte'):
        other = getattr(model, item.get('other'), None)
        if other is None:
            return None
        return column <= other if item.get('op') == 'column_lte' else column >= other
    if item.get('op') == 'in_query':
        query_spec = item.get('query') or {}
        query_model = _model(query_spec.get('model') or item.get('model'))
        sub = db.session.query(getattr(query_model, item.get('column', 'id')))
        for filter_item in query_spec.get('filters') or item.get('filters') or []:
            sub = _query_filter(sub, filter_item, query_model, context, params)
        return column.in_(sub)
    source = item.get('param')
    if item.get('context'):
        value = (context.get('session') or {}).get(item['context'])
        if value in (None, ''):
            value = params.get(item['context'])
    elif source:
        value = params.get(source)
    elif 'value' in item:
        value = item.get('value')
    else:
        value = None
    if value in (None, '') and 'default_expr' in item:
        value = safe_eval(item['default_expr'],
                          {'params': params, 'context': context,
                           'data': params})
    if value in (None, '') and 'default' in item:
        value = item.get('default')
    if item.get('all_if_patient_context'):
        patient_context = (context.get('session') or {}).get('patient_context_id')
        if patient_context and not params.get(item.get('param')):
            return None
    skip = {str(entry) for entry in (item.get('skip') or [])}
    if value is None or str(value) in skip:
        return None
    if item.get('map'):
        value = item['map'].get(str(value), value)
    op = item.get('op', 'eq')
    if op == 'period':
        today = date.today()
        if value == 'today':
            start, end = today, today + timedelta(days=1)
        elif value == 'week':
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=7)
        elif value == 'upcoming':
            start, end = today, None
        else:
            return None
        if end is not None:
            from sqlalchemy import and_
            return and_(column >= start, column < end)
        return column >= start

    def build(column):
        if column is None:
            return None
        if op == 'eq':
            return column == value
        if op == 'ne':
            return column != value
        if op == 'like':
            return column.ilike(f'%{value}%')
        if op == 'in':
            values = value if isinstance(value, list) else [value]
            return column.in_(values)
        if op == 'gte':
            return column >= value
        if op == 'lte':
            return column <= value
        if op == 'gt':
            return column > value
        if op == 'lt':
            return column < value
        if op == 'within':
            windows = item.get('windows') or {
                '24h': {'hours': 24}, '48h': {'hours': 48},
                '72h': {'hours': 72}, '7d': {'days': 7},
                '30d': {'days': 30},
            }
            window = windows.get(str(value))
            if not window:
                return None
            return column >= datetime.now() - timedelta(**window)
        if op == 'column_lte':
            other = getattr(model, item.get('other'), None)
            return column <= other if other is not None else None
        if op == 'column_gte':
            other = getattr(model, item.get('other'), None)
            return column >= other if other is not None else None
        if op in ('date', 'date_eq'):
            from sqlalchemy import func
            day = (date.today() if str(value).lower() == 'today'
                   else _as_date(value))
            return func.date(column) == day if day is not None else None
        return None

    return _relation_clause(model, field_name, build)


def _query_filter(query, item: dict, model, context: dict, params: dict):
    if item.get('any'):
        from sqlalchemy import or_
        clauses = [clause for clause in (
            _filter_clause(sub, model, context, params)
            for sub in item['any']) if clause is not None]
        return query.filter(or_(*clauses)) if clauses else query
    clause = _filter_clause(item, model, context, params)
    return query.filter(clause) if clause is not None else query


def run_query_spec(spec: dict, context: dict, params: dict | None = None,
                   _skip_service: bool = False):
    """Execute a generic ORM-backed Qrokflow query specification."""
    from sqlalchemy import or_
    params = params or {}
    context = _tenant_context(context)
    from hms.services.qf_permissions import query_permitted
    if not query_permitted(spec.get('key') or '', context.get('actor'), spec):
        raise QFLanguageError('You do not have permission to run this query.')
    _db_crud_guard(spec, context, 'read')
    if not _skip_service:
        from hms.services.qf_services import query_override
        handled, result = query_override(spec, context, params)
        if handled:
            return result
    if spec.get('global_search'):
        from hms.services.qf_search import search as _global_search, suggest as _global_suggest, status as _search_status
        mode = spec.get('global_search')
        if mode == 'suggest':
            return _global_suggest(context, params)
        if mode == 'status':
            return _search_status()
        return _global_search(context, params)
    if spec.get('steps'):
        from hms.services.qf_steps import run_steps
        return run_steps(spec, context, params)
    service = spec.get('service')
    if service:
        from hms.services.qf_domain import is_domain, resolve as resolve_domain
        if is_domain(service):
            name = spec.get('service_name') or spec.get('name') or ''
            func = resolve_domain(service, 'query', name)
        else:
            from hms.services.qf_queries import PYTHON_QUERIES
            func = PYTHON_QUERIES.get(service)
        if func is None:
            raise QFLanguageError(f'Unknown QF query service {service!r}.')
        return func(context, params)
    seeder = spec.get('ensure')
    if seeder == 'catalogs':
        from hms.services.qf_catalogs import ensure_catalogs
        ensure_catalogs()
    elif seeder:
        from hms.services.qf_seeders import run_seeder
        run_seeder(seeder)
    if spec.get('constant'):
        result = {}
        for key, source in spec['constant'].items():
            if isinstance(source, dict):
                if 'param' in source:
                    result[key] = params.get(source['param'], source.get('default'))
                elif 'expr' in source:
                    result[key] = safe_eval(source['expr'], {
                        'params': params, 'context': context, 'data': params})
                else:
                    result[key] = source.get('value')
            else:
                result[key] = source
        return result

    if spec.get('summary'):
        result = {}
        for key, item in spec['summary'].items():
            summary_model = _model(item['model'])
            if summary_model.__name__ in ('Catalog', 'CatalogItem'):
                from hms.services.qf_catalogs import ensure_catalogs
                ensure_catalogs()
            query = db.session.query(summary_model)
            scope_spec = item if item.get('scope') else spec
            query = _db_scope_guard(query, summary_model, scope_spec, context, 'read')
            for filter_item in item.get('filters') or []:
                query = _query_filter(query, filter_item,
                                      _model(item['model']), context, params)
            for field_name, value in (item.get('where') or {}).items():
                query = query.filter(getattr(_model(item['model']), field_name) == value)
            if item.get('sum'):
                from sqlalchemy import func
                column = getattr(_model(item['model']), item['sum'])
                result[key] = float(
                    query.with_entities(
                        func.coalesce(func.sum(column), 0)).scalar() or 0)
            elif item.get('avg'):
                from sqlalchemy import func
                column = getattr(_model(item['model']), item['avg'])
                result[key] = float(
                    query.with_entities(
                        func.coalesce(func.avg(column), 0)).scalar() or 0)
            elif item.get('expr'):
                total = 0.0
                for summary_record in query.all():
                    scope = expression_scope(params=params, context=context)
                    scope['record'] = summary_record
                    value = safe_eval(item['expr'], scope)
                    try:
                        total += float(value or 0)
                    except (TypeError, ValueError):
                        continue
                result[key] = total
            else:
                result[key] = query.count()
        for key, source in (spec.get('computed') or {}).items():
            expression = source.get('expr') if isinstance(source, dict) else source
            result[key] = safe_eval(expression, {**result, 'params': params,
                                                 'context': context})
        return result

    if spec.get('compose'):
        result = {}
        for key, section in spec['compose'].items():
            value = run_query_spec(section, context, params)
            if spec.get('flatten_compose') and isinstance(value, dict):
                result.update(value)
            else:
                result[key] = value
        return result

    if spec.get('switch'):
        switch = spec['switch']
        chosen = params.get(switch.get('param'), switch.get('default'))
        cases = switch.get('cases') or {}
        section = cases.get(chosen) or cases.get(switch.get('default'))
        return run_query_spec(section, context, params) if section else {}

    if spec.get('series'):
        series_spec = spec['series']
        model = _model(series_spec['model'])
        query = db.session.query(model)
        query = _db_scope_guard(query, model, series_spec if series_spec.get('scope') else spec, context, 'read')
        for item in series_spec.get('filters') or []:
            query = _query_filter(query, item, model, context, params)
        for order in series_spec.get('order') or []:
            column = getattr(model, order.get('field'), None)
            if column is not None:
                query = query.order_by(
                    column.desc()
                    if str(order.get('dir', 'asc')).lower() == 'desc'
                    else column.asc())
        records = query.all()
        if series_spec.get('limit'):
            records = records[:int(series_spec['limit'])]
        x_field = series_spec.get('x', 'created_at')
        series = []
        for metric in series_spec.get('metrics') or []:
            fields = metric.get('fields') or [metric.get('field')]
            points = []
            for record in records:
                raw = None
                for field_name in fields:
                    if not field_name:
                        continue
                    value = _path(record, field_name)
                    if value not in (None, ''):
                        raw = value
                        break
                try:
                    y = float(str(raw).replace(',', '').strip())
                except (TypeError, ValueError):
                    continue
                points.append({
                    'x': _format_value(_path(record, x_field), 'datetime',
                                       {}, context),
                    'y': y,
                })
            if points:
                key = metric.get('key') or (fields[0] if fields else 'value')
                series.append({
                    'key': key,
                    'label': metric.get('label', _title(key)),
                    'unit': metric.get('unit', ''),
                    'color': metric.get('color'),
                    'points': points,
                    'latest_value': points[-1]['y'],
                    'latest_at': points[-1]['x'],
                })
        return {'series': series, 'sample_count': len(records),
                'period': params.get(series_spec.get('period_param', 'period')),
                'patient': params.get('patient_id')}

    if spec.get('union'):
        union_spec = spec['union']
        rows = []
        for source in union_spec.get('sources') or []:
            section = {key: value for key, value in source.items()
                       if key not in ('kind', 'source')}
            section.setdefault('paginate', False)
            if union_spec.get('source_limit') and not section.get('limit'):
                section['limit'] = union_spec['source_limit']
            section_rows = run_query_spec(section, context, params)
            if isinstance(section_rows, dict):
                section_rows = section_rows.get('rows') or []
            kind = source.get('kind') or source.get('source')
            for row in section_rows:
                if isinstance(row, dict):
                    row.setdefault('kind', kind)
                    rows.append(row)
        for order in reversed(union_spec.get('order') or []):
            field_name = order.get('field', 'when')
            rows.sort(key=lambda row: (row.get(field_name) is None,
                                       str(row.get(field_name) or '')),
                      reverse=str(order.get('dir', 'asc')).lower() == 'desc')
        if union_spec.get('limit'):
            rows = rows[:int(union_spec['limit'])]
        return rows

    if spec.get('board'):
        board = spec['board']
        model = _model(board['model'])
        query = db.session.query(model)
        query = _db_scope_guard(query, model, board if board.get('scope') else spec, context, 'read')
        for item in board.get('filters') or []:
            query = _query_filter(query, item, model, context, params)
        group_by = board.get('group_by', 'zone')
        lanes = []
        lane_index = {}
        for lane in board.get('lanes') or []:
            entry = {'key': str(lane.get('value', '')),
                     'label': lane.get('label', lane.get('value', '')),
                     'color': lane.get('color', 'secondary'),
                     'empty': lane.get('empty', 'Empty'), 'items': []}
            lanes.append(entry)
            lane_index[entry['key']] = entry
        for record in query.all():
            key = str(_path(record, group_by) or '')
            lane = lane_index.get(key)
            if lane is None:
                lane = {'key': key, 'label': _title(key) or 'Unassigned',
                        'color': 'secondary', 'empty': 'Empty', 'items': []}
                lanes.append(lane)
                lane_index[key] = lane
            item = {'id': _path(record, 'id')}
            scope = expression_scope(params=params, context=context)
            scope['record'] = record
            for out_key, source in (board.get('item') or {}).items():
                if isinstance(source, str):
                    item[out_key] = _path(record, source)
                elif isinstance(source, dict):
                    if 'expr' in source:
                        item[out_key] = safe_eval(source['expr'], scope)
                    else:
                        value = _path(record, source.get('field'))
                        if value in (None, '') and 'default' in source:
                            value = source['default']
                        item[out_key] = _format_value(
                            value, source.get('format'), source, context)
                else:
                    item[out_key] = source
            lane['items'].append(item)
        stats = {}
        for name, section in (board.get('stats') or {}).items():
            if (isinstance(section, dict) and section.get('model')
                    and not any(key in section for key in
                                ('summary', 'rows', 'single', 'counts'))):
                stat_model = _model(section['model'])
                stat_query = db.session.query(stat_model)
                stat_query = _db_scope_guard(stat_query, stat_model, section if section.get('scope') else spec, context, 'read')
                for item in section.get('filters') or []:
                    stat_query = _query_filter(stat_query, item, stat_model,
                                               context, params)
                stats[name] = stat_query.count()
            else:
                stats[name] = run_query_spec(section, context, params)
        return {'lanes': lanes, 'stats': stats}

    if spec.get('expand'):
        expand = spec['expand']
        model = _model(expand['model'])
        query = db.session.query(model)
        for item in expand.get('filters') or []:
            query = _query_filter(query, item, model, context, params)
        for order in expand.get('order') or []:
            column = getattr(model, order.get('field'), None)
            if column is not None:
                query = query.order_by(
                    column.desc()
                    if str(order.get('dir', 'asc')).lower() == 'desc'
                    else column.asc())
        rows = []
        for record in query.all():
            values = {'id': getattr(record, 'id', None),
                      'name': getattr(record, 'name', None)}
            for out_key, source in (expand.get('fields') or {}).items():
                values[out_key] = _path(record, source)
            for entry in expand.get('each') or []:
                if isinstance(entry, dict):
                    values['perm'] = entry.get('value')
                    values['perm_label'] = entry.get(
                        'label', _title(entry.get('value')))
                else:
                    values['perm'] = entry
                    values['perm_label'] = _title(entry)
                values['each'] = entry
                rows.append({
                    'value': _expand_format(
                        expand.get('value', '{id}_{perm}'), values),
                    'label': _expand_format(
                        expand.get('label', '{name} · {perm}'), values),
                })
        return rows

    if spec.get('aggregate'):
        aggregate = spec['aggregate']
        model = _model(aggregate['model'])
        query = db.session.query(model)
        for item in aggregate.get('filters') or []:
            query = _query_filter(query, item, model, context, params)
        group_field = aggregate.get('group_by', 'id')
        groups = {}
        for record in query.all():
            key = _path(record, group_field)
            if aggregate.get('group_date') and isinstance(key, datetime):
                key = key.date()
            bucket = groups.get(key)
            if bucket is None:
                bucket = {'group': key, 'count': 0, 'sum': 0.0, '_numbers': []}
                groups[key] = bucket
            bucket['count'] += 1
            metric_field = aggregate.get('sum') or aggregate.get('avg')
            if metric_field:
                try:
                    number = float(getattr(record, metric_field, None) or 0)
                except (TypeError, ValueError):
                    number = 0.0
                if aggregate.get('sum'):
                    bucket['sum'] += number
                if aggregate.get('avg'):
                    bucket['_numbers'].append(number)
        result = []
        mapping = aggregate.get('rows')
        for bucket in groups.values():
            bucket['avg'] = (sum(bucket['_numbers']) / len(bucket['_numbers'])
                             if bucket['_numbers'] else 0)
            if isinstance(mapping, dict):
                mapped = {}
                for out_key, source in mapping.items():
                    if isinstance(source, str) and source in bucket:
                        mapped[out_key] = bucket[source]
                    elif isinstance(source, str):
                        mapped[out_key] = safe_eval(source, dict(bucket))
                    elif isinstance(source, dict) and 'expr' in source:
                        mapped[out_key] = safe_eval(source['expr'], dict(bucket))
                    else:
                        mapped[out_key] = source
            else:
                mapped = {'key': bucket['group'], 'count': bucket['count']}
                if aggregate.get('sum'):
                    mapped['sum'] = bucket['sum']
                if aggregate.get('avg'):
                    mapped['avg'] = bucket['avg']
            result.append(mapped)
        for order in reversed(aggregate.get('order') or []):
            field_name = order.get('field', 'count')
            result.sort(
                key=lambda row: (row.get(field_name) is None,
                                 row.get(field_name)),
                reverse=str(order.get('dir', 'asc')).lower() == 'desc')
        if aggregate.get('limit'):
            result = result[:int(aggregate['limit'])]
        return result

    if spec.get('context'):
        context_spec = spec['context']
        record = _lookup_record(context_spec.get('model'),
                                context_spec.get('lookup') or {}, params)
        if record is None:
            return {}
        scope = expression_scope(params=params, context=context)
        scope['record'] = record

        def _context_value(item, literal=False):
            if literal:
                return item
            if isinstance(item, dict):
                if 'expr' in item:
                    return safe_eval(item['expr'], scope)
                if 'field' in item:
                    return _path(record, item['field'])
                return item.get('value')
            if isinstance(item, str):
                return _path(record, item)
            return item

        return {
            'label': _context_value(context_spec.get('label'), literal=True),
            'value': _context_value(context_spec.get('value')),
            'meta': [{'label': item.get('label', ''),
                      'value': _context_value(item)}
                     for item in (context_spec.get('meta') or [])],
        }

    if spec.get('dynamic_fields'):
        dynamic = spec['dynamic_fields']
        record = _lookup_record(dynamic.get('model'),
                                dynamic.get('lookup') or {}, params)
        fields, _ = _dynamic_fields(dynamic, record, context, params)
        return fields

    model_spec = spec.get('model') or (spec.get('single') or {}).get('model')
    if not model_spec:
        raise QFLanguageError('Query specification needs a model.')
    model = _resolve_model(model_spec, params)
    if model is None:
        if spec.get('single'):
            return {}
        return ([] if spec.get('paginate') is False or spec.get('rows_only')
                else {'rows': [], 'total': 0, 'page': 1, 'pages': 1})
    if model.__name__ in ('Catalog', 'CatalogItem'):
        from hms.services.qf_catalogs import ensure_catalogs
        ensure_catalogs()

    if spec.get('single'):
        single = spec['single']
        lookup = single.get('lookup') or {}
        value = params.get(lookup.get('param', 'id'))
        record = None
        if value not in (None, ''):
            try:
                record = db.session.get(model, int(value))
            except (TypeError, ValueError):
                record = None
        if record is None and single.get('resolve'):
            filters = {}
            for item in single['resolve']:
                value = params.get(item.get('param'))
                if value not in (None, ''):
                    filters[item.get('field', 'id')] = value
            if filters:
                query = model.query.filter_by(**filters)
                query = _db_scope_guard(query, model, spec, context, 'read')
                for order in single.get('order') or []:
                    column = getattr(model, order.get('field'), None)
                    if column is not None:
                        query = query.order_by(
                            column.desc()
                            if str(order.get('dir', 'asc')).lower() == 'desc'
                            else column.asc())
                record = query.first()
        if record is not None:
            _db_record_access_guard(spec, context, record, 'read')
        context_record = None
        if single.get('context_model') and params.get(single.get('context_param', 'id')):
            context_record = _lookup_record(
                single['context_model'],
                {'param': single.get('context_param', 'id')}, params, context)
        values = {}
        for key, source in (single.get('defaults') or {}).items():
            if isinstance(source, dict) and 'param' in source:
                values[key] = params.get(source['param'], source.get('default'))
            elif isinstance(source, dict) and 'expr' in source:
                values[key] = safe_eval(source['expr'], {
                    'params': params, 'context': context})
            else:
                values[key] = source
        scope = {'record': record, 'row': {}, 'params': params,
                 'context': context,
                 single.get('context_as', 'context_record'): context_record}
        for key, source in (spec.get('rows') or {}).items():
            if isinstance(source, str):
                value = _path(record, source) if record is not None else None
            elif isinstance(source, dict):
                if 'relation' in source:
                    value = (_relation_rows(source, record, context, params)
                             if record is not None else [])
                elif 'expr' in source:
                    value = safe_eval(source['expr'], scope)
                else:
                    value = (_path(record, source.get('field'))
                             if record is not None else None)
                    if value in (None, '') and source.get('fallback_field'):
                        value = _path(record, source['fallback_field'])
                    if value in (None, '') and 'default' in source:
                        value = source['default']
                    value = _format_value(value, source.get('format'),
                                          source, context)
            else:
                value = source
            if value not in (None, '') or key not in values:
                values[key] = value
        for key, source in (spec.get('relations') or {}).items():
            values[key] = (_relation_rows(source, record, context, params)
                           if record is not None else [])
        for key, source in (spec.get('counts') or {}).items():
            relation = (getattr(record, source.get('relation', key), []) or []
                        if record is not None else [])
            where = source.get('where') or {}
            values[key] = sum(
                1 for item in relation
                if all(getattr(item, name, None) == value
                       for name, value in where.items()))
        for key, source in (spec.get('relation_aggregates') or {}).items():
            values[key] = _relation_aggregate(record, source, context, params)
        for key, source in (spec.get('lookups') or {}).items():
            values[key] = (_row_lookup(source, record, context, params)
                           if record is not None else {})
        dynamic = spec.get('dynamic')
        if dynamic:
            dynamic_fields, dynamic_values = _dynamic_fields(
                dynamic, record, context, params)
            values.update(dynamic_values)
            values[dynamic.get('fields_key', 'fields')] = dynamic_fields
        if spec.get('record_fields') is not None and record is not None:
            table = _meta_table(spec['record_fields'], params)
            values['id'] = getattr(record, 'id', None)
            for field in sorted(
                    [item for item in (table.fields if table else [])
                     if not getattr(item, 'is_deleted', False)],
                    key=lambda item: (item.display_order or 0, item.name)):
                values[field.display_name] = _path(record, field.name)
        for key, source in (spec.get('computed') or {}).items():
            expression = source.get('expr') if isinstance(source, dict) else source
            scope = expression_scope(values, params=params, context=context)
            scope['record'] = record
            values[key] = safe_eval(expression, scope)
        return values

    query = db.session.query(model)
    query = _db_scope_guard(query, model, spec, context, 'read')
    for item in spec.get('filters') or []:
        query = _query_filter(query, item, model, context, params)
    search = spec.get('search') or []
    if spec.get('search_from') is not None:
        table = _meta_table(spec['search_from'], params)
        search = list(search) + [field.name for field in
                                 _field_rows(table, 'is_searchable')]
    term = params.get(spec.get('search_param', 'q'))
    if search and term:
        clauses = []
        for field_name in search:
            clause = _relation_clause(
                model, field_name, lambda column: column.ilike(f'%{term}%'))
            if clause is not None:
                clauses.append(clause)
        if clauses:
            query = query.filter(or_(*clauses))
    total = query.count()
    facets = {}
    if spec.get('facets'):
        from sqlalchemy import func as _func
        for facet in spec.get('facets') or []:
            if not isinstance(facet, dict):
                continue
            field_name = facet.get('field')
            facet_col = _path(model, field_name) if field_name else None
            if facet_col is None:
                continue
            fq = db.session.query(model)
            for item in spec.get('filters') or []:
                fq = _query_filter(fq, item, model, context, params)
            if search and term:
                fclauses = []
                for fname in search:
                    clause = _relation_clause(
                        model, fname, lambda column, _t=term: column.ilike(f'%{_t}%'))
                    if clause is not None:
                        fclauses.append(clause)
                if fclauses:
                    fq = fq.filter(or_(*fclauses))
            facet_rows = fq.with_entities(
                facet_col.label('value'), _func.count().label('count')
            ).group_by(facet_col).all()
            options = []
            for value, count in facet_rows:
                if value in (None, ''):
                    continue
                options.append({'value': str(value), 'label': str(value), 'count': int(count)})
            catalog = facet.get('catalog')
            if catalog:
                try:
                    from hms.services.qf_catalogs import ensure_catalogs
                    from hms.services.qf_models import get_model as _gm
                    ensure_catalogs()
                    CatalogModel = _gm('Catalog')
                    cat = CatalogModel.query.filter_by(key=catalog).first() if CatalogModel else None
                    label_map = {(it.code or it.name): it.name for it in (cat.items if cat else []) if it.is_active}
                    for opt in options:
                        opt['label'] = label_map.get(opt['value'], opt['label'])
                except Exception:
                    pass
            facets[field_name] = {
                'field': field_name,
                'label': facet.get('label') or field_name.replace('_', ' ').title(),
                'options': options,
            }
    for order in spec.get('order') or []:
        column = _path(model, order.get('field')) if isinstance(order, dict) else None
        if column is not None:
            query = query.order_by(column.desc() if str(
                order.get('dir', 'asc')).lower() == 'desc' else column.asc())
    if spec.get('chips'):
        chips = spec['chips']
        groups = []
        name_field = chips.get('name_field', 'name')
        suffix = chips.get('name_suffix') or {}
        details_specs = chips.get('details') or []
        join = chips.get('join', ' · ')
        records = query.all()
        for group_key, group in (chips.get('groups') or {}).items():
            items = []
            for record in records:
                if str(_path(record, chips.get('group_by', 'category'))) != str(group_key):
                    continue
                name = _path(record, name_field) or ''
                if suffix.get('field'):
                    suffix_value = _path(record, suffix['field'])
                    if suffix_value not in (None, ''):
                        name = f"{name}{suffix.get('prefix', ' · ')}{suffix_value}"
                details = []
                for detail in details_specs:
                    value = _path(record, detail.get('field'))
                    if value in (None, ''):
                        continue
                    value = _format_value(value, detail.get('format'), detail, context)
                    details.append(f"{detail.get('label')}: {value}" if detail.get('label') else str(value))
                items.append({'name': name,
                              'variant': group.get('variant', 'secondary'),
                              'details': join.join(details)})
            groups.append({'label': group.get('label', group_key),
                           'items': items})
        return groups

    paginate_spec = spec.get('paginate')
    paginate = paginate_spec if isinstance(paginate_spec, dict) else {}
    page = max(int(params.get(paginate.get('page_param', 'page')) or 1), 1)
    size = int(paginate.get('size') or 20)
    if spec.get('distinct'):
        records = _dedupe_records(query.all(), spec['distinct'])
        total = len(records)
        if paginate_spec is not False:
            records = records[(page - 1) * size:page * size]
        elif spec.get('limit'):
            records = records[:int(spec['limit'])]
    else:
        if paginate_spec is not False:
            query = query.offset((page - 1) * size).limit(size)
        elif spec.get('limit'):
            query = query.limit(int(spec['limit']))
        records = query.all()
    rows = []
    for record in records:
        rendered = {}
        mapping = spec.get('rows') or {}
        if spec.get('fields_from') is not None:
            table = _meta_table(spec['fields_from'], params)
            if isinstance(mapping, list):
                mapping = {item.get('as') or item.get('field'): item
                           for item in mapping}
            mapping = dict(mapping)
            mapping.setdefault('id', 'id')
            for field in _field_rows(table, 'is_visible_in_list'):
                mapping.setdefault(field.name, field.name)
        if isinstance(mapping, list):
            mapping = {item.get('as') or item.get('field'): item for item in mapping}
        for key, source in mapping.items():
            if isinstance(source, str):
                rendered[key] = _path(record, source)
            elif isinstance(source, dict):
                if 'relation' in source:
                    rendered[key] = _relation_rows(source, record, context, params)
                elif 'expr' in source:
                    scope = expression_scope(rendered, params=params,
                                             context=context)
                    scope['record'] = record
                    rendered[key] = safe_eval(source['expr'], scope)
                else:
                    value = _path(record, source.get('field'))
                    if value in (None, '') and source.get('fallback_field'):
                        value = _path(record, source['fallback_field'])
                    if value in (None, '') and 'default' in source:
                        value = source['default']
                    rendered[key] = _format_value(value, source.get('format'),
                                                  source, context)
        for key, source in (spec.get('counts') or {}).items():
            relation = getattr(record, source.get('relation', key), []) or []
            where = source.get('where') or {}
            rendered[key] = sum(
                1 for item in relation
                if all(getattr(item, name, None) == value
                       for name, value in where.items()))
        for key, source in (spec.get('relation_aggregates') or {}).items():
            rendered[key] = _relation_aggregate(record, source, context, params)
        for key, source in (spec.get('json_rows') or {}).items():
            value = _path(record, source.get('field'))
            if isinstance(value, dict):
                value = [value]
            items = []
            for item in value or []:
                if not isinstance(item, dict):
                    items.append({'value': item})
                    continue
                mapped = {}
                for out_key, field_spec in (source.get('fields') or {}).items():
                    if isinstance(field_spec, str):
                        mapped[out_key] = item.get(field_spec)
                    elif isinstance(field_spec, dict):
                        mapped[out_key] = item.get(field_spec.get('field'))
                    else:
                        mapped[out_key] = field_spec
                items.append(mapped)
            rendered[key] = items
        for key, source in (spec.get('aggregates') or {}).items():
            relation = getattr(record, source.get('relation', key), []) or []
            where = source.get('where') or {}
            selected = [item for item in relation
                        if all(getattr(item, name, None) == value
                               for name, value in where.items())]
            if not selected:
                rendered[key] = None
                continue
            order_field = source.get('order_by', 'logged_at')
            chosen = max(selected, key=lambda item: getattr(
                item, order_field, None) or datetime.min)
            field_name = source.get('field')
            value = getattr(chosen, field_name, None) if field_name else chosen
            rendered[key] = _format_value(value, source.get('format'),
                                          source, context)
        for key, source in (spec.get('relations') or {}).items():
            rendered[key] = _relation_rows(source, record, context, params)
        for key, source in (spec.get('lookups') or {}).items():
            rendered[key] = _row_lookup(source, record, context, params)
        for key, source in (spec.get('computed') or {}).items():
            expression = source.get('expr') if isinstance(source, dict) else source
            scope = expression_scope(rendered, params=params, context=context)
            scope['record'] = record
            rendered[key] = safe_eval(expression, scope)
        row_class = spec.get('row_class')
        if row_class:
            scope = expression_scope(rendered, params=params, context=context)
            scope['record'] = record
            if safe_eval(row_class.get('expr'), scope):
                rendered['_row_class'] = row_class.get('value', '')
        rows.append(rendered)
    for item in spec.get('prepend_rows') or []:
        if isinstance(item, dict):
            rows.insert(0, dict(item))
    for item in spec.get('extra_rows') or []:
        if isinstance(item, dict):
            rows.append(dict(item))
    post_filters = spec.get('post_filters') or []
    if post_filters:
        kept = []
        for row in rows:
            keep = True
            for item in post_filters:
                value = params.get(item.get('param'), item.get('default'))
                skip = {str(entry) for entry in (item.get('skip') or [])}
                if str(value) in skip:
                    continue
                if not safe_eval(item.get('expr'), expression_scope(
                        row, params=params, context=context)):
                    keep = False
                    break
            if keep:
                kept.append(row)
        rows = kept
        total = len(rows)
    if spec.get('fallback') and not rows:
        condition = spec.get('fallback_when')
        if not condition or safe_eval(
                condition.get('expr') if isinstance(condition, dict)
                else condition,
                {'params': params, 'context': context}):
            return run_query_spec(spec['fallback'], context, params)
    if spec.get('paginate') is False or spec.get('rows_only'):
        if facets:
            return {'rows': rows, 'facets': facets, 'total': total}
        return rows
    result = {'rows': rows, 'total': total, 'page': page,
              'pages': max((total + size - 1) // size, 1)}
    if facets:
        result['facets'] = facets
    return result


# ---------------------------------------------------------------------------
# Command specifications
# ---------------------------------------------------------------------------

def _transform(value, name: str | None, spec: dict | None = None):
    if not name:
        return value
    if name in ('choices', 'coerce'):
        allowed = (spec or {}).get('allowed') or (spec or {}).get('values') or []
        fallback = (spec or {}).get('fallback')
        return value if value in allowed else fallback
    if name in ('strip', 'trim'):
        return str(value or '').strip()
    if name == 'lower':
        return str(value or '').lower()
    if name == 'upper':
        return str(value or '').upper()
    if name == 'title':
        return _title(value)
    if name == 'slug':
        return re.sub(r'[^a-z0-9]+', '_', str(value or '').lower()).strip('_')
    if name == 'int':
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
    if name == 'int_or_none':
        if value in (None, '', '0', 0):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if name == 'bool':
        return str(value).lower() in ('1', 'true', 'on', 'yes', 'y')
    if name == 'none':
        return value or None
    if name == 'date':
        return _as_date(value)
    if name == 'decimal':
        return _decimal(value)
    return value


def _command_value(source, data: dict, params: dict, context: dict,
                   extra: dict | None = None):
    if isinstance(source, str):
        if source.startswith('$'):
            return params.get(source[1:])
        if source.startswith('='):
            return source[1:]
        return data.get(source)
    if isinstance(source, dict):
        if 'sequence' in source:
            from hms.services.qf_sequences import generate_sequence
            seq_key = source.get('sequence')
            if isinstance(seq_key, dict):
                seq_key = _command_value(seq_key, data, params, context, extra)
            idem_source = source.get('idempotency_key',
                                     source.get('idempotency'))
            if idem_source is None:
                idem = data.get('idempotency_key') or data.get('request_id')
            elif idem_source in (None, ''):
                idem = None
            elif isinstance(idem_source, str) and not idem_source.startswith(('$', '=')):
                idem = idem_source
            else:
                idem = _command_value(idem_source, data, params, context, extra)
            scope_source = source.get('scope')
            if isinstance(scope_source, str) and not scope_source.startswith(('$', '=')):
                scope_value = scope_source
            elif scope_source is None:
                scope_value = None
            else:
                scope_value = _command_value(scope_source, data, params,
                                             context, extra)
            device_source = source.get('device')
            if isinstance(device_source, str) and not device_source.startswith(('$', '=')):
                device_value = device_source
            elif device_source is None:
                device_value = None
            else:
                device_value = _command_value(device_source, data, params,
                                              context, extra)
            return generate_sequence(
                str(seq_key), context=context, data=data, params=params,
                idempotency_key=idem, scope=scope_value,
                device=device_value)
        if 'expr' in source:
            scope = expression_scope(data=data, params=params, context=context)
            scope.update(extra or {})
            return safe_eval(source['expr'], scope)
        if 'param' in source:
            return data.get(source['param'], params.get(source['param']))
        if 'collect' in source:
            config = source['collect'] or {}
            prefix = config.get('prefix', '')
            return {key[len(prefix):]: value
                    for key, value in data.items()
                    if key.startswith(prefix) and value not in (None, '')}
        if 'source' in source:
            config = source['source'] or {}
            model = _model(config.get('model'))
            lookup = {}
            for key, val in (config.get('match') or {}).items():
                lookup[key] = _command_value(val, data, params, context, extra)
            record = (model.query.filter_by(**lookup).first()
                      if model is not None else None)
            if record is None:
                return source.get('default')
            return getattr(record, config.get('field'), source.get('default'))
        if 'field' in source:
            value = data.get(source['field'])
            if value in (None, '') and 'default' in source:
                return source['default']
            return value
        if 'value' in source:
            return source['value']
    return source


def run_command_spec(spec: dict, context: dict, data: dict,
                     _skip_service: bool = False,
                     _skip_repeat: bool = False) -> dict:
    """Execute a generic create/update/transition/delete command."""
    context = _tenant_context(context)
    from hms.services.qf_permissions import command_permitted
    if not command_permitted(spec, context.get('actor')):
        raise QFLanguageError('You do not have permission to perform this action.')
    bulk = spec.get('bulk') or {}
    if bulk:
        items = run_query_spec(bulk.get('from') or {}, context, data) or []
        if not isinstance(items, list):
            items = []
        bulk_model = _model(spec['model'])
        _require_tenant_for_model(bulk_model, context, 'write')
        bulk_as = bulk.get('as') or 'item'
        updated = 0
        for item in items:
            item_data = dict(data)
            item_data[bulk_as] = item
            record = db.session.get(bulk_model, int(item.get('id')))
            if record is None:
                continue
            try:
                _assert_record_tenant(record, context, 'write')
            except QFLanguageError:
                continue
            for attribute, source in (bulk.get('fields') or {}).items():
                value = _command_value(source, item_data, item_data, context)
                if isinstance(source, dict):
                    value = _transform(value, source.get('transform'), source)
                setattr(record, attribute, value)
            updated += 1
        header = bulk.get('header')
        if header:
            header_model = _model(header['model'])
            header_id = data.get(header.get('param') or 'id')
            header_record = (db.session.get(header_model, int(header_id))
                             if header_id not in (None, '') else None)
            if header_record is not None:
                for attribute, source in (header.get('fields') or {}).items():
                    value = _command_value(source, data, data, context)
                    if isinstance(source, dict):
                        value = _transform(value, source.get('transform'), source)
                    setattr(header_record, attribute, value)
        db.session.flush()
        return {'updated': updated}

    repeat = spec.get('repeat') or {}
    if repeat and not _skip_repeat:
        param = repeat.get('param') or ''
        values = data.get(param) or []
        if isinstance(values, str):
            values = [part.strip() for part in values.split(',') if part.strip()]
        shared = {}
        base = {key: value for key, value in spec.items() if key != 'repeat'}
        results = []
        parent_spec = repeat.get('parent')
        if parent_spec:
            parent_result = run_command_spec(
                dict(parent_spec), context, data,
                _skip_service=_skip_service, _skip_repeat=True)
            parent_id = None
            if isinstance(parent_result, dict):
                parent_id = parent_result.get('id')
                if parent_id is None:
                    parent_id = next(
                        (value for value in parent_result.values()
                         if isinstance(value, int)), None)
            shared[repeat.get('parent_key') or 'order_id'] = parent_id
        from_spec = repeat.get('from')
        if from_spec:
            values = run_query_spec(from_spec, context, data)
            if not isinstance(values, list):
                values = []
            inner = repeat.get('inner') or {}
            for value in values:
                line_data = dict(data)
                line_data[repeat.get('as') or 'line'] = value
                line_data.update(shared)
                inner_items = None
                if inner:
                    inner_scope = expression_scope(data=line_data, params=line_data,
                                                   context=context)
                    inner_items = _command_value(inner.get('items'), line_data,
                                                 line_data, context)
                    if not isinstance(inner_items, list):
                        inner_items = []
                for inner_value in (inner_items if inner else [None]):
                    item_data = dict(line_data)
                    if inner:
                        item_data[inner.get('as') or 'day'] = inner_value
                    results.append(run_command_spec(
                        base, context, item_data,
                        _skip_service=_skip_service, _skip_repeat=True))
            output = {'created': len(results),
                      'ids': [item.get('id') for item in results
                              if isinstance(item, dict)]}
            output.update(shared)
            for key in ('patient_id', 'encounter_id'):
                if data.get(key) not in (None, ''):
                    output[key] = data.get(key)
            return output
        for value in values:
            item_data = dict(data)
            item_data[repeat.get('as') or param] = value
            item_data.update(shared)
            results.append(run_command_spec(
                base, context, item_data,
                _skip_service=_skip_service, _skip_repeat=True))
        output = {'created': len(results),
                  'ids': [item.get('id') for item in results
                          if isinstance(item, dict)]}
        output.update(shared)
        for key in ('patient_id', 'encounter_id'):
            if data.get(key) not in (None, ''):
                output[key] = data.get(key)
        return output
    params = dict(data)
    law = spec.get('law')
    if law:
        from hms.services.qf_bend import BendError, check_law
        rendered = []
        for item in spec.get('law_args') or []:
            kind = (item.get('type') if isinstance(item, dict) else None) or 'u32'
            raw = item.get('value') if isinstance(item, dict) else item
            value = _command_value(raw, data, params, context) \
                if isinstance(raw, dict) else raw
            rendered.append((kind, value))
        try:
            allowed = check_law(law, rendered)
        except BendError as exc:
            raise QFLanguageError(str(exc)) from exc
        if not allowed:
            raise QFLanguageError(
                spec.get('law_message')
                or 'The domain law refused this write.')
    operation = spec.get('operation', 'create')
    db_operation = ('create' if operation in ('create', 'upsert')
                    else 'update' if operation == 'update'
                    else 'delete' if operation in ('delete', 'soft_delete')
                    else None)
    if db_operation:
        _db_crud_guard(spec, context, db_operation)
    if not _skip_service:
        from hms.services.qf_services import command_override
        handled, result = command_override(spec, context, data)
        if handled:
            return result
    if spec.get('steps'):
        from hms.services.qf_steps import run_steps
        return run_steps(spec, context, data)
    service = spec.get('service')
    if service:
        # The QF spec owns the contract (permission, defaults, required and
        # validate). The Python capability remains the domain connector.
        related = {}
        for name, relation in (spec.get('related') or {}).items():
            value = params.get(relation.get('param'))
            related[name] = (db.session.get(_model(relation['model']), int(value))
                             if value not in (None, '') else None)
        for key, source in (spec.get('defaults') or {}).items():
            if data.get(key) in (None, ''):
                data[key] = _command_value(source, data, params, context, related)
        missing = [name for name in (spec.get('required') or [])
                   if data.get(name) in (None, '')]
        if missing:
            raise QFLanguageError(
                'Missing required fields: ' + ', '.join(missing) + '.')
        validate_scope = expression_scope(data=data, params=params,
                                          context=context)
        validate_scope.update(related)
        for rule in spec.get('validate') or []:
            if not safe_eval(rule.get('expr'), validate_scope):
                raise QFLanguageError(rule.get('message', 'Validation failed.'))
        from hms.services.qf_domain import is_domain, resolve as resolve_domain
        if is_domain(service):
            name = spec.get('service_name') or spec.get('name') or ''
            func = resolve_domain(service, 'command', name)
        else:
            from hms.capabilities.registry import PYTHON_COMMANDS
            func = PYTHON_COMMANDS.get(service)
        if func is None:
            raise QFLanguageError(f'Unknown QF command service {service!r}.')
        result = func(context, data) or {}
        return result if isinstance(result, dict) else {'result': result}
    operation = spec.get('operation', 'create')
    if operation == 'settings':
        from hms.services.qf_models import get_model
        from hms.services.qf_tenancy import tenant_owned, resolve_tenant_context
        SystemSetting = get_model('SystemSetting')
        tid = (context or {}).get('tenant_id')
        if tid in (None, '', 0, '0'):
            tid = resolve_tenant_context((context or {}).get('actor')).tenant_id
        if tenant_owned(SystemSetting) and tid in (None, '', 0, '0'):
            raise QFLanguageError('Tenant context is required to update settings.')
        saved = {}
        for item in spec.get('settings') or []:
            key = item.get('key')
            if not key:
                continue
            value = data.get(key)
            if value in (None, ''):
                continue
            value = str(value).strip()
            if item.get('integer'):
                try:
                    value = str(max(int(value), 0))
                except (TypeError, ValueError) as exc:
                    label = item.get('label') or key.replace('_', ' ').title()
                    raise QFLanguageError(
                        f'{label} must be a whole number.') from exc
            q = SystemSetting.query.filter_by(key=key)
            if tenant_owned(SystemSetting):
                q = q.filter_by(tenant_id=int(tid))
            row = q.first()
            if row is None:
                row = SystemSetting(key=key)
                if tenant_owned(SystemSetting):
                    row.tenant_id = int(tid)
                db.session.add(row)
            else:
                if tenant_owned(SystemSetting) and getattr(row, 'tenant_id', None) not in (None, int(tid)):
                    raise QFLanguageError('Record not found.')
            row.value = value
            if hasattr(row, 'updated_by'):
                row.updated_by = getattr(context.get('actor'), 'id', None)
            saved[key] = value
        db.session.flush()
        if spec.get('audit'):
            from hms.utils import log_audit_event
            log_audit_event(spec['audit'].get('table', 'system_settings'), 0,
                            'UPDATE', new_values=saved,
                            user_id=getattr(context.get('actor'), 'id', None),
                            tenant_id=tid)
        return {'saved': len(saved)}
    if operation == 'session':
        from flask import has_request_context, session as flask_session
        state = spec.get('session') or {}
        if has_request_context():
            for key, source in (state.get('set') or {}).items():
                value = _command_value(source, data, params, context)
                if value in (None, ''):
                    flask_session.pop(key, None)
                else:
                    flask_session[key] = value
            for key in state.get('clear') or []:
                flask_session.pop(key, None)
        return {'set': state.get('set') or {}, 'clear': state.get('clear') or [],
                **{key: data.get(key) for key in ('patient_id', 'encounter_id')
                   if data.get(key) not in (None, '')}}
    model = _model(spec['model'])
    _require_tenant_for_model(model, context, 'write')
    lookup = spec.get('lookup') or {}
    record = None
    if operation != 'create' or spec.get('upsert'):
        lookup_value = _command_value(lookup or {'field': f'{model.__name__.lower()}_id'},
                                      data, params, context)
        if operation == 'create' and spec.get('upsert'):
            upsert_key = spec.get('upsert_key') or []
            if lookup_value not in (None, '') and not upsert_key:
                try:
                    record = db.session.get(model, int(lookup_value))
                except (TypeError, ValueError):
                    record = None
            if record is None and upsert_key:
                filters = {name: data.get(name) for name in upsert_key
                           if data.get(name) not in (None, '')}
                if len(filters) == len(upsert_key):
                    q = model.query.filter_by(**filters)
                    q = _apply_tenant_scope(q, model, context, 'read')
                    record = q.first()
            if record is None:
                for field_name, source in (spec.get('unique') or {}).items():
                    q = model.query.filter_by(
                        **{field_name: _command_value(
                            source, data, params, context)})
                    q = _apply_tenant_scope(q, model, context, 'read')
                    record = q.first()
                    if record is not None:
                        break
        elif lookup_value not in (None, ''):
            try:
                record = db.session.get(model, int(lookup_value))
            except (TypeError, ValueError):
                record = None
        if record is None and operation != 'create':
            raise QFLanguageError(spec.get('not_found', 'Record not found.'))
    if record is not None:
        _action = 'delete' if operation in ('delete', 'soft_delete') else 'edit'
        _db_record_access_guard(spec, context, record, _action)
    related = {}
    for name, relation in (spec.get('related') or {}).items():
        value = params.get(relation.get('param'))
        rel_model = _model(relation['model'])
        rel = None
        if value not in (None, ''):
            try:
                rel = db.session.get(rel_model, int(value))
            except (TypeError, ValueError):
                rel = None
            if rel is not None:
                # Reject cross-tenant references.
                try:
                    _assert_record_tenant(rel, context, 'read')
                except QFLanguageError:
                    raise QFLanguageError(spec.get('not_found', 'Related record not found.'))
            elif value not in (None, ''):
                # missing
                pass
        related[name] = rel
    for key, source in (spec.get('defaults') or {}).items():
        if data.get(key) in (None, ''):
            data[key] = _command_value(source, data, params, context, related)
    missing = [name for name in (spec.get('required') or [])
               if data.get(name) in (None, '')]
    if missing:
        raise QFLanguageError('Missing required fields: ' + ', '.join(missing) + '.')
    validate_row = {k: getattr(record, k, None)
                    for k in (spec.get('validate_fields') or [])}
    validate_scope = expression_scope(data=data, params=params,
                                      context=context, row=validate_row)
    validate_scope.update(related)
    for rule in spec.get('validate') or []:
        if not safe_eval(rule.get('expr'), validate_scope):
            raise QFLanguageError(rule.get('message', 'Validation failed.'))

    if operation in ('delete', 'soft_delete'):
        if record is None:
            return {}
        _db_rule_guard(spec, context, 'delete', resource=record, data=data)
        deleted_id = record.id
        model_name = spec.get('model')
        if operation == 'soft_delete':
            setattr(record, spec.get('active_field', 'is_active'), False)
            db.session.flush()
            try:
                from hms.services.qf_search import sync_model_record
                sync_model_record(model_name, record, deleted=False)
            except Exception:
                pass
        else:
            try:
                from hms.services.qf_search import sync_model_record
                sync_model_record(model_name, record, deleted=True)
            except Exception:
                pass
            db.session.delete(record)
        if spec.get('audit'):
            from hms.utils import log_audit_event
            audit = spec['audit']
            log_audit_event(
                audit.get('table') or model.__tablename__, deleted_id,
                audit.get('action') or 'DELETE',
                new_values={spec.get('active_field', 'is_active'): False},
                user_id=getattr(context.get('actor'), 'id', None))
        return {'deleted': True, 'id': deleted_id}

    key_spec = spec.get('key')
    generated_key = None
    key_field = None
    if key_spec:
        key_field = key_spec.get('field', 'key')
        source_value = data.get(key_spec.get('from', key_field))
        if not source_value:
            source_value = data.get(key_spec.get('fallback', 'name'))
        generated = _transform(source_value, key_spec.get('transform', 'slug'))
        generated = generated or key_spec.get('default', 'record')
        base = generated
        suffix = 2
        while True:
            q = model.query.filter(getattr(model, key_field) == generated)
            q = _apply_tenant_scope(q, model, context, 'read')
            existing = q.first()
            if existing is None or (record is not None and existing.id == record.id):
                break
            generated = f'{base}_{suffix}'
            suffix += 1
        generated_key = generated

    if db_operation in ('create', 'update'):
        _db_rule_guard(spec, context, db_operation, resource=record, data=data)
    created = record is None
    if created:
        record = model()
    field_map = (spec.get('fields') if 'fields' in spec
                 else {k: k for k in data})
    for attribute, source in field_map.items():
        if isinstance(source, dict) and source.get('create_only') and not created:
            continue
        value = _command_value(source, data, params, context,
                               {**related, 'record': record})
        if isinstance(source, dict):
            value = _transform(value, source.get('transform'), source)
        _db_field_guard(spec, context, attribute, record, data)
        setattr(record, attribute, value)
    if generated_key is not None:
        setattr(record, key_field, generated_key)
    for attribute, source in (spec.get('set') or {}).items():
        if isinstance(source, dict):
            value = _command_value(source, data, params, context,
                                   {**related, 'record': record})
        else:
            value = source
            if isinstance(source, str) and (source.startswith('$') or
                                            source.startswith('=') or
                                            source in data):
                value = _command_value(source, data, params, context, related)
            elif isinstance(source, str) and ('{' in source or '(' in source):
                value = safe_eval(source, expression_scope(
                    data=data, params=params, context=context, row={
                        k: getattr(record, k, None)
                        for k in (spec.get('expression_fields') or [])}))
        setattr(record, attribute, value)
    unique = spec.get('unique') or {}
    if unique:
        filters = {}
        for field_name, source in unique.items():
            value = _command_value(source, data, params, context, related)
            if isinstance(source, dict):
                value = _transform(value, source.get('transform'), source)
            filters[field_name] = value
        q = model.query.filter_by(**filters)
        q = _apply_tenant_scope(q, model, context, 'read')
        existing = q.first()
        if existing is not None and (record.id is None or existing.id != record.id):
            raise QFLanguageError(spec.get('unique_error', 'Record already exists.'))
    # Stamp tenant ownership on create (and enforce on tenant-owned models).
    if created:
        try:
            from hms.services.qf_tenancy import tenant_owned
            if tenant_owned(model):
                values = _stamp_tenant(model, {}, context)
                setattr(record, 'tenant_id', values.get('tenant_id'))
        except QFLanguageError:
            raise
        except Exception:
            pass
        db.session.add(record)
    else:
        # Never allow tenant_id mutation.
        try:
            from hms.services.qf_tenancy import tenant_owned
            if tenant_owned(model) and hasattr(record, 'tenant_id'):
                # keep existing tenant_id; ignore any spoofed value
                pass
        except Exception:
            pass
    db.session.flush()
    if created:
        # Usage metering (best-effort, never raises): one rows_created event
        # per declarative-command record creation, inside the caller txn.
        try:
            from hms.services import qf_metering
            qf_metering.record('rows_created', 1, context=context,
                               source='qf_command', ref_type=spec.get('model'),
                               ref_key=getattr(record, 'id', None))
        except Exception:
            pass
    for child in spec.get('children') or []:
        child_scope = expression_scope(data=data, params=params,
                                       context=context)
        child_scope['record'] = record
        child_scope.update(related)
        when = child.get('when')
        if when is not None:
            expression = when.get('expr') if isinstance(when, dict) else when
            if not safe_eval(expression, child_scope):
                continue
        child_model = _model(child['model'])
        unique = child.get('unique') or {}
        if unique:
            filters = {name: _command_value(
                source, data, params, context, {**related, 'record': record})
                for name, source in unique.items()}
            if child_model.query.filter_by(**filters).first() is not None:
                continue
        child_record = child_model()
        for attribute, source in (child.get('fields') or {}).items():
            value = _command_value(source, data, params, context,
                                   {**related, 'record': record})
            if isinstance(source, dict):
                value = _transform(value, source.get('transform'), source)
            setattr(child_record, attribute, value)
        db.session.add(child_record)
        db.session.flush()
    state = spec.get('session')
    if state:
        from flask import has_request_context, session as flask_session
        if has_request_context():
            for key, source in (state.get('set') or {}).items():
                value = _command_value(source, data, params, context,
                                       {**related, 'record': record})
                if value in (None, ''):
                    flask_session.pop(key, None)
                else:
                    flask_session[key] = value
            for key in state.get('clear') or []:
                flask_session.pop(key, None)
    # Generic search-index sync (QF search primitive).
    try:
        from hms.services.qf_search import sync_model_record
        sync_model_record(spec.get('model'), record, deleted=False)
    except Exception:
        pass
    result = {'id': record.id, 'created': created}
    for key, source in (spec.get('result') or {}).items():
        if isinstance(source, str) and source.startswith('row.'):
            result[key] = getattr(record, source[4:], None)
        elif isinstance(source, dict) and 'expr' in source:
            result_scope = expression_scope(data=data, params=params,
                                            context=context)
            result_scope['record'] = record
            result_scope.update(related)
            result[key] = safe_eval(source['expr'], result_scope)
        elif isinstance(source, str) and hasattr(record, source):
            # A bare field name in ``result`` means the saved record's value,
            # e.g. ``form_id: id``. Literal strings that are not attributes
            # remain literals (``message: Form saved.``).
            result[key] = getattr(record, source, None)
        elif isinstance(source, str) and source in data:
            result[key] = data.get(source)
        else:
            result[key] = source
    if spec.get('events'):
        from hms.services.qf_models import get_model
        Encounter = get_model('Encounter')
        from hms.services.events import record_event
        for event in spec['events']:
            event_scope = expression_scope(data=data, params=params,
                                           context=context)
            event_scope['record'] = record
            event_scope.update(related)
            target_spec = event.get('target')
            target = (safe_eval(target_spec['expr'], event_scope)
                      if isinstance(target_spec, dict) and 'expr' in target_spec
                      else target_spec)
            if target in (None, ''):
                continue
            encounter = db.session.get(Encounter, int(target))
            if encounter is None:
                continue
            message = event.get('message')
            if isinstance(message, dict) and 'expr' in message:
                message = safe_eval(message['expr'], event_scope)
            record_event(encounter, event.get('type', 'event'),
                         str(message or ''), context.get('actor'))
    if spec.get('audit'):
        from hms.utils import log_audit_event
        audit = spec['audit']
        audit_values = dict(audit.get('values') or {})
        for key in (audit.get('fields') or []):
            audit_values.setdefault(key, getattr(record, key, None))
        scope = expression_scope(data=data, params=params, context=context)
        scope['record'] = record
        for key, value in list(audit_values.items()):
            if isinstance(value, dict) and 'expr' in value:
                audit_values[key] = safe_eval(value['expr'], scope)
        log_audit_event(
            audit.get('table') or model.__tablename__,
            record.id, audit.get('action') or ('CREATE' if created else 'UPDATE'),
            new_values=audit_values,
            user_id=getattr(context.get('actor'), 'id', None))
    return result
