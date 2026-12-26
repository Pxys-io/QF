"""Table-driven clinical dictionaries (medications, lab tests, billable services).

The UI must never hardcode these lists. Each dictionary is seeded once from a
bundled JSON file, then queried from SQLite.
"""
from __future__ import annotations

import json
import logging
import os

from hms.extensions import db
from hms.models import Medication, LabTestType, RadiologyExam, ServiceCatalog

log = logging.getLogger(__name__)
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 'hms', 'data')


def _load(name: str):
    path = os.path.join(DATA_DIR, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def ensure_medications() -> None:
    try:
        if Medication.query.first():
            return
        existing = {m.name for m in Medication.query.all()}
        for item in _load('medications.json'):
            if item['name'] in existing:
                continue
            db.session.add(Medication(**item))
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed medication dictionary')


def ensure_lab_test_types() -> None:
    try:
        if LabTestType.query.first():
            return
        for item in _load('lab_test_types.json'):
            db.session.add(LabTestType(**item))
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed laboratory test dictionary')


def ensure_radiology_exams() -> None:
    try:
        if RadiologyExam.query.first():
            return
        for item in _load('radiology_exams.json'):
            db.session.add(RadiologyExam(**item))
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed radiology exam catalogue')


def ensure_service_catalog() -> None:
    try:
        if ServiceCatalog.query.first():
            return
        for item in _load('service_catalog.json'):
            db.session.add(ServiceCatalog(**item))
        db.session.commit()
    except Exception:
        db.session.rollback()
        log.exception('Could not seed service catalogue')


def search_medications(query: str = '', limit: int = 20) -> list[dict]:
    ensure_medications()
    q = (query or '').strip()
    base = Medication.query.filter_by(is_active=True)
    if q:
        like = f'%{q}%'
        base = base.filter(db.or_(Medication.name.ilike(like),
                                  Medication.generic_name.ilike(like),
                                  Medication.atc_code.ilike(like)))
    rows = base.order_by(Medication.name).limit(max(1, min(limit, 50))).all()
    return [{
        'id': row.id,
        'name': row.name,
        'generic_name': row.generic_name,
        'form': row.form,
        'strength': row.strength,
        'atc_code': row.atc_code,
        'label': ' · '.join(x for x in (row.name, row.strength, row.form) if x),
    } for row in rows]


def search_lab_test_types(query: str = '', limit: int = 50) -> list[dict]:
    ensure_lab_test_types()
    q = (query or '').strip()
    base = LabTestType.query.filter_by(is_active=True)
    if q:
        like = f'%{q}%'
        base = base.filter(db.or_(LabTestType.name.ilike(like),
                                  LabTestType.code.ilike(like),
                                  LabTestType.category.ilike(like)))
    rows = base.order_by(LabTestType.category, LabTestType.name).limit(max(1, min(limit, 100))).all()
    return [{
        'id': row.id,
        'name': row.name,
        'code': row.code,
        'category': row.category,
        'specimen': row.specimen,
        'fasting_required': bool(row.fasting_required),
        'instructions': row.instructions or '',
        'result_fields': row.result_fields or [{'name': 'result', 'label': 'Result', 'unit': '', 'range': ''}],
    } for row in rows]


def search_services(query: str = '', limit: int = 50) -> list[dict]:
    ensure_service_catalog()
    q = (query or '').strip()
    base = ServiceCatalog.query.filter_by(is_active=True)
    if q:
        like = f'%{q}%'
        base = base.filter(db.or_(ServiceCatalog.code.ilike(like),
                                  ServiceCatalog.name.ilike(like),
                                  ServiceCatalog.category.ilike(like)))
    rows = base.order_by(ServiceCatalog.category, ServiceCatalog.name).limit(max(1, min(limit, 100))).all()
    return [{
        'id': row.id,
        'code': row.code,
        'name': row.name,
        'category': row.category,
        'unit_price': float(row.unit_price or 0),
    } for row in rows]
