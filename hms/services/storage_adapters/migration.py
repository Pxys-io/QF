"""Storage migration utilities: copy between adapters with verify/checksum and dry-run."""
from __future__ import annotations

from typing import Any

from hms.services.storage_adapters.interface import StorageAdapter, safe_key


def migrate_storage(source: StorageAdapter, target: StorageAdapter, *,
                   keys: list[str] | None = None, dry_run: bool = True,
                   verify: bool = True, abort_on_mismatch: bool = True) -> dict:
    """Copy objects from source to target. Returns a report dict."""
    if keys is None:
        keys = source.list()
    report = {'dry_run': dry_run, 'total': len(keys), 'copied': 0,
              'verified': 0, 'failed': [], 'skipped': [], 'mismatches': []}
    for key in keys:
        try:
            src_checksum = source.checksum(key)
        except Exception as e:
            report['failed'].append({'key': key, 'error': str(e)})
            continue
        if target.exists(key):
            # compare
            try:
                if target.checksum(key) == src_checksum:
                    report['skipped'].append(key)
                    continue
            except Exception:
                pass
        if dry_run:
            report['copied'] += 0
            continue
        try:
            source.copy_to(target, key)
            report['copied'] += 1
        except Exception as e:
            report['failed'].append({'key': key, 'error': str(e)})
            continue
        if verify:
            try:
                tgt_checksum = target.checksum(key)
                if tgt_checksum == src_checksum:
                    report['verified'] += 1
                else:
                    report['mismatches'].append({'key': key,
                                                 'source': src_checksum,
                                                 'target': tgt_checksum})
                    if abort_on_mismatch:
                        raise RuntimeError(f'checksum mismatch for {key}')
            except RuntimeError:
                raise
            except Exception as e:
                report['failed'].append({'key': key, 'error': str(e)})
    return report


def copy_between(source_name, target_name, **kw):
    from hms.services.storage_adapters.manager import get_storage
    return migrate_storage(get_storage(source_name), get_storage(target_name), **kw)
