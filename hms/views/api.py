"""Generated QF REST/GraphQL/OpenAPI endpoints."""
from __future__ import annotations

import json
import uuid

from flask import Blueprint, Response, g, jsonify, request

from hms.extensions import db
from hms.services.qf_api import (
    API_COMMANDS, API_ENTITIES, API_QUERIES, check_rate_limit, create_record,
    delete_record, ensure_registered, generate_openapi, get_record, graphql_execute,
    issue_token, list_records, resolve_actor, run_named_command, run_named_query,
    update_record,
)

api_bp = Blueprint('api', __name__)


def _rid():
    return getattr(g, 'request_id', None) or str(uuid.uuid4())


@api_bp.before_request
def _before():
    g.request_id = request.headers.get('X-Request-ID') or str(uuid.uuid4())
    key = request.headers.get('Authorization') or request.remote_addr or 'anon'
    if not check_rate_limit(key):
        return jsonify(error='Rate limit exceeded', request_id=g.request_id), 429


@api_bp.after_request
def _after(resp):
    resp.headers['X-Request-ID'] = _rid()
    return resp


def _actor_or_401():
    actor = resolve_actor()
    if actor is None:
        return None, (jsonify(error='Unauthorized', message='Authentication required.',
                              request_id=_rid()), 401)
    return actor, None


def _handle_exception(exc):
    msg = str(exc)
    status = 400
    low = msg.lower()
    if 'not found' in low:
        status = 404
    elif 'permission' in low or 'not allowed' in low or 'not exposed' in low or 'unauthorized' in low:
        status = 403
    elif 'unknown field' in low or 'invalid' in low or 'missing' in low:
        status = 400
    elif 'idempotency' in low or 'conflict' in low:
        status = 409
    return jsonify(error=msg, message=msg, request_id=_rid()), status


def _json_body():
    if request.is_json:
        return request.get_json(silent=True) or {}
    if request.form:
        return request.form.to_dict()
    raw = request.get_data(as_text=True)
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            return {}
    return {}


@api_bp.route('/auth/token', methods=['POST'])
@api_bp.route('/token', methods=['POST'])
@api_bp.route('/login', methods=['POST'])
def token():
    data = _json_body()
    username = data.get('username') or request.form.get('username')
    password = data.get('password') or request.form.get('password')
    from hms.models import User
    from werkzeug.security import check_password_hash
    user = User.query.filter_by(username=username).first() if username else None
    if not user or not user.is_active or not check_password_hash(user.password_hash, password or ''):
        return jsonify(error='Invalid credentials', request_id=_rid()), 401
    tok = issue_token(user)
    return jsonify(access_token=tok, token=tok, token_type='Bearer',
                   user={'id': user.id, 'username': user.username}, request_id=_rid())


@api_bp.route('/entities', methods=['GET'])
@api_bp.route('/entities/', methods=['GET'])
def entities_list():
    ensure_registered()
    return jsonify({'entities': sorted(API_ENTITIES.keys()), 'request_id': _rid()})


@api_bp.route('/entities/<entity>', methods=['GET'])
def entity_list(entity):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = list_records(entity, request.args.to_dict(), actor)
    except Exception as exc:
        return _handle_exception(exc)
    result['request_id'] = _rid()
    return jsonify(result)


@api_bp.route('/entities/<entity>', methods=['POST'])
def entity_create(entity):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = create_record(entity, _json_body(), actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()}), 201


@api_bp.route('/entities/<entity>/<path:record_id>', methods=['GET'])
def entity_get(entity, record_id):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = get_record(entity, record_id, actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()})


@api_bp.route('/entities/<entity>/<path:record_id>', methods=['PUT', 'PATCH'])
def entity_update(entity, record_id):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = update_record(entity, record_id, _json_body(), actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()})


@api_bp.route('/entities/<entity>/<path:record_id>', methods=['DELETE'])
def entity_delete(entity, record_id):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = delete_record(entity, record_id, actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({**result, 'request_id': _rid()})


@api_bp.route('/queries/<name>', methods=['GET', 'POST'])
@api_bp.route('/query/<name>', methods=['GET', 'POST'])
def query_execute(name):
    actor, err = _actor_or_401()
    if err:
        return err
    params = request.args.to_dict()
    if request.method == 'POST':
        body = _json_body()
        params = {**params, **body}
    try:
        result = run_named_query(name, params, actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()})


@api_bp.route('/commands/<name>', methods=['POST'])
@api_bp.route('/command/<name>', methods=['POST'])
def command_execute(name):
    actor, err = _actor_or_401()
    if err:
        return err
    try:
        result = run_named_command(name, _json_body(), actor)
    except Exception as exc:
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()})


@api_bp.route('/sequences/<name>', methods=['POST'])
def sequence_allocate(name):
    actor, err = _actor_or_401()
    if err:
        return err
    body = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if body is None:
        body = {}
    if not isinstance(body, dict):
        return jsonify(error='Sequence body must be a JSON object.',
                       request_id=_rid()), 400
    payload = dict(body)
    idem = (request.headers.get('Idempotency-Key')
            or payload.pop('idempotency_key', None))
    scope = payload.pop('scope', None)
    device = payload.pop('device', None)
    try:
        from hms.services.qf_sequences import allocate_sequence
        result = allocate_sequence(
            name, context={'actor': actor}, data=payload, params=payload,
            idempotency_key=idem, scope=scope, device=device)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        return _handle_exception(exc)
    return jsonify({'data': result, 'request_id': _rid()})


@api_bp.route('/graphql', methods=['POST', 'GET'])
def graphql():
    actor, err = _actor_or_401()
    if err:
        return err
    if request.method == 'GET':
        return jsonify({'data': None, 'request_id': _rid()})
    payload = _json_body()
    try:
        result = graphql_execute(payload, actor)
    except Exception as exc:
        return _handle_exception(exc)
    result['request_id'] = _rid()
    return jsonify(result)


@api_bp.route('/openapi.json', methods=['GET'])
@api_bp.route('/openapi.yaml', methods=['GET'])
@api_bp.route('/schema', methods=['GET'])
@api_bp.route('/schema.json', methods=['GET'])
def openapi():
    ensure_registered()
    doc = generate_openapi()
    if request.path.endswith('.yaml'):
        import yaml
        return Response(yaml.safe_dump(doc, sort_keys=True), mimetype='text/yaml')
    return jsonify(doc)


@api_bp.route('/docs', methods=['GET'])
@api_bp.route('/docs/', methods=['GET'])
@api_bp.route('/swagger', methods=['GET'])
def docs():
    html = '''<!doctype html><html><head><title>QF API Docs</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist/swagger-ui.css">
</head><body><div id="swagger-ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url:'/api/openapi.json',dom_id:'#swagger-ui'});</script>
</body></html>'''
    return Response(html, mimetype='text/html')


@api_bp.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'request_id': _rid()})
