"""S3-compatible storage adapter (MinIO/AWS/etc). Optional."""
from __future__ import annotations

import os
import mimetypes
import hashlib
from typing import Any

from hms.services.storage_adapters.interface import StorageAdapter, safe_key


class S3StorageAdapter(StorageAdapter):
    name = 's3'

    def __init__(self, bucket=None, endpoint_url=None, access_key=None,
                 secret_key=None, region=None, prefix=''):
        self.bucket = bucket or os.getenv('S3_BUCKET') or os.getenv('R2_BUCKET_NAME')
        self.endpoint_url = endpoint_url or os.getenv('S3_ENDPOINT_URL') or os.getenv('R2_ENDPOINT_URL')
        self.access_key = access_key or os.getenv('AWS_ACCESS_KEY_ID') or os.getenv('R2_ACCESS_KEY_ID')
        self.secret_key = secret_key or os.getenv('AWS_SECRET_ACCESS_KEY') or os.getenv('R2_SECRET_ACCESS_KEY')
        self.region = region or os.getenv('AWS_REGION') or os.getenv('S3_REGION') or 'us-east-1'
        self.prefix = (prefix or '').strip('/')
        self._client = None

    def _boto(self):
        if self._client is None:
            import boto3
            self._client = boto3.client(
                's3', endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                region_name=self.region)
        return self._client

    def _key(self, key):
        key = safe_key(key)
        return f'{self.prefix}/{key}' if self.prefix else key

    def is_configured(self):
        return bool(self.bucket and self.access_key and self.secret_key)

    def put(self, key, data, *, content_type=None, metadata=None):
        key = self._key(key)
        if hasattr(data, 'read'):
            data = data.read()
        if isinstance(data, str):
            data = data.encode()
        ct = content_type or (mimetypes.guess_type(key)[0] or 'application/octet-stream')
        extra = {'ContentType': ct}
        if metadata:
            extra['Metadata'] = {str(k): str(v) for k, v in metadata.items()}
        self._boto().put_object(Bucket=self.bucket, Key=key, Body=data, **extra)
        return {'key': key, 'size': len(data), 'content_type': ct, 'backend': self.name}

    def get(self, key):
        key = self._key(key)
        resp = self._boto().get_object(Bucket=self.bucket, Key=key)
        return resp['Body'].read()

    def delete(self, key):
        key = self._key(key)
        try:
            self._boto().delete_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def exists(self, key):
        key = self._key(key)
        try:
            self._boto().head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def list(self, prefix=''):
        key_prefix = self._key(prefix) if prefix else self.prefix
        resp = self._boto().list_objects_v2(Bucket=self.bucket, Prefix=key_prefix or '')
        keys = []
        for obj in resp.get('Contents', []) or []:
            k = obj['Key']
            if self.prefix and k.startswith(self.prefix + '/'):
                k = k[len(self.prefix) + 1:]
            keys.append(k)
        return sorted(keys)

    def checksum(self, key, algorithm='sha256'):
        data = self.get(key)
        h = hashlib.new(algorithm)
        h.update(data)
        return h.hexdigest()

    def content_type(self, key):
        return mimetypes.guess_type(key)[0]

    def url(self, key, *, expires=3600):
        key = self._key(key)
        try:
            return self._boto().generate_presigned_url(
                'get_object', Params={'Bucket': self.bucket, 'Key': key},
                ExpiresIn=expires or 3600)
        except Exception:
            return key
