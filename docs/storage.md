# Storage layer

QF uses a pluggable, local-first storage abstraction. The default adapter is the
local filesystem; no cloud account or token is required.

## Adapters

- `LocalStorageAdapter` — local filesystem (default).
- `InMemoryStorageAdapter` — for tests.
- `S3StorageAdapter` — S3-compatible (AWS, MinIO, R2, ...) configured via env.

Select with `STORAGE_BACKEND=local|memory|s3` or auto-detected from
`S3_*`/`R2_*`/`AWS_*` environment variables. S3 adapters are optional and only
activated when credentials are present or explicitly requested.

## Security

- Safe filenames via `secure_filename` / `safe_filename`.
- Content-type sniffing from magic bytes (`sniff_content_type`).
- Path traversal protection via `safe_join` and `validate_key`.
- Keys are validated before any adapter read/write.

## Media

Images produce thumbnails (`make_thumbnail`/`create_thumbnail`) and metadata
(dimensions, hash, mime, size). `process_image` enforces dimension limits;
`downscale_image` optionally downscales. Uploads store `thumbnail_path`.

## Quotas

Per-tenant usage is tracked in `storage_quotas` (`check_quota`,
`record_usage`, `get_usage`, `set_quota`, `reset_usage`).

## Cleanup

`cleanup_orphans(max_age_hours=..., dry_run=...)` (aliases `cleanup_temp_files`,
`purge_orphans`, `storage_cleanup_job`) removes expired temporary uploads and
orphan files idempotently and returns a report with audit logging.

## Migration

`migrate_storage(source, target, dry_run=True, verify=True, abort_on_error=False)`
copies objects between adapters with checksum verification, dry-run support,
and abort/report on failure.

## Downloads

Files are served through the app routes `/q/files/<id>/<filename>` and
`/q/files/<id>/thumbnail` with conditional/range support.