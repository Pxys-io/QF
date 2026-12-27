"""Clinical code dictionaries.

Sources
-------
ICD-10-CM / ICD-11 / HCPCS : NLM Clinical Tables API (live, free, no key).
ICHI                        : WHO International Classification of Health
                              Interventions, bundled as a compressed TSV
                              (see ``hms/data/README.md``).

All lookups are best-effort. Every coded field in the UI also accepts free
text, so a temporary network failure never blocks clinical documentation.
"""
from __future__ import annotations

import csv
import gzip
import json
import logging
import os
import threading
import time
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import current_app

from hms.extensions import db
from hms.models import ClinicalCode

log = logging.getLogger(__name__)

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'hms', 'data')
ICHI_FILE = os.path.join(DATA_DIR, 'ichi_codes.tsv.gz')
ICD10_FALLBACK_FILE = os.path.join(DATA_DIR, 'icd10_fallback.json')

SYSTEMS = {
    'icd10cm': {
        'label': 'ICD-10-CM',
        'kind': 'diagnosis',
        'remote': 'https://clinicaltables.nlm.nih.gov/api/icd10cm/v3/search',
        'search_fields': 'code,name',
        'display_fields': 'code,name',
    },
    'icd11': {
        'label': 'ICD-11',
        'kind': 'diagnosis',
        'remote': 'https://clinicaltables.nlm.nih.gov/api/icd11_codes/v3/search',
        'search_fields': 'code,title',
        'display_fields': 'code,title',
    },
    'hcpcs': {
        'label': 'HCPCS',
        'kind': 'procedure',
        'remote': 'https://clinicaltables.nlm.nih.gov/api/hcpcs/v3/search',
        'search_fields': 'code,short_desc',
        'display_fields': 'code,short_desc',
    },
    'ichi': {
        'label': 'ICHI (WHO interventions)',
        'kind': 'intervention',
        'remote': None,
    },
}

ALIASES = {
    'diagnosis': 'icd10cm',
    'icd10': 'icd10cm',
    'icd-10': 'icd10cm',
    'icd-10-cm': 'icd10cm',
    'procedure': 'ichi',
    'procedures': 'ichi',
    'intervention': 'ichi',
    'treatment': 'ichi',
}

_remote_cache: dict[tuple, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()
REMOTE_TTL_SECONDS = 60 * 60 * 12


def normalize_system(system: str | None) -> str:
    key = (system or 'icd10cm').strip().lower()
    return ALIASES.get(key, key)


def _row(system: str, code: str, description: str) -> dict:
    meta = SYSTEMS.get(system, {})
    return {
        'system': system,
        'system_label': meta.get('label', system.upper()),
        'kind': meta.get('kind', 'code'),
        'code': code,
        'description': description,
        'label': f'{code} — {description}',
    }


def _seed_fallback_codes() -> None:
    """Load the bundled full ICD-10-CM set once per tenant, in batches."""
    if not os.path.exists(ICD10_FALLBACK_FILE):
        return
    from hms.services.qf_tenancy import (active_tenant_id,
                                         resolve_active_tenant_id)
    tenant_id = active_tenant_id()
    if tenant_id is None:
        tenant_id = resolve_active_tenant_id()
    existing = ClinicalCode.query.filter_by(
        system='icd10cm', tenant_id=tenant_id).count()
    if existing >= 1000:
        return
    try:
        if existing:
            ClinicalCode.query.filter_by(
                system='icd10cm', tenant_id=tenant_id).delete(
                    synchronize_session=False)
            db.session.commit()
        with open(ICD10_FALLBACK_FILE, encoding='utf-8') as fh:
            rows = json.load(fh)
        batch = []
        for item in rows:
            batch.append({'tenant_id': tenant_id,
                          'system': 'icd10cm', 'code': item['code'],
                          'description': item['description'],
                          'source': 'CMS ICD-10-CM FY2027'})
            if len(batch) >= 2000:
                db.session.bulk_insert_mappings(ClinicalCode, batch)
                db.session.commit()
                batch.clear()
        if batch:
            db.session.bulk_insert_mappings(ClinicalCode, batch)
            db.session.commit()
        log.info('Imported %s ICD-10-CM codes', len(rows))
    except Exception:
        db.session.rollback()
        log.exception('Could not seed ICD-10-CM codes')


def ensure_ichi_codes() -> None:
    """Import the bundled WHO ICHI dictionary on first use (per tenant)."""
    try:
        from hms.services.qf_tenancy import (active_tenant_id,
                                             resolve_active_tenant_id)
        tenant_id = active_tenant_id()
        if tenant_id is None:
            tenant_id = resolve_active_tenant_id()
        if ClinicalCode.query.filter_by(
                system='ichi', tenant_id=tenant_id).first():
            return
        if not os.path.exists(ICHI_FILE):
            log.warning('ICHI data file missing: %s', ICHI_FILE)
            return
        batch: list[dict] = []
        with gzip.open(ICHI_FILE, 'rt', encoding='utf-8') as fh:
            reader = csv.reader(fh, delimiter='\t')
            for row in reader:
                if len(row) < 2:
                    continue
                code, description = row[0].strip(), row[1].strip()
                if not code or not description:
                    continue
                batch.append({'tenant_id': tenant_id,
                              'system': 'ichi', 'code': code,
                              'description': description, 'source': 'WHO ICHI 2026'})
                if len(batch) >= 2000:
                    db.session.bulk_insert_mappings(ClinicalCode, batch)
                    db.session.commit()
                    batch.clear()
        if batch:
            db.session.bulk_insert_mappings(ClinicalCode, batch)
            db.session.commit()
        log.info('Imported WHO ICHI code dictionary')
    except Exception:
        db.session.rollback()
        log.exception('Could not import ICHI code dictionary')


def _search_local(system: str, query: str, limit: int) -> list[dict]:
    if not query:
        rows = (ClinicalCode.query.filter_by(system=system, is_active=True)
                .order_by(ClinicalCode.code).limit(limit).all())
    else:
        like = f'%{query}%'
        prefix = f'{query}%'
        rows = (ClinicalCode.query
                .filter(ClinicalCode.system == system,
                        ClinicalCode.is_active.is_(True),
                        db.or_(ClinicalCode.code.ilike(like),
                               ClinicalCode.description.ilike(like)))
                .order_by(db.case(
                              (db.func.lower(ClinicalCode.code) == query.lower(), 0),
                              (ClinicalCode.code.ilike(prefix), 1),
                              else_=2),
                          db.func.length(ClinicalCode.description),
                          ClinicalCode.code)
                .limit(limit).all())
    return [_row(system, r.code, r.description) for r in rows]


def _fetch_remote(system: str, query: str, limit: int) -> list[dict]:
    meta = SYSTEMS.get(system)
    if not meta or not meta.get('remote') or not query:
        return []
    key = (system, query.lower(), limit)
    now = time.time()
    with _cache_lock:
        cached = _remote_cache.get(key)
        if cached and now - cached[0] < REMOTE_TTL_SECONDS:
            return cached[1]

    params = {
        'terms': query,
        'sf': meta['search_fields'],
        'df': meta['display_fields'],
        'cf': 'code',
        'count': min(limit, 50),
    }
    url = meta['remote'] + '?' + urlencode(params)
    request = Request(url, headers={'User-Agent': 'HealthOS/1.0 (clinical code lookup)'})
    try:
        with urlopen(request, timeout=3) as response:
            payload = json.loads(response.read().decode('utf-8'))
    except Exception as exc:
        log.warning('Clinical code remote lookup failed (%s): %s', system, exc)
        return []

    results = []
    display = payload[3] if len(payload) > 3 and payload[3] else []
    for item in display:
        if len(item) >= 2 and item[0]:
            results.append(_row(system, str(item[0]), str(item[1])))
    with _cache_lock:
        _remote_cache[key] = (now, results)
    _persist(system, results)
    return results


def _persist(system: str, results: list[dict]) -> None:
    """Keep remote results for offline fallback, ignoring races/duplicates."""
    try:
        existing = {c for (c,) in db.session.query(ClinicalCode.code)
                    .filter(ClinicalCode.system == system,
                            ClinicalCode.code.in_([r['code'] for r in results])).all()}
        for item in results:
            if item['code'] in existing:
                continue
            db.session.add(ClinicalCode(system=system, code=item['code'],
                                        description=item['description'],
                                        source='NLM Clinical Tables'))
        db.session.commit()
    except Exception:
        db.session.rollback()


def search_codes(system: str, query: str = '', limit: int = 20,
                 online: bool | None = None) -> list[dict]:
    system = normalize_system(system)
    if system not in SYSTEMS:
        return []
    query = (query or '').strip()
    limit = max(1, min(int(limit or 20), 50))

    if system == 'ichi':
        ensure_ichi_codes()
        return _search_local(system, query, limit)

    _seed_fallback_codes()
    local = _search_local(system, query, limit)
    if online is None:
        online = current_app.config.get('CLINICAL_CODES_ONLINE', False)
    if not online or not query:
        return local

    remote = _fetch_remote(system, query, limit)
    if not remote:
        return local
    seen = {r['code'] for r in remote}
    return (remote + [r for r in local if r['code'] not in seen])[:limit]


def lookup_code(system: str, code: str, online: bool | None = None) -> dict | None:
    """Exact code lookup, used when a clinician types the code directly."""
    system = normalize_system(system)
    code = (code or '').strip()
    if not code:
        return None
    if system == 'ichi':
        ensure_ichi_codes()
    else:
        _seed_fallback_codes()
    row = (ClinicalCode.query
           .filter(ClinicalCode.system == system,
                   db.func.upper(ClinicalCode.code) == code.upper(),
                   ClinicalCode.is_active.is_(True))
           .first())
    if row:
        return _row(system, row.code, row.description)
    if online is None:
        online = current_app.config.get('CLINICAL_CODES_ONLINE', False)
    if online:
        for item in _fetch_remote(system, code, 25):
            if item['code'].upper() == code.upper():
                return item
    return None


def system_metadata() -> list[dict]:
    return [{'id': key, 'label': value['label'], 'kind': value['kind']}
            for key, value in SYSTEMS.items()]
