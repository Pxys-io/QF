"""Declarative webhooks, inbound integrations, and connector runtime.

Subscriptions/connectors are declared in qf/services metadata (YAML) and can
also be managed as DB records via the admin QF page. Delivery uses the QF job
queue (qf_jobs) with signed payloads, retries/backoff, DLQ and replay.
"""
from __future__ import annotations

import base64
import hashlib
import hmac as _hmac
import ipaddress
import json
import os
import socket
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from hms.extensions import db
from hms.services.qf_models import get_model

ROOT = Path(__file__).resolve().parents[2]
LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
REDACTED = '***redacted***'

DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_TIMEOUT = 10
BACKOFF_BASE_SECONDS = 5
BACKOFF_MAX_SECONDS = 3600
IDEMPOTENCY_HEADER = 'X-Idempotency-Key'
SIGNATURE_HEADER = 'X-QF-Signature'
TIMESTAMP_HEADER = 'X-QF-Timestamp'
EVENT_HEADER = 'X-QF-Event'
DELIVERY_HEADER = 'X-QF-Delivery'


class IntegrationError(Exception):
    pass


# ---------------------------------------------------------------------------
# Secrets: encrypt-at-rest (stdlib keystream+HMAC) and redaction
# ---------------------------------------------------------------------------

def _secret_key_bytes() -> bytes:
    try:
        from flask import current_app
        key = current_app.config.get('SECRET_KEY') or 'dev-only-secret'
    except Exception:
        key = os.environ.get('SECRET_KEY') or 'dev-only-secret'
    return hashlib.sha256(('qf-integrations:' + str(key)).encode()).digest()


def encrypt_secret(value: str | None) -> str | None:
    if value in (None, ''):
        return None
    raw = str(value).encode('utf-8')
    key = _secret_key_bytes()
    nonce = os.urandom(16)
    stream = b''
    counter = 0
    while len(stream) < len(raw):
        stream += _hmac.new(key, nonce + counter.to_bytes(4, 'big'), hashlib.sha256).digest()
        counter += 1
    ct = bytes(a ^ b for a, b in zip(raw, stream))
    mac = _hmac.new(key, nonce + ct, hashlib.sha256).digest()
    return 'enc:v1:' + base64.urlsafe_b64encode(nonce + ct + mac).decode()


def decrypt_secret(value: str | None) -> str | None:
    if value in (None, ''):
        return None
    text = str(value)
    if not text.startswith('enc:v1:'):
        # legacy/plain value (e.g. from env ref resolved) - return as-is
        return text
    blob = base64.urlsafe_b64decode(text[len('enc:v1:'):].encode())
    nonce, rest = blob[:16], blob[16:]
    ct, mac = rest[:-32], rest[-32:]
    key = _secret_key_bytes()
    expected = _hmac.new(key, nonce + ct, hashlib.sha256).digest()
    if not _hmac.compare_digest(mac, expected):
        raise IntegrationError('Stored secret could not be decrypted')
    stream = b''
    counter = 0
    while len(stream) < len(ct):
        stream += _hmac.new(key, nonce + counter.to_bytes(4, 'big'), hashlib.sha256).digest()
        counter += 1
    return bytes(a ^ b for a, b in zip(ct, stream)).decode('utf-8')


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            lk = str(k).lower()
            if any(s in lk for s in ('secret', 'token', 'password', 'authorization', 'api_key', 'apikey', 'signature')):
                out[k] = REDACTED if v not in (None, '') else v
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def resolve_secret(secret_ref: str | None = None, secret_encrypted: str | None = None) -> str | None:
    if secret_ref:
        ref = str(secret_ref).strip()
        # env:NAME reference
        if ref.startswith('env:'):
            return os.environ.get(ref[4:])
        # allow plain env name
        if ref.isupper() and os.environ.get(ref):
            return os.environ.get(ref)
        # literal ref treated as name; fall through to encrypted
    if secret_encrypted:
        return decrypt_secret(secret_encrypted)
    return None


# ---------------------------------------------------------------------------
# SSRF / URL policy
# ---------------------------------------------------------------------------

def _is_private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return (addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_reserved or addr.is_multicast or addr.is_unspecified)


def validate_target_url(url: str) -> str:
    parsed = urlparse(str(url or '').strip())
    if parsed.scheme not in ('http', 'https'):
        raise IntegrationError('Webhook URL must use http or https')
    host = (parsed.hostname or '').lower()
    if not host:
        raise IntegrationError('Webhook URL host is required')
    allowlist = [h.strip().lower() for h in os.environ.get('QF_WEBHOOK_ALLOWLIST', '').split(',') if h.strip()]
    denylist = [h.strip().lower() for h in os.environ.get('QF_WEBHOOK_DENYLIST', '').split(',') if h.strip()]
    if host in denylist:
        raise IntegrationError('Webhook URL host is denied')
    if allowlist:
        if not any(host == a or host.endswith('.' + a) for a in allowlist):
            raise IntegrationError('Webhook URL host is not in allowlist')
    # resolve and block private IPs unless explicitly allowed
    allow_private = os.environ.get('QF_WEBHOOK_ALLOW_PRIVATE', '').lower() in ('1', 'true', 'yes')
    if not allow_private:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == 'https' else 80))
        except Exception as exc:
            raise IntegrationError(f'Webhook URL host cannot be resolved: {exc}') from exc
        for info in infos:
            ip = info[4][0]
            if _is_private_ip(ip):
                raise IntegrationError('Webhook URL resolves to a private or local address')
    return parsed.geturl()


# ---------------------------------------------------------------------------
# Signature / payload
# ---------------------------------------------------------------------------

def sign_payload(secret: str, timestamp: str, body: bytes) -> str:
    msg = timestamp.encode('utf-8') + b'.' + body
    return _hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()


def verify_signature(secret: str, timestamp: str, body: bytes, signature: str,
                     tolerance_seconds: int = 300) -> bool:
    if not secret or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except Exception:
        return False
    now = int(datetime.utcnow().timestamp())
    if abs(now - ts) > max(1, tolerance_seconds):
        return False
    expected = sign_payload(secret, timestamp, body)
    return _hmac.compare_digest(expected, str(signature).strip())


def render_payload(template: str | None, event: dict) -> dict | str | None:
    if not template:
        return event
    text = str(template)
    # Try JSON template first
    try:
        # Replace {{ expr }} placeholders using safe_eval where possible
        rendered = _render_template_string(text, event)
        try:
            return json.loads(rendered)
        except Exception:
            return rendered
    except Exception:
        return event


def _render_template_string(text: str, scope: dict) -> str:
    import re
    from hms.services.qf_language import safe_eval
    def repl(m):
        expr = m.group(1).strip()
        try:
            value = safe_eval(expr, scope)
        except Exception:
            value = scope.get(expr, '')
        if isinstance(value, (dict, list)):
            return json.dumps(value)
        return '' if value is None else str(value)
    return re.sub(r'\{\{\s*(.*?)\s*\}\}', repl, text)


# ---------------------------------------------------------------------------
# Subscription loading (DB + YAML metadata)
# ---------------------------------------------------------------------------

def _yaml_integrations() -> dict:
    """Load webhook/connector metadata declared in qf/services/*.yaml."""
    from hms.services.qf_services import services_dir, LOADER as _L
    base = services_dir()
    result = {'webhook_subscriptions': {}, 'connectors': {}, 'inbound_sources': {}}
    if not base.is_dir():
        return result
    for path in sorted(list(base.glob('*.yaml')) + list(base.glob('*.yml'))):
        try:
            data = yaml.load(path.read_text(encoding='utf-8'), Loader=_L) or {}
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for name, spec in (data.get('webhook_subscriptions') or {}).items():
            if isinstance(spec, dict):
                result['webhook_subscriptions'][str(name)] = {**spec, '_source': path.name}
        for name, spec in (data.get('connectors') or {}).items():
            if isinstance(spec, dict):
                result['connectors'][str(name)] = {**spec, '_source': path.name}
        for name, spec in (data.get('inbound_webhooks') or {}).items():
            if isinstance(spec, dict):
                result['inbound_sources'][str(name)] = {**spec, '_source': path.name}
    return result


def load_subscriptions(active_only: bool = True) -> list[dict]:
    out = []
    # DB subscriptions
    Sub = get_model('WebhookSubscription') or get_model('WebhookSubscriptions')
    if Sub is not None:
        q = Sub.query
        if active_only:
            q = q.filter_by(is_active=True)
        for row in q.order_by(Sub.id.asc()).all():
            out.append(_subscription_from_row(row))
    # YAML subscriptions (metadata) - only add if not overridden by DB name
    names = {s['name'] for s in out}
    meta = _yaml_integrations()
    for name, spec in meta['webhook_subscriptions'].items():
        if name in names:
            continue
        if active_only and not spec.get('active', True):
            continue
        out.append({
            'id': None,
            'name': name,
            'event_selector': spec.get('event') or spec.get('event_selector') or '*',
            'target_url': spec.get('url') or spec.get('target_url'),
            'secret_ref': spec.get('secret_ref'),
            'secret_encrypted': None,
            'headers': spec.get('headers') or {},
            'payload_template': spec.get('payload_template') or spec.get('template'),
            'is_active': bool(spec.get('active', True)),
            'tenant_key': spec.get('tenant_key') or spec.get('tenant') or 'default',
            'source': 'yaml',
            'retry_max': int(spec.get('retry_max') or DEFAULT_MAX_ATTEMPTS),
            'timeout_seconds': int(spec.get('timeout_seconds') or DEFAULT_TIMEOUT),
        })
    return out


def _subscription_from_row(row) -> dict:
    headers = getattr(row, 'headers_json', None) or {}
    if isinstance(headers, str):
        try:
            headers = json.loads(headers)
        except Exception:
            headers = {}
    return {
        'id': row.id,
        'name': row.name,
        'event_selector': row.event_selector,
        'target_url': row.target_url,
        'secret_ref': getattr(row, 'secret_ref', None),
        'secret_encrypted': getattr(row, 'secret_encrypted', None),
        'headers': headers,
        'payload_template': getattr(row, 'payload_template', None),
        'is_active': bool(getattr(row, 'is_active', True)),
        'tenant_key': getattr(row, 'tenant_key', None) or 'default',
        'source': getattr(row, 'source', 'db') or 'db',
        'retry_max': int(getattr(row, 'retry_max', None) or DEFAULT_MAX_ATTEMPTS),
        'timeout_seconds': int(getattr(row, 'timeout_seconds', None) or DEFAULT_TIMEOUT),
    }


def match_subscription(sub: dict, event_name: str, tenant_key: str | None = None) -> bool:
    selector = str(sub.get('event_selector') or '*').strip()
    event_name = str(event_name or '')
    if tenant_key and sub.get('tenant_key') not in (None, '', '*', tenant_key):
        return False
    if selector == '*' or selector == event_name:
        return True
    if selector.endswith('*') and event_name.startswith(selector[:-1]):
        return True
    # allow comma-separated selectors
    parts = [p.strip() for p in selector.split(',') if p.strip()]
    for part in parts:
        if part == event_name:
            return True
        if part.endswith('*') and event_name.startswith(part[:-1]):
            return True
    return False


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def _delivery_model():
    return get_model('WebhookDelivery') or get_model('WebhookDeliveries')


def _now():
    return datetime.utcnow()


def _backoff_seconds(attempt: int) -> int:
    # attempt is 1-based (after first failure)
    return min(BACKOFF_MAX_SECONDS, BACKOFF_BASE_SECONDS * (2 ** max(0, attempt - 1)))


def enqueue_delivery(subscription: dict, event_name: str, event: dict, *, tenant_key: str | None = None) -> dict | None:
    Delivery = _delivery_model()
    if Delivery is None:
        return None
    payload = render_payload(subscription.get('payload_template'), event)
    body = payload if isinstance(payload, str) else json.dumps(payload, default=str)
    secret = resolve_secret(subscription.get('secret_ref'), subscription.get('secret_encrypted'))
    delivery = Delivery()
    delivery.subscription_id = subscription.get('id')
    delivery.subscription_name = subscription.get('name')
    delivery.event_name = event_name
    delivery.target_url = subscription.get('target_url')
    delivery.payload = payload if isinstance(payload, dict) else {'body': payload}
    delivery.payload_text = body
    delivery.status = 'pending'
    delivery.attempt_count = 0
    delivery.max_attempts = int(subscription.get('retry_max') or DEFAULT_MAX_ATTEMPTS)
    delivery.next_attempt_at = _now()
    delivery.tenant_key = tenant_key or subscription.get('tenant_key') or 'default'
    delivery.idempotency_key = str(uuid.uuid4())
    delivery.created_at = _now()
    delivery.updated_at = _now()
    # precompute signature for log/redaction (actual sent per attempt with timestamp)
    delivery.signature = REDACTED if secret else None
    db.session.add(delivery)
    db.session.flush()
    return {'id': delivery.id, 'status': delivery.status}


def dispatch_event(event_name: str, payload: dict | None = None, *, tenant_key: str | None = None,
                   context: dict | None = None) -> list[dict]:
    """Match subscriptions and enqueue deliveries. Safe to call inside request."""
    event = {
        'event': event_name,
        'tenant_key': tenant_key or 'default',
        'occurred_at': _now().isoformat() + 'Z',
        'payload': payload or {},
    }
    if context and context.get('actor'):
        actor = context['actor']
        event['actor'] = {'id': getattr(actor, 'id', None), 'username': getattr(actor, 'username', None)}
    results = []
    try:
        subs = load_subscriptions(active_only=True)
    except Exception:
        return results
    for sub in subs:
        if not match_subscription(sub, event_name, tenant_key=tenant_key):
            continue
        try:
            validate_target_url(sub.get('target_url') or '')
        except IntegrationError:
            # record a dead-letter style failure
            Delivery = _delivery_model()
            if Delivery is not None:
                row = Delivery()
                row.subscription_id = sub.get('id')
                row.subscription_name = sub.get('name')
                row.event_name = event_name
                row.target_url = sub.get('target_url')
                row.payload = event
                row.payload_text = json.dumps(event, default=str)
                row.status = 'dead_letter'
                row.attempt_count = 0
                row.max_attempts = int(sub.get('retry_max') or DEFAULT_MAX_ATTEMPTS)
                row.error = 'Target URL blocked by SSRF/allowlist policy'
                row.dead_lettered_at = _now()
                row.created_at = _now(); row.updated_at = _now()
                db.session.add(row)
                db.session.flush()
                results.append({'subscription': sub.get('name'), 'status': 'dead_letter'})
            continue
        item = enqueue_delivery(sub, event_name, event, tenant_key=tenant_key)
        if item:
            results.append({'subscription': sub.get('name'), **item})
    if results:
        db.session.flush()
        # schedule worker after commit
        try:
            from flask import current_app
            app = current_app._get_current_object()
        except Exception:
            app = None
        if app is not None:
            for r in results:
                if r.get('id'):
                    schedule_delivery(r['id'], app=app)
    return results


def _post_json(url: str, body: bytes, headers: dict, timeout: int) -> tuple[int, str]:
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
    req = Request(url, data=body, headers=headers, method='POST')
    try:
        with urlopen(req, timeout=timeout) as resp:  # nosec - URL validated by allowlist/SSRF guard
            raw = resp.read() or b''
            return resp.status, raw.decode('utf-8', errors='replace')[:4000]
    except HTTPError as exc:
        raw = exc.read() or b''
        return exc.code, raw.decode('utf-8', errors='replace')[:4000]
    except URLError as exc:
        raise IntegrationError(str(exc.reason)) from exc


def _delivery_headers(sub: dict, delivery, body: bytes) -> dict:
    headers = {'Content-Type': 'application/json', 'User-Agent': 'QF-Webhooks/1.0'}
    extra = sub.get('headers') or {}
    if isinstance(extra, dict):
        for k, v in extra.items():
            if v is None:
                continue
            headers[str(k)] = str(v)
    secret = resolve_secret(sub.get('secret_ref'), sub.get('secret_encrypted'))
    timestamp = str(int(_now().timestamp()))
    headers[TIMESTAMP_HEADER] = timestamp
    headers[EVENT_HEADER] = str(getattr(delivery, 'event_name', '') or '')
    headers[DELIVERY_HEADER] = str(getattr(delivery, 'idempotency_key', '') or '')
    headers[IDEMPOTENCY_HEADER] = str(getattr(delivery, 'idempotency_key', '') or '')
    if secret:
        headers[SIGNATURE_HEADER] = sign_payload(secret, timestamp, body)
    # never leak secret refs in sent headers; only explicit headers
    return headers


def deliver_one(delivery_id: int, *, app=None) -> dict:
    """Attempt one delivery. Returns status dict."""
    def _run():
        Delivery = _delivery_model()
        row = db.session.get(Delivery, int(delivery_id))
        if row is None:
            return {'status': 'missing'}
        if row.status in ('delivered', 'dead_letter'):
            return {'status': row.status}
        # resolve subscription
        sub = None
        Sub = get_model('WebhookSubscription') or get_model('WebhookSubscriptions')
        if row.subscription_id and Sub is not None:
            srow = db.session.get(Sub, int(row.subscription_id))
            if srow is not None:
                sub = _subscription_from_row(srow)
        if sub is None:
            # try yaml by name
            for s in load_subscriptions(active_only=False):
                if s.get('name') == row.subscription_name:
                    sub = s
                    break
        if sub is None:
            row.status = 'dead_letter'
            row.error = 'Subscription not found'
            row.dead_lettered_at = _now()
            row.updated_at = _now()
            db.session.commit()
            return {'status': 'dead_letter', 'error': row.error}

        if not sub.get('is_active', True):
            row.status = 'dead_letter'
            row.error = 'Subscription disabled'
            row.dead_lettered_at = _now()
            row.updated_at = _now()
            db.session.commit()
            return {'status': 'dead_letter', 'error': row.error}

        body = (row.payload_text or json.dumps(row.payload or {}, default=str)).encode('utf-8')
        try:
            validate_target_url(row.target_url or sub.get('target_url') or '')
        except IntegrationError as exc:
            row.status = 'dead_letter'
            row.error = str(exc)
            row.dead_lettered_at = _now()
            row.updated_at = _now()
            db.session.commit()
            return {'status': 'dead_letter', 'error': row.error}

        row.attempt_count = int(row.attempt_count or 0) + 1
        row.last_attempt_at = _now()
        row.updated_at = _now()
        row.status = 'pending'
        headers = _delivery_headers(sub, row, body)
        # store redacted headers
        row.request_headers = redact(headers)
        try:
            status_code, resp_body = _post_json(row.target_url or sub['target_url'], body, headers,
                                                int(sub.get('timeout_seconds') or DEFAULT_TIMEOUT))
            row.response_status = status_code
            row.response_body = (resp_body or '')[:4000]
            if 200 <= int(status_code) < 300:
                row.status = 'delivered'
                row.delivered_at = _now()
                row.error = None
                row.next_attempt_at = None
                db.session.commit()
                _audit('webhook_delivery', row.id, 'delivered', {'event': row.event_name, 'subscription': row.subscription_name, 'status_code': status_code})
                return {'status': 'delivered', 'response_status': status_code}
            raise IntegrationError(f'HTTP {status_code}')
        except Exception as exc:
            row.error = str(exc)[:1000]
            row.response_body = (row.response_body or '')[:4000]
            max_attempts = int(row.max_attempts or sub.get('retry_max') or DEFAULT_MAX_ATTEMPTS)
            if row.attempt_count >= max_attempts:
                row.status = 'dead_letter'
                row.dead_lettered_at = _now()
                row.next_attempt_at = None
                db.session.commit()
                _audit('webhook_delivery', row.id, 'dead_letter', {'event': row.event_name, 'subscription': row.subscription_name, 'error': row.error, 'attempts': row.attempt_count})
                return {'status': 'dead_letter', 'error': row.error}
            row.status = 'retry'
            row.next_attempt_at = _now() + timedelta(seconds=_backoff_seconds(row.attempt_count))
            db.session.commit()
            _audit('webhook_delivery', row.id, 'retry_scheduled', {'event': row.event_name, 'subscription': row.subscription_name, 'attempt': row.attempt_count, 'next_attempt_at': row.next_attempt_at.isoformat()})
            # schedule next attempt
            try:
                from flask import current_app
                app_obj = current_app._get_current_object()
            except Exception:
                app_obj = app
            if app_obj is not None:
                schedule_delivery(row.id, app=app_obj, delay_seconds=_backoff_seconds(row.attempt_count))
            return {'status': 'retry', 'error': row.error, 'next_attempt_at': row.next_attempt_at.isoformat()}

    if app is not None:
        with app.app_context():
            return _run()
    return _run()


def schedule_delivery(delivery_id: int, *, app=None, delay_seconds: int = 1):
    def _deliver():
        try:
            deliver_one(delivery_id, app=None)
        except Exception:
            # last resort: mark as retry/dead letter on next pass
            try:
                Delivery = _delivery_model()
                row = db.session.get(Delivery, int(delivery_id))
                if row and row.status not in ('delivered', 'dead_letter'):
                    row.status = 'retry'
                    row.error = (row.error or '') or 'worker error'
                    row.next_attempt_at = _now() + timedelta(seconds=60)
                    db.session.commit()
            except Exception:
                try:
                    db.session.rollback()
                except Exception:
                    pass

    try:
        from hms.services.qf_jobs import enqueue_callable
        return enqueue_callable(_deliver, delay_seconds=delay_seconds, name=f'qf-webhook-{delivery_id}')
    except Exception:
        # fallback to direct thread
        t = threading.Thread(target=_deliver, daemon=True, name=f'qf-webhook-{delivery_id}')
        t.start()
        return t


def replay_delivery(delivery_id: int, *, actor=None) -> dict:
    Delivery = _delivery_model()
    row = db.session.get(Delivery, int(delivery_id))
    if row is None:
        raise IntegrationError('Delivery not found')
    row.status = 'pending'
    row.error = None
    row.dead_lettered_at = None
    row.next_attempt_at = _now()
    row.updated_at = _now()
    db.session.commit()
    _audit('webhook_delivery', row.id, 'replay', {'actor': getattr(actor, 'username', None)})
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        app = None
    schedule_delivery(row.id, app=app)
    return {'id': row.id, 'status': 'pending'}


def deliver_pending(limit: int = 50, *, app=None) -> int:
    """Deliver due retries (can be called by a worker/cron)."""
    Delivery = _delivery_model()
    if Delivery is None:
        return 0
    now = _now()
    rows = (Delivery.query
            .filter(Delivery.status.in_(['pending', 'retry']))
            .filter((Delivery.next_attempt_at == None) | (Delivery.next_attempt_at <= now))
            .order_by(Delivery.id.asc()).limit(limit).all())
    count = 0
    for row in rows:
        deliver_one(row.id, app=app)
        count += 1
    return count


# ---------------------------------------------------------------------------
# Inbound webhooks
# ---------------------------------------------------------------------------

def load_inbound_sources() -> dict[str, dict]:
    meta = _yaml_integrations()
    sources = dict(meta.get('inbound_sources') or {})
    # also allow DB connectors with inbound config
    Conn = get_model('IntegrationConnector') or get_model('IntegrationConnectors')
    if Conn is not None:
        for row in Conn.query.filter_by(is_active=True).all():
            cfg = getattr(row, 'config', None) or {}
            inbound = cfg.get('inbound') if isinstance(cfg, dict) else None
            if isinstance(inbound, dict) and inbound.get('enabled'):
                name = getattr(row, 'name', None)
                if name and name not in sources:
                    sources[name] = {
                        'command': inbound.get('command'),
                        'secret_ref': (getattr(row, 'secret_refs', None) or {}).get('inbound_secret') or inbound.get('secret_ref'),
                        'secret_encrypted': None,
                        'signature_header': inbound.get('signature_header', SIGNATURE_HEADER),
                        'timestamp_header': inbound.get('timestamp_header', TIMESTAMP_HEADER),
                        'idempotency_header': inbound.get('idempotency_header', IDEMPOTENCY_HEADER),
                        'event_name': inbound.get('event_name'),
                        'tenant_key': inbound.get('tenant_key', 'default'),
                        'mapping': inbound.get('mapping') or {},
                    }
    return sources


def _inbound_model():
    return get_model('WebhookInboundEvent') or get_model('WebhookInboundEvents')


def receive_inbound(source_name: str, payload: dict, headers: dict, *, raw_body: bytes = b'', actor=None) -> dict:
    sources = load_inbound_sources()
    src = sources.get(source_name)
    if src is None:
        raise IntegrationError(f'Unknown inbound webhook source: {source_name}')
    secret = resolve_secret(src.get('secret_ref'), src.get('secret_encrypted'))
    sig_header = str(src.get('signature_header') or SIGNATURE_HEADER)
    ts_header = str(src.get('timestamp_header') or TIMESTAMP_HEADER)
    id_header = str(src.get('idempotency_header') or IDEMPOTENCY_HEADER)
    signature = headers.get(sig_header) or headers.get(sig_header.lower())
    timestamp = headers.get(ts_header) or headers.get(ts_header.lower())
    allow_unsigned = bool(src.get('allow_unsigned'))
    if secret:
        body_bytes = raw_body or json.dumps(payload, default=str).encode('utf-8')
        if not verify_signature(secret, str(timestamp or ''), body_bytes, str(signature or '')):
            raise IntegrationError('Invalid webhook signature')
    elif not allow_unsigned:
        raise IntegrationError('Inbound webhook source requires a secret/signature')

    idempotency_key = headers.get(id_header) or headers.get(id_header.lower()) or payload.get('idempotency_key')
    if not idempotency_key:
        # derive deterministic key from payload hash to satisfy idempotency
        idempotency_key = hashlib.sha256((raw_body or json.dumps(payload, sort_keys=True, default=str).encode())).hexdigest()
    idempotency_key = str(idempotency_key)

    Inbound = _inbound_model()
    if Inbound is None:
        raise IntegrationError('Inbound event model not available')
    existing = Inbound.query.filter_by(source_name=source_name, idempotency_key=idempotency_key).first()
    if existing is not None:
        return {
            'id': existing.id,
            'status': existing.status,
            'idempotent': True,
            'result': getattr(existing, 'result_json', None),
        }

    command_name = src.get('command') or src.get('command_name')
    if not command_name:
        raise IntegrationError('Inbound source has no mapped command')

    # map payload
    mapped = _map_inbound_payload(src.get('mapping') or {}, payload)
    row = Inbound()
    row.source_name = source_name
    row.idempotency_key = idempotency_key
    row.command_name = command_name
    row.payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    row.status = 'received'
    row.received_at = _now()
    row.result_json = None
    db.session.add(row)
    db.session.flush()

    from hms.services.qf_language import run_command_spec
    # find command spec
    spec = _find_command_spec(command_name)
    if spec is None:
        row.status = 'failed'
        row.error = f'Command not found: {command_name}'
        row.processed_at = _now()
        db.session.commit()
        raise IntegrationError(row.error)

    context = {'actor': actor, 'tenant_key': src.get('tenant_key') or 'default', 'session': {}}
    try:
        result = run_command_spec(spec, context, mapped)
        db.session.flush()
        row.status = 'processed'
        row.result_json = result if isinstance(result, dict) else {'result': result}
        row.processed_at = _now()
        db.session.commit()
        _audit('webhook_inbound', row.id, 'processed', {'source': source_name, 'command': command_name})
        return {'id': row.id, 'status': 'processed', 'idempotent': False, 'result': row.result_json}
    except Exception as exc:
        db.session.rollback()
        # re-load row after rollback
        row2 = Inbound.query.filter_by(source_name=source_name, idempotency_key=idempotency_key).first()
        if row2 is None:
            row2 = Inbound(source_name=source_name, idempotency_key=idempotency_key,
                           command_name=command_name, payload_hash=row.payload_hash,
                           status='failed', error=str(exc)[:1000], received_at=_now(), processed_at=_now())
            db.session.add(row2)
        else:
            row2.status = 'failed'
            row2.error = str(exc)[:1000]
            row2.processed_at = _now()
        db.session.commit()
        _audit('webhook_inbound', row2.id, 'failed', {'source': source_name, 'command': command_name, 'error': row2.error})
        raise


def _map_inbound_payload(mapping: dict, payload: dict) -> dict:
    if not mapping:
        return payload if isinstance(payload, dict) else {'payload': payload}
    from hms.services.qf_language import safe_eval
    out = {}
    for key, spec in mapping.items():
        if isinstance(spec, str):
            # dotted path or expr
            if spec.startswith('$.'):
                parts = spec[2:].split('.')
                val = payload
                for p in parts:
                    if isinstance(val, dict):
                        val = val.get(p)
                    else:
                        val = None
                        break
                out[key] = val
            else:
                try:
                    out[key] = safe_eval(spec, {'payload': payload, 'data': payload, **(payload if isinstance(payload, dict) else {})})
                except Exception:
                    out[key] = payload.get(spec) if isinstance(payload, dict) else None
        elif isinstance(spec, dict) and 'expr' in spec:
            try:
                out[key] = safe_eval(spec['expr'], {'payload': payload, 'data': payload, **(payload if isinstance(payload, dict) else {})})
            except Exception:
                out[key] = spec.get('default')
        else:
            out[key] = spec
    return out


def _find_command_spec(command_name: str) -> dict | None:
    # look in loaded page commands
    try:
        from hms.services.pages import PAGE_COMMANDS
        spec = PAGE_COMMANDS.get(command_name)
        if spec:
            return spec
    except Exception:
        pass
    # declarative QF services (qf/services/*.yaml)
    try:
        from hms.services.qf_services import resolve as resolve_service
        entry = resolve_service(command_name, 'command')
        if entry is not None:
            spec = dict(entry.get('spec') or {})
            spec.setdefault('service_name', command_name)
            spec.setdefault('key', command_name)
            for key in ('permission', 'permissions', 'all_permissions', 'any_permissions', 'db_guard', 'service'):
                if key in entry and key not in spec:
                    spec[key] = entry[key]
            # provider qf commands are executed by run_command_spec via service bridge
            if entry.get('provider') == 'qf':
                # ensure qf_language takes the service override path
                spec.setdefault('service', spec.get('service') or 'domain.system')
                return spec
            return spec
    except Exception:
        pass
    # search page definitions
    try:
        from hms.services.pages import PAGE_DIRS
        dirs = PAGE_DIRS
    except Exception:
        dirs = [str(ROOT / 'hms' / 'pages' / 'definitions')]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(('.yaml', '.yml')):
                continue
            try:
                doc = yaml.load(open(os.path.join(d, name), encoding='utf-8'), Loader=LOADER) or {}
            except Exception:
                continue
            cmds = (doc.get('commands') or {})
            if command_name in cmds:
                spec = cmds[command_name]
                if isinstance(spec, dict):
                    spec.setdefault('key', command_name)
                return spec
    return None


# ---------------------------------------------------------------------------
# Connector runtime
# ---------------------------------------------------------------------------

def load_connectors() -> list[dict]:
    out = []
    Conn = get_model('IntegrationConnector') or get_model('IntegrationConnectors')
    if Conn is not None:
        for row in Conn.query.order_by(Conn.id.asc()).all():
            out.append(_connector_from_row(row))
    names = {c['name'] for c in out}
    meta = _yaml_integrations()
    for name, spec in meta.get('connectors') or {}.items():
        if name in names:
            continue
        out.append({
            'id': None, 'name': name, 'provider': spec.get('provider', 'http'),
            'description': spec.get('description'), 'auth_type': spec.get('auth_type', 'none'),
            'config_schema': spec.get('config_schema') or {}, 'config': spec.get('config') or {},
            'secret_refs': spec.get('secret_refs') or {}, 'request_mapping': spec.get('request_mapping') or {},
            'response_mapping': spec.get('response_mapping') or {}, 'test_action': spec.get('test_action') or {},
            'is_active': spec.get('active', True), 'tenant_key': spec.get('tenant_key', 'default'), 'source': 'yaml',
        })
    return out


def _connector_from_row(row) -> dict:
    def _j(v):
        if isinstance(v, str):
            try: return json.loads(v)
            except Exception: return {}
        return v or {}
    return {
        'id': row.id, 'name': row.name, 'provider': getattr(row, 'provider', 'http'),
        'description': getattr(row, 'description', None), 'auth_type': getattr(row, 'auth_type', 'none'),
        'config_schema': _j(getattr(row, 'config_schema', None)),
        'config': _j(getattr(row, 'config', None)),
        'secret_refs': _j(getattr(row, 'secret_refs', None)),
        'request_mapping': _j(getattr(row, 'request_mapping', None)),
        'response_mapping': _j(getattr(row, 'response_mapping', None)),
        'test_action': _j(getattr(row, 'test_action', None)),
        'is_active': bool(getattr(row, 'is_active', True)),
        'tenant_key': getattr(row, 'tenant_key', 'default') or 'default',
        'source': 'db',
    }


def _apply_auth(headers: dict, connector: dict) -> dict:
    auth_type = (connector.get('auth_type') or 'none').lower()
    config = connector.get('config') or {}
    secrets = connector.get('secret_refs') or {}
    if auth_type == 'bearer':
        token = resolve_secret(secrets.get('token_ref'), secrets.get('token_encrypted')) or config.get('token')
        if token:
            headers['Authorization'] = f'Bearer {token}'
    elif auth_type == 'api_key':
        key = resolve_secret(secrets.get('api_key_ref'), secrets.get('api_key_encrypted')) or config.get('api_key')
        header_name = config.get('api_key_header') or 'X-API-Key'
        if key:
            headers[header_name] = key
    elif auth_type == 'basic':
        user = config.get('username') or ''
        pwd = resolve_secret(secrets.get('password_ref'), secrets.get('password_encrypted')) or config.get('password') or ''
        if user or pwd:
            token = base64.b64encode(f'{user}:{pwd}'.encode()).decode()
            headers['Authorization'] = f'Basic {token}'
    return headers


def test_connector(connector_name: str, *, actor=None) -> dict:
    connector = None
    for c in load_connectors():
        if c['name'] == connector_name:
            connector = c
            break
    if connector is None:
        raise IntegrationError('Connector not found')
    test = connector.get('test_action') or {}
    url = test.get('url') or (connector.get('config') or {}).get('base_url')
    if not url:
        return {'ok': True, 'message': 'No test URL configured; connector config validated', 'connector': connector_name}
    validate_target_url(url)
    method = (test.get('method') or 'GET').upper()
    headers = {'Accept': 'application/json', 'User-Agent': 'QF-Connector/1.0'}
    headers = _apply_auth(headers, connector)
    body = None
    if test.get('body') is not None:
        body = json.dumps(test['body']).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError, URLError
    req = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=int(test.get('timeout') or 10)) as resp:
            raw = resp.read() or b''
            return {'ok': True, 'status': resp.status, 'connector': connector_name, 'body': raw.decode('utf-8', errors='replace')[:1000]}
    except HTTPError as exc:
        return {'ok': False, 'status': exc.code, 'connector': connector_name, 'error': exc.read().decode('utf-8', errors='replace')[:500]}
    except URLError as exc:
        return {'ok': False, 'connector': connector_name, 'error': str(exc.reason)}


def _audit(entity, entity_id, action, values=None):
    try:
        from hms.utils import log_audit_event
        log_audit_event(entity, entity_id, action, new_values=redact(values or {}))
    except Exception:
        pass


def dispatch_command_webhooks(command_name: str, *, spec: dict = None, context: dict = None, data: dict = None, result: dict = None):
    """Dispatch webhooks for a successful command."""
    payload = {
        'command': command_name,
        'input': redact(data or {}),
        'result': redact(result or {}),
    }
    tenant_key = (context or {}).get('tenant_key') or 'default'
    event_name = f'command.{command_name}'
    # Also dispatch generic command.* selector match
    _enqueue_after_commit(event_name, payload, tenant_key=tenant_key, context=context)


def _enqueue_after_commit(event_name: str, payload: dict, *, tenant_key: str, context: dict = None):
    try:
        from flask import has_request_context, after_this_request, current_app
        if has_request_context():
            app = current_app._get_current_object()
            def _after(resp):
                try:
                    with app.app_context():
                        dispatch_event(event_name, payload, tenant_key=tenant_key, context=context)
                        db.session.commit()
                except Exception:
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
                return resp
            after_this_request(_after)
            return
    except Exception:
        pass
    # no request context: dispatch now (caller manages transaction)
    try:
        dispatch_event(event_name, payload, tenant_key=tenant_key, context=context)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Domain service handlers (admin/builder UI + generic commands)
# ---------------------------------------------------------------------------

def _actor_id(context):
    actor = (context or {}).get('actor')
    return getattr(actor, 'id', None)


def _parse_json_field(value, default=None):
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            raise IntegrationError('Invalid JSON value')
    return value


def webhook_subscription_save(context, payload):
    Sub = get_model('WebhookSubscription') or get_model('WebhookSubscriptions')
    if Sub is None:
        raise IntegrationError('WebhookSubscription model not available')
    data = payload or {}
    row_id = data.get('id') or data.get('subscription_id')
    row = db.session.get(Sub, int(row_id)) if row_id else None
    if row is None:
        row = Sub()
        row.created_at = _now()
        db.session.add(row)
    name = (data.get('name') or '').strip()
    event_selector = (data.get('event_selector') or data.get('event') or '').strip()
    target_url = (data.get('target_url') or data.get('url') or '').strip()
    if not name:
        raise IntegrationError('Subscription name is required')
    if not event_selector:
        raise IntegrationError('Event selector is required')
    if not target_url:
        raise IntegrationError('Target URL is required')
    validate_target_url(target_url)
    row.name = name
    row.event_selector = event_selector
    row.target_url = target_url
    row.secret_ref = (data.get('secret_ref') or None) or None
    secret = data.get('secret')
    if secret not in (None, ''):
        row.secret_encrypted = encrypt_secret(str(secret))
    elif data.get('clear_secret'):
        row.secret_encrypted = None
    row.headers_json = _parse_json_field(data.get('headers_json') or data.get('headers'), default={}) or {}
    row.payload_template = data.get('payload_template') or None
    row.is_active = str(data.get('is_active', True)).lower() not in ('false', '0', 'no', 'off')
    row.tenant_key = (data.get('tenant_key') or 'default').strip() or 'default'
    row.retry_max = int(data.get('retry_max') or DEFAULT_MAX_ATTEMPTS)
    row.timeout_seconds = int(data.get('timeout_seconds') or DEFAULT_TIMEOUT)
    row.description = data.get('description') or None
    row.updated_at = _now()
    row.created_by = _actor_id(context) or getattr(row, 'created_by', None)
    db.session.flush()
    _audit('webhook_subscription', row.id, 'save', {'name': row.name, 'event_selector': row.event_selector, 'target_url': row.target_url, 'active': row.is_active})
    db.session.commit()
    return {'id': row.id, 'name': row.name, 'message': f"Webhook subscription '{row.name}' saved."}


def webhook_subscription_toggle(context, payload):
    Sub = get_model('WebhookSubscription') or get_model('WebhookSubscriptions')
    row = db.session.get(Sub, int((payload or {}).get('id') or 0))
    if row is None:
        raise IntegrationError('Subscription not found')
    row.is_active = not bool(row.is_active)
    row.updated_at = _now()
    db.session.commit()
    _audit('webhook_subscription', row.id, 'toggle', {'active': row.is_active})
    return {'id': row.id, 'is_active': row.is_active, 'message': f"Subscription {'enabled' if row.is_active else 'disabled'}."}


def webhook_delivery_replay_cmd(context, payload):
    delivery_id = (payload or {}).get('id') or (payload or {}).get('delivery_id')
    if not delivery_id:
        raise IntegrationError('delivery_id is required')
    result = replay_delivery(int(delivery_id), actor=(context or {}).get('actor'))
    return {**result, 'message': f"Delivery #{delivery_id} queued for replay."}


def webhook_delivery_process_due(context, payload):
    limit = int((payload or {}).get('limit') or 50)
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        app = None
    count = deliver_pending(limit=limit, app=app)
    return {'processed': count, 'message': f'Processed {count} due webhook deliveries.'}


def connector_save(context, payload):
    Conn = get_model('IntegrationConnector') or get_model('IntegrationConnectors')
    if Conn is None:
        raise IntegrationError('IntegrationConnector model not available')
    data = payload or {}
    row_id = data.get('id') or data.get('connector_id')
    row = db.session.get(Conn, int(row_id)) if row_id else None
    if row is None:
        row = Conn()
        row.created_at = _now()
        db.session.add(row)
    name = (data.get('name') or '').strip()
    if not name:
        raise IntegrationError('Connector name is required')
    row.name = name
    row.provider = (data.get('provider') or 'http').strip() or 'http'
    row.description = data.get('description') or None
    row.auth_type = (data.get('auth_type') or 'none').strip() or 'none'
    row.config_schema = _parse_json_field(data.get('config_schema'), default={}) or {}
    row.config = _parse_json_field(data.get('config'), default={}) or {}
    secret_refs = _parse_json_field(data.get('secret_refs'), default={}) or {}
    # encrypt any plain secret values passed as secret_values
    secret_values = _parse_json_field(data.get('secret_values'), default={}) or {}
    for k, v in secret_values.items():
        if v not in (None, ''):
            secret_refs[k] = secret_refs.get(k) or k
            # store encrypted in config-adjacent encrypted refs by convention
            row_config = row.config if isinstance(row.config, dict) else {}
            enc = row_config.get('_encrypted') or {}
            enc[k] = encrypt_secret(str(v))
            row_config['_encrypted'] = enc
            row.config = row_config
    row.secret_refs = secret_refs
    row.request_mapping = _parse_json_field(data.get('request_mapping'), default={}) or {}
    row.response_mapping = _parse_json_field(data.get('response_mapping'), default={}) or {}
    row.test_action = _parse_json_field(data.get('test_action'), default={}) or {}
    row.is_active = str(data.get('is_active', True)).lower() not in ('false', '0', 'no', 'off')
    row.tenant_key = (data.get('tenant_key') or 'default').strip() or 'default'
    row.updated_at = _now()
    row.created_by = _actor_id(context) or getattr(row, 'created_by', None)
    db.session.flush()
    _audit('integration_connector', row.id, 'save', {'name': row.name, 'provider': row.provider, 'auth_type': row.auth_type})
    db.session.commit()
    return {'id': row.id, 'name': row.name, 'message': f"Connector '{row.name}' saved."}


def connector_test_cmd(context, payload):
    name = (payload or {}).get('name') or (payload or {}).get('connector_name')
    if not name:
        # allow id lookup
        cid = (payload or {}).get('id') or (payload or {}).get('connector_id')
        if cid:
            Conn = get_model('IntegrationConnector') or get_model('IntegrationConnectors')
            row = db.session.get(Conn, int(cid)) if Conn else None
            if row:
                name = row.name
    if not name:
        raise IntegrationError('Connector name is required')
    result = test_connector(name, actor=(context or {}).get('actor'))
    _audit('integration_connector', None, 'test', {'name': name, 'ok': result.get('ok')})
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    if not result.get('ok'):
        raise IntegrationError(result.get('error') or 'Connector test failed')
    return {**result, 'message': f"Connector '{name}' test succeeded."}


def webhook_subscription_list(context, params):
    rows = []
    for sub in load_subscriptions(active_only=False):
        rows.append({
            'id': sub.get('id'),
            'name': sub.get('name'),
            'event_selector': sub.get('event_selector'),
            'target_url': sub.get('target_url'),
            'is_active': sub.get('is_active', True),
            'tenant_key': sub.get('tenant_key') or 'default',
            'source': sub.get('source') or 'db',
            'retry_max': sub.get('retry_max'),
            'timeout_seconds': sub.get('timeout_seconds'),
            'has_secret': bool(sub.get('secret_ref') or sub.get('secret_encrypted')),
            'secret_ref': sub.get('secret_ref') or '',
        })
    # simple filters
    q = (params or {}).get('q', '').strip().lower()
    if q:
        rows = [r for r in rows if q in str(r.get('name','')).lower() or q in str(r.get('event_selector','')).lower() or q in str(r.get('target_url','')).lower()]
    return rows


def connector_list(context, params):
    rows = []
    for c in load_connectors():
        rows.append({
            'id': c.get('id'),
            'name': c.get('name'),
            'provider': c.get('provider'),
            'description': c.get('description'),
            'auth_type': c.get('auth_type'),
            'is_active': c.get('is_active', True),
            'tenant_key': c.get('tenant_key') or 'default',
            'source': c.get('source') or 'db',
            'has_secret_refs': bool(c.get('secret_refs')),
        })
    q = (params or {}).get('q', '').strip().lower()
    if q:
        rows = [r for r in rows if q in str(r.get('name','')).lower() or q in str(r.get('provider','')).lower()]
    return rows


def register_domain_services():
    # Register integration handlers on the system domain service.
    try:
        from hms.services.qf_domain import register
    except Exception:
        return
    for name, func in (
        ('integrations.webhooks.list', webhook_subscription_list),
        ('integrations.connectors.list', connector_list),
    ):
        try:
            register('domain.system', 'query', name, func)
        except Exception:
            pass
    for name, func in (
        ('integrations.webhook.save', webhook_subscription_save),
        ('integrations.webhook.toggle', webhook_subscription_toggle),
        ('integrations.delivery.replay', webhook_delivery_replay_cmd),
        ('integrations.delivery.process_due', webhook_delivery_process_due),
        ('integrations.connector.save', connector_save),
        ('integrations.connector.test', connector_test_cmd),
    ):
        try:
            register('domain.system', 'command', name, func)
        except Exception:
            pass


# Register on import so QF page queries/commands resolve.
try:
    register_domain_services()
except Exception:
    pass
