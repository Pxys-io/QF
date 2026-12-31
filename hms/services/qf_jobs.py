"""Generic Qrokflow job queue for long-running exports and reports."""
from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timedelta

from hms.extensions import db
from hms.services.qf_models import get_model


def _model():
    return (get_model('ReportJobs') or get_model('ReportJob') or get_model('ReportJob'))


def _now():
    return datetime.utcnow()


def _job(job_id):
    Job = _model()
    if Job is None:
        return None
    try:
        return db.session.get(Job, int(job_id))
    except Exception:
        return None


def create_job(page_key=None, export_key=None, report_key=None, fmt='csv',
               params=None, actor=None, kind='export'):
    Job = _model()
    if Job is None:
        raise RuntimeError('ReportJob model is not available')
    record = Job()
    record.page_key = page_key
    record.export_key = export_key
    record.report_key = report_key
    record.format = fmt or 'csv'
    record.params = params or {}
    record.status = 'queued'
    record.progress = 0
    record.requested_by = getattr(actor, 'id', None) if actor is not None else None
    record.created_at = _now()
    db.session.add(record)
    db.session.commit()
    return record


def get_job(job_id):
    record = _job(job_id)
    if record is None:
        return None
    return _serialize(record)


def _serialize(record):
    return {
        'id': record.id,
        'job_id': record.id,
        'page_key': getattr(record, 'page_key', None),
        'export_key': getattr(record, 'export_key', None),
        'report_key': getattr(record, 'report_key', None),
        'format': getattr(record, 'format', 'csv'),
        'params': getattr(record, 'params', None),
        'status': getattr(record, 'status', 'queued'),
        'progress': getattr(record, 'progress', 0),
        'result_path': getattr(record, 'result_path', None),
        'error': getattr(record, 'error', None),
        'expires_at': getattr(record, 'expires_at', None),
        'created_at': getattr(record, 'created_at', None),
        'finished_at': getattr(record, 'finished_at', None),
        'download_url': f"/q/api/jobs/{record.id}/download",
    }


def _mimetype(fmt):
    return {
        'csv': 'text/csv',
        'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'pdf': 'application/pdf',
        'print': 'text/html',
    }.get((fmt or 'csv').lower(), 'application/octet-stream')


def _run_export_job(app, job_id):
    with app.app_context():
        Job = _model()
        record = db.session.get(Job, int(job_id))
        if record is None:
            return
        record.status = 'running'
        record.started_at = _now() if hasattr(record, 'started_at') else record.created_at
        db.session.commit()
        try:
            from hms.services.pages import run_page_export
            spec, rows = run_page_export(record.page_key, record.export_key,
                                         _actor_from_id(record.requested_by),
                                         record.params or {})
            upload_folder = app.config.get('UPLOAD_FOLDER', 'uploads')
            os.makedirs(os.path.join(upload_folder, 'reports'), exist_ok=True)
            fmt = (record.format or 'csv').lower()
            filename = (spec.get('filename') or f"{record.export_key or 'report'}.{fmt}")
            # normalise extension
            if not filename.lower().endswith('.' + fmt):
                filename = f"{filename.rsplit('.', 1)[0]}.{fmt}"
            path = os.path.join(upload_folder, 'reports', f"job_{record.id}_{filename}")
            _write_export(path, fmt, spec, rows, app)
            record.result_path = os.path.relpath(path, upload_folder)
            record.status = 'completed'
            record.progress = 100
            record.finished_at = _now()
            record.expires_at = _now() + timedelta(hours=24)
            db.session.commit()
        except Exception as exc:  # pragma: no cover - defensive
            record.status = 'failed'
            record.error = str(exc)
            record.finished_at = _now()
            db.session.commit()


def _actor_from_id(user_id):
    if user_id is None:
        return None
    try:
        from hms.models import User
        return db.session.get(User, int(user_id))
    except Exception:
        return None


def _write_export(path, fmt, spec, rows, app):
    import csv, io, json
    columns = spec.get('columns')
    if columns:
        headers = [c.get('label', c['key']) if isinstance(c, dict) else c for c in columns]
        keys = [c['key'] if isinstance(c, dict) else c for c in columns]
    else:
        keys = list(rows[0].keys()) if rows else []
        headers = keys
    if fmt == 'csv':
        with open(path, 'w', newline='', encoding='utf-8') as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            for row in rows:
                vals = []
                for k in keys:
                    v = row.get(k, '') if isinstance(row, dict) else ''
                    if isinstance(v, (dict, list)):
                        v = json.dumps(v)
                    vals.append(v)
                writer.writerow(vals)
    elif fmt == 'xlsx':
        try:
            from openpyxl import Workbook
        except Exception as exc:
            raise RuntimeError('openpyxl not installed') from exc
        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        for row in rows:
            ws.append([row.get(k, '') if isinstance(row, dict) else '' for k in keys])
        wb.save(path)
    elif fmt == 'pdf':
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.pdfgen import canvas
        except Exception as exc:
            raise RuntimeError('reportlab not installed') from exc
        c = canvas.Canvas(path, pagesize=letter)
        y = 750
        c.drawString(40, y, ', '.join(str(h) for h in headers))
        y -= 20
        for row in rows[:1000]:
            c.drawString(40, y, ', '.join(str(row.get(k, '')) if isinstance(row, dict) else '' for k in keys)[:120])
            y -= 14
            if y < 40:
                c.showPage()
                y = 750
        c.save()
    elif fmt == 'print':
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('<html><body><table><tr>')
            fh.write(''.join(f'<th>{h}</th>' for h in headers))
            fh.write('</tr>')
            for row in rows:
                fh.write('<tr>' + ''.join(f'<td>{row.get(k, "") if isinstance(row, dict) else ""}</td>' for k in keys) + '</tr>')
            fh.write('</table></body></html>')
    else:
        # default csv
        with open(path, 'w', newline='', encoding='utf-8') as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            for row in rows:
                writer.writerow([row.get(k, '') if isinstance(row, dict) else '' for k in keys])


def enqueue_job(page_key, export_key, actor, params=None, fmt='csv', **kwargs):
    record = create_job(page_key=page_key, export_key=export_key, fmt=fmt,
                        params=params or {}, actor=actor)
    # resolve app
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        from app import app as _app
        app = _app
    thread = threading.Thread(target=_run_export_job, args=(app, record.id),
                             daemon=True)
    thread.start()
    return _serialize(record)


def start_export_job(*args, **kwargs):
    return enqueue_job(*args, **kwargs)


def run_job(job_id):
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        from app import app as _app
        app = _app
    _run_export_job(app, job_id)
    return get_job(job_id)


def job_status(job_id):
    return get_job(job_id)


def download_job(job_id):
    record = _job(job_id)
    if record is None:
        return None
    if getattr(record, 'status', '') != 'completed':
        return None
    expires = getattr(record, 'expires_at', None)
    if expires is not None and expires < _now():
        return None
    upload_folder = None
    try:
        from flask import current_app
        upload_folder = current_app.config.get('UPLOAD_FOLDER')
    except Exception:
        upload_folder = 'uploads'
    path = os.path.join(upload_folder, record.result_path or '')
    if not os.path.exists(path):
        return None
    return path, os.path.basename(path), _mimetype(record.format)

# ---------------------------------------------------------------------------
# Generic background callable jobs (used by webhooks/integrations)
# ---------------------------------------------------------------------------

def enqueue_callable(fn, *args, delay_seconds: int = 0, name: str = 'qf-job', **kwargs):
    """Run a callable in a background thread with app context.

    This is the lightweight generic worker used by integration delivery and
    other async runtime tasks (issue 2.3 / 3.2).
    """
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        app = None

    def worker():
        if delay_seconds:
            import time as _time
            _time.sleep(max(0, int(delay_seconds)))
        try:
            if app is not None:
                with app.app_context():
                    fn(*args, **kwargs)
            else:
                fn(*args, **kwargs)
        except Exception:
            # callable is responsible for its own error handling/persistence
            try:
                if app is not None:
                    with app.app_context():
                        from hms.extensions import db
                        db.session.rollback()
            except Exception:
                pass

    thread = threading.Thread(target=worker, daemon=True, name=name)
    thread.start()
    return thread



# aliases
enqueue_export = enqueue_job
create_export_job = enqueue_job
get_job_status = get_job
download_export = download_job
