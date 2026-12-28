"""Generic reporting platform capabilities (jobs, schedules, deliveries).

Registered as QF commands/queries - no bespoke routes.
"""
from __future__ import annotations

from datetime import datetime

from hms.capabilities.registry import command
from hms.extensions import db
from hms.services.qf_jobs import (cleanup_expired_jobs, enqueue_job,
                                  get_job, run_due_schedules, run_schedule)
from hms.services.qf_models import get_model


def _now():
    return datetime.utcnow()


@command('report.schedule.create')
def create_schedule(context, payload):
    Schedule = get_model('QfReportSchedules')
    actor = context.get('actor')
    name = (payload.get('name') or '').strip()
    page_key = (payload.get('page_key') or '').strip()
    export_key = (payload.get('export_key') or '').strip()
    if not (name and page_key and export_key):
        from hms.capabilities.registry import WorkflowError
        raise WorkflowError('name, page_key and export_key are required.')
    recipients = payload.get('recipients') or []
    if isinstance(recipients, str):
        recipients = [r.strip() for r in recipients.split(',') if r.strip()]
    row = Schedule(name=name, page_key=page_key, export_key=export_key,
                   format=(payload.get('format') or 'csv').lower(),
                   params=payload.get('params') or {},
                   cron=(payload.get('cron') or '@daily'),
                   recipients=recipients,
                   channel=(payload.get('channel') or 'email'),
                   enabled=str(payload.get('enabled', '1')).lower() not in ('0', 'false', 'no'),
                   created_by=getattr(actor, 'id', None),
                   created_at=_now(), updated_at=_now())
    db.session.add(row)
    db.session.flush()
    return {'message': 'Report schedule created.', 'schedule_id': row.id}


@command('report.schedule.run')
def run_schedule_cmd(context, payload):
    actor = context.get('actor')
    schedule_id = payload.get('schedule_id') or payload.get('id')
    if not schedule_id:
        from hms.capabilities.registry import WorkflowError
        raise WorkflowError('schedule_id is required.')
    result = run_schedule(int(schedule_id), actor_id=getattr(actor, 'id', None), inline=True)
    return {'message': f"Schedule run {result.get('status')}.", **result}


@command('report.schedule.run_due')
def run_due_cmd(context, payload):
    actor = context.get('actor')
    results = run_due_schedules(actor_id=getattr(actor, 'id', None), inline=True)
    return {'message': f'Ran {len(results)} due schedule(s).', 'count': len(results), 'results': results}


@command('report.cache.clear')
def clear_cache(context, payload):
    Cache = get_model('QfReportCache')
    q = Cache.query
    name = (payload.get('query_name') or '').strip()
    if name:
        q = q.filter_by(query_name=name)
    count = 0
    for row in q.all():
        db.session.delete(row)
        count += 1
    db.session.flush()
    return {'message': f'Cleared {count} cached report result(s).', 'count': count}


@command('report.export.enqueue')
def enqueue_export_cmd(context, payload):
    actor = context.get('actor')
    page_key = (payload.get('page_key') or '').strip()
    export_key = (payload.get('export_key') or '').strip()
    fmt = (payload.get('format') or 'csv').lower()
    if not (page_key and export_key):
        from hms.capabilities.registry import WorkflowError
        raise WorkflowError('page_key and export_key are required.')
    job = enqueue_job(kind='report.export',
                      payload={'page_key': page_key, 'export_key': export_key,
                               'format': fmt, 'params': payload.get('params') or {},
                               'actor_id': getattr(actor, 'id', None)},
                      actor_id=getattr(actor, 'id', None),
                      page_key=page_key,
                      filename=f'{export_key}.{fmt}')
    db.session.flush()
    return {'message': 'Export job queued.', 'job_id': job['id'], 'status': job['status']}


def list_schedules(context, params):
    Schedule = get_model('QfReportSchedules')
    rows = []
    for s in Schedule.query.order_by(Schedule.id.desc()).limit(200).all():
        rows.append({
            'id': s.id,
            'name': s.name,
            'page_key': s.page_key,
            'export_key': s.export_key,
            'format': s.format,
            'cron': s.cron,
            'recipients': ', '.join(s.recipients) if isinstance(s.recipients, list) else (s.recipients or ''),
            'enabled': 'Yes' if s.enabled else 'No',
            'last_run_at': s.last_run_at.isoformat() if s.last_run_at else '',
            'next_run_at': s.next_run_at.isoformat() if s.next_run_at else '',
        })
    return {'rows': rows, 'count': len(rows)}


def list_runs(context, params):
    Run = get_model('QfReportRuns')
    q = Run.query
    schedule_id = params.get('schedule_id')
    if schedule_id:
        try:
            q = q.filter_by(schedule_id=int(schedule_id))
        except Exception:
            pass
    rows = []
    for r in q.order_by(Run.id.desc()).limit(200).all():
        rows.append({
            'id': r.id,
            'schedule_id': r.schedule_id,
            'page_key': r.page_key,
            'export_key': r.export_key,
            'format': r.format,
            'status': r.status,
            'delivery_status': r.delivery_status or '',
            'job_id': r.job_id,
            'error': (r.error or '')[:200],
            'created_at': r.created_at.isoformat() if r.created_at else '',
            'finished_at': r.finished_at.isoformat() if r.finished_at else '',
        })
    return {'rows': rows, 'count': len(rows)}


def list_jobs(context, params):
    cleanup_expired_jobs()
    Job = get_model('QfJobs')
    rows = []
    q = Job.query.order_by(Job.id.desc())
    kind = params.get('kind')
    if kind:
        q = q.filter_by(kind=kind)
    for j in q.limit(200).all():
        rows.append({
            'id': j.id,
            'kind': j.kind,
            'status': j.status,
            'page_key': j.page_key or '',
            'filename': j.filename or '',
            'size_bytes': j.size_bytes or 0,
            'progress': j.progress or 0,
            'error': (j.error or '')[:200],
            'created_at': j.created_at.isoformat() if j.created_at else '',
            'finished_at': j.finished_at.isoformat() if j.finished_at else '',
            'expires_at': j.expires_at.isoformat() if j.expires_at else '',
        })
    return {'rows': rows, 'count': len(rows)}
