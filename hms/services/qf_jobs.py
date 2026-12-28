"""Generic DB-backed background jobs for QF (exports, scheduled work, etc.).

Jobs are queued in ``qf_jobs`` and processed by a worker command/process.
No in-request threads are used for execution; the HTTP request enqueues and
returns job status. Tests/workers can run jobs inline via ``run_job``.
"""
from __future__ import annotations

import csv
import io
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app

from hms.extensions import db
from hms.services.qf_models import get_model


class QFJobError(Exception):
    pass


def _now():
    return datetime.utcnow()


def _jobs_dir() -> Path:
    root = Path(current_app.instance_path) / 'qf_jobs'
    root.mkdir(parents=True, exist_ok=True)
    return root


def _model(name):
    model = get_model(name)
    if model is None:
        raise QFJobError(f'Model {name} is not available. Run migrations/reset-db.')
    return model


def enqueue_job(*, kind: str, payload: dict, actor_id: int | None = None,
                page_key: str | None = None, permission: str | None = None,
                filename: str | None = None, content_type: str | None = None,
                expires_in_seconds: int = 3600) -> dict:
    Job = _model('QfJobs')
    now = _now()
    job = Job(
        kind=kind,
        status='queued',
        payload=payload or {},
        actor_id=actor_id,
        page_key=page_key,
        permission=permission,
        filename=filename,
        content_type=content_type,
        progress=0,
        attempts=0,
        max_attempts=1,
        expires_at=now + timedelta(seconds=max(60, int(expires_in_seconds or 3600))),
        created_at=now,
        updated_at=now,
    )
    db.session.add(job)
    db.session.flush()
    _audit('qf_jobs', job.id, 'JOB_ENQUEUE', actor_id,
           new={'kind': kind, 'page_key': page_key, 'filename': filename})
    return serialize_job(job)


def get_job(job_id: int):
    Job = _model('QfJobs')
    return db.session.get(Job, int(job_id))


def serialize_job(job) -> dict:
    if job is None:
        return {}
    return {
        'id': job.id,
        'kind': job.kind,
        'status': job.status,
        'page_key': job.page_key,
        'filename': job.filename,
        'content_type': job.content_type,
        'size_bytes': job.size_bytes,
        'progress': job.progress or 0,
        'error': job.error,
        'result': job.result or {},
        'expires_at': job.expires_at.isoformat() if job.expires_at else None,
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'finished_at': job.finished_at.isoformat() if job.finished_at else None,
    }


def _audit(table, record_id, action, actor_id=None, old=None, new=None):
    AuditLog = get_model('AuditLog')
    if AuditLog is None:
        return
    db.session.add(AuditLog(table_name=table, record_id=int(record_id),
                            action=action, old_values=old, new_values=new,
                            user_id=actor_id, timestamp=_now()))


def claim_next_job(kind: str | None = None):
    Job = _model('QfJobs')
    q = Job.query.filter_by(status='queued')
    if kind:
        q = q.filter_by(kind=kind)
    now = _now()
    q = q.filter((Job.expires_at.is_(None)) | (Job.expires_at > now))
    job = q.order_by(Job.id.asc()).first()
    if job is None:
        return None
    job.status = 'running'
    job.started_at = now
    job.attempts = int(job.attempts or 0) + 1
    job.updated_at = now
    db.session.flush()
    return job


def mark_job_failed(job, error: str, *, actor_id=None):
    job.status = 'failed'
    job.error = str(error)[:4000]
    job.finished_at = _now()
    job.updated_at = job.finished_at
    _audit('qf_jobs', job.id, 'JOB_FAIL', actor_id, new={'error': job.error})
    db.session.flush()


def mark_job_succeeded(job, *, result=None, file_path=None, filename=None,
                       content_type=None, size_bytes=None, actor_id=None):
    job.status = 'succeeded'
    job.result = result or {}
    job.file_path = file_path
    if filename:
        job.filename = filename
    if content_type:
        job.content_type = content_type
    job.size_bytes = size_bytes
    job.progress = 100
    job.finished_at = _now()
    job.updated_at = job.finished_at
    _audit('qf_jobs', job.id, 'JOB_COMPLETE', actor_id,
           new={'filename': job.filename, 'size_bytes': size_bytes})
    db.session.flush()


def cleanup_expired_jobs(*, actor_id=None) -> int:
    Job = _model('QfJobs')
    now = _now()
    expired = Job.query.filter(Job.expires_at.isnot(None), Job.expires_at <= now,
                               Job.status.in_(['queued', 'succeeded', 'failed'])).all()
    count = 0
    for job in expired:
        # remove file if present
        if job.file_path:
            try:
                p = Path(job.file_path)
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        if job.status == 'succeeded':
            job.status = 'expired'
            job.updated_at = now
            _audit('qf_jobs', job.id, 'JOB_EXPIRE', actor_id)
        elif job.status == 'queued':
            job.status = 'expired'
            job.error = (job.error or '') or 'Expired before execution.'
            job.updated_at = now
            _audit('qf_jobs', job.id, 'JOB_EXPIRE', actor_id)
        count += 1
    db.session.flush()
    return count


# ---------------------------------------------------------------------------
# Export rendering (generic)
# ---------------------------------------------------------------------------

def _normalize_columns(spec: dict, rows: list[dict]) -> list[dict]:
    columns = spec.get('columns')
    if columns:
        out = []
        for c in columns:
            if isinstance(c, dict):
                out.append({'key': c.get('key'), 'label': c.get('label', c.get('key')), 'format': c.get('format')})
            else:
                out.append({'key': c, 'label': str(c), 'format': None})
        return [c for c in out if c.get('key')]
    keys = list(rows[0].keys()) if rows else []
    return [{'key': k, 'label': k, 'format': None} for k in keys]


def _cell(value, fmt=None):
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    if fmt == 'money' and value not in (None, ''):
        try:
            return f"{float(value):.2f}"
        except Exception:
            return value
    return '' if value is None else value


def render_export_rows(*, spec: dict, rows: list[dict], fmt: str, page_key: str = '', params: dict | None = None) -> tuple[bytes, str, str]:
    """Return (bytes, content_type, filename)."""
    fmt = (fmt or 'csv').lower().strip()
    base = (spec.get('filename') or f"{page_key or 'report'}_{spec.get('key','export')}")
    if '.' in base:
        base = base.rsplit('.', 1)[0]
    params = params or {}
    columns = _normalize_columns(spec, rows)
    title = spec.get('title') or spec.get('label') or page_key or 'Report'

    if fmt == 'csv':
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([c['label'] for c in columns])
        for row in rows:
            writer.writerow([_cell(row.get(c['key']), c.get('format')) for c in columns])
        return out.getvalue().encode('utf-8'), 'text/csv; charset=utf-8', base + '.csv'

    if fmt == 'xlsx':
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = (spec.get('sheet_name') or 'Report')[:31]
        ws.append([c['label'] for c in columns])
        for row in rows:
            vals = []
            for c in columns:
                v = row.get(c['key'])
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, default=str)
                vals.append(v)
            ws.append(vals)
        # simple header style
        from openpyxl.styles import Font
        for cell in ws[1]:
            cell.font = Font(bold=True)
        bio = io.BytesIO()
        wb.save(bio)
        return bio.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', base + '.xlsx'

    if fmt == 'pdf':
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        bio = io.BytesIO()
        doc = SimpleDocTemplate(bio, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
        styles = getSampleStyleSheet()
        story = [Paragraph(_escape_pdf(title), styles['Title'])]
        meta = []
        for k in ('start_date', 'end_date', 'period', 'start', 'end', 'report_type'):
            if params.get(k):
                meta.append(f"{k.replace('_',' ').title()}: {params[k]}")
        if meta:
            story.append(Paragraph(_escape_pdf(' | '.join(meta)), styles['Normal']))
        story.append(Spacer(1, 8))
        data = [[Paragraph(_escape_pdf(str(c['label'])), styles['Heading5']) for c in columns]]
        for row in rows[:5000]:
            data.append([Paragraph(_escape_pdf(str(_cell(row.get(c['key']), c.get('format')))), styles['Normal']) for c in columns])
        if len(rows) > 5000:
            story.append(Paragraph(_escape_pdf(f'Showing first 5000 of {len(rows)} rows.'), styles['Normal']))
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0f0f0')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#fbfbfb')]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))
        story.append(table)
        doc.build(story)
        return bio.getvalue(), 'application/pdf', base + '.pdf'

    if fmt in ('print', 'html'):
        # print-friendly HTML; browser Save as PDF
        html = render_export_html(spec=spec, rows=rows, page_key=page_key, params=params, title=title)
        return html.encode('utf-8'), 'text/html; charset=utf-8', base + '.html'

    raise QFJobError(f'Unsupported export format {fmt!r}.')


def _escape_pdf(value: str) -> str:
    return (value or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def render_export_html(*, spec: dict, rows: list[dict], page_key: str = '', params: dict | None = None, title: str = 'Report') -> str:
    columns = _normalize_columns(spec, rows)
    params = params or {}
    meta_parts = []
    for k in ('start_date', 'end_date', 'period', 'start', 'end', 'report_type'):
        if params.get(k):
            meta_parts.append(f"<span><strong>{_escape_pdf(k.replace('_',' ').title())}:</strong> {_escape_pdf(str(params[k]))}</span>")
    thead = ''.join(f"<th>{_escape_pdf(str(c['label']))}</th>" for c in columns)
    body_rows = []
    for row in rows:
        tds = ''.join(f"<td>{_escape_pdf(str(_cell(row.get(c['key']), c.get('format'))))}</td>" for c in columns)
        body_rows.append(f"<tr>{tds}</tr>")
    meta_html = f"<div class='meta'>{' &nbsp; '.join(meta_parts)}</div>" if meta_parts else ''
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{_escape_pdf(title)}</title>
<style>
body{{font-family:Arial,sans-serif;margin:24px;color:#111}}
h1{{font-size:20px;margin:0 0 8px}} .meta{{color:#555;margin-bottom:12px;font-size:12px}}
table{{width:100%;border-collapse:collapse;font-size:12px}}
th,td{{border:1px solid #ddd;padding:6px 8px;vertical-align:top;text-align:left}}
th{{background:#f5f5f5}} tr:nth-child(even){{background:#fafafa}}
@media print{{body{{margin:0}}}}
.toolbar{{margin-bottom:12px}} @media print{{.toolbar{{display:none}}}}
</style></head><body>
<div class="toolbar"><button onclick="window.print()">Print / Save PDF</button></div>
<h1>{_escape_pdf(title)}</h1>
{meta_html}
<table><thead><tr>{thead}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>
</body></html>"""


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------

def _run_export_job(job) -> dict:
    from hms.services.pages import run_page_export
    from hms.services.qf_models import get_model
    payload = job.payload or {}
    page_key = payload.get('page_key') or job.page_key
    export_key = payload.get('export_key')
    fmt = (payload.get('format') or 'csv').lower()
    params = payload.get('params') or {}
    actor_id = payload.get('actor_id') or job.actor_id
    User = get_model('User')
    actor = db.session.get(User, int(actor_id)) if actor_id and User else None
    if actor is None:
        # system/anonymous execution is not allowed for permissioned exports
        raise QFJobError('Export job requires a valid actor.')
    spec, rows = run_page_export(page_key, export_key, actor, params)
    # include key in spec for filename
    spec = dict(spec or {})
    spec.setdefault('key', export_key)
    content, content_type, filename = render_export_rows(spec=spec, rows=rows, fmt=fmt, page_key=page_key, params=params)
    out_dir = _jobs_dir()
    safe_name = f"job-{job.id}-{filename}".replace('/', '_')
    path = out_dir / safe_name
    path.write_bytes(content)
    return {
        'file_path': str(path),
        'filename': filename,
        'content_type': content_type,
        'size_bytes': len(content),
        'row_count': len(rows),
        'format': fmt,
    }


def run_job(job_id: int, *, actor_id=None) -> dict:
    job = get_job(job_id)
    if job is None:
        raise QFJobError('Job not found.')
    if job.status in ('succeeded', 'failed', 'expired', 'cancelled'):
        return serialize_job(job)
    if job.status != 'running':
        job.status = 'running'
        job.started_at = _now()
        job.attempts = int(job.attempts or 0) + 1
        job.updated_at = _now()
        db.session.flush()
    try:
        if job.kind == 'report.export':
            result = _run_export_job(job)
        else:
            raise QFJobError(f'Unsupported job kind {job.kind!r}.')
        mark_job_succeeded(job, result={'row_count': result.get('row_count'), 'format': result.get('format')},
                           file_path=result['file_path'], filename=result['filename'],
                           content_type=result['content_type'], size_bytes=result['size_bytes'],
                           actor_id=actor_id or job.actor_id)
        db.session.commit()
        return serialize_job(job)
    except Exception as exc:
        db.session.rollback()
        # reload job after rollback
        job = get_job(job_id)
        if job is not None:
            mark_job_failed(job, str(exc), actor_id=actor_id or job.actor_id)
            db.session.commit()
        return serialize_job(job) if job else {'id': job_id, 'status': 'failed', 'error': str(exc)}


def run_next_job(*, kind: str | None = None, actor_id=None):
    job = claim_next_job(kind=kind)
    if job is None:
        return None
    db.session.commit()
    return run_job(job.id, actor_id=actor_id)


# ---------------------------------------------------------------------------
# Report schedules / deliveries (minimal 3.2/3.3-compatible primitives)
# ---------------------------------------------------------------------------

def _parse_cron_next(cron, now):
    """Minimal cron support: @hourly, @daily, @weekly, or */N * * * * minutes."""
    if not cron:
        return None
    cron = str(cron).strip()
    if cron == '@hourly':
        return now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if cron == '@daily':
        return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
    if cron == '@weekly':
        return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=7))
    parts = cron.split()
    if len(parts) == 5 and parts[0].startswith('*/'):
        try:
            n = max(1, int(parts[0][2:]))
            return now + timedelta(minutes=n)
        except Exception:
            return None
    return now + timedelta(days=1)


def deliver_report(*, run, recipients, subject, body, attachment_path=None,
                   attachment_name=None, channel='email'):
    """Test adapter delivery: records delivery entries; no external SMTP required."""
    Delivery = _model('QfReportDeliveries')
    out = []
    for recipient in recipients or []:
        rec = str(recipient).strip()
        if not rec:
            continue
        delivery = Delivery(run_id=run.id if run else None, channel=channel, recipient=rec,
                            subject=str(subject)[:255], status='sent',
                            payload={'body': body, 'attachment_name': attachment_name,
                                     'attachment_path': attachment_path},
                            sent_at=_now(), created_at=_now())
        db.session.add(delivery)
        out.append({'recipient': rec, 'status': 'sent', 'channel': channel})
    db.session.flush()
    return out


def run_schedule(schedule_id, *, actor_id=None, inline=True):
    Schedule = _model('QfReportSchedules')
    Run = _model('QfReportRuns')
    schedule = db.session.get(Schedule, int(schedule_id))
    if schedule is None:
        raise QFJobError('Schedule not found.')
    now = _now()
    run = Run(schedule_id=schedule.id, page_key=schedule.page_key,
              export_key=schedule.export_key, format=(schedule.format or 'csv'),
              params=schedule.params or {}, status='queued', actor_id=actor_id or schedule.created_by,
              recipients=schedule.recipients or [], created_at=now)
    db.session.add(run)
    db.session.flush()
    _audit('qf_report_runs', run.id, 'REPORT_RUN_CREATE', actor_id or schedule.created_by,
           new={'schedule_id': schedule.id, 'page_key': schedule.page_key})

    job = enqueue_job(kind='report.export',
                      payload={'page_key': schedule.page_key,
                               'export_key': schedule.export_key,
                               'format': (schedule.format or 'csv'),
                               'params': schedule.params or {},
                               'actor_id': actor_id or schedule.created_by,
                               'run_id': run.id},
                      actor_id=actor_id or schedule.created_by,
                      page_key=schedule.page_key,
                      filename=f"{schedule.export_key}.{schedule.format or 'csv'}")
    job_row = get_job(job['id'])
    run.job_id = job_row.id
    run.status = 'running'
    db.session.flush()
    db.session.commit()

    if inline:
        run_job(job_row.id, actor_id=actor_id or schedule.created_by)
        job_row = get_job(job_row.id)
        run = db.session.get(Run, run.id)
        if job_row and job_row.status == 'succeeded':
            recipients = schedule.recipients or []
            if isinstance(recipients, str):
                recipients = [r.strip() for r in recipients.split(',') if r.strip()]
            deliveries = deliver_report(run=run, recipients=recipients,
                                        subject=f"Report: {schedule.name}",
                                        body=f"Scheduled report {schedule.name} ({schedule.page_key}/{schedule.export_key}) is ready.",
                                        attachment_path=job_row.file_path,
                                        attachment_name=job_row.filename,
                                        channel=schedule.channel or 'email')
            run.status = 'delivered' if deliveries else 'succeeded'
            run.delivery_status = 'sent' if deliveries else 'none'
            run.finished_at = _now()
        else:
            run.status = 'failed'
            run.delivery_status = 'failed'
            run.error = (job_row.error if job_row else 'Job failed')
            run.finished_at = _now()
        schedule.last_run_at = _now()
        schedule.next_run_at = _parse_cron_next(schedule.cron, _now())
        schedule.updated_at = _now()
        db.session.commit()
        return {'run_id': run.id, 'job_id': job_row.id if job_row else None, 'status': run.status,
                'delivery_status': run.delivery_status}

    schedule.last_run_at = _now()
    schedule.next_run_at = _parse_cron_next(schedule.cron, _now())
    schedule.updated_at = _now()
    db.session.commit()
    return {'run_id': run.id, 'job_id': job_row.id, 'status': run.status}


def run_due_schedules(*, actor_id=None, now=None, inline=True):
    Schedule = _model('QfReportSchedules')
    now = now or _now()
    schedules = Schedule.query.filter_by(enabled=True).all()
    results = []
    for sched in schedules:
        due = sched.next_run_at is None or sched.next_run_at <= now
        if not due:
            continue
        results.append(run_schedule(sched.id, actor_id=actor_id, inline=inline))
    return results
