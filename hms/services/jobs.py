"""Generic background job platform (gap 3.2 primitives).

A small, durable, database-backed queue used by reporting exports, scheduled
reports and any other QF capability that needs work outside the request. It is
deliberately infrastructure-only: job handlers are registered by domain
modules, and no page/screen-specific logic lives here.

Contract::

    register_handler(kind, func) -> func(job) -> json-serialisable result
    enqueue(kind, payload, created_by=None, priority=0, max_attempts=3,
            run_after=None, start_worker=True) -> BackgroundJob
    process_job(job_id, worker_id='inline') -> BackgroundJob
    run_pending(limit=20, worker_id='worker') -> list[BackgroundJob]
    recover_stale(lease_minutes=15) -> int
    ensure_worker(app=None) -> Thread | None

Jobs can be run by the in-process development worker (enabled lazily on
enqueue unless ``QF_JOB_WORKER=0``) or by ``manage.py worker`` in production.
Failed jobs retry with bounded backoff and move to ``dead_letter`` after
``max_attempts``; ``PermanentJobError`` moves a job straight to dead letter.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from hms.extensions import db

logger = logging.getLogger(__name__)

JOB_STATUSES = ('queued', 'running', 'completed', 'failed', 'dead_letter',
                'cancelled')
WORKER_POLL_SECONDS = float(os.environ.get('QF_JOB_POLL_SECONDS', '0.2'))
LEASE_MINUTES = 15

_HANDLERS: dict[str, Callable[[Any], Any]] = {}
_HANDLER_LOCK = threading.Lock()
_WORKER_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_WORKER_APP = None


class JobError(Exception):
    """A background job could not be processed."""


class PermanentJobError(JobError):
    """A job failure that should not be retried (validation/permission)."""


def _utcnow() -> datetime:
    return datetime.utcnow()


def _job_model():
    from hms.services.qf_models import get_model
    model = get_model('BackgroundJobs') or get_model('BackgroundJob')
    if model is None:
        raise JobError('Background jobs table is not available. Run migrations.')
    return model


def _json_safe(value: Any):
    from hms.utils import _json_safe as safe
    return safe(value)


def register_handler(kind: str, func: Callable[[Any], Any]):
    kind = str(kind or '').strip()
    if not kind:
        raise JobError('Job kind is required.')
    with _HANDLER_LOCK:
        _HANDLERS[kind] = func
    return func


def handler_for(kind: str):
    with _HANDLER_LOCK:
        return _HANDLERS.get(kind)


def serialize_job(job: Any) -> dict:
    return {
        'id': job.id,
        'kind': job.kind,
        'payload': job.payload or {},
        'status': job.status,
        'attempts': job.attempts,
        'max_attempts': job.max_attempts,
        'priority': job.priority,
        'error': job.error,
        'result': job.result,
        'created_by': job.created_by,
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'started_at': job.started_at.isoformat() if job.started_at else None,
        'completed_at': job.completed_at.isoformat() if job.completed_at else None,
        'run_after': job.run_after.isoformat() if job.run_after else None,
    }


def enqueue(kind: str, payload: dict | None = None, created_by: int | None = None,
            priority: int = 0, max_attempts: int = 3,
            run_after: datetime | None = None,
            start_worker: bool = True,
            reserved_by: str | None = None):
    """Create a durable queued job and optionally ensure a local worker."""
    kind = str(kind or '').strip()
    if not kind:
        raise JobError('Job kind is required.')
    if payload is not None and not isinstance(payload, dict):
        raise JobError('Job payload must be a JSON object.')
    if handler_for(kind) is None:
        raise JobError(f'No handler registered for job kind {kind!r}.')
    try:
        max_attempts = max(1, int(max_attempts or 1))
        priority = int(priority or 0)
    except (TypeError, ValueError) as exc:
        raise JobError('Job priority and max_attempts must be integers.') from exc
    Job = _job_model()
    job = Job(kind=kind, payload=_json_safe(payload or {}), status='queued',
              attempts=0, max_attempts=max_attempts, priority=priority,
              run_after=run_after, created_by=created_by,
              locked_by=reserved_by,
              created_at=_utcnow())
    db.session.add(job)
    db.session.commit()
    if start_worker:
        ensure_worker()
    return job


def _claim_next(worker_id: str = 'worker'):
    Job = _job_model()
    now = _utcnow()
    candidate = (Job.query
                 .filter(Job.status == 'queued')
                 .filter(Job.locked_by.is_(None))
                 .filter((Job.run_after.is_(None)) | (Job.run_after <= now))
                 .order_by(Job.priority.desc(), Job.id.asc())
                 .first())
    if candidate is None:
        return None
    updated = (Job.query
               .filter(Job.id == candidate.id, Job.status == 'queued')
               .update({'status': 'running', 'locked_at': now,
                        'locked_by': worker_id,
                        'started_at': now,
                        'attempts': (Job.attempts or 0) + 1},
                       synchronize_session=False))
    db.session.commit()
    if not updated:
        return None
    job = db.session.get(Job, candidate.id)
    db.session.refresh(job)
    return job


def _finish_success(job, result: Any):
    job.status = 'completed'
    job.result = _json_safe(result) if result is not None else None
    job.error = None
    job.completed_at = _utcnow()
    job.locked_at = None
    job.locked_by = None
    db.session.commit()
    return job


def _finish_failure(job, exc: Exception, permanent: bool = False):
    job.error = str(exc)[:4000]
    job.locked_at = None
    job.locked_by = None
    attempts = int(job.attempts or 0)
    max_attempts = max(1, int(job.max_attempts or 1))
    if permanent or attempts >= max_attempts:
        job.status = 'dead_letter'
        job.completed_at = _utcnow()
    else:
        job.status = 'failed'
        job.run_after = _utcnow() + timedelta(
            seconds=min(300, 15 * max(1, attempts)))
        job.completed_at = None
    db.session.commit()
    return job


def process_job(job_id: int, worker_id: str = 'inline'):
    """Claim and process one job by id. Returns the updated job row."""
    Job = _job_model()
    job = db.session.get(Job, int(job_id))
    if job is None:
        raise JobError('Background job not found.')
    if job.status in ('completed', 'dead_letter', 'cancelled'):
        return job
    if job.status != 'running':
        if job.locked_by and job.locked_by != worker_id:
            return job
        now = _utcnow()
        updated = (Job.query
                   .filter(Job.id == job.id, Job.status == 'queued')
                   .filter((Job.locked_by.is_(None)) |
                           (Job.locked_by == worker_id))
                   .update({'status': 'running', 'locked_at': now,
                            'locked_by': worker_id,
                            'started_at': job.started_at or now,
                            'attempts': (job.attempts or 0) + 1},
                           synchronize_session=False))
        db.session.commit()
        if not updated:
            db.session.refresh(job)
            if job.status == 'running':
                return job
            return job
        db.session.refresh(job)
    handler = handler_for(job.kind)
    if handler is None:
        return _finish_failure(job, JobError(
            f'No handler registered for job kind {job.kind!r}.'), permanent=True)
    try:
        result = handler(job)
        return _finish_success(job, result)
    except PermanentJobError as exc:
        db.session.rollback()
        job = db.session.get(Job, int(job_id))
        return _finish_failure(job, exc, permanent=True)
    except Exception as exc:
        logger.exception('Background job %s (%s) failed', job_id, job.kind)
        db.session.rollback()
        job = db.session.get(Job, int(job_id))
        if job is None:
            raise JobError('Background job disappeared after failure.') from exc
        return _finish_failure(job, exc, permanent=False)


def recover_stale(lease_minutes: int = LEASE_MINUTES) -> int:
    """Requeue jobs whose worker lease expired."""
    Job = _job_model()
    cutoff = _utcnow() - timedelta(minutes=max(1, int(lease_minutes)))
    rows = Job.query.filter(Job.status == 'running').all()
    recovered = 0
    for job in rows:
        locked = job.locked_at or job.started_at
        if locked is None or locked < cutoff:
            job.status = 'queued'
            job.locked_at = None
            job.locked_by = None
            recovered += 1
    if recovered:
        db.session.commit()
    return recovered


def run_pending(limit: int = 20, worker_id: str = 'worker') -> list[Any]:
    """Process up to *limit* due queued jobs."""
    recover_stale()
    processed = []
    for _ in range(max(1, int(limit or 1))):
        job = _claim_next(worker_id)
        if job is None:
            break
        processed.append(process_job(job.id, worker_id=worker_id))
    return processed


def reset_worker() -> None:
    """Testing helper: allow a fresh worker thread after env changes."""
    global _WORKER, _WORKER_APP
    with _WORKER_LOCK:
        _WORKER = None
        _WORKER_APP = None


def ensure_worker(app=None, poll_seconds: float | None = None):
    """Start the lazy in-process worker thread for the current app.

    Production deployments can disable it with ``QF_JOB_WORKER=0`` and run
    ``manage.py worker`` instead.
    """
    global _WORKER, _WORKER_APP
    if str(os.environ.get('QF_JOB_WORKER', '1')).lower() in ('0', 'false', 'no'):
        return None
    if app is None:
        from flask import current_app, has_app_context
        if not has_app_context():
            return None
        app = current_app._get_current_object()
    with _WORKER_LOCK:
        if _WORKER is not None and _WORKER.is_alive() and _WORKER_APP is app:
            return _WORKER
        stop_event = threading.Event()
        interval = poll_seconds or WORKER_POLL_SECONDS

        def _loop():
            from hms.extensions import db as _db
            while not stop_event.is_set():
                try:
                    with app.app_context():
                        try:
                            run_pending(worker_id=f'worker-{os.getpid()}')
                        finally:
                            _db.session.remove()
                except Exception:  # pragma: no cover - worker resilience
                    logger.exception('QF job worker loop error')
                time.sleep(interval)

        thread = threading.Thread(target=_loop, name='qf-job-worker',
                                  daemon=True)
        thread.start()
        _WORKER = thread
        _WORKER_APP = app
        return thread
