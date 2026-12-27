"""Qrokflow page, tab, subtab and action renderer."""
from __future__ import annotations

import csv
import io
import json

import os

from flask import (Blueprint, Response, current_app, flash, jsonify, redirect,
                   render_template, request, send_file, send_from_directory,
                   session, url_for)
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
    except WorkflowError as exc:
        message = str(exc)
        status = 403 if 'permission' in message.lower() else 400
        return jsonify({'error': message}), status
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


@pages_bp.route('/export-jobs/<int:job_id>')
@pages_bp.route('/jobs/<int:job_id>')
@login_required
def export_job_status(job_id):
    """Generic export job status endpoint (ownership + export permission)."""
    from hms.services.reporting import ReportingError, get_job_for_actor, serialize_job
    try:
        job = get_job_for_actor(job_id, current_user)
        return jsonify({'ok': True, 'job': serialize_job(job)})
    except ReportingError as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 404


@pages_bp.route('/export-jobs/<int:job_id>/download')
@pages_bp.route('/jobs/<int:job_id>/download')
@login_required
def export_job_download(job_id):
    """Download a completed export artifact (ownership + export permission)."""
    from hms.services.reporting import (
        ReportingError, get_job_for_actor, read_job_file, record_job_download,
    )
    try:
        job = get_job_for_actor(job_id, current_user)
        path, content_type, filename = read_job_file(job)
        record_job_download(job, current_user)
        return send_file(path, mimetype=content_type, as_attachment=True,
                         download_name=filename, max_age=0)
    except ReportingError as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 404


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
    from hms.services.storage import save_uploaded_file
    upload_file = request.files.get('file')
    info = save_uploaded_file(upload_file)
    if not info:
        return jsonify({'error': 'No file supplied.'}), 400
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    record = FileUpload(
        original_filename=info['original_filename'],
        stored_filename=info['stored_filename'],
        file_path=info['file_path'],
        file_size=info['file_size'],
        file_type=info['file_type'],
        mime_type=info['mime_type'],
        file_category=info['file_category'],
        uploaded_by=current_user.id,
        file_metadata=info.get('file_metadata'),
    )
    db.session.add(record)
    db.session.commit()
    return jsonify({'file_id': record.id, 'filename': record.original_filename,
                    'stored_filename': record.stored_filename,
                    'path': record.file_path,
                    'url': url_for('pages.download_file', file_id=record.id,
                                   filename=record.stored_filename)})


@pages_bp.route('/files/<int:file_id>/<filename>')
@login_required
def download_file(file_id, filename):
    """Generic Qrokflow file download."""
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    record = db.session.get(FileUpload, file_id)
    if record is None:
        return jsonify({'error': 'File not found.'}), 404
    local_path = os.path.join(current_app.config['UPLOAD_FOLDER'], record.file_path)
    if os.path.exists(local_path):
        return send_from_directory(current_app.config['UPLOAD_FOLDER'],
                                   record.file_path,
                                   download_name=record.original_filename)
    from hms.services.storage import r2_is_configured
    if r2_is_configured():
        from hms.services.r2 import generate_public_url
        return redirect(generate_public_url(record.file_path))
    return jsonify({'error': 'File missing from storage.'}), 404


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
    fmt = str(params.pop('format', None) or 'csv').strip().lower()
    async_value = params.pop('async', None)
    sync_flag = str(params.pop('sync', '0')).lower()
    async_mode = str(async_value).lower() in ('1', 'true', 'yes') if async_value is not None else False
    from hms.services.reporting import (
        ReportingError, EXPORT_FORMATS, cached_query_rows, create_export_job,
        get_export_spec, render_export, _query_rows,
    )
    wants_json = (async_mode or request.accept_mimetypes.best == 'application/json'
                  or 'application/json' in (request.headers.get('Accept') or ''))
    try:
        spec, _ = get_export_spec(key, export_key, current_user)
        if (spec.get('async') and str(async_value).lower() not in ('0', 'false', 'no')
                and sync_flag not in ('1', 'true', 'yes')):
            async_mode = True
            wants_json = True
        if fmt not in EXPORT_FORMATS:
            raise ReportingError(f'Unsupported export format: {fmt}')
        if async_mode:
            job = create_export_job(key, export_key, current_user, params, fmt=fmt)
            return jsonify({'ok': True, 'job': job})
        ttl = spec.get('cache_ttl') or spec.get('cache')
        if ttl:
            try:
                ttl_seconds = max(1, int(ttl))
            except (TypeError, ValueError):
                ttl_seconds = 300
            spec, rows, _hit = cached_query_rows(
                key, export_key, current_user, params, ttl_seconds=ttl_seconds)
        else:
            spec, rows = _query_rows(key, export_key, current_user, params)
        payload, content_type, filename = render_export(rows, spec, fmt, params)
    except ReportingError as exc:
        message = str(exc)
        status = 403 if 'permission' in message.lower() else 400
        if wants_json:
            return jsonify({'ok': False, 'error': message}), status
        flash(message, 'error')
        return redirect(request.referrer or url_for('pages.page', key=key))
    except PageError as exc:
        if wants_json:
            return jsonify({'ok': False, 'error': str(exc)}), 400
        flash(str(exc), 'error')
        return redirect(request.referrer or url_for('pages.page', key=key))
    safe_name = filename.replace('"', '').replace('\r', '').replace('\n', '')
    return Response(payload, mimetype=content_type,
                    headers={'Content-Disposition': f'attachment; filename="{safe_name}"'})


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
