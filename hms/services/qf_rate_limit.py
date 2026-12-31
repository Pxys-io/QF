"""Generic rate limiting for QF route classes.

Policies are declarative (defaults + env/config overrides) and enforced in
middleware. Limits are keyed per tenant/IP/token/user and route class
(api, auth, upload, action). Responses include 429 + Retry-After and
X-RateLimit-* headers; limit decisions are audited/metriced.
"""
from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from typing import Any

from flask import g, request

# (window_seconds, max_requests)
DEFAULT_POLICIES: dict[str, dict[str, int]] = {
    'auth':   {'limit': 20,  'window': 60},
    'upload': {'limit': 30,  'window': 60},
    'action': {'limit': 120, 'window': 60},
    'api':    {'limit': 300, 'window': 60},
}

_ROUTE_CLASSES = ('auth', 'upload', 'action', 'api')

_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_LOCK = threading.Lock()


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except Exception:
        return default


def policy_for(route_class: str) -> dict[str, int]:
    rc = route_class if route_class in DEFAULT_POLICIES else 'api'
    base = dict(DEFAULT_POLICIES[rc])
    # global defaults (optional)
    if os.environ.get('QF_RATELIMIT_LIMIT'):
        base['limit'] = _env_int('QF_RATELIMIT_LIMIT', base['limit'])
    if os.environ.get('QF_RATELIMIT_WINDOW'):
        base['window'] = _env_int('QF_RATELIMIT_WINDOW', base['window'])
    # per-class overrides (most specific)
    base['limit'] = _env_int(f'QF_RATELIMIT_{rc.upper()}_LIMIT', base['limit'])
    base['window'] = _env_int(f'QF_RATELIMIT_{rc.upper()}_WINDOW', base['window'])
    return base


def classify_route(path: str | None = None, method: str | None = None) -> str | None:
    """Return route class or None if not rate-limited."""
    p = (path or request.path or '').lower()
    m = (method or request.method or 'GET').upper()

    # never limit static/health noise unless explicitly api
    if p in ('/health', '/favicon.ico'):
        return None
    if p.startswith('/static/') or p.startswith('/uploads/'):
        return None

    # auth
    if p.startswith('/auth/login') or p.startswith('/auth/register'):
        return 'auth'
    if p.endswith('/auth/token') or p.endswith('/token') or p.endswith('/login'):
        # API token endpoints
        return 'auth'

    # upload
    if '/upload' in p:
        return 'upload'

    # action / command execution
    if '/commands/' in p or '/command/' in p:
        return 'action'
    # QF page action posts (form submissions) are actions
    if p.startswith('/q/') and m == 'POST':
        return 'action'

    # api
    if p.startswith('/api/') or p.startswith('/q/api/'):
        return 'api'

    return None


def _actor_identity() -> tuple[str | None, str | None]:
    """Return (user_key, tenant_key) from request context if available."""
    user_key = None
    tenant_key = None
    # resolved actor set by our middleware or api
    actor = getattr(g, 'qf_actor', None)
    if actor is None:
        try:
            from flask_login import current_user
            if getattr(current_user, 'is_authenticated', False):
                actor = current_user
        except Exception:
            actor = None
    if actor is not None:
        uid = getattr(actor, 'id', None)
        uname = getattr(actor, 'username', None)
        if uid is not None:
            user_key = f'user:{uid}'
        elif uname:
            user_key = f'user:{uname}'
        tenant_key = getattr(actor, 'tenant_key', None) or getattr(actor, 'tenant', None)
    # explicit tenant header (scoped integrations)
    tenant_key = request.headers.get('X-Tenant-Key') or request.headers.get('X-Tenant') or tenant_key or 'default'
    return user_key, str(tenant_key)


def _token_key() -> str | None:
    auth = request.headers.get('Authorization', '')
    if auth.lower().startswith('bearer '):
        token = auth.split(' ', 1)[1].strip()
        if token:
            # don't store raw token; hash-like short fingerprint
            import hashlib
            fp = hashlib.sha256(token.encode()).hexdigest()[:16]
            return f'token:{fp}'
    api_key = request.headers.get('X-API-Key')
    if api_key:
        import hashlib
        fp = hashlib.sha256(api_key.encode()).hexdigest()[:16]
        return f'apikey:{fp}'
    return None


def _ip_key() -> str:
    forwarded = (request.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
    ip = forwarded or request.remote_addr or 'unknown'
    return f'ip:{ip}'


def rate_key(route_class: str) -> str:
    user_key, tenant_key = _actor_identity()
    token_key = _token_key()
    ip_key = _ip_key()
    principal = token_key or user_key or ip_key
    # key includes tenant + principal + route class per issue requirement
    return f'rl:{route_class}:tenant:{tenant_key}:{principal}'


def check(route_class: str) -> dict[str, Any]:
    pol = policy_for(route_class)
    limit = max(1, int(pol['limit']))
    window = max(1, int(pol['window']))
    key = rate_key(route_class)
    now = time.time()
    cutoff = now - window
    with _LOCK:
        bucket = _BUCKETS[key]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        remaining = max(0, limit - len(bucket))
        allowed = len(bucket) < limit
        retry_after = 0
        if allowed:
            bucket.append(now)
            remaining = max(0, limit - len(bucket))
        else:
            oldest = bucket[0] if bucket else now
            retry_after = max(1, int(window - (now - oldest) + 0.999))
        reset = int(now + (retry_after if not allowed else window))
    return {
        'allowed': allowed,
        'limit': limit,
        'remaining': remaining,
        'reset': reset,
        'retry_after': retry_after,
        'window': window,
        'key': key,
        'route_class': route_class,
    }


def apply_headers(response, info: dict[str, Any]):
    response.headers['X-RateLimit-Limit'] = str(info['limit'])
    response.headers['X-RateLimit-Remaining'] = str(info['remaining'])
    response.headers['X-RateLimit-Reset'] = str(info['reset'])
    response.headers['X-RateLimit-Policy'] = f"{info['route_class']};w={info['window']};limit={info['limit']}"
    if not info.get('allowed', True):
        response.headers['Retry-After'] = str(max(1, int(info.get('retry_after') or 1)))
    return response


def audit_limit(info: dict[str, Any], *, path: str = None):
    try:
        from hms.utils import log_audit_event
        from hms.extensions import db
        payload = {
            'route_class': info.get('route_class'),
            'path': path or request.path,
            'limit': info.get('limit'),
            'window': info.get('window'),
            'retry_after': info.get('retry_after'),
            'key': info.get('key'),
        }
        # avoid storing raw secrets; key is already fingerprinted
        log_audit_event('rate_limit', None, 'rate_limited', new_values=payload)
        db.session.commit()
    except Exception:
        try:
            from hms.extensions import db
            db.session.rollback()
        except Exception:
            pass


def rate_limit_middleware():
    """Flask before_request handler. Returns 429 response when limited."""
    route_class = classify_route()
    if route_class is None:
        return None
    info = check(route_class)
    g.qf_rate_limit = info
    if info['allowed']:
        return None
    audit_limit(info)
    from flask import jsonify
    resp = jsonify({
        'error': 'Rate limit exceeded',
        'message': f"Too many {route_class} requests. Please retry later.",
        'route_class': route_class,
        'retry_after': info['retry_after'],
    })
    resp.status_code = 429
    apply_headers(resp, info)
    return resp


def after_request(response):
    info = getattr(g, 'qf_rate_limit', None)
    if info:
        apply_headers(response, info)
    return response
