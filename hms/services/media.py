"""Media processing: thumbnails, sniffing, safe filenames, metadata."""
from __future__ import annotations

import hashlib
import io
import mimetypes
import os
from pathlib import Path

from PIL import Image
from werkzeug.utils import secure_filename


MAX_IMAGE_DIMENSION = 4096
THUMBNAIL_DEFAULT = (256, 256)


def safe_filename(filename: str) -> str:
    name = secure_filename(filename or '')
    if not name:
        name = 'file'
    return name


def sniff_content_type(path_or_bytes, filename: str | None = None) -> str:
    # try magic bytes
    data = None
    if isinstance(path_or_bytes, (bytes, bytearray)):
        data = bytes(path_or_bytes[:64])
    elif isinstance(path_or_bytes, (str, Path)):
        try:
            with open(path_or_bytes, 'rb') as f:
                data = f.read(64)
        except Exception:
            data = None
    if data:
        if data.startswith(b'\x89PNG'):
            return 'image/png'
        if data.startswith(b'\xff\xd8\xff'):
            return 'image/jpeg'
        if data.startswith(b'GIF8'):
            return 'image/gif'
        if data.startswith(b'%PDF'):
            return 'application/pdf'
        if data.startswith(b'PK'):
            return 'application/zip'
    if filename:
        return mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    return 'application/octet-stream'


def image_dimensions(path_or_file) -> tuple[int | None, int | None]:
    try:
        with Image.open(path_or_file) as img:
            return img.width, img.height
    except Exception:
        return None, None


def make_thumbnail(source, destination, size=THUMBNAIL_DEFAULT, format='JPEG',
                   quality=85) -> str | None:
    """Create a safe thumbnail. Returns destination path or None."""
    try:
        with Image.open(source) as img:
            if img.width > MAX_IMAGE_DIMENSION or img.height > MAX_IMAGE_DIMENSION:
                img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION))
            img = img.convert('RGB') if img.mode not in ('RGB', 'L') else img
            thumb = img.copy()
            thumb.thumbnail(size)
            dest = Path(destination)
            dest.parent.mkdir(parents=True, exist_ok=True)
            thumb.save(dest, format=format, quality=quality, optimize=True)
            return str(dest)
    except Exception:
        return None


def optimize_image(source, destination=None, max_dimension=2048, quality=85):
    destination = destination or source
    try:
        with Image.open(source) as img:
            if img.width > max_dimension or img.height > max_dimension:
                img.thumbnail((max_dimension, max_dimension))
            dest = Path(destination)
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, quality=quality, optimize=True)
            return str(dest)
    except Exception:
        return None


def file_hash(path_or_bytes, algorithm='sha256') -> str:
    h = hashlib.new(algorithm)
    if isinstance(path_or_bytes, (bytes, bytearray)):
        h.update(path_or_bytes)
    elif isinstance(path_or_bytes, (str, Path)):
        with open(path_or_bytes, 'rb') as f:
            for chunk in iter(lambda: f.read(65536), b''):
                h.update(chunk)
    else:
        # file-like
        for chunk in iter(lambda: path_or_bytes.read(65536), b''):
            h.update(chunk)
        try:
            path_or_bytes.seek(0)
        except Exception:
            pass
    return h.hexdigest()


def metadata_for_file(path, category=None) -> dict:
    meta = {'size': None, 'mime_type': None}
    try:
        meta['size'] = os.path.getsize(path)
    except Exception:
        pass
    meta['mime_type'] = sniff_content_type(path, os.path.basename(path))
    w, h = image_dimensions(path)
    if w is not None:
        meta['width'] = w
        meta['height'] = h
    meta['hash'] = file_hash(path)
    return meta


def is_safe_image(path) -> bool:
    try:
        with Image.open(path) as img:
            img.verify()
        return True
    except Exception:
        return False
