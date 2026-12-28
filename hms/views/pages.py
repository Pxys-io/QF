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
    from hms.services.storage import store_upload, ImageValidationError, QuotaExceededError
    upload_file = request.files.get('file')
    if not upload_file or not upload_file.filename:
        return jsonify({'error': 'No file supplied.'}), 400
    tenant_key = 'default'
    try:
        info = store_upload(
            upload_file,
            folder=(request.form.get('folder') or 'uploads'),
            tenant_key=tenant_key,
            actor_id=getattr(current_user, 'id', None),
            is_temporary=str(request.form.get('temporary') or '').lower() in ('1', 'true', 'yes'),
            create_record=True,
        )
    except (ImageValidationError, QuotaExceededError, ValueError) as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception:
        current_app.logger.exception('Upload failed')
        return jsonify({'error': 'Upload failed.'}), 500
    if not info:
        return jsonify({'error': 'No file supplied.'}), 400
    return jsonify({'file_id': info.get('file_id'), 'filename': info['original_filename'],
                    'stored_filename': info['stored_filename'],
                    'path': info['file_path'],
                    'url': url_for('pages.download_file', file_id=info.get('file_id', 0),
                                   filename=info['stored_filename'])})


@pages_bp.route('/files/<int:file_id>/<filename>')
def download_file(file_id, filename):
    """Generic Qrokflow file download (app-served, supports signed token)."""
    from hms.services.qf_models import get_model
    from hms.services.storage import get_storage_adapter, verify_storage_token
    FileUpload = get_model('FileUpload')
    record = db.session.get(FileUpload, file_id)
    if record is None:
        return jsonify({'error': 'File not found.'}), 404
    key = getattr(record, 'storage_key', None) or record.file_path
    backend = getattr(record, 'storage_backend', None) or 'local'
    # Allow either authenticated session or a valid signed token.
    token = request.args.get('token')
    if not getattr(current_user, 'is_authenticated', False):
        if not token or not verify_storage_token(key, token):
            return jsonify({'error': 'Authentication required.'}), 401
    elif token and not verify_storage_token(key, token):
        return jsonify({'error': 'Invalid or expired link.'}), 403
    adapter = get_storage_adapter(backend)
    if not adapter.exists(key):
        # legacy local fallback
        local_path = os.path.join(current_app.config['UPLOAD_FOLDER'], record.file_path)
        if os.path.exists(local_path):
            return send_from_directory(current_app.config['UPLOAD_FOLDER'],
                                       record.file_path,
                                       download_name=record.original_filename)
        return jsonify({'error': 'File missing from storage.'}), 404
    local_path = adapter.local_path(key)
    if local_path and os.path.exists(local_path):
        resp = send_from_directory(os.path.dirname(local_path), os.path.basename(local_path),
                                   download_name=record.original_filename,
                                   mimetype=getattr(record, 'mime_type', None),
                                   conditional=True)
        return resp
    # non-local: stream bytes
    from flask import Response
    from urllib.parse import quote
    data = adapter.read_bytes(key)
    mime = getattr(record, 'mime_type', None) or 'application/octet-stream'
    safe_name = quote(getattr(record, 'original_filename', 'download') or 'download')
    resp = Response(data, mimetype=mime)
    resp.headers['Content-Disposition'] = f"attachment; filename*=UTF-8''{safe_name}"
    resp.headers['Content-Length'] = str(len(data))
    return resp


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


@pages_bp.route('/<key>/export/<export_key>')
@login_required
def export(key, export_key):
    params = request.args.to_dict()
    try:
        spec, rows = run_page_export(key, export_key, current_user, params)
    except PageError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    output = io.StringIO()
    writer = csv.writer(output)
    columns = spec.get('columns')
    if columns:
        writer.writerow([column.get('label', column['key']) if isinstance(column, dict)
                         else column for column in columns])
        keys = [column['key'] if isinstance(column, dict) else column
                for column in columns]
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
    filename = spec.get('filename') or f'{export_key}.csv'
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
