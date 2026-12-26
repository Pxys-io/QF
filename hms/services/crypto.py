"""Small symmetric encryption helper for storing secrets at rest."""
from __future__ import annotations

import base64
import hashlib

from flask import current_app


def _fernet():
    from cryptography.fernet import Fernet
    secret = (current_app.config.get('SECRET_KEY') or 'dev-only-secret').encode()
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def encrypt(value):
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        import json
        value = json.dumps(value)
    return _fernet().encrypt(str(value).encode()).decode()


def decrypt(value):
    if value is None:
        return None
    try:
        return _fernet().decrypt(value.encode()).decode()
    except Exception:
        return None
