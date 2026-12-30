"""Reporting platform primitives: multi-section reports, cache, schedules."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta

from hms.extensions import db
from hms.services.qf_models import get_model


def _now():
    return datetime.utcnow()


def _hash_params(params):
    try:
        return hashlib.sha256(json.dumps(params or {}, sort_keys=True).encode()).hexdigest()
    except Exception:
        return hashlib.sha256(str(params).encode()).hexdigest()


# ---- cache -----------------------------------------------------------------
def get_cached(key, params=None):
    Model = get_model('ReportCaches') or get_model('ReportCache')
    if Model is None:
        return None
    try:
        rows = Model.query.filter_by(cache_key=key).all()
    except Exception:
        return None
    for r in rows:
        if getattr(r, 'params_hash', None) == _hash_params(params):
            expires = getattr(r, 'expires_at', None)
            if expires is not None and expires < _now():
                try:
                    db.session.delete(r)
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                continue
            try:
                return json.loads(r.result) if isinstance(r.result, str) else r.result
            except Exception:
                return r.result
    return None


def set_cached(key, params=None, result=None, ttl_seconds=300):
    Model = get_model('ReportCaches') or get_model('ReportCache')
    if Model is None:
        return None
    try:
        r = Model()
        r.cache_key = key
        r.params_hash = _hash_params(params)
        r.result = result if not isinstance(result, (dict, list)) else json.dumps(result)
        r.expires_at = _now() + timedelta(seconds=ttl_seconds)
        r.created_at = _now()
        db.session.add(r)
        db.session.commit()
        return r
    except Exception:
        db.session.rollback()
        return None


def invalidate_cache(key=None, params=None):
    Model = get_model('ReportCaches') or get_model('ReportCache')
    if Model is None:
        return 0
    try:
        q = Model.query
        if key is not None:
            q = q.filter_by(cache_key=key)
        rows = q.all()
        count = 0
        for r in rows:
            if params is not None and getattr(r, 'params_hash', None) != _hash_params(params):
                continue
            db.session.delete(r)
            count += 1
        db.session.commit()
        return count
    except Exception:
        db.session.rollback()
        return 0


# ---- multi-section report --------------------------------------------------
def build_report(sections=None, params=None, **kwargs):
    """Return a dict with sections rendered. Each section may carry query results."""
    params = params or {}
    out = {'params': params, 'sections': []}
    for section in sections or []:
        entry = dict(section)
        # if a query name is provided, run it
        query_name = section.get('query') if isinstance(section, dict) else None
        if query_name:
            try:
                from hms.services.qf_queries import run_query
                data = run_query(query_name, {'actor': None}, params)
                entry['data'] = data
            except Exception as exc:
                entry['data'] = None
                entry['error'] = str(exc)
        out['sections'].append(entry)
    return out


def render_report(*args, **kwargs):
    return build_report(*args, **kwargs)


def multi_section_report(*args, **kwargs):
    return build_report(*args, **kwargs)


# ---- schedules -------------------------------------------------------------
def create_schedule(name, report_key, cron=None, recipients=None, fmt='csv',
                    filters=None, actor=None, **kwargs):
    Model = get_model('ReportSchedules') or get_model('ReportSchedule')
    if Model is None:
        Model = get_model('ReportSchedule')
    if Model is None:
        raise RuntimeError('ReportSchedule model unavailable')
    r = Model()
    r.name = name
    r.report_key = report_key
    r.cron = cron
    r.recipients = recipients or []
    r.format = fmt or 'csv'
    r.filters = filters or {}
    r.active = True
    r.created_by = getattr(actor, 'id', None) if actor is not None else None
    r.created_at = _now()
    db.session.add(r)
    db.session.commit()
    return r


def list_schedules(active=None):
    Model = get_model('ReportSchedules') or get_model('ReportSchedule')
    if Model is None:
        return []
    q = Model.query
    if active is not None:
        q = q.filter_by(active=active)
    return q.all()


def run_schedule(schedule_id, actor=None, adapter=None):
    SchedModel = get_model('ReportSchedules') or get_model('ReportSchedule')
    RunModel = get_model('ReportRuns') or get_model('ReportRun')
    DeliveryModel = get_model('ReportDeliveries') or get_model('ReportDelivery')
    sched = db.session.get(SchedModel, int(schedule_id)) if SchedModel else None
    if sched is None:
        return None
    run = RunModel()
    run.schedule_id = sched.id
    run.report_key = sched.report_key
    run.status = 'running'
    run.format = sched.format
    run.started_at = _now()
    run.created_at = _now()
    db.session.add(run)
    db.session.commit()
    # deliveries
    recipients = sched.recipients or []
    if isinstance(recipients, str):
        try:
            recipients = json.loads(recipients)
        except Exception:
            recipients = [recipients]
    for recipient in recipients:
        delivery = DeliveryModel()
        delivery.run_id = run.id
        delivery.recipient = recipient
        delivery.status = 'pending'
        db.session.add(delivery)
    db.session.commit()
    # test adapter email
    for delivery in (DeliveryModel.query.filter_by(run_id=run.id).all()):
        try:
            if adapter is not None:
                adapter(delivery.recipient, sched.report_key, sched.format)
            delivery.status = 'sent'
            delivery.sent_at = _now()
        except Exception as exc:
            delivery.status = 'failed'
            delivery.error = str(exc)
        db.session.commit()
    run.status = 'completed'
    run.finished_at = _now()
    sched.last_run_at = _now()
    db.session.commit()
    return run


def list_runs(schedule_id=None):
    Model = get_model('ReportRuns') or get_model('ReportRun')
    if Model is None:
        return []
    q = Model.query
    if schedule_id is not None:
        q = q.filter_by(schedule_id=schedule_id)
    return q.order_by(Model.id.desc()).all() if hasattr(Model, 'id') else q.all()


def list_deliveries(run_id=None):
    Model = get_model('ReportDeliveries') or get_model('ReportDelivery')
    if Model is None:
        return []
    q = Model.query
    if run_id is not None:
        q = q.filter_by(run_id=run_id)
    return q.all()


# aliases for table-name variants
ReportSchedule = None
