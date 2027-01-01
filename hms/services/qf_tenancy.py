"""Tenant/organisation/facility context and row-scope enforcement.

Tenant scope is a first-class runtime dimension. It is resolved from the
authenticated actor (never from untrusted request params for normal users),
exposed on the QF execution context, and enforced on declarative
query/command/step paths.

Design choices (Plan 16 / issue #3):
- Row-level isolation via ``tenant_id`` on tenant-owned tables.
- Tenant context is bound to the authenticated user. Request headers/query/form
  may only select a tenant for an explicit platform-admin flow that is already
  authenticated and authorized; they never override a normal user's tenant.
- Fail closed: when a tenant-owned model is accessed without a resolved tenant,
  reads return no rows and writes are rejected.
- ``tenants.settings`` holds per-tenant overrides (app identity/navigation/etc.)
  with safe fallback to base config.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from flask import g, has_request_context, request
from flask_login import current_user

from hms.extensions import db

DEFAULT_TENANT_SLUG = 'default'
DEFAULT_TENANT_NAME = 'Default Tenant'


class TenantAccessError(Exception):
    """Cross-tenant or missing-tenant access attempt."""


@dataclass
class TenantContext:
    tenant_id: int | None = None
    tenant_slug: str | None = None
    org_id: int | None = None
    facility_id: int | None = None
    source: str = 'none'

    def as_dict(self) -> dict:
        return {
            'tenant_id': self.tenant_id,
            'tenant_slug': self.tenant_slug,
            'org_id': self.org_id,
            'facility_id': self.facility_id,
            'source': self.source,
        }


def _model(name: str):
    from hms.services.qf_models import get_model
    return get_model(name)


def tenant_owned(model) -> bool:
    if model is None:
        return False
    mapper = getattr(model, '__mapper__', None)
    if mapper is None:
        return False
    return 'tenant_id' in {c.key for c in mapper.column_attrs}


def _active_tenant_query():
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    return Tenant.query.filter_by(is_active=True)


def _get_tenant_by_id(tenant_id):
    if tenant_id in (None, '', 0, '0'):
        return None
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    try:
        return db.session.get(Tenant, int(tenant_id))
    except (TypeError, ValueError):
        return None


def _get_tenant_by_slug(slug):
    if not slug:
        return None
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    return Tenant.query.filter_by(slug=str(slug).strip()).first()


def _single_active_tenant():
    query = _active_tenant_query()
    if query is None:
        return None
    rows = query.order_by(_model('Tenant').id.asc()).limit(2).all()
    if len(rows) == 1:
        return rows[0]
    return None


def _request_arg(name):
    if not has_request_context():
        return None
    # Only read explicit header/query values for platform-admin selection.
    # Never read form values and never let this override an authenticated user's
    # own tenant.
    value = request.headers.get(name)
    if value is None:
        value = request.args.get(name)
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _is_platform_admin(actor) -> bool:
    if actor is None:
        return False
    # Platform admin is an explicit high-trust role; normal tenant admins are not
    # allowed to switch tenant context via request params.
    role = getattr(actor, 'role', None)
    name = role.name if role is not None and hasattr(role, 'name') else None
    if name == 'PlatformAdmin':
        return True
    from hms.utils import has_permission
    return bool(has_permission(actor, 'platform_tenant_admin'))


def resolve_tenant_context(actor=None) -> TenantContext:
    """Resolve tenant context. Fail closed to the actor's tenant.

    Precedence:
    1. Authenticated actor tenant (always wins for normal users).
    2. Platform admin explicit selection via X-Tenant-ID/X-Tenant-Slug header or
       query arg (never form fields) for support/provisioning flows.
    3. Single active tenant (bootstrap/single-tenant compatibility only when no
       authenticated actor is present).
    4. No tenant -> fail closed.
    """
    if has_request_context():
        cached = getattr(g, '_qf_tenant_context', None)
        if cached is not None and actor is None:
            return cached

    actor = actor if actor is not None else (
        current_user if has_request_context() and getattr(current_user, 'is_authenticated', False) else None)

    ctx = TenantContext()
    # 1) Authenticated user tenant is authoritative.
    if actor is not None:
        actor_tid = getattr(actor, 'tenant_id', None)
        if actor_tid not in (None, '', 0, '0'):
            tenant = _get_tenant_by_id(actor_tid)
            if tenant is not None and getattr(tenant, 'is_active', True):
                ctx = TenantContext(
                    tenant_id=tenant.id,
                    tenant_slug=getattr(tenant, 'slug', None),
                    source='actor')
                # Org/facility may come from actor if present and belong to tenant.
                ctx.org_id = _scoped_optional_id(actor, 'org_id', 'Organization', ctx.tenant_id)
                ctx.facility_id = _scoped_optional_id(actor, 'facility_id', 'Facility', ctx.tenant_id)
                if has_request_context() and actor is current_user:
                    g._qf_tenant_context = ctx
                return ctx
            # Authenticated but tenant missing/inactive: fail closed.
            ctx = TenantContext(source='actor_invalid')
            if has_request_context() and actor is current_user:
                g._qf_tenant_context = ctx
            return ctx

        # Authenticated user with no tenant assignment: only platform admin may
        # select an explicit tenant context.
        if _is_platform_admin(actor):
            selected = _platform_selected_tenant()
            if selected is not None:
                ctx = TenantContext(tenant_id=selected.id,
                                    tenant_slug=getattr(selected, 'slug', None),
                                    source='platform_admin')
                if has_request_context() and actor is current_user:
                    g._qf_tenant_context = ctx
                return ctx
        ctx = TenantContext(source='actor_unassigned')
        if has_request_context() and actor is current_user:
            g._qf_tenant_context = ctx
        return ctx

    # 2) No authenticated actor. Allow explicit selection only when there is no
    # request user at all (CLI/provisioning scripts set context explicitly via
    # set_tenant_context). Do NOT trust request args/headers for anonymous web
    # requests.
    if not has_request_context():
        tenant = _single_active_tenant()
        if tenant is not None:
            return TenantContext(tenant_id=tenant.id,
                                 tenant_slug=getattr(tenant, 'slug', None),
                                 source='single_active')
    return TenantContext(source='none')


def _platform_selected_tenant():
    # Only header/query args; never form fields.
    raw_id = _request_arg('X-Tenant-ID') or _request_arg('tenant_id')
    if raw_id:
        tenant = _get_tenant_by_id(raw_id)
        if tenant is not None and getattr(tenant, 'is_active', True):
            return tenant
        return None
    slug = _request_arg('X-Tenant-Slug') or _request_arg('tenant_slug')
    if slug:
        tenant = _get_tenant_by_slug(slug)
        if tenant is not None and getattr(tenant, 'is_active', True):
            return tenant
    return None


def _scoped_optional_id(actor, attr, model_name, tenant_id):
    value = getattr(actor, attr, None)
    if value in (None, '', 0, '0'):
        return None
    model = _model(model_name)
    if model is None or not tenant_owned(model):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    try:
        row = db.session.get(model, int(value))
    except (TypeError, ValueError):
        return None
    if row is None:
        return None
    if getattr(row, 'tenant_id', None) != tenant_id:
        return None
    return int(value)


def current_tenant_id(actor=None) -> int | None:
    return resolve_tenant_context(actor).tenant_id


def require_tenant_id(actor=None) -> int:
    tid = current_tenant_id(actor)
    if tid is None:
        raise TenantAccessError('Tenant context is required.')
    return tid


def current_tenant(actor=None):
    tid = current_tenant_id(actor)
    if tid is None:
        return None
    return _get_tenant_by_id(tid)


@contextmanager
def tenant_context(tenant_id=None, tenant_slug=None, actor=None, org_id=None, facility_id=None):
    """Explicit tenant context for CLI/provisioning/tests."""
    prev = getattr(g, '_qf_tenant_context', None) if has_request_context() else None
    tenant = None
    if tenant_id is not None:
        tenant = _get_tenant_by_id(tenant_id)
    elif tenant_slug is not None:
        tenant = _get_tenant_by_slug(tenant_slug)
    if tenant is None and actor is not None:
        ctx = resolve_tenant_context(actor)
    elif tenant is None:
        ctx = TenantContext(source='explicit_none')
    else:
        ctx = TenantContext(tenant_id=tenant.id, tenant_slug=getattr(tenant, 'slug', None),
                            org_id=org_id, facility_id=facility_id, source='explicit')
    token = object()
    if has_request_context():
        g._qf_tenant_context = ctx
    try:
        yield ctx
    finally:
        if has_request_context():
            if prev is None:
                delattr(g, '_qf_tenant_context')
            else:
                g._qf_tenant_context = prev


def scope_query(query, model, actor=None, *, operation='read'):
    """Apply tenant filter to a query. Fail closed for tenant-owned models."""
    if not tenant_owned(model):
        return query
    tid = current_tenant_id(actor)
    if tid is None:
        # Fail closed: return impossible filter.
        return query.filter(getattr(model, 'tenant_id') == -1)
    return query.filter(getattr(model, 'tenant_id') == tid)


def stamp_tenant(obj, actor=None, *, allow_missing=False):
    """Stamp tenant_id on a tenant-owned row if missing.

    Never overwrites an existing tenant_id. If no tenant context is available,
    fails closed unless allow_missing is explicitly set (used only by carefully
    controlled bootstrap paths).
    """
    if obj is None or not tenant_owned(obj.__class__):
        return obj
    existing = getattr(obj, 'tenant_id', None)
    if existing not in (None, '', 0, '0'):
        return obj
    tid = current_tenant_id(actor)
    if tid is None:
        if allow_missing:
            return obj
        raise TenantAccessError('Tenant context is required for tenant-owned writes.')
    obj.tenant_id = tid
    return obj


def assert_tenant_access(record, actor=None, *, operation='read'):
    """Fail closed if record belongs to another tenant."""
    if record is None or not tenant_owned(record.__class__):
        return
    tid = current_tenant_id(actor)
    if tid is None:
        raise TenantAccessError(f'Tenant context is required to {operation} this record.')
    rec_tid = getattr(record, 'tenant_id', None)
    if rec_tid in (None, '', 0, '0'):
        # Legacy unscoped row: treat as inaccessible until migrated.
        raise TenantAccessError(f'Record has no tenant scope and cannot be {operation}.')
    if int(rec_tid) != int(tid):
        raise TenantAccessError(f'Cross-tenant {operation} denied.')


def same_tenant_id(*ids) -> bool:
    clean = [int(i) for i in ids if i not in (None, '', 0, '0')]
    return len(set(clean)) <= 1


def tenant_setting(key: str, default=None, *, tenant_id=None, actor=None):
    """Read a per-tenant setting with fallback to SystemSetting/global default."""
    tid = tenant_id or current_tenant_id(actor)
    Tenant = _model('Tenant')
    if tid is not None and Tenant is not None:
        tenant = _get_tenant_by_id(tid)
        settings = getattr(tenant, 'settings', None) if tenant else None
        if isinstance(settings, dict) and key in settings:
            value = settings.get(key)
            if value not in (None, ''):
                return value
    # Fallback to tenant-scoped SystemSetting table row.
    SystemSetting = _model('SystemSetting')
    if SystemSetting is not None:
        q = SystemSetting.query.filter_by(key=key)
        if tenant_owned(SystemSetting):
            if tid is None:
                row = None
            else:
                q = q.filter_by(tenant_id=tid)
                row = q.first()
        else:
            row = q.first()
        if row is not None and row.value not in (None, ''):
            return row.value
    return default


def scoped_model_query(model, actor=None, *, operation='read'):
    return scope_query(model.query, model, actor, operation=operation)


def get_scoped(model, record_id, actor=None, *, operation='read'):
    """Fetch a record by PK and enforce tenant access."""
    if record_id in (None, '', 0, '0'):
        return None
    try:
        rid = int(record_id)
    except (TypeError, ValueError):
        return None
    row = db.session.get(model, rid)
    if row is None:
        return None
    if tenant_owned(model):
        try:
            assert_tenant_access(row, actor, operation=operation)
        except TenantAccessError:
            return None
    return row


def ensure_default_tenant():
    """Create/return the default tenant for single-tenant migration/bootstrap."""
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    existing = Tenant.query.filter_by(slug=DEFAULT_TENANT_SLUG).first()
    if existing:
        return existing
    row = Tenant(slug=DEFAULT_TENANT_SLUG, name=DEFAULT_TENANT_NAME, is_active=True,
                 settings={})
    db.session.add(row)
    db.session.flush()
    return row


# ---------------------------------------------------------------------------
# Global ORM guard (defense in depth)
# ---------------------------------------------------------------------------

_state_obj = type('_State', (), {'enforce': False, 'bypass': False})()


@contextmanager
def bypass_tenant_enforcement():
    prev = _state_obj.bypass
    _state_obj.bypass = True
    try:
        yield
    finally:
        _state_obj.bypass = prev


def set_global_enforcement(enabled: bool = True):
    _state_obj.enforce = bool(enabled)


def install_global_guard():
    """Install a do_orm_execute guard that fail-closes tenant-owned SELECTs.

    Defense-in-depth for code paths that forgot explicit scoping.
    """
    from sqlalchemy import event
    from sqlalchemy.orm import with_loader_criteria

    if getattr(db, '_qf_tenant_guard_installed', False):
        return

    @event.listens_for(db.session, 'do_orm_execute')
    def _enforce(execute_state):
        if not execute_state.is_select:
            return
        if _state_obj.bypass:
            return
        # Enforce for authenticated web requests by default; also when globally enabled.
        if not _state_obj.enforce:
            if not has_request_context():
                return
            actor = current_user if getattr(current_user, 'is_authenticated', False) else None
            if actor is None:
                return
        tid = current_tenant_id(None)
        tenant_val = int(tid) if tid is not None else -1
        try:
            from hms.services.qf_models import MODELS
            models = list(MODELS.values())
        except Exception:
            models = []
        for model in models:
            try:
                if not tenant_owned(model):
                    continue
                if getattr(model, '__tablename__', None) == 'tenants':
                    continue
                execute_state.statement = execute_state.statement.options(
                    with_loader_criteria(
                        model,
                        lambda cls, _tv=tenant_val: getattr(cls, 'tenant_id') == _tv,
                        include_aliases=True,
                    )
                )
            except Exception:
                continue

    db._qf_tenant_guard_installed = True
