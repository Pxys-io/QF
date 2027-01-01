"""QF visual builder routes.

Admin-only UI for creating and editing QF projects: identity, navigation,
schema/tables/relations, permissions, pages, migrations, data and validation.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
from flask import (Blueprint, abort, flash, jsonify, redirect, render_template,
                   request, send_file, url_for)
from flask_login import current_user, login_required
from io import BytesIO

from hms.services import qf_builder
from hms.services.qf_builder import QFBuilderError
from hms.utils import has_permission

builder_bp = Blueprint('builder', __name__, url_prefix='/builder')

ROLES = qf_builder.DEFAULT_ROLES
COLUMN_TYPES = list(qf_builder.TABLE_COLUMN_TYPES)


@builder_bp.before_request
@login_required
def _guard():
    if not has_permission(current_user, 'manage_system'):
        abort(403)


def _dump(value) -> str:
    return yaml.safe_dump(value or {}, sort_keys=False, allow_unicode=True,
                          default_flow_style=False)


def _load(text: str, default=None):
    try:
        data = yaml.load(text or '', Loader=_YAML_LOADER)
    except yaml.YAMLError as exc:
        raise QFBuilderError(f'Invalid YAML: {exc}') from exc
    return default if data is None else data


def _project(slug):
    try:
        return qf_builder.project_summary(slug)
    except QFBuilderError:
        abort(404)


@builder_bp.route('/')
@builder_bp.route('')
def dashboard():
    return render_template('builder/dashboard.html',
                           projects=qf_builder.list_projects())


@builder_bp.route('/projects', methods=['POST'])
def create_project():
    try:
        project = qf_builder.create_project(
            request.form.get('name', '').strip(),
            request.form.get('slug', '').strip() or None)
        flash(f"Project {project['name']} created.", 'success')
        return redirect(url_for('builder.project', slug=project['slug']))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('builder.dashboard'))


@builder_bp.route('/<slug>')
def project(slug):
    summary = _project(slug)
    validation = qf_builder.validate_project(slug)
    return render_template('builder/project.html', project=summary,
                           validation=validation, data=qf_builder.load_project(slug))


@builder_bp.route('/<slug>/delete', methods=['POST'])
def delete_project(slug):
    try:
        qf_builder.delete_project(slug)
        flash('Project deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.dashboard'))


@builder_bp.route('/<slug>/export')
def export_project(slug):
    data = qf_builder.export_project(slug)
    return send_file(BytesIO(data), as_attachment=True,
                     download_name=f'{slug}.zip',
                     mimetype='application/zip')


@builder_bp.route('/import-current', methods=['POST'])
def import_current():
    try:
        result = qf_builder.import_qf_app(
            qf_builder.ROOT,
            name=request.form.get('name') or 'HealthOS QF',
            slug=request.form.get('slug') or 'healthos',
            overwrite=bool(request.form.get('overwrite')))
        validation = result['validation']
        if validation['ok']:
            flash('Current QF application imported and validated.', 'success')
        else:
            flash('Imported, but validation reported '
                  f'{len(validation["errors"])} issue(s).', 'error')
        return redirect(url_for('builder.project',
                                slug=result['summary']['slug']))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.dashboard'))


@builder_bp.route('/import', methods=['POST'])
def import_project():
    upload = request.files.get('archive')
    if not upload:
        flash('Choose a project .zip archive.', 'error')
        return redirect(url_for('builder.dashboard'))
    try:
        project = qf_builder.import_project(upload.read(),
                                            request.form.get('name') or None)
        flash(f"Imported {project['name']}.", 'success')
        return redirect(url_for('builder.project', slug=project['slug']))
    except Exception as exc:
        flash(str(exc), 'error')
        return redirect(url_for('builder.dashboard'))


@builder_bp.route('/<slug>/identity', methods=['GET', 'POST'])
def identity(slug):
    data = qf_builder.load_project(slug)
    app = (data['app'].get('app') if isinstance(data['app'], dict) else {}) or {}
    if request.method == 'POST':
        if 'app_yaml' in request.form:
            try:
                payload = _load(request.form.get('app_yaml', ''), {})
                app = payload.get('app') if isinstance(payload, dict) else None
                if not isinstance(app, dict):
                    raise QFBuilderError('app.yaml needs an app mapping')
                qf_builder.save_app(slug, app)
                flash('Full app.yaml saved.', 'success')
            except QFBuilderError as exc:
                flash(str(exc), 'error')
            return redirect(url_for('builder.identity', slug=slug))
        app.update({key: request.form.get(key, '').strip()
                    for key in ('name', 'short_name', 'tagline', 'icon',
                                'login_title', 'login_subtitle')})
        app['show_patient_context'] = bool(request.form.get('show_patient_context'))
        app['show_default_credentials'] = bool(request.form.get('show_default_credentials'))
        qf_builder.save_app(slug, app)
        flash('Identity saved.', 'success')
        return redirect(url_for('builder.identity', slug=slug))
    return render_template('builder/identity.html', project=data['summary'],
                           app=app, app_text=_dump(data['app']),
                           navigation_text=_dump(data['navigation']))


@builder_bp.route('/<slug>/navigation/raw', methods=['POST'])
def save_navigation(slug):
    try:
        data = _load(request.form.get('navigation', ''), {})
        navigation = data.get('navigation') if isinstance(data, dict) else None
        if not isinstance(navigation, dict):
            raise QFBuilderError('navigation.yaml needs a navigation mapping')
        qf_builder.save_navigation(slug, navigation)
        flash('Navigation saved.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.identity', slug=slug))


@builder_bp.route('/<slug>/navigation', methods=['GET', 'POST'])
def navigation(slug):
    if request.method == 'POST':
        try:
            groups = []
            by_label = {}
            for index, label in enumerate(request.form.getlist('item_group[]')):
                label = (label or '').strip()
                if not label:
                    continue
                group = by_label.get(label)
                if group is None:
                    icons = request.form.getlist('item_group_icon[]')
                    group = {'label': label,
                             'icon': (icons[index] if index < len(icons) else '')
                             or 'fas fa-folder',
                             'items': []}
                    groups.append(group)
                    by_label[label] = group
                def value(name):
                    values = request.form.getlist(f'{name}[]')
                    return (values[index] if index < len(values) else '').strip()
                item = {'label': value('item_label') or label,
                        'icon': value('item_icon') or 'fas fa-circle'}
                for name in ('page', 'tab', 'url', 'permission'):
                    if value(f'item_{name}'):
                        item[name] = value(f'item_{name}')
                permissions = [name.strip() for name in
                               value('item_all_permissions').split(',')
                               if name.strip()]
                if permissions:
                    item['all_permissions'] = permissions
                if value('item_params'):
                    item['params'] = _mapping(value('item_params'), 'item params')
                group['items'].append(item)
            qf_builder.save_navigation(slug, {'groups': groups})
            flash('Navigation saved.', 'success')
        except QFBuilderError as exc:
            flash(str(exc), 'error')
        return redirect(url_for('builder.navigation', slug=slug))
    navigation = qf_builder.load_project(slug)['navigation']
    navigation = navigation.get('navigation') if isinstance(navigation, dict) \
        else {}
    groups = (navigation or {}).get('groups') or []
    rows = []
    for group in groups:
        for item in group.get('items') or []:
            rows.append({'group': group.get('label', ''),
                         'group_icon': group.get('icon', ''), 'item': item})
    return render_template('builder/navigation.html', project=_project(slug),
                           rows=rows, groups=groups)


@builder_bp.route('/<slug>/manifest', methods=['GET', 'POST'])
def manifest(slug):
    if request.method == 'POST':
        try:
            data = _load(request.form.get('manifest', ''), {})
            qf_builder.save_manifest(slug, data)
            flash('Manifest saved.', 'success')
            return redirect(url_for('builder.manifest', slug=slug))
        except Exception as exc:
            flash(str(exc), 'error')
            return render_template('builder/manifest.html', project=_project(slug),
                                   manifest_text=request.form.get('manifest', ''))
    return render_template('builder/manifest.html', project=_project(slug),
                           manifest_text=_dump(qf_builder.load_manifest(slug)))


# ---------------------------------------------------------------------------
# Releases / environments / publish / rollback
# ---------------------------------------------------------------------------

@builder_bp.route('/<slug>/releases')
def releases(slug):
    from hms.services import qf_releases
    project = _project(slug)
    root = qf_builder._project_path(slug)
    envs = []
    for env in qf_releases.list_environments(root):
        active = qf_releases.active_snapshot(root, env['name'])
        envs.append({**env, 'active': active,
                     'history': qf_releases.list_history(root, env['name'], limit=20)})
    drafts = qf_releases.draft_diff(root, environment='dev')
    return render_template('builder/releases.html', project=project, envs=envs,
                           draft_diff=drafts,
                           environments=qf_releases.list_environments(root))


@builder_bp.route('/<slug>/releases/publish', methods=['POST'])
def releases_publish(slug):
    from hms.services import qf_releases
    root = qf_builder._project_path(slug)
    env = (request.form.get('environment') or 'dev').strip()
    tenant = (request.form.get('tenant') or '').strip() or None
    notes = (request.form.get('release_notes') or '').strip()
    approve = bool(request.form.get('approve_migrations'))
    try:
        result = qf_releases.publish(root, environment=env, tenant=tenant,
                                     actor=getattr(current_user, 'username', None),
                                     release_notes=notes, project_slug=slug,
                                     db_path=root / 'app.db',
                                     approve_migrations=approve)
        snap = result['snapshot']
        flash(f"Published {snap['id']} to {env}" + (f" (tenant {tenant})" if tenant else "") + '.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.releases', slug=slug, env=env))


@builder_bp.route('/<slug>/releases/rollback', methods=['POST'])
def releases_rollback(slug):
    from hms.services import qf_releases
    root = qf_builder._project_path(slug)
    env = (request.form.get('environment') or 'dev').strip()
    tenant = (request.form.get('tenant') or '').strip() or None
    snapshot_id = (request.form.get('snapshot_id') or '').strip()
    notes = (request.form.get('release_notes') or '').strip()
    try:
        qf_releases.rollback(root, environment=env, snapshot_id=snapshot_id,
                             tenant=tenant, actor=getattr(current_user, 'username', None),
                             release_notes=notes)
        flash(f'Rolled back {env} to {snapshot_id}.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.releases', slug=slug, env=env))


@builder_bp.route('/<slug>/releases/diff')
def releases_diff(slug):
    from hms.services import qf_releases
    project = _project(slug)
    root = qf_builder._project_path(slug)
    snapshot_id = (request.args.get('snapshot_id') or '').strip()
    against = (request.args.get('against') or '').strip() or None
    env = (request.args.get('env') or 'dev').strip()
    if snapshot_id:
        data = qf_releases.snapshot_diff(root, environment=env, snapshot_id=snapshot_id, against=against)
        diff = data['diff']
        title = f'Snapshot {snapshot_id}'
    else:
        data = qf_releases.draft_diff(root, environment=env, tenant=(request.args.get('tenant') or None))
        diff = data['diff']
        title = f'Draft vs {env} active'
    return render_template('builder/release_diff.html', project=project, diff=diff,
                           title=title, env=env, snapshot_id=snapshot_id,
                           active_snapshot=data.get('active_snapshot'))


@builder_bp.route('/<slug>/releases/preview')
def releases_preview(slug):
    from hms.services import qf_releases
    project = _project(slug)
    root = qf_builder._project_path(slug)
    env = (request.args.get('env') or 'dev').strip()
    tenant = (request.args.get('tenant') or '').strip() or None
    diff = qf_releases.draft_diff(root, environment=env, tenant=tenant)
    validation = qf_releases.validate_for_publish(root, project_slug=slug, db_path=root / 'app.db',
                                                  approve_migrations=False)
    return render_template('builder/release_preview.html', project=project, diff=diff,
                           validation=validation, env=env, tenant=tenant)


@builder_bp.route('/<slug>/schema')
def schema(slug):
    data = qf_builder.load_project(slug)
    return render_template('builder/schema.html', project=data['summary'],
                           tables=data['tables'], relations=data['relations'])


@builder_bp.route('/<slug>/tables/new')
@builder_bp.route('/<slug>/tables/<pack>/<table>')
def table_edit(slug, pack=None, table=None):
    data = qf_builder.load_project(slug)
    current = qf_builder.load_table(slug, table) if table else None
    spec = current['spec'] if current else {
        'columns': {'id': {'type': 'integer', 'primary_key': True,
                           'autoincrement': True}},
        'indexes': [], 'foreign_keys': [], 'unique_constraints': [],
    }
    return render_template('builder/table_edit.html', project=data['summary'],
                           pack=pack or 'app', table=table or '', spec=spec,
                           column_types=COLUMN_TYPES,
                           indexes_text=_dump(spec.get('indexes') or []),
                           fks_text=_dump(spec.get('foreign_keys') or []),
                           unique_text=_dump(spec.get('unique_constraints') or []))


@builder_bp.route('/<slug>/tables/<pack>/<table>/save', methods=['POST'])
@builder_bp.route('/<slug>/tables/<pack>/new/save', methods=['POST'])
def table_save(slug, pack, table=None):
    if not table or table == 'new':
        table = request.form.get('table', '')
    original = request.form.get('original') or None
    names = request.form.getlist('col_name[]')
    types = request.form.getlist('col_type[]')
    labels = request.form.getlist('col_label[]')
    pks = request.form.getlist('col_pk[]')
    nullables = request.form.getlist('col_nullable[]')
    uniques = request.form.getlist('col_unique[]')
    defaults = request.form.getlist('col_default[]')
    server_defaults = request.form.getlist('col_server_default[]')
    indexes = request.form.getlist('col_index[]')
    autos = request.form.getlist('col_auto[]')
    from hms.services.qf_schema import COLUMN_KEYS, TABLE_KEYS
    existing = qf_builder.load_table(slug, original or table)
    old_columns = ((existing or {}).get('spec') or {}).get('columns') or {}
    columns = {}
    for index, name in enumerate(names):
        name = (name or '').strip()
        if not name:
            continue
        column = {'type': types[index] if index < len(types) else 'string(120)'}
        if index < len(pks) and pks[index] in ('1', 'on', 'true'):
            column['primary_key'] = True
            column['autoincrement'] = True
        if index < len(autos) and autos[index] in ('1', 'on', 'true'):
            column['autoincrement'] = True
        if index < len(nullables) and nullables[index] not in ('1', 'on', 'true'):
            column['nullable'] = False
        if index < len(uniques) and uniques[index] in ('1', 'on', 'true'):
            column['unique'] = True
        if index < len(indexes) and indexes[index] in ('1', 'on', 'true'):
            column['index'] = True
        default = defaults[index].strip() if index < len(defaults) else ''
        if default:
            if default.lower() in ('true', 'false'):
                column['default'] = default.lower() == 'true'
            elif default.lower() == 'current_timestamp':
                column['default'] = 'current_timestamp'
            else:
                try:
                    column['default'] = int(default)
                except ValueError:
                    try:
                        column['default'] = float(default)
                    except ValueError:
                        column['default'] = default
        server_default = (server_defaults[index].strip()
                          if index < len(server_defaults) else '')
        if server_default:
            column['server_default'] = server_default
        old = old_columns.get(name) or {}
        for key, value in old.items():
            if key not in COLUMN_KEYS and key not in column:
                column[key] = value
        columns[name] = column
    try:
        spec = {
            'columns': columns or {'id': {'type': 'integer',
                                          'primary_key': True,
                                          'autoincrement': True}},
            'indexes': _load(request.form.get('indexes', ''), []),
            'foreign_keys': _load(request.form.get('foreign_keys', ''), []),
            'unique_constraints': _load(request.form.get('unique_constraints', ''), []),
        }
        description = (request.form.get('description') or '').strip()
        if description:
            spec['description'] = description
        old_spec = (existing or {}).get('spec') or {}
        for key, value in old_spec.items():
            if key not in TABLE_KEYS and key not in spec:
                spec[key] = value
        qf_builder.save_table(slug, pack, table, spec, original)
        qf_builder.generate_permissions(slug)
        flash(f'Table {table} saved.', 'success')
        return redirect(url_for('builder.schema', slug=slug))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
        return redirect(request.referrer or url_for('builder.schema', slug=slug))


@builder_bp.route('/<slug>/tables/<pack>/<table>/delete', methods=['POST'])
def table_delete(slug, pack, table):
    try:
        qf_builder.delete_table(slug, pack, table)
        qf_builder.generate_permissions(slug)
        flash(f'Table {table} deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.schema', slug=slug))


@builder_bp.route('/<slug>/relations', methods=['GET', 'POST'])
def relations(slug):
    data = qf_builder.load_project(slug)
    if request.method == 'POST':
        try:
            name = request.form.get('name', '').strip()
            pack = request.form.get('pack', 'app')
            if (request.form.get('spec_yaml') or '').strip():
                spec = _mapping(request.form['spec_yaml'], 'relation YAML')
            else:
                spec = {
                    'type': request.form.get('type', 'belongs_to'),
                    'from': request.form.get('from_table', '').strip(),
                    'to': request.form.get('to_table', '').strip(),
                    'foreign_key': request.form.get('foreign_key', '').strip(),
                }
                if request.form.get('secondary'):
                    spec['secondary'] = request.form.get('secondary').strip()
            qf_builder.save_relation(slug, pack, name, spec)
            flash('Relation saved.', 'success')
        except QFBuilderError as exc:
            flash(str(exc), 'error')
        return redirect(url_for('builder.relations', slug=slug))
    return render_template('builder/relations.html', project=data['summary'],
                           relations=data['relations'],
                           tables=qf_builder.table_names(slug))


@builder_bp.route('/<slug>/relations/<pack>/<name>/delete', methods=['POST'])
def relation_delete(slug, pack, name):
    try:
        qf_builder.delete_relation(slug, pack, name)
        flash('Relation deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.relations', slug=slug))


@builder_bp.route('/<slug>/permissions', methods=['GET', 'POST'])
def permissions(slug):
    if request.method == 'POST':
        try:
            if request.form.get('generate'):
                qf_builder.generate_permissions(slug)
                flash('Baseline permissions generated.', 'success')
                return redirect(url_for('builder.permissions', slug=slug))
            original = qf_builder.load_permissions(slug)
            crud = {}
            for table in qf_builder.table_names(slug):
                crud[table] = {}
                for operation in ('read', 'create', 'update', 'delete'):
                    crud[table][operation] = request.form.getlist(
                        f'crud__{table}__{operation}')
            rules = _load(request.form.get('rules', ''), {})
            qf_builder.save_permissions(slug, crud=crud, rules=rules)
            flash('Permissions saved.', 'success')
            return redirect(url_for('builder.permissions', slug=slug))
        except QFBuilderError as exc:
            flash(str(exc), 'error')
    data = qf_builder.load_permissions(slug)
    validation = qf_builder.validate_project(slug)
    return render_template('builder/permissions.html',
                           project=_project(slug), crud=data['crud'],
                           rules_text=_dump(data['rules']), roles=ROLES,
                           tables=qf_builder.table_names(slug),
                           field_rules=(data['rules'] or {}).get('fields') or {},
                           validation=validation)


@builder_bp.route('/<slug>/permissions/fields', methods=['POST'])
def field_rules_save(slug):
    try:
        current = qf_builder.load_permissions(slug)
        rules = current['rules'] if isinstance(current['rules'], dict) else {}
        fields = {}
        keys = request.form.getlist('field_key[]')
        reads = request.form.getlist('field_read[]')
        writes = request.form.getlist('field_write[]')
        for index, key in enumerate(keys):
            key = (key or '').strip()
            if not key:
                continue
            entry = {}
            read = reads[index].strip() if index < len(reads) else ''
            write = writes[index].strip() if index < len(writes) else ''
            if read:
                entry['read'] = read
            if write:
                entry['write'] = write
            if entry:
                fields[key] = entry
        rules['fields'] = fields
        qf_builder.save_permissions(slug, rules=rules)
        flash('Field rules saved.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.permissions', slug=slug))


@builder_bp.route('/<slug>/pages')
def pages(slug):
    return render_template('builder/pages.html', project=_project(slug),
                           pages=qf_builder.list_pages(slug))


@builder_bp.route('/<slug>/pages/create', methods=['POST'])
def page_create(slug):
    try:
        name = (request.form.get('name') or '').strip()
        key = (request.form.get('key') or '').strip()
        if not name or not key:
            raise QFBuilderError('page name and key are required')
        filename = f"{key.replace('.', '_').replace('/', '_')}.yaml"
        exists = True
        try:
            qf_builder.load_page(slug, filename)
        except QFBuilderError:
            exists = False
        if exists:
            raise QFBuilderError(f'page {filename!r} already exists')
        data = {
            'key': key, 'version': 1, 'status': 'draft', 'name': name,
            'description': '',
            'page': {'title': name, 'tabs': []},
            'views': {}, 'queries': {}, 'actions': {}, 'commands': {},
        }
        qf_builder.save_page(slug, filename, data, validate=False)
        flash('Page created. Add a query, view and tab.', 'success')
        return redirect(url_for('builder.page_designer', slug=slug,
                                filename=filename, section='overview'))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.pages', slug=slug))


@builder_bp.route('/<slug>/pages/new', methods=['GET', 'POST'])
@builder_bp.route('/<slug>/pages/<filename>', methods=['GET', 'POST'])
def page_edit(slug, filename=None):
    if request.method == 'POST':
        try:
            text = request.form.get('page', '')
            data = _load(text, {})
            if not isinstance(data, dict):
                raise QFBuilderError('page YAML must be a mapping')
            filename = request.form.get('filename') or filename or \
                f"{(data.get('key') or 'page').replace('.', '_')}.yaml"
            qf_builder.save_page(slug, filename, data)
            flash('Page saved.', 'success')
            return redirect(url_for('builder.page_edit', slug=slug,
                                    filename=filename))
        except Exception as exc:
            flash(str(exc), 'error')
            page_text = request.form.get('page', '')
            return render_template('builder/page_edit.html',
                                   project=_project(slug), filename=filename,
                                   page_text=page_text)
    if filename:
        page = qf_builder.load_page(slug, filename)
    else:
        page = {
            'key': 'app.new_page', 'version': 1, 'status': 'published',
            'name': 'New page', 'description': '',
            'page': {'title': 'New page', 'tabs': []}, 'views': {},
            'queries': {}, 'actions': {},
        }
        filename = ''
    return render_template('builder/page_edit.html', project=_project(slug),
                           filename=filename, page_text=_dump(page))


@builder_bp.route('/<slug>/pages/<filename>/delete', methods=['POST'])
def page_delete(slug, filename):
    try:
        qf_builder.delete_page(slug, filename)
        flash('Page deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.pages', slug=slug))


# ---------------------------------------------------------------------------
# Page Studio: structured editors for every QF page language feature
# ---------------------------------------------------------------------------

def _deep_merge(base, extra):
    if isinstance(base, dict) and isinstance(extra, dict):
        merged = dict(base)
        for key, value in extra.items():
            if key in merged and isinstance(merged[key], dict) \
                    and isinstance(value, dict):
                merged[key] = _deep_merge(merged[key], value)
            else:
                merged[key] = value
        return merged
    return extra


def _csv(value) -> list[str]:
    return [item.strip() for item in (value or '').replace('\n', ',').split(',')
            if item.strip()]


def _flag(form, name: str) -> bool:
    return str(form.get(name, '')).lower() in ('1', 'on', 'true', 'yes')


def _optional_int(form, name: str):
    raw = (form.get(name) or '').strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise QFBuilderError(f'{name} must be a whole number') from exc


def _scalar(text, default=None):
    """Parse one YAML scalar while keeping plain capability strings as text."""
    if text is None or str(text).strip() == '':
        return default
    value = yaml.safe_load(str(text))
    return default if value is None else value


def _mapping(text, label: str, default=None):
    value = _load(text or '', default)
    if value is not None and not isinstance(value, dict):
        raise QFBuilderError(f'{label} must be a mapping')
    return value


def _sequence(text, label: str, default=None):
    value = _load(text or '', default)
    if value is not None and not isinstance(value, list):
        raise QFBuilderError(f'{label} must be a list')
    return value


def _set_if(spec: dict, source: dict, key: str, value) -> None:
    if value not in (None, '', [], {}):
        spec[key] = value


def _element(form, builder):
    """Build an element from the form, or use its full YAML in YAML mode."""
    if _flag(form, 'yaml_mode'):
        spec = _mapping(form.get('spec_yaml'), 'Element YAML', {})
        if not spec:
            raise QFBuilderError('YAML mode needs an element definition')
        return spec
    spec = builder()
    extra = _mapping(form.get('extra_yaml'), 'Advanced YAML')
    return _deep_merge(spec, extra) if extra else spec


def _preserve_unknown(existing, spec: dict, known) -> dict:
    """Keep language keys that the structured form does not manage."""
    if not isinstance(existing, dict):
        return spec
    for key, value in existing.items():
        if key not in known and key not in spec:
            spec[key] = value
    return spec


def _build_tab(form):
    key = (form.get('key') or '').strip()
    if not key:
        raise QFBuilderError('tab needs a key')
    tab = {'key': key, 'label': (form.get('label') or key).strip()}
    for name in ('icon', 'view', 'permission', 'description'):
        _set_if(tab, form, name, (form.get(name) or '').strip())
    if _flag(form, 'default'):
        tab['default'] = True
    if _flag(form, 'hidden'):
        tab['hidden'] = True
    _set_if(tab, form, 'params',
            _mapping(form.get('params_yaml'), 'tab params'))
    _set_if(tab, form, 'subtabs',
            _sequence(form.get('subtabs_yaml'), 'subtabs'))
    return tab


def _build_page_action(form):
    label = (form.get('label') or '').strip()
    if not label:
        raise QFBuilderError('header action needs a label')
    action = {'label': label, 'type': form.get('type') or 'link'}
    for name in ('icon', 'page', 'tab', 'url', 'endpoint', 'variant',
                 'permission', 'confirm', 'target_page', 'target_endpoint'):
        _set_if(action, form, name, (form.get(name) or '').strip())
    _set_if(action, form, 'params',
            _mapping(form.get('params_yaml'), 'action params'))
    return action


def _build_search(form):
    if (form.get('search_yaml') or '').strip():
        return _mapping(form.get('search_yaml'), 'search')
    if not any((form.get(name) or '').strip()
               for name in ('search_param', 'search_label',
                            'search_placeholder')):
        return None
    search = {'param': (form.get('search_param') or 'q').strip()}
    for name in ('label', 'placeholder'):
        _set_if(search, form, name, (form.get(f'search_{name}') or '').strip())
    return search


def _build_view(form):
    view = {'type': form.get('type') or 'list'}
    for name in ('query', 'action', 'start_action', 'permission', 'title',
                 'layout', 'group_by', 'summary_query', 'summary_layout',
                 'row_page', 'row_tab', 'row_param', 'row_key', 'row_label',
                 'empty', 'submit', 'cancel_page', 'permission_message'):
        _set_if(view, form, name, (form.get(name) or '').strip())
    search = _build_search(form)
    if search:
        view['search'] = search
    for name, label in (
        ('filters', 'filters'), ('details', 'details'), ('card', 'card'),
        ('charts', 'charts'), ('sections', 'sections'), ('tabs', 'tabs'),
        ('row_actions', 'row actions'), ('row_links', 'row links'),
        ('hidden', 'hidden'), ('context', 'context'),
        ('context_values', 'context values'), ('options', 'options'),
        ('widgets', 'widgets'), ('widget', 'single widget'),
    ):
        field = f'{name}_yaml'
        if (form.get(field) or '').strip():
            view[name] = _load(form.get(field), None)
    return view


def _build_field(form):
    kind = form.get('field_kind') or 'field'
    if kind == 'use':
        name = (form.get('use_name') or '').strip()
        if not name:
            raise QFBuilderError('a reusable field needs a definition name')
        field = {'use': name}
        _set_if(field, form, 'with',
                _mapping(form.get('with_yaml'), 'definition params'))
        return field
    key = (form.get('key') or '').strip()
    if not key:
        raise QFBuilderError('field needs a key')
    field = {'key': key, 'type': form.get('type') or 'text'}
    _set_if(field, form, 'label', (form.get('label') or '').strip())
    for name in ('section', 'icon', 'help', 'placeholder', 'value', 'name',
                 'name_prefix', 'label_column', 'search_placeholder',
                 'format', 'align', 'width'):
        _set_if(field, form, name, (form.get(name) or '').strip())
    for name in ('col', 'rows', 'size'):
        value = _optional_int(form, name)
        if value is not None:
            field[name] = value
    for name in ('required', 'readonly', 'hidden', 'free_text', 'live',
                 'multiple', 'sortable'):
        if _flag(form, name):
            field[name] = True
    if (form.get('options_catalog') or '').strip():
        options = {'catalog': form['options_catalog'].strip()}
        if _flag(form, 'options_use_code'):
            options['use_code'] = True
        for name in ('all_label', 'all_value'):
            _set_if(options, form, name, (form.get(f'options_{name}') or '').strip())
        field['options'] = options
    elif (form.get('options_yaml') or '').strip():
        field['options'] = _load(form['options_yaml'], None)
    for name in ('options_query', 'options_value', 'options_label'):
        _set_if(field, form, name, (form.get(name) or '').strip())
    _set_if(field, form, 'options_params',
            _mapping(form.get('options_params_yaml'), 'options params'))
    _set_if(field, form, 'fill',
            _mapping(form.get('fill_yaml'), 'autocomplete fill'))
    depends = _csv(form.get('depends_on'))
    if depends:
        field['depends_on'] = depends
    for name in ('permission', 'edit_permission', 'required_permission',
                 'fixed_by_permission', 'readonly_by_permission',
                 'required_by_permission', 'options_by_permission',
                 'options_permission', 'access', 'field_rules', 'default',
                 'filter', 'empty'):
        if (form.get(f'{name}_yaml') or '').strip():
            field[name] = _scalar(form.get(f'{name}_yaml'))
    return field


def _build_action(form):
    action = {}
    command = (form.get('command') or '').strip()
    _set_if(action, form, 'command', command)
    _set_if(action, form, 'permission', (form.get('permission') or '').strip())
    for name in ('all_permissions', 'any_permissions', 'required'):
        values = _csv(form.get(name))
        if values:
            action[name] = values
    _set_if(action, form, 'message', (form.get('message') or '').strip())
    _set_if(action, form, 'method', (form.get('method') or '').strip())
    if (form.get('command_spec_yaml') or '').strip():
        action['command_spec'] = _mapping(form.get('command_spec_yaml'),
                                          'command spec')
    page = (form.get('redirect_page') or '').strip()
    if page:
        redirect = {'page': page}
        _set_if(redirect, form, 'tab',
                (form.get('redirect_tab') or '').strip())
        _set_if(redirect, form, 'params',
                _mapping(form.get('redirect_params_yaml'),
                         'redirect params'))
        action['redirect'] = redirect
    return action


def _build_rows(form):
    rows = {}
    keys = form.getlist('row_key[]')
    sources = form.getlist('row_source[]')
    modes = form.getlist('row_mode[]')
    formats = form.getlist('row_format[]')
    for index, key in enumerate(keys):
        key = (key or '').strip()
        if not key:
            continue
        source = sources[index].strip() if index < len(sources) else ''
        if not source:
            continue
        mode = modes[index] if index < len(modes) else 'field'
        fmt = formats[index].strip() if index < len(formats) else ''
        if mode == 'expr':
            rows[key] = {'expr': source}
        elif fmt:
            rows[key] = {'field': source, 'format': fmt}
        else:
            rows[key] = source
    return rows


def _build_filters(form):
    filters = []
    fields = form.getlist('filter_field[]')
    ops = form.getlist('filter_op[]')
    params = form.getlist('filter_param[]')
    values = form.getlist('filter_value[]')
    defaults = form.getlist('filter_default[]')
    skips = form.getlist('filter_skip[]')
    contexts = form.getlist('filter_context[]')
    any_filters = form.getlist('filter_any[]')
    for index, field_name in enumerate(fields):
        field_name = (field_name or '').strip()
        if not field_name:
            continue
        item = {'field': field_name}
        op = ops[index] if index < len(ops) else 'eq'
        item['op'] = op or 'eq'
        param = params[index].strip() if index < len(params) else ''
        if param:
            item['param'] = param
        value = values[index] if index < len(values) else ''
        if str(value).strip():
            item['value'] = _scalar(value)
        default = defaults[index] if index < len(defaults) else ''
        if str(default).strip():
            item['default'] = _scalar(default)
        skip = skips[index] if index < len(skips) else ''
        if str(skip).strip():
            item['skip'] = _csv(skip)
        context = contexts[index].strip() if index < len(contexts) else ''
        if context:
            item['context'] = context
        any_spec = any_filters[index] if index < len(any_filters) else ''
        if str(any_spec).strip():
            item['any'] = _sequence(any_spec, 'filter any') or []
        filters.append(item)
    return filters


def _build_order(form):
    order = []
    fields = form.getlist('order_field[]')
    dirs = form.getlist('order_dir[]')
    for index, field_name in enumerate(fields):
        field_name = (field_name or '').strip()
        if not field_name:
            continue
        order.append({'field': field_name,
                      'dir': (dirs[index] if index < len(dirs) else 'asc')
                      or 'asc'})
    return order


def _build_query(form):
    spec = {}
    for name in ('model', 'permission', 'service', 'service_name',
                 'search_param'):
        _set_if(spec, form, name, (form.get(name) or '').strip())
    search = _csv(form.get('search'))
    if search:
        spec['search'] = search
    limit = _optional_int(form, 'limit')
    if limit is not None:
        spec['limit'] = limit
    paginate = form.get('paginate')
    if paginate == 'yes':
        spec['paginate'] = True
    elif paginate == 'no':
        spec['paginate'] = False
    if _flag(form, 'rows_only'):
        spec['rows_only'] = True
    if _flag(form, 'distinct'):
        spec['distinct'] = True
    rows = _build_rows(form)
    if rows:
        spec['rows'] = rows
    filters = _build_filters(form)
    if filters:
        spec['filters'] = filters
    order = _build_order(form)
    if order:
        spec['order'] = order
    mode = form.get('mode') or 'rows'
    mode_yaml = (form.get('mode_yaml') or '').strip()
    if mode == 'service':
        if not spec.get('service'):
            spec['service'] = (form.get('service') or '').strip()
    elif mode == 'single':
        spec['single'] = _mapping(mode_yaml, 'single query', {}) if mode_yaml else {}
    elif mode == 'dynamic_fields':
        spec['dynamic_fields'] = _mapping(
            mode_yaml, 'dynamic fields', {}) if mode_yaml else {}
    elif mode != 'rows':
        value = _load(mode_yaml, {}) if mode_yaml else {}
        if value in (None, ''):
            value = {}
        spec[mode] = value
    return spec


def _build_command(form):
    spec = {'operation': form.get('operation') or 'create'}
    for name in ('model', 'permission', 'service', 'service_name'):
        _set_if(spec, form, name, (form.get(name) or '').strip())
    for name in ('all_permissions', 'any_permissions', 'required'):
        values = _csv(form.get(name))
        if values:
            spec[name] = values
    fields = {}
    attrs = form.getlist('command_field[]')
    sources = form.getlist('command_source[]')
    kinds = form.getlist('command_kind[]')
    for index, attr in enumerate(attrs):
        attr = (attr or '').strip()
        if not attr:
            continue
        source = sources[index].strip() if index < len(sources) else ''
        kind = kinds[index] if index < len(kinds) else 'field'
        if not source:
            source = attr
        if kind == 'expr':
            fields[attr] = {'expr': source}
        elif kind == 'yaml':
            fields[attr] = _scalar(source)
        else:
            fields[attr] = source
    if fields:
        spec['fields'] = fields
    for name in ('defaults', 'set', 'validate', 'key', 'unique', 'audit',
                 'related', 'children', 'events', 'session', 'result',
                 'settings', 'lookup'):
        field = f'{name}_yaml'
        if (form.get(field) or '').strip():
            value = _load(form.get(field), None)
            if name in ('validate', 'children', 'events') \
                    and value is not None and not isinstance(value, list):
                raise QFBuilderError(f'{name} must be a list')
            if name in ('defaults', 'set', 'key', 'unique', 'audit',
                        'related', 'session', 'result', 'lookup') \
                    and value is not None and not isinstance(value, dict):
                raise QFBuilderError(f'{name} must be a mapping')
            if name == 'settings' and value is not None \
                    and not isinstance(value, list):
                raise QFBuilderError('settings must be a list')
            spec[name] = value
    if _flag(form, 'upsert'):
        spec['upsert'] = True
    return spec


def _build_export(form):
    query = (form.get('query') or '').strip()
    if not query:
        raise QFBuilderError('export needs a query')
    export = {'query': query, 'format': form.get('format') or 'csv'}
    for name in ('filename', 'title', 'permission'):
        _set_if(export, form, name, (form.get(name) or '').strip())
    if (form.get('columns_yaml') or '').strip():
        export['columns'] = _sequence(form.get('columns_yaml'), 'columns')
    return export


def _query_mode(spec: dict) -> str:
    if not isinstance(spec, dict):
        return 'rows'
    for name in ('dynamic_fields', 'single', 'summary', 'compose', 'switch',
                 'series', 'union', 'board', 'expand', 'aggregate',
                 'context', 'constant'):
        if name in spec:
            return name
    return 'service' if spec.get('service') else 'rows'


def _build_sequence(form):
    spec = {}
    fmt = (form.get('format') or '').strip()
    if not fmt:
        raise QFBuilderError('sequence needs a format')
    spec['format'] = fmt
    reset = (form.get('reset') or 'never').strip()
    if reset and reset != 'never':
        spec['reset'] = reset
    for name in ('description', 'permission'):
        _set_if(spec, form, name, (form.get(name) or '').strip())
    for name in ('scope', 'device'):
        _set_if(spec, form, name, (form.get(name) or '').strip())
    return spec


def _build_widget(form):
    kind = (form.get('type') or 'metric').strip()
    spec = {'type': kind}
    for name in ('title', 'subtitle', 'description', 'icon', 'query',
                 'permission', 'value', 'expr', 'format', 'variant',
                 'empty'):
        _set_if(spec, form, name, (form.get(name) or '').strip())
    link = (form.get('link') or form.get('link_page') or '').strip()
    if link:
        if link.startswith(('http://', 'https://', '/')):
            _set_if(spec, form, 'url', link)
        else:
            spec['link'] = {'page': link}
    url = (form.get('url') or form.get('link_url') or '').strip()
    _set_if(spec, form, 'url', url)
    if kind == 'custom':
        custom_key = (form.get('custom_key') or form.get('widget_key')
                      or '').strip()
        _set_if(spec, form, 'key', custom_key)
    col = _optional_int(form, 'col')
    spec['col'] = col if col is not None else 4
    return spec


def _designer_element(page: dict, section: str, edit_key: str,
                      edit_index, view_key: str, list_key: str):
    """Resolve the element currently being edited for the Studio template."""
    if section == 'tabs':
        if edit_key:
            return next((tab for tab in (page.get('page') or {}).get('tabs') or []
                         if tab.get('key') == edit_key), None)
        return None
    if section == 'page_actions':
        if edit_key:
            return next((item for item in (page.get('page') or {}).get('actions') or []
                         if item.get('label') == edit_key), None)
        return None
    if section == 'views':
        if view_key and list_key and edit_index is not None:
            fields = ((page.get('views') or {}).get(view_key) or {}).get(list_key) or []
            if 0 <= edit_index < len(fields):
                return fields[edit_index]
            return None
        if view_key:
            return (page.get('views') or {}).get(view_key)
        return None
    if section in ('actions', 'queries', 'commands', 'exports'):
        return (page.get(section) or {}).get(edit_key) if edit_key else None
    if section == 'field_sets':
        return (page.get('field_sets') or {}).get(edit_key) if edit_key else None
    if section == 'widgets':
        return (page.get('widgets') or {}).get(edit_key) if edit_key else None
    if section == 'sequences':
        return (page.get('sequences') or {}).get(edit_key) if edit_key else None
    return None


@builder_bp.route('/<slug>/pages/<filename>/designer')
def page_designer(slug, filename):
    page = qf_builder.load_page(slug, filename)
    section = request.args.get('section', 'overview')
    if section == 'widget':
        section = 'widgets'
    edit_key = request.args.get('edit', '')
    view_key = request.args.get('view', '')
    list_key = request.args.get('list_key', 'fields')
    edit_index = request.args.get('index', type=int)
    if request.args.get('new'):
        if section == 'tabs':
            edit_key = ''
            current = {}
        elif section == 'views' and view_key and list_key:
            current = {}
        elif section == 'page_actions':
            edit_key = ''
            current = {}
        elif section != 'overview':
            edit_key = ''
            current = {}
    else:
        current = _designer_element(page, section, edit_key, edit_index,
                                    view_key, list_key)
    manifest = qf_builder.language_manifest()
    validation = qf_builder.validate_page_definition(slug, filename)
    global_queries, global_commands = qf_builder.global_runtime(slug)
    query_names = sorted(set(page.get('queries') or {}) | set(global_queries))
    command_names = sorted(set(page.get('commands') or {}) | set(global_commands))
    query_modes_map = {key: _query_mode(spec) for key, spec
                       in (page.get('queries') or {}).items()}
    page_names = sorted({item.get('key') for item in qf_builder.list_pages(slug)
                         if item.get('key')})
    return render_template(
        'builder/page_designer.html', project=_project(slug),
        filename=filename, page=page, section=section, edit_key=edit_key,
        edit_index=edit_index, view_key=view_key, list_key=list_key,
        current=current, current_yaml=_dump(current or {}),
        manifest=manifest, validation=validation,
        field_types=manifest['field_types'],
        view_types=manifest['view_types'],
        widget_types=manifest['widget_types'],
        widget_keys=manifest['widget_keys'],
        widget_type_keys=manifest.get('widget_type_keys') or {},
        query_modes=manifest['query_modes'],
        filter_ops=manifest['filter_ops'],
        command_operations=manifest['command_operations'],
        page_statuses=manifest['page_statuses'], query_names=query_names,
        command_names=command_names, query_modes_map=query_modes_map,
        page_names=page_names,
        query_mode=(query_modes_map.get(edit_key, 'rows')
                    if section == 'queries' else 'rows'),
        fragments=qf_builder.list_fragments(slug))


@builder_bp.route('/<slug>/pages/<filename>/designer/meta', methods=['POST'])
def page_designer_meta(slug, filename):
    try:
        meta = {key: (request.form.get(key) or '').strip()
                for key in ('key', 'name', 'description', 'icon', 'status',
                            'title', 'subtitle')}
        meta['version'] = request.form.get('version') or 1
        qf_builder.save_page_meta(slug, filename, meta)
        flash('Page metadata saved.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.page_designer', slug=slug,
                            filename=filename, section='overview'))


@builder_bp.route('/<slug>/pages/<filename>/designer/header_widgets/save',
                  methods=['POST'])
def page_designer_header_widgets(slug, filename):
    try:
        refs = _sequence(request.form.get('header_widgets_yaml'),
                         'header widgets')
        qf_builder.save_page_header_widgets(slug, filename, refs)
        flash('Header widgets saved.', 'success')
    except (QFBuilderError, yaml.YAMLError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.page_designer', slug=slug,
                            filename=filename, section='tabs'))


@builder_bp.route('/<slug>/pages/<filename>/designer/validate',
                  methods=['POST'])
def page_designer_validate(slug, filename):
    try:
        data = qf_builder.load_page(slug, filename)
        qf_builder.save_page(slug, filename, data, validate=True)
        flash('Page validates against the QF language.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.page_designer', slug=slug,
                            filename=filename, section='overview'))


@builder_bp.route('/<slug>/pages/<filename>/designer/<section>/save',
                  methods=['POST'])
def page_designer_save(slug, filename, section):
    form = request.form
    original = (form.get('original') or '').strip() or None
    try:
        if section == 'tab':
            page = qf_builder.load_page(slug, filename)
            existing = next((item for item in
                             (page.get('page') or {}).get('tabs') or []
                             if item.get('key') == original), {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_tab(form)), qf_builder.TAB_MANAGED_KEYS)
            qf_builder.save_tab(slug, filename, spec, original)
            target = ('tabs', spec.get('key'))
        elif section == 'page_action':
            page = qf_builder.load_page(slug, filename)
            existing = next((item for item in
                             (page.get('page') or {}).get('actions') or []
                             if item.get('label') == original), {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_page_action(form)),
                qf_builder.PAGE_ACTION_MANAGED_KEYS)
            qf_builder.save_page_action(slug, filename, spec, original)
            target = ('page_actions', spec.get('label'))
        elif section == 'view':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('view needs a key')
            existing = (qf_builder.load_page(slug, filename).get('views') or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_view(form)), qf_builder.VIEW_MANAGED_KEYS)
            for name in ('fields', 'columns'):
                if name not in spec and existing.get(name):
                    spec[name] = existing[name]
            qf_builder.save_view(slug, filename, key, spec, original)
            target = ('views', key)
        elif section == 'view_field':
            view_key = (form.get('view_key') or '').strip()
            if not view_key:
                raise QFBuilderError('field needs a view')
            list_key = form.get('list_key') or 'fields'
            index = _optional_int(form, 'index')
            existing = {}
            if index is not None:
                view = (qf_builder.load_page(slug, filename).get('views') or {}).get(view_key) or {}
                items = view.get(list_key) or []
                if 0 <= index < len(items):
                    existing = items[index]
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_field(form)),
                qf_builder.FIELD_MANAGED_KEYS)
            qf_builder.save_view_field(slug, filename, view_key, spec, index,
                                       list_key)
            flash('Field saved.', 'success')
            return redirect(url_for('builder.page_designer', slug=slug,
                                    filename=filename, section='views',
                                    edit=view_key))
        elif section == 'action':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('action needs a key')
            existing = (qf_builder.load_page(slug, filename).get('actions')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_action(form)),
                qf_builder.ACTION_MANAGED_KEYS)
            qf_builder.save_action(slug, filename, key, spec, original)
            target = ('actions', key)
        elif section == 'query':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('query needs a key')
            existing = (qf_builder.load_page(slug, filename).get('queries')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_query(form)),
                qf_builder.QUERY_MANAGED_KEYS)
            qf_builder.save_query(slug, filename, key, spec, original)
            target = ('queries', key)
        elif section == 'command':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('command needs a key')
            existing = (qf_builder.load_page(slug, filename).get('commands')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_command(form)),
                qf_builder.COMMAND_MANAGED_KEYS)
            qf_builder.save_command(slug, filename, key, spec, original)
            target = ('commands', key)
        elif section == 'export':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('export needs a key')
            existing = (qf_builder.load_page(slug, filename).get('exports')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_export(form)),
                qf_builder.EXPORT_MANAGED_KEYS)
            qf_builder.save_export(slug, filename, key, spec, original)
            target = ('exports', key)
        elif section == 'field_set':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('field set needs a key')
            fields = _sequence(form.get('fields_yaml'), 'field set')
            if fields is None:
                raise QFBuilderError('field set needs a list of fields')
            qf_builder.save_field_set(slug, filename, key, fields, original)
            target = ('field_sets', key)
        elif section == 'sequence':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('sequence needs a key')
            existing = (qf_builder.load_page(slug, filename).get('sequences')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_sequence(form)),
                qf_builder.SEQUENCE_KEYS)
            qf_builder.save_sequence(slug, filename, key, spec, original)
            target = ('sequences', key)
        elif section == 'widget':
            key = (form.get('key') or original or '').strip()
            if not key:
                raise QFBuilderError('widget needs a key')
            existing = (qf_builder.load_page(slug, filename).get('widgets')
                        or {}).get(original or key, {})
            spec = _preserve_unknown(
                existing, _element(form, lambda: _build_widget(form)),
                qf_builder.WIDGET_MANAGED_KEYS)
            if spec.get('type') == 'custom' and not spec.get('key') \
                    and isinstance(existing, dict) and existing.get('key'):
                spec['key'] = existing['key']
            qf_builder.save_widget(slug, filename, spec, original, key=key)
            target = ('widgets', key)
        else:
            raise QFBuilderError(f'unknown designer section {section!r}')
        flash('Saved.', 'success')
        flash_key, flash_value = target
        return redirect(url_for('builder.page_designer', slug=slug,
                                filename=filename, section=flash_key,
                                edit=flash_value))
    except (QFBuilderError, yaml.YAMLError) as exc:
        flash(str(exc), 'error')
        error_section = ('widgets' if section == 'widget'
                         else 'sequences' if section == 'sequence'
                         else section)
        return redirect(url_for('builder.page_designer', slug=slug,
                                filename=filename, section=error_section,
                                edit=original or ''))


@builder_bp.route('/<slug>/pages/<filename>/designer/<section>/delete',
                  methods=['POST'])
def page_designer_delete(slug, filename, section):
    form = request.form
    key = form.get('key') or ''
    index = _optional_int(form, 'index')
    view_key = form.get('view_key') or ''
    list_key = form.get('list_key') or 'fields'
    try:
        if section == 'tab':
            qf_builder.delete_tab(slug, filename, key)
        elif section == 'page_action':
            qf_builder.delete_page_action(slug, filename, key)
        elif section == 'view':
            qf_builder.delete_view(slug, filename, key)
        elif section == 'view_field':
            qf_builder.delete_view_field(slug, filename, view_key, index,
                                         list_key)
        elif section == 'action':
            qf_builder.delete_action(slug, filename, key)
        elif section == 'query':
            qf_builder.delete_query(slug, filename, key)
        elif section == 'command':
            qf_builder.delete_command(slug, filename, key)
        elif section == 'export':
            qf_builder.delete_export(slug, filename, key)
        elif section == 'field_set':
            qf_builder.delete_field_set(slug, filename, key)
        elif section == 'sequence':
            qf_builder.delete_sequence(slug, filename, key)
        elif section == 'widget':
            qf_builder.delete_widget(slug, filename, key)
        else:
            raise QFBuilderError(f'unknown designer section {section!r}')
        flash('Deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    redirect_section = 'views' if section == 'view_field' else section
    if section == 'widget':
        redirect_section = 'widgets'
    elif section == 'sequence':
        redirect_section = 'sequences'
    return redirect(url_for('builder.page_designer', slug=slug,
                            filename=filename, section=redirect_section,
                            edit=view_key if section == 'view_field' else ''))


# ---------------------------------------------------------------------------
# Fragments (_*.yaml) and language manifest
# ---------------------------------------------------------------------------

@builder_bp.route('/<slug>/fragments')
def fragments(slug):
    return render_template('builder/fragments.html', project=_project(slug),
                           fragments=qf_builder.list_fragments(slug))


@builder_bp.route('/<slug>/fragments/new', methods=['POST'])
def fragment_new(slug):
    filename = (request.form.get('filename') or '').strip()
    if not filename.startswith('_'):
        filename = f'_{filename or "shared"}'
    if not filename.endswith(('.yaml', '.yml')):
        filename += '.yaml'
    try:
        qf_builder.save_fragment(slug, filename,
                                 {'definitions': {}, 'queries': {},
                                  'commands': {}})
        flash('Fragment created.', 'success')
        return redirect(url_for('builder.fragment_edit', slug=slug,
                                filename=filename))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.fragments', slug=slug))


@builder_bp.route('/<slug>/fragments/<filename>', methods=['GET', 'POST'])
def fragment_edit(slug, filename):
    if request.method == 'POST':
        try:
            text = request.form.get('fragment', '')
            data = _load(text, {})
            qf_builder.save_fragment(slug, filename, data)
            flash('Fragment saved.', 'success')
            return redirect(url_for('builder.fragment_edit', slug=slug,
                                    filename=filename))
        except Exception as exc:
            flash(str(exc), 'error')
            return render_template('builder/fragment_edit.html',
                                   project=_project(slug), filename=filename,
                                   fragment_text=request.form.get('fragment', ''))
    data = qf_builder.load_fragment(slug, filename)
    return render_template('builder/fragment_edit.html', project=_project(slug),
                           filename=filename, fragment_text=_dump(data))


@builder_bp.route('/<slug>/fragments/<filename>/delete', methods=['POST'])
def fragment_delete(slug, filename):
    try:
        qf_builder.delete_fragment(slug, filename)
        flash('Fragment deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.fragments', slug=slug))


@builder_bp.route('/language')
def language():
    return render_template('builder/language.html',
                           manifest=qf_builder.language_manifest())


# ---------------------------------------------------------------------------
# Declarative services
# ---------------------------------------------------------------------------

def _service_entry(form):
    if _flag(form, 'yaml_mode'):
        entry = _mapping(form.get('entry_yaml'), 'service YAML', {})
        if not entry:
            raise QFBuilderError('YAML mode needs a service definition')
        return entry
    kind = form.get('kind') or 'query'
    provider = form.get('provider') or 'qf'
    entry = {'kind': kind, 'provider': provider}
    for name in ('description', 'permission', 'service', 'service_name'):
        _set_if(entry, form, name, (form.get(name) or '').strip())
    if _flag(form, 'db_guard_off'):
        entry['db_guard'] = False
    if provider == 'qf':
        spec = _mapping(form.get('spec_yaml'), 'service spec', {})
        if not spec:
            raise QFBuilderError('a declarative service needs a spec mapping')
        entry['spec'] = spec
    if (form.get('result_yaml') or '').strip():
        entry['result'] = _mapping(form.get('result_yaml'), 'service result')
    if (form.get('contract_yaml') or '').strip():
        entry['contract'] = _mapping(form.get('contract_yaml'),
                                     'connector contract')
    return entry


def _service_env(slug):
    project = qf_builder._project_path(slug)
    manifest = qf_builder.load_manifest(slug)
    names = {'core': 'core_platform', 'healthcare': 'healthcare'}
    packs = ','.join(sorted(names.get(name, name)
                            for name in (manifest.get('packs') or {'core': {}})))
    env = os.environ.copy()
    env.update({
        'QF_APP_DIR': str(project),
        'QF_DB_DIR': str(project / 'qf' / 'db'),
        'QF_DB_MANIFEST': str(project / 'qf' / 'db' / 'manifest.yaml'),
        'QF_PAGES_DIR': str(project / 'pages'),
        'QF_SERVICES_DIR': str(project / 'qf' / 'services'),
        'QF_PACKS': packs,
        'QF_AUTO_MIGRATE': '0',
        'DATABASE_URL': f'sqlite:///{project / "app.db"}',
    })
    return env


@builder_bp.route('/<slug>/services')
def services(slug):
    project = _project(slug)
    lock_path = (qf_builder._project_path(slug) / 'qf' /
                 'services.lock.yaml')
    lock = _load(lock_path.read_text(encoding='utf-8'), {}) \
        if lock_path.is_file() else {}
    from hms.services.qf_bend import law_for, status as bend_status
    services = qf_builder.list_services(slug)
    return render_template('builder/services.html', project=project,
                           services=services,
                           validation=qf_builder.validate_project(slug),
                           lock=lock or {},
                           bend=bend_status(),
                           laws={name: law_for(name) for name, entry in services.items()
                                 if entry.get('provider', 'qf') == 'qf'
                                 and entry.get('kind') in ('command', 'both')})


@builder_bp.route('/<slug>/services/build', methods=['POST'])
def services_build(slug):
    try:
        lock = qf_builder.build_services(slug)
        if lock['errors']:
            flash(f'Built with {len(lock["errors"])} issue(s).', 'error')
        else:
            flash(f'Built {lock["service_count"]} services.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.services', slug=slug))


@builder_bp.route('/<slug>/services/new', methods=['GET', 'POST'])
def service_new(slug):
    return service_edit(slug, '', new=True)


@builder_bp.route('/<slug>/services/<path:name>', methods=['GET', 'POST'])
def service_edit(slug, name, new=False):
    project = _project(slug)
    if request.method == 'POST' and request.form.get('save'):
        try:
            new_name = (request.form.get('name') or name or '').strip()
            entry = _service_entry(request.form)
            qf_builder.save_service(slug, new_name, entry, name or None)
            flash('Service saved.', 'success')
            return redirect(url_for('builder.service_edit', slug=slug,
                                    name=new_name))
        except QFBuilderError as exc:
            flash(str(exc), 'error')
    entry = {} if new or not name else qf_builder.load_service(slug, name)
    if entry is None:
        abort(404)
    entry = {key: value for key, value in entry.items() if key != '_source'}
    run_result = None
    run_error = None
    if request.method == 'POST' and request.form.get('run'):
        try:
            params = _load(request.form.get('params_json') or '{}', {})
            if not isinstance(params, dict):
                raise QFBuilderError('params must be a JSON object')
            if not (qf_builder._project_path(slug) / 'app.db').is_file():
                raise QFBuilderError('Apply the project schema before running.')
            command = [sys.executable,
                       str(qf_builder.ROOT / 'scripts' / 'run_qf_service.py'),
                       '--project', str(qf_builder._project_path(slug)),
                       '--name', name, '--params', json.dumps(params)]
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=60, env=_service_env(slug))
            payload = json.loads(result.stdout or '{}')
            if result.returncode == 0 and payload.get('ok'):
                run_result = payload.get('result')
            else:
                run_error = payload.get('error') or result.stderr or \
                    'service failed'
        except Exception as exc:
            run_error = str(exc)
    return render_template('builder/service_edit.html', project=project,
                           name=name, entry=entry,
                           entry_yaml=_dump(entry),
                           spec_text=_dump(entry.get('spec') or {}),
                           result_text=_dump(entry.get('result') or {}),
                           contract_text=_dump(entry.get('contract') or {}),
                           run_result=run_result, run_error=run_error)


@builder_bp.route('/<slug>/services/<path:name>/delete', methods=['POST'])
def service_delete(slug, name):
    try:
        qf_builder.delete_service(slug, name)
        flash('Service deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.services', slug=slug))


@builder_bp.route('/<slug>/migrations')
def migrations(slug):
    return render_template('builder/migrations.html', project=_project(slug),
                           migrations=qf_builder.list_migrations(slug),
                           status=safe_status(slug),
                           diff=safe_diff(slug))


def safe_status(slug):
    try:
        return qf_builder.migration_status(slug)
    except Exception as exc:
        return {'error': str(exc)}


def safe_diff(slug):
    try:
        return qf_builder.schema_diff(slug)
    except Exception as exc:
        return {'error': str(exc)}


@builder_bp.route('/<slug>/migrations/new', methods=['POST'])
def migration_new(slug):
    try:
        result = qf_builder.create_migration(slug,
                                             request.form.get('name', ''))
        flash('Migration created.', 'success')
        return redirect(url_for('builder.migration_edit', slug=slug,
                                filename=result['filename']))
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.migrations', slug=slug))


@builder_bp.route('/<slug>/migrations/<filename>', methods=['GET', 'POST'])
def migration_edit(slug, filename):
    if request.method == 'POST':
        try:
            text = request.form.get('migration', '')
            data = _load(text, {})
            qf_builder.save_migration(slug, filename, data)
            flash('Migration saved.', 'success')
            return redirect(url_for('builder.migration_edit', slug=slug,
                                    filename=filename))
        except Exception as exc:
            flash(str(exc), 'error')
            return render_template('builder/migration_edit.html',
                                   project=_project(slug), filename=filename,
                                   migration_text=request.form.get('migration', ''),
                                   status=safe_status(slug), diff=safe_diff(slug))
    data = qf_builder.load_migration(slug, filename)
    return render_template('builder/migration_edit.html', project=_project(slug),
                           filename=filename, migration_text=_dump(data),
                           status=safe_status(slug), diff=safe_diff(slug))


@builder_bp.route('/<slug>/migrations/<filename>/delete', methods=['POST'])
def migration_delete(slug, filename):
    try:
        qf_builder.delete_migration(slug, filename)
        flash('Migration deleted.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.migrations', slug=slug))


@builder_bp.route('/<slug>/migrations/baseline', methods=['POST'])
def migration_baseline(slug):
    try:
        qf_builder.generate_baseline_migration(slug)
        flash('Baseline migration generated.', 'success')
    except QFBuilderError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.migrations', slug=slug))


@builder_bp.route('/<slug>/migrations/apply', methods=['POST'])
def migration_apply(slug):
    try:
        result = qf_builder.apply_schema(
            slug, allow_destructive=bool(request.form.get('destructive')))
        if result.get('ok'):
            flash('Schema and migrations applied.', 'success')
        else:
            details = result.get('errors') or result.get('diff') or \
                (result.get('migrations') or {}).get('failed') or 'see validation'
            if isinstance(details, (list, dict)):
                details = json.dumps(details, default=str)
            flash('Validation failed; schema not applied: ' +
                  str(details)[:600], 'error')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.migrations', slug=slug))


@builder_bp.route('/<slug>/validate')
def validate(slug):
    result = qf_builder.validate_project(slug)
    return render_template('builder/validate.html', project=_project(slug),
                           validation=result)


@builder_bp.route('/<slug>/data/<table>')
def data_table(slug, table):
    try:
        result = qf_builder.list_rows(
            slug, table, limit=int(request.args.get('limit', 50)),
            offset=int(request.args.get('offset', 0)))
    except Exception as exc:
        result = {'table': table, 'columns': [], 'rows': [], 'total': 0,
                  'error': str(exc)}
    return render_template('builder/data.html', project=_project(slug),
                           table=table, result=result)


@builder_bp.route('/<slug>/data/<table>/insert', methods=['POST'])
def data_insert(slug, table):
    try:
        qf_builder.insert_row(slug, table, dict(request.form))
        flash('Row inserted.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.data_table', slug=slug, table=table))


@builder_bp.route('/<slug>/data/<table>/<int:row_id>/update', methods=['POST'])
def data_update(slug, table, row_id):
    try:
        qf_builder.update_row(slug, table, row_id, dict(request.form))
        flash('Row updated.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.data_table', slug=slug, table=table))


@builder_bp.route('/<slug>/data/<table>/<int:row_id>/delete', methods=['POST'])
def data_delete(slug, table, row_id):
    try:
        qf_builder.delete_row(slug, table, row_id)
        flash('Row deleted.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.data_table', slug=slug, table=table))


@builder_bp.route('/api/<slug>/validate')
def api_validate(slug):
    return jsonify(qf_builder.validate_project(slug))


@builder_bp.route('/api/<slug>/diff')
def api_diff(slug):
    return jsonify(safe_diff(slug))


# ---------------------------------------------------------------------------
# Pack management (installable module packs)
# ---------------------------------------------------------------------------

def _pack_signing_key():
    return os.environ.get('QF_PACK_SIGNING_KEY')


@builder_bp.route('/<slug>/packs')
def packs(slug):
    from hms.services import qf_packs
    root = qf_builder.project_dir(slug)
    try:
        rows = qf_packs.list_installed_packs(root)
        lock = qf_packs.read_lockfile(root)
    except Exception as exc:
        rows = []
        lock = {'packs': {}, 'error': str(exc)}
    return render_template('builder/packs.html', project=_project(slug),
                           packs=rows, lock=lock)


@builder_bp.route('/<slug>/packs/validate', methods=['POST'])
def pack_validate(slug):
    from hms.services import qf_packs
    source = (request.form.get('source') or '').strip()
    if not source:
        flash('Pack source is required.', 'error')
        return redirect(url_for('builder.packs', slug=slug))
    try:
        result = qf_packs.validate_pack(source, signing_key=_pack_signing_key())
        if result.get('ok'):
            flash(f"Pack {result.get('name')} {result.get('version')} is valid.", 'success')
        else:
            flash('Pack validation failed: ' + '; '.join(result.get('errors') or ['unknown error']), 'error')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/install', methods=['POST'])
def pack_install(slug):
    from hms.services import qf_packs
    source = (request.form.get('source') or '').strip()
    force = bool(request.form.get('force'))
    if not source:
        flash('Pack source is required.', 'error')
        return redirect(url_for('builder.packs', slug=slug))
    try:
        result = qf_packs.install_pack(
            source, root=qf_builder.project_dir(slug),
            signing_key=_pack_signing_key(), force=force)
        flash(f"Installed {result.get('name')} {result.get('version')}.", 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/upgrade', methods=['POST'])
def pack_upgrade(slug):
    from hms.services import qf_packs
    source = (request.form.get('source') or '').strip()
    if not source:
        flash('Pack source is required.', 'error')
        return redirect(url_for('builder.packs', slug=slug))
    try:
        result = qf_packs.upgrade_pack(
            source, root=qf_builder.project_dir(slug),
            signing_key=_pack_signing_key())
        flash(f"Upgraded {result.get('name')} to {result.get('version')}.", 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/import', methods=['POST'])
def pack_import(slug):
    from hms.services import qf_packs
    upload = request.files.get('archive')
    source = (request.form.get('source') or '').strip()
    if upload and upload.filename:
        filename = os.path.basename(upload.filename)
        if not re.fullmatch(r'[A-Za-z0-9._-]+', filename):
            flash('Invalid archive filename.', 'error')
            return redirect(url_for('builder.packs', slug=slug))
        tmp = Path(tempfile.mkdtemp(prefix='qf-pack-import-'))
        archive_path = tmp / filename
        upload.save(archive_path)
        try:
            result = qf_packs.install_pack(
                archive_path, root=qf_builder.project_dir(slug),
                signing_key=_pack_signing_key(), force=bool(request.form.get('force')))
            flash(f"Imported {result.get('name')} {result.get('version')}.", 'success')
        except Exception as exc:
            flash(str(exc), 'error')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return redirect(url_for('builder.packs', slug=slug))
    if source:
        try:
            result = qf_packs.install_pack(
                source, root=qf_builder.project_dir(slug),
                signing_key=_pack_signing_key(), force=bool(request.form.get('force')))
            flash(f"Imported {result.get('name')} {result.get('version')}.", 'success')
        except Exception as exc:
            flash(str(exc), 'error')
        return redirect(url_for('builder.packs', slug=slug))
    flash('Upload an archive or provide a source.', 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/<name>/uninstall', methods=['POST'])
def pack_uninstall(slug, name):
    from hms.services import qf_packs
    keep_data = bool(request.form.get('keep_data'))
    drop_data = bool(request.form.get('drop_data'))
    try:
        qf_packs.uninstall_pack(qf_builder.project_dir(slug), name,
                                keep_data=keep_data, drop_data=drop_data)
        flash(f'Pack {name} removed.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/<name>/disable', methods=['POST'])
def pack_disable(slug, name):
    from hms.services import qf_packs
    keep_data = not bool(request.form.get('drop_data'))
    try:
        qf_packs.disable_pack(qf_builder.project_dir(slug), name, keep_data=keep_data)
        flash(f'Pack {name} disabled.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/<name>/enable', methods=['POST'])
def pack_enable(slug, name):
    from hms.services import qf_packs
    try:
        qf_packs.enable_pack(qf_builder.project_dir(slug), name, signing_key=_pack_signing_key())
        flash(f'Pack {name} enabled.', 'success')
    except Exception as exc:
        flash(str(exc), 'error')
    return redirect(url_for('builder.packs', slug=slug))


@builder_bp.route('/<slug>/packs/<name>/export')
def pack_export(slug, name):
    from hms.services import qf_packs
    root = qf_builder.project_dir(slug)
    pack_dir = root / 'packs' / name
    if not pack_dir.exists():
        flash(f'Pack {name} not found.', 'error')
        return redirect(url_for('builder.packs', slug=slug))
    tmp = Path(tempfile.mkdtemp(prefix='qf-pack-export-'))
    archive = tmp / f'{name}.zip'
    try:
        qf_packs.export_pack(pack_dir, out=archive, fmt='zip', signing_key=_pack_signing_key())
        return send_file(archive, as_attachment=True, download_name=archive.name)
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        flash(str(exc), 'error')
        return redirect(url_for('builder.packs', slug=slug))
