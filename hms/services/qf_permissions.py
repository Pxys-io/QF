"""Permission-aware Qrokflow definitions.

Qrokflow tabs and actions already have page-level permissions. This module adds
the missing granular layer: a field, column, filter, row action or command can
declare who may see or change it, and can vary its required/readonly/value/options
behaviour per permission.

All enforcement is server-side. A hidden or readonly control is never trusted
on submit; the action payload is re-checked against the same policy.
"""
from __future__ import annotations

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


def permitted(actor, spec, mode: str = 'any') -> bool:
    """True when the actor satisfies a permission string/list/dict."""
    names = _names(spec)
    if not names:
        return True
    if not actor or not getattr(actor, 'role', None):
        return False
    if mode == 'all' or (isinstance(spec, dict) and spec.get('all')):
        return all(has_permission(actor, name) for name in names)
    return any(has_permission(actor, name) for name in names)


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
    """Re-apply field policy to a submitted action payload.

    Hidden/readonly fields are removed so a tampered form cannot write them;
    fixed fields are forced to their policy value; required fields are checked.
    Returns validation errors.
    """
    errors = []
    for field in view.get('fields') or []:
        policy = field_access(field, actor)
        key = field.get('key')
        payload_key = (field.get('name') or key or '').replace('[]', '')
        if not policy['visible']:
            if key:
                data.pop(key, None)
            if payload_key:
                data.pop(payload_key, None)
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
                from hms.services.qf_locale import t as _t
                label = sub.get('label') or sub_key
                errors.append(_t('validation.field_required',
                                 default='{field} is required.', field=label))
        if policy['required']:
            submitted = (payload_key in data) if payload_key else (key in data)
            value = data.get(payload_key) if payload_key else data.get(key)
            if submitted and value in (None, '', []):
                from hms.services.qf_locale import t as _t
                label = field.get('label') or key
                errors.append(_t('validation.field_required',
                                 default='{field} is required.', field=label))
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
        return permitted(actor, spec.get('permission') or spec.get('permissions'))
    permission = LEGACY_QUERY_PERMISSIONS.get(name)
    return permitted(actor, permission) if permission else True


def command_permitted(spec: dict, actor) -> bool:
    if not spec or actor is None:
        return True
    if spec.get('all_permissions'):
        return permitted(actor, spec['all_permissions'], 'all')
    return permitted(actor, spec.get('permission') or spec.get('permissions'))
