"""Local-first tenant usage metering, quotas and billing hooks (P1.26).

This module is platform infrastructure: it records usage events/counters in the
local DB, evaluates declarative plan limits, and invokes pluggable billing
adapters. It has no external SaaS dependency; the default adapter is manual/local
and the optional webhook adapter uses the standard library.

When no plan/limits are configured, metering is still recorded (best effort)
and enforcement is a no-op so existing single-tenant behavior is unaffected.
"""
from __future__ import annotations

import csv
import io
import json
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib import request as urlrequest

import yaml

from hms.extensions import db
from hms.capabilities.registry import WorkflowError

DEFAULT_TENANT = 'default'
DEFAULT_PERIODS = ('day', 'month')
KNOWN_METRICS = (
    'api_requests', 'query_calls', 'action_calls', 'rows_created',
    'upload_bytes', 'jobs', 'reports', 'emails', 'active_users',
)


class QuotaExceededError(WorkflowError):
    """A hard quota denied the operation.

    Subclasses WorkflowError so existing page-action rollback/flash handling
    catches it; API-style views catch it explicitly to emit the envelope.
    """

    def __init__(self, message: str, *, status_code: int = 429,
                 envelope: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.envelope = envelope or {}


# ---------------------------------------------------------------------------
# Config / plans
# ---------------------------------------------------------------------------

def _qf_dir() -> Path:
    if os.environ.get('QF_APP_DIR'):
        return Path(os.environ['QF_APP_DIR']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve().parent
    return Path(__file__).resolve().parents[2] / 'qf'


def load_plans_config() -> dict:
    """Load declarative plans/limits metadata.

    Supported locations (first wins):
    - ``qf/plans.yaml`` (``plans:`` mapping or top-level mapping)
    - ``qf/app.yaml`` ``plans:`` / ``metering:`` sections
    """
    for name in ('plans.yaml', 'plans.yml'):
        path = _qf_dir() / name
        if path.is_file():
            data = _read_yaml(path)
            if isinstance(data.get('plans'), dict) or isinstance(data.get('limits'), dict):
                return data
            # allow top-level plan mapping
            if data and all(isinstance(v, dict) for v in data.values()):
                return {'plans': data}
    app_path = Path(os.environ.get('QF_APP_CONFIG') or _qf_dir() / 'app.yaml')
    app = _read_yaml(app_path)
    root = app.get('app') if isinstance(app.get('app'), dict) else app
    config = {}
    if isinstance(root.get('plans'), dict):
        config['plans'] = root['plans']
    if isinstance(root.get('metering'), dict):
        config['metering'] = root['metering']
    if isinstance(app.get('plans'), dict):
        config.setdefault('plans', app['plans'])
    if isinstance(app.get('metering'), dict):
        config.setdefault('metering', app['metering'])
    return config


_READ_CACHE: dict = {}


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    cached = _READ_CACHE.get(str(path))
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:
        return {}
    result = data if isinstance(data, dict) else {}
    _READ_CACHE[str(path)] = (mtime, result)
    return result


def metering_enabled() -> bool:
    env = os.environ.get('QF_METERING')
    if env is not None:
        return env.strip().lower() not in ('0', 'false', 'off', 'no')
    config = load_plans_config()
    metering = config.get('metering') or {}
    if isinstance(metering, dict) and 'enabled' in metering:
        return bool(metering.get('enabled'))
    # No explicit switch: record only when limits/plans are configured, so
    # plain single-tenant installs without plans stay exactly as before.
    return bool(_plans(config) or (isinstance(metering, dict) and metering.get('limits')))


def _plans(config: dict | None = None) -> dict:
    config = config or load_plans_config()
    plans = config.get('plans') or {}
    return plans if isinstance(plans, dict) else {}


def resolve_tenant_key(context: dict | None = None, payload: dict | None = None) -> str:
    """Resolve tenant key from context/payload/session with safe default."""
    context = context or {}
    payload = payload or {}
    for source in (payload, context):
        value = source.get('tenant_key') or source.get('tenant')
        if isinstance(value, str) and value.strip():
            return value.strip()
    session = context.get('session') or {}
    if isinstance(session, dict):
        for key in ('tenant_key', 'tenant_id', 'tenant'):
            value = session.get(key)
            if value not in (None, ''):
                return str(value)
    actor = context.get('actor')
    for attr in ('tenant_key', 'tenant_id', 'tenant'):
        value = getattr(actor, attr, None)
        if value not in (None, ''):
            return str(value)
    # Optional global default for single-tenant deployments / tests.
    return os.environ.get('QF_TENANT_KEY', DEFAULT_TENANT)


def active_assignment(tenant_key: str):
    PlanAssignment = _model('UsagePlanAssignment')
    if PlanAssignment is None:
        return None
    try:
        row = (PlanAssignment.query
               .filter_by(tenant_key=tenant_key)
               .order_by(PlanAssignment.id.desc())
               .first())
    except Exception:
        return None
    if row is None:
        return None
    today = date.today()
    effective_from = getattr(row, 'effective_from', None)
    effective_to = getattr(row, 'effective_to', None)
    # Dates may round-trip as strings depending on the dialect.
    def _as_date(value):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str) and value:
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                return None
        return None
    if _as_date(effective_from) and today < _as_date(effective_from):
        return None
    if _as_date(effective_to) and today > _as_date(effective_to):
        return None
    return row


def resolve_plan(tenant_key: str, config: dict | None = None) -> dict:
    config = config or load_plans_config()
    plans = _plans(config)
    assignment = active_assignment(tenant_key)
    plan_key = None
    if assignment is not None:
        if getattr(assignment, 'status', 'active') != 'active':
            plan_key = 'inactive'
        else:
            plan_key = getattr(assignment, 'plan_key', None)
    if not plan_key:
        default_plan = (config.get('metering') or {}).get('default_plan')
        plan_key = default_plan or os.environ.get('QF_DEFAULT_PLAN') or 'default'
    plan = plans.get(plan_key) if isinstance(plans.get(plan_key), dict) else {}
    merged = {'key': plan_key, 'label': plan.get('label') or plan_key,
              'limits': {}, 'billing': {}}
    # allow a "default" plan or global limits
    default = plans.get('default') if isinstance(plans.get('default'), dict) else {}
    merged['limits'] = {**(default.get('limits') or {}), **(plan.get('limits') or {})}
    merged['billing'] = {**(default.get('billing') or {}), **(plan.get('billing') or {})}
    for key in ('description', 'overage_policy'):
        if plan.get(key) is not None:
            merged[key] = plan.get(key)
        elif default.get(key) is not None:
            merged[key] = default.get(key)
    # global metering limits fallback
    metering = config.get('metering') or {}
    if isinstance(metering.get('limits'), dict):
        for metric, limit in metering['limits'].items():
            merged['limits'].setdefault(metric, limit)
    return merged

# ---------------------------------------------------------------------------
# Normalization / buckets
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _bucket_start(period: str, when: datetime) -> date:
    d = when.date()
    if period == 'month':
        return d.replace(day=1)
    return d


def _period_value(period: str, when: datetime) -> str:
    d = when.date()
    if period == 'month':
        return d.strftime('%Y-%m')
    return d.isoformat()


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal('0')


def _quantity(value: Any, default: Decimal = Decimal('1')) -> Decimal:
    if value is None or value == '':
        return default
    qty = _decimal(value)
    return qty


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------

def _model(name: str):
    # Generated class names are plural (usage_events -> UsageEvents), while
    # callers use the singular domain name. Accept both (pages.py precedent).
    from hms.services.qf_models import get_model
    model = get_model(name)
    if model is None and not name.endswith('s'):
        model = get_model(name + 's')
    return model


def record_event(*, tenant_key: str, metric: str, quantity: Any = 1,
                 actor_user_id: int | None = None, source: str | None = None,
                 ref_type: str | None = None, ref_key: str | None = None,
                 metadata: dict | None = None, status: str = 'counted',
                 occurred_at: datetime | None = None,
                 increment_counters: bool = True) -> dict | None:
    """Persist a usage event and increment bucket counters.

    Best-effort: returns None on recording failure so reads/actions are not
    crashed by metering side effects unless the caller explicitly enforces.
    """
    if not metering_enabled():
        return None
    UsageEvent = _model('UsageEvent')
    UsageCounter = _model('UsageCounter')
    if UsageEvent is None or UsageCounter is None:
        return None
    when = occurred_at or _now()
    qty = _quantity(quantity, Decimal('0'))
    meta = metadata if isinstance(metadata, dict) else None
    event = UsageEvent(
        tenant_key=tenant_key,
        metric=metric,
        quantity=qty,
        period_day=when.date(),
        period_month=when.strftime('%Y-%m'),
        actor_user_id=actor_user_id,
        source=source,
        ref_type=ref_type,
        ref_key=str(ref_key) if ref_key is not None else None,
        status=status,
        metadata_json=meta,
        occurred_at=when,
        created_at=when,
    )
    try:
        with db.session.begin_nested():
            db.session.add(event)
            db.session.flush()
            if increment_counters and status == 'counted':
                for period in DEFAULT_PERIODS:
                    bucket = _bucket_start(period, when)
                    row = (UsageCounter.query
                           .filter_by(tenant_key=tenant_key, metric=metric,
                                      period=period, bucket_start=bucket)
                           .first())
                    if row is None:
                        row = UsageCounter(tenant_key=tenant_key, metric=metric,
                                           period=period, bucket_start=bucket,
                                           quantity=qty, updated_at=when)
                        db.session.add(row)
                    else:
                        row.quantity = _decimal(row.quantity) + qty
                        row.updated_at = when
            db.session.flush()
        return {
            'id': event.id,
            'tenant_key': tenant_key,
            'metric': metric,
            'quantity': float(qty),
            'status': status,
        }
    except Exception:
        # Best-effort only: the begin_nested() savepoint has already been
        # rolled back by its context manager. Never roll back the caller's
        # outer transaction over a metering failure.
        return None


def record(metric: str, quantity: Any = 1, *, context: dict | None = None,
           source: str | None = None, ref_type: str | None = None,
           ref_key: str | None = None, metadata: dict | None = None,
           status: str = 'counted') -> dict | None:
    context = context or {}
    tenant_key = resolve_tenant_key(context)
    actor = context.get('actor')
    actor_id = getattr(actor, 'id', None)
    return record_event(tenant_key=tenant_key, metric=metric, quantity=quantity,
                        actor_user_id=actor_id, source=source,
                        ref_type=ref_type, ref_key=ref_key,
                        metadata=metadata, status=status)


# ---------------------------------------------------------------------------
# Usage queries / reconciliation
# ---------------------------------------------------------------------------

def counter_value(tenant_key: str, metric: str, period: str,
                  when: datetime | None = None) -> Decimal:
    UsageCounter = _model('UsageCounter')
    if UsageCounter is None:
        return Decimal('0')
    when = when or _now()
    try:
        if period == 'total':
            return total_value(tenant_key, metric)
        bucket = _bucket_start(period, when)
        row = (UsageCounter.query
               .filter_by(tenant_key=tenant_key, metric=metric,
                          period=period, bucket_start=bucket)
               .first())
    except Exception:
        # Tables may not exist (QF_AUTO_MIGRATE=0): metering degrades to a
        # no-op instead of crashing reads serving.
        return Decimal('0')
    return _decimal(row.quantity) if row else Decimal('0')


def total_value(tenant_key: str, metric: str) -> Decimal:
    """All-time counted quantity for a metric, summed from events."""
    UsageEvent = _model('UsageEvent')
    if UsageEvent is None:
        return Decimal('0')
    try:
        rows = (UsageEvent.query
                .filter_by(tenant_key=tenant_key, metric=metric, status='counted')
                .all())
    except Exception:
        return Decimal('0')
    total = Decimal('0')
    for row in rows:
        total += _decimal(row.quantity)
    return total


def distinct_actors(tenant_key: str, period: str = 'month',
                    when: datetime | None = None) -> int:
    """Distinct actor ids with counted usage in the bucket (active users)."""
    UsageEvent = _model('UsageEvent')
    if UsageEvent is None:
        return 0
    when = when or _now()
    try:
        query = (UsageEvent.query
                 .filter(UsageEvent.tenant_key == tenant_key,
                         UsageEvent.status == 'counted',
                         UsageEvent.actor_user_id.isnot(None)))
        if period == 'month':
            query = query.filter(
                UsageEvent.period_month == when.strftime('%Y-%m'))
        else:
            query = query.filter(
                UsageEvent.period_day == _bucket_start('day', when))
        return int(query.with_entities(
            UsageEvent.actor_user_id).distinct().count())
    except Exception:
        return 0


def reconcile_counter(tenant_key: str, metric: str, period: str,
                      when: datetime | None = None) -> dict:
    """Recompute a counter bucket from counted events."""
    UsageEvent = _model('UsageEvent')
    UsageCounter = _model('UsageCounter')
    if UsageEvent is None or UsageCounter is None:
        return {'ok': False, 'error': 'metering tables unavailable'}
    when = when or _now()
    bucket = _bucket_start(period, when)
    query = UsageEvent.query.filter_by(tenant_key=tenant_key, metric=metric,
                                       status='counted')
    if period == 'month':
        query = query.filter(UsageEvent.period_month == when.strftime('%Y-%m'))
    else:
        query = query.filter(UsageEvent.period_day == bucket)
    total = Decimal('0')
    for row in query.all():
        total += _decimal(row.quantity)
    counter = (UsageCounter.query
               .filter_by(tenant_key=tenant_key, metric=metric,
                          period=period, bucket_start=bucket)
               .first())
    if counter is None:
        counter = UsageCounter(tenant_key=tenant_key, metric=metric,
                               period=period, bucket_start=bucket,
                               quantity=total, updated_at=_now())
        db.session.add(counter)
    else:
        counter.quantity = total
        counter.updated_at = _now()
    db.session.flush()
    return {'ok': True, 'tenant_key': tenant_key, 'metric': metric,
            'period': period, 'bucket_start': bucket.isoformat(),
            'quantity': float(total)}


def usage_summary(tenant_key: str | None = None, when: datetime | None = None) -> dict:
    tenant_key = tenant_key or DEFAULT_TENANT
    when = when or _now()
    config = load_plans_config()
    plan = resolve_plan(tenant_key, config)
    limits = plan.get('limits') or {}
    metrics = sorted(set(KNOWN_METRICS) | set(limits.keys()))
    rows = []
    for metric in metrics:
        limit_spec = _normalize_limit(limits.get(metric))
        day = counter_value(tenant_key, metric, 'day', when)
        month = counter_value(tenant_key, metric, 'month', when)
        if metric == 'active_users':
            # Derived, not incremented directly: distinct actors per bucket.
            day = Decimal(distinct_actors(tenant_key, 'day', when))
            month = Decimal(distinct_actors(tenant_key, 'month', when))
        rows.append({
            'metric': metric,
            'day': float(day),
            'month': float(month),
            'limit': limit_spec,
            'status': _limit_status(metric, day, month, limit_spec, tenant_key),
        })
    return {
        'tenant_key': tenant_key,
        'plan': plan,
        'bucket_day': when.date().isoformat(),
        'bucket_month': when.strftime('%Y-%m'),
        'metrics': rows,
    }

# ---------------------------------------------------------------------------
# Limits / enforcement
# ---------------------------------------------------------------------------

def _normalize_limit(spec: Any) -> dict | None:
    if spec is None:
        return None
    if isinstance(spec, (int, float, Decimal, str)):
        try:
            value = Decimal(str(spec))
        except Exception:
            return None
        return {'hard': float(value), 'soft': None, 'period': 'month',
                'overage': 'deny', 'code': 429}
    if not isinstance(spec, dict):
        return None
    period = str(spec.get('period') or 'month').lower()
    if period not in ('day', 'month', 'total'):
        period = 'month'
    overage = str(spec.get('overage') or spec.get('policy') or 'deny').lower()
    if overage not in ('deny', 'warn', 'allow', 'hard', 'soft'):
        overage = 'deny'
    hard = spec.get('hard')
    soft = spec.get('soft')
    # convenience: limit/max means hard
    if hard is None:
        for key in ('limit', 'max', 'quota'):
            if spec.get(key) is not None:
                hard = spec.get(key)
                break
    def _num(v):
        if v is None or v == '':
            return None
        try:
            return float(Decimal(str(v)))
        except Exception:
            return None
    code = spec.get('code')
    if code not in (402, 429):
        code = 402 if overage in ('deny', 'hard') and period == 'month' else 429
    return {
        'hard': _num(hard),
        'soft': _num(soft),
        'period': period,
        'overage': overage,
        'code': int(code),
        'message': spec.get('message'),
    }


def _limit_status(metric: str, day: Decimal, month: Decimal,
                  limit: dict | None, tenant_key: str | None = None) -> dict:
    if not limit:
        return {'state': 'ok', 'metric': metric}
    period = limit.get('period') or 'month'
    if period == 'total' and tenant_key:
        current = total_value(tenant_key, metric)
    else:
        current = month if period == 'month' else day
    hard = limit.get('hard')
    soft = limit.get('soft')
    state = 'ok'
    if soft is not None and float(current) >= float(soft):
        state = 'warning'
    if hard is not None and float(current) >= float(hard):
        state = 'exceeded'
    return {
        'state': state,
        'metric': metric,
        'period': period,
        'current': float(current),
        'hard': hard,
        'soft': soft,
        'overage': limit.get('overage'),
    }


def check_quota(metric: str, quantity: Any = 1, *, context: dict | None = None,
                tenant_key: str | None = None) -> dict:
    """Evaluate quota for a prospective usage increment.

    Returns a decision dict; never raises. Recording/enforcement callers decide
    whether to deny.
    """
    context = context or {}
    tenant_key = tenant_key or resolve_tenant_key(context)
    config = load_plans_config()
    plan = resolve_plan(tenant_key, config)
    limit = _normalize_limit((plan.get('limits') or {}).get(metric))
    qty = _quantity(quantity, Decimal('0'))
    when = _now()
    day = counter_value(tenant_key, metric, 'day', when)
    month = counter_value(tenant_key, metric, 'month', when)
    result = {
        'ok': True,
        'allowed': True,
        'tenant_key': tenant_key,
        'metric': metric,
        'quantity': float(qty),
        'plan': plan.get('key'),
        'limit': limit,
        'usage': {'day': float(day), 'month': float(month)},
        'warnings': [],
    }
    if not limit:
        return result
    period = limit.get('period') or 'month'
    if period == 'total':
        current = total_value(tenant_key, metric)
    else:
        current = month if period == 'month' else day
    projected = current + qty
    hard = limit.get('hard')
    soft = limit.get('soft')
    overage = limit.get('overage') or 'deny'
    result['projected'] = float(projected)
    result['period'] = period
    if soft is not None and projected >= Decimal(str(soft)):
        result['warnings'].append({
            'type': 'quota_warning',
            'metric': metric,
            'period': period,
            'current': float(current),
            'projected': float(projected),
            'soft': soft,
            'hard': hard,
        })
    if hard is not None and projected > Decimal(str(hard)) and overage in ('deny', 'hard'):
        message = limit.get('message') or (
            f'Quota exceeded for {metric}: {float(projected):g} > {float(hard):g} '
            f'per {period} (tenant {tenant_key}, plan {plan.get("key")}).')
        result.update({
            'ok': False,
            'allowed': False,
            'state': 'exceeded',
            'message': message,
            'status_code': int(limit.get('code') or 429),
        })
    elif hard is not None and projected > Decimal(str(hard)):
        result['warnings'].append({
            'type': 'quota_exceeded',
            'metric': metric,
            'period': period,
            'current': float(current),
            'projected': float(projected),
            'hard': hard,
            'overage': overage,
        })
        result['state'] = 'over_limit'
    else:
        result['state'] = 'warning' if result['warnings'] else 'ok'
    return result


def enforce_quota(metric: str, quantity: Any = 1, *, context: dict | None = None,
                  source: str | None = None) -> dict:
    """Raise QuotaExceededError when a hard limit would be exceeded."""
    decision = check_quota(metric, quantity, context=context)
    if decision.get('allowed', True):
        # record warning decisions for audit? keep light: caller may record.
        if decision.get('warnings'):
            record(metric + '.warning', 0, context=context or {},
                   source=source or 'metering',
                   status='warning',
                   metadata={'metric': metric, 'warnings': decision['warnings'],
                             'projected': decision.get('projected')})
        return decision
    # Audit the denial as a blocked event (best effort).
    record(metric, quantity, context=context or {}, source=source or 'metering',
           status='denied',
           metadata={'decision': {
               'metric': metric,
               'projected': decision.get('projected'),
               'limit': decision.get('limit'),
               'usage': decision.get('usage'),
               'plan': decision.get('plan'),
           }})
    envelope = {
        'ok': False,
        'error': {
            'type': 'quota_exceeded',
            'code': 'QUOTA_EXCEEDED',
            'message': decision.get('message') or 'Quota exceeded.',
            'metric': metric,
            'tenant_key': decision.get('tenant_key'),
            'plan': decision.get('plan'),
            'period': decision.get('period'),
            'limit': decision.get('limit'),
            'usage': decision.get('usage'),
            'projected': decision.get('projected'),
        }
    }
    raise QuotaExceededError(envelope['error']['message'],
                             status_code=int(decision.get('status_code') or 429),
                             envelope=envelope)


def record_and_commit(metric: str, quantity: Any = 1, *, context: dict | None = None,
                      source: str | None = None, ref_type: str | None = None,
                      ref_key: str | None = None, status: str = 'counted',
                      metadata: dict | None = None) -> dict | None:
    """Record usage and commit it immediately (for GET/read paths).

    Page actions already run inside a transaction the view commits; read
    paths do not, so without this commit their usage events would be rolled
    back at request teardown. Best-effort: never raises.
    """
    result = record(metric, quantity, context=context, source=source,
                    ref_type=ref_type, ref_key=ref_key, metadata=metadata,
                    status=status)
    if result is not None:
        try:
            db.session.commit()
        except Exception:
            try:
                db.session.rollback()
            except Exception:
                pass
            return None
    return result


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def export_usage(tenant_key: str | None = None, *, fmt: str = 'csv',
                 when: datetime | None = None) -> str:
    """Export a tenant's usage summary as CSV or JSON text."""
    tenant_key = tenant_key or DEFAULT_TENANT
    summary = usage_summary(tenant_key, when)
    if fmt == 'json':
        return json.dumps(summary, default=str, indent=2)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['tenant_key', 'plan', 'bucket_day', 'bucket_month',
                     'metric', 'day', 'month', 'hard_limit', 'soft_limit',
                     'limit_period', 'state'])
    for row in summary['metrics']:
        limit = row.get('limit') or {}
        status = row.get('status') or {}
        writer.writerow([
            tenant_key, summary['plan'].get('key'), summary['bucket_day'],
            summary['bucket_month'], row['metric'], row['day'], row['month'],
            limit.get('hard'), limit.get('soft'), limit.get('period'),
            status.get('state'),
        ])
    return output.getvalue()


def export_events(tenant_key: str | None = None, *, fmt: str = 'csv',
                  limit: int = 10000) -> str:
    """Export raw counted usage events for a tenant as CSV or JSON text."""
    tenant_key = tenant_key or DEFAULT_TENANT
    UsageEvent = _model('UsageEvent')
    rows = []
    if UsageEvent is not None:
        try:
            rows = (UsageEvent.query
                    .filter_by(tenant_key=tenant_key, status='counted')
                    .order_by(UsageEvent.occurred_at.asc())
                    .limit(int(limit)).all())
        except Exception:
            rows = []
    data = [{
        'id': row.id, 'metric': row.metric, 'quantity': float(_decimal(row.quantity)),
        'period_day': str(row.period_day), 'period_month': row.period_month,
        'actor_user_id': row.actor_user_id, 'source': row.source,
        'ref_type': row.ref_type, 'ref_key': row.ref_key,
        'occurred_at': str(row.occurred_at),
    } for row in rows]
    if fmt == 'json':
        return json.dumps({'tenant_key': tenant_key, 'events': data}, indent=2)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['id', 'metric', 'quantity', 'period_day', 'period_month',
                     'actor_user_id', 'source', 'ref_type', 'ref_key',
                     'occurred_at'])
    for row in data:
        writer.writerow([row[key] for key in (
            'id', 'metric', 'quantity', 'period_day', 'period_month',
            'actor_user_id', 'source', 'ref_type', 'ref_key', 'occurred_at')])
    return output.getvalue()


# ---------------------------------------------------------------------------
# Pluggable billing adapters (local-first; no SaaS dependency)
# ---------------------------------------------------------------------------

class ManualBillingAdapter:
    """Offline manual-invoice adapter: records the bill locally only."""

    name = 'manual'

    def submit(self, record: dict) -> dict:
        return {
            'status': 'pending',
            'external_ref': (f"manual-{record.get('tenant_key')}-"
                             f"{record.get('period_month')}"),
            'adapter': self.name,
        }


class WebhookBillingAdapter:
    """Optional HTTP webhook adapter (std-lib only, best-effort).

    POSTs the billing record JSON to the configured URL. Any transport or
    HTTP failure is reported in the result, never raised, so billing hooks
    cannot crash serving.
    """

    name = 'webhook'

    def __init__(self, url: str | None = None, timeout: float = 5.0):
        self.url = url or os.environ.get('QF_BILLING_WEBHOOK_URL') or ''
        self.timeout = float(timeout)

    def submit(self, record: dict) -> dict:
        if not self.url:
            return {'status': 'failed', 'adapter': self.name,
                    'error': 'webhook URL is not configured'}
        payload = json.dumps(record, default=str).encode('utf-8')
        req = urlrequest.Request(
            self.url, data=payload, method='POST',
            headers={'Content-Type': 'application/json',
                     'X-QF-Event': 'billing.record'})
        try:
            with urlrequest.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                body = resp.read().decode('utf-8', 'replace')[:500]
            return {'status': 'submitted', 'adapter': self.name,
                    'external_ref': body or None}
        except Exception as exc:  # transport/HTTP errors never crash serving
            return {'status': 'failed', 'adapter': self.name, 'error': str(exc)}


def get_billing_adapter(name: str | None = None, plan: dict | None = None):
    """Resolve a billing adapter by name, plan config, then env (default manual)."""
    billing = (plan or {}).get('billing') or {}
    resolved = (name or billing.get('adapter')
                or os.environ.get('QF_BILLING_ADAPTER') or 'manual')
    if str(resolved).lower() == 'webhook':
        return WebhookBillingAdapter(billing.get('webhook_url'))
    return ManualBillingAdapter()


def compute_amount(summary: dict, billing: dict | None = None) -> float:
    """Price a usage summary from plan ``billing.rates`` (metric -> unit price)."""
    rates = (billing or {}).get('rates') or {}
    total = Decimal('0')
    for row in summary.get('metrics') or []:
        rate = rates.get(row.get('metric'))
        if rate is None:
            continue
        total += _decimal(row.get('month')) * _decimal(rate)
    return float(total)


def generate_billing_record(tenant_key: str | None = None,
                            period_month: str | None = None,
                            adapter_name: str | None = None,
                            actor_user_id: int | None = None,
                            when: datetime | None = None) -> dict:
    """Create a billing record from current usage and invoke the adapter.

    The record is created inside the caller's transaction (page commands
    commit it); the adapter runs best-effort and its outcome is written back
    onto the row. Adapter failures never raise.
    """
    tenant_key = tenant_key or DEFAULT_TENANT
    when = when or _now()
    if period_month:
        try:
            year, month = (int(part) for part in str(period_month).split('-'))
            when = datetime(year, month, 28, tzinfo=timezone.utc)
        except Exception:
            pass
    else:
        period_month = when.strftime('%Y-%m')
    summary = usage_summary(tenant_key, when)
    plan = summary.get('plan') or {}
    billing_cfg = plan.get('billing') or {}
    adapter = get_billing_adapter(adapter_name, plan)
    amount = compute_amount(summary, billing_cfg)
    BillingRecord = _model('BillingRecord')
    if BillingRecord is None:
        return {'ok': False, 'error': 'billing_records table unavailable',
                'tenant_key': tenant_key, 'period_month': period_month}
    row = BillingRecord(
        tenant_key=tenant_key, plan_key=plan.get('key'),
        period_month=period_month, adapter=adapter.name, status='pending',
        amount=Decimal(str(amount)),
        currency=billing_cfg.get('currency') or 'USD',
        usage_snapshot=summary, created_by=actor_user_id)
    db.session.add(row)
    db.session.flush()
    record_data = {
        'id': row.id, 'tenant_key': tenant_key, 'plan_key': plan.get('key'),
        'period_month': period_month, 'amount': amount,
        'currency': row.currency, 'adapter': adapter.name, 'usage': summary,
    }
    try:
        outcome = adapter.submit(record_data) or {}
    except Exception as exc:  # adapters must never crash the caller
        outcome = {'status': 'failed', 'error': str(exc)}
    row.status = outcome.get('status') or row.status
    if outcome.get('external_ref'):
        row.external_ref = str(outcome['external_ref'])[:200]
    if outcome.get('error'):
        row.notes = f"adapter error: {outcome['error']}"[:2000]
    db.session.flush()
    return {
        'ok': True, 'id': row.id, 'tenant_key': tenant_key,
        'plan_key': plan.get('key'), 'period_month': period_month,
        'adapter': adapter.name, 'status': row.status, 'amount': amount,
        'currency': row.currency, 'external_ref': row.external_ref,
        'outcome': outcome,
    }



# ---------------------------------------------------------------------------
# Domain service handlers (QF page wiring)
# ---------------------------------------------------------------------------

METRIC_LABELS = {
    'api_requests': 'API requests',
    'query_calls': 'Query calls',
    'action_calls': 'Action calls',
    'rows_created': 'Rows created',
    'upload_bytes': 'Upload bytes',
    'jobs': 'Jobs',
    'reports': 'Reports',
    'emails': 'Emails',
    'active_users': 'Active users',
}

STATE_LABELS = {
    'ok': 'Within limits',
    'warning': 'Near limit',
    'exceeded': 'Over limit',
    'over_limit': 'Over limit',
}


def _tenant_from_params(context: dict | None = None, params: dict | None = None) -> str:
    params = params or {}
    context = context or {}
    tenant = params.get('tenant_key')
    if isinstance(tenant, str) and tenant.strip() and tenant.strip().lower() != 'all':
        return tenant.strip()
    return resolve_tenant_key(context)


def _summary_rows(context: dict | None = None, params: dict | None = None) -> list[dict]:
    context = context or {}
    params = params or {}
    tenant_key = _tenant_from_params(context, params)
    summary = usage_summary(tenant_key)
    rows = []
    for item in summary.get('metrics') or []:
        limit = item.get('limit') or {}
        status = item.get('status') or {}
        state = status.get('state') or 'ok'
        rows.append({
            'tenant_key': tenant_key,
            'metric': item.get('metric'),
            'label': METRIC_LABELS.get(item.get('metric'), str(item.get('metric', '')).replace('_', ' ').title()),
            'day': item.get('day', 0),
            'month': item.get('month', 0),
            'soft': limit.get('soft'),
            'hard': limit.get('hard'),
            'period': limit.get('period') or 'month',
            'state': state,
            'state_label': STATE_LABELS.get(state, state.replace('_', ' ').title()),
            'plan_key': (summary.get('plan') or {}).get('key'),
        })
    q = (params.get('q') or '').strip().lower()
    if q:
        rows = [r for r in rows if q in str(r.get('label', '')).lower()
                or q in str(r.get('metric', '')).lower()]
    return rows


def _export_rows(context: dict | None = None, params: dict | None = None) -> list[dict]:
    return _summary_rows(context, params)


def _billing_generate(context: dict | None = None, payload: dict | None = None) -> dict:
    context = context or {}
    payload = payload or {}
    tenant_key = (payload.get('tenant_key') or resolve_tenant_key(context) or DEFAULT_TENANT).strip()
    adapter = (payload.get('adapter') or 'manual').strip() or 'manual'
    period_month = (payload.get('period_month') or '').strip() or None
    actor = context.get('actor')
    actor_id = getattr(actor, 'id', None)
    result = generate_billing_record(tenant_key, period_month=period_month,
                                     adapter_name=adapter, actor_user_id=actor_id)
    if not result.get('ok'):
        raise WorkflowError(result.get('error') or 'Could not generate billing record.')
    label = result.get('period_month') or 'current month'
    return {
        **result,
        'message': (
            f"Billing record #{result.get('id')} generated for {tenant_key} "
            f"({label}, {result.get('adapter')}, {result.get('status')})."
        ),
    }


def register_domain_services() -> None:
    """Register metering handlers on the system domain service."""
    try:
        from hms.services.qf_domain import register
    except Exception:
        return
    for name, func in (
        ('metering.summary_rows', _summary_rows),
        ('metering.export_rows', _export_rows),
    ):
        try:
            register('domain.system', 'query', name, func)
        except Exception:
            pass
    try:
        register('domain.system', 'command', 'metering.billing.generate', _billing_generate)
    except Exception:
        pass


# Register on import so QF page queries/commands resolve.
register_domain_services()

__all__ = [
    'DEFAULT_TENANT', 'KNOWN_METRICS', 'QuotaExceededError',
    'load_plans_config', 'metering_enabled', 'resolve_tenant_key',
    'resolve_plan', 'record_event', 'record', 'record_and_commit',
    'counter_value', 'total_value', 'distinct_actors', 'reconcile_counter',
    'usage_summary', 'check_quota', 'enforce_quota',
    'export_usage', 'export_events',
    'ManualBillingAdapter', 'WebhookBillingAdapter', 'get_billing_adapter',
    'compute_amount', 'generate_billing_record',
]
