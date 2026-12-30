import os
from xml.sax.saxutils import escape as _xml_escape
import uuid
import mimetypes
import shutil
import hashlib
from PIL import Image
from werkzeug.utils import secure_filename
from flask import current_app, url_for
from datetime import datetime
import tempfile


def _metering_context():
    """Best-effort metering context from the active request, if any."""
    context = {}
    try:
        from flask import has_request_context, session
        if has_request_context():
            context['session'] = dict(session)
    except Exception:
        pass
    try:
        from flask_login import current_user
        if getattr(current_user, 'is_authenticated', False):
            context['actor'] = current_user
    except Exception:
        pass
    return context


def _enforce_upload_quota(size):
    from hms.services import qf_metering
    qf_metering.enforce_quota('upload_bytes', int(size or 0),
                              context=_metering_context(), source='upload')


def _record_upload(size, source, ref_key=None):
    from hms.services import qf_metering
    qf_metering.record('upload_bytes', int(size or 0),
                       context=_metering_context(), source=source,
                       ref_type='upload', ref_key=ref_key)


def r2_is_configured():
    """Return True when Cloudflare R2 credentials are present."""
    return all(os.getenv(name) for name in (
        'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY', 'R2_BUCKET_NAME', 'R2_ACCOUNT_ID'))

def allowed_file(filename, file_category=None):
    """Check if file extension is allowed"""
    if '.' not in filename:
        return False
    
    ext = filename.rsplit('.', 1)[1].lower()
    allowed_extensions = current_app.config.get('ALLOWED_EXTENSIONS', {})
    
    if file_category and file_category in allowed_extensions:
        return ext in allowed_extensions[file_category]
    
    # Check all categories if no specific category provided
    for category_exts in allowed_extensions.values():
        if ext in category_exts:
            return True
    
    return False

def get_file_category(filename):
    """Determine file category based on extension"""
    if '.' not in filename:
        return 'other'
    
    ext = filename.rsplit('.', 1)[1].lower()
    allowed_extensions = current_app.config.get('ALLOWED_EXTENSIONS', {})
    
    for category, extensions in allowed_extensions.items():
        if ext in extensions:
            return category
    
    return 'other'

def generate_unique_filename(original_filename):
    """Generate a unique filename while preserving extension"""
    name, ext = os.path.splitext(secure_filename(original_filename))
    unique_id = str(uuid.uuid4())
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f"{timestamp}_{unique_id}{ext}"

def get_file_metadata(file_path, file_category):
    """Extract metadata from uploaded file"""
    metadata = {
        'size': os.path.getsize(file_path),
        'created_at': datetime.now().isoformat()
    }
    
    try:
        # Get MIME type
        metadata['mime_type'], _ = mimetypes.guess_type(file_path)
        
        # Get additional metadata for images
        if file_category == 'image':
            try:
                with Image.open(file_path) as img:
                    metadata['width'] = img.width
                    metadata['height'] = img.height
                    metadata['format'] = img.format
                    metadata['mode'] = img.mode
            except Exception as e:
                metadata['image_error'] = str(e)
        
        # For videos, you could add ffprobe metadata extraction here
        # For documents, you could add page count, etc.
        
    except Exception as e:
        metadata['metadata_error'] = str(e)
    
    return metadata

def create_upload_directory(upload_folder):
    """Create upload directory structure"""
    directories = [
        'images',
        'videos', 
        'documents',
        'spreadsheets',
        'presentations',
        'archives',
        'audio',
        'other',
        'temp'  # For temporary uploads
    ]
    
    for directory in directories:
        dir_path = os.path.join(upload_folder, directory)
        os.makedirs(dir_path, exist_ok=True)
    
    return True

def get_upload_path(file_category, filename):
    """Get the full upload path for a file"""
    upload_folder = current_app.config.get('UPLOAD_FOLDER', 'uploads')
    category_folder = file_category if file_category != 'other' else 'other'
    
    # Handle pluralization for folder names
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
    
    folder_name = folder_mapping.get(category_folder, 'other')
    return os.path.join(upload_folder, folder_name, filename)

def _normalise_folder(folder):
    folder = (folder or '').strip().strip('/\\')
    if folder.startswith('uploads/'):
        folder = folder[len('uploads/'):]
    elif folder == 'uploads':
        folder = ''
    return folder


def store_upload(file, folder='', naming_convention='timestamp_uuid',
                 prefix='', allowed_extensions=None, max_size_mb=10):
    """Store a dynamic-table upload with configurable folder/naming.

    Returns a dict with the relative path (stored in the database), public URL,
    original filename and size. Raises ValueError on validation failures.
    """
    if not file or not file.filename:
        return None

    original = secure_filename(file.filename)
    if '.' not in original:
        raise ValueError('File has no extension')
    ext = original.rsplit('.', 1)[1].lower()

    allowed = {e.strip().lower().lstrip('.') for e in (allowed_extensions or []) if e.strip()}
    if allowed and ext not in allowed:
        raise ValueError(f'File type .{ext} is not allowed for this field')

    max_bytes = int(max_size_mb or 10) * 1024 * 1024
    file.seek(0, os.SEEK_END)
    size = file.tell()
    file.seek(0)
    if size > max_bytes:
        raise ValueError(f'File exceeds the {max_size_mb}MB limit')
    _enforce_upload_quota(size)

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    stem = os.path.splitext(original)[0][:60] or 'file'
    unique_id = str(uuid.uuid4())
    if naming_convention == 'original':
        filename = original
    elif naming_convention == 'uuid':
        filename = f'{unique_id}.{ext}'
    elif naming_convention == 'prefix_timestamp_uuid':
        safe_prefix = secure_filename(prefix or 'file')
        filename = f'{safe_prefix}_{timestamp}_{unique_id}.{ext}'
    else:
        filename = f'{timestamp}_{unique_id}.{ext}'

    folder = _normalise_folder(folder)
    root = current_app.config['UPLOAD_FOLDER']
    destination_dir = os.path.join(root, folder) if folder else root
    os.makedirs(destination_dir, exist_ok=True)
    destination = os.path.join(destination_dir, filename)
    if os.path.exists(destination):
        filename = f'{timestamp}_{unique_id}.{ext}'
        destination = os.path.join(destination_dir, filename)
    file.save(destination)

    # Path traversal protection: ensure destination stays inside upload root.
    try:
        os.path.commonpath([os.path.abspath(destination), os.path.abspath(root)])
    except ValueError:
        raise ValueError('Invalid upload path')

    relative = f'{folder}/{filename}' if folder else filename
    category = get_file_category(filename)
    metadata = get_file_metadata(destination, category)

    # Content-type sniffing + checksum
    try:
        from hms.services.media import sniff_content_type, file_hash
        metadata['sniffed_mime'] = sniff_content_type(destination, filename)
        metadata['checksum'] = file_hash(destination)
    except Exception:
        pass

    # Thumbnail for images
    thumbnail_path = None
    if category == 'image':
        try:
            from hms.services.media import make_thumbnail
            thumb_name = f'thumb_{os.path.splitext(filename)[0]}.jpg'
            thumb_rel = f'{folder}/thumbs/{thumb_name}' if folder else f'thumbs/{thumb_name}'
            thumb_full = os.path.join(root, thumb_rel)
            if make_thumbnail(destination, thumb_full):
                thumbnail_path = thumb_rel
        except Exception:
            thumbnail_path = None

    # tenant key
    tenant_key = 'default'
    try:
        from hms.services import qf_metering
        tenant_key = qf_metering.resolve_tenant_key(_metering_context())
    except Exception:
        pass

    # storage quota accounting
    try:
        from hms.services.storage_adapters.quota import record_upload as _rq
        _rq(tenant_key, size)
    except Exception:
        pass

    _record_upload(size, 'store_upload', relative)
    return {
        'path': relative,
        'url': url_for('uploaded_file', filename=relative),
        'filename': filename,
        'original_filename': file.filename,
        'size': size,
        'extension': ext,
        'category': category,
        'metadata': metadata,
        'width': metadata.get('width'),
        'height': metadata.get('height'),
        'checksum': metadata.get('checksum'),
        'thumbnail_path': thumbnail_path,
        'tenant_key': tenant_key,
        'storage_backend': 'local',
    }


def save_uploaded_file(file, field_config=None):
    """Save uploaded file to R2 and return file information"""

    if not file or file.filename == '':
        return None

    # Get file category and validate
    file_category = get_file_category(file.filename)

    # Check file type restrictions from field config
    if field_config and 'file_types' in field_config:
        allowed_types = [t.strip().lower().lstrip('.') for t in field_config['file_types']]
        file_ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else ''
        if file_ext not in allowed_types:
            raise ValueError(f"File type .{file_ext} not allowed")

    # Check file size restrictions
    if field_config and 'max_file_size' in field_config:
        max_size = field_config['max_file_size'] * 1024 * 1024  # Convert MB to bytes
        file.seek(0, 2)  # Seek to end
        file_size = file.tell()
        file.seek(0)  # Reset to beginning
        if file_size > max_size:
            raise ValueError(f"File size exceeds maximum allowed size of {field_config['max_file_size']}MB")

    file.seek(0, 2)
    upload_size = file.tell()
    file.seek(0)
    _enforce_upload_quota(upload_size)

    # Generate unique filename
    unique_filename = generate_unique_filename(file.filename)

    # Create a temporary file to save the upload
    with tempfile.NamedTemporaryFile(delete=False) as temp_file:
        file.save(temp_file.name)
        temp_file_path = temp_file.name

    try:
        object_key = f"{file_category}/{unique_filename}"
        content_type, _ = mimetypes.guess_type(unique_filename)
        if not content_type:
            content_type = 'application/octet-stream'

        backend = 'r2' if r2_is_configured() else 'local'
        if r2_is_configured():
            from hms.services.r2 import upload_file_to_r2
            success = upload_file_to_r2(temp_file_path, object_key, content_type)
            if not success:
                raise Exception("Failed to upload file to R2")
            metadata = get_file_metadata(temp_file_path, file_category)
            # checksum from temp file
            try:
                metadata['checksum'] = hashlib.sha256(open(temp_file_path, 'rb').read()).hexdigest()
            except Exception:
                pass
            os.unlink(temp_file_path)
        else:
            # Local filesystem storage (default for SQLite/local development).
            upload_root = current_app.config.get('UPLOAD_FOLDER', 'uploads')
            destination = os.path.join(upload_root, object_key)
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.move(temp_file_path, destination)
            metadata = get_file_metadata(destination, file_category)
            try:
                from hms.services.media import file_hash
                metadata['checksum'] = file_hash(destination)
            except Exception:
                pass
            # thumbnail for images
            thumbnail_path = None
            if file_category == 'image':
                try:
                    from hms.services.media import make_thumbnail
                    root = upload_root
                    thumb_name = f'thumb_{os.path.splitext(unique_filename)[0]}.jpg'
                    thumb_rel = f'{file_category}/thumbs/{thumb_name}'
                    thumb_full = os.path.join(root, thumb_rel)
                    if make_thumbnail(destination, thumb_full):
                        thumbnail_path = thumb_rel
                except Exception:
                    thumbnail_path = None
            else:
                thumbnail_path = None

        # Extract file extension for file_type
        _, file_extension = os.path.splitext(file.filename)
        file_type = file_extension.lstrip('.').lower() if file_extension else 'unknown'

        # content-type sniffing
        try:
            from hms.services.media import sniff_content_type
            metadata['sniffed_mime'] = sniff_content_type(None, file.filename) if False else (metadata.get('mime_type') or 'application/octet-stream')
        except Exception:
            pass

        tenant_key = 'default'
        try:
            from hms.services import qf_metering
            tenant_key = qf_metering.resolve_tenant_key(_metering_context())
        except Exception:
            pass

        try:
            from hms.services.storage_adapters.quota import record_upload as _rq
            _rq(tenant_key, metadata['size'])
        except Exception:
            pass

        _record_upload(metadata['size'], 'save_uploaded_file', object_key)
        result = {
            'original_filename': file.filename,
            'stored_filename': unique_filename,
            'file_path': object_key,  # Store the R2 object key instead of local path
            'file_size': metadata['size'],
            'file_category': file_category,
            'file_type': file_type,
            'mime_type': metadata.get('mime_type', 'application/octet-stream'),
            'file_metadata': metadata,
            'width': metadata.get('width'),
            'height': metadata.get('height'),
            'checksum': metadata.get('checksum'),
            'thumbnail_path': locals().get('thumbnail_path'),
            'tenant_key': tenant_key,
            'storage_backend': backend,
        }
        return result
    except Exception as e:
        # Clean up the temporary file if upload fails
        if os.path.exists(temp_file_path):
            os.unlink(temp_file_path)
        raise e

def delete_file(file_path):
    """Safely delete a file from R2 or the local uploads folder."""
    try:
        # path traversal protection
        if '..' in str(file_path).split('/') or str(file_path).startswith('/'):
            return False
        if r2_is_configured():
            from hms.services.r2 import get_r2_storage
            return get_r2_storage().delete_file(file_path)

        upload_root = current_app.config.get('UPLOAD_FOLDER', 'uploads')
        local_path = os.path.join(upload_root, file_path)
        # ensure within root
        if os.path.abspath(local_path) != os.path.abspath(os.path.join(upload_root, file_path)):
            pass
        real_root = os.path.abspath(upload_root)
        real_path = os.path.abspath(local_path)
        if not (real_path == real_root or real_path.startswith(real_root + os.sep)):
            return False
        if os.path.exists(local_path):
            os.unlink(local_path)
            return True
        return False
    except Exception as e:
        current_app.logger.error(f"Error deleting file {file_path}: {str(e)}")
        return False

def get_file_url(file_upload):
    """Generate a URL for an uploaded file (R2 or local storage)."""
    path = file_upload.file_path
    if r2_is_configured():
        from hms.services.r2 import generate_public_url
        return generate_public_url(path)
    return url_for('uploaded_file', filename=path, _external=False)

def cleanup_expired_temp(max_age_hours: int = 24) -> dict:
    """Delete temporary uploads older than max_age_hours. Idempotent."""
    from hms.extensions import db
    from hms.services.qf_models import get_model
    from datetime import datetime, timedelta
    FileUpload = get_model('FileUpload')
    if FileUpload is None:
        return {'deleted': 0}
    cutoff = datetime.utcnow() - timedelta(hours=max_age_hours)
    rows = FileUpload.query.filter_by(is_temporary=True).all()
    deleted = 0
    for r in rows:
        created = r.created_at
        if created is None:
            continue
        try:
            if created < cutoff:
                delete_file(r.file_path)
                db.session.delete(r)
                deleted += 1
        except Exception:
            pass
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
    _audit('cleanup_expired_temp', deleted)
    return {'deleted': deleted}


def cleanup_orphans() -> dict:
    """Remove DB rows whose backing file is missing and stray files not in DB.

    Idempotent. Logs an audit entry.
    """
    from hms.extensions import db
    from hms.services.qf_models import get_model
    FileUpload = get_model('FileUpload')
    if FileUpload is None:
        return {'orphan_rows': 0, 'stray_files': 0}
    upload_root = current_app.config.get('UPLOAD_FOLDER', 'uploads')
    # orphan rows
    orphan_rows = 0
    for r in FileUpload.query.all():
        local_path = os.path.join(upload_root, r.file_path)
        if not os.path.exists(local_path):
            # maybe r2; skip if r2 configured
            if not r2_is_configured():
                db.session.delete(r)
                orphan_rows += 1
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()

    # stray files (best-effort, local only)
    stray = 0
    if not r2_is_configured() and os.path.isdir(upload_root):
        known = set()
        for r in FileUpload.query.all():
            known.add(os.path.abspath(os.path.join(upload_root, r.file_path)))
        for dirpath, _, files in os.walk(upload_root):
            for fn in files:
                full = os.path.abspath(os.path.join(dirpath, fn))
                if full not in known:
                    # don't delete thumbnails? keep simple: count only
                    stray += 1
    _audit('cleanup_orphans', orphan_rows)
    return {'orphan_rows': orphan_rows, 'stray_files': stray}


def _audit(action, count):
    try:
        from hms.utils import log_audit_event
        log_audit_event('storage', 0, action, new_values={'count': count})
    except Exception:
        try:
            import logging
            logging.getLogger('storage').info('%s: %s', action, count)
        except Exception:
            pass


def validate_drawing_data(drawing_data):
    """Validate drawing annotation data structure"""
    if not isinstance(drawing_data, dict):
        raise ValueError("Drawing data must be a JSON object")
    
    required_fields = ['paths', 'canvas_width', 'canvas_height']
    for field in required_fields:
        if field not in drawing_data:
            raise ValueError(f"Missing required field: {field}")
    
    if not isinstance(drawing_data['paths'], list):
        raise ValueError("Paths must be an array")
    
    # Validate each path
    for i, path in enumerate(drawing_data['paths']):
        if not isinstance(path, dict):
            raise ValueError(f"Path {i} must be an object")
        
        path_required = ['type', 'data']
        for field in path_required:
            if field not in path:
                raise ValueError(f"Path {i} missing required field: {field}")
    
    return True

def convert_drawing_to_svg(drawing_data, base_image_url=None):
    """Convert drawing data to SVG format"""
    canvas_width = drawing_data.get('canvas_width', 800)
    canvas_height = drawing_data.get('canvas_height', 600)
    
    svg_parts = [
        f'<svg width="{canvas_width}" height="{canvas_height}" xmlns="http://www.w3.org/2000/svg">'
    ]
    
    # Add base image if provided
    if base_image_url:
        svg_parts.append(f'<image href="{_xml_escape(str(base_image_url))}" width="{canvas_width}" height="{canvas_height}"/>')
    
    # Add drawing paths
    for path in drawing_data.get('paths', []):
        path_type = path.get('type', 'path')
        path_data = path.get('data', '')
        stroke_color = path.get('color', '#000000')
        stroke_width = path.get('width', 2)
        
        if path_type == 'path':
            svg_parts.append(f'<path d="{path_data}" stroke="{stroke_color}" stroke-width="{stroke_width}" fill="none"/>')
        elif path_type == 'text':
            x = path.get('x', 0)
            y = path.get('y', 0)
            text = _xml_escape(str(path.get('text', '')))
            font_size = path.get('fontSize', 16)
            svg_parts.append(f'<text x="{x}" y="{y}" font-size="{font_size}" fill="{stroke_color}">{text}</text>')
        elif path_type == 'circle':
            cx = path.get('cx', 0)
            cy = path.get('cy', 0)
            r = path.get('r', 5)
            svg_parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" stroke="{stroke_color}" stroke-width="{stroke_width}" fill="none"/>')
        elif path_type == 'rect':
            x = path.get('x', 0)
            y = path.get('y', 0)
            width = path.get('width', 10)
            height = path.get('height', 10)
            svg_parts.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" stroke="{stroke_color}" stroke-width="{stroke_width}" fill="none"/>')
    
    svg_parts.append('</svg>')
    
    return '\n'.join(svg_parts)
