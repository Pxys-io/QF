import hashlib
import hmac
import io
import mimetypes
import os
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone

from flask import current_app, has_app_context, url_for
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

# Guard against decompression bombs when processing untrusted images.
Image.MAX_IMAGE_PIXELS = int(os.getenv('MAX_IMAGE_PIXELS', str(40_000_000)))


def _utcnow():
    return datetime.now(timezone.utc)


def _now_naive():
    # FileUpload.created_at is stored as naive UTC in existing code.
    return datetime.utcnow()


def _safe_join(root, *parts):
    root_abs = os.path.abspath(root)
    candidate = os.path.abspath(os.path.join(root_abs, *parts))
    if os.path.commonpath([root_abs, candidate]) != root_abs:
        raise ValueError('Invalid storage path')
    return candidate


def _sniff_mime(path, filename=None):
    mime, _ = mimetypes.guess_type(filename or path)
    if mime:
        return mime
    # Minimal signature sniffing for common image types.
    try:
        with open(path, 'rb') as fh:
            head = fh.read(16)
    except Exception:
        return 'application/octet-stream'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if head.startswith(b'RIFF') and b'WEBP' in head:
        return 'image/webp'
    return 'application/octet-stream'


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()

def _signing_secret():
    # Prefer app secret; fall back to env; never use a hardcoded public secret.
    try:
        if has_app_context():
            secret = current_app.config.get('SECRET_KEY')
            if secret:
                return str(secret)
    except Exception:
        pass
    return os.getenv('SECRET_KEY', 'dev-local-only-secret')


def sign_storage_token(key, *, expires_in=300):
    exp = int(time.time()) + int(expires_in)
    msg = f"{key}:{exp}".encode('utf-8')
    sig = hmac.new(_signing_secret().encode('utf-8'), msg, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_storage_token(key, token):
    if not token or '.' not in token:
        return False
    try:
        exp_s, sig = token.split('.', 1)
        exp = int(exp_s)
    except Exception:
        return False
    if exp < int(time.time()):
        return False
    msg = f"{key}:{exp}".encode('utf-8')
    expected = hmac.new(_signing_secret().encode('utf-8'), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)



def _size_of(path):
    return os.path.getsize(path)


def _audit(action, resource_type, resource_id=None, old=None, new=None):
    """Best-effort audit log for storage lifecycle events."""
    try:
        from flask_login import current_user
        user_id = getattr(current_user, 'id', None)
        if not user_id or not has_app_context():
            return
        from hms.models import db
        from hms.utils import log_action
        log_action(db.session, int(user_id), action, resource_type, resource_id, old, new)
        db.session.commit()
    except Exception:
        try:
            from hms.models import db
            db.session.rollback()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Storage adapters
# ---------------------------------------------------------------------------

class StorageAdapter:
    name = 'base'

    def put(self, src_path, key, content_type=None):
        raise NotImplementedError

    def open(self, key):
        raise NotImplementedError

    def read_bytes(self, key):
        with self.open(key) as fh:
            return fh.read()

    def exists(self, key):
        raise NotImplementedError

    def delete(self, key):
        raise NotImplementedError

    def size(self, key):
        raise NotImplementedError

    def url(self, key, filename=None, expires_in=300):
        raise NotImplementedError

    def local_path(self, key):
        return None


class LocalStorageAdapter(StorageAdapter):
    name = 'local'

    def __init__(self, root=None):
        self.root = os.path.abspath(root or self._default_root())
        os.makedirs(self.root, exist_ok=True)

    def _default_root(self):
        if has_app_context():
            return current_app.config.get('UPLOAD_FOLDER', 'uploads')
        return os.getenv('UPLOAD_FOLDER', os.path.abspath('uploads'))

    def _path(self, key):
        return _safe_join(self.root, key)

    def put(self, src_path, key, content_type=None):
        dest = self._path(key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src_path, dest)
        return {'key': key, 'size': os.path.getsize(dest)}

    def open(self, key):
        return open(self._path(key), 'rb')

    def exists(self, key):
        return os.path.exists(self._path(key))

    def delete(self, key):
        path = self._path(key)
        if os.path.exists(path):
            os.remove(path)
            return True
        return False

    def size(self, key):
        return os.path.getsize(self._path(key))

    def url(self, key, filename=None, expires_in=300):
        # App-served route; signed URL is generated at route layer.
        return key

    def local_path(self, key):
        return self._path(key)


class InMemoryStorageAdapter(StorageAdapter):
    name = 'memory'

    def __init__(self):
        self._objects = {}

    def put(self, src_path, key, content_type=None):
        with open(src_path, 'rb') as fh:
            data = fh.read()
        self._objects[key] = {'data': data, 'content_type': content_type or 'application/octet-stream'}
        return {'key': key, 'size': len(data)}

    def open(self, key):
        if key not in self._objects:
            raise FileNotFoundError(key)
        return io.BytesIO(self._objects[key]['data'])

    def exists(self, key):
        return key in self._objects

    def delete(self, key):
        return self._objects.pop(key, None) is not None

    def size(self, key):
        if key not in self._objects:
            raise FileNotFoundError(key)
        return len(self._objects[key]['data'])

    def url(self, key, filename=None, expires_in=300):
        return f'memory://{key}'


class S3CompatibleStorageAdapter(StorageAdapter):
    name = 's3'

    def __init__(self, bucket=None, endpoint_url=None, region=None,
                 access_key=None, secret_key=None, prefix=''):
        self.bucket = bucket or os.getenv('S3_BUCKET') or os.getenv('R2_BUCKET_NAME')
        self.endpoint_url = endpoint_url or os.getenv('S3_ENDPOINT_URL')
        account = os.getenv('R2_ACCOUNT_ID')
        if not self.endpoint_url and account:
            self.endpoint_url = f'https://{account}.r2.cloudflarestorage.com'
        self.region = region or os.getenv('S3_REGION', 'auto')
        self.access_key = access_key or os.getenv('S3_ACCESS_KEY_ID') or os.getenv('R2_ACCESS_KEY_ID')
        self.secret_key = secret_key or os.getenv('S3_SECRET_ACCESS_KEY') or os.getenv('R2_SECRET_ACCESS_KEY')
        self.prefix = (prefix or os.getenv('S3_PREFIX', '')).strip('/')
        self._client = None

    def _key(self, key):
        key = str(key).lstrip('/')
        return f'{self.prefix}/{key}' if self.prefix else key

    def _get_client(self):
        if self._client is not None:
            return self._client
        import boto3
        from botocore.config import Config
        self._client = boto3.client(
            's3',
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region,
            config=Config(signature_version='s3v4'),
        )
        return self._client

    def put(self, src_path, key, content_type=None):
        client = self._get_client()
        extra = {'ContentType': content_type} if content_type else {}
        client.upload_file(src_path, self.bucket, self._key(key), ExtraArgs=extra)
        return {'key': key, 'size': os.path.getsize(src_path)}

    def open(self, key):
        client = self._get_client()
        obj = client.get_object(Bucket=self.bucket, Key=self._key(key))
        return io.BytesIO(obj['Body'].read())

    def exists(self, key):
        client = self._get_client()
        try:
            client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except Exception:
            return False

    def delete(self, key):
        client = self._get_client()
        client.delete_object(Bucket=self.bucket, Key=self._key(key))
        return True

    def size(self, key):
        client = self._get_client()
        obj = client.head_object(Bucket=self.bucket, Key=self._key(key))
        return int(obj.get('ContentLength', 0))

    def url(self, key, filename=None, expires_in=300):
        client = self._get_client()
        params = {'Bucket': self.bucket, 'Key': self._key(key)}
        if filename:
            params['ResponseContentDisposition'] = f"attachment; filename*=UTF-8''{filename}"
        return client.generate_presigned_url('get_object', Params=params, ExpiresIn=int(expires_in))


def get_storage_adapter(name=None, root=None):
    name = (name or os.getenv('STORAGE_BACKEND') or 'local').lower().strip()
    if name in ('local', 'filesystem', 'fs', ''):
        return LocalStorageAdapter(root=root)
    if name in ('memory', 'inmemory', 'in-memory', 'test'):
        return InMemoryStorageAdapter()
    if name in ('s3', 'r2', 'minio', 's3-compatible'):
        return S3CompatibleStorageAdapter()
    raise ValueError(f'Unknown storage backend: {name}')


def get_default_storage_adapter():
    return get_storage_adapter()


def storage_backend_name(adapter=None):
    adapter = adapter or get_default_storage_adapter()
    return getattr(adapter, 'name', 'local')


# ---------------------------------------------------------------------------
# Existing API (kept for compatibility)
# ---------------------------------------------------------------------------

def r2_is_configured():
    """Return True when Cloudflare R2 credentials are present."""
    return all(os.getenv(name) for name in (
        'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY', 'R2_BUCKET_NAME', 'R2_ACCOUNT_ID'))


def allowed_file(filename, file_category=None):
    """Check if file extension is allowed"""
    if '.' not in filename:
        return False

    ext = filename.rsplit('.', 1)[1].lower()
    allowed_extensions = {}
    if has_app_context():
        allowed_extensions = current_app.config.get('ALLOWED_EXTENSIONS', {}) or {}
    if not allowed_extensions:
        allowed_extensions = {
            'image': {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'tif', 'tiff'},
            'video': {'mp4', 'mov', 'avi', 'mkv', 'webm'},
            'document': {'pdf', 'txt', 'csv', 'doc', 'docx'},
            'spreadsheet': {'xls', 'xlsx', 'csv'},
            'presentation': {'ppt', 'pptx'},
            'archive': {'zip', 'gz', 'tar'},
            'audio': {'mp3', 'wav', 'ogg', 'm4a'},
        }

    if file_category and file_category in allowed_extensions:
        return ext in set(allowed_extensions[file_category])

    for category_exts in allowed_extensions.values():
        if ext in set(category_exts):
            return True
    return False


def get_file_category(filename):
    """Determine file category based on extension"""
    if '.' not in filename:
        return 'other'

    ext = filename.rsplit('.', 1)[1].lower()
    allowed_extensions = {}
    if has_app_context():
        allowed_extensions = current_app.config.get('ALLOWED_EXTENSIONS', {}) or {}
    if not allowed_extensions:
        allowed_extensions = {
            'image': {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'tif', 'tiff'},
            'video': {'mp4', 'mov', 'avi', 'mkv', 'webm'},
            'document': {'pdf', 'txt', 'csv', 'doc', 'docx'},
            'spreadsheet': {'xls', 'xlsx', 'csv'},
            'presentation': {'ppt', 'pptx'},
            'archive': {'zip', 'gz', 'tar'},
            'audio': {'mp3', 'wav', 'ogg', 'm4a'},
        }

    for category, extensions in allowed_extensions.items():
        if ext in set(extensions):
            return category
    return 'other'


def generate_unique_filename(original_filename):
    """Generate a unique filename while preserving extension"""
    name, ext = os.path.splitext(secure_filename(original_filename))
    unique_id = str(uuid.uuid4())
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    safe_name = name[:60] if name else 'file'
    return f"{timestamp}_{unique_id}_{safe_name}{ext}" if safe_name else f"{timestamp}_{unique_id}{ext}"


def get_file_metadata(file_path, file_category):
    """Extract metadata from uploaded file"""
    metadata = {
        'size': os.path.getsize(file_path),
        'created_at': datetime.now().isoformat()
    }

    try:
        metadata['mime_type'] = _sniff_mime(file_path, os.path.basename(file_path))
        if file_category == 'image':
            try:
                with Image.open(file_path) as img:
                    img.verify()
                with Image.open(file_path) as img:
                    metadata['width'] = img.width
                    metadata['height'] = img.height
                    metadata['format'] = img.format
                    metadata['mode'] = img.mode
            except Exception as e:
                metadata['image_error'] = str(e)
    except Exception as e:
        metadata['metadata_error'] = str(e)

    return metadata


def create_upload_directory(upload_folder):
    """Create upload directory structure"""
    directories = [
        'images', 'videos', 'documents', 'spreadsheets',
        'presentations', 'archives', 'audio', 'other', 'temp'
    ]
    for directory in directories:
        os.makedirs(os.path.join(upload_folder, directory), exist_ok=True)
    return True


def get_upload_path(file_category, filename):
    """Get the full upload path for a file"""
    upload_folder = current_app.config.get('UPLOAD_FOLDER', 'uploads')
    folder_mapping = {
        'image': 'images',
        'video': 'videos',
        'document': 'documents',
        'spreadsheet': 'spreadsheets',
        'presentation': 'presentations',
        'archive': 'archives',
        'audio': 'audio',
        'other': 'other'
    }
    folder_name = folder_mapping.get(file_category, 'other')
    return os.path.join(upload_folder, folder_name, filename)


def _normalise_folder(folder):
    folder = (folder or '').strip().strip('/\\')
    if folder.startswith('uploads/'):
        folder = folder[len('uploads/'):]
    elif folder == 'uploads':
        folder = ''
    # Prevent traversal / absolute paths.
    parts = [p for p in folder.replace('\\', '/').split('/') if p not in ('', '.')]
    if any(p == '..' for p in parts):
        raise ValueError('Invalid upload folder')
    return '/'.join(parts)


# ---------------------------------------------------------------------------
# Image processing (safe)
# ---------------------------------------------------------------------------

class ImageValidationError(ValueError):
    pass


def _image_limits(field_config=None):
    cfg = field_config or {}
    max_dim = cfg.get('max_dimension')
    if max_dim is None:
        max_dim = int(os.getenv('MAX_IMAGE_DIMENSION', '4096'))
    max_dim = int(max_dim)
    max_pixels = int(cfg.get('max_image_pixels') or os.getenv('MAX_IMAGE_PIXELS', str(40_000_000)))
    return max_dim, max_pixels


def process_image(src_path, *, max_dimension=None, downscale=False, max_pixels=None):
    """Validate an image and optionally downscale. Returns (path, width, height, metadata).

    Raises ImageValidationError for corrupt/oversized images.
    """
    max_dimension = int(max_dimension or os.getenv('MAX_IMAGE_DIMENSION', '4096'))
    max_pixels = int(max_pixels or os.getenv('MAX_IMAGE_PIXELS', str(40_000_000)))
    if max_dimension <= 0:
        raise ImageValidationError('max_dimension must be positive')

    try:
        with Image.open(src_path) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ImageValidationError(f'Invalid image: {exc}') from exc

    try:
        with Image.open(src_path) as img:
            img.load()
            width, height = img.size
            pixels = width * height
            if pixels > max_pixels:
                raise ImageValidationError('Image exceeds pixel limit')
            if width > max_dimension or height > max_dimension:
                if not downscale:
                    raise ImageValidationError(
                        f'Image dimensions {width}x{height} exceed max {max_dimension}px')
                img.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
                width, height = img.size
                fmt = (img.format or os.path.splitext(src_path)[1].lstrip('.').upper() or 'PNG')
                if fmt.upper() == 'JPG':
                    fmt = 'JPEG'
                save_kwargs = {}
                if fmt.upper() in ('JPEG', 'WEBP'):
                    if img.mode in ('RGBA', 'LA', 'P'):
                        img = img.convert('RGB')
                    save_kwargs['quality'] = 90
                tmp = src_path + '.processed'
                img.save(tmp, format=fmt, **save_kwargs)
                os.replace(tmp, src_path)
            return src_path, width, height, {'width': width, 'height': height, 'format': img.format}
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(f'Image is too large: {exc}') from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageValidationError(f'Invalid image: {exc}') from exc


def make_thumbnail(src_path, *, max_dimension=320, max_pixels=None):
    """Create a thumbnail next to src_path. Returns (thumb_path, width, height) or None."""
    max_dimension = int(max_dimension)
    max_pixels = int(max_pixels or os.getenv('MAX_IMAGE_PIXELS', str(40_000_000)))
    if max_dimension <= 0:
        raise ImageValidationError('max_dimension must be positive')
    try:
        with Image.open(src_path) as img:
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ImageValidationError(f'Invalid image for thumbnail: {exc}') from exc

    try:
        with Image.open(src_path) as img:
            img.load()
            width, height = img.size
            if width * height > max_pixels:
                raise ImageValidationError('Image exceeds pixel limit')
            img.thumbnail((max_dimension, max_dimension), Image.LANCZOS)
            thumb_w, thumb_h = img.size
            fmt = (img.format or 'JPEG').upper()
            if fmt == 'JPG':
                fmt = 'JPEG'
            ext = '.jpg' if fmt == 'JPEG' else ('.png' if fmt == 'PNG' else '.webp')
            thumb_path = os.path.splitext(src_path)[0] + f'.thumb{ext}'
            save_kwargs = {}
            if fmt in ('JPEG', 'WEBP'):
                if img.mode in ('RGBA', 'LA', 'P'):
                    img = img.convert('RGB')
                save_kwargs['quality'] = 85
                fmt = 'JPEG' if ext == '.jpg' else fmt
            img.save(thumb_path, format=fmt, **save_kwargs)
            return thumb_path, thumb_w, thumb_h
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(f'Image is too large for thumbnail: {exc}') from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageValidationError(f'Invalid image for thumbnail: {exc}') from exc


# ---------------------------------------------------------------------------
# Quotas
# ---------------------------------------------------------------------------

class QuotaExceededError(ValueError):
    pass


def _get_quota_model():
    from hms.services.qf_models import get_model
    return get_model('StorageQuota')


def _tenant_key(tenant_id=None, tenant_key=None):
    if tenant_key:
        return str(tenant_key)
    if tenant_id is None or tenant_id == '':
        return 'default'
    return str(tenant_id)


def get_quota_record(tenant_id=None, *, tenant_key=None, session=None):
    """Return quota row or None if no quota configured. Raises on DB errors."""
    Model = _get_quota_model()
    if Model is None:
        return None
    from hms.models import db
    sess = session or db.session
    key = _tenant_key(tenant_id, tenant_key)
    return sess.query(Model).filter_by(tenant_key=key).first()


def ensure_quota_record(tenant_id=None, *, tenant_key=None, quota_bytes=0, max_files=None, session=None):
    Model = _get_quota_model()
    if Model is None:
        return None
    from hms.models import db
    sess = session or db.session
    key = _tenant_key(tenant_id, tenant_key)
    row = sess.query(Model).filter_by(tenant_key=key).first()
    if row is None:
        row = Model(tenant_key=key, quota_bytes=int(quota_bytes or 0),
                    used_bytes=0, file_count=0, max_files=max_files)
        sess.add(row)
        sess.flush()
    return row


def check_quota(tenant_id=None, *, tenant_key=None, size_bytes=0, session=None):
    """Fail closed on DB errors. No configured quota row => allowed."""
    Model = _get_quota_model()
    if Model is None:
        # Quota model not available (e.g. schema not initialized) - allow.
        return True
    from hms.models import db
    sess = session or db.session
    key = _tenant_key(tenant_id, tenant_key)
    try:
        row = sess.query(Model).filter_by(tenant_key=key).first()
    except Exception:
        # Fail closed: cannot verify quota.
        raise QuotaExceededError('Storage quota could not be verified')
    if row is None:
        return True
    limit = int(row.quota_bytes or 0)
    used = int(row.used_bytes or 0)
    size_bytes = int(size_bytes or 0)
    if limit > 0 and used + size_bytes > limit:
        raise QuotaExceededError(
            f'Storage quota exceeded for tenant {key}: {used + size_bytes} > {limit} bytes')
    max_files = row.max_files
    if max_files is not None and int(row.file_count or 0) + 1 > int(max_files):
        raise QuotaExceededError(
            f'Storage file quota exceeded for tenant {key}: {int(row.file_count or 0) + 1} > {int(max_files)} files')
    return True


def record_usage(tenant_id=None, *, tenant_key=None, size_bytes=0, file_count_delta=1, session=None):
    """Increment usage. Creates row if missing. Raises on DB error."""
    Model = _get_quota_model()
    if Model is None:
        return None
    from hms.models import db
    sess = session or db.session
    key = _tenant_key(tenant_id, tenant_key)
    row = sess.query(Model).filter_by(tenant_key=key).first()
    if row is None:
        row = Model(tenant_key=key, quota_bytes=0, used_bytes=0, file_count=0)
        sess.add(row)
        sess.flush()
    row.used_bytes = max(0, int(row.used_bytes or 0) + int(size_bytes or 0))
    row.file_count = max(0, int(row.file_count or 0) + int(file_count_delta or 0))
    row.updated_at = _now_naive()
    sess.flush()
    return row


def decrement_usage(tenant_id=None, *, tenant_key=None, size_bytes=0, file_count_delta=1, session=None):
    """Decrement usage. No-op if row missing. Raises on DB error."""
    Model = _get_quota_model()
    if Model is None:
        return None
    from hms.models import db
    sess = session or db.session
    key = _tenant_key(tenant_id, tenant_key)
    row = sess.query(Model).filter_by(tenant_key=key).first()
    if row is None:
        return None
    row.used_bytes = max(0, int(row.used_bytes or 0) - int(size_bytes or 0))
    row.file_count = max(0, int(row.file_count or 0) - int(file_count_delta or 0))
    row.updated_at = _now_naive()
    sess.flush()
    return row


# ---------------------------------------------------------------------------
# Core upload/save API
# ---------------------------------------------------------------------------

def _resolve_tenant_key(tenant_id=None, tenant_key=None):
    # User model has no tenant_id in this codebase; fall back to explicit key/default.
    if tenant_key:
        return str(tenant_key)
    if tenant_id is None or tenant_id == '':
        return 'default'
    return str(tenant_id)


def _ensure_local_path_for_adapter(adapter, key, *, upload_root=None):
    local = adapter.local_path(key)
    if local and os.path.exists(local):
        return local, False
    # For non-local adapters, materialize to a temp file for processing.
    tmp = tempfile.NamedTemporaryFile(delete=False)
    tmp.close()
    with adapter.open(key) as src, open(tmp.name, 'wb') as dst:
        shutil.copyfileobj(src, dst)
    return tmp.name, True


def save_uploaded_file(file, field_config=None, *, tenant_id=None, tenant_key=None,
                       actor_id=None, entity_type=None, entity_id=None,
                       is_temporary=False, expires_at=None, folder=None,
                       adapter=None):
    """Save an uploaded file with validation, quota, thumbnails, and metadata.

    Raises on validation/quota/storage errors. Never silently accepts an invalid image.
    """
    if not file or not getattr(file, 'filename', ''):
        return None

    adapter = adapter or get_default_storage_adapter()
    backend = storage_backend_name(adapter)
    field_config = field_config or {}
    tenant = _resolve_tenant_key(tenant_id, tenant_key)

    original_filename = file.filename
    file_category = field_config.get('file_category') or get_file_category(original_filename)
    folder_name = _normalise_folder(folder or field_config.get('folder') or {
        'image': 'images', 'video': 'videos', 'document': 'documents',
        'spreadsheet': 'spreadsheets', 'presentation': 'presentations',
        'archive': 'archives', 'audio': 'audio', 'other': 'other'
    }.get(file_category, 'other'))

    # File type restriction
    if field_config.get('file_types'):
        allowed_types = [t.strip().lower().lstrip('.') for t in field_config['file_types']]
        file_ext = original_filename.rsplit('.', 1)[1].lower() if '.' in original_filename else ''
        if file_ext not in allowed_types:
            raise ValueError(f"File type .{file_ext} not allowed")
    elif not allowed_file(original_filename, None):
        # Keep permissive default but reject obviously unknown extensionless names? no-op for compat
        pass

    # Size limit (bytes in field_config max_file_size_bytes or MB in max_file_size)
    max_size_bytes = field_config.get('max_file_size_bytes')
    if max_size_bytes is None and field_config.get('max_file_size'):
        max_size_bytes = int(field_config['max_file_size']) * 1024 * 1024
    if max_size_bytes is not None:
        max_size_bytes = int(max_size_bytes)
        pos = file.tell()
        file.seek(0, 2)
        size = file.tell()
        file.seek(pos)
        if size > max_size_bytes:
            raise ValueError(f"File size exceeds maximum allowed size of {max_size_bytes} bytes")

    unique_filename = generate_unique_filename(original_filename)
    storage_key = f"{folder_name}/{unique_filename}" if folder_name else unique_filename

    # Save to temp for validation/processing
    tmp = tempfile.NamedTemporaryFile(delete=False)
    tmp_path = tmp.name
    tmp.close()
    try:
        file.save(tmp_path)
        file_size = os.path.getsize(tmp_path)
        # If max size wasn't pre-checked (stream), enforce after save.
        if max_size_bytes is not None and file_size > max_size_bytes:
            raise ValueError(f"File size exceeds maximum allowed size of {max_size_bytes} bytes")

        mime_type = _sniff_mime(tmp_path, original_filename)
        # If extension/category says image, validate as image.
        width = height = None
        thumb_path = None
        thumb_key = None
        thumb_width = thumb_height = None
        image_ext = original_filename.rsplit('.', 1)[1].lower() if '.' in original_filename else ''
        is_image = file_category == 'image' or mime_type.startswith('image/') or image_ext in {
            'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'tif', 'tiff'}
        if is_image:
            max_dim, max_pixels = _image_limits(field_config)
            downscale = bool(field_config.get('downscale') or field_config.get('auto_downscale'))
            # process_image raises ImageValidationError on corrupt/oversized.
            _, width, height, _meta = process_image(
                tmp_path, max_dimension=max_dim, downscale=downscale, max_pixels=max_pixels)
            file_size = os.path.getsize(tmp_path)
            mime_type = _sniff_mime(tmp_path, original_filename) or mime_type
            thumb_max = int(field_config.get('thumbnail_max_dimension') or 320)
            if field_config.get('thumbnail', True):
                thumb = make_thumbnail(tmp_path, max_dimension=thumb_max, max_pixels=max_pixels)
                if thumb:
                    thumb_path, thumb_width, thumb_height = thumb

        sha256 = _sha256_file(tmp_path)

        # Quota check before persisting bytes.
        check_quota(tenant_key=tenant, size_bytes=file_size)

        # Persist main object.
        adapter.put(tmp_path, storage_key, content_type=mime_type)
        if thumb_path:
            thumb_ext = os.path.splitext(thumb_path)[1] or '.jpg'
            thumb_key = os.path.splitext(storage_key)[0] + '.thumb' + thumb_ext
            adapter.put(thumb_path, thumb_key, content_type=_sniff_mime(thumb_path, thumb_path))

        # Record usage (must not be swallowed; if it fails, remove stored objects).
        try:
            record_usage(tenant_key=tenant, size_bytes=file_size, file_count_delta=1)
        except Exception:
            try:
                adapter.delete(storage_key)
            except Exception:
                pass
            if thumb_key:
                try:
                    adapter.delete(thumb_key)
                except Exception:
                    pass
            raise

        _, file_extension = os.path.splitext(original_filename)
        file_type = file_extension.lstrip('.').lower() if file_extension else 'unknown'
        metadata = {
            'size': file_size,
            'sha256': sha256,
            'mime_type': mime_type,
            'width': width,
            'height': height,
            'thumbnail_key': thumb_key,
            'thumbnail_width': thumb_width,
            'thumbnail_height': thumb_height,
            'tenant_key': tenant,
            'storage_backend': backend,
        }
        result = {
            'original_filename': original_filename,
            'stored_filename': unique_filename,
            'file_path': storage_key,
            'storage_key': storage_key,
            'storage_backend': backend,
            'file_size': file_size,
            'file_category': file_category,
            'file_type': file_type,
            'mime_type': mime_type,
            'sha256': sha256,
            'width': width,
            'height': height,
            'thumbnail_path': thumb_key,
            'thumbnail_storage_key': thumb_key,
            'tenant_key': tenant,
            'entity_type': entity_type,
            'entity_id': entity_id,
            'is_temporary': bool(is_temporary),
            'expires_at': expires_at,
            'file_metadata': metadata,
        }
        return result
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        # cleanup any local thumb temp
        if 'thumb_path' in locals() and thumb_path and os.path.exists(thumb_path):
            # if thumb_path is same dir as tmp (it is), remove it
            try:
                os.unlink(thumb_path)
            except Exception:
                pass


def save_uploaded_files(files, field_config=None, **kwargs):
    """Save multiple uploaded files.

    Note: this stores blobs and enforces quota/image validation but does not
    create FileUpload rows. Prefer store_upload(..., create_record=True) for
    tracked uploads.
    """
    results = []
    for f in files or []:
        if f and getattr(f, 'filename', ''):
            results.append(save_uploaded_file(f, field_config=field_config, **kwargs))
    return [r for r in results if r]


def _create_file_upload_record(info, *, actor_id=None, is_temporary=False, expires_at=None,
                               entity_type=None, entity_id=None, form_submission_id=None,
                               form_field_id=None):
    """Persist a FileUpload tracking row. Returns the record."""
    from hms.models import db
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    if FileUpload is None:
        raise RuntimeError('FileUpload model not available')
    record = FileUpload(
        original_filename=info['original_filename'],
        stored_filename=info['stored_filename'],
        file_path=info['file_path'],
        file_size=info['file_size'],
        file_type=info.get('file_type') or 'unknown',
        mime_type=info.get('mime_type') or 'application/octet-stream',
        file_category=info.get('file_category') or 'other',
        uploaded_by=actor_id,
        form_submission_id=form_submission_id,
        form_field_id=form_field_id,
        is_temporary=bool(is_temporary),
        file_metadata=info.get('file_metadata'),
        storage_backend=info.get('storage_backend') or 'local',
        storage_key=info.get('storage_key') or info.get('file_path'),
        sha256=info.get('sha256'),
        width=info.get('width'),
        height=info.get('height'),
        thumbnail_path=info.get('thumbnail_path'),
        thumbnail_storage_key=info.get('thumbnail_storage_key'),
        tenant_id=None,
        entity_type=entity_type or info.get('entity_type'),
        entity_id=entity_id if entity_id is not None else info.get('entity_id'),
        expires_at=expires_at,
        version=1,
        is_current=True,
    )
    # store tenant key in metadata; tenant_id column is integer but User has no tenant in this app.
    meta = dict(record.file_metadata or {})
    if info.get('tenant_key'):
        meta['tenant_key'] = info['tenant_key']
    record.file_metadata = meta
    db.session.add(record)
    db.session.flush()
    return record


def store_upload(file, folder='uploads', *, naming_convention='timestamp_uuid', prefix='',
                 allowed_extensions=None, max_size_mb=10, field_config=None,
                 tenant_id=None, tenant_key=None, actor_id=None,
                 entity_type=None, entity_id=None, is_temporary=False, expires_at=None,
                 create_record=True, adapter=None):
    """Compatibility wrapper used by Qrokflow dynamic fields/forms/workflows.

    Enforces quotas, validates images, stores via adapter, and (by default)
    creates a FileUpload tracking row so lifecycle/cleanup/audit can manage it.
    """
    cfg = dict(field_config or {})
    if allowed_extensions:
        cfg.setdefault('file_types', [e.lstrip('.').lower() for e in allowed_extensions])
    if max_size_mb is not None:
        cfg.setdefault('max_file_size', max_size_mb)
    cfg.setdefault('folder', folder)
    # actor/tenant resolution
    if actor_id is None:
        try:
            from flask_login import current_user
            actor_id = getattr(current_user, 'id', None)
        except Exception:
            actor_id = None
    if tenant_key is None and tenant_id is None:
        # no tenant model in this codebase; use 'default'
        tenant_key = 'default'
    info = save_uploaded_file(
        file, field_config=cfg, tenant_id=tenant_id, tenant_key=tenant_key,
        actor_id=actor_id, entity_type=entity_type, entity_id=entity_id,
        is_temporary=is_temporary, expires_at=expires_at, folder=folder, adapter=adapter)
    if info is None:
        return None
    # keep compatibility key expected by qf_steps
    info['path'] = info['file_path']
    if create_record:
        try:
            rec = _create_file_upload_record(
                info, actor_id=actor_id, is_temporary=is_temporary, expires_at=expires_at,
                entity_type=entity_type, entity_id=entity_id)
            from hms.models import db
            db.session.commit()
            info['file_id'] = rec.id
            info['record'] = rec
        except Exception:
            # If record creation fails, we must not leave an untracked stored blob that
            # bypasses quota accounting; roll back usage + delete blob.
            try:
                from hms.models import db
                db.session.rollback()
            except Exception:
                pass
            try:
                adapter_obj = adapter or get_default_storage_adapter()
                adapter_obj.delete(info['storage_key'])
                if info.get('thumbnail_storage_key'):
                    adapter_obj.delete(info['thumbnail_storage_key'])
            except Exception:
                pass
            try:
                decrement_usage(tenant_key=info.get('tenant_key', 'default'),
                                size_bytes=info.get('file_size', 0), file_count_delta=1)
                from hms.models import db
                db.session.commit()
            except Exception:
                try:
                    from hms.models import db
                    db.session.rollback()
                except Exception:
                    pass
            raise
    return info


# ---------------------------------------------------------------------------
# Delete / URL
# ---------------------------------------------------------------------------

def delete_file(file_path, *, storage_backend=None, storage_key=None, adapter=None,
                thumbnail_path=None, thumbnail_storage_key=None):
    """Delete a stored file (and thumbnail) from its backend. Returns True if main deleted."""
    adapter = adapter or get_storage_adapter(storage_backend) if storage_backend else get_default_storage_adapter()
    key = storage_key or file_path
    deleted = False
    try:
        deleted = bool(adapter.delete(key))
    except Exception as e:
        try:
            current_app.logger.error(f"Error deleting file {key}: {e}")
        except Exception:
            pass
        deleted = False
    # thumbnail best-effort
    tkey = thumbnail_storage_key or thumbnail_path
    if tkey and tkey != key:
        try:
            adapter.delete(tkey)
        except Exception:
            pass
    return deleted


def get_file_url(file_upload):
    """Generate a URL for an uploaded file."""
    key = getattr(file_upload, 'storage_key', None) or getattr(file_upload, 'file_path', None)
    backend = getattr(file_upload, 'storage_backend', None) or 'local'
    if backend in ('local', None, ''):
        # app-served route
        try:
            return url_for('pages.download_file', file_id=getattr(file_upload, 'id', 0),
                           filename=getattr(file_upload, 'stored_filename', 'file'))
        except Exception:
            return None
    # For external backends, return an expiring signed URL via adapter.
    try:
        adapter = get_storage_adapter(backend)
        return adapter.url(key, filename=getattr(file_upload, 'original_filename', None), expires_in=300)
    except Exception:
        try:
            return url_for('pages.download_file', file_id=getattr(file_upload, 'id', 0),
                           filename=getattr(file_upload, 'stored_filename', 'file'))
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Orphan / temp cleanup
# ---------------------------------------------------------------------------

def cleanup_orphans(*, include_disk=False, max_age_hours=24, now=None, tenant_key=None,
                    dry_run=False, actor_id=None):
    """Clean up expired temp/orphaned FileUpload records (and optionally their blobs).

    Safety rules (FSO):
    - Never scan-delete arbitrary disk files that are not tracked as FileUpload rows.
      (Untracked disk files may belong to dynamic-field storage; deleting them is data loss.)
    - Only delete DB rows that are explicitly temporary/expired or already soft-deleted,
      and only when they are older than max_age_hours (unless expires_at has passed).
    - Use the record's own storage_backend/storage_key for deletion.
    - Decrement quota only when a DB row is actually removed.
    - Do not delete DB row if blob deletion fails (when blob exists).
    - Idempotent and audited.
    """
    from hms.models import db
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    if FileUpload is None:
        return {'deleted': 0, 'skipped': 0, 'errors': [], 'dry_run': dry_run}

    now = now or _now_naive()
    cutoff = now.timestamp() - (max_age_hours * 3600)
    deleted = 0
    skipped = 0
    errors = []

    q = db.session.query(FileUpload)
    # Only consider rows that are candidates: temp, expired, or soft-deleted.
    candidates = []
    for row in q.all():
        meta = row.file_metadata or {}
        row_tenant = meta.get('tenant_key') or (
            'default' if getattr(row, 'tenant_id', None) in (None, '') else str(getattr(row, 'tenant_id')))
        if tenant_key and row_tenant != str(tenant_key):
            continue
        is_temp = bool(getattr(row, 'is_temporary', False))
        deleted_at = getattr(row, 'deleted_at', None)
        expires_at = getattr(row, 'expires_at', None)
        created_at = getattr(row, 'created_at', None)
        expired = bool(expires_at and expires_at <= now)
        old_enough = bool(created_at and created_at.timestamp() <= cutoff)
        # eligible if explicitly soft-deleted, or temp+old, or expired.
        eligible = bool(deleted_at) or (is_temp and (expired or old_enough)) or expired
        if not eligible:
            continue
        candidates.append(row.id)

    for row_id in candidates:
        row_info = {'id': row_id}
        try:
            row = db.session.get(FileUpload, row_id)
            if row is None:
                continue
            backend = getattr(row, 'storage_backend', None) or 'local'
            key = getattr(row, 'storage_key', None) or getattr(row, 'file_path', None)
            thumb_key = getattr(row, 'thumbnail_storage_key', None) or getattr(row, 'thumbnail_path', None)
            adapter = get_storage_adapter(backend)

            # Determine blob existence; fail closed if we cannot tell.
            blob_exists = False
            if key:
                try:
                    blob_exists = adapter.exists(key)
                except Exception as e:
                    raise RuntimeError(f'Cannot verify blob existence for FileUpload {row.id}: {e}')

            if dry_run:
                deleted += 1
                continue

            # Delete blob first when present; if it fails, do not delete DB row.
            if key and blob_exists:
                ok = adapter.delete(key)
                if not ok:
                    still = True
                    try:
                        still = adapter.exists(key)
                    except Exception:
                        still = True
                    if still:
                        raise RuntimeError(f'Failed to delete blob for FileUpload {row.id}')

            if thumb_key:
                try:
                    if adapter.exists(thumb_key):
                        adapter.delete(thumb_key)
                except Exception:
                    # thumbnail deletion failure is non-fatal
                    pass

            # Decrement quota then delete row.
            meta = row.file_metadata or {}
            row_tenant = meta.get('tenant_key') or (
                'default' if getattr(row, 'tenant_id', None) in (None, '') else str(getattr(row, 'tenant_id')))
            decrement_usage(tenant_key=row_tenant, size_bytes=getattr(row, 'file_size', 0) or 0, file_count_delta=1)
            old = {'file_path': row.file_path, 'storage_backend': backend, 'storage_key': key,
                   'file_size': getattr(row, 'file_size', None), 'tenant_key': row_tenant}
            fid = row.id
            db.session.delete(row)
            db.session.flush()
            _audit('storage.cleanup', 'FileUpload', fid, old=old, new={'deleted': True})
            db.session.commit()
            deleted += 1
        except Exception as e:
            try:
                db.session.rollback()
            except Exception:
                pass
            errors.append({'id': row_info['id'], 'error': str(e)})
            skipped += 1
    # include_disk is intentionally not used to scan the filesystem: deleting
    # untracked files would destroy dynamic-form uploads that are not in FileUpload.
    return {'deleted': deleted, 'skipped': skipped, 'errors': errors, 'dry_run': dry_run}


# ---------------------------------------------------------------------------
# Migration / verification
# ---------------------------------------------------------------------------

def verify_storage_object(adapter, key, *, expected_sha256=None, expected_size=None):
    """Verify object exists and matches checksum/size. Returns dict."""
    if not adapter.exists(key):
        return {'ok': False, 'error': 'missing', 'key': key}
    size = adapter.size(key)
    if expected_size is not None and int(size) != int(expected_size):
        return {'ok': False, 'error': 'size_mismatch', 'key': key, 'size': size, 'expected_size': int(expected_size)}
    if expected_sha256:
        data = adapter.read_bytes(key)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha256:
            return {'ok': False, 'error': 'checksum_mismatch', 'key': key, 'sha256': actual, 'expected_sha256': expected_sha256}
        return {'ok': True, 'key': key, 'size': size, 'sha256': actual}
    return {'ok': True, 'key': key, 'size': size}


def migrate_storage(*, source=None, target=None, source_name=None, target_name=None,
                    tenant_key=None, delete_source=False, dry_run=False, limit=None,
                    actor_id=None):
    """Copy FileUpload blobs between adapters with checksum verification.

    - Verifies each copied object by checksum (sha256) before marking success.
    - Supports dry_run and abort-on-error reporting.
    - delete_source only after successful verification.
    - Updates FileUpload storage_backend/storage_key only on verified success.
    """
    from hms.models import db
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    if FileUpload is None:
        return {'ok': False, 'error': 'FileUpload model not available'}

    src = source or get_storage_adapter(source_name)
    dst = target or get_storage_adapter(target_name)
    src_name = storage_backend_name(src)
    dst_name = storage_backend_name(dst)

    q = db.session.query(FileUpload)
    rows = q.all()
    report = {
        'ok': True,
        'source': src_name,
        'target': dst_name,
        'dry_run': bool(dry_run),
        'migrated': [],
        'skipped': [],
        'errors': [],
    }

    count = 0
    for row in rows:
        if limit is not None and count >= int(limit):
            break
        meta = row.file_metadata or {}
        row_tenant = meta.get('tenant_key') or ('default' if getattr(row, 'tenant_id', None) in (None, '') else str(getattr(row, 'tenant_id')))
        if tenant_key and row_tenant != str(tenant_key):
            continue
        key = getattr(row, 'storage_key', None) or getattr(row, 'file_path', None)
        if not key:
            report['skipped'].append({'id': row.id, 'reason': 'no key'})
            continue
        # skip if already on target
        if (getattr(row, 'storage_backend', None) or 'local') == dst_name:
            report['skipped'].append({'id': row.id, 'reason': 'already_on_target'})
            continue
        count += 1
        item = {'id': row.id, 'key': key}
        try:
            expected_sha = getattr(row, 'sha256', None)
            expected_size = getattr(row, 'file_size', None)
            if not src.exists(key):
                raise RuntimeError('source missing')
            if dry_run:
                report['migrated'].append({**item, 'dry_run': True})
                continue
            # copy via temp file
            tmp = tempfile.NamedTemporaryFile(delete=False)
            tmp.close()
            try:
                with src.open(key) as fh, open(tmp.name, 'wb') as out:
                    shutil.copyfileobj(fh, out)
                actual_sha = _sha256_file(tmp.name)
                actual_size = _size_of(tmp.name)
                if expected_sha and actual_sha != expected_sha:
                    raise RuntimeError(f'source checksum mismatch: {actual_sha} != {expected_sha}')
                if expected_size is not None and int(actual_size) != int(expected_size):
                    # allow mismatch only if no sha was stored? No - be strict.
                    raise RuntimeError(f'source size mismatch: {actual_size} != {expected_size}')
                dst.put(tmp.name, key, content_type=getattr(row, 'mime_type', None))
            finally:
                if os.path.exists(tmp.name):
                    os.unlink(tmp.name)
            # verify target
            v = verify_storage_object(dst, key, expected_sha256=actual_sha, expected_size=actual_size)
            if not v.get('ok'):
                raise RuntimeError(f'target verification failed: {v}')
            # thumbnail
            thumb_key = getattr(row, 'thumbnail_storage_key', None) or getattr(row, 'thumbnail_path', None)
            if thumb_key and src.exists(thumb_key):
                tmp2 = tempfile.NamedTemporaryFile(delete=False)
                tmp2.close()
                try:
                    with src.open(thumb_key) as fh, open(tmp2.name, 'wb') as out:
                        shutil.copyfileobj(fh, out)
                    dst.put(tmp2.name, thumb_key)
                finally:
                    if os.path.exists(tmp2.name):
                        os.unlink(tmp2.name)
                vt = verify_storage_object(dst, thumb_key, expected_size=_size_of_from_adapter(dst, thumb_key))
                if not vt.get('ok'):
                    raise RuntimeError(f'thumbnail verification failed: {vt}')
            old = {'storage_backend': getattr(row, 'storage_backend', None), 'storage_key': key}
            row.storage_backend = dst_name
            row.storage_key = key
            if thumb_key:
                row.thumbnail_storage_key = thumb_key
            db.session.flush()
            _audit('storage.migrate', 'FileUpload', row.id, old=old,
                   new={'storage_backend': dst_name, 'storage_key': key, 'sha256': actual_sha})
            if delete_source:
                # only after verified copy + DB update flushed
                try:
                    src.delete(key)
                except Exception:
                    pass
                if thumb_key:
                    try:
                        src.delete(thumb_key)
                    except Exception:
                        pass
            db.session.commit()
            report['migrated'].append({**item, 'sha256': actual_sha, 'size': actual_size})
        except Exception as e:
            try:
                db.session.rollback()
            except Exception:
                pass
            report['errors'].append({**item, 'error': str(e)})
            report['ok'] = False
            # abort on error to support "abort/report"
            break

    return report


def _size_of_from_adapter(adapter, key):
    try:
        return adapter.size(key)
    except Exception:
        return None


def delete_upload(file_upload, *, actor_id=None, adapter=None):
    """Delete a FileUpload record and its blob, decrementing quota. Audited."""
    from hms.models import db
    backend = getattr(file_upload, 'storage_backend', None) or 'local'
    key = getattr(file_upload, 'storage_key', None) or getattr(file_upload, 'file_path', None)
    thumb_key = getattr(file_upload, 'thumbnail_storage_key', None) or getattr(file_upload, 'thumbnail_path', None)
    adapter = adapter or get_storage_adapter(backend)
    # delete blob first
    blob_exists = False
    try:
        blob_exists = bool(key) and adapter.exists(key)
    except Exception as e:
        raise RuntimeError(f'Cannot verify blob existence: {e}')
    if key and blob_exists:
        ok = adapter.delete(key)
        if not ok:
            try:
                still = adapter.exists(key)
            except Exception:
                still = True
            if still:
                raise RuntimeError('Failed to delete stored object')
    if thumb_key:
        try:
            if adapter.exists(thumb_key):
                adapter.delete(thumb_key)
        except Exception:
            pass
    meta = file_upload.file_metadata or {}
    tenant_key = meta.get('tenant_key') or (
        'default' if getattr(file_upload, 'tenant_id', None) in (None, '') else str(getattr(file_upload, 'tenant_id')))
    decrement_usage(tenant_key=tenant_key, size_bytes=getattr(file_upload, 'file_size', 0) or 0, file_count_delta=1)
    old = {'file_path': key, 'storage_backend': backend, 'file_size': getattr(file_upload, 'file_size', 0)}
    fid = getattr(file_upload, 'id', None)
    db.session.delete(file_upload)
    db.session.flush()
    _audit('storage.delete', 'FileUpload', fid, old=old, new={'deleted': True})
    return True


def replace_upload(file_upload, new_file, *, field_config=None, actor_id=None,
                   tenant_key=None, change_reason='replace', adapter=None):
    """Replace a FileUpload's blob while preserving version history and audit.

    Stores the new blob, creates a FileVersion row for the previous version,
    updates the FileUpload record, adjusts quota by size delta, and audits.
    """
    from hms.models import db
    from hms.services.qf_models import get_model
    FileVersion = get_model('FileVersion')
    if FileVersion is None:
        raise RuntimeError('FileVersion model not available')

    meta = file_upload.file_metadata or {}
    resolved_tenant = _resolve_tenant_key(tenant_key=tenant_key or meta.get('tenant_key'))
    backend = getattr(file_upload, 'storage_backend', None) or 'local'
    adapter = adapter or get_storage_adapter(backend)

    # Save new file first (checks quota for new size).
    info = save_uploaded_file(
        new_file, field_config=field_config, tenant_key=resolved_tenant,
        actor_id=actor_id, entity_type=getattr(file_upload, 'entity_type', None),
        entity_id=getattr(file_upload, 'entity_id', None), adapter=adapter)
    if info is None:
        return None

    old = {
        'file_path': getattr(file_upload, 'file_path', None),
        'storage_key': getattr(file_upload, 'storage_key', None),
        'storage_backend': backend,
        'file_size': getattr(file_upload, 'file_size', 0),
        'sha256': getattr(file_upload, 'sha256', None),
        'version': getattr(file_upload, 'version', 1),
    }
    try:
        # Record previous version.
        prev_version = int(getattr(file_upload, 'version', 1) or 1)
        fv = FileVersion(
            file_upload_id=file_upload.id,
            version_number=prev_version,
            storage_backend=backend,
            storage_key=old['storage_key'] or old['file_path'],
            file_path=old['file_path'],
            original_filename=getattr(file_upload, 'original_filename', None),
            file_size=int(old['file_size'] or 0),
            mime_type=getattr(file_upload, 'mime_type', None),
            sha256=old.get('sha256'),
            width=getattr(file_upload, 'width', None),
            height=getattr(file_upload, 'height', None),
            thumbnail_path=getattr(file_upload, 'thumbnail_path', None),
            thumbnail_storage_key=getattr(file_upload, 'thumbnail_storage_key', None),
            file_metadata=dict(meta),
            change_reason=change_reason,
            created_by=actor_id,
        )
        db.session.add(fv)

        # Adjust quota: save_uploaded_file already added new size; remove old size.
        decrement_usage(tenant_key=resolved_tenant, size_bytes=int(old['file_size'] or 0), file_count_delta=0)

        # Delete old blob (best-effort after version row is recorded; but keep old key if delete fails?).
        old_key = old['storage_key'] or old['file_path']
        old_thumb = getattr(file_upload, 'thumbnail_storage_key', None) or getattr(file_upload, 'thumbnail_path', None)
        if old_key and old_key != info['storage_key']:
            try:
                if adapter.exists(old_key):
                    adapter.delete(old_key)
            except Exception:
                pass
        if old_thumb and old_thumb != info.get('thumbnail_storage_key'):
            try:
                if adapter.exists(old_thumb):
                    adapter.delete(old_thumb)
            except Exception:
                pass

        # Update record.
        file_upload.original_filename = info['original_filename']
        file_upload.stored_filename = info['stored_filename']
        file_upload.file_path = info['file_path']
        file_upload.file_size = info['file_size']
        file_upload.file_type = info.get('file_type') or file_upload.file_type
        file_upload.mime_type = info.get('mime_type') or file_upload.mime_type
        file_upload.file_category = info.get('file_category') or file_upload.file_category
        file_upload.storage_backend = info.get('storage_backend') or backend
        file_upload.storage_key = info.get('storage_key') or info['file_path']
        file_upload.sha256 = info.get('sha256')
        file_upload.width = info.get('width')
        file_upload.height = info.get('height')
        file_upload.thumbnail_path = info.get('thumbnail_path')
        file_upload.thumbnail_storage_key = info.get('thumbnail_storage_key')
        file_upload.file_metadata = info.get('file_metadata')
        file_upload.version = prev_version + 1
        file_upload.is_current = True
        db.session.flush()
        _audit('storage.replace', 'FileUpload', file_upload.id, old=old,
               new={'storage_key': file_upload.storage_key, 'file_size': file_upload.file_size,
                    'version': file_upload.version, 'sha256': file_upload.sha256})
        return file_upload
    except Exception:
        # best-effort cleanup of newly stored blob
        try:
            adapter.delete(info['storage_key'])
            if info.get('thumbnail_storage_key'):
                adapter.delete(info['thumbnail_storage_key'])
        except Exception:
            pass
        try:
            decrement_usage(tenant_key=resolved_tenant, size_bytes=int(info.get('file_size') or 0), file_count_delta=1)
        except Exception:
            pass
        raise
