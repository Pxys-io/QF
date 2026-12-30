"""Generic data quality, duplicate detection and merge/unmerge (issue #59)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

DB_PATH = Path('/tmp/qf-data-quality.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB_PATH) + suffix).unlink(missing_ok=True)

os.environ['DATABASE_URL'] = f'sqlite:///{DB_PATH}'
os.environ['QF_AUTO_MIGRATE'] = '0'

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import manage  # noqa: E402
manage.init_db(reset=True)

from app import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.services.qf_data_quality import (  # noqa: E402
    DataQualityError,
    evaluate_record,
    field_match_score,
    load_rules,
    merge_preview,
    merge_records,
    normalize_email,
    normalize_phone,
    normalize_value,
    run_scan,
    soundex,
    unmerge_record,
)

app = create_app()


def _make_actor(perms=('*',)):
    class Role:
        name = 'Admin'
    class Actor:
        id = 1
        role = Role()
        permissions = perms
        is_active = True
    return Actor()


def _seed_patient(**kw):
    Patient = get_model('Patient')
    n = kw.pop('n', 1)
    defaults = dict(
        patient_number=f'P-{n:04d}',
        medical_record_number=f'MR-{n:04d}',
        first_name='Jane',
        last_name='Doe',
        date_of_birth=__import__('datetime').date(1990,1,1),
        gender='female',
        phone='+1 (555) 000-0001',
        email='Jane.Doe@Example.com',
        is_active=True,
    )
    defaults.update(kw)
    p = Patient(**defaults)
    db.session.add(p)
    db.session.flush()
    return p


def _seed_rule(**kw):
    Rule = get_model('DataQualityRules') or get_model('DataQualityRule')
    defaults = dict(
        name='rule',
        table_name='patients',
        rule_type='fuzzy',
        field_name='email',
        config={},
        severity='warn',
        action='merge_candidate',
        dedupe_policy='warn',
        is_active=True,
    )
    defaults.update(kw)
    r = Rule(**defaults)
    db.session.add(r)
    db.session.flush()
    return r


with app.app_context():
    Patient = get_model('Patient')
    Appointment = get_model('Appointment')
    Encounter = get_model('Encounter')
    MergeAudit = get_model('MergeAudits') or get_model('MergeAudit')
    Candidate = get_model('DuplicateCandidates') or get_model('DuplicateCandidate')
    Scan = get_model('DuplicateScans') or get_model('DuplicateScan')

    # --- normalization / fuzzy primitives ----------------------------------
    assert normalize_value('  John   DOE ', {'normalization': 'text'}) == 'john doe'
    assert normalize_email('  Alice@EXAMPLE.com ') == 'alice@example.com'
    assert normalize_phone('+1 (555) 123-4567') == '+15551234567'
    assert normalize_phone('555.123.4567') == '5551234567'
    assert soundex('Robert') == soundex('Rupert')
    score, reason = field_match_score('jon smith', 'john smith', {'algorithm': 'ratio'})
    assert score > 0.8, (score, reason)
    score, reason = field_match_score('(555) 123-4567', '555.123.4567', {'algorithm': 'exact', 'normalization': 'phone'})
    assert score == 1.0, (score, reason)
    score, reason = field_match_score('+1 (555) 123-4567', '+1-555-123-4567', {'algorithm': 'exact', 'normalization': 'phone'})
    assert score == 1.0, (score, reason)
    score, reason = field_match_score('same@example.com', 'SAME@example.com', {'algorithm': 'exact', 'normalization': 'email'})
    assert score == 1.0
    print('OK normalization and fuzzy matching')

    # --- rule evaluation flags duplicates without false blocking ------------
    # clean records
    p1 = _seed_patient(n=1, first_name='Alice', last_name='Smith', email='alice@example.com', phone='+15550001')
    p2 = _seed_patient(n=2, first_name='Bob', last_name='Jones', email='bob@example.com', phone='+15550002')
    db.session.commit()

    _seed_rule(name='patient-email-unique', table_name='patients', rule_type='unique', field_name='email',
               config={'normalization': 'email'}, severity='warn', action='merge_candidate', dedupe_policy='warn')
    db.session.commit()

    ok = evaluate_record('patients', {'email': 'carol@example.com', 'first_name': 'Carol'}, context='save')
    assert ok['ok'] is True
    assert ok['blocking'] == []
    # conflicting email should flag as issue (warn, not block)
    dup = evaluate_record('patients', {'email': 'ALICE@example.com', 'first_name': 'Alicia'}, context='save')
    assert dup['ok'] is True  # warn does not block
    assert len(dup['issues']) >= 1
    assert any(i.get('match_id') == p1.id for i in dup['issues'])
    print('OK duplicate rule flags candidate without false blocking valid record')

    # blocking rule
    _seed_rule(name='patient-email-block', table_name='patients', rule_type='unique', field_name='email',
               config={'normalization': 'email'}, severity='block', action='block', dedupe_policy='block')
    db.session.commit()
    blocked = evaluate_record('patients', {'email': 'alice@example.com'}, context='import')
    assert blocked['ok'] is False
    assert blocked['blocking']
    print('OK blocking rule fails closed for configured policy')

    # --- fuzzy scan produces worklist candidates ---------------------------
    # add fuzzy rule
    db.session.query(get_model('DataQualityRules')).delete()
    db.session.commit()
    _seed_rule(name='patient-name-phone-fuzzy', table_name='patients', rule_type='fuzzy', field_name='first_name',
               config={'fields': [
                   {'field': 'first_name', 'algorithm': 'ratio', 'weight': 1},
                   {'field': 'last_name', 'algorithm': 'ratio', 'weight': 1},
                   {'field': 'phone', 'algorithm': 'exact', 'normalization': 'phone', 'weight': 2},
               ], 'threshold': 0.8}, severity='warn', action='merge_candidate')
    p3 = _seed_patient(n=3, first_name='Alice', last_name='Smith', email='alice2@example.com', phone='+1 555 0001')
    db.session.commit()

    scan = Scan(table_name='patients', status='queued', rule_names=['patient-name-phone-fuzzy'], created_at=db.func.now())
    db.session.add(scan)
    db.session.commit()
    result = run_scan(scan.id)
    assert result['status'] == 'completed'
    cands = db.session.query(Candidate).filter_by(table_name='patients', status='open').all()
    assert len(cands) >= 1
    match = [c for c in cands if {c.left_id, c.right_id} == {p1.id, p3.id}]
    assert match, [(c.left_id, c.right_id, c.score) for c in cands]
    assert match[0].score >= 0.8
    assert match[0].reasons
    print('OK duplicate scan creates worklist candidates with score/reasons')

    # --- merge preview/move counts + transactional merge -------------------
    # create related rows
    db.session.execute(db.text(
        "INSERT INTO encounters (encounter_number, patient_id, encounter_type, status) VALUES ('E-DQ-1', :pid, 'outpatient', 'active')"
    ), {'pid': p3.id})
    db.session.commit()
    enc_id = db.session.execute(db.text("SELECT id FROM encounters WHERE encounter_number='E-DQ-1'")).scalar()

    preview = merge_preview('patients', p1.id, p3.id)
    assert preview['survivor_id'] == p1.id
    assert preview['duplicate_id'] == p3.id
    assert preview['total_rows'] >= 1
    tables = {r['table']: r['count'] for r in preview['references']}
    assert tables.get('encounters', 0) >= 1
    assert preview['can_merge'] is True
    print('OK merge preview shows FK remap counts')

    actor = _make_actor()
    merged = merge_records('patients', p1.id, p3.id, actor=actor, reason='test merge')
    assert merged['ok'] is True
    assert merged['merge_audit_id']
    db.session.expire_all()
    assert db.session.get(Encounter, enc_id).patient_id == p1.id
    dup_patient = db.session.get(Patient, p3.id)
    assert dup_patient.is_active is False
    audit = db.session.get(MergeAudit, merged['merge_audit_id'])
    assert audit is not None
    assert audit.status == 'merged'
    assert audit.survivor_id == p1.id
    print('OK merge remaps FKs, deactivates duplicate, writes audit')

    # candidate resolved
    resolved = db.session.query(Candidate).filter_by(table_name='patients', left_id=min(p1.id,p3.id), right_id=max(p1.id,p3.id)).all()
    # may be stored either way
    resolved_any = db.session.query(Candidate).filter(Candidate.table_name=='patients', Candidate.status=='merged').all()
    assert resolved_any, 'candidate should be marked merged'
    print('OK merge marks candidate resolved')

    # --- unmerge restores snapshot ----------------------------------------
    unmerged = unmerge_record(merged['merge_audit_id'], actor=actor)
    assert unmerged['ok'] is True
    db.session.expire_all()
    assert db.session.get(Encounter, enc_id).patient_id == p3.id
    dup_patient = db.session.get(Patient, p3.id)
    assert dup_patient.is_active is True
    audit = db.session.get(MergeAudit, merged['merge_audit_id'])
    assert audit.status == 'unmerged'
    assert audit.unmerged_at is not None
    print('OK unmerge restores FKs and duplicate from audit snapshot')

    # --- permission guard (capability) ------------------------------------
    from hms.services.qf_data_quality import _require_manage
    try:
        _require_manage({'actor': None})
        raise AssertionError('expected permission error')
    except DataQualityError as e:
        assert 'permission' in str(e).lower()
    print('OK permission guard fails closed')

    # --- no duplicate FKs / conflict fails closed + rollback ---------------
    # create a table situation with unique conflict: two catalog items same (catalog_id,name) unique
    Catalog = get_model('Catalog')
    CatalogItem = get_model('CatalogItem')
    cat = Catalog(key='dq_test', name='DQ Test', is_active=True)
    db.session.add(cat)
    db.session.flush()
    a = CatalogItem(catalog_id=cat.id, name='Red', code='R', is_active=True)
    b = CatalogItem(catalog_id=cat.id, name='Blue', code='B', is_active=True)
    db.session.add_all([a, b])
    db.session.commit()

    # Create two items in same catalog that would conflict when merged? Actually unique is (catalog_id,name)
    # make duplicates with same name in different catalogs to be mergeable? easier construct: merge two catalogs where both have item named 'Red'
    cat2 = Catalog(key='dq_test2', name='DQ Test 2', is_active=True)
    db.session.add(cat2)
    db.session.flush()
    a2 = CatalogItem(catalog_id=cat2.id, name='Red', code='R2', is_active=True)
    db.session.add(a2)
    db.session.commit()

    preview_conflict = merge_preview('catalogs', cat.id, cat2.id)
    # merging cat2 into cat would move a2 (name Red, catalog_id cat2) to catalog_id cat.id
    # but cat already has Red -> unique conflict (catalog_id,name)
    assert preview_conflict['can_merge'] is False or any(c['table'] == 'catalog_items' for c in preview_conflict['conflicts']), preview_conflict
    print('OK merge preview detects unique FK conflict')

    # actual merge must fail closed and rollback
    before = db.session.query(CatalogItem).filter_by(catalog_id=cat2.id).count()
    try:
        merge_records('catalogs', cat.id, cat2.id, actor=actor, reason='should fail')
        raise AssertionError('expected conflict')
    except DataQualityError:
        db.session.rollback()
    db.session.expire_all()
    after = db.session.query(CatalogItem).filter_by(catalog_id=cat2.id).count()
    assert after == before
    cat2row = db.session.get(Catalog, cat2.id)
    assert cat2row is not None
    assert cat2row.is_active in (True, 1)
    print('OK merge conflict fails closed and transaction rolls back')

    # --- domain command wiring (QF capability) ----------------------------
    from hms.services.qf_domain import call as domain_call
    # use admin user for permissioned call
    User = get_model('User')
    admin = db.session.query(User).filter_by(username='admin').first()
    rules = domain_call('domain.system', 'query', 'data_quality.rules', {'actor': admin}, {'table_name': 'patients'})
    assert isinstance(rules, list)
    cands = domain_call('domain.system', 'query', 'data_quality.candidates', {'actor': admin}, {'table_name': 'patients'})
    assert isinstance(cands, list)
    print('OK domain.system data_quality queries are registered')

    print('DATA QUALITY PASSED')
