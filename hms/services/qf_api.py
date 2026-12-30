"""Generated, metadata-driven REST/GraphQL/OpenAPI surface over QF."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from flask import current_app, g, request
from sqlalchemy import inspect as sa_inspect

from hms.extensions import db
from hms.models import User
from hms.services.qf_crud import require as crud_require
from hms.services.qf_rules import allowed as rule_allowed, field_allowed as field_rule_allowed, load_rules
from hms.services.qf_models import get_model, _class_name
from hms.utils import log_audit_event

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_DIR = Path(os.environ.get('QF_DB_DIR', str(PROJECT_ROOT / 'qf' / 'db')))
PAGE_DIRS = None

API_ENTITIES: dict[str, dict] = dict()
API_QUERIES: dict[str, dict] = dict()
API_COMMANDS: dict[str, dict] = dict()

_RATE_BUCKETS: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT = int(os.environ.get('QF_API_RATE_LIMIT', '1000'))
_RATE_WINDOW = int(os.environ.get('QF_API_RATE_WINDOW', '60'))


def _page_dirs():
    global PAGE_DIRS
    if PAGE_DIRS is not None:
        return PAGE_DIRS
    try:
        from hms.services.pages import PAGE_DIRS as dirs
        PAGE_DIRS = dirs
    except Exception:
        PAGE_DIRS = [str(PROJECT_ROOT / 'hms' / 'pages' / 'definitions')]
    return PAGE_DIRS


def _db_dir():
    return Path(os.environ.get('QF_DB_DIR', str(DEFAULT_DB_DIR)))


def _expose_all():
    return os.environ.get('QF_API_EXPOSE_ALL', '').lower() in ('1', 'true', 'yes')


def _api_meta(spec):
    if not isinstance(spec, dict):
        return None
    meta = spec.get('api')
    if meta is True:
        meta = {'enabled': True}
    if not isinstance(meta, dict):
        return None
    if not meta.get('enabled', False) and not _expose_all():
        return None
    return meta


def _methods(meta, default):
    methods = meta.get('methods') if isinstance(meta, dict) else None
    if not methods:
        return list(default)
    return [str(m).lower() for m in methods]


def register_api_runtime() -> None:
    API_ENTITIES.clear()
    API_QUERIES.clear()
    API_COMMANDS.clear()

    base = _db_dir()
    tables_dir = base / 'tables'
    if tables_dir.is_dir():
        import yaml
        for path in sorted(tables_dir.glob('*.yaml')):
            try:
                doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            except Exception:
                continue
            for name, spec in (doc.get('tables') or {}).items():
                meta = _api_meta(spec)
                if meta is None:
                    if not _expose_all():
                        continue
                    meta = {'enabled': True}
                API_ENTITIES[name] = {
                    'name': name,
                    'kind': 'entity',
                    'table': name,
                    'meta': meta or {'enabled': True},
                    'methods': _methods(meta, ['list', 'get', 'create', 'update', 'delete']),
                }

    import yaml
    for directory in _page_dirs():
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            if not name.endswith(('.yaml', '.yml')):
                continue
            path = os.path.join(directory, name)
            try:
                doc = yaml.safe_load(open(path, encoding='utf-8')) or {}
            except Exception:
                continue
            for qname, spec in (doc.get('queries') or {}).items():
                meta = _api_meta(spec)
                if meta is None:
                    if not _expose_all():
                        continue
                    meta = {'enabled': True}
                API_QUERIES[qname] = {
                    'name': qname,
                    'kind': 'query',
                    'spec': spec,
                    'meta': meta or {'enabled': True},
                    'methods': _methods(meta, ['execute']),
                }
            for cname, spec in (doc.get('commands') or {}).items():
                meta = _api_meta(spec)
                if meta is None:
                    if not _expose_all():
                        continue
                    meta = {'enabled': True}
                API_COMMANDS[cname] = {
                    'name': cname,
                    'kind': 'command',
                    'spec': spec,
                    'meta': meta or {'enabled': True},
                    'methods': ['execute'],
                }


def ensure_registered():
    if not API_ENTITIES and not API_QUERIES and not API_COMMANDS:
        register_api_runtime()


def enable_entity(name, methods=None):
    API_ENTITIES[name] = {
        'name': name, 'kind': 'entity', 'table': name,
        'meta': {'enabled': True}, 'methods': methods or ['list', 'get', 'create', 'update', 'delete'],
    }


def enable_query(name, spec=None, methods=None):
    API_QUERIES[name] = {
        'name': name, 'kind': 'query', 'spec': spec or {},
        'meta': {'enabled': True}, 'methods': methods or ['execute'],
    }


def enable_command(name, spec=None):
    API_COMMANDS[name] = {
        'name': name, 'kind': 'command', 'spec': spec or {},
        'meta': {'enabled': True}, 'methods': ['execute'],
    }


def _serializer():
    from itsdangerous import URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY') or 'dev-only-secret'
    return URLSafeTimedSerializer(secret, salt='qf-api')


def issue_token(user) -> str:
    return _serializer().dumps({'uid': user.id})


class AuthTokenError(PermissionError):
    # Bearer token was presented but is invalid/revoked/expired.
    pass


def resolve_actor():
    try:
        from flask_login import current_user
        if getattr(current_user, 'is_authenticated', False):
            return current_user
    except Exception:
        pass

    auth = request.headers.get('Authorization', '')
    token = None
    if auth.lower().startswith('bearer '):
        token = auth.split(' ', 1)[1].strip()
    if token is None:
        token = request.headers.get('X-API-Key')
    if token:
        # DB-backed personal access / service-account token (P0.2)
        try:
            from hms.services.qf_auth import resolve_bearer_token
            actor, token_row = resolve_bearer_token(token)
            if token_row is not None:
                # valid DB token: attach scopes for enforcement
                setattr(actor, '_qf_token_scopes', token_row.scopes or [])
                setattr(actor, '_qf_token_id', token_row.id)
                return actor
        except ValueError as exc:
            # token matched DB hash but is revoked/expired/inactive principal
            raise AuthTokenError(str(exc))
        except Exception:
            pass
        try:
            data = _serializer().loads(token, max_age=60 * 60 * 24 * 30)
            uid = data.get('uid')
            if uid is not None:
                user = db.session.get(User, int(uid))
                if user is not None and user.is_active:
                    return user
        except Exception:
            pass
        env_key = os.environ.get('QF_API_KEY') or os.environ.get('API_KEY')
        if env_key and token == env_key:
            from hms.models import User as U
            admin = U.query.filter_by(username='admin').first()
            if admin is not None:
                return admin
        if os.environ.get('QF_API_ALLOW_USERNAME_KEY', '').lower() in ('1', 'true', 'yes'):
            from hms.models import User as U
            user = U.query.filter_by(username=token).first()
            if user is not None and user.is_active:
                return user
    return None


def check_rate_limit(key: str) -> bool:
    now = time.time()
    bucket = _RATE_BUCKETS[key]
    cutoff = now - _RATE_WINDOW
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    if len(bucket) >= _RATE_LIMIT:
        return False
    bucket.append(now)
    return True


def _to_jsonable(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode('utf-8', errors='replace')
    if isinstance(value, dict):
        return {k: _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    return value


def model_columns(model):
    insp = sa_inspect(model)
    return [c.key for c in insp.mapper.column_attrs]


def _coerce(model, field, value):
    if value is None:
        return None
    try:
        col = getattr(model, field)
        coltype = col.property.columns[0].type
    except Exception:
        coltype = None
    typename = type(coltype).__name__.lower() if coltype is not None else ''
    if isinstance(value, str):
        low = value.lower()
        if 'bool' in typename:
            return low in ('1', 'true', 'yes', 'on', 'y')
        if 'int' in typename:
            try:
                return int(value)
            except ValueError:
                return value
        if 'float' in typename or 'numeric' in typename or 'decimal' in typename:
            try:
                return float(value)
            except ValueError:
                return value
        if 'date' in typename and 'time' not in typename:
            try:
                return date.fromisoformat(value)
            except ValueError:
                return value
        if 'datetime' in typename or 'timestamp' in typename:
            try:
                return datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                return value
    return value


def serialize_record(model, instance, actor=None, fields=None):
    table = getattr(model, '__tablename__', None)
    all_fields = model_columns(model)
    readable = []
    for f in all_fields:
        try:
            rules = load_rules().get('fields') or {}
            if f'{table}.{f}' in rules:
                if not field_rule_allowed(table, f, 'read', actor, resource=instance):
                    continue
        except Exception:
            pass
        readable.append(f)
    if fields:
        readable = [f for f in readable if f in fields]
    data = {}
    for f in readable:
        data[f] = _to_jsonable(getattr(instance, f, None))
    return data


def _apply_filters(query, model, params, actor):
    for key, value in (params or {}).items():
        if key in {'page', 'per_page', 'limit', 'offset', 'sort', 'order',
                   'orderby', 'fields', 'select', 'search', 'q', 'include', 'format'}:
            continue
        if '__' in key:
            field, op = key.rsplit('__', 1)
        else:
            field, op = key, 'eq'
        if not hasattr(model, field):
            continue
        col = getattr(model, field)
        if op == 'eq':
            query = query.filter(col == _coerce(model, field, value))
        elif op == 'ne':
            query = query.filter(col != _coerce(model, field, value))
        elif op in ('gt',):
            query = query.filter(col > _coerce(model, field, value))
        elif op in ('gte',):
            query = query.filter(col >= _coerce(model, field, value))
        elif op in ('lt',):
            query = query.filter(col < _coerce(model, field, value))
        elif op in ('lte',):
            query = query.filter(col <= _coerce(model, field, value))
        elif op in ('in',):
            vals = [v.strip() for v in str(value).split(',') if v.strip() != '']
            query = query.filter(col.in_([_coerce(model, field, v) for v in vals]))
        elif op in ('contains', 'icontains', 'like'):
            query = query.filter(col.ilike(f'%{value}%'))
        elif op in ('startswith',):
            query = query.filter(col.ilike(f'{value}%'))
    search = (params or {}).get('search') or (params or {}).get('q')
    if search:
        from sqlalchemy import or_
        text_cols = []
        for c in model_columns(model):
            try:
                t = getattr(model, c).property.columns[0].type
                tn = type(t).__name__.upper()
                if 'CHAR' in tn or 'TEXT' in tn or 'STRING' in tn:
                    text_cols.append(c)
            except Exception:
                pass
        if text_cols:
            clauses = [getattr(model, c).ilike(f'%{search}%') for c in text_cols]
            query = query.filter(or_(*clauses))
    return query


def _sort(query, model, params):
    sort = (params or {}).get('sort') or (params or {}).get('order') or (params or {}).get('orderby')
    if not sort:
        pk = _pk_name(model)
        if pk:
            sort = pk
        else:
            return query
    descending = False
    if isinstance(sort, str) and sort.startswith('-'):
        descending = True
        sort = sort[1:]
    if not hasattr(model, sort):
        return query
    col = getattr(model, sort)
    query = query.order_by(col.desc() if descending else col.asc())
    return query


def _pk_name(model):
    try:
        insp = sa_inspect(model)
        pks = insp.primary_key
        if pks:
            return pks[0].key
    except Exception:
        pass
    if hasattr(model, 'id'):
        return 'id'
    return None



def _model_for_entity(entity):
    from hms.services.qf_models import MODELS, get_model
    import hms.models as core_models
    for cls in list(MODELS.values()) + [v for v in core_models.__dict__.values() if isinstance(v, type)]:
        if getattr(cls, '__tablename__', None) == entity:
            return cls
    return get_model(_class_name(entity))


def list_records(entity, params, actor):
    ensure_registered()
    if entity not in API_ENTITIES:
        raise PermissionError('Entity not exposed')
    meta = API_ENTITIES[entity]
    if 'list' not in meta['methods']:
        raise PermissionError('Method not allowed')
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='entity', entity=entity, method='list')
    model = _model_for_entity(entity)
    if model is None:
        raise LookupError('Unknown entity')
    try:
        crud_require(entity, 'read', actor)
    except Exception as exc:
        raise PermissionError(str(exc))
    rules = (load_rules().get('rules') or {}).get(entity)
    table_has_rule = isinstance(rules, dict) and bool(rules.get('read'))

    if table_has_rule and not rule_allowed(entity, 'read', actor):
        raise PermissionError('You do not have permission to read this table.')

    query = db.session.query(model)
    query = _apply_filters(query, model, params or {}, actor)

    if table_has_rule:
        all_rows = query.all()
        filtered = [row for row in all_rows if rule_allowed(entity, 'read', actor, resource=row)]
        sort = (params or {}).get('sort') or (params or {}).get('order')
        if sort:
            descending = str(sort).startswith('-')
            key = str(sort).lstrip('-')
            if filtered and hasattr(filtered[0], key):
                filtered.sort(key=lambda r: (getattr(r, key, None) is None, getattr(r, key, None)), reverse=descending)
        total = len(filtered)
        page = int((params or {}).get('page', 1) or 1)
        per_page = int((params or {}).get('per_page', (params or {}).get('limit', 50)) or 50)
        per_page = max(1, min(per_page, 500))
        offset = int((params or {}).get('offset', 0) or 0)
        if 'page' in (params or {}) and 'offset' not in (params or {}):
            offset = (page - 1) * per_page
        items = filtered[offset:offset + per_page]
        pages = (total + per_page - 1) // per_page if per_page else 1
        fields = None
        if (params or {}).get('fields') or (params or {}).get('select'):
            fields = [x.strip() for x in str((params or {}).get('fields') or (params or {}).get('select')).split(',') if x.strip()]
        data = [serialize_record(model, r, actor, fields=fields) for r in items]
        return {'data': data, 'meta': {'page': page, 'per_page': per_page, 'total': total, 'pages': pages, 'offset': offset}}

    query = _sort(query, model, params or {})
    page = int((params or {}).get('page', 1) or 1)
    per_page = int((params or {}).get('per_page', (params or {}).get('limit', 50)) or 50)
    per_page = max(1, min(per_page, 500))
    offset = int((params or {}).get('offset', 0) or 0)
    if 'page' in (params or {}) and 'offset' not in (params or {}):
        offset = (page - 1) * per_page
    total = query.count()
    items = query.offset(offset).limit(per_page).all()
    pages = (total + per_page - 1) // per_page if per_page else 1
    fields = None
    if (params or {}).get('fields') or (params or {}).get('select'):
        fields = [x.strip() for x in str((params or {}).get('fields') or (params or {}).get('select')).split(',') if x.strip()]
    data = [serialize_record(model, r, actor, fields=fields) for r in items]
    return {'data': data, 'meta': {'page': page, 'per_page': per_page, 'total': total, 'pages': pages, 'offset': offset}}


def get_record(entity, record_id, actor):
    ensure_registered()
    if entity not in API_ENTITIES:
        raise PermissionError('Entity not exposed')
    meta = API_ENTITIES[entity]
    if 'get' not in meta['methods']:
        raise PermissionError('Method not allowed')
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='entity', entity=entity, method='get')
    model = _model_for_entity(entity)
    if model is None:
        raise LookupError('Unknown entity')
    try:
        crud_require(entity, 'read', actor)
    except Exception as exc:
        raise PermissionError(str(exc))
    pk = _pk_name(model)
    instance = db.session.query(model).filter(getattr(model, pk) == record_id).first()
    if instance is None:
        raise LookupError('Not found')
    rules = (load_rules().get('rules') or {}).get(entity)
    table_has_rule = isinstance(rules, dict) and bool(rules.get('read'))
    if table_has_rule and not rule_allowed(entity, 'read', actor, resource=instance):
        raise PermissionError('You do not have permission to read this record.')
    return serialize_record(model, instance, actor)


def create_record(entity, payload, actor):
    ensure_registered()
    if entity not in API_ENTITIES:
        raise PermissionError('Entity not exposed')
    meta = API_ENTITIES[entity]
    if 'create' not in meta['methods']:
        raise PermissionError('Method not allowed')
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='entity', entity=entity, method='create')
    model = _model_for_entity(entity)
    if model is None:
        raise LookupError('Unknown entity')
    try:
        crud_require(entity, 'create', actor)
    except Exception as exc:
        raise PermissionError(str(exc))
    rules = (load_rules().get('rules') or {}).get(entity)
    table_has_rule = isinstance(rules, dict) and bool(rules.get('create'))
    if table_has_rule and not rule_allowed(entity, 'create', actor, data=payload or {}):
        raise PermissionError('You do not have permission to create this record.')
    for field in (payload or {}):
        if field not in model_columns(model):
            raise ValueError(f'Unknown field {field}')
        field_rules = (load_rules().get('fields') or {})
        if f'{entity}.{field}' in field_rules:
            if not field_rule_allowed(entity, field, 'write', actor, data=payload or {}):
                raise PermissionError(f'You do not have permission to write {field}.')
    instance = model()
    for field, value in (payload or {}).items():
        setattr(instance, field, _coerce(model, field, value))
    db.session.add(instance)
    db.session.flush()
    try:
        log_audit_event(entity, getattr(instance, _pk_name(model), None), 'CREATE',
                        new_values=payload, user_id=getattr(actor, 'id', None))
    except Exception:
        pass
    db.session.commit()
    return serialize_record(model, instance, actor)


def update_record(entity, record_id, payload, actor):
    ensure_registered()
    if entity not in API_ENTITIES:
        raise PermissionError('Entity not exposed')
    meta = API_ENTITIES[entity]
    if 'update' not in meta['methods'] and 'patch' not in meta['methods']:
        raise PermissionError('Method not allowed')
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='entity', entity=entity, method='update')
    model = _model_for_entity(entity)
    if model is None:
        raise LookupError('Unknown entity')
    pk = _pk_name(model)
    instance = db.session.query(model).filter(getattr(model, pk) == record_id).first()
    if instance is None:
        raise LookupError('Not found')
    try:
        crud_require(entity, 'update', actor)
    except Exception as exc:
        raise PermissionError(str(exc))
    rules = (load_rules().get('rules') or {}).get(entity)
    table_has_rule = isinstance(rules, dict) and bool(rules.get('update'))
    if table_has_rule and not rule_allowed(entity, 'update', actor, resource=instance, data=payload or {}):
        raise PermissionError('You do not have permission to update this record.')
    for field in (payload or {}):
        if field not in model_columns(model):
            raise ValueError(f'Unknown field {field}')
        field_rules = (load_rules().get('fields') or {})
        if f'{entity}.{field}' in field_rules:
            if not field_rule_allowed(entity, field, 'write', actor, resource=instance, data=payload or {}):
                raise PermissionError(f'You do not have permission to write {field}.')
    for field, value in (payload or {}).items():
        setattr(instance, field, _coerce(model, field, value))
    db.session.flush()
    try:
        log_audit_event(entity, getattr(instance, pk, None), 'UPDATE',
                        new_values=payload, user_id=getattr(actor, 'id', None))
    except Exception:
        pass
    db.session.commit()
    return serialize_record(model, instance, actor)


def delete_record(entity, record_id, actor):
    ensure_registered()
    if entity not in API_ENTITIES:
        raise PermissionError('Entity not exposed')
    meta = API_ENTITIES[entity]
    if 'delete' not in meta['methods']:
        raise PermissionError('Method not allowed')
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='entity', entity=entity, method='delete')
    model = _model_for_entity(entity)
    if model is None:
        raise LookupError('Unknown entity')
    pk = _pk_name(model)
    instance = db.session.query(model).filter(getattr(model, pk) == record_id).first()
    if instance is None:
        raise LookupError('Not found')
    try:
        crud_require(entity, 'delete', actor)
    except Exception as exc:
        raise PermissionError(str(exc))
    rules = (load_rules().get('rules') or {}).get(entity)
    table_has_rule = isinstance(rules, dict) and bool(rules.get('delete'))
    if table_has_rule and not rule_allowed(entity, 'delete', actor, resource=instance):
        raise PermissionError('You do not have permission to delete this record.')
    if hasattr(model, 'is_active'):
        setattr(instance, 'is_active', False)
        db.session.flush()
    else:
        db.session.delete(instance)
        db.session.flush()
    try:
        log_audit_event(entity, getattr(instance, pk, None), 'DELETE',
                        user_id=getattr(actor, 'id', None))
    except Exception:
        pass
    db.session.commit()
    return {'deleted': True, 'id': record_id}


def run_named_query(name, params, actor):
    ensure_registered()
    if name not in API_QUERIES:
        raise PermissionError('Query not exposed')
    meta = API_QUERIES[name]
    if 'execute' not in meta['methods']:
        raise PermissionError('Method not allowed')
    # token scope enforcement (P0.2)
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='query', name=name)
    from hms.services.qf_queries import QUERIES, run_query
    if name in QUERIES:
        return run_query(name, {'actor': actor}, params or {})
    from hms.services.qf_language import run_query_spec
    return run_query_spec(meta.get('spec') or {}, {'actor': actor}, params or {})


def run_named_command(name, data, actor):
    ensure_registered()
    if name not in API_COMMANDS:
        raise PermissionError('Command not exposed')
    meta = API_COMMANDS[name]
    # token scope enforcement (P0.2)
    from hms.services.qf_auth import enforce_api_scope
    enforce_api_scope(actor, kind='command', name=name)
    from hms.capabilities.registry import COMMANDS, run_command
    from hms.services.qf_language import run_command_spec
    if name in COMMANDS:
        return run_command(name, {'actor': actor}, data or {})
    return run_command_spec(meta.get('spec') or {}, {'actor': actor}, data or {})


def generate_openapi():
    ensure_registered()
    paths = dict()
    for entity, meta in API_ENTITIES.items():
        methods = meta['methods']
        base = f'/api/entities/{entity}'
        item = f'/api/entities/{entity}/{{id}}'
        if 'list' in methods:
            paths.setdefault(base, dict())
            paths[base]['get'] = {
                'summary': f'List {entity}', 'tags': [entity],
                'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                'parameters': [
                    {'name': 'page', 'in': 'query', 'schema': {'type': 'integer'}},
                    {'name': 'per_page', 'in': 'query', 'schema': {'type': 'integer'}},
                    {'name': 'limit', 'in': 'query', 'schema': {'type': 'integer'}},
                    {'name': 'offset', 'in': 'query', 'schema': {'type': 'integer'}},
                    {'name': 'sort', 'in': 'query', 'schema': {'type': 'string'}},
                    {'name': 'search', 'in': 'query', 'schema': {'type': 'string'}},
                    {'name': 'fields', 'in': 'query', 'schema': {'type': 'string'}},
                ],
                'responses': {'200': {'description': 'OK'}, '401': {'description': 'Unauthorized'}, '403': {'description': 'Forbidden'}},
            }
        if 'create' in methods:
            paths.setdefault(base, dict())
            paths[base]['post'] = {
                'summary': f'Create {entity}', 'tags': [entity],
                'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {'type': 'object'}}}},
                'responses': {'201': {'description': 'Created'}, '400': {'description': 'Bad request'}, '401': {'description': 'Unauthorized'}, '403': {'description': 'Forbidden'}},
            }
        if 'get' in methods:
            paths.setdefault(item, dict())
            paths[item]['get'] = {
                'summary': f'Get {entity}', 'tags': [entity],
                'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'responses': {'200': {'description': 'OK'}, '404': {'description': 'Not found'}},
            }
        if 'update' in methods:
            paths.setdefault(item, dict())
            paths[item]['put'] = {
                'summary': f'Update {entity}', 'tags': [entity],
                'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {'type': 'object'}}}},
                'responses': {'200': {'description': 'OK'}, '404': {'description': 'Not found'}},
            }
            paths[item]['patch'] = paths[item]['put']
        if 'delete' in methods:
            paths.setdefault(item, dict())
            paths[item]['delete'] = {
                'summary': f'Delete {entity}', 'tags': [entity],
                'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                'parameters': [{'name': 'id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                'responses': {'200': {'description': 'OK'}, '404': {'description': 'Not found'}},
            }

    for name in API_QUERIES:
        path = f'/api/queries/{name}'
        paths[path] = {
            'get': {'summary': f'Execute query {name}', 'tags': ['queries'],
                    'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                    'responses': {'200': {'description': 'OK'}}},
            'post': {'summary': f'Execute query {name}', 'tags': ['queries'],
                     'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                     'requestBody': {'required': False, 'content': {'application/json': {'schema': {'type': 'object'}}}},
                     'responses': {'200': {'description': 'OK'}}},
        }
    for name in API_COMMANDS:
        path = f'/api/commands/{name}'
        paths[path] = {
            'post': {'summary': f'Execute command {name}', 'tags': ['commands'],
                     'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                     'requestBody': {'required': False, 'content': {'application/json': {'schema': {'type': 'object'}}}},
                     'responses': {'200': {'description': 'OK'}}},
        }

    paths['/api/graphql'] = {
        'post': {'summary': 'GraphQL endpoint', 'tags': ['graphql'],
                 'security': [{'bearerAuth': []}, {'apiKeyAuth': []}],
                 'requestBody': {'required': True, 'content': {'application/json': {'schema': {'type': 'object'}}}},
                 'responses': {'200': {'description': 'OK'}}},
    }
    paths['/api/openapi.json'] = {
        'get': {'summary': 'OpenAPI schema', 'responses': {'200': {'description': 'OK'}}}
    }

    doc = dict()
    doc['openapi'] = '3.0.3'
    doc['info'] = {'title': 'QF Generated API', 'version': '1.0.0'}
    doc['servers'] = [{'url': '/'}]
    doc['paths'] = paths
    doc['components'] = {
        'securitySchemes': {
            'bearerAuth': {'type': 'http', 'scheme': 'bearer', 'bearerFormat': 'JWT'},
            'apiKeyAuth': {'type': 'apiKey', 'in': 'header', 'name': 'X-API-Key'},
        }
    }
    return doc


def graphql_execute(payload, actor):
    ensure_registered()
    payload = payload or {}
    query = payload.get('query', '')
    variables = payload.get('variables') or {}
    if '__schema' in query or '__type' in query:
        types = []
        for e in API_ENTITIES:
            types.append({'name': _class_name(e), 'kind': 'OBJECT'})
        for q in API_QUERIES:
            types.append({'name': q, 'kind': 'OBJECT'})
        return {'data': {'__schema': {'queryType': {'name': 'Query'}, 'mutationType': {'name': 'Mutation'}, 'types': types}}}

    m = re.search(r'\{\s*(.*)\s*\}\s*$', query.strip(), re.S)
    body = m.group(1) if m else ''
    fields = _split_top_level(body)
    data = {}
    for f in fields:
        f = f.strip()
        if not f:
            continue
        name, args, selection = _parse_field(f)
        try:
            if name in API_ENTITIES:
                if 'id' in args:
                    rec = get_record(name, args['id'], actor)
                    if selection:
                        rec = {k: rec.get(k) for k in selection}
                    data[name] = rec
                else:
                    params = dict(args)
                    params.update(variables)
                    res = list_records(name, params, actor)
                    items = res['data']
                    if selection:
                        items = [{k: r.get(k) for k in selection} for r in items]
                    data[name] = items
            elif name in API_QUERIES:
                params = dict(args)
                params.update(variables)
                data[name] = run_named_query(name, params, actor)
            else:
                data[name] = None
        except Exception as exc:
            data[name] = None
    return {'data': data}


def _split_top_level(s):
    parts = []
    depth = 0
    cur = ''
    for ch in s:
        if ch == '{':
            depth += 1
            cur += ch
        elif ch == '}':
            depth -= 1
            cur += ch
        elif ch in ',\n' and depth == 0:
            if cur.strip():
                parts.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _parse_field(s):
    s = s.strip()
    m = re.match(r'([A-Za-z_][A-Za-z0-9_]*)', s)
    name = m.group(1) if m else s
    rest = s[len(name):].strip()
    args = {}
    selection = None
    if rest.startswith('('):
        depth = 0
        i = 0
        for idx, ch in enumerate(rest):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    i = idx
                    break
        argstr = rest[1:i]
        rest = rest[i+1:].strip()
        args = _parse_args(argstr)
    if rest.startswith('{'):
        inner = rest.strip()[1:]
        if inner.endswith('}'):
            inner = inner[:-1]
        inner = inner.strip()
        selection = [x.strip() for x in re.split(r'[\s,]+', inner) if x.strip()]
    return name, args, selection


def _parse_args(s):
    args = {}
    parts = _split_top_level_args(s)
    for part in parts:
        if ':' not in part:
            continue
        key, val = part.split(':', 1)
        key = key.strip()
        val = val.strip()
        args[key] = _parse_value(val)
    return args


def _split_top_level_args(s):
    parts = []
    depth = 0
    cur = ''
    for ch in s:
        if ch in '{[':
            depth += 1
            cur += ch
        elif ch in '}]':
            depth -= 1
            cur += ch
        elif ch == ',' and depth == 0:
            if cur.strip():
                parts.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _parse_value(val):
    val = val.strip()
    if val.startswith('"') and val.endswith('"'):
        return val.strip('"')
    if val.startswith("'") and val.endswith("'"):
        return val.strip("'")
    if val.lower() in ('true', 'false'):
        return val.lower() == 'true'
    if val.startswith('{') and val.endswith('}'):
        inner = val[1:-1].strip()
        obj = {}
        for part in _split_top_level_args(inner):
            if ':' in part:
                k, v = part.split(':', 1)
                obj[k.strip()] = _parse_value(v.strip())
        return obj
    try:
        if '.' in val:
            return float(val)
        return int(val)
    except ValueError:
        return val
