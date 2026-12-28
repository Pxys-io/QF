"""Generic QF search index (metadata-driven, SQLite FTS5 backend).

Search definitions live in page YAML as a top-level ``search:`` block (dict or
list). The runtime discovers them, builds a document per indexed record and
stores it in ``qf_search_docs`` plus a SQLite FTS5 shadow table when available.

No page-specific code: the definition owns the model, fields, title/subtitle
expressions, deep-link target, permission and tenant scope.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from flask import has_request_context, url_for
from sqlalchemy import text

from hms.extensions import db
from hms.services.qf_language import QFLanguageError, _lookup, _model, safe_eval

SEARCH_DOCS_TABLE = 'qf_search_docs'
SEARCH_FTS_TABLE = 'qf_search_fts'


# ---------------------------------------------------------------------------
# spec discovery
# ---------------------------------------------------------------------------

def _normalize_spec(spec: dict, page_key: str | None = None) -> dict:
    spec = dict(spec)
    spec.setdefault('page', page_key)
    spec['key'] = str(spec.get('key') or spec.get('model') or spec.get('page') or '')
    spec['model'] = str(spec.get('model') or '')
    spec['fields'] = [str(f) for f in (spec.get('fields') or [])]
    spec.setdefault('title', spec.get('title_field') or 'name')
    spec.setdefault('params', {})
    spec.setdefault('permission', None)
    spec.setdefault('tenant_scope', None)
    spec.setdefault('label', spec.get('label') or spec.get('name') or spec['key'])
    return spec


def _iter_search_specs() -> list[dict]:
    """Collect search specs from all registered page definitions."""
    from hms.services.pages import register_page_runtime
    specs: list[dict] = []
    seen: set[str] = set()
    for data in register_page_runtime():
        raw = data.get('search')
        if not raw:
            continue
        items = raw if isinstance(raw, list) else [raw]
        page_key = data.get('key')
        for item in items:
            if not isinstance(item, dict):
                continue
            spec = _normalize_spec(item, page_key)
            key = spec['key']
            if not key or key in seen:
                continue
            seen.add(key)
            specs.append(spec)
    return specs


def search_specs() -> list[dict]:
    return _iter_search_specs()


def spec_for_model(model_name: str) -> list[dict]:
    return [s for s in _iter_search_specs() if s.get('model') == model_name]


def spec_by_key(key: str) -> dict | None:
    for spec in _iter_search_specs():
        if spec.get('key') == key:
            return spec
    return None


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------

def _engine():
    return db.session.get_bind()


def _is_sqlite() -> bool:
    try:
        return _engine().dialect.name == 'sqlite'
    except Exception:
        return False


_storage_ready = False

def ensure_index_storage(*, commit: bool = False) -> None:
    """Create doc table and standalone FTS5 shadow table if missing."""
    global _storage_ready
    if _storage_ready:
        return
    engine = _engine()
    dialect = engine.dialect.name
    if dialect == 'sqlite':
        db.session.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {SEARCH_DOCS_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                index_key TEXT NOT NULL,
                model TEXT NOT NULL,
                record_id TEXT NOT NULL,
                tenant TEXT,
                title TEXT,
                subtitle TEXT,
                url TEXT,
                permission TEXT,
                payload_json TEXT,
                search_text TEXT,
                updated_at TEXT
            )
        """))
        db.session.execute(text(f"""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_qf_search_docs_key_record
            ON {SEARCH_DOCS_TABLE}(index_key, record_id)
        """))
        try:
            db.session.execute(text(f"""
                CREATE VIRTUAL TABLE IF NOT EXISTS {SEARCH_FTS_TABLE}
                USING fts5(index_key, record_id, title, subtitle, search_text)
            """))
        except Exception:
            db.session.rollback()
            db.session.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {SEARCH_DOCS_TABLE} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    index_key TEXT NOT NULL,
                    model TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    tenant TEXT,
                    title TEXT,
                    subtitle TEXT,
                    url TEXT,
                    permission TEXT,
                    payload_json TEXT,
                    search_text TEXT,
                    updated_at TEXT
                )
            """))
            db.session.execute(text(f"""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_qf_search_docs_key_record
                ON {SEARCH_DOCS_TABLE}(index_key, record_id)
            """))
    else:
        id_col = 'BIGSERIAL PRIMARY KEY' if dialect == 'postgresql' else 'INTEGER PRIMARY KEY AUTOINCREMENT'
        db.session.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {SEARCH_DOCS_TABLE} (
                id {id_col},
                index_key VARCHAR(120) NOT NULL,
                model VARCHAR(120) NOT NULL,
                record_id VARCHAR(120) NOT NULL,
                tenant VARCHAR(120),
                title TEXT,
                subtitle TEXT,
                url TEXT,
                permission VARCHAR(200),
                payload_json TEXT,
                search_text TEXT,
                updated_at VARCHAR(40)
            )
        """))
        try:
            db.session.execute(text(f"""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_qf_search_docs_key_record
                ON {SEARCH_DOCS_TABLE}(index_key, record_id)
            """))
        except Exception:
            db.session.rollback()
        if dialect == 'postgresql':
            try:
                db.session.execute(text(f"""
                    CREATE INDEX IF NOT EXISTS ix_qf_search_docs_tsv
                    ON {SEARCH_DOCS_TABLE}
                    USING GIN (to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(subtitle,'') || ' ' || coalesce(search_text,'')))
                """))
            except Exception:
                db.session.rollback()
    if commit:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
    else:
        try:
            db.session.flush()
        except Exception:
            db.session.rollback()
            raise
    _storage_ready = True


def _fts_available() -> bool:
    if not _is_sqlite():
        return False
    try:
        db.session.execute(text(f"SELECT 1 FROM {SEARCH_FTS_TABLE} LIMIT 0"))
        return True
    except Exception:
        db.session.rollback()
        return False


# ---------------------------------------------------------------------------
# document building
# ---------------------------------------------------------------------------

def _stringify(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            return str(value)
    return str(value)


def _eval_text(expr: Any, record, context: dict) -> str:
    if expr is None:
        return ''
    if isinstance(expr, str):
        # template {{ field.path }} or plain field path
        if '{{' in expr:
            def repl(match):
                path = match.group(1).strip()
                value = _lookup(record, path)
                if value is None and isinstance(record, dict):
                    value = record.get(path)
                return _stringify(value)
            return re.sub(r'\{\{\s*([^}]+?)\s*\}\}', repl, expr).strip()
        # treat as field path if it looks like one
        if re.match(r'^[A-Za-z_][A-Za-z0-9_.]*$', expr):
            value = _lookup(record, expr)
            if value is None and isinstance(record, dict):
                value = record.get(expr)
            # if not found as attribute, treat literal only when no dot and no match
            if value is None and '.' not in expr:
                # could be a literal label or a missing field; prefer field value
                attr = getattr(record, expr, None)
                if attr is None:
                    # fall back to literal string
                    return expr
            return _stringify(value)
        return expr
    return _stringify(expr)


def _build_url(spec: dict, record) -> str:
    page = spec.get('page')
    tab = spec.get('tab')
    params_spec = spec.get('params') or {}
    params = {}
    for key, source in params_spec.items():
        if isinstance(source, str):
            params[key] = _lookup(record, source)
            if params[key] is None and isinstance(record, dict):
                params[key] = record.get(source)
        else:
            params[key] = source
    params = {k: v for k, v in params.items() if v not in (None, '')}
    if not page:
        return ''
    if not has_request_context():
        # deterministic fallback for tests/CLI
        base = f"/q/{page}"
        if tab:
            base += f"/{tab}"
        if params:
            from urllib.parse import urlencode
            base += '?' + urlencode(params)
        return base
    try:
        if tab:
            return url_for('pages.tab', key=page, tab_key=tab, **params)
        return url_for('pages.page', key=page, **params)
    except Exception:
        return ''


def _tenant_value(spec: dict, record) -> str | None:
    scope = spec.get('tenant_scope')
    if not scope:
        return None
    if isinstance(scope, str):
        value = _lookup(record, scope)
        return None if value in (None, '') else str(value)
    if isinstance(scope, dict):
        field = scope.get('field') or scope.get('param')
        if field:
            value = _lookup(record, field)
            return None if value in (None, '') else str(value)
    return None


def build_document(spec: dict, record) -> dict:
    ctx = {'record': record, 'row': record}
    title = _eval_text(spec.get('title'), record, ctx) or str(getattr(record, 'id', ''))
    subtitle = _eval_text(spec.get('subtitle'), record, ctx)
    parts = [title, subtitle]
    for field in spec.get('fields') or []:
        value = _lookup(record, field)
        if value is None and isinstance(record, dict):
            value = record.get(field)
        text_value = _stringify(value)
        if text_value:
            parts.append(text_value)
    # include payload extras for display/debug (not internal IDs)
    payload = {}
    for field in spec.get('fields') or []:
        value = _lookup(record, field)
        if value is None and isinstance(record, dict):
            value = record.get(field)
        if value not in (None, ''):
            payload[field] = _stringify(value)
    return {
        'index_key': spec['key'],
        'model': spec['model'],
        'record_id': str(getattr(record, 'id', '')),
        'tenant': _tenant_value(spec, record),
        'title': title,
        'subtitle': subtitle,
        'url': _build_url(spec, record),
        'permission': spec.get('permission') or '',
        'payload_json': json.dumps(payload, ensure_ascii=False, default=str),
        'search_text': ' '.join(p for p in parts if p).strip(),
        'updated_at': datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# indexing
# ---------------------------------------------------------------------------

def _delete_fts_row(index_key: str, record_id: str) -> None:
    if not _fts_available():
        return
    db.session.execute(
        text(f"DELETE FROM {SEARCH_FTS_TABLE} WHERE index_key = :k AND record_id = :r"),
        {'k': str(index_key), 'r': str(record_id)})


def _insert_fts_row(doc: dict) -> None:
    if not _fts_available():
        return
    db.session.execute(
        text(f"""INSERT INTO {SEARCH_FTS_TABLE}(index_key, record_id, title, subtitle, search_text)
                 VALUES (:index_key, :record_id, :title, :subtitle, :search_text)"""),
        {k: doc.get(k) for k in ('index_key', 'record_id', 'title', 'subtitle', 'search_text')})


def upsert_document(doc: dict, *, commit: bool = False) -> None:
    ensure_index_storage(commit=commit)
    params = {k: doc.get(k) for k in (
        'index_key', 'model', 'record_id', 'tenant', 'title', 'subtitle',
        'url', 'permission', 'payload_json', 'search_text', 'updated_at')}
    existing = db.session.execute(
        text(f"SELECT id FROM {SEARCH_DOCS_TABLE} WHERE index_key=:index_key AND record_id=:record_id"),
        {'index_key': params['index_key'], 'record_id': params['record_id']}).fetchone()
    if existing:
        db.session.execute(text(f"""
            UPDATE {SEARCH_DOCS_TABLE}
            SET model=:model, tenant=:tenant, title=:title, subtitle=:subtitle,
                url=:url, permission=:permission, payload_json=:payload_json,
                search_text=:search_text, updated_at=:updated_at
            WHERE index_key=:index_key AND record_id=:record_id
        """), params)
    else:
        db.session.execute(text(f"""
            INSERT INTO {SEARCH_DOCS_TABLE}
                (index_key, model, record_id, tenant, title, subtitle, url, permission, payload_json, search_text, updated_at)
            VALUES (:index_key, :model, :record_id, :tenant, :title, :subtitle, :url, :permission, :payload_json, :search_text, :updated_at)
        """), params)
    _delete_fts_row(params['index_key'], params['record_id'])
    _insert_fts_row(params)
    if commit:
        db.session.commit()
    else:
        db.session.flush()


def delete_document(index_key: str, record_id: Any, *, commit: bool = False) -> None:
    ensure_index_storage(commit=commit)
    key = str(index_key)
    rid = str(record_id)
    db.session.execute(
        text(f"DELETE FROM {SEARCH_DOCS_TABLE} WHERE index_key=:k AND record_id=:r"),
        {'k': key, 'r': rid})
    _delete_fts_row(key, rid)
    if commit:
        db.session.commit()
    else:
        db.session.flush()


def index_record(spec: dict, record, *, commit: bool = False) -> None:
    if record is None:
        return
    doc = build_document(spec, record)
    if not doc.get('record_id') or doc['record_id'] == 'None':
        return
    upsert_document(doc, commit=commit)


def remove_record(spec: dict, record_id: Any, *, commit: bool = False) -> None:
    delete_document(spec['key'], record_id, commit=commit)


def rebuild_index(index_key: str | None = None) -> dict:
    """Rebuild one or all search indexes from source records."""
    ensure_index_storage()
    specs = _iter_search_specs()
    if index_key:
        specs = [s for s in specs if s.get('key') == index_key]
    counts: dict[str, int] = {}
    # clear selected indexes
    for spec in specs:
        db.session.execute(text(f"DELETE FROM {SEARCH_DOCS_TABLE} WHERE index_key=:k"), {'k': spec['key']})
        if _fts_available():
            db.session.execute(text(f"DELETE FROM {SEARCH_FTS_TABLE} WHERE index_key=:k"), {'k': spec['key']})
    db.session.commit()
    for spec in specs:
        model = _model(spec['model'])
        if model is None:
            counts[spec['key']] = 0
            continue
        rows = db.session.query(model).all()
        n = 0
        for record in rows:
            doc = build_document(spec, record)
            if not doc.get('record_id') or doc['record_id'] == 'None':
                continue
            params = {k: doc.get(k) for k in (
                'index_key', 'model', 'record_id', 'tenant', 'title', 'subtitle',
                'url', 'permission', 'payload_json', 'search_text', 'updated_at')}
            db.session.execute(text(f"""
                INSERT INTO {SEARCH_DOCS_TABLE}
                    (index_key, model, record_id, tenant, title, subtitle, url, permission, payload_json, search_text, updated_at)
                VALUES (:index_key, :model, :record_id, :tenant, :title, :subtitle, :url, :permission, :payload_json, :search_text, :updated_at)
            """), params)
            _insert_fts_row(params)
            n += 1
        db.session.commit()
        counts[spec['key']] = n
    return {'rebuilt': counts, 'total': sum(counts.values())}


def sync_for_model(model_name: str, record_id: Any = None, operation: str = 'upsert',
                   record=None, *, commit: bool = False) -> None:
    """Sync search docs for a model after a write."""
    specs = spec_for_model(model_name)
    if not specs:
        return
    ensure_index_storage(commit=commit)
    for spec in specs:
        if operation in ('delete', 'soft_delete'):
            if record_id is not None:
                remove_record(spec, record_id, commit=commit)
            continue
        target = record
        if target is None and record_id is not None:
            model = _model(model_name)
            if model is not None:
                try:
                    target = db.session.get(model, int(record_id))
                except Exception:
                    target = None
        if target is None:
            continue
        # respect soft-delete flags if present
        if getattr(target, 'is_deleted', False) or getattr(target, 'deleted_at', None):
            remove_record(spec, getattr(target, 'id', record_id), commit=commit)
            continue
        index_record(spec, target, commit=commit)


def sync_for_command(spec: dict, result: dict, data: dict, operation: str, record=None, *, commit: bool = False) -> None:
    """Hook called after a command spec executes."""
    model_name = spec.get('model')
    if not model_name or not isinstance(model_name, str):
        return
    record_id = None
    if isinstance(result, dict):
        record_id = result.get('id')
    if record_id is None:
        lookup = spec.get('lookup') or {}
        param = lookup.get('param') or 'id'
        record_id = data.get(param)
    try:
        sync_for_model(model_name, record_id=record_id, operation=operation, record=record, commit=commit)
    except Exception:
        # never break the write path because of indexing
        try:
            db.session.rollback()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------

def _escape_fts_query(raw: str) -> str:
    """Convert user text to a safe FTS5 MATCH query (token prefix match)."""
    # Keep alphanumerics and basic unicode word chars; drop FTS operators.
    tokens = re.findall(r'[\w]+', raw, flags=re.UNICODE)
    tokens = [t for t in tokens if t]
    if not tokens:
        return ''
    # Quote each token as a literal prefix term to avoid syntax errors.
    # "token"* is safe for FTS5.
    safe = []
    for token in tokens[:10]:  # limit tokens
        cleaned = token.replace('"', '')
        if cleaned:
            safe.append(f'"{cleaned}"*')
    return ' '.join(safe)


def _like_term(raw: str) -> str:
    return f"%{raw.strip()}%"


def _actor_can(actor, permission: str | None) -> bool:
    if not permission:
        return True
    from hms.utils import has_permission
    try:
        return bool(has_permission(actor, permission))
    except Exception:
        return False


def _row_to_result(row: dict, snippet: str | None = None) -> dict:
    payload = {}
    try:
        payload = json.loads(row.get('payload_json') or '{}')
    except Exception:
        payload = {}
    return {
        'index_key': row.get('index_key'),
        'model': row.get('model'),
        'record_id': row.get('record_id'),
        'title': row.get('title') or '',
        'subtitle': row.get('subtitle') or '',
        'url': row.get('url') or '',
        'snippet': snippet or row.get('subtitle') or '',
        'payload': payload,
    }


def search(query: str, actor=None, *, limit: int = 20, index_keys: list[str] | None = None,
           tenant: str | None = None, suggest: bool = False) -> dict:
    """Search indexed records. Returns grouped, permission-filtered results."""
    q = (query or '').strip()
    if not q:
        return {'query': '', 'groups': [], 'results': [], 'total': 0}
    limit = max(1, min(int(limit or 20), 50))
    ensure_index_storage()
    specs = _iter_search_specs()
    if index_keys:
        wanted = set(index_keys)
        specs = [s for s in specs if s.get('key') in wanted]
    allowed_specs = [s for s in specs if _actor_can(actor, s.get('permission'))]
    if not allowed_specs:
        return {'query': q, 'groups': [], 'results': [], 'total': 0}

    allowed_keys = [s['key'] for s in allowed_specs]
    spec_by = {s['key']: s for s in allowed_specs}
    rows: list[dict] = []

    if _fts_available():
        match = _escape_fts_query(q)
        if not match:
            return {'query': q, 'groups': [], 'results': [], 'total': 0}
        # FTS5 match + join docs for metadata/permission/tenant filtering.
        # Use parameterized query; MATCH term is safely escaped.
        sql = f"""
            SELECT d.index_key, d.model, d.record_id, d.tenant, d.title, d.subtitle,
                   d.url, d.permission, d.payload_json, d.search_text,
                   snippet({SEARCH_FTS_TABLE}, 4, '<mark>', '</mark>', ' … ', 12) AS snippet,
                   bm25({SEARCH_FTS_TABLE}) AS rank
            FROM {SEARCH_FTS_TABLE} f
            JOIN {SEARCH_DOCS_TABLE} d
              ON d.index_key = f.index_key AND d.record_id = f.record_id
            WHERE {SEARCH_FTS_TABLE} MATCH :match
        """
        params: dict[str, Any] = {'match': match}
        if tenant:
            sql += " AND d.tenant = :tenant"
            params['tenant'] = str(tenant)
        # filter to allowed keys
        placeholders = []
        for i, key in enumerate(allowed_keys):
            pname = f'k{i}'
            placeholders.append(f':{pname}')
            params[pname] = key
        sql += f" AND d.index_key IN ({', '.join(placeholders)})"
        sql += " ORDER BY rank ASC LIMIT :limit"
        params['limit'] = limit * max(1, len(allowed_keys))
        try:
            result = db.session.execute(text(sql), params)
            rows = [dict(r._mapping) for r in result.fetchall()]
        except Exception:
            db.session.rollback()
            rows = []
    if not rows:
        # Fallback: LIKE on docs table
        sql = f"""
            SELECT index_key, model, record_id, tenant, title, subtitle, url, permission, payload_json, search_text
            FROM {SEARCH_DOCS_TABLE}
            WHERE (LOWER(COALESCE(title,'')) LIKE LOWER(:like)
               OR LOWER(COALESCE(subtitle,'')) LIKE LOWER(:like)
               OR LOWER(COALESCE(search_text,'')) LIKE LOWER(:like))
        """
        params = {'like': _like_term(q)}
        if tenant:
            sql += " AND tenant = :tenant"
            params['tenant'] = str(tenant)
        placeholders = []
        for i, key in enumerate(allowed_keys):
            pname = f'k{i}'
            placeholders.append(f':{pname}')
            params[pname] = key
        sql += f" AND index_key IN ({', '.join(placeholders)})"
        sql += " ORDER BY updated_at DESC LIMIT :limit"
        params['limit'] = limit * max(1, len(allowed_keys))
        result = db.session.execute(text(sql), params)
        rows = [dict(r._mapping) for r in result.fetchall()]

    # permission / tenant-scope / limit enforcement
    filtered: list[dict] = []
    per_key_count: dict[str, int] = {}
    for row in rows:
        spec = spec_by.get(row.get('index_key'))
        if spec is None:
            continue
        if not _actor_can(actor, spec.get('permission') or row.get('permission')):
            continue
        # tenant scope: if spec declares tenant_scope, row must match requested tenant
        if spec.get('tenant_scope') and tenant and str(row.get('tenant') or '') != str(tenant):
            continue
        # enforce per-group and total limits
        key = row.get('index_key')
        per_key_count[key] = per_key_count.get(key, 0) + 1
        if per_key_count[key] > limit:
            continue
        item = _row_to_result(row, row.get('snippet'))
        item['label'] = spec.get('label') or key
        filtered.append(item)
        if len(filtered) >= limit:
            break

    # group by index_key
    groups: list[dict] = []
    grouped: dict[str, dict] = {}
    for item in filtered:
        key = item['index_key']
        if key not in grouped:
            spec = spec_by.get(key) or {}
            grouped[key] = {
                'key': key,
                'label': spec.get('label') or key,
                'model': spec.get('model'),
                'page': spec.get('page'),
                'results': [],
            }
            groups.append(grouped[key])
        grouped[key]['results'].append(item)

    return {
        'query': q,
        'groups': groups,
        'results': filtered,
        'total': len(filtered),
    }


def suggest(query: str, actor=None, *, limit: int = 8, tenant: str | None = None) -> dict:
    result = search(query, actor=actor, limit=limit, tenant=tenant, suggest=True)
    # flatten to suggestions
    suggestions = []
    for item in result.get('results', [])[:limit]:
        suggestions.append({
            'label': item.get('title') or '',
            'subtitle': item.get('subtitle') or '',
            'url': item.get('url') or '',
            'index_key': item.get('index_key'),
            'record_id': item.get('record_id'),
        })
    return {'query': result.get('query', ''), 'suggestions': suggestions}


def status() -> dict:
    ensure_index_storage()
    specs = _iter_search_specs()
    counts = {}
    for spec in specs:
        row = db.session.execute(
            text(f"SELECT COUNT(*) AS c FROM {SEARCH_DOCS_TABLE} WHERE index_key=:k"),
            {'k': spec['key']}).fetchone()
        counts[spec['key']] = int(row._mapping['c'] if row else 0)
    # total
    total_row = db.session.execute(text(f"SELECT COUNT(*) AS c FROM {SEARCH_DOCS_TABLE}")).fetchone()
    total = int(total_row._mapping['c'] if total_row else 0)
    return {
        'backend': 'sqlite-fts5' if _fts_available() else ('postgres-tsvector' if _engine().dialect.name == 'postgresql' else 'like-fallback'),
        'fts_available': _fts_available(),
        'specs': [{'key': s['key'], 'model': s.get('model'), 'label': s.get('label'),
                   'permission': s.get('permission'), 'fields': s.get('fields', [])}
                  for s in specs],
        'counts': counts,
        'total_documents': total,
    }
