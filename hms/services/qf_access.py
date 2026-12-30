"""Generic record-scope, sharing and delegation services (P1.28).

These are platform capabilities (not page-specific routes). They expose
simulator/break-glass helpers used by QF pages and tests.
"""
from __future__ import annotations

from datetime import datetime

from hms.services.qf_queries import query
from hms.services.qf_language import QFLanguageError
from hms.capabilities.registry import command


@query('access.simulator')
def simulate_access(context, params):
    """Evaluate effective access for a user/permission/record scope."""
    from hms.extensions import db
    from hms.services.qf_models import get_model
    from hms.services.qf_permissions import (
        delegated_permissions, has_effective_permission, record_accessible,
        scope_summary,
    )
    from hms.utils import has_permission

    actor = (context or {}).get('actor')
    # simulator is an admin/builder tool
    from hms.services.qf_permissions import permitted
    if not permitted(actor, ['manage_system', 'manage_roles']):
        raise QFLanguageError('You do not have permission to run this query.')

    User = get_model('User')
    user_id = params.get('user_id')
    target = db.session.get(User, int(user_id)) if user_id else None
    if target is None:
        return {'error': 'Select a user to simulate.', 'allowed': False}

    permission = (params.get('permission') or '').strip()
    table_name = (params.get('table_name') or '').strip()
    record_id = params.get('record_id')
    action = (params.get('action') or 'read').strip()

    direct = has_permission(target, permission) if permission else True
    effective = has_effective_permission(target, permission, table_name,
                                         record_id) if permission else True
    delegated = sorted(delegated_permissions(target, table_name or None,
                                             record_id))
    record = None
    model_name = (params.get('model') or '').strip()
    if table_name and record_id and model_name:
        Model = get_model(model_name)
        if Model is not None:
            try:
                record = db.session.get(Model, int(record_id))
            except Exception:
                record = None
    scope_spec = {'scope': params.get('scope') or {}} if params.get('scope_mode') else {}
    if params.get('scope_mode'):
        scope_spec = {'scope': {
            'mode': params.get('scope_mode'),
            'owner_field': params.get('owner_field') or 'created_by',
            'unit_field': params.get('unit_field') or 'org_unit_id',
            'assignee_field': params.get('assignee_field') or 'assigned_to',
        }}
    row_access = None
    if record is not None:
        row_access = record_accessible(target, scope_spec or None, record,
                                       table_name, action)

    return {
        'user_id': target.id,
        'username': target.username,
        'role': target.role.name if target.role else None,
        'permission': permission,
        'direct_permission': direct,
        'effective_permission': effective,
        'delegated_permissions': delegated,
        'table_name': table_name,
        'record_id': record_id,
        'action': action,
        'record_access': row_access,
        'allowed': bool(effective and (row_access is not False)),
        'scope': scope_summary(target, scope_spec or None, table_name),
        'evaluated_at': datetime.utcnow().isoformat(),
    }


@command('access.simulator')
def simulate_access_command(context, payload):
    result = simulate_access(context, payload)
    # flatten for form result display
    result['result_text'] = (
        f"allowed={result.get('allowed')} direct={result.get('direct_permission')} "
        f"effective={result.get('effective_permission')} record={result.get('record_access')} "
        f"delegated={','.join(result.get('delegated_permissions') or [])}"
    )
    return result
