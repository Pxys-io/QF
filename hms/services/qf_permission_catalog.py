"""Generic permission catalogue and default role grants.

The core owns only framework-level permissions. Vertical packs register their
own groups and roles at load time through ``register_permission_group`` and
``register_role``; the registration extends the Admin set and the flat
``ALL_PERMISSIONS`` list in place so imported references stay current.
"""

PERMISSION_GROUPS = {
    'General': [
        'view_dashboard',
    ],
    'Administration': [
        'manage_system', 'manage_data', 'manage_users', 'manage_roles',
        'manage_user_status', 'reset_password', 'create_user', 'edit_user',
        'view_staff',
    ],
    'Reporting': [
        'view_reports', 'create_reports', 'export_data',
    ],
    'Forms': [
        'manage_forms', 'view_submissions', 'approve_submissions',
        'submit_forms',
    ],
    'Workflows': [
        'view_workflows', 'start_workflow', 'complete_workflow_task',
        'manage_workflows',
    ],
}

ALL_PERMISSIONS = [permission for group in PERMISSION_GROUPS.values()
                   for permission in group]

DEFAULT_ROLE_PERMISSIONS = {
    'Admin': set(ALL_PERMISSIONS),
    'User': {
        'view_dashboard', 'submit_forms',
    },
}

ROLE_DESCRIPTIONS = {
    'Admin': 'System Administrator with full access',
    'User': 'Standard user with read-only access',
}

DB_ADMIN_ROLES = {'Admin'}


def register_permission_group(group: str, permissions: list[str]) -> None:
    """Register a pack permission group and extend the Admin grant."""
    current = PERMISSION_GROUPS.setdefault(group, [])
    for permission in permissions:
        if permission not in current:
            current.append(permission)
        if permission not in ALL_PERMISSIONS:
            ALL_PERMISSIONS.append(permission)
        DEFAULT_ROLE_PERMISSIONS['Admin'].add(permission)


def register_role(name: str, permissions, description: str = '') -> None:
    """Register or extend a pack role."""
    DEFAULT_ROLE_PERMISSIONS.setdefault(name, set()).update(permissions)
    if description:
        ROLE_DESCRIPTIONS[name] = description
