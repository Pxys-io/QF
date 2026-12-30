"""Generic QF search index (SQLite FTS5) and faceted search primitives.

Search indexes are declared in page/shared YAML as ``search_indexes:`` maps.
The engine owns indexing, sync hooks, rebuild and permission-filtered query.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from flask import has_request_context, url_for
from sqlalchemy import text

from hms.extensions import db

INDEX_DEFS: dict[str, dict] = {}


def _now() -> str:
    return datetime.utcnow().isoformat(timespec='seconds')


def _is_sqlite() -> bool:
    try:
        return db.engine.dialect.name == 'sqlite'
    except Exception:
        return False


def _safe_ident(name: str) -> str:
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', str(name or '')):
        raise ValueError(f'Unsafe identifier: {name!r}')
    return str(name)


def _ensure_tables() -> None:
    """Create search tables when missing (SQLite FTS5 + doc table)."""
    if not _is_sqlite():
        # Minimal portable fallback table; FTS ranking is SQLite-first.
        db.session.execute(text(
            """
            CREATE TABLE IF NOT EXISTS qf_search_docs (
                id INTEGER PRIMARY KEY,
                index_key VARCHAR(120) NOT NULL,
                entity_type VARCHAR(120) NOT NULL,
                entity_id VARCHAR(120) NOT NULL,
                tenant_id VARCHAR(120),
                title TEXT,
                subtitle TEXT,
                body TEXT,
                url TEXT,
                permission VARCHAR(120),
                updated_at VARCHAR(40)
            )
            """
        ))
        db.session.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_qf_search_docs_key_eid "
            "ON qf_search_docs(index_key, entity_id)"
        ))
        db.session.commit()
        return
    db.session.execute(text(
        """
        CREATE TABLE IF NOT EXISTS qf_search_docs (
            id INTEGER PRIMARY KEY,
            index_key TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            tenant_id TEXT,
            title TEXT,
            subtitle TEXT,
            body TEXT,
            url TEXT,
            permission TEXT,
            updated_at TEXT
        )
        """
    ))
    db.session.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_qf_search_docs_key_eid "
        "ON qf_search_docs(index_key, entity_id)"
    ))
    db.session.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_qf_search_docs_entity "
        "ON qf_search_docs(entity_type)"
    ))
    # Standalone FTS5 table (we manage content manually for portability).
    db.session.execute(text(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS qf_search_fts USING fts5(
            index_key, entity_type, entity_id, title, subtitle, body,
            tokenize='unicode61'
        )
        """
    ))
    db.session.commit()


def register_search_indexes(document: dict) -> None:
    """Collect ``search_indexes`` declarations from a loaded YAML document."""
    defs = document.get('search_indexes') or {}
    if not isinstance(defs, dict):
        return
    for key, spec in defs.items():
        if not isinstance(spec, dict):
            continue
        item = dict(spec)
        item.setdefault('key', key)
        item.setdefault('entity_type', key)
        INDEX_DEFS[key] = item


def clear_search_indexes() -> None:
    INDEX_DEFS.clear()


def _model(name: str):
    from hms.services.qf_models import get_model
    return get_model(name)


def _field_value(record, field: str):
    if record is None or not field:
        return None
    value = record
    for part in str(field).split('.'):
        if value is None:
            return None
        if isinstance(value, dict):
            value = value.get(part)
        else:
            value = getattr(value, part, None)
    return value


def _stringify(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except Exception:
            return str(value)
    return str(value)


def _render_url(spec: dict, record) -> str:
    url = spec.get('url')
    if isinstance(url, str) and url:
        return url
    page = spec.get('page')
    if not page:
        return ''
    params = {}
    for key, field in (spec.get('params') or {}).items():
        params[key] = _stringify(_field_value(record, field))
    tab = spec.get('tab')
    subtab = spec.get('subtab')
    try:
        if has_request_context():
            if tab and subtab:
                return url_for('pages.subtab', key=page, tab_key=tab,
                               subtab_key=subtab, **params)
            if tab:
                return url_for('pages.tab', key=page, tab_key=tab, **params)
            return url_for('pages.page', key=page, **params)
    except Exception:
        pass
    # Fallback stable path (used in tests/CLI without request context).
    base = f'/q/{page}'
    if tab:
        base += f'/{tab}'
    if subtab:
        base += f'/{subtab}'
    if params:
        from urllib.parse import urlencode
        base += '?' + urlencode(params)
    return base


def _join_fields(record, spec) -> str:
    if isinstance(spec, list):
        parts = []
        for field in spec:
            v = _stringify(_field_value(record, field)).strip()
            if v:
                parts.append(v)
        return ' '.join(parts)
    if isinstance(spec, str):
        return _stringify(_field_value(record, spec)).strip()
    return ''


def _doc_for_record(index_key: str, spec: dict, record) -> dict | None:
    if record is None:
        return None
    entity_id = _field_value(record, spec.get('id_field', 'id'))
    if entity_id in (None, ''):
        return None
    fields = spec.get('fields') or []
    body_parts = []
    for field in fields:
        value = _stringify(_field_value(record, field)).strip()
        if value:
            body_parts.append(value)
    title = _join_fields(record, spec.get('title', 'name')).strip()
    subtitle = _join_fields(record, spec.get('subtitle', '')).strip()
    if not title:
        title = subtitle or f"{spec.get('entity_type', index_key)} #{entity_id}"
    tenant_scope = spec.get('tenant_scope')
    tenant_id = _stringify(_field_value(record, tenant_scope)).strip() if tenant_scope else None
    if tenant_id == '':
        tenant_id = None
    return {
        'index_key': index_key,
        'entity_type': spec.get('entity_type', index_key),
        'entity_id': str(entity_id),
        'tenant_id': tenant_id,
        'title': title,
        'subtitle': subtitle,
        'body': ' '.join(body_parts),
        'url': _render_url(spec, record),
        'permission': spec.get('permission'),
        'updated_at': _now(),
    }


def _delete_doc_rows(index_key: str, entity_id: str) -> None:
    # Remove from FTS then doc table.
    if _is_sqlite():
        db.session.execute(text(
            "DELETE FROM qf_search_fts WHERE index_key = :k AND entity_id = :eid"
        ), {'k': index_key, 'eid': str(entity_id)})
    db.session.execute(text(
        "DELETE FROM qf_search_docs WHERE index_key = :k AND entity_id = :eid"
    ), {'k': index_key, 'eid': str(entity_id)})


def _upsert_doc(doc: dict) -> None:
    _ensure_tables()
    _delete_doc_rows(doc['index_key'], doc['entity_id'])
    db.session.execute(text(
        """
        INSERT INTO qf_search_docs
            (index_key, entity_type, entity_id, tenant_id, title, subtitle, body, url, permission, updated_at)
        VALUES
            (:index_key, :entity_type, :entity_id, :tenant_id, :title, :subtitle, :body, :url, :permission, :updated_at)
        """
    ), doc)
    if _is_sqlite():
        db.session.execute(text(
            """
            INSERT INTO qf_search_fts(index_key, entity_type, entity_id, title, subtitle, body)
            VALUES (:index_key, :entity_type, :entity_id, :title, :subtitle, :body)
            """
        ), doc)
    db.session.commit()


def index_record(index_key: str, record) -> None:
    spec = INDEX_DEFS.get(index_key)
    if not spec:
        return
    doc = _doc_for_record(index_key, spec, record)
    if doc is None:
        return
    _upsert_doc(doc)


def delete_index_record(index_key: str, entity_id: Any) -> None:
    if index_key not in INDEX_DEFS:
        # Still try delete by key for stale cleanup.
        pass
    _ensure_tables()
    _delete_doc_rows(index_key, str(entity_id))
    db.session.commit()


def sync_model_record(model_name: str, record, *, deleted: bool = False) -> None:
    """Sync or delete a record for any indexes targeting model_name."""
    for key, spec in INDEX_DEFS.items():
        if spec.get('model') != model_name:
            continue
        entity_id = _field_value(record, spec.get('id_field', 'id'))
        if entity_id in (None, ''):
            continue
        if deleted:
            delete_index_record(key, entity_id)
        else:
            index_record(key, record)


def rebuild_index(index_key: str | None = None) -> dict:
    """Rebuild one or all search indexes from source models."""
    _ensure_tables()
    keys = [index_key] if index_key else list(INDEX_DEFS.keys())
    counts = {}
    for key in keys:
        spec = INDEX_DEFS.get(key)
        if not spec:
            continue
        # Clear existing rows for key.
        if _is_sqlite():
            db.session.execute(text("DELETE FROM qf_search_fts WHERE index_key = :k"), {'k': key})
        db.session.execute(text("DELETE FROM qf_search_docs WHERE index_key = :k"), {'k': key})
        db.session.commit()
        model = _model(spec.get('model'))
        if model is None:
            counts[key] = 0
            continue
        query = db.session.query(model)
        # optional base filters
        for filt in spec.get('filters') or []:
            field = filt.get('field')
            op = filt.get('op', 'eq')
            value = filt.get('value')
            if hasattr(model, field):
                col = getattr(model, field)
                if op == 'eq':
                    query = query.filter(col == value)
        n = 0
        for record in query.all():
            doc = _doc_for_record(key, spec, record)
            if not doc:
                continue
            db.session.execute(text(
                """
                INSERT INTO qf_search_docs
                    (index_key, entity_type, entity_id, tenant_id, title, subtitle, body, url, permission, updated_at)
                VALUES
                    (:index_key, :entity_type, :entity_id, :tenant_id, :title, :subtitle, :body, :url, :permission, :updated_at)
                """
            ), doc)
            if _is_sqlite():
                db.session.execute(text(
                    """
                    INSERT INTO qf_search_fts(index_key, entity_type, entity_id, title, subtitle, body)
                    VALUES (:index_key, :entity_type, :entity_id, :title, :subtitle, :body)
                    """
                ), doc)
            n += 1
        db.session.commit()
        counts[key] = n
    return {'rebuilt': counts, 'total': sum(counts.values())}


def _fts_match_query(term: str) -> str:
    # Escape FTS syntax: split into tokens and quote each.
    tokens = re.findall(r'[\w]+', term, flags=re.UNICODE)
    if not tokens:
        return ''
    # prefix match for last token for autocomplete feel
    parts = [f'"{t}"' for t in tokens[:-1]]
    last = tokens[-1].replace('"', '')
    parts.append(f'"{last}"*')
    return ' '.join(parts)


def search(context: dict, params: dict | None = None) -> dict:
    """Global search across registered indexes with permission/tenant filtering."""
    params = params or {}
    q = str(params.get('q') or params.get('query') or '').strip()
    limit = params.get('limit') or params.get('per_page') or 20
    try:
        limit = max(1, min(int(limit), 100))
    except Exception:
        limit = 20
    offset = params.get('offset') or 0
    try:
        offset = max(0, int(offset))
    except Exception:
        offset = 0
    entity_type = (params.get('type') or params.get('entity_type') or '').strip()
    if not q:
        return {'q': q, 'results': [], 'groups': [], 'total': 0, 'limit': limit, 'offset': offset}

    _ensure_tables()
    actor = (context or {}).get('actor')
    from hms.utils import has_permission

    # Build allowed index keys by permission
    allowed_keys = []
    for key, spec in INDEX_DEFS.items():
        perm = spec.get('permission')
        if perm and not has_permission(actor, perm):
            continue
        allowed_keys.append(key)
    if not allowed_keys:
        return {'q': q, 'results': [], 'groups': [], 'total': 0, 'limit': limit, 'offset': offset}

    rows = []
    if _is_sqlite():
        match = _fts_match_query(q)
        if not match:
            return {'q': q, 'results': [], 'groups': [], 'total': 0, 'limit': limit, 'offset': offset}
        # Filter by allowed keys
        placeholders = ','.join([f':k{i}' for i in range(len(allowed_keys))])
        sql = f"""
            SELECT d.index_key, d.entity_type, d.entity_id, d.title, d.subtitle, d.body,
                   d.url, d.permission, d.updated_at,
                   snippet(qf_search_fts, 3, '<mark>', '</mark>', ' … ', 12) AS title_snippet,
                   snippet(qf_search_fts, 5, '<mark>', '</mark>', ' … ', 18) AS snippet,
                   bm25(qf_search_fts) AS rank
            FROM qf_search_fts
            JOIN qf_search_docs d
              ON d.index_key = qf_search_fts.index_key AND d.entity_id = qf_search_fts.entity_id
            WHERE qf_search_fts MATCH :match
              AND d.index_key IN ({placeholders})
        """
        p = {'match': match}
        for i, k in enumerate(allowed_keys):
            p[f'k{i}'] = k
        if entity_type:
            sql += " AND d.entity_type = :entity_type"
            p['entity_type'] = entity_type
        sql += " ORDER BY rank ASC, d.updated_at DESC LIMIT :limit OFFSET :offset"
        p['limit'] = limit
        p['offset'] = offset
        rows = db.session.execute(text(sql), p).mappings().all()
        # total
        count_sql = f"""
            SELECT COUNT(*) AS n
            FROM qf_search_fts
            JOIN qf_search_docs d
              ON d.index_key = qf_search_fts.index_key AND d.entity_id = qf_search_fts.entity_id
            WHERE qf_search_fts MATCH :match
              AND d.index_key IN ({placeholders})
        """
        cp = {'match': match}
        for i, k in enumerate(allowed_keys):
            cp[f'k{i}'] = k
        if entity_type:
            count_sql += " AND d.entity_type = :entity_type"
            cp['entity_type'] = entity_type
        total = int(db.session.execute(text(count_sql), cp).scalar() or 0)
    else:
        # Fallback: simple LIKE
        like = f'%{q}%'
        placeholders = ','.join([f':k{i}' for i in range(len(allowed_keys))])
        sql = f"""
            SELECT index_key, entity_type, entity_id, title, subtitle, body, url, permission, updated_at,
                   title AS title_snippet, body AS snippet, 0 AS rank
            FROM qf_search_docs
            WHERE index_key IN ({placeholders})
              AND (title LIKE :like OR subtitle LIKE :like OR body LIKE :like)
        """
        p = {'like': like}
        for i, k in enumerate(allowed_keys):
            p[f'k{i}'] = k
        if entity_type:
            sql += " AND entity_type = :entity_type"
            p['entity_type'] = entity_type
        count_sql = "SELECT COUNT(*) FROM (" + sql + ") t"
        sql += " ORDER BY updated_at DESC LIMIT :limit OFFSET :offset"
        p['limit'] = limit
        p['offset'] = offset
        total = int(db.session.execute(text(count_sql), {k:v for k,v in p.items() if k not in ('limit','offset')}).scalar() or 0)
        rows = db.session.execute(text(sql), p).mappings().all()

    results = []
    for row in rows:
        r = dict(row)
        # defensive permission check (in case stale index rows)
        perm = r.get('permission')
        if perm and not has_permission(actor, perm):
            continue
        results.append({
            'index_key': r.get('index_key'),
            'entity_type': r.get('entity_type'),
            'entity_id': r.get('entity_id'),
            'title': r.get('title'),
            'subtitle': r.get('subtitle'),
            'snippet': r.get('snippet') or '',
            'title_snippet': r.get('title_snippet') or r.get('title') or '',
            'url': r.get('url') or '',
            'updated_at': r.get('updated_at'),
        })

    # group by entity type
    groups_map = {}
    for r in results:
        et = r['entity_type']
        groups_map.setdefault(et, {'entity_type': et, 'label': et.replace('_', ' ').title(), 'count': 0, 'items': []})
        groups_map[et]['count'] += 1
        groups_map[et]['items'].append(r)

    return {
        'q': q,
        'results': results,
        'groups': list(groups_map.values()),
        'total': total,
        'limit': limit,
        'offset': offset,
    }


def suggest(context: dict, params: dict | None = None) -> dict:
    """Autocomplete suggestions (lightweight global search)."""
    params = dict(params or {})
    params.setdefault('limit', 8)
    result = search(context, params)
    # compact suggestions
    suggestions = []
    for r in result.get('results', []):
        suggestions.append({
            'label': r.get('title'),
            'subtitle': r.get('subtitle'),
            'entity_type': r.get('entity_type'),
            'url': r.get('url'),
            'id': r.get('entity_id'),
        })
    return {'q': result.get('q', ''), 'suggestions': suggestions, 'groups': result.get('groups', [])}


def status() -> dict:
    """Index health/status."""
    _ensure_tables()
    doc_count = int(db.session.execute(text("SELECT COUNT(*) FROM qf_search_docs")).scalar() or 0)
    by_key = db.session.execute(text(
        "SELECT index_key, COUNT(*) AS n FROM qf_search_docs GROUP BY index_key ORDER BY index_key"
    )).mappings().all()
    return {
        'indexes': list(INDEX_DEFS.keys()),
        'registered': len(INDEX_DEFS),
        'documents': doc_count,
        'by_index': [dict(r) for r in by_key],
        'sqlite_fts5': _is_sqlite(),
    }
