"""Generic Qrokflow query registry and engine helpers.

This module is core infrastructure: it owns the named-query registry, the
decorators used by external connector packs, and the small helpers the QF
language calls by name. It contains no vertical/job-specific query.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from flask import url_for

from hms.extensions import db

QUERIES: dict[str, Callable] = {}
PYTHON_QUERIES: dict[str, Callable] = {}


class QueryError(Exception):
    """A Qrokflow query is missing or invalid."""


def _tenant_scoped_query(func):
    from functools import wraps

    @wraps(func)
    def wrapper(context, *args, **kwargs):
        from hms.services.qf_tenancy import tenant_runtime
        with tenant_runtime(context):
            return func(context, *args, **kwargs)
    return wrapper


def query(name: str):
    def decorator(func):
        scoped = _tenant_scoped_query(func)
        QUERIES[name] = scoped
        PYTHON_QUERIES[name] = scoped
        return scoped
    return decorator


def domain_query(domain: str, name: str):
    """Register an external connector's query behind a QF ``service:`` spec."""
    def decorator(func):
        from hms.services.qf_domain import register
        scoped = _tenant_scoped_query(func)
        register(domain, 'query', name, scoped)
        QUERIES[name] = scoped
        PYTHON_QUERIES[name] = scoped
        return scoped
    return decorator


def run_query(name: str, context: dict, params: dict | None = None):
    func = QUERIES.get(name)
    if func is None:
        raise QueryError(f'Qrokflow query {name!r} is not registered.')
    from hms.services.qf_permissions import query_permitted
    context = context or {}
    from hms.services.qf_tenancy import tenant_runtime
    with tenant_runtime(context):
        if not query_permitted(name, context.get('actor')):
            raise QueryError('You do not have permission to run this query.')
        return func(context, params or {})


def _value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _summary(value, preferred='description'):
    """Readable one-line summary for clinical JSON values."""
    if isinstance(value, list):
        parts = [_summary(item, preferred) for item in value]
        return ', '.join(str(part) for part in parts if part not in (None, ''))
    if isinstance(value, dict):
        for key in (preferred, 'description', 'name', 'label', 'value', 'title'):
            if value.get(key) not in (None, ''):
                return value[key]
        return ', '.join(f'{key.replace("_", " ")}: {item}'
                         for key, item in value.items() if item not in (None, ''))
    return value


def _deposit_balance(patient_id):
    from sqlalchemy import func
    from hms.services.qf_models import get_model
    Payment = get_model('Payment')
    if Payment is None:
        return 0
    if not patient_id:
        return 0
    deposits = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'deposit').scalar() or 0
    applied = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'payment',
        Payment.method == 'deposit').scalar() or 0
    refunds = db.session.query(func.coalesce(func.sum(Payment.amount), 0)).filter(
        Payment.patient_id == int(patient_id),
        Payment.direction == 'refund').scalar() or 0
    return float(deposits) - float(applied) - float(refunds)


def _resolve_action(action_type, target):
    if not target:
        return '#'
    if action_type == 'route':
        try:
            return url_for(target)
        except Exception:
            return '#'
    if action_type == 'relative':
        return target if target.startswith('/') else '/' + target
    return target
