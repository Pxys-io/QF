"""Metadata-driven global and full-text search for Qrokflow.

Search declarations live in Qrokflow page (or shared runtime) YAML::

    search:
      model: Patient
      fields: [first_name, last_name, patient_number]
      title: {expr: "record.first_name + ' ' + record.last_name"}
      subtitle: patient_number
      page: patient.workspace
      params: {patient_id: id}
      permission: view_patients
      tenant_scope: department_id     # optional; validated against the model

The runtime indexes rows into ``qf_search_index`` (QF schema table) and, on
SQLite, a companion FTS5 virtual table ``qf_search_fts``. Other dialects use a
portable LIKE fallback and PostgreSQL can use a tsvector adapter. Index sync is
driven by SQLAlchemy session flush hooks, so QF commands, declarative steps,
service connectors, seeders and direct ORM writes are indexed/de-indexed in the
same transaction. Permission and tenant filtering are evaluated at query time
from the *current* definitions, fail-closed.

Public contract::

    load_definitions()                    -> {entity: normalized spec}
    validate_search_document(doc)         -> list[str] errors
    sync_session(session)                 -> flush hook
    search(params, context)               -> grouped/faceted search result
    suggest(params, context)              -> autocomplete suggestions
    reindex_all()                         -> rebuild every registered entity
    status()                              -> index/definition counts
    health()                              -> adapter + index health report
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime, time
from pathlib import Path
from urllib.parse import quote, urlencode

import yaml
from markupsafe import Markup, escape
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from hms.extensions import db

LOGGER = logging.getLogger(__name__)
_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)

INDEX_TABLE = 'qf_search_index'
FTS_TABLE = 'qf_search_fts'
FTS_PREFIX = 'qf_search_fts'
MAX_TERM_LENGTH = 200
MAX_TERM_TOKENS = 12
MAX_PAGE_SIZE = 50
MAX_PAGE_NUMBER = 1000
DEFAULT_PAGE_SIZE = 10
DEFAULT_SUGGEST_LIMIT = 8
MAX_SUGGEST_LIMIT = 20

_DEFINITION_CACHE: dict = {'signature': None, 'definitions': {}}
_HOOKS_INSTALLED = False
_RESOLVER_NAMES = ('department_id', 'facility_id', 'clinic_id',
                   'organization_id', 'tenant_id')


class SearchError(Exception):
    """A search declaration, adapter or query is invalid."""


# ---------------------------------------------------------------------------
# Definitions
# ---------------------------------------------------------------------------

def _model_for(name):
    from hms.services.qf_models import get_model
    return get_model(name) if name else None


def _path_value(value, dotted):
    if not dotted:
        return value
    current = value
    for part in str(dotted).split('.'):
        if current is None:
            return None
        if isinstance(current, dict):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
    return current


def _has_model_path(model, dotted):
    if model is None or not dotted:
        return True
    first = str(dotted).split('.')[0]
    return hasattr(model, first)


def _as_field_list(fields):
    if isinstance(fields, str):
        fields = [part.strip() for part in fields.split(',') if part.strip()]
    if not isinstance(fields, list):
        return None
    cleaned = []
    for item in fields:
        if isinstance(item, dict):
            item = item.get('field') or item.get('name')
        if not isinstance(item, str) or not item.strip():
            return None
        cleaned.append(item.strip())
    return cleaned


def _permission_spec(raw):
    permission = raw.get('permission')
    if permission in (None, '', []):
        permission = raw.get('permissions')
    if permission in (None, '', []):
        all_permissions = raw.get('all_permissions')
        if all_permissions:
            permission = {'all': all_permissions}
    return permission


def _permission_names(permission):
    if isinstance(permission, str):
        name = permission.strip()
        return [name] if name else []
    if isinstance(permission, list):
        names = []
        for item in permission:
            if not isinstance(item, str) or not item.strip():
                return []
            names.append(item.strip())
        return names
    if isinstance(permission, dict):
        if 'any' in permission or 'all' in permission:
            value = permission.get('any') if 'any' in permission else permission.get('all')
            return _permission_names(value)
        return [str(key).strip() for key, enabled in permission.items()
                if enabled and str(key).strip()]
    return []


def _validate_permission_shape(permission):
    if permission in (None, '', []):
        return 'search definition requires a permission'
    if isinstance(permission, str):
        return None if permission.strip() else \
            'search permission must be a non-empty name'
    if isinstance(permission, list):
        if not permission or not all(
                isinstance(x, str) and x.strip() for x in permission):
            return 'search permission list must contain permission names'
        return None
    if isinstance(permission, dict):
        if not _permission_names(permission):
            return 'search permission mapping must contain permission names'
        return None
    return 'search permission must be a string, list or mapping'


def _normalize_search_spec(raw, default_entity=None, doc_key=None):
    if not isinstance(raw, dict):
        raise SearchError('search definition must be a mapping')
    model_name = raw.get('model')
    if not isinstance(model_name, str) or not model_name.strip():
        raise SearchError('search definition requires a model')
    model_name = model_name.strip()
    # The pack that owns the model may not be loaded in a core-only probe
    # (QF_PACKS=''), so model-dependent checks are deferred until runtime
    # definition loading where unknown models are skipped fail-closed.
    model = _model_for(model_name)

    entity = raw.get('entity') or raw.get('key') or default_entity or model_name
    entity = str(entity).strip()
    if not entity or len(entity) > 120 or not re.fullmatch(r'[A-Za-z0-9_.:-]+', entity):
        raise SearchError(f'invalid search entity {entity!r}')

    fields = _as_field_list(raw.get('fields'))
    if not fields:
        raise SearchError(f'{entity}: search fields must be a non-empty list')
    for field_name in fields:
        if model is not None and not _has_model_path(model, field_name):
            raise SearchError(f'{entity}: unknown search field {field_name!r}')

    title = raw.get('title')
    if title in (None, '', []):
        title = fields[0]
    subtitle = raw.get('subtitle')
    for label, value in (('title', title), ('subtitle', subtitle)):
        if value in (None, ''):
            continue
        if isinstance(value, str):
            if model is not None and not _has_model_path(model, value):
                raise SearchError(f'{entity}: unknown {label} field {value!r}')
        elif isinstance(value, list):
            for item in value:
                if not isinstance(item, str):
                    raise SearchError(f'{entity}: invalid {label} field {item!r}')
                if model is not None and not _has_model_path(model, item):
                    raise SearchError(f'{entity}: invalid {label} field {item!r}')
        elif isinstance(value, dict):
            if not any(key in value for key in ('field', 'expr')):
                raise SearchError(f'{entity}: {label} mapping needs field or expr')
            if (model is not None and 'field' in value
                    and not _has_model_path(model, value['field'])):
                raise SearchError(f'{entity}: unknown {label} field {value["field"]!r}')
        else:
            raise SearchError(f'{entity}: invalid {label} value')

    url = raw.get('url')
    if url is not None and not isinstance(url, str):
        raise SearchError(f'{entity}: url must be a string')
    page = raw.get('page') or raw.get('target_page') or raw.get('page_key')
    if page is not None and not isinstance(page, str):
        raise SearchError(f'{entity}: page must be a string')
    if not url and not page:
        page = doc_key or None
    if not url and not page:
        raise SearchError(f'{entity}: search definition needs page or url')
    tab = raw.get('tab')
    if tab is not None and not isinstance(tab, str):
        raise SearchError(f'{entity}: tab must be a string')
    params = raw.get('params')
    if params is not None and not isinstance(params, dict):
        raise SearchError(f'{entity}: params must be a mapping')
    if page and params is None:
        params = {'id': 'id'}

    permission = _permission_spec(raw)
    permission_error = _validate_permission_shape(permission)
    if permission_error:
        raise SearchError(f'{entity}: {permission_error}')

    tenant_scope = raw.get('tenant_scope')
    tenant_field = None
    tenant_actor_field = None
    if tenant_scope:
        if isinstance(tenant_scope, dict):
            tenant_field = tenant_scope.get('field')
            tenant_actor_field = (tenant_scope.get('actor_field')
                                  or tenant_scope.get('user_field'))
        elif isinstance(tenant_scope, str):
            tenant_field = tenant_scope
        else:
            raise SearchError(f'{entity}: tenant_scope must be a field name or mapping')
        if not isinstance(tenant_field, str) or not tenant_field.strip():
            raise SearchError(f'{entity}: tenant_scope needs a field')
        if model is not None and not _has_model_path(model, tenant_field):
            raise SearchError(
                f'{entity}: unknown tenant_scope field {tenant_field!r}')
    if tenant_actor_field is not None and not isinstance(tenant_actor_field, str):
        raise SearchError(f'{entity}: tenant_scope actor_field must be a string')

    active_field = raw.get('active_field')
    if active_field is not None:
        if not isinstance(active_field, str):
            raise SearchError(f'{entity}: unknown active_field {active_field!r}')
        if model is not None and not _has_model_path(model, active_field):
            raise SearchError(f'{entity}: unknown active_field {active_field!r}')

    label = raw.get('label') or raw.get('group') or entity.replace('.', ' ').replace('_', ' ').title()
    include_inactive = bool(raw.get('include_inactive', False))

    return {
        'entity': entity,
        'model': model_name,
        'table': getattr(model, '__tablename__', None),
        'label': str(label),
        'fields': fields,
        'title': title,
        'subtitle': subtitle,
        'url': url,
        'page': page,
        'tab': tab,
        'params': dict(params or {}),
        'permission': permission,
        'tenant_field': tenant_field,
        'tenant_actor_field': tenant_actor_field,
        'active_field': active_field,
        'include_inactive': include_inactive,
        'source': raw.get('_source') or doc_key,
    }


def _document_search_specs(doc, doc_key=None):
    """Return raw (entity_hint, raw_spec) pairs declared by one YAML doc."""
    block = doc.get('search')
    if block is None:
        return []
    pairs = []
    single_keys = {'model', 'fields', 'entity', 'permission', 'page', 'url',
                   'title', 'subtitle', 'tenant_scope', 'label'}
    if isinstance(block, list):
        for index, raw in enumerate(block):
            if not isinstance(raw, dict):
                raise SearchError(f'search[{index}] must be a mapping')
            pairs.append((raw.get('entity') or raw.get('key') or doc_key,
                          raw))
    elif isinstance(block, dict):
        if single_keys & set(block):
            pairs.append((block.get('entity') or block.get('key') or doc_key,
                          block))
        else:
            for name, raw in block.items():
                if not isinstance(raw, dict):
                    raise SearchError(f'search.{name} must be a mapping')
                pairs.append((raw.get('entity') or raw.get('key') or name, raw))
    else:
        raise SearchError('search metadata must be a mapping or list')
    return pairs


def _page_files():
    from hms.services.pages import PAGE_DIRS
    files = []
    for directory in PAGE_DIRS:
        path = Path(directory)
        if not path.is_dir():
            continue
        files.extend(sorted(p for p in path.iterdir()
                            if p.suffix in ('.yaml', '.yml')
                            and p.is_file()))
    return files


def _definitions_signature(files):
    signature = []
    for path in files:
        try:
            stat = path.stat()
            signature.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            signature.append((str(path), 0, 0))
    return tuple(signature)


def _read_document(path):
    with path.open(encoding='utf-8') as handle:
        return yaml.load(handle, Loader=_YAML_LOADER) or {}


def validate_search_document(doc, doc_key=None):
    """Return every declaration error in a page/runtime document."""
    errors = []
    try:
        pairs = _document_search_specs(doc, doc_key or doc.get('key'))
    except SearchError as exc:
        return [str(exc)]
    seen = set()
    for hint, raw in pairs:
        try:
            spec = _normalize_search_spec(raw, default_entity=hint,
                                          doc_key=doc_key or doc.get('key'))
            if spec['entity'] in seen:
                errors.append(f"duplicate search entity {spec['entity']!r}")
            seen.add(spec['entity'])
        except SearchError as exc:
            errors.append(str(exc))
    return errors


def load_definitions():
    """Load current normalized search definitions from QF page definitions."""
    files = _page_files()
    signature = _definitions_signature(files)
    if _DEFINITION_CACHE['signature'] == signature:
        return dict(_DEFINITION_CACHE['definitions'])
    definitions = {}
    for path in files:
        try:
            doc = _read_document(path)
        except Exception:
            LOGGER.exception('Unable to read search declarations from %s', path)
            continue
        if not isinstance(doc, dict):
            continue
        doc_key = doc.get('key') or path.stem
        try:
            pairs = _document_search_specs(doc, doc_key)
        except SearchError as exc:
            LOGGER.warning('Invalid search metadata in %s: %s', path, exc)
            continue
        for hint, raw in pairs:
            try:
                spec = _normalize_search_spec(raw, default_entity=hint,
                                              doc_key=doc_key)
            except SearchError as exc:
                LOGGER.warning('Skipping invalid search declaration in %s: %s',
                               path, exc)
                continue
            if _model_for(spec['model']) is None:
                LOGGER.warning(
                    'Skipping search declaration %s: model %s is not loaded',
                    spec['entity'], spec['model'])
                continue
            spec['source'] = spec.get('source') or path.name
            if spec['entity'] in definitions:
                LOGGER.warning('Duplicate search entity %s ignored in %s',
                               spec['entity'], path)
                continue
            definitions[spec['entity']] = spec
    _DEFINITION_CACHE['signature'] = signature
    _DEFINITION_CACHE['definitions'] = definitions
    return dict(definitions)


def clear_definition_cache():
    _DEFINITION_CACHE['signature'] = None
    _DEFINITION_CACHE['definitions'] = {}


# ---------------------------------------------------------------------------
# Search adapters
# ---------------------------------------------------------------------------

def _fts_query(term):
    """Turn arbitrary user text into a safe FTS5 MATCH expression."""
    tokens = re.findall(r'[\w]+', str(term or ''), flags=re.UNICODE)
    tokens = [token[:60] for token in tokens if token][:MAX_TERM_TOKENS]
    return ' '.join('"' + token.replace('"', '""') + '"*' for token in tokens)


def _like_escape(term):
    return (str(term or '').replace('\\', '\\\\')
            .replace('%', '\\%').replace('_', '\\_'))


class SearchAdapter:
    """Portable LIKE adapter used when FTS5/tsvector is unavailable."""

    name = 'like'
    dialect = 'generic'

    def ensure(self, connection):
        return None

    def index(self, connection, row_id, entity, record_id, title,
              subtitle, body):
        return None

    def delete(self, connection, row_id):
        return None

    def clear_entity(self, connection, entity):
        return None

    def clear_all(self, connection):
        return None

    def supports_fts(self):
        return False

    def _score_row(self, row, tokens):
        title = str(row.get('title') or '').lower()
        subtitle = str(row.get('subtitle') or '').lower()
        score = 0.0
        for token in tokens:
            token = token.lower()
            if token in title:
                score += 10.0
            if token in subtitle:
                score += 4.0
        return score

    def _like_conditions(self, alias, tokens):
        clauses = []
        params = {}
        for index, token in enumerate(tokens):
            key = f'like_{index}'
            params[key] = f'%{_like_escape(token.lower())}%'
            if alias:
                prefix = f'{alias}.'
            else:
                prefix = ''
            clauses.append(
                f"(LOWER(COALESCE({prefix}title,'')) LIKE :{key} ESCAPE '\\' "
                f"OR LOWER(COALESCE({prefix}subtitle,'')) LIKE :{key} ESCAPE '\\' "
                f"OR LOWER(COALESCE({prefix}body,'')) LIKE :{key} ESCAPE '\\')")
        return clauses, params

    def search(self, connection, term, condition_sql, condition_params,
               limit, offset):
        tokens = re.findall(r'[\w]+', str(term or ''), flags=re.UNICODE)
        tokens = [token[:60] for token in tokens if token][:MAX_TERM_TOKENS]
        if not tokens:
            return [], 0
        like_clauses, like_params = self._like_conditions('m', tokens)
        params = {**condition_params, **like_params}
        where = ' AND '.join(['(' + ' OR '.join(like_clauses) + ')']
                             + ([f'({condition_sql})'] if condition_sql else []))
        total = connection.execute(
            text(f'SELECT COUNT(*) FROM {INDEX_TABLE} m WHERE {where}'),
            params).scalar() or 0
        rows = connection.execute(text(
            f'SELECT m.* FROM {INDEX_TABLE} m WHERE {where} '
            f'ORDER BY m.updated_at DESC, m.id DESC LIMIT :_limit OFFSET :_offset'),
            {**params, '_limit': limit, '_offset': offset}).mappings().all()
        results = []
        lowered = term.lower()
        for row in rows:
            row = dict(row)
            body = str(row.get('body') or '')
            snippet = self._snippet(body or row.get('title') or '', tokens)
            results.append({
                **row,
                'raw_rank': -self._score_row(row, tokens),
                'snippet_raw': snippet,
                'highlighted': lowered in body.lower(),
            })
        return results, int(total)

    def count_by_entity(self, connection, term, condition_sql,
                        condition_params):
        tokens = re.findall(r'[\w]+', str(term or ''), flags=re.UNICODE)
        tokens = [token[:60] for token in tokens if token][:MAX_TERM_TOKENS]
        if not tokens:
            return {}
        like_clauses, like_params = self._like_conditions('m', tokens)
        params = {**condition_params, **like_params}
        where = ' AND '.join(['(' + ' OR '.join(like_clauses) + ')']
                             + ([f'({condition_sql})'] if condition_sql else []))
        rows = connection.execute(text(
            f'SELECT m.entity, COUNT(*) AS count FROM {INDEX_TABLE} m '
            f'WHERE {where} GROUP BY m.entity'), params).all()
        return {row[0]: int(row[1]) for row in rows}

    @staticmethod
    def _snippet(text_value, tokens, radius=60):
        value = str(text_value or '').strip()
        if not value:
            return ''
        lowered = value.lower()
        for token in tokens:
            index = lowered.find(token.lower())
            if index >= 0:
                start = max(index - radius, 0)
                end = min(index + len(token) + radius, len(value))
                prefix = ('…' if start > 0 else '')
                suffix = ('…' if end < len(value) else '')
                return (prefix + value[start:index] + '\x02' + value[index:index + len(token)]
                        + '\x03' + value[index + len(token):end] + suffix)
        return value[:radius * 2] + ('…' if len(value) > radius * 2 else '')

    def health(self, engine):
        return {'adapter': self.name, 'fts': False, 'available': True}


class SQLiteFTS5Adapter(SearchAdapter):
    name = 'sqlite-fts5'
    dialect = 'sqlite'

    def __init__(self):
        self._fallback = SearchAdapter()

    def supports_fts(self):
        return True

    def ensure(self, connection):
        try:
            connection.exec_driver_sql(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE} USING fts5("
                "entity UNINDEXED, record_id UNINDEXED, title, subtitle, body, "
                "tokenize='unicode61 remove_diacritics 2')")
            return True
        except SQLAlchemyError:
            return False

    def index(self, connection, row_id, entity, record_id, title,
              subtitle, body):
        if not self.ensure(connection):
            return
        connection.execute(text(f'DELETE FROM {FTS_TABLE} WHERE rowid = :rowid'),
                           {'rowid': row_id})
        connection.execute(text(
            f'INSERT INTO {FTS_TABLE} (rowid, entity, record_id, title, '
            'subtitle, body) VALUES (:rowid, :entity, :record_id, :title, '
            ':subtitle, :body)'), {
                'rowid': row_id, 'entity': entity, 'record_id': record_id,
                'title': title or '', 'subtitle': subtitle or '',
                'body': body or ''})

    def delete(self, connection, row_id):
        if not self.ensure(connection):
            return
        connection.execute(text(f'DELETE FROM {FTS_TABLE} WHERE rowid = :rowid'),
                           {'rowid': row_id})

    def clear_entity(self, connection, entity):
        if not self.ensure(connection):
            return
        connection.execute(text(f'DELETE FROM {FTS_TABLE} WHERE entity = :entity'),
                           {'entity': entity})

    def clear_all(self, connection):
        if not self.ensure(connection):
            return
        connection.execute(text(f'DELETE FROM {FTS_TABLE}'))

    def _fts_ready(self, connection):
        try:
            connection.execute(text(f'SELECT 1 FROM {FTS_TABLE} LIMIT 1')).fetchall()
            return True
        except SQLAlchemyError:
            return self.ensure(connection)

    def search(self, connection, term, condition_sql, condition_params,
               limit, offset):
        match = _fts_query(term)
        if not match:
            return [], 0
        if not self._fts_ready(connection):
            return self._fallback.search(
                connection, term, condition_sql, condition_params, limit, offset)
        params = {**condition_params, '_match': match}
        where = f'{FTS_TABLE} MATCH :_match'
        if condition_sql:
            where += f' AND ({condition_sql})'
        try:
            total = connection.execute(text(
                f'SELECT COUNT(*) FROM {FTS_TABLE} '
                f'JOIN {INDEX_TABLE} m ON m.id = {FTS_TABLE}.rowid '
                f'WHERE {where}'), params).scalar() or 0
            rows = connection.execute(text(
                f'SELECT m.*, bm25({FTS_TABLE}) AS raw_rank, '
                f"snippet({FTS_TABLE}, -1, char(2), char(3), '…', 16) AS snippet_raw "
                f'FROM {FTS_TABLE} JOIN {INDEX_TABLE} m ON m.id = {FTS_TABLE}.rowid '
                f'WHERE {where} ORDER BY raw_rank ASC, m.updated_at DESC LIMIT :_limit '
                'OFFSET :_offset'),
                {**params, '_limit': limit, '_offset': offset}).mappings().all()
        except SQLAlchemyError:
            return self._fallback.search(
                connection, term, condition_sql, condition_params, limit, offset)
        return [dict(row) for row in rows], int(total)

    def count_by_entity(self, connection, term, condition_sql,
                        condition_params):
        match = _fts_query(term)
        if not match:
            return {}
        if not self._fts_ready(connection):
            return self._fallback.count_by_entity(
                connection, term, condition_sql, condition_params)
        params = {**condition_params, '_match': match}
        where = f'{FTS_TABLE} MATCH :_match'
        if condition_sql:
            where += f' AND ({condition_sql})'
        try:
            rows = connection.execute(text(
                f'SELECT m.entity, COUNT(*) FROM {FTS_TABLE} '
                f'JOIN {INDEX_TABLE} m ON m.id = {FTS_TABLE}.rowid '
                f'WHERE {where} GROUP BY m.entity'), params).all()
        except SQLAlchemyError:
            return self._fallback.count_by_entity(
                connection, term, condition_sql, condition_params)
        return {row[0]: int(row[1]) for row in rows}

    def health(self, engine):
        available = False
        try:
            with engine.connect() as connection:
                connection.exec_driver_sql(
                    'CREATE VIRTUAL TABLE temp.__qf_fts_probe USING fts5(x)')
                connection.exec_driver_sql(
                    'DROP TABLE temp.__qf_fts_probe')
                available = True
        except Exception:
            available = False
        return {'adapter': self.name, 'fts': available, 'available': available}


class PostgresTsvectorAdapter(SearchAdapter):
    """Optional PostgreSQL tsvector adapter over the shared index rows."""

    name = 'postgres-tsvector'
    dialect = 'postgresql'

    def supports_fts(self):
        return True

    def _tsquery(self, term):
        tokens = [re.sub(r'[^0-9A-Za-z_]+', '', token)
                  for token in str(term or '').split()]
        tokens = [token for token in tokens if token]
        return ' & '.join(tokens[:MAX_TERM_TOKENS])

    def search(self, connection, term, condition_sql, condition_params,
               limit, offset):
        query = self._tsquery(term)
        if not query:
            return [], 0
        ts = ("to_tsvector('simple', coalesce(m.title,'') || ' ' || "
              "coalesce(m.subtitle,'') || ' ' || coalesce(m.body,''))")
        params = {**condition_params, '_q': query}
        where = f"{ts} @@ to_tsquery('simple', :_q)"
        if condition_sql:
            where += f' AND ({condition_sql})'
        total = connection.execute(text(
            f'SELECT COUNT(*) FROM {INDEX_TABLE} m WHERE {where}'),
            params).scalar() or 0
        rows = connection.execute(text(
            f"SELECT m.*, -ts_rank_cd({ts}, to_tsquery('simple', :_q)) "
            f"AS raw_rank, ts_headline('simple', coalesce(m.body, m.title, ''), "
            f"to_tsquery('simple', :_q), 'StartSel=<mark>, StopSel=</mark>') "
            f"AS snippet_raw FROM {INDEX_TABLE} m WHERE {where} "
            f"ORDER BY raw_rank ASC, m.updated_at DESC LIMIT :_limit OFFSET :_offset"),
            {**params, '_limit': limit, '_offset': offset}).mappings().all()
        return [dict(row) for row in rows], int(total)

    def count_by_entity(self, connection, term, condition_sql,
                        condition_params):
        query = self._tsquery(term)
        if not query:
            return {}
        ts = ("to_tsvector('simple', coalesce(m.title,'') || ' ' || "
              "coalesce(m.subtitle,'') || ' ' || coalesce(m.body,''))")
        params = {**condition_params, '_q': query}
        where = f"{ts} @@ to_tsquery('simple', :_q)"
        if condition_sql:
            where += f' AND ({condition_sql})'
        rows = connection.execute(text(
            f'SELECT m.entity, COUNT(*) FROM {INDEX_TABLE} m WHERE {where} '
            'GROUP BY m.entity'), params).all()
        return {row[0]: int(row[1]) for row in rows}

    def health(self, engine):
        return {'adapter': self.name, 'fts': True, 'available': True}


_ADAPTERS = {
    'sqlite': SQLiteFTS5Adapter(),
    'postgresql': PostgresTsvectorAdapter(),
}


def get_adapter(engine=None):
    engine = engine or db.engine
    dialect = getattr(getattr(engine, 'dialect', None), 'name', '') or ''
    return _ADAPTERS.get(dialect, SearchAdapter())


# ---------------------------------------------------------------------------
# Storage and index row writing
# ---------------------------------------------------------------------------

def ensure_search_storage(engine=None):
    """Create the QF index table (if needed) and the adapter's FTS table."""
    engine = engine or db.engine
    adapter = get_adapter(engine)
    with engine.begin() as connection:
        model = _model_for('QfSearchIndex')
        if model is not None:
            model.__table__.create(bind=connection, checkfirst=True)
        adapter.ensure(connection)
    return adapter


def _storage_ready(connection):
    return bool(inspect(connection).has_table(INDEX_TABLE))


def _metadata_id(connection, entity, record_id):
    return connection.execute(text(
        f'SELECT id FROM {INDEX_TABLE} WHERE entity = :entity '
        'AND record_id = :record_id'),
        {'entity': entity, 'record_id': record_id}).scalar()


def _delete_index_row(connection, adapter, entity, record_id):
    row_id = _metadata_id(connection, entity, record_id)
    if row_id is None:
        return
    try:
        adapter.delete(connection, row_id)
    except SQLAlchemyError:
        try:
            adapter.ensure(connection)
            adapter.delete(connection, row_id)
        except SQLAlchemyError:
            LOGGER.warning('Search adapter delete failed; removing metadata row',
                           exc_info=True)
    finally:
        connection.execute(text(f'DELETE FROM {INDEX_TABLE} WHERE id = :id'),
                           {'id': row_id})


def _upsert_index_row(connection, adapter, payload):
    entity = payload['entity']
    record_id = payload['record_id']
    row_id = _metadata_id(connection, entity, record_id)
    values = {
        'entity': entity, 'model': payload['model'],
        'record_id': record_id, 'title': payload['title'] or '',
        'subtitle': payload['subtitle'] or None, 'body': payload['body'] or '',
        'url': payload['url'] or None,
        'tenant_value': payload['tenant_value'],
    }
    if row_id is None:
        result = connection.execute(text(
            f'INSERT INTO {INDEX_TABLE} (entity, model, record_id, title, '
            'subtitle, body, url, tenant_value, updated_at) VALUES (:entity, '
            ':model, :record_id, :title, :subtitle, :body, :url, '
            ':tenant_value, CURRENT_TIMESTAMP)'), values)
        row_id = getattr(result, 'lastrowid', None)
        if row_id is None:
            row_id = _metadata_id(connection, entity, record_id)
    else:
        connection.execute(text(
            f'UPDATE {INDEX_TABLE} SET model = :model, title = :title, '
            'subtitle = :subtitle, body = :body, url = :url, '
            'tenant_value = :tenant_value, updated_at = CURRENT_TIMESTAMP '
            'WHERE id = :id'), {**values, 'id': row_id})
    adapter.index(connection, row_id, entity, record_id,
                  payload['title'], payload['subtitle'], payload['body'])


def _stringify(value):
    if value is None:
        return ''
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _record_text(record, spec_value):
    """Render a title/subtitle spec (field, list of fields or expression)."""
    if spec_value in (None, ''):
        return ''
    if isinstance(spec_value, str):
        return _stringify(_path_value(record, spec_value)).strip()
    if isinstance(spec_value, list):
        parts = [_stringify(_path_value(record, item)).strip()
                 for item in spec_value]
        return ' '.join(part for part in parts if part).strip()
    if isinstance(spec_value, dict):
        if 'expr' in spec_value:
            from hms.services.qf_language import safe_eval
            try:
                return _stringify(safe_eval(
                    spec_value['expr'], {'record': record})).strip()
            except Exception:
                return ''
        if 'field' in spec_value:
            return _stringify(_path_value(record, spec_value['field'])).strip()
    return _stringify(spec_value).strip()


def _param_value(record, spec):
    if isinstance(spec, dict):
        if 'expr' in spec:
            from hms.services.qf_language import safe_eval
            try:
                return safe_eval(spec['expr'], {'record': record})
            except Exception:
                return None
        if 'field' in spec:
            return _path_value(record, spec['field'])
        return spec.get('value')
    if isinstance(spec, str):
        value = _path_value(record, spec)
        if value is not None:
            return value
        if spec.startswith('='):
            return spec[1:]
        return spec
    return spec


def _record_url(record, spec):
    if spec.get('url'):
        template = str(spec['url'])

        def replace(match):
            value = _path_value(record, match.group(1))
            return quote(_stringify(value), safe='')
        return re.sub(r'\{([A-Za-z_][\w.]*)\}', replace, template)
    page = spec.get('page')
    if not page:
        return ''
    base = '/q/' + quote(str(page), safe='._-')
    if spec.get('tab'):
        base += '/' + quote(str(spec['tab']), safe='._-')
    pairs = []
    for name, source in (spec.get('params') or {}).items():
        value = _param_value(record, source)
        if value in (None, ''):
            continue
        pairs.append((name, _stringify(value)))
    query = urlencode(pairs)
    return base + (('?' + query) if query else '')


def _active_field(model, spec):
    if spec.get('active_field'):
        return spec['active_field']
    for name in ('is_active', 'active'):
        if hasattr(model, name):
            return name
    return None


def _should_index(record, spec, model):
    if getattr(record, 'is_deleted', False):
        return False
    if spec.get('include_inactive'):
        return True
    active_field = _active_field(model, spec)
    if active_field:
        value = getattr(record, active_field, None)
        if value is not None and not bool(value):
            return False
    return True


def _index_payload(record, spec, model):
    title = _record_text(record, spec['title'])
    if not title:
        title = _record_text(record, spec['fields'][0])
    subtitle = _record_text(record, spec['subtitle']) if spec.get('subtitle') else ''
    body_values = []
    for field_name in spec['fields']:
        text_value = _stringify(_path_value(record, field_name)).strip()
        if text_value:
            body_values.append(text_value)
    body = ' · '.join(body_values)
    tenant_value = None
    if spec.get('tenant_field'):
        tenant_value = _stringify(_path_value(record, spec['tenant_field']))
        tenant_value = tenant_value or None
    return {
        'entity': spec['entity'],
        'model': spec['model'],
        'record_id': getattr(record, 'id', None),
        'title': title[:500],
        'subtitle': subtitle[:500] if subtitle else None,
        'body': body,
        'url': _record_url(record, spec)[:1000],
        'tenant_value': tenant_value,
    }


def _index_objects(session, deleted=False):
    definitions = load_definitions()
    if not definitions:
        return
    by_model = {}
    for spec in definitions.values():
        by_model.setdefault(spec['model'], []).append(spec)
    objects = []
    if deleted:
        objects = list(session.deleted)
    else:
        seen = set()
        for obj in list(session.new) + list(session.dirty):
            if id(obj) in seen:
                continue
            seen.add(id(obj))
            objects.append(obj)
    matched = []
    for obj in objects:
        model_name = obj.__class__.__name__
        specs = by_model.get(model_name)
        if not specs:
            # The generated ORM model name can differ from the declared model
            # alias; match on the physical table as a fallback.
            table = getattr(obj.__class__, '__tablename__', None)
            specs = [spec for spec in definitions.values()
                     if spec.get('table') == table]
        if specs:
            matched.append((obj, specs))
    if not matched:
        return
    try:
        connection = session.connection()
    except Exception:
        return
    engine = session.get_bind()
    adapter = get_adapter(engine)
    if not _storage_ready(connection):
        try:
            model = _model_for('QfSearchIndex')
            if model is not None:
                model.__table__.create(bind=connection, checkfirst=True)
            if not _storage_ready(connection):
                return
            adapter.ensure(connection)
        except SQLAlchemyError:
            LOGGER.warning('Search storage unavailable during write',
                           exc_info=True)
            return
    for obj, specs in matched:
        record_id = getattr(obj, 'id', None)
        if record_id is None:
            continue
        model = obj.__class__
        for spec in specs:
            try:
                if deleted:
                    _delete_index_row(connection, adapter, spec['entity'],
                                      record_id)
                elif not _should_index(obj, spec, model):
                    _delete_index_row(connection, adapter, spec['entity'],
                                      record_id)
                else:
                    payload = _index_payload(obj, spec, model)
                    if payload['record_id'] is None:
                        continue
                    _upsert_index_row(connection, adapter, payload)
            except SQLAlchemyError as exc:
                if 'no such table' in str(exc).lower():
                    # Early boot / isolated test database without search
                    # storage yet: do not break unrelated writes.
                    try:
                        adapter.ensure(connection)
                        if not deleted and _should_index(obj, spec, model):
                            _upsert_index_row(connection, adapter,
                                              _index_payload(obj, spec, model))
                    except SQLAlchemyError:
                        LOGGER.warning('Search index unavailable during write',
                                       exc_info=True)
                    continue
                raise


def _after_flush(session, flush_context):
    try:
        sync_session(session)
    except Exception:
        LOGGER.exception('Search index sync failed during flush')


def install_hooks():
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    event.listen(Session, 'after_flush', _after_flush)
    _HOOKS_INSTALLED = True


def sync_session(session):
    """Synchronize created/updated/deleted searchable ORM rows."""
    if not session.new and not session.dirty and not session.deleted:
        return
    _index_objects(session, deleted=False)
    if session.deleted:
        _index_objects(session, deleted=True)


# ---------------------------------------------------------------------------
# Permission and tenant scoping
# ---------------------------------------------------------------------------

def _actor_value(actor, name):
    if actor is None:
        return None
    if isinstance(actor, dict):
        return actor.get(name)
    return getattr(actor, name, None)


def actor_tenant(actor, spec):
    """Resolve the tenant value for an actor; None means fail closed."""
    if actor is None:
        return None
    actor_field = spec.get('tenant_actor_field')
    if actor_field:
        value = _actor_value(actor, actor_field)
        return str(value) if value not in (None, '') else None
    for name in _RESOLVER_NAMES:
        value = _actor_value(actor, name)
        if value not in (None, ''):
            return str(value)
    return None


def _permission_allowed(actor, spec):
    from hms.services.qf_permissions import permitted
    return permitted(actor, spec.get('permission'))


def _allowed_definitions(context, entity_filter=None):
    actor = (context or {}).get('actor')
    definitions = load_definitions()
    wanted = None
    if entity_filter:
        if isinstance(entity_filter, str):
            wanted = {part.strip() for part in entity_filter.split(',')
                      if part.strip()}
        elif isinstance(entity_filter, (list, tuple, set)):
            wanted = {str(part).strip() for part in entity_filter if str(part).strip()}
    allowed = {}
    for entity, spec in definitions.items():
        if wanted is not None and entity not in wanted:
            continue
        if not _permission_allowed(actor, spec):
            continue
        if spec.get('tenant_field') and actor_tenant(actor, spec) is None:
            continue
        allowed[entity] = spec
    return allowed


def _condition_sql(allowed, actor):
    clauses = []
    params = {}
    for index, (entity, spec) in enumerate(sorted(allowed.items())):
        entity_key = f'entity_{index}'
        model_key = f'model_{index}'
        params[entity_key] = entity
        params[model_key] = spec['model']
        clause = f'(m.entity = :{entity_key} AND m.model = :{model_key}'
        if spec.get('tenant_field'):
            tenant_key = f'tenant_{index}'
            params[tenant_key] = actor_tenant(actor, spec)
            clause += f' AND m.tenant_value = :{tenant_key}'
        clause += ')'
        clauses.append(clause)
    return ' OR '.join(clauses), params


# ---------------------------------------------------------------------------
# Querying
# ---------------------------------------------------------------------------

def _plain_snippet(raw):
    return (str(raw or '').replace('\x02', '').replace('\x03', '')
            .replace('<mark>', '').replace('</mark>', ''))


def _highlight_html(raw):
    """Escape text and turn FTS markers into safe <mark> tags."""
    value = str(raw or '')
    if '<mark>' in value:
        # PostgreSQL ts_headline adapter output.
        parts = value.split('<mark>')
        html = escape(parts[0])
        for part in parts[1:]:
            if '</mark>' in part:
                hit, rest = part.split('</mark>', 1)
                html += Markup('<mark>') + escape(hit) + Markup('</mark>') + escape(rest)
            else:
                html += escape(part)
        return html
    parts = value.split('\x02')
    html = escape(parts[0])
    for part in parts[1:]:
        if '\x03' in part:
            hit, rest = part.split('\x03', 1)
            html += Markup('<mark>') + escape(hit) + Markup('</mark>') + escape(rest)
        else:
            html += escape(part)
    return html


def _clean_term(value):
    if isinstance(value, (list, tuple)):
        value = value[-1] if value else ''
    if value is None:
        return ''
    term = str(value).replace('\x00', '').strip()
    if len(term) > MAX_TERM_LENGTH:
        term = term[:MAX_TERM_LENGTH]
    return term


def _int_param(params, names, default, minimum=1, maximum=None):
    for name in names:
        raw = params.get(name)
        if raw in (None, ''):
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return default
        value = max(value, minimum)
        if maximum is not None:
            value = min(value, maximum)
        return value
    return default


def _empty_result(term, page=1, size=DEFAULT_PAGE_SIZE, mode='results'):
    if mode == 'suggest':
        return {'query': term, 'mode': 'suggest', 'suggestions': []}
    return {'query': term, 'mode': 'results', 'results': [], 'groups': [],
            'total': 0, 'page': 1, 'pages': 1, 'page_size': size,
            'facets': []}


def _row_to_result(row, spec):
    snippet_raw = row.get('snippet_raw') or ''
    if not snippet_raw:
        snippet_raw = row.get('body') or row.get('title') or ''
    raw_rank = row.get('raw_rank')
    try:
        raw_rank = float(raw_rank) if raw_rank is not None else 0.0
    except (TypeError, ValueError):
        raw_rank = 0.0
    return {
        'id': row.get('record_id'),
        'record_id': row.get('record_id'),
        'entity': row.get('entity'),
        'entity_label': spec.get('label') or row.get('entity'),
        'model': row.get('model'),
        'title': row.get('title') or '',
        'subtitle': row.get('subtitle') or '',
        'snippet': _plain_snippet(snippet_raw),
        'snippet_html': _highlight_html(snippet_raw),
        'url': row.get('url') or '',
        'rank': round(raw_rank, 6),
        'score': round(-raw_rank, 6),
    }


def _raise_search_error(exc):
    from hms.services.qf_language import QFLanguageError
    LOGGER.exception('Search query failed')
    raise QFLanguageError('Search is temporarily unavailable.') from None


def search(params=None, context=None):
    """Run a permission- and tenant-filtered global search query."""
    from hms.services.qf_language import QFLanguageError
    params = dict(params or {})
    context = context or {}
    term = _clean_term(params.get('q', params.get('query',
                                 params.get('search', ''))))
    mode = str(params.get('mode') or 'results').strip().lower()
    if mode not in ('results', 'suggest'):
        raise QFLanguageError('Unknown search mode.')
    size = _int_param(params, ('size', 'page_size', 'limit'),
                      DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE)
    if mode == 'suggest':
        size = _int_param(params, ('limit', 'size'), DEFAULT_SUGGEST_LIMIT,
                          1, MAX_SUGGEST_LIMIT)
    page = _int_param(params, ('page',), 1, 1, MAX_PAGE_NUMBER)
    entity_filter = params.get('entity') or params.get('type')
    tokens = re.findall(r'[\w]+', term, flags=re.UNICODE)
    if not term or not tokens:
        return _empty_result(term, page, size, mode)

    allowed = _allowed_definitions(context, entity_filter)
    if not allowed:
        return _empty_result(term, page, size, mode)

    actor = context.get('actor')
    condition_sql, condition_params = _condition_sql(allowed, actor)
    engine = db.engine
    adapter = get_adapter(engine)
    try:
        ensure_search_storage(engine)
        with engine.connect() as connection:
            if mode == 'suggest':
                rows, _total = adapter.search(
                    connection, term, condition_sql, condition_params,
                    size, 0)
                suggestions = []
                for row in rows:
                    spec = allowed.get(row.get('entity'))
                    if spec is None:
                        continue
                    result = _row_to_result(row, spec)
                    suggestions.append({
                        'id': result['id'],
                        'entity': result['entity'],
                        'entity_label': result['entity_label'],
                        'title': result['title'],
                        'subtitle': result['subtitle'],
                        'url': result['url'],
                    })
                return {'query': term, 'mode': 'suggest',
                        'suggestions': suggestions}
            offset = (page - 1) * size
            rows, total = adapter.search(
                connection, term, condition_sql, condition_params,
                size, offset)
            counts = adapter.count_by_entity(
                connection, term, condition_sql, condition_params)
    except QFLanguageError:
        raise
    except Exception as exc:
        if isinstance(exc, SQLAlchemyError):
            _raise_search_error(exc)
        LOGGER.exception('Search query failed')
        raise QFLanguageError('Search is temporarily unavailable.') from None

    results = []
    for row in rows:
        spec = allowed.get(row.get('entity'))
        if spec is None or row.get('model') != spec.get('model'):
            continue
        if not _permission_allowed(actor, spec):
            continue
        if spec.get('tenant_field'):
            tenant = actor_tenant(actor, spec)
            if tenant is None or str(row.get('tenant_value')) != tenant:
                continue
        results.append(_row_to_result(row, spec))
    results.sort(key=lambda item: (item['rank'], item['title']))

    groups_map = {}
    group_order = []
    for item in results:
        entity = item['entity']
        if entity not in groups_map:
            groups_map[entity] = {
                'entity': entity,
                'label': item['entity_label'],
                'count': int(counts.get(entity, 0)),
                'items': [],
            }
            group_order.append(entity)
        groups_map[entity]['items'].append(item)
    groups = [groups_map[entity] for entity in group_order]

    active_entities = set()
    if entity_filter:
        if isinstance(entity_filter, str):
            active_entities = {part.strip() for part in entity_filter.split(',')
                               if part.strip()}
        else:
            active_entities = set(entity_filter)
    entity_options = []
    for entity, spec in sorted(allowed.items(),
                               key=lambda pair: (-int(counts.get(pair[0], 0)),
                                                 pair[1]['label'])):
        entity_options.append({
            'value': entity,
            'label': spec['label'],
            'count': int(counts.get(entity, 0)),
            'active': entity in active_entities,
        })
    facets = [{
        'param': 'entity',
        'field': 'entity',
        'label': 'Type',
        'options': entity_options,
        'active': sorted(active_entities),
        'total': int(total),
    }] if entity_options else []

    pages = max((int(total) + size - 1) // size, 1)
    return {
        'query': term,
        'mode': 'results',
        'results': results,
        'groups': groups,
        'total': int(total),
        'page': page,
        'pages': pages,
        'page_size': size,
        'facets': facets,
    }


def suggest(params=None, context=None):
    query = dict(params or {})
    query['mode'] = 'suggest'
    return search(query, context)


# ---------------------------------------------------------------------------
# Rebuild, status and health
# ---------------------------------------------------------------------------

def reindex_all(engine=None):
    """Rebuild every registered search entity from its source model."""
    engine = engine or db.engine
    definitions = load_definitions()
    adapter = ensure_search_storage(engine)
    counts = {}
    with engine.begin() as connection:
        if not definitions:
            adapter.clear_all(connection)
            connection.execute(text(f'DELETE FROM {INDEX_TABLE}'))
            return {'entities': {}, 'total': 0, 'pruned_entities': []}
        existing_entities = [row[0] for row in connection.execute(text(
            f'SELECT DISTINCT entity FROM {INDEX_TABLE}')).all()]
        pruned = sorted(set(existing_entities) - set(definitions))
        for entity, spec in definitions.items():
            adapter.clear_entity(connection, entity)
            connection.execute(text(
                f'DELETE FROM {INDEX_TABLE} WHERE entity = :entity'),
                {'entity': entity})
            model = _model_for(spec['model'])
            if model is None:
                counts[entity] = 0
                continue
            indexed = 0
            for record in model.query.order_by(getattr(model, 'id')).all():
                if not _should_index(record, spec, model):
                    continue
                payload = _index_payload(record, spec, model)
                if payload['record_id'] is None:
                    continue
                _upsert_index_row(connection, adapter, payload)
                indexed += 1
            counts[entity] = indexed
        for entity in pruned:
            adapter.clear_entity(connection, entity)
            connection.execute(text(
                f'DELETE FROM {INDEX_TABLE} WHERE entity = :entity'),
                {'entity': entity})
    return {'entities': counts, 'total': sum(counts.values()),
            'pruned_entities': pruned}


def backfill_if_needed(engine=None):
    """Backfill an empty index from existing source rows after an upgrade."""
    engine = engine or db.engine
    ensure_search_storage(engine)
    definitions = load_definitions()
    if not definitions:
        return {'reindexed': False, 'reason': 'no definitions'}
    try:
        with engine.connect() as connection:
            if not inspect(connection).has_table(INDEX_TABLE):
                return {'reindexed': False, 'reason': 'no index table'}
            indexed = connection.execute(text(
                f'SELECT COUNT(*) FROM {INDEX_TABLE}')).scalar() or 0
    except SQLAlchemyError:
        return {'reindexed': False, 'reason': 'storage error'}
    if indexed:
        return {'reindexed': False, 'reason': 'index not empty'}
    source_rows = 0
    for spec in definitions.values():
        model = _model_for(spec['model'])
        if model is None:
            continue
        try:
            source_rows += model.query.count()
        except SQLAlchemyError:
            continue
    if not source_rows:
        return {'reindexed': False, 'reason': 'no source rows'}
    report = reindex_all(engine)
    return {'reindexed': True, **report}


def status(engine=None):
    """Return index counts per entity compared with the indexable source rows."""
    engine = engine or db.engine
    definitions = load_definitions()
    report = {
        'adapter': get_adapter(engine).name,
        'entities': [],
        'total_indexed': 0,
        'stale_entities': [],
        'missing_indexed': {},
    }
    indexed = {}
    existing_entities = []
    try:
        with engine.connect() as connection:
            if inspect(connection).has_table(INDEX_TABLE):
                rows = connection.execute(text(
                    f'SELECT entity, COUNT(*) FROM {INDEX_TABLE} GROUP BY entity')).all()
                indexed = {row[0]: int(row[1]) for row in rows}
                existing_entities = sorted(indexed)
    except SQLAlchemyError:
        LOGGER.exception('Unable to read search index status')
    stale = sorted(set(existing_entities) - set(definitions))
    total = 0
    for entity, spec in sorted(definitions.items()):
        model = _model_for(spec['model'])
        source_count = 0
        if model is not None:
            try:
                source_count = sum(
                    1 for record in model.query.all()
                    if _should_index(record, spec, model))
            except SQLAlchemyError:
                source_count = 0
        count = indexed.get(entity, 0)
        total += count
        report['entities'].append({
            'entity': entity,
            'label': spec.get('label') or entity,
            'model': spec['model'],
            'permission': spec['permission'],
            'tenant_scope': spec.get('tenant_field'),
            'indexed': count,
            'source_rows': source_count,
        })
        if count != source_count:
            report['missing_indexed'][entity] = {
                'indexed': count, 'source_rows': source_count}
    report['total_indexed'] = total
    report['stale_entities'] = stale
    return report


def health(engine=None):
    """Verify the adapter, storage and declarations are usable."""
    engine = engine or db.engine
    adapter = get_adapter(engine)
    issues = []
    adapter_health = adapter.health(engine)
    if not adapter_health.get('available'):
        issues.append(f'search adapter {adapter.name} is unavailable')
    table_exists = False
    fts_table_exists = None
    try:
        with engine.connect() as connection:
            table_exists = inspect(connection).has_table(INDEX_TABLE)
            if adapter.supports_fts() and adapter.name == 'sqlite-fts5':
                fts_table_exists = inspect(connection).has_table(FTS_TABLE)
    except SQLAlchemyError:
        issues.append('unable to inspect search storage')
    if not table_exists:
        issues.append(f'{INDEX_TABLE} table is missing')
    if adapter.supports_fts() and adapter.name == 'sqlite-fts5' and not fts_table_exists:
        issues.append(f'{FTS_TABLE} table is missing; run search-reindex')
    definitions = load_definitions()
    if not definitions:
        issues.append('no searchable definitions are registered')
    report = {
        'status': 'ok' if not issues else 'degraded',
        'adapter': adapter_health,
        'table_exists': table_exists,
        'fts_table_exists': fts_table_exists,
        'entities': sorted(definitions),
        'issues': issues,
    }
    if table_exists:
        report['indexed'] = status(engine)['total_indexed']
    else:
        report['indexed'] = 0
    return report


def drop_search_storage(connection):
    """Drop the FTS virtual table before schema reset drops remaining tables."""
    try:
        connection.exec_driver_sql(f'DROP TABLE IF EXISTS {FTS_TABLE}')
    except SQLAlchemyError:
        pass


install_hooks()
