"""Declarative predicate evaluation shared by server-rendered QF views.

Predicate grammar::

    all: [pred, ...]        every predicate true
    any: [pred, ...]        at least one true
    not: pred               negation
    field/op/value          leaf comparison

``value`` may be a literal or ``{"field": "other"}`` to compare two fields.
"""
from __future__ import annotations


def _lookup(values, path):
    current = values
    for part in str(path).split('.'):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
        if current is None:
            return None
    return current


def _leaf(pred, values):
    field = pred.get('field')
    actual = _lookup(values, field) if field else None
    expected = pred.get('value')
    if isinstance(expected, dict) and 'field' in expected:
        expected = _lookup(values, expected['field'])
    op = str(pred.get('op') or 'eq').lower()
    if op in ('eq', '='):
        return str(actual) == str(expected) if actual is not None else expected in (None, '', False)
    if op in ('ne', '!='):
        return str(actual) != str(expected)
    if op == 'in':
        return str(actual) in {str(item) for item in (expected or [])}
    if op == 'not_in':
        return str(actual) not in {str(item) for item in (expected or [])}
    if op == 'contains':
        return expected is not None and str(expected) in str(actual or '')
    if op == 'truthy':
        return bool(actual)
    if op == 'falsy':
        return not actual
    if op == 'empty':
        return actual in (None, '', [], {})
    if op == 'not_empty':
        return actual not in (None, '', [], {})
    try:
        if op == 'gt':
            return float(actual) > float(expected)
        if op == 'gte':
            return float(actual) >= float(expected)
        if op == 'lt':
            return float(actual) < float(expected)
        if op == 'lte':
            return float(actual) <= float(expected)
    except (TypeError, ValueError):
        return False
    return False


def evaluate(predicate, values):
    """Evaluate a predicate tree against a mapping/object of values."""
    if predicate is None:
        return True
    if isinstance(predicate, bool):
        return predicate
    if isinstance(predicate, list):
        return all(evaluate(item, values) for item in predicate)
    if not isinstance(predicate, dict):
        return bool(predicate)
    if 'all' in predicate:
        return all(evaluate(item, values) for item in predicate['all'] or [])
    if 'any' in predicate:
        return any(evaluate(item, values) for item in predicate['any'] or [])
    if 'not' in predicate:
        return not evaluate(predicate['not'], values)
    return _leaf(predicate, values)
