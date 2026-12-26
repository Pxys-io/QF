"""Reporting platform primitives: async export jobs, scheduled reports, caching.

This module provides generic, page-agnostic helpers used by the Qrokflow page
router and (optionally) by other capabilities.  It intentionally avoids
page-specific logic; all page/export resolution goes through
``hms.services.pages``.
"""
from __future__ import annotations

import csv
import io
import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta

from flask import current_app
from hms.extensions import db
from hms.models import ReportJob, ScheduledReport, ReportRun, ReportDelivery, ReportCache
from hms.services.pages import run_page_export, published_page


_UPLOAD_DIR = os.path.join(os.getcwd(), 'instance', 'report_files')


def _ensure_dir():
    os.makedirs(_UPLOAD_DIR, exist_ok=True)


def _mime(fmt):
    return {
        'csv': 'text/csv',
        'json': 'application/json',
        'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'pdf': 'application/pdf',
        'print': 'text/html',
    }.get(fmt, 'application/octet-stream')


def _file_ext(fmt):
    return {'csv': 'csv', 'json': 'json', 'xlsx': 'xlsx', 'pdf': 'pdf', 'print': 'html'}.get(fmt, 'bin')


def _rows_to_csv(rows, columns):
    output = io.StringIO()
    writer = csv.writer(output)
    if columns:
        writer.writerow([c.get('label', c['key']) if isinstance(c, dict) else c for c in columns])
        keys = [c['key'] if isinstance(c, dict) else c for c in columns]
    else:
        keys = list(rows[0].keys()) if rows else []
        writer.writerow(keys)
    for row in rows:
        values = []
        for key_name in keys:
            value = row.get(key_name, '') if isinstance(row, dict) else ''
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            values.append(value)
        writer.writerow(values)
    return output.getvalue().encode('utf-8')


def _rows_to_json(rows):
    return json.dumps(rows, default=str, indent=2).encode('utf-8')


def _rows_to_xlsx(rows, columns):
    try:
        import openpyxl
        from openpyxl.utils import get_column_letter
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Report'
        if columns:
            headers = [c.get('label', c['key']) if isinstance(c, dict) else c for c in columns]
            keys = [c['key'] if isinstance(c, dict) else c for c in columns]
        else:
            keys = list(rows[0].keys()) if rows else []
            headers = keys
        ws.append(headers)
        for row in rows:
            ws.append([row.get(k, '') if isinstance(row, dict) else '' for k in keys])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    except Exception:
        # Minimal xlsx via zipfile
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
            z.writestr('_rels/.rels', '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr('xl/workbook.xml', '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Report" sheetId="1" r:id="rId1"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels', '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
            # sheet
            rows_xml = '<sheetData>'
            # header
            if columns:
                headers = [c.get('label', c['key']) if isinstance(c, dict) else c for c in columns]
            else:
                headers = list(rows[0].keys()) if rows else []
            def cell_ref(r, c):
                return f'{chr(64+c)}{r}'
            r = 1
            for ci, h in enumerate(headers, 1):
                rows_xml += f'<c r="{cell_ref(r,ci)}" t="inlineStr"><is><t>{h}</t></is></c>'
            # Actually need row wrapper
            rows_xml = '<sheetData>'
            # rebuild properly
            rows_xml = '<sheetData>'
            r = 1
            row_xml = f'<row r="{r}">'
            for ci, h in enumerate(headers, 1):
                row_xml += f'<c r="{cell_ref(r,ci)}" t="inlineStr"><is><t>{_xml_escape(str(h))}</t></is></c>'
            row_xml += '</row>'
            rows_xml += row_xml
            for row in rows:
                r += 1
                row_xml = f'<row r="{r}">'
                for ci, k in enumerate(([c['key'] if isinstance(c, dict) else c for c in columns] if columns else headers), 1):
                    val = row.get(k, '') if isinstance(row, dict) else ''
                    if isinstance(val, (dict, list)):
                        val = json.dumps(val)
                    row_xml += f'<c r="{cell_ref(r,ci)}" t="inlineStr"><is><t>{_xml_escape(str(val))}</t></is></c>'
                row_xml += '</row>'
                rows_xml += row_xml
            rows_xml += '</sheetData>'
            z.writestr('xl/worksheets/sheet1.xml', f'<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{rows_xml}</worksheet>')
        return buf.getvalue()


def _xml_escape(s):
    return (s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            .replace('"', '&quot;'))


def _rows_to_pdf(rows, columns, title='Report'):
    try:
        from reportlab.lib.pagesizes import letter
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter)
        styles = getSampleStyleSheet()
        elements = [Paragraph(title, styles['Title'])]
        if columns:
            headers = [c.get('label', c['key']) if isinstance(c, dict) else c for c in columns]
            keys = [c['key'] if isinstance(c, dict) else c for c in columns]
        else:
            keys = list(rows[0].keys()) if rows else []
            headers = keys
        data = [headers]
        for row in rows:
            data.append([str(row.get(k, '') if isinstance(row, dict) else '') for k in keys])
        t = Table(data)
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                              ('GRID', (0, 0), (-1, -1), 0.5, colors.black)]))
        elements.append(t)
        doc.build(elements)
        return buf.getvalue()
    except Exception:
        # Minimal PDF
        content = f"Report: {title}\nRows: {len(rows)}\n"
        return _minimal_pdf(content)


def _minimal_pdf(text):
    # Build a minimal valid PDF with text
    lines = text.split('\n')
    stream = "BT /F1 12 Tf 72 720 Td\n"
    for i, line in enumerate(lines):
        if i:
            stream += "0 -14 Td\n"
        stream += f"({line}) Tj\n"
    stream += "ET\n"
    pdf = (
        "%PDF-1.4\n"
        "1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        "2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        "4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        f"5 0 obj << /Length {len(stream)} >> stream\n{stream}endstream endobj\n"
        "xref\n0 6\n0000000000 65535 f \n"
    )
    # xref offsets not strictly needed for many readers; append trailer
    pdf += "trailer << /Size 6 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n"
    return pdf.encode('utf-8')


def _rows_to_print(rows, columns, title='Report'):
    if columns:
        headers = [c.get('label', c['key']) if isinstance(c, dict) else c for c in columns]
        keys = [c['key'] if isinstance(c, dict) else c for c in columns]
    else:
        keys = list(rows[0].keys()) if rows else []
        headers = keys
    html = f"<html><head><title>{title}</title></head><body><h1>{title}</h1><table border='1'><tr>"
    for h in headers:
        html += f"<th>{h}</th>"
    html += "</tr>"
    for row in rows:
        html += "<tr>"
        for k in keys:
            val = row.get(k, '') if isinstance(row, dict) else ''
            html += f"<td>{val}</td>"
        html += "</tr>"
    html += "</table></body></html>"
    return html.encode('utf-8')


def generate_export_bytes(spec, rows, fmt=None):
    fmt = fmt or spec.get('format') or 'csv'
    columns = spec.get('columns')
    title = spec.get('title') or spec.get('filename') or 'Report'
    if fmt == 'csv':
        return _rows_to_csv(rows, columns), _mime('csv'), (spec.get('filename') or 'report.csv')
    if fmt == 'json':
        return _rows_to_json(rows), _mime('json'), (spec.get('filename') or 'report.json')
    if fmt == 'xlsx':
        return _rows_to_xlsx(rows, columns), _mime('xlsx'), (spec.get('filename') or 'report.xlsx').replace('.csv', '.xlsx')
    if fmt == 'pdf':
        return _rows_to_pdf(rows, columns, title), _mime('pdf'), (spec.get('filename') or 'report.pdf').replace('.csv', '.pdf')
    if fmt == 'print':
        return _rows_to_print(rows, columns, title), _mime('print'), (spec.get('filename') or 'report.html')
    return _rows_to_csv(rows, columns), _mime('csv'), (spec.get('filename') or 'report.csv')


def start_export_job(page_key, export_key, actor, params, fmt=None, async_run=True):
    _ensure_dir()
    actor_id = getattr(actor, 'id', None)
    spec, rows = run_page_export(page_key, export_key, actor, params or {})
    if fmt is None:
        fmt = params.get('format') if isinstance(params, dict) else None
    fmt = fmt or spec.get('format') or 'csv'
    job = ReportJob(
        page_key=page_key,
        export_key=export_key,
        format=fmt,
        status='queued',
        progress=0,
        params=params or {},
        filename=spec.get('filename'),
        mime_type=_mime(fmt),
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(job)
    db.session.commit()

    def worker(job_id, app_obj=None, actor_id=None):
        try:
            with (app_obj.app_context() if app_obj else current_app.app_context()):
                j = db.session.get(ReportJob, job_id)
                j.status = 'running'
                j.started_at = datetime.utcnow()
                j.progress = 10
                db.session.commit()
                from hms.models import User
                worker_actor = db.session.get(User, actor_id) if actor_id else None
                if worker_actor is None:
                    worker_actor = User.query.first()
                spec2, rows2 = run_page_export(page_key, export_key, worker_actor, params or {})
                j.progress = 50
                db.session.commit()
                data, mime, filename = generate_export_bytes(spec2, rows2, fmt)
                j.progress = 80
                db.session.commit()
                path = os.path.join(_UPLOAD_DIR, f'job_{job_id}.{_file_ext(fmt)}')
                with open(path, 'wb') as f:
                    f.write(data)
                j.file_path = path
                j.filename = filename
                j.mime_type = mime
                j.row_count = len(rows2) if isinstance(rows2, list) else 0
                j.status = 'completed'
                j.progress = 100
                j.completed_at = datetime.utcnow()
                db.session.commit()
        except Exception as exc:
            try:
                with (app_obj.app_context() if app_obj else current_app.app_context()):
                    j = db.session.get(ReportJob, job_id)
                    if j:
                        j.status = 'failed'
                        j.error = str(exc)
                        j.completed_at = datetime.utcnow()
                        db.session.commit()
            except Exception:
                pass

    from flask import current_app as _ca
    app_obj = _ca._get_current_object()
    if async_run:
        t = threading.Thread(target=worker, args=(job.id, app_obj, actor_id), daemon=True)
        t.start()
    else:
        worker(job.id, app_obj, actor_id)
    return job


def get_job(job_id):
    return db.session.get(ReportJob, job_id)


def list_jobs(actor=None, limit=50):
    q = ReportJob.query.order_by(ReportJob.created_at.desc())
    if actor is not None and getattr(actor, 'id', None) is not None:
        q = q.filter_by(created_by=actor.id)
    return q.limit(limit).all()


def invalidate_cache(page_key=None, query_name=None):
    q = ReportCache.query
    if page_key:
        q = q.filter_by(page_key=page_key)
    if query_name:
        q = q.filter_by(query_name=query_name)
    deleted = q.delete()
    db.session.commit()
    return deleted


def cache_result(page_key, query_name, params, result, ttl_seconds=300):
    import hashlib
    key = hashlib.sha256(json.dumps({'p': page_key, 'q': query_name, 'params': params}, sort_keys=True, default=str).encode()).hexdigest()
    existing = ReportCache.query.filter_by(cache_key=key).first()
    expires = datetime.utcnow() + timedelta(seconds=ttl_seconds)
    if existing:
        existing.result = result
        existing.expires_at = expires
    else:
        c = ReportCache(cache_key=key, page_key=page_key, query_name=query_name, params=params, result=result, expires_at=expires)
        db.session.add(c)
    db.session.commit()
    return key


def get_cached(page_key, query_name, params):
    import hashlib
    key = hashlib.sha256(json.dumps({'p': page_key, 'q': query_name, 'params': params}, sort_keys=True, default=str).encode()).hexdigest()
    c = ReportCache.query.filter_by(cache_key=key).first()
    if not c:
        return None
    if c.expires_at and c.expires_at < datetime.utcnow():
        db.session.delete(c)
        db.session.commit()
        return None
    return c.result


def run_scheduled_report(scheduled_id, actor=None, params=None):
    sched = db.session.get(ScheduledReport, scheduled_id)
    if sched is None:
        raise ValueError('Scheduled report not found')
    params = params or sched.filters or {}
    run = ReportRun(
        scheduled_report_id=sched.id,
        page_key=sched.page_key,
        export_key=sched.export_key,
        format=sched.format or 'csv',
        status='queued',
        params=params,
        triggered_by=getattr(actor, 'id', None),
    )
    db.session.add(run)
    db.session.commit()
    job = start_export_job(sched.page_key, sched.export_key, actor if actor else _system_actor(), params, fmt=sched.format, async_run=False)
    db.session.refresh(job)
    run.job_id = job.id
    run.status = job.status
    run.row_count = job.row_count
    run.file_path = job.file_path
    run.completed_at = datetime.utcnow() if job.status == 'completed' else None
    if job.status == 'failed':
        run.error = job.error
    db.session.commit()
    sched.last_run_at = datetime.utcnow()
    db.session.commit()
    # delivery entries
    for recipient in (sched.recipients or []):
        delivery = ReportDelivery(run_id=run.id, recipient=recipient, channel='email', status='sent', adapter='test', payload={'file': job.file_path, 'format': sched.format})
        db.session.add(delivery)
    db.session.commit()
    return run


def _system_actor():
    from hms.models import User
    return User.query.first()


def create_scheduled_report(name, page_key, export_key, cron=None, format='csv', filters=None, recipients=None, actor=None):
    sched = ScheduledReport(
        name=name,
        page_key=page_key,
        export_key=export_key,
        cron=cron,
        format=format,
        filters=filters or {},
        recipients=recipients or [],
        active=True,
        created_by=getattr(actor, 'id', None),
    )
    db.session.add(sched)
    db.session.commit()
    return sched


def list_scheduled_reports(actor=None):
    return ScheduledReport.query.order_by(ScheduledReport.created_at.desc()).all()


def list_report_runs(limit=50):
    return ReportRun.query.order_by(ReportRun.started_at.desc()).limit(limit).all()
