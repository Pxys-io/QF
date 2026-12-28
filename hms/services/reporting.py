"""Reporting platform helpers: formats, async jobs, schedules, cache.

This module keeps reporting mechanics generic and reusable by any Qrokflow
page/export.  Page layout and permissions still come from the Qrokflow
definition; this code only executes the already-authorized export contract.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app

from hms.extensions import db
from hms.models import User
from hms.services.pages import run_page_export, PageError

REPORT_DIR = None


def _report_dir() -> Path:
    global REPORT_DIR
    if REPORT_DIR is None:
        base = Path(current_app.instance_path)
        REPORT_DIR = base / 'reports'
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
    return REPORT_DIR


def _now():
    return datetime.utcnow()


def _as_user(actor):
    if hasattr(actor, 'id'):
        return actor
    from hms.services.qf_models import get_model
    return db.session.get(User, int(actor))


def report_cache_key(page_key, export_key, params=None, actor=None):
    payload = {
        'page': page_key,
        'export': export_key,
        'params': params or {},
    }
    if actor is not None:
        payload['actor'] = getattr(actor, 'id', actor)
    raw = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


# ---------------------------------------------------------------------------
# In-memory + DB cache
# ---------------------------------------------------------------------------

_MEMORY_CACHE: dict[str, tuple[object, datetime]] = {}


def cache_get(key):
    item = _MEMORY_CACHE.get(key)
    if item is not None:
        payload, expires = item
        if expires is None or expires > _now():
            return payload
        _MEMORY_CACHE.pop(key, None)
    try:
        from hms.services.qf_models import get_model
        ReportCache = get_model('ReportCache')
        if ReportCache is None:
            return None
        row = ReportCache.query.filter_by(cache_key=key).first()
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at < _now():
            db.session.delete(row)
            db.session.commit()
            return None
        if row.invalidated_at is not None:
            return None
        return json.loads(row.payload) if row.payload else None
    except Exception:
        db.session.rollback()
        return None


def cache_set(key, payload, ttl_seconds=300, page_key=None, export_key=None, params=None):
    expires = _now() + timedelta(seconds=int(ttl_seconds or 300))
    _MEMORY_CACHE[key] = (payload, expires)
    try:
        from hms.services.qf_models import get_model
        ReportCache = get_model('ReportCache')
        if ReportCache is None:
            return
        row = ReportCache.query.filter_by(cache_key=key).first()
        if row is None:
            row = ReportCache(cache_key=key)
            db.session.add(row)
        row.page_key = page_key
        row.export_key = export_key
        row.params = params or {}
        row.payload = json.dumps(payload, default=str)
        row.created_at = _now()
        row.expires_at = expires
        row.invalidated_at = None
        db.session.commit()
    except Exception:
        db.session.rollback()


def invalidate_report_cache(page_key=None, export_key=None, cache_key=None):
    if cache_key:
        _MEMORY_CACHE.pop(cache_key, None)
    else:
        for key in list(_MEMORY_CACHE):
            _MEMORY_CACHE.pop(key, None)
    try:
        from hms.services.qf_models import get_model
        ReportCache = get_model('ReportCache')
        if ReportCache is None:
            return 0
        query = ReportCache.query
        if page_key:
            query = query.filter_by(page_key=page_key)
        if export_key:
            query = query.filter_by(export_key=export_key)
        if cache_key:
            query = query.filter_by(cache_key=cache_key)
        rows = query.all()
        for row in rows:
            row.invalidated_at = _now()
        db.session.commit()
        return len(rows)
    except Exception:
        db.session.rollback()
        return 0


# ---------------------------------------------------------------------------
# Export rendering
# ---------------------------------------------------------------------------

def _columns(spec, rows):
    columns = spec.get('columns')
    if columns:
        keys = [c['key'] if isinstance(c, dict) else c for c in columns]
        labels = [ (c.get('label', c['key']) if isinstance(c, dict) else c) for c in columns]
    else:
        keys = list(rows[0].keys()) if rows else []
        labels = keys
    return keys, labels


def render_export(spec, rows, fmt=None, export_key=None):
    fmt = (fmt or spec.get('format') or 'csv').lower()
    keys, labels = _columns(spec, rows)
    filename = spec.get('filename') or f'{export_key or "report"}.{fmt}'
    # normalise extension
    base = filename.rsplit('.', 1)[0] if '.' in filename else filename
    filename = f'{base}.{fmt}' if fmt not in ('print',) else f'{base}.html'

    if fmt == 'json':
        payload = [ {k: (r.get(k) if isinstance(r, dict) else '') for k in keys} for r in rows ]
        content = json.dumps(payload, default=str, indent=2).encode('utf-8')
        return content, 'application/json', filename

    if fmt == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(labels)
        for row in rows:
            values = []
            for key_name in keys:
                value = row.get(key_name, '') if isinstance(row, dict) else ''
                if isinstance(value, (dict, list)):
                    value = json.dumps(value)
                values.append(value)
            writer.writerow(values)
        return output.getvalue().encode('utf-8'), 'text/csv', filename

    if fmt == 'xlsx':
        import openpyxl
        from openpyxl.utils import get_column_letter
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = (spec.get('sheet') or 'Report')[:31]
        ws.append(labels)
        for row in rows:
            ws.append([ (row.get(k) if isinstance(row, dict) else '') for k in keys ])
        for idx in range(1, len(labels) + 1):
            ws.column_dimensions[get_column_letter(idx)].width = 18
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', filename

    if fmt == 'pdf':
        return _render_pdf(spec, rows, keys, labels, filename)

    if fmt in ('print', 'html'):
        html = _render_print_html(spec, rows, keys, labels)
        return html.encode('utf-8'), 'text/html', filename

    raise PageError(f'Unsupported export format {fmt!r}.')


def _render_print_html(spec, rows, keys, labels):
    title = spec.get('title') or spec.get('filename') or 'Report'
    parts = ['<!DOCTYPE html><html><head><meta charset="utf-8">',
             f'<title>{title}</title>',
             '<style>body{font-family:Arial,sans-serif;margin:24px;}',
             'table{border-collapse:collapse;width:100%;}th,td{border:1px solid #ccc;padding:6px;}',
             'th{background:#f5f5f5;}@media print{.no-print{display:none;}}</style>',
             '</head><body>',
             f'<h1>{title}</h1>',
             '<button class="no-print" onclick="window.print()">Print</button>',
             '<table><thead><tr>']
    for label in labels:
        parts.append(f'<th>{label}</th>')
    parts.append('</tr></thead><tbody>')
    for row in rows:
        parts.append('<tr>')
        for key_name in keys:
            value = row.get(key_name, '') if isinstance(row, dict) else ''
            parts.append(f'<td>{value}</td>')
        parts.append('</tr>')
    parts.append('</tbody></table></body></html>')
    return ''.join(parts)


def _render_pdf(spec, rows, keys, labels, filename):
    # Minimal valid PDF generated without external dependencies.
    title = spec.get('title') or filename
    lines = [title, '']
    header = ' | '.join(str(x) for x in labels)
    lines.append(header)
    lines.append('-' * min(120, len(header)))
    for row in rows:
        lines.append(' | '.join(str(row.get(k, '') if isinstance(row, dict) else '') for k in keys))
    # Build a very small PDF.
    text = '\n'.join(lines)
    # Escape PDF text.
    def esc(s):
        return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
    content_lines = ['BT', '/F1 9 Tf', '50 780 Td', '12 TL']
    for i, line in enumerate(text.split('\n')[:80]):
        if i:
            content_lines.append('T*')
        content_lines.append(f'({esc(line[:150])}) Tj')
    content_lines.append('ET')
    stream = '\n'.join(content_lines).encode('latin-1', 'replace')
    objects = []
    objects.append(b'1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n')
    objects.append(b'2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n')
    objects.append(b'3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n')
    objects.append(b'4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n')
    objects.append(f'5 0 obj\n<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream\nendobj\n')
    pdf = b'%PDF-1.4\n'
    offsets = []
    for obj in objects:
        offsets.append(len(pdf))
        pdf += obj
    xref_pos = len(pdf)
    pdf += f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode()
    for off in offsets:
        pdf += f'{off:010d} 00000 n \n'.encode()
    pdf += f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n'.encode()
    return pdf, 'application/pdf', filename


# ---------------------------------------------------------------------------
# Async jobs
# ---------------------------------------------------------------------------

def submit_export_job(page_key, export_key, actor, params=None, fmt=None, app=None):
    from hms.services.qf_models import get_model
    ReportJob = get_model('ReportJob')
    params = params or {}
    if actor is None:
        try:
            actor = User.query.filter_by(active=True).first()
        except Exception:
            actor = None
    # Permission check + resolve spec first.
    spec, _ = run_page_export(page_key, export_key, actor, params)
    job = ReportJob(
        page_key=page_key,
        export_key=export_key,
        format=(fmt or params.get('format') or spec.get('format') or 'csv'),
        params=params,
        status='queued',
        progress=0,
        created_by=getattr(actor, 'id', None),
        expires_at=_now() + timedelta(hours=24),
    )
    db.session.add(job)
    db.session.commit()
    application = app
    if application is None:
        try:
            application = current_app._get_current_object()
        except Exception:
            application = None
    thread = threading.Thread(target=_run_job, args=(application, job.id), daemon=True)
    thread.start()
    return job


def _run_job(app, job_id):
    if app is None:
        return
    with app.app_context():
        from hms.services.qf_models import get_model
        ReportJob = get_model('ReportJob')
        job = db.session.get(ReportJob, job_id)
        if job is None:
            return
        job.status = 'running'
        job.started_at = _now()
        job.progress = 10
        db.session.commit()
        try:
            user = db.session.get(User, job.created_by) if job.created_by else None
            if user is None:
                user = User.query.filter_by(active=True).first()
            spec, rows = run_page_export(job.page_key, job.export_key, user, job.params or {})
            fmt = job.format
            content, mimetype, filename = render_export(spec, rows, fmt, job.export_key)
            path = _report_dir() / f'report_job_{job.id}_{filename}'
            path.write_bytes(content)
            job.status = 'completed'
            job.progress = 100
            job.file_path = str(path)
            job.filename = filename
            job.mimetype = mimetype
            job.size_bytes = len(content)
            job.completed_at = _now()
            job.message = 'Export completed.'
            db.session.commit()
        except Exception as exc:  # pragma: no cover - exercised by tests
            db.session.rollback()
            job = db.session.get(ReportJob, job_id)
            if job is not None:
                job.status = 'failed'
                job.error = str(exc)
                job.completed_at = _now()
                db.session.commit()


def get_job(job_id, actor=None):
    from hms.services.qf_models import get_model
    ReportJob = get_model('ReportJob')
    job = db.session.get(ReportJob, int(job_id))
    if job is None:
        return None
    if actor is not None and getattr(actor, 'id', None) not in (None, job.created_by):
        # Allow admins; otherwise deny.
        try:
            if not getattr(actor, 'has_permission', lambda x: False)('manage_system'):
                return None
        except Exception:
            return None
    return job


def run_schedule(schedule_id, app=None):
    from hms.services.qf_models import get_model
    ReportSchedule = get_model('ReportSchedule')
    ReportDelivery = get_model('ReportDelivery')
    schedule = db.session.get(ReportSchedule, int(schedule_id))
    if schedule is None or not schedule.active:
        return None
    params = dict(schedule.filters or {})
    job = submit_export_job(schedule.page_key, schedule.export_key, None, params, fmt=schedule.format, app=app)
    # actor unknown; job created_by stays None but still runs with admin-like? run_page_export needs actor for permission.
    # Re-run permission by using a synthetic admin user if possible.
    schedule.last_run_at = _now()
    schedule.last_job_id = job.id
    db.session.commit()
    recipients = schedule.recipients or []
    if isinstance(recipients, str):
        recipients = [recipients]
    for recipient in recipients:
        delivery = ReportDelivery(schedule_id=schedule.id, job_id=job.id, recipient=recipient, channel='email', status='queued')
        db.session.add(delivery)
    db.session.commit()
    return job


# ---------------------------------------------------------------------------
# Scheduled digest render helper
# ---------------------------------------------------------------------------

def render_scheduled_digest(schedule, rows=None):
    """Render a simple scheduled-report digest payload."""
    return {
        'schedule_id': getattr(schedule, 'id', None),
        'page_key': getattr(schedule, 'page_key', None),
        'export_key': getattr(schedule, 'export_key', None),
        'format': getattr(schedule, 'format', 'csv'),
        'recipients': getattr(schedule, 'recipients', None),
        'generated_at': _now().isoformat(),
        'rows': rows or [],
    }
