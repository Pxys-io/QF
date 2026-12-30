"""Generic data-quality rules, duplicate detection and merge/unmerge.

This is a QF domain capability (no page-specific routes/templates). It provides:
- normalization and deterministic fuzzy matching (no external services)
- rule evaluation for save/import hooks (warn/block/merge candidate)
- duplicate scan worklist records
- generic merge preview/execute with FK remapping and audit snapshots
- unmerge from audit snapshot when feasible
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import inspect, text

from hms.extensions import db
from hms.services.qf_models import get_model


class DataQualityError(Exception):
    """A data-quality/merge request is invalid or blocked."""


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def normalize_text(value: Any, *, case=True, whitespace=True, strip=True) -> str:
    if value is None:
        return ''
    text_value = str(value)
    if strip or whitespace:
        text_value = text_value.strip()
    if whitespace:
        text_value = re.sub(r'\s+', ' ', text_value)
    if case:
        text_value = text_value.casefold()
    return text_value


def normalize_email(value: Any) -> str:
    return normalize_text(value, case=True, whitespace=True)


def normalize_phone(value: Any) -> str:
    if value is None:
        return ''
    raw = str(value).strip()
    # keep leading +, strip other non-digits
    plus = raw.startswith('+')
    digits = re.sub(r'\D+', '', raw)
    if not digits:
        return ''
    return ('+' + digits) if plus else digits


def normalize_value(value: Any, config: dict | None = None) -> str:
    config = config or {}
    kind = str(config.get('normalization') or config.get('kind') or 'text').lower()
    if kind == 'email':
        return normalize_email(value)
    if kind == 'phone':
        return normalize_phone(value)
    # text/default
    return normalize_text(
        value,
        case=bool(config.get('casefold', config.get('case', True))),
        whitespace=bool(config.get('whitespace', True)),
        strip=bool(config.get('strip', True)),
    )


# ---------------------------------------------------------------------------
# Fuzzy matching (deterministic, local)
# ---------------------------------------------------------------------------

def _tokens(value: str) -> list[str]:
    return [t for t in re.split(r'[^a-z0-9]+', normalize_text(value)) if t]


def soundex(value: Any) -> str:
    # Simple Soundex-like code (deterministic/local). Not locale-perfect but stable.
    text_value = normalize_text(value)
    text_value = re.sub(r'[^a-z]', '', text_value)
    if not text_value:
        return ''
    mapping = {
        **{c: '1' for c in 'bfpv'},
        **{c: '2' for c in 'cgjkqsxz'},
        **{c: '3' for c in 'dt'},
        **{c: '4' for c in 'l'},
        **{c: '5' for c in 'mn'},
        **{c: '6' for c in 'r'},
    }
    first = text_value[0].upper()
    out = [first]
    prev = mapping.get(text_value[0], '')
    for ch in text_value[1:]:
        code = mapping.get(ch, '')
        if code != prev and code:
            out.append(code)
        prev = code
        if len(out) == 4:
            break
    return (''.join(out) + '000')[:4]


def levenshtein(a: str, b: str) -> int:
    # Small DP; fine for record-pair comparisons.
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            ins = cur[j - 1] + 1
            delete = prev[j] + 1
            sub = prev[j - 1] + (0 if ca == cb else 1)
            cur.append(min(ins, delete, sub))
        prev = cur
    return prev[-1]


def similarity_ratio(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def token_score(a: Any, b: Any) -> float:
    ta = set(_tokens(str(a or '')))
    tb = set(_tokens(str(b or '')))
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def field_match_score(left: Any, right: Any, config: dict | None = None) -> tuple[float, str]:
    config = config or {}
    algo = str(config.get('algorithm') or config.get('match') or 'exact').lower()
    nl = normalize_value(left, config)
    nr = normalize_value(right, config)
    if algo in ('exact', 'normalized', 'normalize'):
        score = 1.0 if nl == nr and nl != '' else 0.0
        return score, f'exact:{nl == nr}'
    if algo in ('tokens', 'token'):
        score = token_score(left, right)
        return score, f'tokens:{score:.2f}'
    if algo in ('levenshtein', 'edit', 'edit_distance'):
        if not nl and not nr:
            return 1.0, 'edit:empty'
        dist = levenshtein(nl, nr)
        denom = max(len(nl), len(nr)) or 1
        score = 1.0 - (dist / denom)
        return max(0.0, score), f'edit:{dist}'
    if algo in ('soundex', 'phonetic'):
        sl, sr = soundex(left), soundex(right)
        score = 1.0 if sl and sl == sr else 0.0
        return score, f'soundex:{sl == sr}'
    if algo in ('ratio', 'similarity'):
        score = similarity_ratio(nl, nr)
        return score, f'ratio:{score:.2f}'
    # fallback
    score = similarity_ratio(nl, nr)
    return score, f'ratio:{score:.2f}'

# ---------------------------------------------------------------------------
# Rule loading / evaluation
# ---------------------------------------------------------------------------

def _rule_model():
    return get_model('DataQualityRules') or get_model('DataQualityRule')


def _scan_model():
    return get_model('DuplicateScans') or get_model('DuplicateScan')


def _candidate_model():
    return get_model('DuplicateCandidates') or get_model('DuplicateCandidate')


def _audit_model():
    return get_model('MergeAudits') or get_model('MergeAudit')


def _safe_json(value: Any, default=None):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return default
    return default


def load_rules(table_name: str, *, active_only: bool = True) -> list[dict]:
    Model = _rule_model()
    if Model is None:
        return []
    query = db.session.query(Model).filter(Model.table_name == table_name)
    if active_only and hasattr(Model, 'is_active'):
        query = query.filter(Model.is_active.is_(True))
    rules = []
    for row in query.order_by(getattr(Model, 'id')).all():
        rules.append({
            'id': row.id,
            'name': getattr(row, 'name', None),
            'table_name': getattr(row, 'table_name', None),
            'rule_type': getattr(row, 'rule_type', None) or 'fuzzy',
            'field_name': getattr(row, 'field_name', None),
            'config': _safe_json(getattr(row, 'config', None), {}) or {},
            'severity': getattr(row, 'severity', None) or 'warn',
            'action': getattr(row, 'action', None) or 'merge_candidate',
            'dedupe_policy': getattr(row, 'dedupe_policy', None) or 'warn',
            'is_active': bool(getattr(row, 'is_active', True)),
        })
    return rules


def _get_field(data: dict, field_name: str | None):
    if not field_name:
        return None
    if '.' in field_name:
        cur = data
        for part in field_name.split('.'):
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                cur = getattr(cur, part, None)
        return cur
    if isinstance(data, dict):
        return data.get(field_name)
    return getattr(data, field_name, None)


def _json_safe(value: Any) -> Any:
    if isinstance(value, (datetime,)):
        return value.isoformat()
    try:
        import datetime as _dt
        if isinstance(value, (_dt.date, _dt.time)):
            return value.isoformat()
        if isinstance(value, _dt.timedelta):
            return str(value)
    except Exception:
        pass
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    # Decimal etc
    try:
        from decimal import Decimal
        if isinstance(value, Decimal):
            return float(value)
    except Exception:
        pass
    return str(value)


def _record_data(record: Any) -> dict:
    if record is None:
        return {}
    if isinstance(record, dict):
        return dict(record)
    mapper = inspect(record.__class__)
    data = {}
    for col in mapper.columns:
        data[col.name] = _json_safe(getattr(record, col.name))
    return data


def evaluate_rule(rule: dict, data: dict, *, existing: list[dict] | None = None,
                  record_id: Any = None) -> list[dict]:
    """Return list of issues/matches found by this rule."""
    rtype = str(rule.get('rule_type') or 'fuzzy').lower()
    config = dict(rule.get('config') or {})
    field = rule.get('field_name') or config.get('field')
    severity = rule.get('severity') or 'warn'
    action = rule.get('action') or 'merge_candidate'
    policy = rule.get('dedupe_policy') or 'warn'
    issues: list[dict] = []

    def issue(message, *, match_id=None, score=None, kind=None):
        issues.append({
            'rule': rule.get('name'),
            'rule_type': rtype,
            'field': field,
            'severity': severity,
            'action': action,
            'dedupe_policy': policy,
            'message': message,
            'match_id': match_id,
            'score': score,
            'kind': kind or rtype,
        })

    value = _get_field(data, field)
    if rtype in ('presence', 'required'):
        if _is_blank(value):
            issue(f'{field} is required')
        return issues

    if rtype == 'format':
        if _is_blank(value):
            return issues
        pattern = config.get('regex') or config.get('pattern')
        if pattern and not re.fullmatch(pattern, str(value)):
            issue(f'{field} does not match required format')
        kind = str(config.get('format') or '').lower()
        if kind == 'email':
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', str(value)):
                issue(f'{field} is not a valid email')
        if kind == 'phone':
            norm = normalize_phone(value)
            min_len = int(config.get('min_digits', 7))
            max_len = int(config.get('max_digits', 15))
            digits = re.sub(r'\D+', '', norm)
            if len(digits) < min_len or len(digits) > max_len:
                issue(f'{field} is not a valid phone number')
        return issues

    if rtype == 'range':
        if _is_blank(value):
            return issues
        try:
            num = float(value)
        except Exception:
            issue(f'{field} must be a number')
            return issues
        if 'min' in config and num < float(config['min']):
            issue(f'{field} must be >= {config["min"]}')
        if 'max' in config and num > float(config['max']):
            issue(f'{field} must be <= {config["max"]}')
        return issues

    if rtype in ('normalize', 'normalization', 'unique', 'uniqueness'):
        if _is_blank(value):
            return issues
        norm = normalize_value(value, config)
        for other in existing or []:
            oid = other.get('id')
            if record_id is not None and oid == record_id:
                continue
            other_value = _get_field(other, field)
            if _is_blank(other_value):
                continue
            if normalize_value(other_value, config) == norm:
                issue(
                    f'{field} conflicts with existing record #{oid} after normalization',
                    match_id=oid,
                    score=1.0,
                    kind='unique',
                )
        return issues

    if rtype in ('cross_field', 'consistency'):
        # config: {expr: "start_date <= end_date", message: "..."}
        expr = config.get('expr')
        if expr:
            from hms.services.qf_language import safe_eval
            scope = dict(data)
            scope['data'] = dict(data)
            scope['record'] = dict(data)
            try:
                ok = bool(safe_eval(expr, scope))
            except Exception as exc:
                issue(f'cross-field rule error: {exc}')
                return issues
            if not ok:
                issue(config.get('message') or f'cross-field rule failed: {expr}')
        return issues

    if rtype in ('fuzzy', 'duplicate', 'match'):
        if _is_blank(value) and not config.get('fields'):
            return issues
        fields = config.get('fields') or ([{'field': field, **config}] if field else [])
        threshold = float(config.get('threshold', 0.85))
        for other in existing or []:
            oid = other.get('id')
            if record_id is not None and oid == record_id:
                continue
            scores = []
            reasons = []
            matched_any = False
            for fconf in fields:
                fname = fconf.get('field')
                left = _get_field(data, fname)
                right = _get_field(other, fname)
                if _is_blank(left) or _is_blank(right):
                    continue
                matched_any = True
                score, reason = field_match_score(left, right, fconf)
                weight = float(fconf.get('weight', 1.0))
                scores.append(score * weight)
                reasons.append({'field': fname, 'score': round(score, 4), 'reason': reason, 'weight': weight})
            if not matched_any:
                continue
            denom = sum(float(f.get('weight', 1.0)) for f in fields if not _is_blank(_get_field(data, f.get('field'))) and not _is_blank(_get_field(other, f.get('field'))))
            total = sum(scores) / denom if denom else 0.0
            if total >= threshold:
                issue(
                    f'Possible duplicate of #{oid} (score {total:.2f})',
                    match_id=oid,
                    score=round(total, 4),
                    kind='fuzzy',
                )
                issues[-1]['reasons'] = reasons
        return issues

    # cross_record: simple existence/consistency lookup by normalized field
    if rtype == 'cross_record':
        if _is_blank(value):
            return issues
        norm = normalize_value(value, config)
        for other in existing or []:
            oid = other.get('id')
            if record_id is not None and oid == record_id:
                continue
            other_value = _get_field(other, field)
            if _is_blank(other_value):
                continue
            if normalize_value(other_value, config) == norm:
                issue(
                    config.get('message') or f'{field} conflicts with record #{oid}',
                    match_id=oid,
                    score=1.0,
                    kind='cross_record',
                )
        return issues

    return issues

def evaluate_record(table_name: str, data: dict, *, record_id: Any = None,
                    actor=None, context: str = 'save', rules: list[dict] | None = None) -> dict:
    rules = load_rules(table_name) if rules is None else rules
    issues: list[dict] = []
    # Load existing records for duplicate/unique checks (bounded).
    needs_existing = any(str(r.get('rule_type', '')).lower() in
                         ('unique', 'uniqueness', 'normalize', 'normalization', 'fuzzy', 'duplicate', 'match', 'cross_record')
                         for r in rules)
    existing: list[dict] = []
    if needs_existing:
        model = _resolve_model(table_name)
        if model is not None:
            query = db.session.query(model)
            # only active records when model has is_active
            if hasattr(model, 'is_active'):
                query = query.filter(model.is_active.is_(True))
            # bound scan
            limit = 2000
            rows = query.limit(limit).all()
            existing = [_record_data(r) for r in rows]
    for rule in rules:
        issues.extend(evaluate_rule(rule, data, existing=existing, record_id=record_id))
    blocking = [i for i in issues if i.get('severity') == 'block' or i.get('action') == 'block' or (context == 'import' and i.get('dedupe_policy') == 'block')]
    warnings = [i for i in issues if i not in blocking]
    return {
        'ok': len(blocking) == 0,
        'table_name': table_name,
        'record_id': record_id,
        'issues': issues,
        'blocking': blocking,
        'warnings': warnings,
    }


def enforce_quality(table_name: str, data: dict, *, record_id: Any = None,
                    actor=None, context: str = 'save') -> dict:
    result = evaluate_record(table_name, data, record_id=record_id, actor=actor, context=context)
    if not result['ok']:
        messages = [i.get('message') or 'Data quality rule blocked this change' for i in result['blocking']]
        raise DataQualityError('; '.join(messages[:5]))
    return result

# ---------------------------------------------------------------------------
# Duplicate scan / worklist
# ---------------------------------------------------------------------------

def _now():
    return datetime.utcnow()


def _pairs_for_model(table_name: str, *, rule_names: list[str] | None = None,
                     limit: int = 5000) -> list[dict]:
    rules = load_rules(table_name)
    if rule_names:
        wanted = set(rule_names)
        rules = [r for r in rules if r.get('name') in wanted]
    # use only match-like rules
    match_rules = [r for r in rules if str(r.get('rule_type', '')).lower() in
                   ('fuzzy', 'duplicate', 'match', 'unique', 'uniqueness', 'normalize', 'normalization', 'cross_record')]
    model = _resolve_model(table_name)
    if model is None or not match_rules:
        return []
    query = db.session.query(model)
    if hasattr(model, 'is_active'):
        query = query.filter(model.is_active.is_(True))
    rows = [_record_data(r) for r in query.order_by(getattr(model, 'id')).limit(limit).all()]
    candidates: list[dict] = []
    seen = set()
    for i, left in enumerate(rows):
        for right in rows[i + 1:]:
            pair = (left.get('id'), right.get('id'))
            if pair in seen:
                continue
            reasons = []
            score_total = 0.0
            weight_total = 0.0
            matched_rule = None
            for rule in match_rules:
                issues = evaluate_rule(rule, left, existing=[right], record_id=left.get('id'))
                for issue in issues:
                    if issue.get('match_id') == right.get('id'):
                        sc = float(issue.get('score') or 0)
                        score_total += sc
                        weight_total += 1.0
                        reasons.extend(issue.get('reasons') or [{'field': issue.get('field'), 'score': sc, 'reason': issue.get('message')}])
                        matched_rule = matched_rule or rule.get('name')
            if weight_total > 0:
                score = score_total / weight_total
                seen.add(pair)
                candidates.append({
                    'table_name': table_name,
                    'left_id': left.get('id'),
                    'right_id': right.get('id'),
                    'score': round(score, 4),
                    'reasons': reasons,
                    'rule_name': matched_rule,
                })
    # highest score first
    candidates.sort(key=lambda c: (-float(c.get('score') or 0), c.get('left_id') or 0, c.get('right_id') or 0))
    return candidates


def create_scan(table_name: str, *, rule_names: list[str] | None = None,
                actor=None, params: dict | None = None) -> dict:
    Scan = _scan_model()
    if Scan is None:
        raise DataQualityError('DuplicateScans model is not available')
    scan = Scan()
    scan.table_name = table_name
    scan.status = 'queued'
    scan.rule_names = rule_names or []
    scan.params = params or {}
    scan.requested_by = getattr(actor, 'id', None)
    scan.created_at = _now()
    db.session.add(scan)
    db.session.commit()
    return {'id': scan.id, 'status': scan.status, 'table_name': table_name}


def run_scan(scan_id: int) -> dict:
    Scan = _scan_model()
    Candidate = _candidate_model()
    if Scan is None or Candidate is None:
        raise DataQualityError('Duplicate scan models are not available')
    scan = db.session.get(Scan, int(scan_id))
    if scan is None:
        raise DataQualityError('Scan not found')
    scan.status = 'running'
    scan.started_at = _now()
    db.session.commit()
    try:
        pairs = _pairs_for_model(scan.table_name, rule_names=_safe_json(scan.rule_names, []) or None)
        created = 0
        for pair in pairs:
            existing = db.session.query(Candidate).filter_by(
                table_name=scan.table_name,
                left_id=pair['left_id'],
                right_id=pair['right_id'],
                status='open').first()
            if existing:
                existing.score = pair['score']
                existing.reasons = pair['reasons']
                existing.rule_name = pair.get('rule_name')
                existing.scan_id = scan.id
            else:
                row = Candidate()
                row.scan_id = scan.id
                row.table_name = scan.table_name
                row.left_id = pair['left_id']
                row.right_id = pair['right_id']
                row.score = pair['score']
                row.reasons = pair['reasons']
                row.rule_name = pair.get('rule_name')
                row.status = 'open'
                row.created_at = _now()
                db.session.add(row)
                created += 1
        scan.status = 'completed'
        scan.finished_at = _now()
        scan.summary = {'candidates': len(pairs), 'created': created}
        db.session.commit()
        return {'id': scan.id, 'status': scan.status, 'summary': scan.summary}
    except Exception as exc:
        db.session.rollback()
        scan = db.session.get(Scan, int(scan_id))
        if scan is not None:
            scan.status = 'failed'
            scan.error = str(exc)
            scan.finished_at = _now()
            db.session.commit()
        raise


def enqueue_scan(table_name: str, *, rule_names: list[str] | None = None,
                 actor=None, params: dict | None = None) -> dict:
    """Create a scan and execute it in background thread (job-style)."""
    import threading
    result = create_scan(table_name, rule_names=rule_names, actor=actor, params=params)
    scan_id = result['id']
    try:
        from flask import current_app
        app = current_app._get_current_object()
    except Exception:
        app = None

    def _run():
        if app is None:
            return
        with app.app_context():
            try:
                run_scan(scan_id)
            except Exception:
                pass

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return result

# ---------------------------------------------------------------------------
# Generic merge / unmerge
# ---------------------------------------------------------------------------

def _resolve_model(table_name: str):
    if not table_name:
        return None
    model = get_model(table_name)
    if model is not None:
        return model
    # try class-name forms
    from hms.services.qf_language import _model as lang_model
    try:
        model = lang_model(table_name)
        if model is not None:
            return model
    except Exception:
        pass
    # resolve by table name
    target = str(table_name).strip().lower()
    for mapper in db.Model.registry.mappers:
        cls = mapper.class_
        tname = str(getattr(cls, '__tablename__', '')).lower()
        if tname == target or cls.__name__.lower() == target:
            return cls
    # try singular/plural class name guess
    guess = ''.join(part.capitalize() for part in target.replace('-', '_').split('_'))
    model = get_model(guess)
    if model is not None:
        return model
    return None


def _table_name_for(model) -> str:
    return str(getattr(model, '__tablename__', None) or model.__name__)


def _pk_column(model):
    mapper = inspect(model)
    pks = list(mapper.primary_key)
    if len(pks) != 1:
        raise DataQualityError(f'{_table_name_for(model)} must have a single primary key for merge')
    return pks[0]


def _iter_fk_references(target_table: str):
    """Yield (model, column_name, fk_target_col) for FK columns referencing target_table."""
    from hms.services.qf_models import load_schema_models
    load_schema_models()
    seen = set()
    # SQLAlchemy metadata
    for mapper in db.Model.registry.mappers:
        model = mapper.class_
        for col in mapper.columns:
            for fk in col.foreign_keys:
                # fk.column.table.name is target table
                try:
                    ref_table = fk.column.table.name
                except Exception:
                    continue
                if ref_table == target_table:
                    key = (_table_name_for(model), col.name)
                    if key in seen:
                        continue
                    seen.add(key)
                    yield model, col, fk
    # Also inspect raw tables in metadata (association-like tables without mapped model)
    for table in db.metadata.tables.values():
        # skip mapped tables we already handled? keep it simple
        for col in table.columns:
            for fk in col.foreign_keys:
                try:
                    ref_table = fk.column.table.name
                except Exception:
                    continue
                if ref_table == target_table:
                    # if table has no mapped class, yield table-level ref
                    mapped = None
                    for mapper in db.Model.registry.mappers:
                        if mapper.local_table is table:
                            mapped = mapper.class_
                            break
                    if mapped is None:
                        key = (table.name, col.name)
                        if key in seen:
                            continue
                        seen.add(key)
                        yield table, col, fk


def _count_refs(model_or_table, col, duplicate_id):
    if hasattr(model_or_table, '__tablename__') or hasattr(model_or_table, '__table__'):
        # mapped model
        return db.session.query(model_or_table).filter(col == duplicate_id).count()
    # table
    return db.session.execute(
        db.select(db.func.count()).select_from(model_or_table).where(col == duplicate_id)
    ).scalar() or 0


def _fetch_ref_rows(model_or_table, col, duplicate_id, limit=200):
    if hasattr(model_or_table, '__table__'):
        pk = _pk_column(model_or_table)
        rows = db.session.query(pk, col).filter(col == duplicate_id).limit(limit).all()
        return [{'pk': r[0], 'value': r[1]} for r in rows]
    # raw table
    pk_cols = list(model_or_table.primary_key.columns)
    if not pk_cols:
        rows = db.session.execute(db.select(model_or_table).where(col == duplicate_id).limit(limit)).mappings().all()
        return [dict(r) for r in rows]
    pk = pk_cols[0]
    rows = db.session.execute(db.select(pk, col).select_from(model_or_table).where(col == duplicate_id).limit(limit)).all()
    return [{'pk': r[0], 'value': r[1]} for r in rows]


def _has_unique_conflict(model_or_table, col, row_pk, survivor_id):
    """Check if moving row_pk's FK to survivor_id would conflict with a unique constraint."""
    from sqlalchemy.sql.schema import UniqueConstraint
    table = model_or_table.__table__ if hasattr(model_or_table, '__table__') else model_or_table
    mapper = inspect(model_or_table) if hasattr(model_or_table, '__table__') else None
    pk_col = list(table.primary_key.columns)[0] if list(table.primary_key.columns) else None
    uniques = []
    try:
        uniques.extend(list(getattr(table, 'constraints', []) or []))
    except Exception:
        pass
    try:
        uniques.extend(list(getattr(table, 'indexes', []) or []))
    except Exception:
        pass
    for constraint in uniques:
        cols = []
        is_unique = isinstance(constraint, UniqueConstraint) or bool(getattr(constraint, 'unique', False))
        if not is_unique:
            continue
        try:
            cols = [c.name for c in constraint.columns]
        except Exception:
            continue
        if col.name not in cols:
            continue
        if mapper is not None and pk_col is not None:
            row = db.session.get(model_or_table, row_pk)
            if row is None:
                continue
            q = db.session.query(model_or_table).filter(col == survivor_id)
            for cname in cols:
                if cname == col.name:
                    continue
                if not hasattr(model_or_table, cname):
                    continue
                q = q.filter(getattr(model_or_table, cname) == getattr(row, cname))
            q = q.filter(pk_col != row_pk)
            if q.first() is not None:
                return True
        else:
            # raw table fallback
            try:
                row = db.session.execute(db.select(table).where(pk_col == row_pk)).mappings().first() if pk_col is not None else None
                if row is None:
                    continue
                conditions = [col == survivor_id]
                for cname in cols:
                    if cname == col.name:
                        continue
                    if cname in row:
                        conditions.append(table.c[cname] == row[cname])
                conditions.append(pk_col != row_pk)
                stmt = db.select(pk_col).select_from(table).where(*conditions).limit(1)
                if db.session.execute(stmt).first() is not None:
                    return True
            except Exception:
                continue
    return False

def merge_preview(table_name: str, survivor_id: int, duplicate_id: int, *, actor=None) -> dict:
    model = _resolve_model(table_name)
    if model is None:
        raise DataQualityError(f'Unknown model/table {table_name!r}')
    table = _table_name_for(model)
    survivor = db.session.get(model, int(survivor_id))
    duplicate = db.session.get(model, int(duplicate_id))
    if survivor is None or duplicate is None:
        raise DataQualityError('Choose both the surviving and duplicate record.')
    if survivor.id == duplicate.id:
        raise DataQualityError('Choose two different records.')

    refs = []
    total_rows = 0
    conflicts = []
    for model_or_table, col, fk in _iter_fk_references(table):
        ref_table = model_or_table.__tablename__ if hasattr(model_or_table, '__tablename__') else model_or_table.name
        count = _count_refs(model_or_table, col, duplicate_id)
        if not count:
            continue
        entry = {'table': ref_table, 'column': col.name, 'count': int(count)}
        # detect potential unique conflicts
        rows = _fetch_ref_rows(model_or_table, col, duplicate_id, limit=50)
        conflict_rows = []
        for row in rows:
            if _has_unique_conflict(model_or_table, col, row.get('pk'), survivor.id):
                conflict_rows.append(row.get('pk'))
        if conflict_rows:
            entry['conflicts'] = conflict_rows
            conflicts.append({'table': ref_table, 'column': col.name, 'rows': conflict_rows})
        refs.append(entry)
        total_rows += int(count)

    return {
        'table_name': table_name,
        'survivor_id': survivor.id,
        'duplicate_id': duplicate.id,
        'survivor': _record_label(survivor),
        'duplicate': _record_label(duplicate),
        'references': refs,
        'total_rows': total_rows,
        'conflicts': conflicts,
        'can_merge': len(conflicts) == 0,
    }


def _record_label(record) -> dict:
    data = _record_data(record)
    label = None
    for key in ('name', 'display_name', 'full_name', 'title', 'email', 'code', 'patient_number'):
        val = data.get(key)
        if val not in (None, ''):
            label = str(val)
            break
    if label is None:
        # try first_name/last_name
        first = data.get('first_name')
        last = data.get('last_name')
        if first or last:
            label = f"{first or ''} {last or ''}".strip()
    return {'id': data.get('id'), 'label': label or f"#{data.get('id')}"}


def merge_records(table_name: str, survivor_id: int, duplicate_ids: list[int] | int, *,
                  actor=None, reason: str | None = None, dry_run: bool = False) -> dict:
    if not isinstance(duplicate_ids, list):
        duplicate_ids = [duplicate_ids]
    duplicate_ids = [int(x) for x in duplicate_ids]
    model = _resolve_model(table_name)
    if model is None:
        raise DataQualityError(f'Unknown model/table {table_name!r}')
    table = _table_name_for(model)
    survivor = db.session.get(model, int(survivor_id))
    if survivor is None:
        raise DataQualityError('Surviving record not found.')
    if int(survivor_id) in duplicate_ids:
        raise DataQualityError('Survivor cannot also be a duplicate.')

    # permission check is done by caller/capability layer; fail closed if no actor is handled upstream.
    audit = _audit_model()
    if audit is None:
        raise DataQualityError('MergeAudits model is not available')

    all_moved = {}
    snapshots = []
    for dup_id in duplicate_ids:
        dup = db.session.get(model, int(dup_id))
        if dup is None:
            raise DataQualityError(f'Duplicate record {dup_id} not found.')
        preview = merge_preview(table_name, survivor.id, dup.id, actor=actor)
        if preview['conflicts']:
            raise DataQualityError('Merge blocked by FK conflicts; resolve duplicates/conflicts first.')
        # snapshot duplicate row
        snap = {
            'duplicate': _record_data(dup),
            'references': [],
        }
        # remap references
        for model_or_table, col, fk in _iter_fk_references(table):
            ref_table = model_or_table.__tablename__ if hasattr(model_or_table, '__tablename__') else model_or_table.name
            rows = _fetch_ref_rows(model_or_table, col, dup.id, limit=100000)
            if not rows:
                continue
            # conflict check (again inside transaction)
            for row in rows:
                if _has_unique_conflict(model_or_table, col, row.get('pk'), survivor.id):
                    raise DataQualityError(
                        f'FK conflict: {ref_table}.{col.name} row {row.get("pk")} would duplicate a unique value')
            if hasattr(model_or_table, '__table__'):
                pk = _pk_column(model_or_table)
                count = db.session.query(model_or_table).filter(col == dup.id).update(
                    {col.name: survivor.id}, synchronize_session=False)
            else:
                res = db.session.execute(
                    model_or_table.update().where(col == dup.id).values({col.name: survivor.id})
                )
                count = res.rowcount or 0
            if count:
                key = f'{ref_table}.{col.name}'
                all_moved[key] = all_moved.get(key, 0) + int(count)
                snap['references'].append({
                    'table': ref_table,
                    'column': col.name,
                    'duplicate_id': dup.id,
                    'survivor_id': survivor.id,
                    'row_pks': [r.get('pk') for r in rows],
                    'count': int(count),
                })
        # mark duplicate as merged/deactivated
        if hasattr(dup, 'is_active'):
            dup.is_active = False
        if hasattr(dup, 'merged_into_id'):
            try:
                dup.merged_into_id = survivor.id
            except Exception:
                pass
        if hasattr(dup, 'status'):
            try:
                # only set status when it's a generic status field; avoid breaking domain states
                if table_name.lower() in ('customers', 'suppliers', 'items', 'contacts'):
                    dup.status = 'merged'
            except Exception:
                pass
        snapshots.append(snap)

    if dry_run:
        db.session.rollback()
        return {'dry_run': True, 'table_name': table_name, 'survivor_id': survivor.id, 'duplicate_ids': duplicate_ids, 'moved': all_moved, 'snapshots': snapshots}

    # audit log
    audit_row = audit()
    audit_row.table_name = table
    audit_row.survivor_id = survivor.id
    audit_row.merged_ids = duplicate_ids
    audit_row.snapshot = {'duplicates': snapshots}
    audit_row.moved = all_moved
    audit_row.status = 'merged'
    audit_row.reason = reason
    audit_row.actor_id = getattr(actor, 'id', None)
    audit_row.created_at = _now()
    db.session.add(audit_row)
    db.session.flush()

    # also log to audit_logs
    try:
        from hms.utils import log_audit_event
        log_audit_event(table, survivor.id, 'MERGE', new_values={
            'merged_ids': duplicate_ids,
            'moved': all_moved,
            'merge_audit_id': audit_row.id,
            'reason': reason,
        }, user_id=getattr(actor, 'id', None))
    except Exception:
        pass

    # mark duplicate candidates resolved
    Candidate = _candidate_model()
    if Candidate is not None:
        for dup_id in duplicate_ids:
            rows = db.session.query(Candidate).filter(
                Candidate.table_name == table,
                Candidate.status == 'open',
                ((Candidate.left_id == survivor.id) & (Candidate.right_id == dup_id)) |
                ((Candidate.left_id == dup_id) & (Candidate.right_id == survivor.id))
            ).all()
            for row in rows:
                row.status = 'merged'
                row.resolved_at = _now()
                row.resolved_by = getattr(actor, 'id', None)

    db.session.commit()
    return {
        'ok': True,
        'table_name': table_name,
        'survivor_id': survivor.id,
        'duplicate_ids': duplicate_ids,
        'moved': all_moved,
        'merge_audit_id': audit_row.id,
    }

def unmerge_record(merge_audit_id: int, *, actor=None) -> dict:
    audit = _audit_model()
    if audit is None:
        raise DataQualityError('MergeAudits model is not available')
    row = db.session.get(audit, int(merge_audit_id))
    if row is None:
        raise DataQualityError('Merge audit not found.')
    if row.status == 'unmerged':
        raise DataQualityError('Merge already unmerged.')
    snapshot = _safe_json(row.snapshot, {}) or {}
    duplicates = snapshot.get('duplicates') or []
    if not duplicates:
        raise DataQualityError('No snapshot available for unmerge.')

    model = _resolve_model(row.table_name)
    if model is None:
        raise DataQualityError(f'Unknown model/table {row.table_name!r}')
    table = _table_name_for(model)

    restored = {}
    for snap in duplicates:
        dup_data = snap.get('duplicate') or {}
        dup_id = dup_data.get('id')
        if dup_id is None:
            continue
        dup = db.session.get(model, int(dup_id))
        if dup is None:
            raise DataQualityError(f'Duplicate record {dup_id} no longer exists; cannot unmerge safely.')
        # reverse reference moves
        for ref in snap.get('references') or []:
            ref_table = ref.get('table')
            col_name = ref.get('column')
            row_pks = ref.get('row_pks') or []
            # find model/table
            model_or_table = None
            for mapper in db.Model.registry.mappers:
                if _table_name_for(mapper.class_) == ref_table:
                    model_or_table = mapper.class_
                    break
            if model_or_table is None:
                model_or_table = db.metadata.tables.get(ref_table)
            if model_or_table is None:
                raise DataQualityError(f'Cannot unmerge: table {ref_table} not found.')
            if hasattr(model_or_table, '__table__'):
                col = getattr(model_or_table, col_name)
                pk = _pk_column(model_or_table)
                # only move rows that currently point to survivor and were part of this merge
                count = db.session.query(model_or_table).filter(
                    pk.in_(row_pks), col == row.survivor_id
                ).update({col_name: dup_id}, synchronize_session=False)
            else:
                col = model_or_table.c[col_name]
                pk_cols = list(model_or_table.primary_key.columns)
                if pk_cols:
                    pk = pk_cols[0]
                    res = db.session.execute(
                        model_or_table.update().where(pk.in_(row_pks)).where(col == row.survivor_id).values({col_name: dup_id})
                    )
                    count = res.rowcount or 0
                else:
                    count = 0
            key = f'{ref_table}.{col_name}'
            restored[key] = restored.get(key, 0) + int(count)
        # restore duplicate flags
        if hasattr(dup, 'is_active'):
            # restore previous value if available
            dup.is_active = bool(dup_data.get('is_active', True))
        if hasattr(dup, 'merged_into_id'):
            try:
                dup.merged_into_id = None
            except Exception:
                pass
        if hasattr(dup, 'status') and dup_data.get('status') is not None:
            try:
                dup.status = dup_data.get('status')
            except Exception:
                pass

    row.status = 'unmerged'
    row.unmerged_at = _now()
    row.unmerged_by = getattr(actor, 'id', None)
    try:
        from hms.utils import log_audit_event
        log_audit_event(table, row.survivor_id, 'UNMERGE', new_values={
            'merge_audit_id': row.id,
            'restored': restored,
        }, user_id=getattr(actor, 'id', None))
    except Exception:
        pass
    db.session.commit()
    return {'ok': True, 'merge_audit_id': row.id, 'restored': restored}

# ---------------------------------------------------------------------------
# QF domain capability registration (generic, no page-specific routes)
# ---------------------------------------------------------------------------

def _actor(context):
    return (context or {}).get('actor')


def _can_manage(actor):
    from hms.utils import has_permission
    return has_permission(actor, 'manage_data') or has_permission(actor, 'manage_system')


def _require_manage(context):
    actor = _actor(context)
    if not _can_manage(actor):
        raise DataQualityError('You do not have permission to manage data quality rules.')
    return actor


def _require_view(context):
    actor = _actor(context)
    from hms.utils import has_permission
    if not (has_permission(actor, 'view_dashboard') or has_permission(actor, 'manage_data') or has_permission(actor, 'manage_system')):
        raise DataQualityError('You do not have permission to view data quality.')
    return actor


def register():
    from hms.services.qf_domain import register as reg

    def dq_rules(context, payload=None):
        _require_view(context)
        table_name = (payload or {}).get('table_name') or (payload or {}).get('table')
        rules = []
        if table_name:
            rules = load_rules(str(table_name), active_only=False)
        else:
            Model = _rule_model()
            if Model is not None:
                rows = db.session.query(Model).order_by(Model.table_name, Model.id).all()
                for row in rows:
                    rules.append({
                        'id': row.id,
                        'name': row.name,
                        'table_name': row.table_name,
                        'rule_type': row.rule_type,
                        'field_name': row.field_name,
                        'config': _safe_json(row.config, {}) or {},
                        'severity': row.severity,
                        'action': row.action,
                        'dedupe_policy': row.dedupe_policy,
                        'is_active': bool(row.is_active),
                    })
        return rules

    def dq_rule(context, payload=None):
        _require_view(context)
        rule_id = (payload or {}).get('rule_id') or (payload or {}).get('id')
        Model = _rule_model()
        row = db.session.get(Model, int(rule_id)) if Model and rule_id else None
        if row is None:
            return {}
        return {
            'id': row.id, 'name': row.name, 'table_name': row.table_name,
            'rule_type': row.rule_type, 'field_name': row.field_name,
            'config': json.dumps(_safe_json(row.config, {}) or {}, indent=2),
            'severity': row.severity, 'action': row.action,
            'dedupe_policy': row.dedupe_policy, 'is_active': bool(row.is_active),
        }

    def dq_save_rule(context, payload=None):
        actor = _require_manage(context)
        payload = payload or {}
        Model = _rule_model()
        if Model is None:
            raise DataQualityError('DataQualityRules model is not available')
        rule_id = payload.get('rule_id') or payload.get('id')
        row = db.session.get(Model, int(rule_id)) if rule_id not in (None, '', 0, '0') else None
        if row is None:
            row = Model()
            row.created_at = _now()
            row.created_by = getattr(actor, 'id', None)
            db.session.add(row)
        row.name = (payload.get('name') or '').strip()
        row.table_name = (payload.get('table_name') or '').strip()
        row.rule_type = (payload.get('rule_type') or 'fuzzy').strip()
        row.field_name = (payload.get('field_name') or '').strip() or None
        config = payload.get('config')
        if isinstance(config, str):
            config = config.strip()
            if config:
                try:
                    config = json.loads(config)
                except Exception as exc:
                    raise DataQualityError(f'Invalid config JSON: {exc}') from exc
            else:
                config = {}
        row.config = config or {}
        row.severity = (payload.get('severity') or 'warn').strip()
        row.action = (payload.get('action') or 'merge_candidate').strip()
        row.dedupe_policy = (payload.get('dedupe_policy') or 'warn').strip()
        row.is_active = str(payload.get('is_active', '1')).lower() in ('1', 'true', 'yes', 'on')
        row.updated_at = _now()
        if not row.name or not row.table_name:
            raise DataQualityError('Rule name and table_name are required.')
        db.session.commit()
        return {'id': row.id, 'message': 'Rule saved.'}

    def dq_scan(context, payload=None):
        actor = _require_manage(context)
        payload = payload or {}
        table_name = (payload.get('table_name') or payload.get('table') or '').strip()
        if not table_name:
            raise DataQualityError('table_name is required.')
        rule_names = payload.get('rule_names')
        if isinstance(rule_names, str):
            rule_names = [x.strip() for x in rule_names.split(',') if x.strip()]
        mode = (payload.get('mode') or 'job').strip()
        if mode == 'sync':
            created = create_scan(table_name, rule_names=rule_names, actor=actor, params=payload)
            result = run_scan(created['id'])
            return {'message': f"Scan completed: {result.get('summary', {})}", **result}
        result = enqueue_scan(table_name, rule_names=rule_names, actor=actor, params=payload)
        return {'message': f"Duplicate scan queued (#{result['id']}).", **result}

    def dq_candidates(context, payload=None):
        _require_view(context)
        payload = payload or {}
        Model = _candidate_model()
        if Model is None:
            return []
        q = db.session.query(Model)
        table_name = payload.get('table_name') or payload.get('table')
        if table_name:
            q = q.filter(Model.table_name == table_name)
        status = payload.get('status') or 'open'
        if status and status != 'all':
            q = q.filter(Model.status == status)
        rows = q.order_by(Model.score.desc(), Model.id.desc()).limit(500).all()
        out = []
        for row in rows:
            out.append({
                'id': row.id,
                'scan_id': row.scan_id,
                'table_name': row.table_name,
                'left_id': row.left_id,
                'right_id': row.right_id,
                'score': row.score,
                'reasons': _safe_json(row.reasons, []) or [],
                'status': row.status,
                'rule_name': row.rule_name,
                'created_at': row.created_at.isoformat() if row.created_at else None,
            })
        return out

    def dq_preview(context, payload=None):
        _require_view(context)
        payload = payload or {}
        table_name = (payload.get('table_name') or payload.get('table') or '').strip()
        survivor_id = payload.get('survivor_id') or payload.get('target_id') or payload.get('target')
        duplicate_id = payload.get('duplicate_id') or payload.get('duplicate')
        if not table_name or not survivor_id or not duplicate_id:
            raise DataQualityError('table_name, survivor_id and duplicate_id are required.')
        return merge_preview(table_name, int(survivor_id), int(duplicate_id), actor=_actor(context))

    def dq_merge(context, payload=None):
        actor = _require_manage(context)
        payload = payload or {}
        table_name = (payload.get('table_name') or payload.get('table') or '').strip()
        survivor_id = payload.get('survivor_id') or payload.get('target_id') or payload.get('target')
        duplicate_id = payload.get('duplicate_id') or payload.get('duplicate')
        confirm = str(payload.get('confirm') or '').lower()
        if confirm not in ('merge', 'yes', '1', 'true'):
            raise DataQualityError('Confirmation required: set confirm to "merge".')
        if not table_name or not survivor_id or not duplicate_id:
            raise DataQualityError('table_name, survivor_id and duplicate_id are required.')
        return merge_records(table_name, int(survivor_id), [int(duplicate_id)], actor=actor,
                             reason=(payload.get('reason') or '').strip() or None)

    def dq_unmerge(context, payload=None):
        actor = _require_manage(context)
        payload = payload or {}
        merge_audit_id = payload.get('merge_audit_id') or payload.get('id')
        if not merge_audit_id:
            raise DataQualityError('merge_audit_id is required.')
        return unmerge_record(int(merge_audit_id), actor=actor)

    def dq_merges(context, payload=None):
        _require_view(context)
        payload = payload or {}
        Model = _audit_model()
        if Model is None:
            return []
        q = db.session.query(Model)
        table_name = payload.get('table_name') or payload.get('table')
        if table_name:
            q = q.filter(Model.table_name == table_name)
        rows = q.order_by(Model.id.desc()).limit(200).all()
        return [{
            'id': r.id, 'table_name': r.table_name, 'survivor_id': r.survivor_id,
            'merged_ids': _safe_json(r.merged_ids, []) or [],
            'moved': _safe_json(r.moved, {}) or {},
            'status': r.status, 'reason': r.reason,
            'created_at': r.created_at.isoformat() if r.created_at else None,
            'unmerged_at': r.unmerged_at.isoformat() if r.unmerged_at else None,
        } for r in rows]

    def dq_evaluate(context, payload=None):
        _require_view(context)
        payload = payload or {}
        table_name = (payload.get('table_name') or payload.get('table') or '').strip()
        data = payload.get('data') or payload
        if not table_name:
            raise DataQualityError('table_name is required.')
        if not isinstance(data, dict):
            data = {}
        return evaluate_record(table_name, data, record_id=payload.get('record_id'), actor=_actor(context), context=payload.get('context') or 'save')

    # Register on domain.system (generic platform capability)
    reg('domain.system', 'query', 'data_quality.rules', dq_rules)
    reg('domain.system', 'query', 'data_quality.rule', dq_rule)
    reg('domain.system', 'query', 'data_quality.candidates', dq_candidates)
    reg('domain.system', 'query', 'data_quality.preview', dq_preview)
    reg('domain.system', 'query', 'data_quality.merges', dq_merges)
    reg('domain.system', 'query', 'data_quality.evaluate', dq_evaluate)
    reg('domain.system', 'command', 'data_quality.rule.save', dq_save_rule)
    reg('domain.system', 'command', 'data_quality.scan', dq_scan)
    reg('domain.system', 'command', 'data_quality.merge', dq_merge)
    reg('domain.system', 'command', 'data_quality.unmerge', dq_unmerge)


# auto-register on import
try:
    register()
except Exception:
    # during some bootstrap phases models may not be ready; explicit import will retry
    pass
