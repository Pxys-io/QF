"""System administration Qrokflow commands: modules, menus, quick actions and permissions."""
from __future__ import annotations

from hms.capabilities.registry import WorkflowError, command
from hms.extensions import db
from hms.models import MenuItem, Module, QuickAction, Role
from hms.services.qf_permission_catalog import ALL_PERMISSIONS
from hms.utils import has_permission, log_audit_event
from hms.capabilities.registry import domain_command


def _truthy(value):
    return str(value).lower() in ('y', 'yes', 'true', '1', 'on')


@domain_command('domain.system', 'system.role.permissions')
def save_role_permissions(context, data):
    actor = context.get('actor')
    if not actor or not has_permission(actor, 'manage_roles'):
        raise WorkflowError('You do not have permission to change role permissions.')
    role = db.session.get(Role, int(data.get('role_id') or 0))
    if role is None:
        raise WorkflowError('Role not found.')
    old = {'permissions': role.permissions,
           'table_permissions': role.table_permissions,
           'module_permissions': role.module_permissions,
           'is_db_admin': role.is_db_admin,
           'requires_2fa': bool(role.requires_2fa)}
    role.is_db_admin = _truthy(data.get('is_db_admin'))
    role.requires_2fa = _truthy(data.get('requires_2fa'))
    role.permissions = {perm: _truthy(data.get(f'perm_{perm}'))
                        for perm in ALL_PERMISSIONS}
    table_permissions = {}
    for key, value in data.items():
        if key.startswith('table_') and _truthy(value):
            parts = key[6:].split('_', 1)
            if len(parts) == 2:
                table_permissions.setdefault(parts[0], {})[parts[1]] = True
    role.table_permissions = table_permissions
    module_permissions = {}
    for key, value in data.items():
        if key.startswith('module_') and _truthy(value):
            rest = key[7:]
            for suffix in ('_read', '_write', '_delete', '_form_submit', '_form_accept'):
                if rest.endswith(suffix):
                    module_permissions.setdefault(rest[:-len(suffix)], {})[suffix[1:]] = True
                    break
    role.module_permissions = module_permissions
    log_audit_event('roles', role.id, 'UPDATE', old_values=old,
                    new_values={'permissions': role.permissions,
                                'table_permissions': role.table_permissions,
                                'module_permissions': role.module_permissions,
                                'is_db_admin': role.is_db_admin,
                                'requires_2fa': bool(role.requires_2fa)},
                    user_id=getattr(context.get('actor'), 'id', None))
    return {'role_id': role.id,
            'message': f'Permissions updated for role "{role.name}".'}
