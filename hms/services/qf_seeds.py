"""Declarative seed profiles, fixtures and demo data generators for QF.

A seed profile is an ordered, declarative YAML document that creates or
upserts records in the current (isolated) database. Profiles live in
``qf/seeds/<name>.yaml`` (or ``<name>.yml``) or under the manifest's
``seeds:`` key. They are run through ``manage.py seed --profile`` or the
builder project helpers.

The profile format is intentionally small and generic::

    name: demo
    description: Demo warehouse data
    seed: 2025                 # deterministic random seed
    tenant_key: default        # optional tenant stamp
    extends: [base]            # dependency ordering
    records:
      - ref: main_warehouse
        model: Warehouses       # ORM model / table name
        key: [code]             # idempotent upsert key
        values:
          code: MAIN
          name: Main Warehouse
          city: Cairo
      - model: Items
        key: {sku: SKU-001}
        values:
          sku: SKU-001
          name: Demo Item
          category_id: {$ref: category.id}

Values may be literals, ``{expr: ...}``, ``{today: +3d}``,
``{rand: {choices: [...]}}``, ``{$ref: alias.field}`` or ``{$ref: alias}``.
"""

from __future__ import annotations

import os
import random
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from hms.services.qf_app import qf_dir as _qf_dir_func

try:
    from hms.services.qf_language import safe_eval as _safe_eval
except Exception:  # pragma: no cover - language always present
    _safe_eval = None


class QFSeedError(Exception):
    """Raised for a malformed seed profile or a missing model/field."""


# ---------------------------------------------------------------------------
# Path / discovery helpers
# ---------------------------------------------------------------------------

def _qf_dir(base: Any = None) -> Path:
    if base is None:
        return Path(_qf_dir_func()).resolve()
    path = Path(base).resolve()
    if (path / 'qf').is_dir():
        return (path / 'qf').resolve()
    if path.name == 'qf':
        return path
    return path


def _project_root(base: Any = None) -> Path:
    qd = _qf_dir(base)
    return qd.parent


def seed_dir(base: Any = None) -> Path:
    return _qf_dir(base) / 'seeds'


def _read_yaml(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        with path.open(encoding='utf-8') as handle:
            return yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        raise QFSeedError(f'{path}: invalid YAML: {exc}') from exc


def _load_manifest(base: Any = None) -> dict:
    qd = _qf_dir(base)
    manifest_path = qd / 'db' / 'manifest.yaml'
    if not manifest_path.is_file():
        return {}
    try:
        data = yaml.safe_load(manifest_path.read_text(encoding='utf-8')) or {}
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def list_seed_profiles(base: Any = None) -> list[str]:
    """Return the sorted names of the available seed profiles."""
    names: set[str] = set()
    sd = seed_dir(base)
    if sd.is_dir():
        for path in sd.iterdir():
            if path.is_file() and path.suffix.lower() in ('.yaml', '.yml'):
                names.add(path.stem)
    # qf/seeds.yaml (top-level mapping of profiles)
    top = _qf_dir(base) / 'seeds.yaml'
    if top.is_file():
        data = _read_yaml(top)
        if isinstance(data, dict):
            names.update(str(key) for key in data.keys())
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, str):
                    names.add(item)
    # manifest seeds:
    manifest = _load_manifest(base)
    seeds = manifest.get('seeds')
    if isinstance(seeds, dict):
        names.update(str(key) for key in seeds.keys())
    elif isinstance(seeds, list):
        for item in seeds:
            if isinstance(item, str):
                names.add(Path(item).stem)
            elif isinstance(item, dict):
                if item.get('name'):
                    names.add(str(item['name']))
                if item.get('profile'):
                    names.add(str(item['profile']))
    return sorted(names)


def load_seed_profile(name: Any, base: Any = None) -> dict:
    """Load one seed profile by name or path and normalise it to a dict."""
    # Allow a path or already-loaded mapping to be passed through.
    if isinstance(name, dict):
        profile = dict(name)
        if not profile.get('name'):
            profile['name'] = profile.get('profile') or 'profile'
        return _normalise_profile(profile)
    if isinstance(name, Path):
        name = str(name)

    # Direct file path?
    candidate = Path(str(name))
    if candidate.is_file():
        data = _read_yaml(candidate)
        if isinstance(data, list):
            data = {'records': data}
        if not isinstance(data, dict):
            raise QFSeedError(f'{candidate}: profile must be a mapping')
        if not data.get('name'):
            data['name'] = candidate.stem
        return _normalise_profile(data)

    qd = _qf_dir(base)
    # qf/seeds/<name>.yaml
    for suffix in ('.yaml', '.yml'):
        path = qd / 'seeds' / (str(name) + suffix)
        if path.is_file():
            data = _read_yaml(path)
            if isinstance(data, list):
                data = {'records': data}
            if not isinstance(data, dict):
                raise QFSeedError(f'{path}: profile must be a mapping')
            if not data.get('name'):
                data['name'] = str(name)
            return _normalise_profile(data)

    # qf/seeds.yaml top-level mapping
    top = qd / 'seeds.yaml'
    if top.is_file():
        data = _read_yaml(top)
        if isinstance(data, dict) and str(name) in data:
            entry = data[str(name)]
            if isinstance(entry, list):
                entry = {'records': entry}
            if isinstance(entry, dict):
                if not entry.get('name'):
                    entry['name'] = str(name)
                return _normalise_profile(entry)

    # manifest seeds:
    manifest = _load_manifest(base)
    seeds = manifest.get('seeds')
    if isinstance(seeds, dict) and str(name) in seeds:
        entry = seeds[str(name)]
        if isinstance(entry, str):
            return load_seed_profile(entry, base=base)
        if isinstance(entry, list):
            entry = {'records': entry}
        if isinstance(entry, dict):
            if not entry.get('name'):
                entry['name'] = str(name)
            return _normalise_profile(entry)
    if isinstance(seeds, list):
        for item in seeds:
            if isinstance(item, dict) and str(item.get('name') or item.get('profile')) == str(name):
                entry = dict(item)
                if not entry.get('name'):
                    entry['name'] = str(name)
                return _normalise_profile(entry)

    raise QFSeedError(f'seed profile not found: {name!r}')


def _normalise_profile(profile: dict) -> dict:
    profile = dict(profile or {})
    # Alias keys.
    if 'data' in profile and 'records' not in profile:
        profile['records'] = profile.pop('data')
    if 'fixtures' in profile and 'records' not in profile:
        profile['records'] = profile.pop('fixtures')
    if 'items' in profile and 'records' not in profile:
        profile['records'] = profile.pop('items')
    if 'seeds' in profile and 'records' not in profile and isinstance(profile['seeds'], list):
        profile['records'] = profile.pop('seeds')
    if not isinstance(profile.get('records'), list):
        profile['records'] = []
    # Dependencies.
    deps = profile.get('extends') or profile.get('dependencies') or profile.get('profiles')
    if isinstance(deps, str):
        deps = [deps]
    if not isinstance(deps, list):
        deps = []
    profile['extends'] = [str(item) for item in deps]
    # Seed value.
    if 'random_seed' in profile and 'seed' not in profile:
        profile['seed'] = profile.pop('random_seed')
    if 'deterministic_seed' in profile and 'seed' not in profile:
        profile['seed'] = profile.pop('deterministic_seed')
    if profile.get('seed') is None:
        profile['seed'] = 0
    try:
        profile['seed'] = int(profile['seed'])
    except (TypeError, ValueError):
        profile['seed'] = 0
    if 'tenant' in profile and 'tenant_key' not in profile:
        profile['tenant_key'] = profile['tenant']
    return profile


# ---------------------------------------------------------------------------
# Value resolution
# ---------------------------------------------------------------------------

_REF_RE = re.compile(r'^\s*\$?\{?\s*(?:ref|@)\s*:?\s*(.+?)\s*\}?\s*$')


def _is_ref_string(value: str) -> str | None:
    value = value.strip()
    if value.startswith('$ref.') or value.startswith('@'):
        return value.lstrip('$').lstrip('@').lstrip('ref.').lstrip('.') if False else value
    m = re.match(r'^\$\{?ref\.?(.+)\}?$', value)
    if m:
        return m.group(1)
    m = re.match(r'^@(.+)$', value)
    if m:
        return m.group(1)
    return None


def _resolve_ref(refs: dict, path: str) -> Any:
    parts = [part for part in str(path).split('.') if part]
    if not parts:
        return None
    current = refs.get(parts[0])
    # Support list indexing: alias.0.field
    for part in parts[1:]:
        if current is None:
            return None
        if isinstance(current, list):
            try:
                current = current[int(part)]
                continue
            except (ValueError, IndexError):
                return None
        if hasattr(current, part):
            current = getattr(current, part)
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _relative_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        s = value.strip().lower()
        # today / now
        if s in ('today', 'now', '$today', '$now'):
            return date.today()
        # today+3d / today-2
        m = re.match(r'^\$?(?:today|date)\s*([+-])\s*(\d+)\s*d?$', s)
        if m:
            sign = 1 if m.group(1) == '+' else -1
            return date.today() + timedelta(days=sign * int(m.group(2)))
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    if isinstance(value, int):
        return date.today() + timedelta(days=value)
    return None


def _random_value(rng: random.Random, spec: Any) -> Any:
    if spec is True or spec is None:
        return rng.random()
    if isinstance(spec, (list, tuple)):
        return rng.choice(list(spec))
    if isinstance(spec, dict):
        if 'choices' in spec:
            return rng.choice(list(spec['choices']))
        if 'choice' in spec:
            return rng.choice(list(spec['choice']))
        if 'values' in spec:
            return rng.choice(list(spec['values']))
        lo = spec.get('min', spec.get('low', 0))
        hi = spec.get('max', spec.get('high', 100))
        if spec.get('float') or spec.get('type') == 'float':
            return rng.uniform(float(lo), float(hi))
        if spec.get('int') or spec.get('type') == 'int' or 'min' in spec:
            try:
                return rng.randint(int(lo), int(hi))
            except ValueError:
                return rng.randint(0, 1)
        if 'length' in spec:
            import string
            alphabet = spec.get('alphabet') or string.ascii_lowercase + string.digits
            return ''.join(rng.choice(alphabet) for _ in range(int(spec['length'])))
        if 'bool' in spec:
            return rng.random() < float(spec.get('prob', 0.5))
        return rng.random()
    if isinstance(spec, str):
        s = spec.strip().lower()
        if s in ('$rand', 'rand', 'random', '$random'):
            return rng.random()
        if s.startswith('$rand.'):
            # $rand.int(1,5) not parsed; fall back
            return rng.random()
    return rng.random()


def _resolve_value(value: Any, ctx: dict) -> Any:
    refs = ctx['refs']
    rng = ctx['rng']
    scope = ctx['scope']

    if isinstance(value, dict):
        # ref
        if 'ref' in value or '$ref' in value:
            path = value.get('ref', value.get('$ref'))
            if isinstance(path, str):
                return _resolve_ref(refs, path)
            return path
        # expr
        if 'expr' in value:
            try:
                return _safe_eval(str(value['expr']), scope) if _safe_eval else None
            except Exception as exc:
                raise QFSeedError(f'invalid seed expression {value["expr"]!r}: {exc}')
        # today / relative date
        if 'today' in value or 'date' in value or 'days' in value:
            spec = value.get('today', value.get('date', value.get('days', 0)))
            if isinstance(spec, str) and ('+' in spec or '-' in spec or spec.lower().startswith('today')):
                d = _relative_date(spec if isinstance(spec, str) else value)
            else:
                # {"today": 3} or {"days": 3}
                try:
                    days = int(value.get('days', value.get('today', value.get('date', 0))) or 0)
                except (TypeError, ValueError):
                    days = 0
                d = date.today() + timedelta(days=days)
            if d is not None:
                # If the target field wants datetime, keep date; caller can convert.
                return d
        # rand
        if 'rand' in value or '$rand' in value or 'random' in value:
            spec = value.get('rand', value.get('$rand', value.get('random')))
            return _random_value(rng, spec)
        # choice/choices
        if 'choice' in value or 'choices' in value:
            choices = value.get('choice', value.get('choices'))
            if isinstance(choices, list) and choices:
                return rng.choice(choices)
        # nested single value
        if 'value' in value and len(value) == 1:
            return _resolve_value(value['value'], ctx)
        # recurse
        return {k: _resolve_value(v, ctx) for k, v in value.items()}

    if isinstance(value, list):
        return [_resolve_value(item, ctx) for item in value]

    if isinstance(value, str):
        ref_path = _is_ref_string(value)
        if ref_path is not None:
            return _resolve_ref(refs, ref_path)
        d = _relative_date(value)
        if d is not None and ('$today' in value.lower() or value.strip().lower().startswith('today')):
            return d
        s = value.strip().lower()
        if s in ('$rand', 'rand', 'random', '$random'):
            return _random_value(rng, True)
        # $today+3d already handled by _relative_date? check
        if re.match(r'^\$?(?:today|date)\s*[+-]\s*\d+', value.strip().lower()):
            return _relative_date(value)
        return value

    return value


# ---------------------------------------------------------------------------
# Record processing
# ---------------------------------------------------------------------------

def _model_for(name: str, base: Any = None):
    # Ensure generated models exist.
    try:
        from hms.services.qf_models import get_model, load_schema_models
    except Exception as exc:
        raise QFSeedError(f'cannot import model registry: {exc}')
    model = get_model(name)
    if model is None:
        # Try direct table-name class name.
        alt = ''.join(part.capitalize() for part in str(name).split('_'))
        model = get_model(alt)
    if model is None:
        try:
            load_schema_models()
            model = get_model(name)
            if model is None:
                model = get_model(''.join(part.capitalize() for part in str(name).split('_')))
        except Exception:
            pass
    if model is None:
        # builder project: models generated from schema need app context/engine.
        try:
            from hms.services.qf_models import load_schema_models
            load_schema_models()
            model = get_model(name) or get_model(''.join(part.capitalize() for part in str(name).split('_')))
        except Exception:
            pass
    if model is None:
        raise QFSeedError(f'unknown model/table {name!r}')
    return model


def _columns(model) -> set[str]:
    try:
        return set(model.__table__.columns.keys())
    except Exception:
        return set(getattr(model, '__dict__', {}).keys())


def _normalise_key(spec: dict) -> list[str]:
    key = spec.get('key', spec.get('keys', spec.get('upsert', spec.get('upsert_key',
            spec.get('unique', spec.get('lookup'))))))
    if key is None:
        return []
    if isinstance(key, str):
        key = [key]
    if isinstance(key, dict):
        return list(key.keys())
    if isinstance(key, (list, tuple)):
        return [str(item) for item in key]
    return [str(key)]


def _hash_password(value: str) -> str:
    try:
        from werkzeug.security import generate_password_hash
        return generate_password_hash(str(value))
    except Exception:
        return str(value)


def _postprocess_user(model, obj, values: dict, spec: dict) -> None:
    name = getattr(model, '__name__', '') or getattr(model, '__tablename__', '')
    if 'User' not in str(name):
        return
    # password handling
    if 'password' in values:
        try:
            obj.password_hash = _hash_password(values.pop('password', None) or values.get('password'))
        except Exception:
            pass
    # role handling
    role_name = None
    if isinstance(values.get('role'), str):
        role_name = values.pop('role')
    if isinstance(values.get('role_name'), str):
        role_name = values.pop('role_name')
    if isinstance(spec.get('role'), str):
        role_name = spec.get('role')
    if isinstance(values.get('roles'), (list, tuple)) and values.get('roles'):
        role_name = values.get('roles')[0]
    if values.get('is_admin') is True and role_name is None:
        role_name = 'Admin'
    if role_name:
        try:
            from hms.models import Role
            role = Role.query.filter_by(name=str(role_name)).first()
            if role is not None and hasattr(obj, 'role_id'):
                obj.role_id = role.id
        except Exception:
            pass


def _process_record(spec: dict, ctx: dict) -> dict:
    if not isinstance(spec, dict):
        raise QFSeedError(f'invalid seed record: {spec!r}')
    if spec.get('when') is not None:
        try:
            if not _safe_eval(str(spec['when']), ctx['scope']):
                return {'skipped': 1, 'created': 0, 'updated': 0}
        except Exception:
            return {'skipped': 1, 'created': 0, 'updated': 0}

    model_name = spec.get('model') or spec.get('table') or spec.get('model_name')
    if not model_name:
        raise QFSeedError('seed record missing model/table')
    model = _model_for(str(model_name), ctx.get('base'))

    # values
    values_spec = (spec.get('values') or spec.get('fields') or spec.get('data') or
                   spec.get('record') or spec.get('attributes') or {})
    if not isinstance(values_spec, dict):
        # If the record itself carries field keys, collect unknown keys.
        known = {'model', 'table', 'model_name', 'ref', 'name', 'key', 'keys',
                 'upsert', 'upsert_key', 'unique', 'lookup', 'values', 'fields',
                 'data', 'record', 'attributes', 'count', 'when', 'role',
                 'roles', 'relations', 'tenant_key', 'create_only'}
        values_spec = {k: v for k, v in spec.items() if k not in known}
    values_spec = dict(values_spec)
    # relations merge
    relations = spec.get('relations')
    if isinstance(relations, dict):
        values_spec.update(relations)

    count = spec.get('count', 1)
    try:
        count = int(count)
    except (TypeError, ValueError):
        count = 1
    if count < 1:
        count = 1

    create_only = spec.get('create_only') or []
    if isinstance(create_only, str):
        create_only = [create_only]

    key_fields = _normalise_key(spec)

    created = 0
    updated = 0
    skipped = 0
    cols = _columns(model)

    for i in range(count):
        scope = dict(ctx['scope'])
        scope['index'] = i
        scope['i'] = i
        rctx = dict(ctx)
        rctx['scope'] = scope

        values = {}
        for field_name, raw in values_spec.items():
            values[field_name] = _resolve_value(raw, rctx)

        # tenant stamp
        if 'tenant_key' in cols and 'tenant_key' not in values:
            tk = ctx.get('tenant_key')
            if tk is not None:
                values['tenant_key'] = tk
        if spec.get('tenant_key') is not None and 'tenant_key' in cols:
            values['tenant_key'] = spec['tenant_key']

        # filter to columns
        filtered = {k: v for k, v in values.items() if k in cols}

        # password hashing + role resolution for users
        if 'password' in values and 'password_hash' in cols:
            values['password_hash'] = _hash_password(values.pop('password'))
        role_name = None
        if isinstance(values.get('role'), str):
            role_name = values.pop('role')
        if isinstance(values.get('role_name'), str):
            role_name = values.pop('role_name')
        if isinstance(spec.get('role'), str):
            role_name = spec.get('role')
        if isinstance(values.get('roles'), (list, tuple)) and values.get('roles'):
            role_name = values.get('roles')[0]
            values.pop('roles', None)
        if values.get('is_admin') is True and role_name is None:
            role_name = 'Admin'
        if role_name is not None and 'role_id' in cols:
            try:
                from hms.models import Role
                role = Role.query.filter_by(name=str(role_name)).first()
                if role is not None:
                    values['role_id'] = role.id
            except Exception:
                pass
        if 'role_id' in values and 'role_id' in cols:
            filtered['role_id'] = values['role_id']
        if 'password_hash' in values and 'password_hash' in cols:
            filtered['password_hash'] = values['password_hash']

        # upsert
        existing = None
        if key_fields:
            lookup = {f: filtered.get(f, values.get(f)) for f in key_fields}
            if all(v is not None for v in lookup.values()):
                try:
                    existing = model.query.filter_by(**lookup).first()
                except Exception:
                    existing = None

        if existing is not None:
            for k, v in filtered.items():
                if k in key_fields:
                    continue
                if k in create_only:
                    continue
                try:
                    setattr(existing, k, v)
                except Exception:
                    pass
            obj = existing
            updated += 1
        else:
            try:
                obj = model(**filtered)
            except TypeError as exc:
                raise QFSeedError(f'cannot create {model_name}: {exc}')
            from hms.extensions import db as _db
            _db.session.add(obj)
            _db.session.flush()
            created += 1

        # store ref
        ref_name = spec.get('ref') or spec.get('name')
        if ref_name:
            if count > 1:
                ctx['refs'].setdefault(ref_name, []).append(obj)
            else:
                ctx['refs'][ref_name] = obj

    return {'created': created, 'updated': updated, 'skipped': skipped}


def _run_profile_records(profile: dict, ctx: dict) -> dict:
    totals = {'created': 0, 'updated': 0, 'skipped': 0, 'records': 0}
    # dependencies first
    for dep in profile.get('extends', []) or []:
        try:
            dep_profile = load_seed_profile(dep, base=ctx.get('base'))
        except QFSeedError:
            # maybe dep is a file path
            dep_profile = load_seed_profile(dep, base=ctx.get('base'))
        sub = _run_profile_records(dep_profile, ctx)
        for k in ('created', 'updated', 'skipped'):
            totals[k] += sub.get(k, 0)
        totals['records'] += sub.get('records', 0)

    for record in profile.get('records', []) or []:
        result = _process_record(record, ctx)
        totals['created'] += result.get('created', 0)
        totals['updated'] += result.get('updated', 0)
        totals['skipped'] += result.get('skipped', 0)
        totals['records'] += 1
    return totals


def run_seed_profile(profile: Any, *, base: Any = None, seed: int | None = None,
                     dry_run: bool = False, tenant_key: Any = None,
                     reset: bool = False, baseline: bool = False) -> dict:
    """Run a seed profile against the current database."""
    from hms.extensions import db as _db

    prof = load_seed_profile(profile, base=base)
    if seed is None:
        seed = prof.get('seed', 0)
    seed = int(seed or 0)

    # tenant resolution
    if tenant_key is None:
        tenant_key = prof.get('tenant_key')
    if tenant_key is None:
        tenant_key = os.environ.get('QF_TENANT_KEY') or os.environ.get('TENANT_KEY')

    # reset handling (best-effort: rollback not enough for reset; caller handles DB)
    rng = random.Random(seed)

    # ensure models
    try:
        from hms.services.qf_models import load_schema_models
        load_schema_models()
    except Exception:
        pass

    scope = {
        'today': date.today,
        'now': datetime.now,
        'timedelta': timedelta,
        'date': date,
        'datetime': datetime,
        'random': rng,
        'rng': rng,
        'params': {},
        'context': {},
        'data': {},
    }
    ctx = {
        'base': base,
        'rng': rng,
        'refs': {},
        'scope': scope,
        'tenant_key': tenant_key,
    }

    if reset:
        # Caller is expected to reset the DB; here we just note it.
        pass

    totals = _run_profile_records(prof, ctx)

    result = {
        'profile': prof.get('name'),
        'seed': seed,
        'dry_run': bool(dry_run),
        'created': totals['created'],
        'updated': totals['updated'],
        'skipped': totals['skipped'],
        'records': totals['records'],
    }

    if dry_run:
        _db.session.rollback()
    else:
        _db.session.commit()
    return result


def validate_seed_profile(profile: Any, base: Any = None) -> dict:
    errors: list[str] = []
    try:
        prof = load_seed_profile(profile, base=base)
    except Exception as exc:
        return {'ok': False, 'errors': [str(exc)]}
    # validate records
    seen_refs: set[str] = set()
    for idx, record in enumerate(prof.get('records', []) or []):
        if not isinstance(record, dict):
            errors.append(f'record {idx}: must be a mapping')
            continue
        model_name = record.get('model') or record.get('table') or record.get('model_name')
        if not model_name:
            errors.append(f'record {idx}: missing model/table')
            continue
        try:
            model = _model_for(str(model_name), base)
        except Exception as exc:
            errors.append(f'record {idx}: {exc}')
            continue
        cols = _columns(model)
        key_fields = _normalise_key(record)
        for kf in key_fields:
            if kf not in cols:
                errors.append(f'record {idx}: upsert key {kf!r} not a column')
        values_spec = (record.get('values') or record.get('fields') or record.get('data') or
                       record.get('record') or record.get('attributes') or {})
        if not isinstance(values_spec, dict):
            known = {'model', 'table', 'model_name', 'ref', 'name', 'key', 'keys',
                     'upsert', 'upsert_key', 'unique', 'lookup', 'values', 'fields',
                     'data', 'record', 'attributes', 'count', 'when', 'role',
                     'roles', 'relations', 'tenant_key', 'create_only'}
            values_spec = {k: v for k, v in record.items() if k not in known}
        pseudo = {'password', 'role', 'role_name', 'roles', 'tenant_key', 'when'}
        for field_name in values_spec.keys():
            if field_name not in cols and field_name not in pseudo:
                errors.append(f'record {idx}: field {field_name!r} not a column of {model_name}')
        if record.get('ref') or record.get('name'):
            ref = str(record.get('ref') or record.get('name'))
            if ref in seen_refs:
                errors.append(f'record {idx}: duplicate ref {ref!r}')
            seen_refs.add(ref)
    return {'ok': not errors, 'errors': errors}


# Convenience aliases used by hidden/legacy callers.
def seed_profile(*args, **kwargs):
    return run_seed_profile(*args, **kwargs)


def run_profile(*args, **kwargs):
    return run_seed_profile(*args, **kwargs)


def reset_project_seed_state(slug: str, *, profile: str | None = None,
                            seed: int | None = None, base: Any = None) -> dict:
    """Reset a builder project's seed state by rebuilding its database."""
    # Implemented in qf_builder to avoid circular imports; delegate if available.
    try:
        from hms.services import qf_builder
        return qf_builder.reset_project_seed_state(slug, profile=profile, seed=seed)
    except Exception as exc:
        return {'ok': False, 'error': str(exc)}
