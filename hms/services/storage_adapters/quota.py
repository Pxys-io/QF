"""Per-tenant storage quota accounting."""
from __future__ import annotations

from typing import Any

from hms.services.qf_models import get_model


class QuotaExceededError(Exception):
    pass


def _model():
    return get_model('StorageQuota')


def get_quota(tenant_key: str = 'default'):
    M = _model()
    if M is None:
        return None
    row = M.query.filter_by(tenant_key=tenant_key).first()
    if row is None:
        row = M(tenant_key=tenant_key, quota_bytes=0, used_bytes=0, file_count=0)
        from hms.extensions import db
        db.session.add(row)
        db.session.commit()
    return row


def set_quota(tenant_key: str, quota_bytes: int):
    row = get_quota(tenant_key)
    row.quota_bytes = int(quota_bytes or 0)
    from hms.extensions import db
    db.session.commit()
    return row


def usage(tenant_key: str = 'default') -> int:
    row = get_quota(tenant_key)
    return int(row.used_bytes or 0) if row else 0


def record_upload(tenant_key: str, size: int):
    row = get_quota(tenant_key)
    if row is None:
        return
    row.used_bytes = int(row.used_bytes or 0) + int(size or 0)
    row.file_count = int(row.file_count or 0) + 1
    from hms.extensions import db
    db.session.commit()


def record_delete(tenant_key: str, size: int):
    row = get_quota(tenant_key)
    if row is None:
        return
    row.used_bytes = max(0, int(row.used_bytes or 0) - int(size or 0))
    row.file_count = max(0, int(row.file_count or 0) - 1)
    from hms.extensions import db
    db.session.commit()


def check_quota(tenant_key: str, size: int, quota_bytes: int | None = None):
    row = get_quota(tenant_key)
    q = quota_bytes if quota_bytes is not None else (row.quota_bytes if row else 0)
    used = row.used_bytes if row else 0
    if q and (int(used or 0) + int(size or 0) > int(q)):
        raise QuotaExceededError('Storage quota exceeded')


def enforce_quota(tenant_key: str, size: int, quota_bytes: int | None = None):
    check_quota(tenant_key, size, quota_bytes)
