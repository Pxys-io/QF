"""Qrokflow page, tab, subtab and action renderer."""
from __future__ import annotations

import csv
import io
import json

import os

from flask import (Blueprint, Response, current_app, flash, jsonify, redirect,
                   render_template, request, send_from_directory, session, url_for)
from flask_login import current_user, login_required

from hms.services.qf_queries import QueryError, run_query
from hms.capabilities.registry import WorkflowError
from hms.extensions import db
from hms.services.pages import (PageError, build_page_context, redirect_for,
                                run_page_action, run_page_export)
from hms.services.qf_language import QFLanguageError

pages_bp = Blueprint('pages', __name__)


def _form_payload() -> dict:
    """Preserve repeated fields while flattening ordinary form values."""
    data = {}
    for key in request.form:
        if key == 'csrf_token':
            continue
        values = request.form.getlist(key)
        if key.endswith('[]'):
            data[key[:-2]] = values
        else:
            data[key] = values[-1] if values else ''
    return data


def _tab_for_action(key: str, action_key: str):
    """Find the tab/subtab whose form owns an action, so errors re-render it."""
    from hms.services.pages import published_page
    page = published_page(key)
    if page is None:
        return None, None
    definition = page.definition or {}
    views = definition.get('views') or {}
    for tab in (definition.get('page') or {}).get('tabs') or []:
        for sub in [None] + list(tab.get('subtabs') or []):
            candidate = sub or tab
            view = views.get(candidate.get('view')) or {}
            if action_key in (view.get('action'), view.get('start_action')):
                return tab.get('key'), (sub.get('key') if sub else None)
    return None, None


def render_page(key: str, tab_key: str | None = None,
                subtab_key: str | None = None):
    params = request.args.to_dict()
    try:
        context = build_page_context(key, current_user, tab_key, subtab_key,
                                     params=params)
    except (PageError, WorkflowError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    definition = context['page'].definition or {}
    for action_key, action in (definition.get('actions') or {}).items():
        if not action.get('auto'):
            continue
        if any(not params.get(field) for field in action.get('required') or []):
            continue
        try:
            run_page_action(key, action_key, current_user, dict(params))
            db.session.commit()
        except (PageError, WorkflowError):
            db.session.rollback()
    context['query_string'] = request.query_string.decode()
    return render_template('pages/shell.html', **context)


@pages_bp.route('/<key>')
@login_required
def page(key):
    return render_page(key)


@pages_bp.route('/<key>/<tab_key>')
@login_required
def tab(key, tab_key):
    return render_page(key, tab_key=tab_key)


@pages_bp.route('/<key>/<tab_key>/<subtab_key>')
@login_required
def subtab(key, tab_key, subtab_key):
    return render_page(key, tab_key=tab_key, subtab_key=subtab_key)


@pages_bp.route('/api/query/<name>')
@login_required
def query_api(name):
    """Generic read-only query endpoint used by Qrokflow dynamic fields."""
    params = request.args.to_dict()
    try:
        data = run_query(name, {'actor': current_user}, params)
    except (QueryError, QFLanguageError) as exc:
        return jsonify({'error': str(exc)}), 404
    return jsonify(data)


@pages_bp.route('/attachments/<int:attachment_id>')
@login_required
def download_attachment(attachment_id):
    from hms.services.qf_models import get_model
    WorkflowAttachment = get_model('WorkflowAttachment')
    record = db.session.get(WorkflowAttachment, attachment_id)
    if record is None:
        return jsonify({'error': 'Attachment not found.'}), 404
    return send_from_directory(current_app.config['UPLOAD_FOLDER'],
                               record.file_path, as_attachment=True,
                               download_name=record.original_filename)


@pages_bp.route('/api/theme', methods=['GET', 'POST'])
@login_required
def theme():
    if request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        session['theme'] = payload.get('theme', 'auto')
        return jsonify({'success': True, 'theme': session['theme']})
    return jsonify({'theme': session.get('theme', 'auto')})


@pages_bp.route('/api/upload', methods=['POST'])
@login_required
def upload():
    """Generic Qrokflow upload used by widgets and dynamic form fields."""
    from hms.services.storage import save_uploaded_file, StorageQuotaExceeded
    upload_file = request.files.get('file')
    tenant_id = getattr(current_user, 'tenant_id', None)
    entity_type = request.form.get('entity_type') or request.args.get('entity_type')
    entity_id = request.form.get('entity_id') or request.args.get('entity_id')
    try:
        entity_id = int(entity_id) if entity_id not in (None, '') else None
    except (TypeError, ValueError):
        entity_id = None
    is_temporary = (request.form.get('is_temporary') or request.args.get('is_temporary') or '').lower() in ('1', 'true', 'yes')
    try:
        info = save_uploaded_file(upload_file, tenant_id=tenant_id,
                                 entity_type=entity_type, entity_id=entity_id,
                                 is_temporary=is_temporary)
    except StorageQuotaExceeded as exc:
        return jsonify({'error': str(exc)}), 413
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if not info:
        return jsonify({'error': 'No file supplied.'}), 400
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    tenant_id = getattr(current_user, 'tenant_id', None)
    record = FileUpload(
        original_filename=info['original_filename'],
        stored_filename=info['stored_filename'],
        file_path=info['file_path'],
        storage_backend=info.get('storage_backend', 'local'),
        storage_key=info.get('storage_key', info['file_path']),
        file_size=info['file_size'],
        file_type=info['file_type'],
        mime_type=info['mime_type'],
        file_category=info['file_category'],
        uploaded_by=current_user.id,
        tenant_id=str(tenant_id) if tenant_id is not None else None,
        entity_type=entity_type,
        entity_id=entity_id,
        is_temporary=is_temporary,
        content_hash=info.get('content_hash'),
        width=info.get('width'),
        height=info.get('height'),
        thumbnail_path=info.get('thumbnail_path'),
        file_metadata=info.get('file_metadata'),
        version=info.get('version', 1),
    )
    db.session.add(record)
    db.session.commit()
    return jsonify({'file_id': record.id, 'filename': record.original_filename,
                    'stored_filename': record.stored_filename,
                    'path': record.file_path,
                    'thumbnail_path': record.thumbnail_path,
                    'content_hash': record.content_hash,
                    'url': url_for('pages.download_file', file_id=record.id,
                                   filename=record.stored_filename),
                    'thumbnail_url': url_for('pages.download_thumbnail', file_id=record.id)})


@pages_bp.route('/files/<int:file_id>/<filename>')
@login_required
def download_file(file_id, filename):
    """Generic Qrokflow file download (range/conditional supported)."""
    from hms.services.qf_models import get_model
    from hms.services.storage import get_storage, safe_join, StorageNotFoundError
    FileUpload = get_model('FileUpload')
    record = db.session.get(FileUpload, file_id)
    if record is None:
        return jsonify({'error': 'File not found.'}), 404
    # Prevent filename/path traversal.
    if '..' in (filename or '') or '\\' in (filename or ''):
        return jsonify({'error': 'Invalid filename.'}), 400
    key = record.storage_key or record.file_path
    adapter = get_storage() if (record.storage_backend in (None, 'local', 'memory')) else None
    # Use adapter if record backend matches configured; otherwise local.
    try:
        if record.storage_backend == 'local' or record.storage_backend is None:
            root = current_app.config['UPLOAD_FOLDER']
            path = safe_join(root, key)
            if not os.path.exists(path):
                return jsonify({'error': 'File missing from storage.'}), 404
            resp = send_from_directory(root, key, download_name=record.original_filename,
                                     conditional=True)
            return resp
        if record.storage_backend == 'memory':
            from hms.services.storage import InMemoryStorageAdapter
            # memory adapter not persisted across requests; fall through
            pass
        if record.storage_backend == 's3':
            from hms.services.storage import S3StorageAdapter
            adapter = S3StorageAdapter()
            url = adapter.url(key, download_name=record.original_filename)
            if url:
                return redirect(url)
    except Exception:
        pass
    # Fallback: try storage adapter get.
    try:
        adapter = get_storage()
        if adapter.exists(key):
            data = adapter.get(key)
            from flask import Response
            return Response(data, mimetype=record.mime_type or 'application/octet-stream',
                            headers={'Content-Disposition':
                                     f'attachment; filename="{record.original_filename}"'})
    except Exception:
        pass
    from hms.services.storage import r2_is_configured
    if r2_is_configured():
        from hms.services.r2 import generate_public_url
        return redirect(generate_public_url(record.file_path))
    return jsonify({'error': 'File missing from storage.'}), 404


@pages_bp.route('/files/<int:file_id>/thumbnail')
@login_required
def download_thumbnail(file_id):
    """Serve a generated thumbnail for an uploaded image."""
    from hms.services.qf_models import get_model
    from hms.services.storage import get_storage, safe_join
    FileUpload = get_model('FileUpload')
    record = db.session.get(FileUpload, file_id)
    if record is None:
        return jsonify({'error': 'File not found.'}), 404
    key = record.thumbnail_path
    if not key:
        return jsonify({'error': 'No thumbnail available.'}), 404
    try:
        if record.storage_backend in (None, 'local'):
            root = current_app.config['UPLOAD_FOLDER']
            path = safe_join(root, key)
            if os.path.exists(path):
                return send_from_directory(root, key, conditional=True)
        adapter = get_storage()
        if adapter.exists(key):
            data = adapter.get(key)
            from flask import Response
            return Response(data, mimetype='image/jpeg')
    except Exception:
        pass
    return jsonify({'error': 'Thumbnail missing.'}), 404


@pages_bp.route('/<key>/workflow/start', methods=['POST'])
@login_required
def workflow_start(key):
    from hms.capabilities.registry import run_command
    data = _form_payload()
    wf_key = data.pop('workflow_key', None)
    tab_key = data.pop('_tab', None)
    patient_id = data.get('patient_id')
    if not wf_key:
        flash('Workflow key is missing.', 'error')
        return redirect(request.referrer or url_for('pages.page', key=key))
    try:
        result = run_command('workflow.start', {'actor': current_user},
                             {'key': wf_key, 'patient_id': patient_id})
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(request.referrer or url_for('pages.page', key=key))
    flash(result.get('message', 'Workflow started.'), 'success')
    return redirect(url_for('pages.tab', key=key, tab_key=tab_key,
                            instance_id=result['instance_id']) if tab_key
                    else url_for('pages.page', key=key,
                                 instance_id=result['instance_id']))


@pages_bp.route('/<key>/workflow/complete', methods=['POST'])
@login_required
def workflow_complete(key):
    from hms.capabilities.registry import run_command
    data = _form_payload()
    tab_key = data.pop('_tab', None)
    instance_id = data.pop('_instance', None)
    try:
        result = run_command('workflow.task.complete',
                             {'actor': current_user, 'files': request.files}, data)
        db.session.commit()
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        return redirect(request.referrer or url_for('pages.page', key=key))
    flash(result.get('message', 'Step completed.'), 'success')
    instance_id = result.get('instance_id') or instance_id
    return redirect(url_for('pages.tab', key=key, tab_key=tab_key,
                            instance_id=instance_id) if tab_key
                    else url_for('pages.page', key=key,
                                 instance_id=instance_id))


@pages_bp.route('/api/jobs/<int:job_id>')
@login_required
def job_status(job_id):
    from hms.services import qf_jobs
    data = qf_jobs.get_job(job_id)
    if data is None:
        return jsonify({'error': 'Job not found.'}), 404
    return jsonify(data)


@pages_bp.route('/api/jobs/<int:job_id>/download')
@login_required
def job_download(job_id):
    from hms.services import qf_jobs
    result = qf_jobs.download_job(job_id)
    if result is None:
        return jsonify({'error': 'Job not ready.'}), 404
    path, filename, mimetype = result
    from flask import send_file
    return send_file(path, mimetype=mimetype, as_attachment=True,
                     download_name=filename)


@pages_bp.route('/<key>/export/<export_key>')
@login_required
def export(key, export_key):
    params = request.args.to_dict()
    fmt = (params.get('format') or params.get('export_format') or 'csv').lower()
    async_mode = str(params.get('async') or params.get('background') or params.get('job') or '').lower() in ('1', 'true', 'yes')
    if async_mode:
        from hms.services import qf_jobs
        job = qf_jobs.enqueue_job(key, export_key, current_user, params, fmt=fmt)
        return jsonify(job)
    try:
        spec, rows = run_page_export(key, export_key, current_user, params)
    except PageError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    columns = spec.get('columns')
    if columns:
        headers = [column.get('label', column['key']) if isinstance(column, dict)
                   else column for column in columns]
        keys = [column['key'] if isinstance(column, dict) else column
                for column in columns]
    else:
        keys = list(rows[0].keys()) if rows else []
        headers = keys
    filename = spec.get('filename') or f'{export_key}.csv'
    # adjust extension for format
    base = filename.rsplit('.', 1)[0]
    filename = f'{base}.{fmt}' if fmt in ('xlsx', 'pdf', 'print') else filename
    if fmt == 'csv':
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        for row in rows:
            values = []
            for key_name in keys:
                value = row.get(key_name, '') if isinstance(row, dict) else ''
                if isinstance(value, (dict, list)):
                    value = json.dumps(value)
                values.append(value)
            writer.writerow(values)
        return Response(output.getvalue(), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename={filename}'})
    if fmt == 'xlsx':
        try:
            from openpyxl import Workbook
        except Exception:
            return Response('openpyxl not installed', status=500)
        wb = Workbook()
        ws = wb.active
        ws.append(headers)
        for row in rows:
            ws.append([row.get(k, '') if isinstance(row, dict) else '' for k in keys])
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return Response(buf.getvalue(),
                        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': f'attachment; filename={filename}'})
    if fmt == 'pdf':
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.pdfgen import canvas
        except Exception:
            return Response('reportlab not installed', status=500)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        y = 750
        c.drawString(40, y, ', '.join(str(h) for h in headers))
        y -= 20
        for row in rows[:2000]:
            c.drawString(40, y, ', '.join(str(row.get(k, '')) if isinstance(row, dict) else '' for k in keys)[:150])
            y -= 14
            if y < 40:
                c.showPage()
                y = 750
        c.save()
        buf.seek(0)
        return Response(buf.getvalue(), mimetype='application/pdf',
                        headers={'Content-Disposition': f'attachment; filename={filename}'})
    if fmt == 'print':
        html = ['<html><body><table><tr>']
        html.append(''.join(f'<th>{h}</th>' for h in headers))
        html.append('</tr>')
        for row in rows:
            html.append('<tr>' + ''.join(f'<td>{row.get(k, "") if isinstance(row, dict) else ""}</td>' for k in keys) + '</tr>')
        html.append('</table></body></html>')
        return Response(''.join(html), mimetype='text/html',
                        headers={'Content-Disposition': f'inline; filename={filename}'})
    # fallback csv
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([row.get(k, '') if isinstance(row, dict) else '' for k in keys])
    return Response(output.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename={filename}'})


@pages_bp.route('/<key>/action/<action_key>', methods=['POST'])
@login_required
def action(key, action_key):
    data = _form_payload()
    try:
        definition, result = run_page_action(key, action_key, current_user, data)
    except WorkflowError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
        tab_key, subtab_key = _tab_for_action(key, action_key)
        if tab_key:
            params = dict(request.args.to_dict())
            params.update({name: value for name, value in data.items()
                           if isinstance(value, (str, int, float)) and value != ''})
            try:
                context = build_page_context(key, current_user, tab_key,
                                             subtab_key, params=params)
                context['form_error'] = str(exc)
                context['query_string'] = request.query_string.decode()
                return render_template('pages/shell.html', **context)
            except PageError:
                pass
        return redirect(request.referrer or url_for('pages.page', key=key))
    except PageError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    db.session.commit()
    flash(result.get('message') or definition.get('message', 'Saved.'), 'success')
    return redirect(redirect_for(definition, result, key, data.get('_next')))
