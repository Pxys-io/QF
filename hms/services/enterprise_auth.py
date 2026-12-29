"""Enterprise authentication helpers: API tokens, scopes, 2FA, session hardening."""
from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import g, request, session

from hms.extensions import db
from hms.models import ApiToken, ServiceAccount, TwoFactorSecret, RecoveryCode


TOKEN_PREFIX = "gw_"


def utcnow():
    return datetime.utcnow()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def token_expired(token: ApiToken) -> bool:
    if token.revoked:
        return True
    if token.expires_at is not None and token.expires_at < utcnow():
        return True
    return False


def principal_for_token(token: ApiToken):
    from types import SimpleNamespace
    if token.service_account_id:
        sa = db.session.get(ServiceAccount, token.service_account_id)
        if not sa or not sa.is_active:
            return None
        role = sa.role
        principal = SimpleNamespace(
            id=sa.id,
            username=sa.name,
            email=None,
            role=role,
            active=True,
            is_authenticated=True,
            is_active=True,
            is_service_account=True,
            token=token,
        )
        principal.get_id = lambda: f"sa:{sa.id}"
        return principal
    user = db.session.get(__import__("hms.models", fromlist=["User"]).User, token.user_id)
    if not user or not user.active:
        return None
    principal = SimpleNamespace(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        active=True,
        is_authenticated=True,
        is_active=True,
        is_service_account=False,
        token=token,
    )
    principal.get_id = lambda: f"token:{token.id}"
    return principal


def load_token_from_request():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    raw = auth[len("Bearer "):].strip()
    if not raw:
        return None
    hashed = hash_token(raw)
    token = ApiToken.query.filter_by(token_hash=hashed).first()
    if token is None or token_expired(token):
        return None
    principal = principal_for_token(token)
    if principal is None:
        return None
    token.last_used_at = utcnow()
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    g.auth_token = token
    g.auth_principal = principal
    return principal


def scope_allowed(token: ApiToken, req) -> bool:
    scopes = token.scopes or []
    if not scopes:
        scopes = ["*"]
    if "*" in scopes or "admin" in scopes:
        return True
    path = req.path or ""
    method = req.method.upper()

    # Management endpoints require admin scope.
    if path.startswith("/auth"):
        return False

    # Action endpoints require action/write scope.
    if "/action/" in path or path.endswith("/action"):
        if "action" in scopes or "write" in scopes:
            # granular check
            for scope in scopes:
                s = str(scope)
                if s in ("action", "write"):
                    return True
                if ":" in s:
                    kind, target = s.split(":", 1)
                    if kind in ("action", "write") and (not target or target in path):
                        return True
            return False
        return False

    # Query endpoints require query/read scope.
    if path.startswith("/q/api/query/") or "/query/" in path:
        if "query" in scopes or "read" in scopes:
            for scope in scopes:
                s = str(scope)
                if s in ("query", "read"):
                    return True
                if ":" in s:
                    kind, target = s.split(":", 1)
                    if kind in ("query", "read") and (not target or target in path):
                        return True
            return False
        return False

    # Granular scope strings: match path substrings.
    for scope in scopes:
        s = str(scope)
        if s and s in path:
            return True
        if ":" in s:
            _, target = s.split(":", 1)
            if target and target in path:
                return True

    # Default: read scope allows GET on non-management paths.
    if method == "GET" and ("read" in scopes or "query" in scopes):
        return True
    if method in ("POST", "PUT", "PATCH", "DELETE") and ("write" in scopes or "action" in scopes):
        return True
    return False


def totp_secret() -> str:
    import pyotp
    return pyotp.random_base32()


def verify_totp(secret: str, code: str) -> bool:
    import pyotp
    try:
        return pyotp.TOTP(secret).verify(str(code).strip(), valid_window=1)
    except Exception:
        return False


def generate_recovery_codes(n: int = 10):
    codes = [secrets.token_hex(4).upper() for _ in range(n)]
    return codes


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def session_touch():
    now = utcnow().timestamp()
    session["last_activity"] = now
    if "auth_time" not in session:
        session["auth_time"] = now


def session_expired() -> bool:
    now = utcnow().timestamp()
    idle_limit = int(os.environ.get("SESSION_IDLE_SECONDS", "1800"))
    abs_limit = int(os.environ.get("SESSION_ABSOLUTE_SECONDS", "28800"))
    last = session.get("last_activity")
    auth_time = session.get("auth_time")
    if last is not None and (now - float(last)) > idle_limit:
        return True
    if auth_time is not None and (now - float(auth_time)) > abs_limit:
        return True
    return False
