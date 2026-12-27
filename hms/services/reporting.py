"""Generic reporting platform services.

Provides safe, permission-aware export rendering (CSV/XLSX/PDF/print/JSON),
durable async export jobs on the generic background job platform, scheduled
reports with digest delivery through the notification framework, and scoped
materialised report caching with write invalidation.

This module is a generic platform capability. Pages, widgets and actions use it
through declarative Qrokflow queries/commands/exports; it owns no screen layout.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from flask import current_app, has_app_context, has_request_context, session

from hms.extensions import db
from hms.services.jobs import (PermanentJobError, ensure_worker,
                              enqueue as enqueue_job, register_handler)

try:
    from hms.capabilities.registry import WorkflowError
except Exception:  # pragma: no cover
    WorkflowError = ValueError

EXPORT_FORMATS = ('csv', 'xlsx', 'pdf', 'print', 'json')
MAX_EXPORT_ROWS = 50000
JOB_EXPIRY_HOURS = 24
_CACHE_DEFAULT_TTL_SECONDS = 300
_COLS_MARK = '__qf_columns__'


class ReportingError(WorkflowError):
    """Safe, user-facing reporting error."""


def _utcnow() -> datetime:
    return datetime.utcnow()


def _json_safe(value: Any):
    from hms.utils import _json_safe as safe
    return safe(value)


# ---------------------------------------------------------------------------
# File / value helpers
# ---------------------------------------------------------------------------

def _safe_filename(name: str, default: str = 'export') -> str:
    name = (name or default).strip() or default
    name = os.path.basename(name)
    cleaned = []
    for ch in name:
        if ch.isalnum() or ch in ('-', '_', '.', ' '):
            cleaned.append(ch)
        else:
            cleaned.append('_')
    result = ''.join(cleaned).strip().strip('.')
    return result or default


def _exports_dir() -> Path:
    if has_app_context():
        base = current_app.config.get(
            'EXPORT_FOLDER',
            os.path.join(current_app.instance_path, 'exports'))
    else:
        base = os.path.join(os.getcwd(), 'instance', 'exports')
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')):
        return "'" + value
    return value


def _display_value(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, 'isoformat') and not isinstance(value, str):
        try:
            return value.isoformat()
        except Exception:
            pass
    return str(value)


def _row_limit(spec: dict | None = None) -> int:
    spec = spec or {}
    configured = None
    if has_app_context():
        configured = current_app.config.get('EXPORT_MAX_ROWS')
    for value in (spec.get('max_rows'), spec.get('limit'), configured, MAX_EXPORT_ROWS):
        if value in (None, ''):
            continue
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            continue
    return MAX_EXPORT_ROWS


def _normalize_rows(rows: Any, limit: int | None = None) -> list[dict]:
    if isinstance(rows, dict):
        rows = rows.get('rows', [])
    if rows is None:
        return []
    if not isinstance(rows, list):
        rows = [rows]
    if limit is not None and len(rows) > limit:
        raise ReportingError(
            f'Export has {len(rows)} rows which exceeds the maximum limit of {limit}.')
    normalized = []
    for row in rows:
        if isinstance(row, dict):
            normalized.append(row)
        else:
            normalized.append({'value': row})
    return normalized


def _columns(spec: dict, rows: list[dict]) -> tuple[list[str], list[str]]:
    cols = spec.get('columns')
    if cols:
        keys, labels = [], []
        for col in cols:
            if isinstance(col, dict):
                key = str(col.get('key') or col.get('field') or '')
                label = str(col.get('label') or key)
            else:
                key = str(col)
                label = key
            if key:
                keys.append(key)
                labels.append(label)
        return keys, labels
    keys = list(rows[0].keys()) if rows else []
    return keys, keys


def _extract_rows(payload: Any, spec: dict | None = None) -> list[dict]:
    spec = spec or {}
    if isinstance(payload, dict):
        rows = payload.get(spec.get('rows_key', 'rows'), [])
    else:
        rows = payload
    return _normalize_rows(rows)


def _export_base_name(spec: dict, export_key: str = 'export') -> str:
    base = _safe_filename(
        spec.get('filename') or spec.get('title') or spec.get('key') or export_key or 'export',
        'export')
    if '.' in base:
        base = base.rsplit('.', 1)[0]
    return base or 'export'


def _content_type(fmt: str) -> str:
    return {
        'csv': 'text/csv; charset=utf-8',
        'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'pdf': 'application/pdf',
        'print': 'text/html; charset=utf-8',
        'json': 'application/json; charset=utf-8',
    }.get(fmt, 'application/octet-stream')


def export_filename(spec: dict, fmt: str, export_key: str = 'export') -> str:
    fmt = (fmt or 'csv').lower()
    if fmt not in EXPORT_FORMATS:
        raise ReportingError(f'Unsupported export format: {fmt}')
    base = _export_base_name(spec, export_key)
    ext = {'csv': '.csv', 'xlsx': '.xlsx', 'pdf': '.pdf',
           'print': '.html', 'json': '.json'}.get(fmt, '.' + fmt)
    return base + ext


# ---------------------------------------------------------------------------
# Export renderers
# ---------------------------------------------------------------------------

def _pdf_document(rows: list[dict], spec: dict, keys: list[str], labels: list[str],
                  params: dict | None, title: str, base: str) -> tuple[bytes, str, str]:
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape, portrait
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                        Table, TableStyle)
    except Exception as exc:  # pragma: no cover
        raise ReportingError('PDF export requires reportlab.') from exc
    pdf = dict(spec.get('pdf') or {})
    orientation = str(pdf.get('orientation') or 'landscape').lower()
    page_size = portrait(A4) if orientation == 'portrait' else landscape(A4)
    bio = io.BytesIO()
    footer_text = str(pdf.get('footer') or title)
    generated = _utcnow().strftime('%Y-%m-%d %H:%M UTC')

    def _on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7)
        canvas.setFillColor(colors.HexColor('#555555'))
        canvas.drawString(18 * mm, 10 * mm, footer_text[:120])
        canvas.drawRightString(page_size[0] - 18 * mm, 10 * mm,
                               f'Page {doc.page} · {generated}')
        canvas.restoreState()

    doc = SimpleDocTemplate(
        bio, pagesize=page_size,
        leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=16 * mm, bottomMargin=16 * mm,
        title=title, author=str(pdf.get('author') or 'Qrokflow'))
    styles = getSampleStyleSheet()
    story: list[Any] = [Paragraph(html.escape(title), styles['Title']), Spacer(1, 6)]
    subtitle = pdf.get('subtitle') or spec.get('subtitle')
    if subtitle:
        story.append(Paragraph(html.escape(str(subtitle)), styles['Normal']))
    if params:
        shown = ', '.join(f'{html.escape(str(k))}: {html.escape(_display_value(v))}'
                          for k, v in sorted(params.items()) if v not in (None, ''))
        if shown:
            story.append(Paragraph(f'Filters — {shown}', styles['Normal']))
    story.append(Spacer(1, 8))
    if keys:
        table_data = [[html.escape(str(label)) for label in labels]]
        for row in rows:
            table_data.append([
                Paragraph(html.escape(_display_value(row.get(k, ''))), styles['BodyText'])
                for k in keys])
    else:
        table_data = [['No data']]
    table = Table(table_data, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f3f4f6')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#999999')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#fbfbfb')]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    story.append(table)
    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return bio.getvalue(), 'application/pdf', base + '.pdf'


def _print_document(rows: list[dict], spec: dict, keys: list[str], labels: list[str],
                    params: dict | None, title: str) -> bytes:
    header = ''.join(f'<th>{html.escape(str(label))}</th>' for label in labels)
    body_rows = []
    for row in rows:
        cells = ''.join(
            f'<td>{html.escape(_display_value(row.get(k, "")))}</td>' for k in keys)
        body_rows.append(f'<tr>{cells}</tr>')
    body = ''.join(body_rows) or (
        f'<tr><td colspan="{max(1, len(labels))}">No data</td></tr>')
    filters = ''
    if params:
        pairs = [(str(k), _display_value(v)) for k, v in sorted(params.items())
                 if v not in (None, '')]
        if pairs:
            filters = ' · '.join(
                f'<strong>{html.escape(k)}</strong>: {html.escape(v)}'
                for k, v in pairs)
    subtitle = html.escape(str((spec.get('print') or {}).get('subtitle')
                               or spec.get('subtitle') or ''))
    generated = _utcnow().strftime('%Y-%m-%d %H:%M UTC')
    footer = html.escape(str((spec.get('print') or {}).get('footer') or title))
    document = f"""<!doctype html><html><head><meta charset='utf-8'>
<title>{html.escape(title)}</title>
<style>
@page {{ size: A4 landscape; margin: 12mm; }}
body{{font-family:Arial,sans-serif;margin:24px;color:#111}}
.report-header{{display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #333;padding-bottom:6px;margin-bottom:8px}}
h1{{font-size:20px;margin:0}} .meta{{color:#555;font-size:12px;margin:4px 0 14px}}
table{{border-collapse:collapse;width:100%;font-size:12px}}
th,td{{border:1px solid #ccc;padding:6px 8px;vertical-align:top;text-align:left}}
th{{background:#f3f4f6}} tr{{break-inside:avoid}}
.report-footer{{margin-top:14px;border-top:1px solid #ccc;padding-top:6px;color:#666;font-size:10px;display:flex;justify-content:space-between}}
@media print{{body{{margin:0}} .no-print{{display:none !important}}}}
</style></head><body>
<div class='report-header'><h1>{html.escape(title)}</h1><span class='meta'>Rows: {len(rows)}</span></div>
{subtitle and f"<div class='meta'>{subtitle}</div>" or ''}
{filters and f"<div class='meta'>Filters — {filters}</div>" or ''}
<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>
<div class='report-footer'><span>{footer}</span><span>Generated {html.escape(generated)}</span></div>
</body></html>"""
    return document.encode('utf-8')


def render_export(rows: list[dict], spec: dict, fmt: str,
                  params: dict | None = None) -> tuple[bytes, str, str]:
    fmt = (fmt or spec.get('format') or 'csv').lower()
    if fmt not in EXPORT_FORMATS:
        raise ReportingError(f'Unsupported export format: {fmt}')
    rows = _normalize_rows(rows, _row_limit(spec))
    keys, labels = _columns(spec, rows)
    base = _export_base_name(spec)
    title = str(spec.get('title') or spec.get('filename') or spec.get('key') or 'Report')

    if fmt == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(labels)
        for row in rows:
            writer.writerow([_csv_safe(_display_value(row.get(k, ''))) for k in keys])
        return output.getvalue().encode('utf-8'), _content_type('csv'), base + '.csv'

    if fmt == 'xlsx':
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill
        except Exception as exc:  # pragma: no cover
            raise ReportingError('XLSX export requires openpyxl.') from exc
        wb = Workbook()
        ws = wb.active
        ws.title = _safe_filename(title, 'Report')[:31] or 'Report'
        ws.append(labels)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill('solid', fgColor='F3F4F6')
        ws.freeze_panes = 'A2'
        for row in rows:
            ws.append([_csv_safe(_display_value(row.get(k, ''))) for k in keys])
        bio = io.BytesIO()
        wb.save(bio)
        return bio.getvalue(), _content_type('xlsx'), base + '.xlsx'

    if fmt == 'pdf':
        return _pdf_document(rows, spec, keys, labels, params, title, base)

    if fmt == 'json':
        payload = []
        for row in rows:
            payload.append({k: row.get(k, '') for k in keys} if keys else row)
        return (json.dumps(_json_safe(payload), ensure_ascii=False).encode('utf-8'),
                _content_type('json'), base + '.json')

    return _print_document(rows, spec, keys, labels, params, title), _content_type('print'), base + '.html'


def write_export_file(rows: list[dict], spec: dict, fmt: str,
                      params: dict | None, path: Path) -> tuple[str, str, int]:
    """Write an export artifact, streaming CSV rows in batches."""
    fmt = (fmt or 'csv').lower()
    if fmt not in EXPORT_FORMATS:
        raise ReportingError(f'Unsupported export format: {fmt}')
    rows = _normalize_rows(rows, _row_limit(spec))
    keys, labels = _columns(spec, rows)
    filename = export_filename(spec, fmt)
    content_type = _content_type(fmt)
    if fmt == 'csv':
        with open(path, 'w', encoding='utf-8', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow(labels)
            for index, row in enumerate(rows, start=1):
                writer.writerow([_csv_safe(_display_value(row.get(k, '')))
                                 for k in keys])
                if index % 500 == 0:
                    handle.flush()
    else:
        payload, content_type, filename = render_export(rows, spec, fmt, params)
        path.write_bytes(payload)
    return filename, content_type, len(rows)


# ---------------------------------------------------------------------------
# Actors, permissions, export jobs
# ---------------------------------------------------------------------------

def _job_model():
    from hms.services.qf_models import get_model
    model = get_model('ExportJobs') or get_model('ExportJob')
    if model is None:
        raise ReportingError('Export jobs table is not available. Run migrations.')
    return model


def _schedule_model():
    from hms.services.qf_models import get_model
    model = get_model('ReportSchedules') or get_model('ReportSchedule')
    if model is None:
        raise ReportingError('Report schedules table is not available. Run migrations.')
    return model


def _run_model():
    from hms.services.qf_models import get_model
    model = get_model('ReportRuns') or get_model('ReportRun')
    if model is None:
        raise ReportingError('Report runs table is not available. Run migrations.')
    return model


def _cache_model():
    from hms.services.qf_models import get_model
    model = get_model('ReportCache')
    if model is None:
        raise ReportingError('Report cache table is not available. Run migrations.')
    return model


def _actor_id(actor: Any) -> int | None:
    if actor is None:
        return None
    if isinstance(actor, dict):
        value = actor.get('id') or actor.get('actor_id')
    else:
        value = getattr(actor, 'id', None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _actor_roles(actor: Any) -> list[str]:
    roles = []
    if actor is None:
        return roles
    raw = getattr(actor, 'roles', None)
    if raw:
        for role in raw:
            name = role.name if hasattr(role, 'name') else str(role)
            if name:
                roles.append(name)
    role = getattr(actor, 'role', None)
    if role:
        name = role.name if hasattr(role, 'name') else str(role)
        if name and name not in roles:
            roles.append(name)
    return roles


def _actor_tenant(actor: Any, context: dict | None = None) -> str:
    values = []
    for attr in ('organization_id', 'organisation_id', 'tenant_id', 'org_id'):
        value = getattr(actor, attr, None) if actor is not None else None
        if value not in (None, ''):
            values.append(str(value))
    if isinstance(actor, dict):
        for key in ('organization_id', 'organisation_id', 'tenant_id', 'org_id'):
            if actor.get(key) not in (None, ''):
                values.append(str(actor.get(key)))
    session_data = ((context or {}).get('session')
                    if isinstance(context, dict) else None)
    if isinstance(session_data, dict):
        for key in ('organization_id', 'organisation_id', 'tenant_id', 'org_id'):
            if session_data.get(key) not in (None, ''):
                values.append(str(session_data.get(key)))
    return values[0] if values else 'default'


def _is_admin(actor: Any) -> bool:
    roles = {r.lower() for r in _actor_roles(actor)}
    if 'admin' in roles:
        return True
    role = getattr(actor, 'role', None)
    return bool(getattr(role, 'is_db_admin', False))


def _permission(actor: Any, name: str) -> bool:
    from hms.services.qf_permissions import permitted
    return permitted(actor, name)


def _require_permission(actor: Any, name: str) -> None:
    if actor is None or not _permission(actor, name):
        raise ReportingError('You do not have permission to perform this action.')


def _can_access_export_spec(page_key: str, export_key: str, actor: Any) -> bool:
    try:
        get_export_spec(page_key, export_key, actor)
        return True
    except ReportingError:
        return False


def can_access_job(job: Any, actor: Any) -> bool:
    """Ownership + current export permission check (fail closed)."""
    if job is None or actor is None:
        return False
    if _is_admin(actor):
        return True
    actor_id = _actor_id(actor)
    if actor_id is None or actor_id != getattr(job, 'requested_by', None):
        return False
    return _can_access_export_spec(job.page_key, job.export_key, actor)


def _permission_allows(export_spec: dict, actor: Any) -> bool:
    from hms.services.pages import item_permitted
    return item_permitted(export_spec or {}, actor)


def get_export_spec(page_key: str, export_key: str, actor: Any) -> tuple[dict, dict]:
    if not isinstance(page_key, str) or not page_key.strip():
        raise ReportingError('A page key is required.')
    if not isinstance(export_key, str) or not export_key.strip():
        raise ReportingError('An export key is required.')
    from hms.services.pages import published_page
    page = published_page(page_key.strip())
    if page is None:
        raise ReportingError(f'Unknown page: {page_key}')
    export = ((page.definition or {}).get('exports') or {}).get(export_key.strip())
    if export is None:
        raise ReportingError(f'Unknown export: {export_key}')
    if not _permission_allows(export, actor):
        raise ReportingError('You do not have permission to export this data.')
    return export, (page.definition or {})


def _query_rows(page_key: str, export_key: str, actor: Any, params: dict) -> tuple[dict, list[dict]]:
    export, _definition = get_export_spec(page_key, export_key, actor)
    from hms.services.qf_queries import QueryError, run_query
    from hms.services.qf_language import QFLanguageError
    ctx_session = session if has_request_context() else {}
    try:
        data = run_query(export['query'], {'actor': actor, 'session': ctx_session}, params)
    except (QueryError, QFLanguageError) as exc:
        raise ReportingError('Export query failed or is not permitted.') from exc
    rows = _extract_rows(data, export)
    limit = _row_limit(export)
    if len(rows) > limit:
        raise ReportingError(
            f'Export has {len(rows)} rows which exceeds the maximum limit of {limit}.')
    return export, rows


def create_export_job(page_key: str, export_key: str, actor: Any,
                      params: dict | None = None,
                      fmt: str | None = None) -> dict:
    params = dict(params or {})
    if not isinstance(params, dict):
        raise ReportingError('Export parameters must be a JSON object.')
    export, _ = get_export_spec(page_key, export_key, actor)
    fmt = str(fmt or params.pop('format', None) or export.get('format') or 'csv').lower()
    if fmt not in EXPORT_FORMATS:
        raise ReportingError(f'Unsupported export format: {fmt}')
    actor_id = _actor_id(actor)
    if actor_id is None:
        raise ReportingError('A valid user is required to export data.')
    ExportJob = _job_model()
    now = _utcnow()
    job = ExportJob(
        page_key=page_key,
        export_key=export_key,
        format=fmt,
        params=_json_safe(params),
        status='queued',
        progress=0,
        requested_by=actor_id,
        created_at=now,
        expires_at=now + timedelta(hours=JOB_EXPIRY_HOURS),
    )
    db.session.add(job)
    db.session.flush()
    bg = enqueue_job('report.export', {'export_job_id': job.id},
                     created_by=actor_id, max_attempts=2, start_worker=False)
    job.background_job_id = bg.id
    db.session.commit()
    _log_audit(actor, 'export_jobs', job.id, 'CREATE',
               f'Queued {page_key}/{export_key} as {fmt}')
    ensure_worker()
    return serialize_job(job)


def start_export_job(page_key: str, export_key: str, actor: Any,
                     params: dict | None = None,
                     fmt: str | None = None) -> dict:
    """Backward-compatible alias for the job-platform entry point."""
    return create_export_job(page_key, export_key, actor, params=params, fmt=fmt)


def _enqueue_job(job_id: int) -> None:
    """Ensure an existing queued export job has a background job."""
    ExportJob = _job_model()
    job = db.session.get(ExportJob, int(job_id))
    if job is None:
        raise ReportingError('Export job not found.')
    if job.background_job_id:
        return
    bg = enqueue_job('report.export', {'export_job_id': job.id},
                     created_by=job.requested_by, max_attempts=2)
    job.background_job_id = bg.id
    db.session.commit()


def _actor_for_job(job: Any):
    from hms.services.qf_models import get_model
    User = get_model('User')
    if User is None:
        return None
    return db.session.get(User, getattr(job, 'requested_by', None))


def process_export_job(job_id: int, app=None, background_job=None) -> dict:
    """Process one queued export job. Safe to call synchronously in tests."""
    ctx = None
    if app is not None:
        ctx = app.app_context()
        ctx.push()
    try:
        ExportJob = _job_model()
        try:
            job = db.session.get(ExportJob, int(job_id))
        except (TypeError, ValueError) as exc:
            raise ReportingError('Invalid export job id.') from exc
        if job is None:
            raise ReportingError('Export job not found.')
        if job.status == 'completed':
            return serialize_job(job)
        if job.status == 'running':
            return serialize_job(job)
        now_claim = _utcnow()
        claimed = (ExportJob.query
                   .filter(ExportJob.id == job.id,
                           ExportJob.status.in_(['queued', 'failed']))
                   .update({'status': 'running', 'progress': 5,
                            'started_at': now_claim, 'error': None},
                           synchronize_session=False))
        db.session.commit()
        if not claimed:
            job = db.session.get(ExportJob, int(job_id))
            return serialize_job(job)
        job = db.session.get(ExportJob, int(job_id))
        db.session.refresh(job)

        actor = _actor_for_job(job)
        if actor is None:
            raise ReportingError('Export requester is no longer available.')
        if getattr(actor, 'active', True) is False:
            raise ReportingError('Export requester is inactive.')
        export, _ = get_export_spec(job.page_key, job.export_key, actor)
        params = dict(job.params or {})
        job.progress = 15
        db.session.commit()

        ttl = export.get('cache_ttl') or export.get('cache')
        if ttl:
            try:
                ttl_seconds = int(ttl)
            except Exception:
                ttl_seconds = _CACHE_DEFAULT_TTL_SECONDS
            export, rows, _hit = cached_query_rows(
                job.page_key, job.export_key, actor, params,
                ttl_seconds=ttl_seconds)
        else:
            export, rows = _query_rows(job.page_key, job.export_key, actor, params)
        job.progress = 55
        db.session.commit()

        out_dir = _exports_dir()
        filename_hint = export_filename(export, job.format, job.export_key)
        safe_name = f"job-{job.id}-{_safe_filename(filename_hint)}"
        path = out_dir / safe_name
        tmp_path = out_dir / (safe_name + '.tmp')
        filename, content_type, row_count = write_export_file(
            rows, export, job.format, params, tmp_path)
        tmp_path.replace(path)
        job.progress = 90
        db.session.commit()

        now = _utcnow()
        job.status = 'completed'
        job.progress = 100
        job.row_count = row_count
        job.file_path = str(path)
        job.filename = filename
        job.content_type = content_type
        job.completed_at = now
        job.expires_at = now + timedelta(hours=JOB_EXPIRY_HOURS)
        db.session.commit()
        _log_audit(actor, 'export_jobs', job.id, 'UPDATE',
                   f'Completed {job.filename} ({job.row_count} rows)')
        try:
            _finish_scheduled_run(job, export, rows, params)
        except Exception:
            db.session.rollback()
            _fail_scheduled_run(job, 'Scheduled report delivery failed.')
        return serialize_job(job)
    except Exception as exc:
        db.session.rollback()
        try:
            ExportJob = _job_model()
            job = db.session.get(ExportJob, int(job_id))
            if job is not None and job.status != 'completed':
                job.status = 'failed'
                job.error = str(exc)[:1000]
                job.completed_at = _utcnow()
                db.session.commit()
                _fail_scheduled_run(job, str(exc))
                _log_audit(_actor_for_job(job), 'export_jobs', job.id,
                           'UPDATE', f'Failed: {str(exc)[:300]}')
        except Exception:
            db.session.rollback()
        if isinstance(exc, PermanentJobError):
            raise
        raise PermanentJobError(str(exc)) from exc
    finally:
        if ctx is not None:
            ctx.pop()


def _export_job_handler(job) -> dict:
    payload = job.payload or {}
    export_job_id = payload.get('export_job_id')
    if export_job_id in (None, ''):
        raise PermanentJobError('Export job payload is missing export_job_id.')
    result = process_export_job(export_job_id, background_job=job)
    return {'ok': True, 'export_job_id': export_job_id,
            'status': result.get('status')}


register_handler('report.export', _export_job_handler)


def _log_audit(actor: Any, table: str, record_id: Any, action: str, description: str) -> None:
    try:
        from hms.utils import log_audit_event
        user_id = _actor_id(actor)
        log_audit_event(table, record_id, action, None,
                        {'description': description}, user_id)
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass


def serialize_job(job: Any) -> dict:
    return {
        'id': job.id,
        'page_key': job.page_key,
        'export_key': job.export_key,
        'format': job.format,
        'status': job.status,
        'progress': getattr(job, 'progress', 0) or 0,
        'row_count': job.row_count,
        'filename': job.filename,
        'content_type': job.content_type,
        'error': job.error,
        'requested_by': job.requested_by,
        'background_job_id': getattr(job, 'background_job_id', None),
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'started_at': job.started_at.isoformat() if job.started_at else None,
        'completed_at': job.completed_at.isoformat() if job.completed_at else None,
        'expires_at': job.expires_at.isoformat() if job.expires_at else None,
        'download_url': f"/q/export-jobs/{job.id}/download" if job.status == 'completed' else None,
    }


def get_job_for_actor(job_id: int, actor: Any) -> Any:
    ExportJob = _job_model()
    try:
        job_id = int(job_id)
    except (TypeError, ValueError) as exc:
        raise ReportingError('Invalid export job id.') from exc
    if job_id <= 0:
        raise ReportingError('Invalid export job id.')
    job = db.session.get(ExportJob, job_id)
    if job is None:
        raise ReportingError('Export job not found.')
    if not can_access_job(job, actor):
        raise ReportingError('You do not have permission to access this export job.')
    return job


def read_job_file(job: Any) -> tuple[Path, str, str]:
    if job.status != 'completed':
        raise ReportingError('Export job is not ready for download.')
    if job.expires_at and job.expires_at < _utcnow():
        raise ReportingError('Export job has expired.')
    path = Path(job.file_path or '')
    if not job.file_path or not path.exists() or not path.is_file():
        raise ReportingError('Export file is no longer available.')
    return path, (job.content_type or 'application/octet-stream'), (job.filename or path.name)


def record_job_download(job: Any, actor: Any) -> None:
    _log_audit(actor, 'export_jobs', job.id, 'DOWNLOAD',
               f'Downloaded {job.filename or job.id}')


def cleanup_expired_jobs(now: datetime | None = None) -> int:
    """Remove artifacts of expired export jobs and expire their rows."""
    now = now or _utcnow()
    ExportJob = _job_model()
    rows = ExportJob.query.filter(ExportJob.expires_at.is_not(None)).filter(
        ExportJob.expires_at < now).all()
    cleaned = 0
    for job in rows:
        if job.status == 'expired':
            continue
        if job.file_path:
            try:
                Path(job.file_path).unlink(missing_ok=True)
            except OSError:
                pass
        job.status = 'expired'
        job.file_path = None
        cleaned += 1
    if cleaned:
        db.session.commit()
    cleanup_expired_cache(now=now)
    return cleaned


# ---------------------------------------------------------------------------
# Scheduling + digest delivery
# ---------------------------------------------------------------------------

def _parse_int_list(token: str, min_v: int, max_v: int) -> set[int]:
    values: set[int] = set()
    if not token:
        raise ValueError('empty cron field')
    for part in token.split(','):
        part = part.strip()
        if not part:
            raise ValueError('empty cron part')
        step = 1
        if '/' in part:
            part, step_s = part.split('/', 1)
            try:
                step = int(step_s)
            except ValueError as exc:
                raise ValueError('invalid step') from exc
            if step <= 0:
                raise ValueError('invalid step')
        if part == '*':
            start, end = min_v, max_v
        elif '-' in part:
            a, b = part.split('-', 1)
            start, end = int(a), int(b)
        else:
            start = end = int(part)
        if start < min_v or end > max_v or start > end:
            raise ValueError('out of range')
        for v in range(start, end + 1, step):
            values.add(v)
    return values


def cron_matches(cron: str, when: datetime) -> bool:
    cron = (cron or '').strip()
    if not cron:
        raise ReportingError('Cron expression is required.')
    aliases = {
        '@hourly': '0 * * * *',
        '@daily': '0 0 * * *',
        '@weekly': '0 0 * * 0',
        '@monthly': '0 0 1 * *',
        '@yearly': '0 0 1 1 *',
        '@annually': '0 0 1 1 *',
    }
    cron = aliases.get(cron.lower(), cron)
    parts = cron.split()
    if len(parts) != 5:
        raise ReportingError('Cron must have 5 fields (minute hour day month weekday).')
    minute, hour, dom, month, dow = parts
    try:
        minute_set = _parse_int_list(minute, 0, 59)
        hour_set = _parse_int_list(hour, 0, 23)
        dom_set = _parse_int_list(dom, 1, 31)
        month_set = _parse_int_list(month, 1, 12)
        dow_set = {(v % 7) for v in _parse_int_list(dow, 0, 7)}
    except (TypeError, ValueError) as exc:
        raise ReportingError('Invalid cron expression.') from exc
    return (when.minute in minute_set
            and when.hour in hour_set
            and when.day in dom_set
            and when.month in month_set
            and when.weekday() in dow_set)


def _next_minute(when: datetime) -> datetime:
    return when.replace(second=0, microsecond=0) + timedelta(minutes=1)


def next_cron_time(cron: str, after: datetime | None = None,
                   limit_minutes: int = 366 * 24 * 60) -> datetime | None:
    current = _next_minute(after or _utcnow())
    for _ in range(limit_minutes):
        if cron_matches(cron, current):
            return current
        current += timedelta(minutes=1)
    return None


def _normalise_recipients(value: Any) -> list[str]:
    if isinstance(value, str):
        values = [part.strip() for part in value.split(',') if part.strip()]
    elif isinstance(value, (list, tuple)):
        values = [str(part).strip() for part in value if str(part).strip()]
    elif value in (None, ''):
        values = []
    else:
        raise ReportingError('Recipients must be a list or comma-separated text.')
    for recipient in values:
        if any(ch in recipient for ch in ('\r', '\n')):
            raise ReportingError('Recipient must be a single line.')
    return values


def _new_run(schedule, job, status: str, adapter: str, now: datetime, *,
             delivery_status: str | None = None, message: str | None = None):
    Run = _run_model()
    run = Run(
        schedule_id=schedule.id if schedule is not None else None,
        job_id=job.id if job is not None else None,
        page_key=schedule.page_key if schedule is not None else None,
        export_key=schedule.export_key if schedule is not None else None,
        status=status,
        delivery_status=delivery_status,
        adapter=adapter,
        message=message,
        created_at=now,
        started_at=now if status != 'queued' else None,
        finished_at=now if status in ('completed', 'failed') else None,
    )
    db.session.add(run)
    db.session.flush()
    return run


def _fail_scheduled_run(job, error: str) -> None:
    try:
        Run = _run_model()
        run = (Run.query.filter_by(job_id=job.id)
               .filter(Run.status.in_(['queued', 'running']))
               .order_by(Run.id.desc()).first())
        if run is None:
            return
        run.status = 'failed'
        run.delivery_status = None
        run.message = str(error or 'Export failed.')[:1000]
        run.finished_at = _utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()


def _finish_scheduled_run(job, export, rows, params) -> None:
    Run = _run_model()
    run = (Run.query.filter_by(job_id=job.id)
           .filter(Run.status.in_(['queued', 'running']))
           .order_by(Run.id.desc()).first())
    if run is None:
        return
    Schedule = _schedule_model()
    schedule = db.session.get(Schedule, run.schedule_id) if run.schedule_id else None
    if schedule is None:
        run.status = 'failed'
        run.message = 'Schedule no longer exists.'
        run.finished_at = _utcnow()
        db.session.commit()
        return
    recipients = _normalise_recipients(schedule.recipients)
    if not recipients:
        run.status = 'failed'
        run.message = 'Schedule has no recipients.'
        run.delivery_status = None
        run.finished_at = _utcnow()
        db.session.commit()
        return
    from hms.services.notifications import notify
    now = _utcnow()
    title = schedule.name or f'{schedule.page_key}/{schedule.export_key}'
    digest_spec = dict(export or {})
    digest_spec.setdefault('title', title)
    digest_rows = rows[:500]
    body = render_export(digest_rows, digest_spec, 'print', params)[0].decode('utf-8')
    subject = f"Report: {title}"
    adapter = run.adapter or 'test'
    sent = 0
    failed = 0
    first_notification = None
    for recipient in recipients:
        try:
            notification = notify(
                recipient, subject, body,
                adapter=adapter,
                payload={
                    'schedule_id': schedule.id,
                    'run_id': run.id,
                    'export_job_id': job.id,
                    'page_key': schedule.page_key,
                    'export_key': schedule.export_key,
                    'format': job.format,
                    'params': params,
                    'row_count': len(rows),
                    'filename': job.filename,
                },
                attachment_filename=job.filename,
                attachment_content_type=job.content_type,
                attachment_path=job.file_path,
                related_table='report_schedules',
                related_id=schedule.id,
                created_by=job.requested_by,
                dispatch=True,
            )
        except Exception as exc:
            notification = None
            failed += 1
            message = str(exc)[:500]
        else:
            message = (f'Digest delivered to {recipient}.' if notification.status == 'sent'
                       else f'Delivery {notification.status} for {recipient}.')
            if notification.status == 'sent':
                sent += 1
            else:
                failed += 1
        if notification is not None and first_notification is None:
            first_notification = notification
        delivery = Run(
            schedule_id=schedule.id,
            job_id=job.id,
            page_key=schedule.page_key,
            export_key=schedule.export_key,
            status='completed' if notification is not None and notification.status == 'sent' else 'failed',
            delivery_status=(notification.status if notification is not None else 'failed'),
            adapter=adapter,
            recipient=recipient,
            message=message,
            notification_id=notification.id if notification is not None else None,
            created_at=now,
            started_at=now,
            finished_at=now,
            sent_at=(now if notification is not None and notification.status == 'sent' else None),
        )
        db.session.add(delivery)
    run.status = 'completed'
    run.delivery_status = 'sent' if failed == 0 and sent else ('partial' if sent else 'failed')
    run.notification_id = first_notification.id if first_notification else None
    run.message = (f'Delivered to {sent} recipient(s).'
                   if failed == 0 else
                   f'Delivered {sent}, failed {failed} recipient(s).')
    run.finished_at = now
    db.session.commit()


def run_due_schedules(actor: Any = None, now: datetime | None = None,
                      adapter: str = 'test', process: bool = True) -> list[dict]:
    now = now or _utcnow()
    Schedule = _schedule_model()
    ExportJob = _job_model()
    Run = _run_model()
    if adapter not in ('test', 'smtp'):
        raise ReportingError(f'Unknown notification adapter: {adapter}')
    schedules = Schedule.query.filter_by(enabled=True).all()
    results = []
    for schedule in schedules:
        if getattr(schedule, 'enabled', True) is False:
            continue
        try:
            due = cron_matches(schedule.cron or '', now)
        except ReportingError as exc:
            run = _new_run(schedule, None, 'failed', adapter, now,
                           delivery_status=None,
                           message=f'Invalid cron expression: {exc}')
            db.session.commit()
            results.append({'schedule_id': schedule.id, 'job_id': None,
                            'status': 'failed', 'message': str(exc)})
            continue
        if not due:
            continue
        last = schedule.last_run_at
        if (last and last.replace(second=0, microsecond=0)
                == now.replace(second=0, microsecond=0)):
            continue
        recipients = _normalise_recipients(schedule.recipients)
        if not recipients:
            run = _new_run(schedule, None, 'failed', adapter, now,
                           delivery_status=None,
                           message='Schedule has no recipients.')
            schedule.last_run_at = now
            try:
                schedule.next_run_at = next_cron_time(schedule.cron, now)
            except ReportingError:
                schedule.next_run_at = None
            db.session.commit()
            results.append({'schedule_id': schedule.id, 'job_id': None,
                            'status': 'failed', 'message': 'No recipients.'})
            continue
        owner_id = schedule.created_by or _actor_id(actor)
        if owner_id in (None, ''):
            run = _new_run(schedule, None, 'failed', adapter, now,
                           delivery_status=None,
                           message='Schedule has no valid owner.')
            schedule.last_run_at = now
            db.session.commit()
            results.append({'schedule_id': schedule.id, 'job_id': None,
                            'status': 'failed', 'message': 'No owner.'})
            continue
        job = ExportJob(
            page_key=schedule.page_key,
            export_key=schedule.export_key,
            format=(schedule.format or 'csv').lower(),
            params=_json_safe(dict(schedule.params or {})),
            status='queued',
            progress=0,
            requested_by=int(owner_id),
            created_at=now,
            expires_at=now + timedelta(hours=JOB_EXPIRY_HOURS),
        )
        db.session.add(job)
        db.session.flush()
        try:
            run = _new_run(schedule, job, 'queued', adapter, now,
                           delivery_status='pending')
            schedule.last_run_at = now
            schedule.next_run_at = next_cron_time(schedule.cron, now)
            db.session.commit()
        except ReportingError as exc:
            db.session.rollback()
            results.append({'schedule_id': schedule.id, 'job_id': job.id,
                            'status': 'failed', 'message': str(exc)})
            continue
        bg = enqueue_job('report.export', {'export_job_id': job.id},
                         created_by=int(owner_id), max_attempts=2,
                         start_worker=False,
                         reserved_by=('scheduler' if process else None))
        job.background_job_id = bg.id
        db.session.commit()
        final_status = 'queued'
        message = 'Scheduled export queued.'
        if process:
            bg_result = None
            try:
                from hms.services.jobs import process_job
                bg_result = process_job(bg.id, worker_id='scheduler')
                final_status = (bg_result.status
                                if bg_result is not None else 'failed')
            except Exception as exc:
                final_status = 'failed'
                message = str(exc)
            job = db.session.get(ExportJob, job.id)
            if final_status == 'completed':
                final_status = 'completed'
                message = 'Scheduled report generated and delivered.'
            else:
                final_status = 'failed'
                message = (bg_result.error if bg_result is not None and bg_result.error
                           else job.error or message or 'Scheduled report failed.')
        results.append({
            'schedule_id': schedule.id,
            'job_id': job.id,
            'background_job_id': bg.id,
            'status': final_status,
            'message': message,
        })
    return results


# ---------------------------------------------------------------------------
# Scoped cache + write invalidation
# ---------------------------------------------------------------------------

def _cache_scope(actor: Any, context: dict | None = None) -> str:
    actor_id = _actor_id(actor)
    roles = ','.join(sorted(_actor_roles(actor)))
    tenant = _actor_tenant(actor, context)
    return f'user:{actor_id}|roles:{roles}|tenant:{tenant}'


def _cache_key(name: str, params: dict | None = None, actor: Any = None,
               context: dict | None = None) -> str:
    payload = {
        'name': str(name or ''),
        'params': _json_safe(params or {}),
        'scope': _cache_scope(actor, context),
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                           default=str, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def cache_get(name: str, params: dict | None = None, actor: Any = None,
              context: dict | None = None) -> Any:
    Cache = _cache_model()
    key = _cache_key(name, params, actor, context)
    scope = _cache_scope(actor, context)
    row = Cache.query.filter_by(cache_key=key, scope=scope).first()
    if row is None:
        return None
    if row.expires_at and row.expires_at < _utcnow():
        db.session.delete(row)
        db.session.commit()
        return None
    return row.payload


def cache_set(name: str, payload: Any, params: dict | None = None, actor: Any = None,
              ttl_seconds: int = _CACHE_DEFAULT_TTL_SECONDS,
              context: dict | None = None) -> None:
    from sqlalchemy.exc import IntegrityError
    if not isinstance(name, str) or not name.strip():
        raise ReportingError('Cache name is required.')
    Cache = _cache_model()
    key = _cache_key(name, params, actor, context)
    scope = _cache_scope(actor, context)
    safe_payload = _json_safe(payload)
    expires_at = _utcnow() + timedelta(seconds=max(1, int(ttl_seconds or 1)))
    values = {
        'cache_name': name[:200],
        'payload': safe_payload,
        'expires_at': expires_at,
        'created_at': _utcnow(),
    }
    try:
        updated = (Cache.query
                   .filter_by(cache_key=key, scope=scope)
                   .update(values, synchronize_session=False))
        if not updated:
            row = Cache(cache_key=key, scope=scope, **values)
            db.session.add(row)
            db.session.flush()
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        (Cache.query.filter_by(cache_key=key, scope=scope)
         .update(values, synchronize_session=False))
        db.session.commit()


def invalidate_cache(name: str | None = None, actor: Any = None,
                     commit: bool = True) -> int:
    Cache = _cache_model()
    q = Cache.query
    if not _is_admin(actor):
        q = q.filter_by(scope=_cache_scope(actor))
    if name:
        if not isinstance(name, str):
            raise ReportingError('Cache name must be text.')
        q = q.filter_by(cache_name=name[:200])
    deleted = q.delete(synchronize_session=False)
    if commit:
        db.session.commit()
    return int(deleted or 0)


def invalidate_all_cache(commit: bool = False) -> int:
    """Invalidate every cached report result (called inside write transactions)."""
    Cache = _cache_model()
    try:
        deleted = Cache.query.delete(synchronize_session=False)
    except Exception:
        return 0
    if commit:
        db.session.commit()
    return int(deleted or 0)


def cleanup_expired_cache(now: datetime | None = None) -> int:
    now = now or _utcnow()
    Cache = _cache_model()
    deleted = (Cache.query.filter(Cache.expires_at.is_not(None))
               .filter(Cache.expires_at < now)
               .delete(synchronize_session=False))
    if deleted:
        db.session.commit()
    return int(deleted or 0)


def cached_query_rows(page_key: str, export_key: str, actor: Any, params: dict,
                      ttl_seconds: int = _CACHE_DEFAULT_TTL_SECONDS,
                      context: dict | None = None) -> tuple[dict, list[dict], bool]:
    name = f"export:{page_key}:{export_key}"
    cached = cache_get(name, params, actor, context=context)
    if isinstance(cached, dict) and isinstance(cached.get('rows'), list):
        return cached.get('spec') or {}, cached['rows'], True
    spec, rows = _query_rows(page_key, export_key, actor, params)
    cache_set(name, {'spec': spec, 'rows': rows}, params, actor,
              ttl_seconds=ttl_seconds, context=context)
    return spec, rows, False


def run_cached_query(name: str, query_runner, context: dict | None = None,
                     params: dict | None = None,
                     ttl_seconds: int = _CACHE_DEFAULT_TTL_SECONDS,
                     cache_key_extra: str | None = None):
    """Run a query through the scoped report cache when a ttl is configured."""
    context = context or {}
    cache_name = f"query:{name}" + (f":{cache_key_extra}" if cache_key_extra else '')
    actor = context.get('actor')
    cached = cache_get(cache_name, params or {}, actor, context=context)
    if isinstance(cached, dict) and 'value' in cached:
        return cached.get('value')
    value = query_runner()
    cache_set(cache_name, {'value': value}, params or {}, actor,
              ttl_seconds=ttl_seconds, context=context)
    return value


# ---------------------------------------------------------------------------
# QF query/command connectors
# ---------------------------------------------------------------------------

def _payload_dict(payload: Any) -> dict:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ReportingError('Invalid payload.')
    return payload


def _jobs_query(context, params):
    actor = (context or {}).get('actor')
    if not (_is_admin(actor) or _permission(actor, 'view_reports')):
        raise ReportingError('You do not have permission to view export jobs.')
    ExportJob = _job_model()
    q = ExportJob.query
    if not _is_admin(actor):
        actor_id = _actor_id(actor)
        if actor_id is None:
            return []
        q = q.filter_by(requested_by=actor_id)
    params = params or {}
    if params.get('status'):
        q = q.filter_by(status=str(params['status']))
    if params.get('page_key'):
        q = q.filter_by(page_key=str(params['page_key']))
    if params.get('export_key'):
        q = q.filter_by(export_key=str(params['export_key']))
    rows = q.order_by(ExportJob.created_at.desc(), ExportJob.id.desc()).limit(200).all()
    return [serialize_job(row) for row in rows]


def _job_query(context, params):
    actor = (context or {}).get('actor')
    if actor is None:
        raise ReportingError('Authentication required.')
    params = params or {}
    job_id = params.get('job_id', params.get('id'))
    job = get_job_for_actor(job_id, actor)
    return serialize_job(job)


def _schedules_query(context, params):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    Schedule = _schedule_model()
    rows = Schedule.query.order_by(Schedule.created_at.desc(), Schedule.id.desc()).limit(200).all()
    return [{
        'id': r.id, 'name': r.name, 'page_key': r.page_key,
        'export_key': r.export_key, 'format': r.format, 'cron': r.cron,
        'enabled': bool(r.enabled), 'recipients': r.recipients or [],
        'last_run_at': r.last_run_at.isoformat() if r.last_run_at else None,
        'next_run_at': r.next_run_at.isoformat() if r.next_run_at else None,
    } for r in rows]


def _runs_query(context, params):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    Run = _run_model()
    rows = Run.query.order_by(Run.created_at.desc(), Run.id.desc()).limit(500).all()
    return [{
        'id': r.id, 'schedule_id': r.schedule_id, 'job_id': r.job_id,
        'status': r.status, 'delivery_status': r.delivery_status,
        'adapter': r.adapter, 'recipient': r.recipient, 'message': r.message,
        'notification_id': getattr(r, 'notification_id', None),
        'created_at': r.created_at.isoformat() if r.created_at else None,
        'finished_at': r.finished_at.isoformat() if getattr(r, 'finished_at', None) else None,
        'sent_at': r.sent_at.isoformat() if getattr(r, 'sent_at', None) else None,
    } for r in rows]


def _notifications_query(context, params):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    from hms.services.notifications import _delivery_model, serialize_delivery
    Delivery = _delivery_model()
    rows = Delivery.query.order_by(Delivery.created_at.desc(), Delivery.id.desc()).limit(200).all()
    return [serialize_delivery(r) for r in rows]


def _cmd_create_job(context, payload):
    actor = (context or {}).get('actor')
    payload = _payload_dict(payload)
    page_key = str(payload.get('page_key') or '').strip()
    export_key = str(payload.get('export_key') or '').strip()
    fmt = str(payload.get('format') or 'csv').strip().lower()
    params = payload.get('params') or {}
    if not isinstance(params, dict):
        raise ReportingError('Export parameters must be a JSON object.')
    params = dict(params)
    for key, value in payload.items():
        if key not in ('page_key', 'export_key', 'format', 'params', 'async'):
            params.setdefault(key, value)
    job = create_export_job(page_key, export_key, actor, params=params, fmt=fmt)
    return {'ok': True, 'job': job, 'message': f"Export job #{job['id']} queued."}


def _cmd_schedule_create(context, payload):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    payload = _payload_dict(payload)
    Schedule = _schedule_model()
    name = str(payload.get('name') or '').strip()
    page_key = str(payload.get('page_key') or '').strip()
    export_key = str(payload.get('export_key') or '').strip()
    cron = str(payload.get('cron') or '').strip()
    fmt = str(payload.get('format') or 'csv').strip().lower()
    if not name or not page_key or not export_key or not cron:
        raise ReportingError('Name, page key, export key and cron are required.')
    if fmt not in EXPORT_FORMATS:
        raise ReportingError('Invalid export format.')
    get_export_spec(page_key, export_key, actor)
    next_run = next_cron_time(cron, _utcnow())
    if next_run is None:
        raise ReportingError('Cron expression never matches a future minute.')
    recipients = _normalise_recipients(payload.get('recipients'))
    if not recipients:
        raise ReportingError('At least one recipient is required.')
    params = payload.get('params') or {}
    if isinstance(params, str):
        params = params.strip()
        if params:
            try:
                params = json.loads(params)
            except (TypeError, ValueError) as exc:
                raise ReportingError('Schedule parameters must be valid JSON.') from exc
        else:
            params = {}
    if not isinstance(params, dict):
        raise ReportingError('Schedule parameters must be a JSON object.')
    enabled_raw = payload.get('enabled', True)
    if isinstance(enabled_raw, str):
        enabled = enabled_raw.strip().lower() in ('1', 'true', 'on', 'yes', 'y')
    else:
        enabled = bool(enabled_raw)
    row = Schedule(
        name=name,
        page_key=page_key,
        export_key=export_key,
        format=fmt,
        params=_json_safe(params),
        cron=cron,
        recipients=recipients,
        enabled=enabled,
        created_by=_actor_id(actor),
        created_at=_utcnow(),
        updated_at=_utcnow(),
        next_run_at=next_run,
    )
    db.session.add(row)
    db.session.flush()
    _log_audit(actor, 'report_schedules', row.id, 'CREATE',
               f'Created schedule {name}')
    db.session.commit()
    return {'id': row.id, 'ok': True, 'message': 'Schedule created.'}


def _cmd_run_due(context, payload):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    payload = _payload_dict(payload)
    adapter = str(payload.get('adapter') or 'test').strip().lower()
    if adapter not in ('test', 'smtp'):
        raise ReportingError(f'Unknown notification adapter: {adapter}')
    now = payload.get('now')
    if isinstance(now, str) and now.strip():
        try:
            now = datetime.fromisoformat(now.strip())
        except ValueError as exc:
            raise ReportingError('Invalid now timestamp.') from exc
    elif now is not None and not isinstance(now, datetime):
        raise ReportingError('Invalid now timestamp.')
    process_raw = payload.get('process', True)
    if isinstance(process_raw, str):
        process = process_raw.strip().lower() not in ('0', 'false', 'no', 'off')
    else:
        process = bool(process_raw)
    results = run_due_schedules(actor=actor, now=now, adapter=adapter,
                                process=process)
    _log_audit(actor, 'report_schedules', 0, 'RUN_DUE',
               f'Ran {len(results)} due schedule(s)')
    return {'ok': True, 'results': results, 'count': len(results),
            'message': f'Ran {len(results)} due schedule(s).'}


def _cmd_cache_invalidate(context, payload):
    actor = (context or {}).get('actor')
    _require_permission(actor, 'manage_system')
    payload = _payload_dict(payload)
    name = payload.get('name') or None
    if name is not None and not isinstance(name, str):
        raise ReportingError('Invalid cache name.')
    deleted = invalidate_cache(name=name, actor=actor)
    _log_audit(actor, 'report_cache', 0, 'INVALIDATE',
               f'Invalidated {deleted} cache entrie(s)')
    return {'ok': True, 'deleted': deleted,
            'message': f'Invalidated {deleted} cache entrie(s).'}


def _register_domain_connectors() -> None:
    """Register reporting domain connectors on ``domain.system``.

    They stay reachable only through QF query/command specs (permission and
    contract live in YAML) and never appear in the legacy Python capability
    registry used by the builder's connector import.
    """
    from hms.services.qf_domain import register as register_domain
    for kind, name, func in (
        ('query', 'report.export.jobs', _jobs_query),
        ('query', 'report.export.job', _job_query),
        ('query', 'report.schedules', _schedules_query),
        ('query', 'report.runs', _runs_query),
        ('query', 'report.notifications', _notifications_query),
        ('command', 'report.export.create_job', _cmd_create_job),
        ('command', 'report.schedule.create', _cmd_schedule_create),
        ('command', 'report.schedule.run_due', _cmd_run_due),
        ('command', 'report.cache.invalidate', _cmd_cache_invalidate),
    ):
        register_domain('domain.system', kind, name, func)


_register_domain_connectors()


def register_commands():
    """Compatibility hook: reporting connectors register on import."""
    _register_domain_connectors()
    return None


def _run_expired_cleanup_job(job) -> dict:
    return {'ok': True, 'expired': cleanup_expired_jobs()}


register_handler('report.cleanup_expired', _run_expired_cleanup_job)
