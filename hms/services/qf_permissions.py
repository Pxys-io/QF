"""Permission-aware Qrokflow definitions.

Qrokflow tabs and actions already have page-level permissions. This module adds
the missing granular layer: a field, column, filter, row action or command can
declare who may see or change it, and can vary its required/readonly/value/options
behaviour per permission.

All enforcement is server-side. A hidden or readonly control is never trusted
on submit; the action payload is re-checked against the same policy.

P1.28 extends this with composable record scopes, record ACL/sharing and
time-bounded permission delegation. The checks are generic and apply to
declarative queries/commands, page actions/exports, widgets and API reads.
"""
from __future__ import annotations

from datetime import datetime

from hms.utils import has_permission


def _names(spec):
    if not spec:
        return []
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, dict):
        if 'any' in spec:
            return _names(spec.get('any'))
        if 'all' in spec:
            return _names(spec.get('all'))
        return [key for key, value in spec.items() if value]
    return [name for name in spec if name]


def _now():
    return datetime.utcnow()


def _active_window(row, now=None):
    now = now or _now()
    starts = getattr(row, 'starts_at', None)
    ends = getattr(row, 'expires_at', None) or getattr(row, 'ends_at', None)
    if starts and starts > now:
        return False
    if ends and ends < now:
        return False
    return bool(getattr(row, 'is_active', True))


def _model(name):
    from hms.services.qf_models import get_model
    return get_model(name)


def _role_name(actor):
    role = getattr(actor, 'role', None)
    if role is None:
        return None
    if isinstance(role, str):
        return role
    return getattr(role, 'name', None)


def _actor_unit_ids(actor):
    """Return active org-unit ids for actor (including ancestors)."""
    if actor is None or not getattr(actor, 'id', None):
        return set()
    OrgMembership = _model('OrgMemberships')
    OrgUnit = _model('OrgUnits')
    if OrgMembership is None:
        return set()
    try:
        memberships = (OrgMembership.query
                       .filter_by(user_id=actor.id, is_active=True).all())
    except Exception:
        return set()
    now = _now()
    unit_ids = set()
    for membership in memberships:
        if not _active_window(membership, now):
            continue
        if membership.org_unit_id:
            unit_ids.add(int(membership.org_unit_id))
    if not unit_ids or OrgUnit is None:
        return unit_ids
    # include ancestors for hierarchical scope
    try:
        units = {u.id: u for u in OrgUnit.query.filter_by(is_active=True).all()}
    except Exception:
        return unit_ids
    expanded = set(unit_ids)
    for unit_id in list(unit_ids):
        current = units.get(unit_id)
        seen = set()
        while current and current.parent_id and current.parent_id not in seen:
            seen.add(current.parent_id)
            expanded.add(int(current.parent_id))
            current = units.get(current.parent_id)
    return expanded


def _actor_group_names(actor):
    """Group names from active org memberships of type group."""
    if actor is None or not getattr(actor, 'id', None):
        return set()
    OrgMembership = _model('OrgMemberships')
    OrgUnit = _model('OrgUnits')
    if OrgMembership is None or OrgUnit is None:
        return set()
    try:
        memberships = (OrgMembership.query
                       .filter_by(user_id=actor.id, is_active=True).all())
    except Exception:
        return set()
    now = _now()
    names = set()
    for m in memberships:
        if not _active_window(m, now):
            continue
        unit = None
        try:
            unit = _model('OrgUnits').query.get(m.org_unit_id)
        except Exception:
            unit = None
        if unit and getattr(unit, 'unit_type', None) == 'group' and unit.is_active:
            names.add(unit.name)
            if getattr(unit, 'code', None):
                names.add(unit.code)
    return names


def delegated_permissions(actor, table_name=None, record_id=None):
    """Active delegated permission names for actor."""
    if actor is None or not getattr(actor, 'id', None):
        return set()
    PermissionDelegation = _model('PermissionDelegations')
    if PermissionDelegation is None:
        return set()
    try:
        rows = (PermissionDelegation.query
                .filter_by(delegate_id=actor.id, is_active=True).all())
    except Exception:
        return set()
    now = _now()
    result = set()
    for row in rows:
        if not _active_window(row, now):
            continue
        scope = (row.scope_type or 'global').lower()
        if scope == 'global':
            result.add(row.permission)
        elif scope == 'table' and table_name and row.table_name == table_name:
            result.add(row.permission)
        elif scope == 'record' and table_name and row.table_name == table_name:
            if record_id is not None and str(row.record_id) == str(record_id):
                result.add(row.permission)
        else:
            # unknown scope types fail closed (no grant)
            continue
    return result


def has_effective_permission(actor, permission_name, table_name=None,
                             record_id=None, module_name=None):
    """Direct role permission OR active delegation."""
    if has_permission(actor, permission_name, table_name=table_name,
                      module_name=module_name):
        return True
    return permission_name in delegated_permissions(actor, table_name, record_id)


def permitted(actor, spec, mode: str = 'any', table_name=None,
              record_id=None) -> bool:
    """True when the actor satisfies a permission string/list/dict."""
    names = _names(spec)
    if not names:
        return True
    if not actor or not getattr(actor, 'role', None):
        return False
    if mode == 'all' or (isinstance(spec, dict) and spec.get('all')):
        return all(has_effective_permission(actor, name, table_name, record_id)
                   for name in names)
    return any(has_effective_permission(actor, name, table_name, record_id)
               for name in names)


def item_permitted(item: dict, actor) -> bool:
    """Page/tab/action permission check with any/all support."""
    if not item:
        return True
    if item.get('all_permissions'):
        return permitted(actor, item['all_permissions'], 'all')
    spec = item.get('permissions') or item.get('permission')
    return permitted(actor, spec)


def _fixed_value(spec, actor):
    if not spec:
        return None
    if isinstance(spec, dict):
        for name, value in spec.items():
            if permitted(actor, name):
                return value
        return None
    for entry in spec:
        if not isinstance(entry, dict):
            continue
        if permitted(actor, entry.get('permission') or entry.get('permissions')):
            return entry.get('value')
    return None


def _first_matching(mapping, actor):
    if not mapping:
        return None
    if isinstance(mapping, dict):
        for name, value in mapping.items():
            if permitted(actor, name):
                return value
        return None
    for entry in mapping:
        if not isinstance(entry, dict):
            continue
        if permitted(actor, entry.get('permission') or entry.get('permissions')):
            return entry.get('options', entry.get('value'))
    return None


def _option_spec(value):
    if value is None:
        return None
    if isinstance(value, dict) and value.get('catalog'):
        from hms.services.qf_language import catalog_choices
        return catalog_choices(value)
    return value


def field_access(field: dict, actor) -> dict:
    """Resolve a field's permission policy for one actor."""
    access = field.get('access') or {}
    visible = permitted(actor, field.get('permission') or access.get('view')
                        or access.get('visible'))
    editable_spec = field.get('edit_permission') or access.get('edit')
    editable = permitted(actor, editable_spec) if editable_spec else True
    required_spec = field.get('required_permission') or access.get('required')
    required = (permitted(actor, required_spec) if required_spec
                else bool(field.get('required')))
    value = None
    options = None

    options_spec = field.get('options_permission') or access.get('options')
    if options_spec and not permitted(actor, options_spec):
        options = []

    fixed = field.get('fixed_by_permission') or access.get('fixed')
    fixed_value = _fixed_value(fixed, actor)
    if fixed_value is not None:
        value = fixed_value
        editable = False

    required_map = field.get('required_by_permission') or access.get('required_by')
    if required_map and permitted(actor, required_map):
        required = True

    readonly_map = field.get('readonly_by_permission') or access.get('readonly_by')
    if readonly_map and permitted(actor, readonly_map):
        editable = False

    options_map = field.get('options_by_permission') or access.get('options_by')
    selected_options = _first_matching(options_map, actor)
    if selected_options is not None:
        options = _option_spec(selected_options)

    for rule in (field.get('field_rules') or access.get('rules') or []):
        if not isinstance(rule, dict):
            continue
        if rule.get('permission') or rule.get('permissions'):
            if not permitted(actor, rule.get('permission') or rule.get('permissions')):
                continue
        if 'view' in rule:
            visible = bool(rule['view'])
        if 'visible' in rule:
            visible = bool(rule['visible'])
        if rule.get('hidden'):
            visible = False
        if 'edit' in rule:
            editable = bool(rule['edit'])
        if rule.get('readonly'):
            editable = False
        if 'required' in rule:
            required = bool(rule['required'])
        if 'value' in rule:
            value = rule.get('value')
            editable = False
        if 'options' in rule:
            options = _option_spec(rule.get('options'))

    if not visible:
        return {'visible': False, 'editable': False, 'required': False,
                'value': None, 'options': None}
    return {'visible': True, 'editable': editable, 'required': required,
            'value': value, 'options': options}


def apply_field_access(field: dict, actor) -> dict | None:
    """Return a copy of the field with visibility/readonly/value/options applied."""
    policy = field_access(field, actor)
    if not policy['visible']:
        return None
    resolved = dict(field)
    resolved['readonly'] = bool(field.get('readonly')) or not policy['editable']
    resolved['required'] = policy['required']
    if policy['value'] is not None:
        resolved['value'] = policy['value']
    if policy['options'] is not None:
        resolved['options'] = policy['options']
    resolved['_access'] = policy
    return resolved


def _filter_items(items, actor):
    kept = []
    for item in items or []:
        if not isinstance(item, dict) or item_permitted(item, actor):
            kept.append(item)
    return kept


def _apply_field(field: dict, actor):
    resolved = apply_field_access(field, actor)
    if resolved is None:
        return None
    if resolved.get('fields'):
        resolved['fields'] = [
            item for item in (_apply_field(sub, actor)
                              for sub in resolved.get('fields') or [])
            if item is not None]
    if resolved.get('row_inputs'):
        resolved['row_inputs'] = [
            item for item in (_apply_field(sub, actor)
                              for sub in resolved.get('row_inputs') or [])
            if item is not None]
    return resolved


def filter_view(view: dict, actor) -> None:
    """Apply view/column/filter/row-action permissions in place."""
    if 'fields' in view:
        view['fields'] = [
            item for item in (_apply_field(field, actor)
                              for field in view.get('fields') or [])
            if item is not None]
    for key in ('columns', 'filters'):
        if key in view:
            view[key] = _filter_items(view.get(key) or [], actor)
    for key in ('row_actions', 'row_links'):
        if key in view:
            view[key] = _filter_items(view.get(key) or [], actor)
    details = view.get('details')
    if isinstance(details, dict):
        for key in ('summary', 'text', 'tables'):
            if key in details:
                details[key] = _filter_items(details.get(key) or [], actor)
        for table in details.get('tables') or []:
            if isinstance(table, dict) and 'columns' in table:
                table['columns'] = _filter_items(table.get('columns') or [], actor)


def enforce_payload(view: dict, data: dict, actor) -> list[str]:
    """Re-apply field policy to a submitted action payload."""
    errors = []
    for field in view.get('fields') or []:
        policy = field_access(field, actor)
        key = field.get('key')
        payload_key = (field.get('name') or key or '').replace('[]', '')
        ftype = (field.get('type') or 'text')
        if not policy['visible']:
            if key:
                data.pop(key, None)
            if payload_key:
                data.pop(payload_key, None)
            # remove composite subkeys too
            for sk in ('amount','currency','value','unit','line1','line2','city','state','postal_code','country','lat','lng'):
                data.pop(f'{key}__{sk}', None)
            continue
        if policy['value'] is not None and payload_key:
            data[payload_key] = policy['value']
        if not policy['editable']:
            if key and key != payload_key:
                data.pop(key, None)
            if payload_key:
                data.pop(payload_key, None)
            for sub in field.get('fields') or []:
                sub_key = (sub.get('name') or sub.get('key') or '').replace('[]', '')
                if sub_key:
                    data.pop(sub_key, None)
            for sk in ('amount','currency','value','unit','line1','line2','city','state','postal_code','country','lat','lng'):
                data.pop(f'{key}__{sk}', None)
            continue
        for sub in field.get('fields') or []:
            sub_key = (sub.get('name') or sub.get('key') or '').replace('[]', '')
            if not sub_key:
                continue
            sub_policy = field_access(sub, actor)
            if not sub_policy['visible'] or not sub_policy['editable']:
                data.pop(sub_key, None)
                continue
            if sub_policy['value'] is not None:
                data[sub_key] = sub_policy['value']
            if (sub_policy['required'] and sub_key in data
                    and data.get(sub_key) in (None, '', [])):
                errors.append(f"{sub.get('label') or sub_key} is required.")
        # Type-aware coercion/validation (also composes composite subkeys).
        try:
            from hms.services.qf_language import coerce_field_value, COMPOSITE_FIELD_TYPES, _json_dumps, _is_empty_composite, COMPOSITE_FIELD_SUBKEYS
            if ftype in COMPOSITE_FIELD_TYPES:
                value, err = coerce_field_value(field, data.get(payload_key), data)
                if err:
                    errors.append(err)
                else:
                    if isinstance(value, dict):
                        if payload_key:
                            data[payload_key] = value
                        if key and key != payload_key:
                            data[key] = value
                        # clear subkeys
                        for sk in COMPOSITE_FIELD_SUBKEYS.get(ftype, []):
                            data.pop(f'{key}__{sk["key"]}', None)
                    elif value in (None, ''):
                        if payload_key:
                            data[payload_key] = ''
                    # required check for composite
                    if policy['required']:
                        v = value if isinstance(value, dict) else {}
                        if _is_empty_composite(ftype, v):
                            errors.append(f"{field.get('label') or key} is required.")
                continue
            # simple/structured (non-composite) types
            if payload_key in data or (key and key in data):
                raw = data.get(payload_key) if payload_key in data else data.get(key)
                # skip file/repeater/selection_rows/checkbox_group which have special payload shapes
                if ftype not in ('file', 'repeater', 'selection_rows', 'checkbox_group', 'static', 'hidden'):
                    value, err = coerce_field_value(field, raw, data)
                    if err:
                        errors.append(err)
                    elif value is not raw and not (value is None and raw in (None, '')):
                        if payload_key:
                            data[payload_key] = value
                        if key and key != payload_key:
                            data[key] = value
        except Exception:
            # Never block submission on validator internals; type validation is best-effort.
            pass
        if policy['required']:
            submitted = (payload_key in data) if payload_key else (key in data)
            value = data.get(payload_key) if payload_key else data.get(key)
            if submitted and value in (None, '', []):
                errors.append(f"{field.get('label') or key} is required.")
    return errors


LEGACY_QUERY_PERMISSIONS = {
    'clinical.medications': 'view_medication',
    'clinical.codes': 'view_medical_records',
    'clinical.code_systems': 'view_medical_records',
    'clinical.lab_types': 'view_lab_tests',
    'clinical.doctors': 'view_appointments',
    'clinical.appointment_times': 'view_appointments',
    'clinical.patients': 'view_patients',
    'clinical.clinics': 'view_patients',
    'patient.medications': 'view_medication',
    'patient.medications_summary': 'view_medication',
    'medication.get': 'view_medication',
    'medication.administration_form': 'administer_medication',
    'patient.allergies': 'view_patients',
    'patient.get': 'view_patients',
    'patient.census': 'view_patients',
    'patient.timeline': 'view_medical_records',
    'patient.audit': 'view_medical_records',
    'patient.vitals': 'view_vitals',
    'patient.everything': 'view_medical_records',
    'reports.kpis': 'view_reports',
    'financial.report': 'view_financial_reports',
    'rcm.summary': 'view_billing',
}


def query_permitted(name: str, actor, spec: dict | None = None) -> bool:
    if actor is None:
        return True
    if spec:
        if spec.get('all_permissions'):
            return permitted(actor, spec['all_permissions'], 'all')
        spec_perm = spec.get('permission') or spec.get('permissions')
        if spec_perm:
            return permitted(actor, spec_perm)
    permission = LEGACY_QUERY_PERMISSIONS.get(name)
    return permitted(actor, permission) if permission else True


def command_permitted(spec: dict, actor) -> bool:
    if not spec or actor is None:
        return True
    if spec.get('all_permissions'):
        return permitted(actor, spec['all_permissions'], 'all')
    return permitted(actor, spec.get('permission') or spec.get('permissions'))


# ---------------------------------------------------------------------------
# Record scope / ACL / sharing (P1.28)
# ---------------------------------------------------------------------------

SCOPE_MODES = {'own', 'team', 'unit', 'territory', 'branch', 'tenant', 'all'}
SHARE_ACTIONS = {'read': 1, 'comment': 1, 'edit': 2, 'share': 3, 'owner': 4}


def _action_rank(action):
    return SHARE_ACTIONS.get((action or 'read').lower(), 1)


def _share_matches_subject(share, actor, unit_ids=None, group_names=None):
    subject_type = (share.subject_type or '').lower()
    if subject_type == 'user':
        return actor is not None and str(share.subject_id) == str(getattr(actor, 'id', ''))
    if subject_type == 'role':
        role = _role_name(actor)
        target = (share.subject_name or '').strip()
        return bool(role and target and role.lower() == target.lower())
    if subject_type in ('group', 'org_unit', 'team', 'unit', 'territory', 'branch'):
        unit_ids = unit_ids if unit_ids is not None else _actor_unit_ids(actor)
        if share.subject_id is not None and int(share.subject_id) in unit_ids:
            return True
        group_names = group_names if group_names is not None else _actor_group_names(actor)
        target = (share.subject_name or '').strip()
        return bool(target and target in group_names)
    if subject_type == 'tenant':
        # Single-tenant compatible: treat tenant shares as in-scope for
        # authenticated actors in this tenant.
        return actor is not None and getattr(actor, 'id', None) is not None
    return False


def active_record_shares(table_name, record_id):
    RecordShare = _model('RecordShares')
    if RecordShare is None or not table_name or record_id in (None, ''):
        return []
    try:
        rows = (RecordShare.query
                .filter_by(table_name=str(table_name), record_id=int(record_id),
                           is_active=True)
                .all())
    except Exception:
        return []
    now = _now()
    return [row for row in rows if _active_window(row, now)]


def record_share_decision(actor, table_name, record_id, action='read'):
    """Return 'allow', 'deny', or None based on active ACL rows.

    Deny wins. Expired/inactive rows are ignored.
    """
    if actor is None or not getattr(actor, 'id', None):
        return None
    rows = active_record_shares(table_name, record_id)
    if not rows:
        return None
    unit_ids = _actor_unit_ids(actor)
    group_names = _actor_group_names(actor)
    wanted = _action_rank(action)
    decision = None
    for row in rows:
        if not _share_matches_subject(row, actor, unit_ids, group_names):
            continue
        row_rank = _action_rank(row.permission)
        # share permission implies read/comment/edit as appropriate
        if row_rank < wanted and not (row.permission == 'share' and wanted <= 3):
            continue
        if (row.effect or 'allow').lower() == 'deny':
            return 'deny'
        decision = 'allow'
    return decision


def _record_value(record, field):
    if record is None or not field:
        return None
    if isinstance(record, dict):
        return record.get(field)
    return getattr(record, field, None)


def scope_allows(actor, spec: dict | None, record=None, table_name=None,
                 action='read'):
    """Evaluate declarative record scope for a record/context.

    If no scope is declared, returns True (backward compatible).
    """
    scope = (spec or {}).get('scope')
    if not scope:
        return True
    if scope is True:
        return True
    if isinstance(scope, str):
        scope = {'mode': scope}
    if not isinstance(scope, dict):
        return True
    if actor is None or getattr(actor, 'id', None) is None:
        return False

    # explicit bypass roles/permissions (e.g. admin/break-glass capability)
    allow_roles = _names(scope.get('allow_roles'))
    role = _role_name(actor)
    if allow_roles and role and role in allow_roles:
        return True
    allow_perms = scope.get('allow_permissions') or scope.get('bypass_permissions')
    if allow_perms and permitted(actor, allow_perms):
        return True

    mode = (scope.get('mode') or scope.get('type') or 'all').lower()
    if mode == 'all':
        return True
    if mode == 'tenant':
        # No tenant model in this codebase yet (P0.1 dependency). In a
        # single-tenant deployment, tenant scope means "authenticated user".
        return True

    owner_field = scope.get('owner_field') or scope.get('field') or 'created_by'
    if mode in ('own', 'owner'):
        owner = _record_value(record, owner_field)
        return owner is not None and str(owner) == str(actor.id)

    unit_ids = _actor_unit_ids(actor)
    if mode in ('team', 'unit', 'branch', 'territory'):
        unit_field = (scope.get('unit_field') or scope.get('team_field')
                      or scope.get('territory_field') or scope.get('field')
                      or 'org_unit_id')
        value = _record_value(record, unit_field)
        if value is None and mode == 'team':
            # team fallback: same owner unit membership not available from row;
            # deny unless explicit share/scope field matches.
            return False
        try:
            return value is not None and int(value) in unit_ids
        except Exception:
            return False

    if mode == 'assigned':
        assignee_field = scope.get('assignee_field') or scope.get('field') or 'assigned_to'
        value = _record_value(record, assignee_field)
        return value is not None and str(value) == str(actor.id)

    # Unknown scope mode fails closed.
    return False


def record_accessible(actor, spec=None, record=None, table_name='', action='read'):
    """Combined scope + ACL decision for a concrete record."""
    if actor is None or getattr(actor, 'id', None) is None:
        # internal/system context
        return True
    scope = (spec or {}).get('scope') or {}
    if isinstance(scope, dict):
        allow_perms = scope.get('allow_permissions') or scope.get('bypass_permissions')
        if allow_perms and permitted(actor, allow_perms):
            return True
        allow_roles = _names(scope.get('allow_roles'))
        role = _role_name(actor)
        if allow_roles and role and role in allow_roles:
            return True
    role = _role_name(actor)
    if role == 'Admin' and not ((spec or {}).get('scope') or {}).get('strict_admin'):
        # still honor explicit deny shares
        pass
    record_id = _record_value(record, 'id')
    decision = record_share_decision(actor, table_name, record_id, action)
    if decision == 'deny':
        return False
    if decision == 'allow':
        return True
    if not (spec or {}).get('scope'):
        return True
    owner_field = ((spec or {}).get('scope') or {}).get('owner_field') or 'created_by'
    owner = _record_value(record, owner_field)
    if owner is not None and str(owner) == str(getattr(actor, 'id', '')):
        return True
    if role == 'Admin' and not ((spec or {}).get('scope') or {}).get('strict_admin'):
        return True
    return scope_allows(actor, spec, record, table_name, action)


def _shared_record_ids(actor, table_name, action='read', effect='allow'):
    RecordShare = _model('RecordShares')
    if RecordShare is None or actor is None or not getattr(actor, 'id', None):
        return set()
    try:
        rows = (RecordShare.query
                .filter_by(table_name=str(table_name), is_active=True)
                .all())
    except Exception:
        return set()
    now = _now()
    unit_ids = _actor_unit_ids(actor)
    group_names = _actor_group_names(actor)
    wanted = _action_rank(action)
    ids = set()
    for row in rows:
        if not _active_window(row, now):
            continue
        if (row.effect or 'allow').lower() != effect:
            continue
        if not _share_matches_subject(row, actor, unit_ids, group_names):
            continue
        row_rank = _action_rank(row.permission)
        if row_rank < wanted and not (row.permission == 'share' and wanted <= 3):
            continue
        if row.record_id is not None:
            ids.add(int(row.record_id))
    return ids


def _apply_deny_share_filter(query, model, actor, table_name, spec):
    deny_ids = _shared_record_ids(actor, table_name, 'read', effect='deny')
    if deny_ids and hasattr(model, 'id'):
        query = query.filter(~model.id.in_(deny_ids))
    return query


def apply_scope_to_query(query, model, spec=None, actor=None, table_name=''):
    """Apply declarative scope/ACL constraints to a SQLAlchemy query."""
    scope = (spec or {}).get('scope')
    if not scope or actor is None or getattr(actor, 'id', None) is None:
        return query
    if isinstance(scope, str):
        scope = {'mode': scope}
    if not isinstance(scope, dict):
        return query

    allow_roles = _names(scope.get('allow_roles'))
    role = _role_name(actor)
    if allow_roles and role and role in allow_roles:
        return query
    allow_perms = scope.get('allow_permissions') or scope.get('bypass_permissions')
    if allow_perms and permitted(actor, allow_perms):
        return query
    if role == 'Admin' and not scope.get('strict_admin'):
        return _apply_deny_share_filter(query, model, actor, table_name, spec)

    mode = (scope.get('mode') or scope.get('type') or 'all').lower()
    if mode == 'all':
        return _apply_deny_share_filter(query, model, actor, table_name, spec)
    if mode == 'tenant':
        return _apply_deny_share_filter(query, model, actor, table_name, spec)

    from sqlalchemy import or_
    clauses = []
    allow_ids = _shared_record_ids(actor, table_name, 'read', effect='allow')
    deny_ids = _shared_record_ids(actor, table_name, 'read', effect='deny')
    if allow_ids and hasattr(model, 'id'):
        clauses.append(model.id.in_(allow_ids))

    owner_field = scope.get('owner_field') or scope.get('field') or 'created_by'
    if mode in ('own', 'owner'):
        if hasattr(model, owner_field):
            clauses.append(getattr(model, owner_field) == actor.id)
        else:
            clauses.append(False == True)  # noqa: E712
    elif mode in ('team', 'unit', 'branch', 'territory'):
        unit_field = (scope.get('unit_field') or scope.get('team_field')
                      or scope.get('territory_field') or scope.get('field')
                      or 'org_unit_id')
        unit_ids = _actor_unit_ids(actor)
        if hasattr(model, unit_field) and unit_ids:
            clauses.append(getattr(model, unit_field).in_(list(unit_ids)))
        elif hasattr(model, owner_field):
            clauses.append(getattr(model, owner_field) == actor.id)
        else:
            clauses.append(False == True)  # noqa: E712
    elif mode == 'assigned':
        assignee_field = scope.get('assignee_field') or scope.get('field') or 'assigned_to'
        if hasattr(model, assignee_field):
            clauses.append(getattr(model, assignee_field) == actor.id)
        else:
            clauses.append(False == True)  # noqa: E712
    else:
        clauses.append(False == True)  # noqa: E712

    if clauses:
        query = query.filter(or_(*clauses))
    if deny_ids and hasattr(model, 'id'):
        query = query.filter(~model.id.in_(deny_ids))
    return query


def scope_summary(actor, spec=None, table_name=''):
    scope = (spec or {}).get('scope') or {}
    return {
        'table': table_name,
        'scope': scope,
        'actor_id': getattr(actor, 'id', None),
        'role': _role_name(actor),
        'unit_ids': sorted(_actor_unit_ids(actor)),
        'group_names': sorted(_actor_group_names(actor)),
        'delegated_permissions': sorted(delegated_permissions(actor, table_name)),
    }
