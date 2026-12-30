"""Tenant metering admin capability (P1.26, issue #62).

Registered domain.system query/command functions behind the QF
``admin.metering`` page definition. The page owns layout, tabs, permissions
and actions; these functions only compute usage rows (with plan limits) and
generate billing records through the pluggable adapters in
``hms.services.qf_metering``. No page logic lives here beyond the capability
contract, and every entry re-checks ``manage_system``.
"""
from __future__ import annotations

import re

from hms.capabilities.registry import WorkflowError, domain_command
from hms.services.qf_metering import generate_billing_record, usage_summary
from hms.services.qf_queries import domain_query
from hms.utils import has_permission, log_audit_event

METRIC_LABELS = {
    'api_requests': 'API requests',
    'query_calls': 'Query calls',
    'action_calls': 'Actions',
    'rows_created': 'Rows created',
    'upload_bytes': 'Upload bytes',
    'jobs': 'Jobs',
    'reports': 'Reports / exports',
    'emails': 'Emails',
    'active_users': 'Active users',
}

STATE_LABELS = {
    'ok': 'Within limits',
    'warning': 'Near limit',
    'exceeded': 'Over limit',
    'over_limit': 'Over limit (billed)',
}


def _require_admin(context):
    actor = context.get('actor')
    if not actor or not has_permission(actor, 'manage_system'):
        raise WorkflowError('You do not have permission to manage metering.')
    return actor


def _tenant(params):
    value = (params or {}).get('tenant_key')
    return str(value).strip() if value and str(value).strip() else 'default'


def _summary_rows(params):
    summary = usage_summary(_tenant(params))
    rows = []
    for row in summary['metrics']:
        limit = row.get('limit') or {}
        status = row.get('status') or {}
        rows.append({
            'metric': row['metric'],
            'label': METRIC_LABELS.get(row['metric'], row['metric']),
            'day': row['day'],
            'month': row['month'],
            'soft': limit.get('soft'),
            'hard': limit.get('hard'),
            'period': limit.get('period') or 'month',
            'state': status.get('state') or 'ok',
            'state_label': STATE_LABELS.get(status.get('state') or 'ok',
                                             status.get('state') or 'ok'),
        })
    return rows, summary


@domain_query('domain.system', 'metering.summary_rows')
def metering_summary_rows(context, params):
    _require_admin(context)
    rows, summary = _summary_rows(params or {})
    return {'rows': rows, 'tenant_key': summary['tenant_key'],
            'plan': (summary.get('plan') or {}).get('key'),
            'plan_label': (summary.get('plan') or {}).get('label')}


@domain_query('domain.system', 'metering.export_rows')
def metering_export_rows(context, params):
    _require_admin(context)
    rows, summary = _summary_rows(params or {})
    return {'rows': rows}


@domain_command('domain.system', 'metering.billing.generate')
def metering_billing_generate(context, data):
    actor = _require_admin(context)
    tenant_key = str(data.get('tenant_key') or 'default').strip()
    period_month = str(data.get('period_month') or '').strip() or None
    if period_month and not re.fullmatch(r'\d{4}-\d{2}', period_month):
        raise WorkflowError('Period must look like YYYY-MM, or be left blank '
                            'for the current month.')
    adapter = str(data.get('adapter') or 'manual').strip().lower()
    if adapter not in ('manual', 'webhook'):
        raise WorkflowError('Adapter must be manual or webhook.')
    result = generate_billing_record(
        tenant_key, period_month=period_month, adapter_name=adapter,
        actor_user_id=getattr(actor, 'id', None))
    if not result.get('ok'):
        raise WorkflowError(result.get('error') or 'Billing record failed.')
    try:
        log_audit_event('billing_records', result['id'], 'CREATE',
                        new_values={'tenant_key': tenant_key,
                                    'period_month': result['period_month'],
                                    'amount': result['amount'],
                                    'adapter': adapter,
                                    'status': result['status']},
                        user_id=getattr(actor, 'id', None))
    except Exception:
        pass
    amount = result.get('amount') or 0
    return {
        'billing_id': result['id'],
        'tenant_key': tenant_key,
        'message': (f"Billing record #{result['id']} created for "
                    f"{tenant_key} ({result['period_month']}): "
                    f"{amount:g} {result.get('currency') or 'USD'} via "
                    f"{adapter} (status {result.get('status')})."),
    }
