"""Generic metadata-driven search index and global search.

This module provides:
- FTS5-backed (SQLite) search index with automatic sync hooks
- metadata-driven search definitions loaded from QF page definitions
- global search API helpers (grouped, ranked, permission/tenant filtered)
- facet counting for list/report queries
- CLI reindex/status/health helpers

No page-specific logic lives here.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import text

from hms.extensions import db
from hms.services.qf_language import QFLanguageError, _lookup, safe_eval
from hms.utils import has_permission

# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

SEARCH_SPECS: dict[str, dict] = {}


def register_search_spec(key: str, spec: dict) -> None:
    if key and isinstance(spec, dict):
        SEARCH_SPECS[key] = dict(spec, key=key)


def clear_search_specs() -> None:
    SEARCH_SPECS.clear()


def collect_search_specs(documents: list[dict]) -> dict[str, dict]:
    """Collect search specs from resolved page documents."""
    specs: dict[str, dict] = {}
    for data in documents:
        if not isinstance(data, dict):
            continue
        # Top-level search block
        search = data.get('search')
        if isinstance(search, dict) and search.get('model'):
            key = search.get('key') or data.get('key') or search.get('model')
            specs[key] = _normalize_spec(key, search, data)
        # searches: map
        for name, item in (data.get('searches') or {}).items():
            if isinstance(item, dict) and item.get('model'):
                key = item.get('key') or name
                specs[key] = _normalize_spec(key, item, data)
    return specs


def _normalize_spec(key: str, spec: dict, data: dict) -> dict:
    page = data.get('page') or {}
    url = spec.get('url') or {}
    if isinstance(url, str):
        url = {'page': url}
    return {
        'key': key,
        'model': spec.get('model'),
        'fields': list(spec.get('fields') or []),
        'title': spec.get('title') or spec.get('title_field') or 'id',
        'subtitle': spec.get('subtitle') or spec.get('subtitle_field') or '',
        'url': {
            'page': url.get('page') or data.get('key'),
            'tab': url.get('tab'),
            'params': url.get('params') or {},
            'param': url.get('param') or 'id',
            'value': url.get('value') or 'id',
        },
        'permission': spec.get('permission') or page.get('permission'),
        'tenant_scope': spec.get('tenant_scope'),
        'entity': spec.get('entity') or data.get('name') or key,
        'icon': spec.get('icon') or page.get('icon') or '',
        'order': spec.get('order', 100),
    }


# ---------------------------------------------------------------------------
# DB / FTS
# ---------------------------------------------------------------------------

_FTS_READY = False


def _is_sqlite() -> bool:
    try:
        return db.engine.dialect.name == 'sqlite'
    except Exception:
        return False


def ensure_search_tables() -> None:
    """Create search index tables if missing. Safe to call repeatedly."""
    global _FTS_READY
    db.session.execute(text(
        """
        CREATE TABLE IF NOT EXISTS qf_search_index (
            id INTEGER PRIMARY KEY,
            index_key VARCHAR(120) NOT NULL,
            model_name VARCHAR(120) NOT NULL,
            record_id VARCHAR(64) NOT NULL,
            tenant_scope VARCHAR(120),
            entity VARCHAR(120),
            title TEXT,
            subtitle TEXT,
            body TEXT,
            url_page VARCHAR(200),
            url_tab VARCHAR(120),
            url_params_json TEXT,
            permission VARCHAR(120),
            updated_at VARCHAR(40),
            UNIQUE(index_key, record_id)
        )
        """
    ))
    db.session.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_qf_search_index_key ON qf_search_index(index_key)"
    ))
    db.session.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_qf_search_index_model ON qf_search_index(model_name, record_id)"
    ))
    if _is_sqlite():
        # Standalone FTS5 table; we keep it in sync manually.
        db.session.execute(text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS qf_search_fts USING fts5(
                index_key UNINDEXED,
                record_id UNINDEXED,
                entity UNINDEXED,
                title,
                subtitle,
                body,
                tokenize='unicode61'
            )
            """
        ))
    _FTS_READY = True
    db.session.commit()


def _ensure_ready() -> None:
    global _FTS_READY
    if not _FTS_READY:
        ensure_search_tables()


# ---------------------------------------------------------------------------
# Indexing
# ---------------------------------------------------------------------------

def _model_for(name: str):
    from hms.services.qf_models import get_model
    return get_model(name)


def _field_text(record, field: str) -> str:
    value = _lookup(record, field)
    if value is None:
        return ''
    if isinstance(value, (list, tuple, set)):
        return ' '.join(_field_text({'v': v}, 'v') for v in value)
    if isinstance(value, dict):
        return ' '.join(str(v) for v in value.values() if v not in (None, ''))
    return str(value)


def _render(spec_value, record, context: dict) -> str:
    if spec_value is None:
        return ''
    if isinstance(spec_value, str):
        # template {{record.field}} or {{field}}
        def repl(match):
            path = match.group(1).strip()
            if path.startswith('record.'):
                path = path[7:]
            value = _lookup(record, path)
            return '' if value is None else str(value)
        rendered = re.sub(r'\{\{\s*([^}]+?)\s*\}\}', repl, spec_value)
        # if no template markers and looks like a field name, resolve as field
        if '{{' not in spec_value and rendered == spec_value:
            # treat as field path when it matches a simple identifier/path
            if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]*', spec_value):
                val = _lookup(record, spec_value)
                if val is not None:
                    return str(val)
        return rendered.strip()
    if isinstance(spec_value, dict) and 'expr' in spec_value:
        scope = {'record': record, 'row': record, 'context': context}
        try:
            value = safe_eval(spec_value['expr'], scope)
        except Exception:
            value = None
        return '' if value is None else str(value)
    return str(spec_value)


def _record_url(spec: dict, record) -> tuple[str, str | None, dict]:
    url = spec.get('url') or {}
    params = {}
    for name, source in (url.get('params') or {}).items():
        if isinstance(source, str) and source.startswith('row.'):
            value = _lookup(record, source[4:])
        elif isinstance(source, str) and source.startswith('record.'):
            value = _lookup(record, source[7:])
        elif isinstance(source, str):
            # treat as field name
            value = _lookup(record, source)
        else:
            value = source
        if value is not None:
            params[name] = value
    # default id param
    if not params:
        param = url.get('param') or 'id'
        value = _lookup(record, url.get('value') or 'id')
        if value is not None:
            params[param] = value
    return url.get('page') or spec.get('key'), url.get('tab'), params


def _tenant_value(spec: dict, record) -> str | None:
    scope = spec.get('tenant_scope')
    if not scope:
        return None
    if isinstance(scope, str):
        value = _lookup(record, scope)
        return None if value in (None, '') else str(value)
    if isinstance(scope, dict):
        field = scope.get('field')
        if field:
            value = _lookup(record, field)
            return None if value in (None, '') else str(value)
    return None


def _index_row(spec: dict, record, context: dict | None = None) -> dict | None:
    context = context or {}
    record_id = _lookup(record, 'id')
    if record_id is None:
        return None
    # honor soft-delete flags
    for flag in ('is_deleted', 'deleted'):
        if getattr(record, flag, False):
            return None
    if getattr(record, 'is_active', True) is False and spec.get('skip_inactive', False):
        return None
    fields = spec.get('fields') or []
    parts = []
    for field in fields:
        text_value = _field_text(record, field)
        if text_value:
            parts.append(text_value)
    body = ' '.join(parts).strip()
    title = _render(spec.get('title'), record, context) or str(record_id)
    subtitle = _render(spec.get('subtitle'), record, context)
    page, tab, params = _record_url(spec, record)
    return {
        'index_key': spec['key'],
        'model_name': spec.get('model') or '',
        'record_id': str(record_id),
        'tenant_scope': _tenant_value(spec, record),
        'entity': spec.get('entity') or spec['key'],
        'title': title,
        'subtitle': subtitle,
        'body': body,
        'url_page': page,
        'url_tab': tab,
        'url_params_json': json.dumps(params, sort_keys=True),
        'permission': spec.get('permission'),
        'updated_at': datetime.utcnow().isoformat(),
    }


def _delete_fts(index_key: str, record_id: str) -> None:
    if not _is_sqlite():
        return
    db.session.execute(
        text("DELETE FROM qf_search_fts WHERE index_key = :k AND record_id = :r"),
        {'k': index_key, 'r': str(record_id)},
    )


def _upsert_row(row: dict) -> None:
    _ensure_ready()
    params = dict(row)
    existing = db.session.execute(
        text("SELECT id FROM qf_search_index WHERE index_key = :index_key AND record_id = :record_id"),
        {'index_key': row['index_key'], 'record_id': row['record_id']},
    ).fetchone()
    if existing:
        db.session.execute(text(
            """
            UPDATE qf_search_index
            SET model_name=:model_name, tenant_scope=:tenant_scope, entity=:entity,
                title=:title, subtitle=:subtitle, body=:body,
                url_page=:url_page, url_tab=:url_tab, url_params_json=:url_params_json,
                permission=:permission, updated_at=:updated_at
            WHERE index_key=:index_key AND record_id=:record_id
            """
        ), params)
    else:
        db.session.execute(text(
            """
            INSERT INTO qf_search_index
            (index_key, model_name, record_id, tenant_scope, entity, title, subtitle, body,
             url_page, url_tab, url_params_json, permission, updated_at)
            VALUES (:index_key, :model_name, :record_id, :tenant_scope, :entity, :title, :subtitle, :body,
             :url_page, :url_tab, :url_params_json, :permission, :updated_at)
            """
        ), params)
    _delete_fts(row['index_key'], row['record_id'])
    if _is_sqlite():
        db.session.execute(text(
            """
            INSERT INTO qf_search_fts(index_key, record_id, entity, title, subtitle, body)
            VALUES (:index_key, :record_id, :entity, :title, :subtitle, :body)
            """
        ), {
            'index_key': row['index_key'], 'record_id': row['record_id'],
            'entity': row.get('entity') or '', 'title': row.get('title') or '',
            'subtitle': row.get('subtitle') or '', 'body': row.get('body') or '',
        })


def delete_index_entry(index_key: str, record_id) -> None:
    _ensure_ready()
    db.session.execute(
        text("DELETE FROM qf_search_index WHERE index_key = :k AND record_id = :r"),
        {'k': index_key, 'r': str(record_id)},
    )
    _delete_fts(index_key, str(record_id))


def index_record(spec: dict, record, context: dict | None = None) -> bool:
    row = _index_row(spec, record, context or {})
    if row is None:
        record_id = _lookup(record, 'id')
        if record_id is not None:
            delete_index_entry(spec['key'], record_id)
        return False
    _upsert_row(row)
    return True


def sync_model_record(model_name: str, record, operation: str = 'upsert',
                      context: dict | None = None) -> int:
    """Sync all search specs that target a model for one record."""
    if not SEARCH_SPECS:
        return 0
    count = 0
    for spec in SEARCH_SPECS.values():
        if spec.get('model') != model_name:
            continue
        if operation == 'delete':
            record_id = _lookup(record, 'id')
            if record_id is not None:
                delete_index_entry(spec['key'], record_id)
                count += 1
        else:
            if index_record(spec, record, context):
                count += 1
    return count


def sync_after_commit(model_name: str, record_id, operation: str = 'upsert',
                      context: dict | None = None) -> None:
    """Fetch record by id and sync. Safe to call post-flush in same tx."""
    model = _model_for(model_name)
    if model is None:
        return
    if operation == 'delete':
        # remove any entries for this model+record id
        for spec in SEARCH_SPECS.values():
            if spec.get('model') == model_name:
                delete_index_entry(spec['key'], record_id)
        return
    try:
        record = db.session.get(model, int(record_id))
    except Exception:
        record = None
    if record is None:
        for spec in SEARCH_SPECS.values():
            if spec.get('model') == model_name:
                delete_index_entry(spec['key'], record_id)
        return
    sync_model_record(model_name, record, 'upsert', context)


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

def _fts_query(raw: str) -> str | None:
    # Escape user input for FTS5 MATCH. Keep it simple/safe: tokens quoted as literals.
    tokens = re.findall(r'[\w]+', (raw or '').lower(), flags=re.UNICODE)
    if not tokens:
        return None
    # prefix match on last token for autocomplete feel, literals for others
    parts = []
    for i, token in enumerate(tokens):
        safe = token.replace('"', '')
        if not safe:
            continue
        if i == len(tokens) - 1:
            parts.append(f'"{safe}"*')
        else:
            parts.append(f'"{safe}"')
    return ' AND '.join(parts) if parts else None


def _like_query(raw: str) -> str | None:
    raw = (raw or '').strip()
    if not raw:
        return None
    # escape LIKE wildcards
    escaped = raw.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


def search(query: str, actor=None, *, limit: int = 20, offset: int = 0,
           entity: str | None = None) -> dict:
    _ensure_ready()
    q = (query or '').strip()
    if not q:
        return {'query': '', 'groups': [], 'results': [], 'total': 0}
    limit = max(1, min(int(limit or 20), 50))
    offset = max(0, int(offset or 0))

    match = _fts_query(q)
    like = _like_query(q)
    if not match and not like:
        return {'query': q, 'groups': [], 'results': [], 'total': 0}

    rows = []
    if _is_sqlite() and match:
        sql = text(
            """
            SELECT i.index_key, i.model_name, i.record_id, i.entity, i.title, i.subtitle,
                   i.url_page, i.url_tab, i.url_params_json, i.permission, i.tenant_scope,
                   bm25(qf_search_fts) AS rank,
                   snippet(qf_search_fts, 3, '<mark>', '</mark>', ' … ', 18) AS title_snip,
                   snippet(qf_search_fts, 5, '<mark>', '</mark>', ' … ', 18) AS body_snip
            FROM qf_search_fts
            JOIN qf_search_index i
              ON i.index_key = qf_search_fts.index_key AND i.record_id = qf_search_fts.record_id
            WHERE qf_search_fts MATCH :match
            ORDER BY rank ASC, i.updated_at DESC
            LIMIT :limit OFFSET :offset
            """
        )
        try:
            rows = db.session.execute(sql, {'match': match, 'limit': limit + 80, 'offset': offset}).mappings().all()
        except Exception:
            # Fallback for malformed/unsupported FTS query
            db.session.rollback()
            rows = []
    if not rows:
        sql = text(
            """
            SELECT index_key, model_name, record_id, entity, title, subtitle,
                   url_page, url_tab, url_params_json, permission, tenant_scope,
                   0 AS rank,
                   title AS title_snip,
                   subtitle AS body_snip
            FROM qf_search_index
            WHERE lower(coalesce(title,'')) LIKE lower(:like) ESCAPE '\\'
               OR lower(coalesce(subtitle,'')) LIKE lower(:like) ESCAPE '\\'
               OR lower(coalesce(body,'')) LIKE lower(:like) ESCAPE '\\'
            ORDER BY updated_at DESC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = db.session.execute(sql, {'like': like, 'limit': limit + 80, 'offset': offset}).mappings().all()

    allowed_tenant = _actor_tenant(actor)
    results = []
    for row in rows:
        spec = SEARCH_SPECS.get(row['index_key'], {})
        permission = row.get('permission') or spec.get('permission')
        if permission and not has_permission(actor, permission):
            continue
        row_tenant = row.get('tenant_scope')
        if row_tenant and allowed_tenant and str(row_tenant) != str(allowed_tenant):
            continue
        if entity and str(row.get('entity')) != str(entity):
            continue
        params = {}
        try:
            params = json.loads(row.get('url_params_json') or '{}')
        except Exception:
            params = {}
        url = _build_url(row.get('url_page'), row.get('url_tab'), params)
        results.append({
            'index_key': row['index_key'],
            'entity': row.get('entity') or row['index_key'],
            'model': row.get('model_name'),
            'record_id': row.get('record_id'),
            'title': row.get('title') or '',
            'subtitle': row.get('subtitle') or '',
            'snippet': (row.get('body_snip') or row.get('subtitle') or ''),
            'url': url,
            'page': row.get('url_page'),
            'tab': row.get('url_tab'),
            'params': params,
            'rank': row.get('rank'),
        })
        if len(results) >= limit:
            break

    groups: dict[str, dict] = {}
    for item in results:
        key = item['entity']
        group = groups.setdefault(key, {
            'entity': key,
            'label': key,
            'icon': (SEARCH_SPECS.get(item['index_key']) or {}).get('icon', ''),
            'items': [],
            'count': 0,
        })
        group['items'].append(item)
        group['count'] += 1
    return {
        'query': q,
        'groups': list(groups.values()),
        'results': results,
        'total': len(results),
    }


def suggest(query: str, actor=None, *, limit: int = 8) -> list[dict]:
    data = search(query, actor, limit=limit)
    out = []
    for item in data.get('results', []):
        out.append({
            'label': item['title'],
            'subtitle': item.get('subtitle') or item.get('entity'),
            'entity': item.get('entity'),
            'url': item.get('url'),
            'value': item.get('title'),
        })
    return out


def _actor_tenant(actor) -> str | None:
    if actor is None:
        return None
    for attr in ('tenant_id', 'facility_id', 'organization_id', 'clinic_id'):
        value = getattr(actor, attr, None)
        if value not in (None, ''):
            return str(value)
    return None


def _build_url(page: str | None, tab: str | None, params: dict) -> str | None:
    if not page:
        return None
    try:
        from flask import url_for
        if tab:
            return url_for('pages.tab', key=page, tab_key=tab, **params)
        return url_for('pages.page', key=page, **params)
    except Exception:
        # fallback for CLI/tests without request context
        base = f'/q/{page}'
        if tab:
            base += f'/{tab}'
        if params:
            from urllib.parse import urlencode
            base += '?' + urlencode(params)
        return base


# ---------------------------------------------------------------------------
# Rebuild / status
# ---------------------------------------------------------------------------

def rebuild(*, index_key: str | None = None, commit: bool = True) -> dict:
    _ensure_ready()
    specs = SEARCH_SPECS
    if index_key:
        specs = {index_key: SEARCH_SPECS[index_key]} if index_key in SEARCH_SPECS else {}
    indexed = 0
    cleared = 0
    errors = []
    for key, spec in specs.items():
        db.session.execute(text("DELETE FROM qf_search_index WHERE index_key = :k"), {'k': key})
        if _is_sqlite():
            db.session.execute(text("DELETE FROM qf_search_fts WHERE index_key = :k"), {'k': key})
        cleared += 1
        model = _model_for(spec.get('model'))
        if model is None:
            errors.append(f'{key}: unknown model {spec.get("model")!r}')
            continue
        query = db.session.query(model)
        # skip soft-deleted rows when column exists
        if hasattr(model, 'is_deleted'):
            query = query.filter(getattr(model, 'is_deleted') == False)  # noqa: E712
        for record in query.all():
            try:
                if index_record(spec, record, {}):
                    indexed += 1
            except Exception as exc:
                errors.append(f'{key}:{getattr(record, "id", "?")}: {exc}')
    if commit:
        db.session.commit()
    return {'indexed': indexed, 'cleared': cleared, 'specs': len(specs), 'errors': errors}


def status() -> dict:
    _ensure_ready()
    total = db.session.execute(text("SELECT COUNT(*) FROM qf_search_index")).scalar() or 0
    by_key = db.session.execute(text(
        "SELECT index_key, COUNT(*) AS count FROM qf_search_index GROUP BY index_key ORDER BY index_key"
    )).mappings().all()
    return {
        'ready': _FTS_READY,
        'backend': 'sqlite-fts5' if _is_sqlite() else 'sql-like',
        'specs': list(SEARCH_SPECS.keys()),
        'indexed_total': int(total),
        'indexed_by_key': {row['index_key']: int(row['count']) for row in by_key},
    }


def health() -> dict:
    info = status()
    info['ok'] = True
    # basic sanity: FTS table exists when sqlite
    if _is_sqlite():
        try:
            db.session.execute(text("SELECT count(*) FROM qf_search_fts")).scalar()
            info['fts'] = True
        except Exception as exc:
            info['ok'] = False
            info['fts'] = False
            info['error'] = str(exc)
    return info



# ---------------------------------------------------------------------------
# Query registration
# ---------------------------------------------------------------------------

def register_queries() -> None:
    from hms.services.qf_queries import QUERIES

    def _search(context, params):
        actor = (context or {}).get('actor')
        q = (params or {}).get('q') or (params or {}).get('query') or ''
        limit = (params or {}).get('limit') or 20
        offset = (params or {}).get('offset') or 0
        entity = (params or {}).get('entity')
        return search(q, actor, limit=int(limit or 20), offset=int(offset or 0), entity=entity)

    def _suggest(context, params):
        actor = (context or {}).get('actor')
        q = (params or {}).get('q') or (params or {}).get('query') or ''
        limit = (params or {}).get('limit') or 8
        return suggest(q, actor, limit=int(limit or 8))

    def _rows(context, params):
        actor = (context or {}).get('actor')
        q = (params or {}).get('q') or (params or {}).get('query') or ''
        limit = (params or {}).get('limit') or 25
        entity = (params or {}).get('entity')
        data = search(q, actor, limit=int(limit or 25), offset=0, entity=entity)
        rows = []
        for item in data.get('results', []):
            rows.append({
                'entity': item.get('entity'),
                'title': item.get('title'),
                'subtitle': item.get('subtitle') or '',
                'snippet': item.get('snippet') or '',
                '_url': item.get('url'),
                'record_id': item.get('record_id'),
            })
        return rows

    QUERIES['qf.search'] = _search
    QUERIES['qf.search.rows'] = _rows
    QUERIES['qf.search.suggest'] = _suggest
    QUERIES['qf.search.status'] = lambda ctx, p: status()
    QUERIES['qf.search.health'] = lambda ctx, p: health()

# ---------------------------------------------------------------------------
# Facets
# ---------------------------------------------------------------------------

def compute_facets(spec: dict, context: dict, params: dict) -> list[dict]:
    """Compute facet counts for a declarative query spec.

    Spec format (on query spec or view):
      facets:
        - {field: status, label: Status, param: status}
        - {field: category, label: Category, param: category, options: [...]}
    """
    facets = spec.get('facets') or []
    if not facets:
        return []
    from hms.services.qf_language import _model, _query_filter, _filter_clause, catalog_choices
    model = _model(spec['model'])
    results = []
    for facet in facets:
        if not isinstance(facet, dict):
            continue
        field_name = facet.get('field')
        if not field_name:
            continue
        column = getattr(model, field_name, None)
        if column is None:
            # try dotted via _path
            from hms.services.qf_language import _path
            column = _path(model, field_name)
        if column is None:
            continue
        param = facet.get('param') or field_name
        # base query applies all filters EXCEPT this facet's own param
        query = db.session.query(column, db.func.count())
        for item in spec.get('filters') or []:
            if item.get('param') == param:
                continue
            query = _query_filter(query, item, model, context, params)
        # also apply fixed where
        for key, value in (spec.get('where') or {}).items():
            col = getattr(model, key, None)
            if col is not None:
                query = query.filter(col == value)
        query = query.group_by(column).order_by(db.func.count().desc())
        rows = []
        for value, count in query.all():
            if value in (None, ''):
                continue
            rows.append({'value': str(value), 'label': str(value), 'count': int(count)})
        options = facet.get('options')
        if isinstance(options, dict) and options.get('catalog'):
            try:
                cat = catalog_choices(options)
            except Exception:
                cat = []
            by_value = {str(r['value']): r for r in rows}
            merged = []
            for opt in cat:
                val = str(opt.get('value'))
                if val in ('', 'all', None):
                    continue
                merged.append({
                    'value': val,
                    'label': opt.get('label') or val,
                    'count': int(by_value.get(val, {}).get('count', 0)),
                })
            # include any values not in catalog
            seen = {m['value'] for m in merged}
            for row in rows:
                if row['value'] not in seen:
                    merged.append(row)
            rows = merged
        elif isinstance(options, list):
            by_value = {str(r['value']): r for r in rows}
            merged = []
            for opt in options:
                if isinstance(opt, dict):
                    val = str(opt.get('value', ''))
                    label = opt.get('label') or val
                else:
                    val = str(opt)
                    label = val
                if val == '':
                    continue
                merged.append({'value': val, 'label': label,
                               'count': int(by_value.get(val, {}).get('count', 0))})
            seen = {m['value'] for m in merged}
            for row in rows:
                if row['value'] not in seen:
                    merged.append(row)
            rows = merged
        results.append({
            'field': field_name,
            'label': facet.get('label') or field_name.replace('_', ' ').title(),
            'param': param,
            'type': facet.get('type', 'select'),
            'rows': rows,
        })
    return results
