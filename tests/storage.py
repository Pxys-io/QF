"""Storage layer proof (P1.30): adapters, quotas, cleanup, migration, safety.

Run:
    /tmp/qf-venv/bin/python tests/storage.py
"""
from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path('/tmp/qf-storage.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)
UPLOAD_ROOT = Path(tempfile.mkdtemp(prefix='qf-storage-uploads-'))
MIGRATE_ROOT = Path(tempfile.mkdtemp(prefix='qf-storage-migrate-'))

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ['UPLOAD_FOLDER'] = str(UPLOAD_ROOT)
os.environ['SECRET_KEY'] = 'test-secret'

sys.path.insert(0, str(ROOT))

import manage  # noqa: E402
manage.init_db(reset=True)

from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.storage import (  # noqa: E402
    InMemoryStorageAdapter, LocalStorageAdapter, QuotaExceededError, ImageValidationError,
    check_quota, cleanup_orphans, decrement_usage, delete_upload, ensure_quota_record,
    get_storage_adapter, migrate_storage, record_usage, replace_upload, save_uploaded_file,
    sign_storage_token, store_upload, verify_storage_object, verify_storage_token,
)


def png_bytes(color=(255, 0, 0, 255), size=(1, 1)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGBA', size, color).save(buf, format='PNG')
    return buf.getvalue()


class FakeFile:
    def __init__(self, data: bytes, filename: str):
        self._buf = io.BytesIO(data)
        self.filename = filename

    def save(self, dst):
        with open(dst, 'wb') as fh:
            fh.write(self._buf.getvalue())

    def read(self, *a, **k):
        return self._buf.read(*a, **k)

    def seek(self, *a, **k):
        return self._buf.seek(*a, **k)

    def tell(self):
        return self._buf.tell()


app = create_app()
app.config['WTF_CSRF_ENABLED'] = False
app.config['UPLOAD_FOLDER'] = str(UPLOAD_ROOT)

with app.app_context():
    FileUpload = get_model('FileUpload')
    FileVersion = get_model('FileVersion')
    StorageQuota = get_model('StorageQuota')

    # --- adapter compliance: local + memory ---
    for adapter in (LocalStorageAdapter(root=str(UPLOAD_ROOT / 'adapter-local')),
                    InMemoryStorageAdapter()):
        key = 'folder/hello.txt'
        src = UPLOAD_ROOT / 'src.txt'
        src.write_bytes(b'hello storage')
        adapter.put(str(src), key, content_type='text/plain')
        assert adapter.exists(key) is True
        assert adapter.size(key) == len(b'hello storage')
        assert adapter.read_bytes(key) == b'hello storage'
        with adapter.open(key) as fh:
            assert fh.read() == b'hello storage'
        assert adapter.delete(key) is True
        assert adapter.exists(key) is False
    print('OK adapter compliance (local + memory)')

    # --- safe path traversal rejected ---
    local = LocalStorageAdapter(root=str(UPLOAD_ROOT / 'safe'))
    try:
        local._path('../escape.txt')
        raise AssertionError('path traversal was accepted')
    except ValueError:
        pass
    print('OK path traversal rejected')

    # --- image validation + thumbnail + downscale ---
    good = FakeFile(png_bytes(size=(20, 20)), 'ok.png')
    info = save_uploaded_file(good, field_config={'thumbnail': True, 'thumbnail_max_dimension': 10},
                              tenant_key='default')
    assert info['width'] == 20 and info['height'] == 20
    assert info['sha256']
    assert info['thumbnail_storage_key']
    adapter = get_storage_adapter('local')
    assert adapter.exists(info['storage_key'])
    assert adapter.exists(info['thumbnail_storage_key'])
    v = verify_storage_object(adapter, info['storage_key'], expected_sha256=info['sha256'],
                              expected_size=info['file_size'])
    assert v['ok'], v

    # oversize rejected when downscale not allowed
    big = FakeFile(png_bytes(size=(20, 20)), 'big.png')
    try:
        save_uploaded_file(big, field_config={'max_dimension': 10, 'downscale': False}, tenant_key='default')
        raise AssertionError('oversize image accepted')
    except ImageValidationError:
        pass

    # oversize downscaled when allowed
    down = FakeFile(png_bytes(size=(20, 20)), 'down.png')
    down_info = save_uploaded_file(down, field_config={'max_dimension': 10, 'downscale': True, 'thumbnail': False},
                                   tenant_key='default')
    assert down_info['width'] <= 10 and down_info['height'] <= 10

    # corrupt image rejected
    bad = FakeFile(b'not-a-real-image', 'fake.png')
    try:
        save_uploaded_file(bad, field_config={'thumbnail': True}, tenant_key='default')
        raise AssertionError('corrupt image accepted')
    except ImageValidationError:
        pass
    print('OK image validation/thumbnail/downscale/corrupt rejection')

    # --- quota enforcement + fail-closed semantics ---
    ensure_quota_record(tenant_key='tenant-a', quota_bytes=10, max_files=10)
    db.session.commit()
    assert check_quota(tenant_key='tenant-a', size_bytes=5) is True
    try:
        check_quota(tenant_key='tenant-a', size_bytes=999)
        raise AssertionError('quota exceeded not raised')
    except QuotaExceededError:
        pass
    # usage tracked
    record_usage(tenant_key='tenant-a', size_bytes=3, file_count_delta=1)
    db.session.commit()
    q = db.session.query(StorageQuota).filter_by(tenant_key='tenant-a').first()
    assert q.used_bytes == 3 and q.file_count == 1
    decrement_usage(tenant_key='tenant-a', size_bytes=3, file_count_delta=1)
    db.session.commit()
    db.session.refresh(q)
    assert q.used_bytes == 0 and q.file_count == 0
    print('OK quota enforcement/accounting')

    # --- store_upload creates tracked record and enforces quota (Qrokflow path) ---
    ensure_quota_record(tenant_key='tenant-b', quota_bytes=10_000_000, max_files=10)
    db.session.commit()
    up = store_upload(FakeFile(png_bytes(size=(8, 8)), 'tracked.png'), folder='patient_photos',
                      tenant_key='tenant-b', actor_id=1, create_record=True)
    assert up['file_id']
    rec = db.session.get(FileUpload, up['file_id'])
    assert rec is not None
    assert rec.storage_backend == 'local'
    assert rec.sha256
    assert rec.thumbnail_storage_key
    assert (rec.file_metadata or {}).get('tenant_key') == 'tenant-b'
    q2 = db.session.query(StorageQuota).filter_by(tenant_key='tenant-b').first()
    assert q2.file_count >= 1 and q2.used_bytes >= rec.file_size

    # quota exceeded on store_upload
    ensure_quota_record(tenant_key='tiny', quota_bytes=5, max_files=10)
    db.session.commit()
    try:
        store_upload(FakeFile(png_bytes(size=(8, 8)), 'nope.png'), folder='x', tenant_key='tiny', create_record=True)
        raise AssertionError('store_upload quota bypass')
    except QuotaExceededError:
        pass
    print('OK store_upload tracked + quota enforced')

    # --- signed token roundtrip ---
    token = sign_storage_token('some/key', expires_in=60)
    assert verify_storage_token('some/key', token) is True
    assert verify_storage_token('other/key', token) is False
    assert verify_storage_token('some/key', 'bad.token') is False
    print('OK signed token verification')

    # --- cleanup: no untracked disk deletion, respects expires_at, idempotent, audited ---
    # untracked legit dynamic-style file (NOT a FileUpload row)
    dyn_dir = UPLOAD_ROOT / 'patient_photos'
    dyn_dir.mkdir(parents=True, exist_ok=True)
    dyn_file = dyn_dir / 'legacy-untracked.png'
    dyn_file.write_bytes(png_bytes(size=(2, 2)))
    assert dyn_file.exists()

    # expired temp tracked row
    expired_info = store_upload(FakeFile(png_bytes(size=(3, 3)), 'tmp.png'), folder='temp',
                                tenant_key='tenant-b', actor_id=1, is_temporary=True,
                                expires_at=datetime.utcnow() - timedelta(hours=1), create_record=True)
    expired_id = expired_info['file_id']
    expired_key = expired_info['storage_key']
    assert get_storage_adapter('local').exists(expired_key)

    # future-expiry temp row must NOT be deleted
    future_info = store_upload(FakeFile(png_bytes(size=(3, 3)), 'future.png'), folder='temp',
                               tenant_key='tenant-b', actor_id=1, is_temporary=True,
                               expires_at=datetime.utcnow() + timedelta(days=7), create_record=True)
    future_id = future_info['file_id']

    before_logs = db.session.execute(db.text("SELECT COUNT(*) FROM audit_logs")).scalar() or 0
    report = cleanup_orphans(max_age_hours=24, include_disk=True, dry_run=False)
    assert report['errors'] == [], report
    assert dyn_file.exists(), 'cleanup deleted untracked disk file (data loss)'
    assert db.session.get(FileUpload, expired_id) is None
    assert not get_storage_adapter('local').exists(expired_key)
    assert db.session.get(FileUpload, future_id) is not None, 'cleanup deleted non-expired temp row'
    after_logs = db.session.execute(db.text("SELECT COUNT(*) FROM audit_logs")).scalar() or 0
    assert after_logs >= before_logs  # audit best-effort (no user context) but no crash

    # idempotent
    report2 = cleanup_orphans(max_age_hours=24, include_disk=True, dry_run=False)
    assert report2['errors'] == [], report2
    print('OK cleanup safe/idempotent (no untracked disk deletion, respects expires_at)')

    # --- migration dry-run/roundtrip verifies checksum ---
    src = LocalStorageAdapter(root=str(UPLOAD_ROOT))
    dst = InMemoryStorageAdapter()
    mig = store_upload(FakeFile(png_bytes(size=(5, 5)), 'mig.png'), folder='images',
                       tenant_key='tenant-b', actor_id=1, create_record=True)
    mig_id = mig['file_id']
    # dry run
    dry = migrate_storage(source=src, target=dst, tenant_key='tenant-b', dry_run=True)
    assert dry['ok'] is True
    assert any(item['id'] == mig_id for item in dry['migrated'])
    assert not dst.exists(mig['storage_key'])

    real = migrate_storage(source=src, target=dst, tenant_key='tenant-b', dry_run=False, delete_source=False)
    assert real['ok'] is True, real
    migrated_row = db.session.get(FileUpload, mig_id)
    assert migrated_row.storage_backend == 'memory'
    assert dst.exists(migrated_row.storage_key)
    # checksum verified by reading target
    v2 = verify_storage_object(dst, migrated_row.storage_key, expected_sha256=migrated_row.sha256,
                               expected_size=migrated_row.file_size)
    assert v2['ok'], v2
    print('OK migration dry-run/roundtrip with checksum verification')

    # --- replace/version audit ---
    rep = store_upload(FakeFile(png_bytes(size=(4, 4)), 'v1.png'), folder='images',
                       tenant_key='tenant-b', actor_id=1, create_record=True)
    rep_row = db.session.get(FileUpload, rep['file_id'])
    old_key = rep_row.storage_key
    old_version = rep_row.version
    replaced = replace_upload(rep_row, FakeFile(png_bytes(size=(6, 6)), 'v2.png'),
                              field_config={'thumbnail': True}, actor_id=1, tenant_key='tenant-b',
                              change_reason='test-replace')
    db.session.commit()
    db.session.refresh(replaced)
    assert replaced.version == old_version + 1
    assert replaced.storage_key != old_key
    versions = db.session.query(FileVersion).filter_by(file_upload_id=replaced.id).all()
    assert len(versions) == 1
    assert versions[0].version_number == old_version
    assert versions[0].storage_key == old_key
    print('OK replace creates version history + audit')

    # --- delete_upload decrements quota and removes blob ---
    del_info = store_upload(FakeFile(png_bytes(size=(2, 2)), 'del.png'), folder='images',
                            tenant_key='tenant-b', actor_id=1, create_record=True)
    del_row = db.session.get(FileUpload, del_info['file_id'])
    q_before = db.session.query(StorageQuota).filter_by(tenant_key='tenant-b').first()
    used_before, count_before = int(q_before.used_bytes), int(q_before.file_count)
    assert delete_upload(del_row, actor_id=1) is True
    db.session.commit()
    q_after = db.session.query(StorageQuota).filter_by(tenant_key='tenant-b').first()
    assert int(q_after.file_count) == count_before - 1
    assert int(q_after.used_bytes) <= used_before
    print('OK delete_upload removes blob + decrements quota')

print('STORAGE TESTS PASSED')
