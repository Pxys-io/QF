"""Generic platform permission groups and default roles."""
from __future__ import annotations

from hms.services.qf_permission_catalog import (
    register_permission_group, register_role,
)

register_permission_group('General', ['view_dashboard'])
register_permission_group('Administration', [
    'manage_system', 'manage_data', 'manage_users', 'manage_roles',
    'manage_user_status', 'reset_password', 'create_user', 'edit_user',
    'view_staff',
])
register_permission_group('Reporting', [
    'view_reports', 'create_reports', 'export_data',
])
register_permission_group('Forms', [
    'manage_forms', 'view_submissions', 'approve_submissions', 'submit_forms',
])
register_permission_group('Workflows', [
    'view_workflows', 'start_workflow', 'complete_workflow_task',
    'manage_workflows',
])

register_role('Admin', set(), 'System Administrator with full access')
register_role('User', {'view_dashboard', 'submit_forms'},
              'Standard user with read-only access')

# Accounting core capabilities (shared by any vertical that loads the pack).
register_permission_group('Financial', [
    'view_billing', 'create_bill', 'edit_bill', 'process_payment',
    'manage_deposits', 'view_financial_reports',
])
