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
    async_flag = str(params.get('async', '')).lower() in ('1', 'true', 'yes')
    fmt = params.get('format') or params.get('fmt')
    try:
        from hms.services.reporting import start_export_job, generate_export_bytes
        if async_flag:
            job = start_export_job(key, export_key, current_user, params, fmt=fmt, async_run=True)
            return jsonify({'job_id': job.id, 'status': job.status,
                            'status_url': url_for('pages.job_status', job_id=job.id),
                            'download_url': url_for('pages.job_download', job_id=job.id)})
        spec, rows = run_page_export(key, export_key, current_user, params)
    except PageError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('pages.page', key='home.dashboard'))
    # sync generation
    if fmt is None:
        fmt = spec.get('format') or 'csv'
    try:
        from hms.services.reporting import generate_export_bytes
        data, mime, filename = generate_export_bytes(spec, rows, fmt)
    except Exception:
        # fallback csv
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
        data = output.getvalue().encode('utf-8')
        mime = 'text/csv'
        filename = spec.get('filename') or f'{export_key}.csv'
    if fmt == 'print':
        return Response(data, mimetype=mime)
    return Response(data, mimetype=mime,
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


@pages_bp.route('/jobs/<int:job_id>')
@login_required
def job_status(job_id):
    from hms.services.reporting import get_job
    job = get_job(job_id)
    if job is None:
        return jsonify({'error': 'not found'}), 404
    return jsonify({'job_id': job.id, 'status': job.status, 'progress': job.progress,
                    'filename': job.filename, 'mime_type': job.mime_type,
                    'row_count': job.row_count, 'error': job.error,
                    'download_url': url_for('pages.job_download', job_id=job.id)})


@pages_bp.route('/jobs/<int:job_id>/download')
@login_required
def job_download(job_id):
    from hms.services.reporting import get_job
    job = get_job(job_id)
    if job is None or job.status != 'completed' or not job.file_path:
        return jsonify({'error': 'not ready'}), 404
    from flask import send_file
    return send_file(job.file_path, mimetype=job.mime_type,
                     as_attachment=True, download_name=job.filename or f'job_{job_id}')


@pages_bp.route('/<key>/jobs/<int:job_id>')
@login_required
def page_job_status(key, job_id):
    return job_status(job_id)


@pages_bp.route('/<key>/jobs/<int:job_id>/download')
@login_required
def page_job_download(key, job_id):
    return job_download(job_id)


@pages_bp.route('/schedules', methods=['GET', 'POST'])
@pages_bp.route('/<key>/schedules', methods=['GET', 'POST'])
@login_required
def schedules(key=None):
    from hms.services.reporting import (create_scheduled_report, list_scheduled_reports,
                                       run_scheduled_report, list_report_runs)
    if request.method == 'POST':
        data = request.form.to_dict() if request.form else (request.get_json(silent=True) or {})
        name = data.get('name') or data.get('title') or 'Scheduled report'
        page_key = data.get('page_key') or data.get('key') or key or 'reports.overview'
        export_key = data.get('export_key') or data.get('export') or 'patients'
        cron = data.get('cron') or data.get('schedule')
        fmt = data.get('format') or 'csv'
        recipients = data.get('recipients')
        if isinstance(recipients, str):
            recipients = [r.strip() for r in recipients.split(',') if r.strip()]
        filters = data.get('filters')
        if isinstance(filters, str):
            try:
                filters = json.loads(filters)
            except Exception:
                filters = {}
        sched = create_scheduled_report(name, page_key, export_key, cron=cron, format=fmt,
                                       filters=filters or {}, recipients=recipients or [],
                                       actor=current_user)
        if request.args.get('run') or data.get('run_now'):
            run_scheduled_report(sched.id, actor=current_user)
        return jsonify({'id': sched.id, 'name': sched.name, 'page_key': sched.page_key,
                        'export_key': sched.export_key, 'cron': sched.cron})
    items = list_scheduled_reports()
    return jsonify([{'id': s.id, 'name': s.name, 'page_key': s.page_key,
                     'export_key': s.export_key, 'cron': s.cron, 'active': s.active,
                     'format': s.format, 'recipients': s.recipients,
                     'last_run_at': s.last_run_at.isoformat() if s.last_run_at else None}
                    for s in items])


@pages_bp.route('/schedules/<int:sched_id>/run', methods=['POST'])
@pages_bp.route('/<key>/schedules/<int:sched_id>/run', methods=['POST'])
@login_required
def run_schedule(sched_id, key=None):
    from hms.services.reporting import run_scheduled_report, list_report_runs
    data = request.form.to_dict() if request.form else (request.get_json(silent=True) or {})
    run = run_scheduled_report(sched_id, actor=current_user, params=data or None)
    return jsonify({'run_id': run.id, 'status': run.status, 'row_count': run.row_count,
                    'file_path': run.file_path})


@pages_bp.route('/report-runs')
@pages_bp.route('/<key>/report-runs')
@login_required
def report_runs(key=None):
    from hms.services.reporting import list_report_runs
    runs = list_report_runs()
    return jsonify([{'id': r.id, 'page_key': r.page_key, 'export_key': r.export_key,
                     'format': r.format, 'status': r.status, 'row_count': r.row_count,
                     'started_at': r.started_at.isoformat() if r.started_at else None,
                     'completed_at': r.completed_at.isoformat() if r.completed_at else None,
                     'error': r.error} for r in runs])


@pages_bp.route('/cache/invalidate', methods=['POST'])
@pages_bp.route('/<key>/cache/invalidate', methods=['POST'])
@login_required
def cache_invalidate(key=None):
    from hms.services.reporting import invalidate_cache
    data = request.form.to_dict() if request.form else (request.get_json(silent=True) or {})
    deleted = invalidate_cache(page_key=data.get('page_key') or key,
                               query_name=data.get('query') or data.get('query_name'))
    return jsonify({'deleted': deleted})
