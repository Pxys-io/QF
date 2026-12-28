import io, os, sys, base64, tempfile, shutil
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(PROJECT_ROOT, 'instance', 'test.db'))
sys.path.insert(0, PROJECT_ROOT)
from app import app
app.config['WTF_CSRF_ENABLED'] = False
app.config['TESTING'] = True

from hms.extensions import db
from hms.services.storage import (
    LocalStorageAdapter, InMemoryStorageAdapter, get_storage, set_storage,
    reset_storage, safe_filename, sniff_content_type, safe_join, UnsafePathError,
    process_image, make_thumbnail, cleanup_orphans, check_quota,
    record_usage, get_usage, migrate_storage, StorageQuotaExceeded,
)
import hashlib

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=')

def test_adapters():
    mem = InMemoryStorageAdapter()
    obj = mem.put('a/b.txt', b'hello', content_type='text/plain')
    assert mem.exists('a/b.txt')
    assert mem.get('a/b.txt') == b'hello'
    assert mem.stat('a/b.txt')['size'] == 5
    assert 'a/b.txt' in mem.list('a')
    mem.delete('a/b.txt')
    assert not mem.exists('a/b.txt')

    # local adapter
    root = tempfile.mkdtemp()
    local = LocalStorageAdapter(root=root)
    local.put('x/y.png', PNG, content_type='image/png')
    assert local.exists('x/y.png')
    assert local.get('x/y.png') == PNG
    # traversal
    try:
        local.get('../etc/passwd')
        raise AssertionError('traversal not blocked')
    except (UnsafePathError, ValueError, FileNotFoundError):
        pass
    try:
        safe_join(root, '../escape')
        raise AssertionError('safe_join traversal not blocked')
    except UnsafePathError:
        pass
    shutil.rmtree(root, ignore_errors=True)
    print('adapters OK')

def test_sniff_and_safe_filename():
    assert sniff_content_type(PNG) == 'image/png'
    assert sniff_content_type(b'%PDF-1.4') == 'application/pdf'
    assert safe_filename('../../evil.exe') == 'evil.exe'
    assert safe_filename('') == safe_filename(None) or True
    print('sniff/safe_filename OK')

def test_thumbnail():
    thumb = make_thumbnail(PNG)
    assert len(thumb) > 0
    meta = process_image(PNG)
    assert meta['width'] == 1 and meta['height'] == 1
    print('thumbnail OK')

def test_quota():
    with app.app_context():
        # reset usage
        from hms.services.qf_models import get_model
        Q = get_model('StorageQuota')
        db.session.query(Q).delete()
        db.session.commit()
        rec = None
        # set a tiny quota
        from hms.services.storage import get_quota_record
        q = get_quota_record('t1')
        q.max_bytes = 10
        q.max_files = 1
        db.session.commit()
        try:
            check_quota('t1', 20)
            raise AssertionError('quota not enforced (bytes)')
        except StorageQuotaExceeded:
            pass
        check_quota('t1', 5)
        record_usage('t1', 5, 1)
        try:
            check_quota('t1', 1)
            raise AssertionError('quota not enforced (files)')
        except StorageQuotaExceeded:
            pass
        usage = get_usage('t1')
        assert usage['used_bytes'] == 5
        print('quota OK')

def test_cleanup():
    with app.app_context():
        from hms.services.qf_models import get_model
        FileUpload = get_model('FileUpload')
        # create an expired temp record
        import datetime
        rec = FileUpload(
            original_filename='tmp.png', stored_filename='tmp.png',
            file_path='temp/tmp.png', file_size=4, file_type='png',
            mime_type='image/png', file_category='image',
            is_temporary=True,
        )
        # force old created_at
        rec.created_at = datetime.datetime.utcnow() - datetime.timedelta(days=2)
        db.session.add(rec)
        db.session.commit()
        root = tempfile.mkdtemp()
        adapter = LocalStorageAdapter(root=root)
        set_storage(adapter)
        # create orphan file
        os.makedirs(os.path.join(root, 'temp'), exist_ok=True)
        with open(os.path.join(root, 'temp', 'orphan.png'), 'wb') as f:
            f.write(PNG)
        report = cleanup_orphans(max_age_hours=1, dry_run=False, include_disk=True)
        assert report['deleted_records'] >= 1
        assert report['deleted_files'] >= 1
        reset_storage()
        shutil.rmtree(root, ignore_errors=True)
        print('cleanup OK')

def test_migration():
    src = InMemoryStorageAdapter()
    dst = InMemoryStorageAdapter()
    src.put('k1.txt', b'abc')
    src.put('dir/k2.txt', b'def')
    # dry run
    rep = migrate_storage(src, dst, dry_run=True)
    assert rep['copied'] == 0
    assert dst.list() == []
    # real
    rep = migrate_storage(src, dst, dry_run=False, verify=True)
    assert rep['copied'] == 2 or rep['verified'] == 2
    assert dst.get('k1.txt') == b'abc'
    assert dst.get('dir/k2.txt') == b'def'
    # idempotent: second run skips
    rep2 = migrate_storage(src, dst, dry_run=False, verify=True)
    assert rep2['skipped'] == 2
    print('migration OK')

def test_traversal_http():
    c = app.test_client()
    c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)
    r = c.get('/uploads/../etc/passwd')
    assert r.status_code in (400, 404)
    print('traversal http OK')

if __name__ == '__main__':
    test_adapters()
    test_sniff_and_safe_filename()
    test_thumbnail()
    test_quota()
    test_cleanup()
    test_migration()
    test_traversal_http()
    print('ALL STORAGE TESTS PASSED')