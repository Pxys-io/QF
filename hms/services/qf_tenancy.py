"""Tenant / organisation / facility resolution and enforcement.

Security model (issue #3 + maintainer review):
- An authenticated user's tenant is authoritative. Request-supplied tenant
  selectors (header/query/form/subdomain) may NEVER override it.
- Unauthenticated requests may resolve a tenant only from safe deployment config
  (env/default/subdomain when explicitly configured). This allows tenant-scoped
  login screens without letting a caller hop tenants by crafting a header.
- Cross-tenant record access fails closed with a friendly error.
- Missing tenant context for tenant-owned operations fails closed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from flask import g, has_request_context, request
from flask_login import current_user

from hms.extensions import db


class TenantContextError(Exception):
    """Raised when tenant context is missing or a cross-tenant access is attempted."""


TENANT_OWNED_EXCEPT = {
    # The tenant row is the root identity record; it is selected by id/slug,
    # not by tenant_id.
    'tenants',
}

# Tables that are global platform metadata (no tenant_id). Keep empty by default:
# issue #3 requires tenant_id on every tenant-owned table; only the root tenant
# table is exempt.
GLOBAL_TABLES = set(TENANT_OWNED_EXCEPT)


@dataclass
class TenantContext:
    tenant_id: int | None = None
    tenant_slug: str | None = None
    org_id: int | None = None
    facility_id: int | None = None
    source: str = 'none'

    @property
    def tenant(self):
        return _get_model('Tenant', self.tenant_id)

    @property
    def org(self):
        return _get_model('Organization', self.org_id)

    @property
    def facility(self):
        return _get_model('Facility', self.facility_id)

    def as_dict(self):
        return {
            'tenant_id': self.tenant_id,
            'tenant_slug': self.tenant_slug,
            'org_id': self.org_id,
            'facility_id': self.facility_id,
            'source': self.source,
        }


def _get_model(name: str, pk):
    if pk in (None, ''):
        return None
    try:
        from hms.services.qf_models import get_model
        model = get_model(name)
        return db.session.get(model, int(pk)) if model is not None else None
    except Exception:
        return None


def _model(name: str):
    from hms.services.qf_models import get_model
    m = get_model(name)
    if m is not None:
        return m
    # schema-generated models use pluralized class names (tenants -> Tenants)
    aliases = {
        'Tenant': 'Tenants',
        'Organization': 'Organizations',
        'Facility': 'Facilities',
        'Tenants': 'Tenant',
        'Organizations': 'Organization',
        'Facilities': 'Facility',
    }
    alt = aliases.get(name)
    return get_model(alt) if alt else None


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _int(value):
    try:
        if value in (None, '', False):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _default_tenant_slug():
    return _clean(os.environ.get('QF_DEFAULT_TENANT_SLUG') or os.environ.get('QF_TENANT_SLUG'))


def _default_tenant_id():
    return _int(os.environ.get('QF_DEFAULT_TENANT_ID') or os.environ.get('QF_TENANT_ID'))


def _subdomain_tenant_slug(hostname: str | None):
    hostname = _clean(hostname)
    if not hostname:
        return None
    # Ignore plain localhost/IPs.
    host = hostname.split(':', 1)[0].lower()
    if host in ('localhost', '127.0.0.1', '::1'):
        return None
    parts = host.split('.')
    if len(parts) < 3:
        return None
    sub = parts[0]
    if sub in ('www', 'app'):
        return None
    return sub


def _resolve_tenant_record(*, tenant_id=None, slug=None):
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    if tenant_id not in (None, ''):
        row = db.session.get(Tenant, _int(tenant_id))
        if row is not None and getattr(row, 'is_active', True):
            return row
        return None
    if slug:
        row = Tenant.query.filter_by(slug=str(slug).strip()).first()
        if row is not None and getattr(row, 'is_active', True):
            return row
    return None


def _resolve_org_record(tenant_id, *, org_id=None, slug=None):
    Org = _model('Organization')
    if Org is None or tenant_id in (None, ''):
        return None
    query = Org.query.filter_by(tenant_id=int(tenant_id))
    if org_id not in (None, ''):
        row = query.filter_by(id=_int(org_id)).first()
        return row if row is not None and getattr(row, 'is_active', True) else None
    if slug:
        row = query.filter_by(slug=str(slug).strip()).first()
        return row if row is not None and getattr(row, 'is_active', True) else None
    # Default to first active org for tenant.
    row = query.filter_by(is_active=True).order_by(Org.id.asc()).first()
    return row


def _resolve_facility_record(tenant_id, *, facility_id=None, slug=None, org_id=None):
    Facility = _model('Facility')
    if Facility is None or tenant_id in (None, ''):
        return None
    query = Facility.query.filter_by(tenant_id=int(tenant_id))
    if org_id not in (None, ''):
        query = query.filter_by(organization_id=_int(org_id))
    if facility_id not in (None, ''):
        row = query.filter_by(id=_int(facility_id)).first()
        return row if row is not None and getattr(row, 'is_active', True) else None
    if slug:
        row = query.filter_by(slug=str(slug).strip()).first()
        return row if row is not None and getattr(row, 'is_active', True) else None
    row = query.filter_by(is_active=True).order_by(Facility.id.asc()).first()
    return row


def _request_selector(name: str):
    """Read a tenant selector from request args only (not form/json).

    This is intentionally narrow. It is NEVER used to override an authenticated
    user's tenant. It is only a hint for unauthenticated flows when no safer
    config is present.
    """
    if not has_request_context():
        return None
    return _clean(request.args.get(name))


def resolve_request_tenant() -> TenantContext:
    """Resolve tenant context for the current request.

    Authenticated user tenant is authoritative and fail-closed.
    """
    # Authenticated user pins the tenant.
    try:
        authenticated = current_user.is_authenticated
    except Exception:
        authenticated = False
    if authenticated:
        tenant_id = _int(getattr(current_user, 'tenant_id', None))
        if tenant_id is None:
            # Fail closed: an authenticated user without tenant scope must not
            # see tenant-owned data.
            return TenantContext(source='authenticated-missing-tenant')
        tenant = _resolve_tenant_record(tenant_id=tenant_id)
        if tenant is None:
            return TenantContext(source='authenticated-invalid-tenant')
        org = _resolve_org_record(tenant.id)
        facility = _resolve_facility_record(tenant.id, org_id=getattr(org, 'id', None))
        # Allow org/facility narrowing only within the user's own tenant.
        if has_request_context():
            req_org = _int(request.args.get('org_id'))
            req_fac = _int(request.args.get('facility_id'))
            if req_org is not None:
                cand = _resolve_org_record(tenant.id, org_id=req_org)
                if cand is not None:
                    org = cand
            if req_fac is not None:
                cand = _resolve_facility_record(tenant.id, facility_id=req_fac,
                                                org_id=getattr(org, 'id', None))
                if cand is not None:
                    facility = cand
                    if getattr(facility, 'organization_id', None):
                        org = _resolve_org_record(tenant.id, org_id=facility.organization_id) or org
        return TenantContext(
            tenant_id=tenant.id,
            tenant_slug=getattr(tenant, 'slug', None),
            org_id=getattr(org, 'id', None) if org else None,
            facility_id=getattr(facility, 'id', None) if facility else None,
            source='authenticated-user',
        )

    # Unauthenticated: safe deployment/config resolution only.
    tenant = None
    source = 'none'
    slug = _default_tenant_slug()
    tenant_id = _default_tenant_id()
    if tenant_id is not None:
        tenant = _resolve_tenant_record(tenant_id=tenant_id)
        source = 'env-id'
    if tenant is None and slug:
        tenant = _resolve_tenant_record(slug=slug)
        source = 'env-slug'
    if tenant is None and has_request_context():
        host_slug = _subdomain_tenant_slug(request.host)
        if host_slug:
            tenant = _resolve_tenant_record(slug=host_slug)
            source = 'subdomain'
    # Last resort for single-tenant installs / bootstrap: if exactly one active
    # tenant exists, use it. (No cross-tenant ambiguity.)
    if tenant is None:
        Tenant = _model('Tenant')
        if Tenant is not None:
            try:
                rows = Tenant.query.filter_by(is_active=True).order_by(Tenant.id.asc()).limit(2).all()
            except Exception:
                rows = []
            if len(rows) == 1:
                tenant = rows[0]
                source = 'single-active-tenant'

    if tenant is None:
        return TenantContext(source=source)
    org = _resolve_org_record(tenant.id)
    facility = _resolve_facility_record(tenant.id, org_id=getattr(org, 'id', None))
    return TenantContext(
        tenant_id=tenant.id,
        tenant_slug=getattr(tenant, 'slug', None),
        org_id=getattr(org, 'id', None) if org else None,
        facility_id=getattr(facility, 'id', None) if facility else None,
        source=source,
    )


def current_tenant_context() -> TenantContext:
    ctx = getattr(g, 'qf_tenant_context', None)
    if ctx is not None:
        return ctx
    # Resolve (works both in request and app/CLI contexts). In request context
    # this respects authenticated-user authority; outside requests it falls back
    # to env/config/single-active-tenant for bootstrap/scripts.
    try:
        ctx = resolve_request_tenant()
    except Exception:
        ctx = TenantContext(source='resolution-error')
    try:
        g.qf_tenant_context = ctx
    except Exception:
        pass
    return ctx


def set_tenant_context(ctx: TenantContext) -> TenantContext:
    g.qf_tenant_context = ctx
    return ctx


def clear_tenant_context() -> None:
    if has_request_context():
        g.pop('qf_tenant_context', None)


def current_tenant_id() -> int | None:
    return current_tenant_context().tenant_id


def tenants_bootstrapped() -> bool:
    """True when tenancy is in use (tenant table exists and has rows).

    During first bootstrap on a fresh DB before tenant provisioning, we allow
    legacy unscoped behavior so reset-db/seed can create the initial tenant.
    """
    Tenant = _model('Tenant')
    if Tenant is None:
        return False
    try:
        return db.session.query(Tenant.id).first() is not None
    except Exception:
        return False


def tenant_enforcement_required() -> bool:
    # Enforce whenever tenants exist. If no tenants exist yet, we're in
    # bootstrap/legacy mode.
    return tenants_bootstrapped()


def require_tenant_id() -> int:
    tenant_id = current_tenant_id()
    if tenant_id is None:
        if tenant_enforcement_required():
            raise TenantContextError('Tenant context is required for this action.')
        return 0
    return tenant_id


def model_has_tenant_id(model) -> bool:
    if model is None:
        return False
    table = getattr(model, '__table__', None)
    if table is None:
        return False
    if table.name in GLOBAL_TABLES:
        return False
    return 'tenant_id' in table.c


def is_tenant_owned_model(model) -> bool:
    return model_has_tenant_id(model)


def scope_query(query, model, *, tenant_id=None):
    """Apply tenant filter when the model is tenant-owned. Fail closed."""
    if not is_tenant_owned_model(model):
        return query
    tid = tenant_id if tenant_id is not None else current_tenant_id()
    if tid is None:
        # Fail closed: no tenant context means no tenant-owned rows.
        return query.filter(getattr(model, 'tenant_id') == -1)
    return query.filter(getattr(model, 'tenant_id') == int(tid))


def get_tenant_scoped(model, pk, *, tenant_id=None):
    """Fetch a record by PK within the current tenant. Returns None when missing/cross-tenant."""
    if pk in (None, ''):
        return None
    try:
        pk_int = int(pk)
    except (TypeError, ValueError):
        return None
    if not is_tenant_owned_model(model):
        return db.session.get(model, pk_int)
    tid = tenant_id if tenant_id is not None else current_tenant_id()
    if tid is None:
        return None
    return db.session.query(model).filter(
        getattr(model, 'id') == pk_int,
        getattr(model, 'tenant_id') == int(tid),
    ).first()


def assert_same_tenant(record, *, tenant_id=None, label='record'):
    if record is None:
        return None
    model = record.__class__
    if not is_tenant_owned_model(model):
        return record
    tid = tenant_id if tenant_id is not None else current_tenant_id()
    if tid is None or _int(getattr(record, 'tenant_id', None)) != int(tid):
        raise TenantContextError(f'Cross-tenant {label} access is not allowed.')
    return record


def stamp_tenant(record, *, tenant_id=None):
    model = record.__class__
    if not is_tenant_owned_model(model):
        return record
    tid = tenant_id if tenant_id is not None else require_tenant_id()
    current = getattr(record, 'tenant_id', None)
    if current in (None, ''):
        setattr(record, 'tenant_id', int(tid))
    elif _int(current) != int(tid):
        raise TenantContextError('Cross-tenant record assignment is not allowed.')
    return record


def tenant_context_for_actor(actor=None) -> TenantContext:
    """Resolve context for an action/query actor (user-like object)."""
    if actor is not None and getattr(actor, 'is_authenticated', False):
        tenant_id = _int(getattr(actor, 'tenant_id', None))
        if tenant_id is None:
            return TenantContext(source='actor-missing-tenant')
        tenant = _resolve_tenant_record(tenant_id=tenant_id)
        if tenant is None:
            return TenantContext(source='actor-invalid-tenant')
        org = _resolve_org_record(tenant.id)
        facility = _resolve_facility_record(tenant.id, org_id=getattr(org, 'id', None))
        return TenantContext(tenant_id=tenant.id,
                             tenant_slug=getattr(tenant, 'slug', None),
                             org_id=getattr(org, 'id', None) if org else None,
                             facility_id=getattr(facility, 'id', None) if facility else None,
                             source='actor')
    return current_tenant_context()

def execution_context(actor=None, **extra) -> dict:
    ctx = tenant_context_for_actor(actor)
    base = {
        'actor': actor,
        'tenant_id': ctx.tenant_id,
        'tenant_slug': ctx.tenant_slug,
        'org_id': ctx.org_id,
        'facility_id': ctx.facility_id,
        'tenant': ctx.as_dict(),
        'org': {'id': ctx.org_id} if ctx.org_id else None,
        'facility': {'id': ctx.facility_id} if ctx.facility_id else None,
    }
    base.update(extra)
    return base


def _single_active_tenant_id():
    Tenant = _model('Tenant')
    if Tenant is None:
        return None
    try:
        rows = Tenant.query.filter_by(is_active=True).order_by(Tenant.id.asc()).limit(2).all()
    except Exception:
        return None
    if len(rows) == 1:
        return int(rows[0].id)
    return None


def stamp_new_objects(session, flush_context=None, instances=None):
    # Best-effort tenant stamping for ORM inserts.
    # Keeps direct ORM creates safe when a tenant context is active.
    # Does not override an explicitly set tenant_id.
    try:
        tid = current_tenant_id()
    except Exception:
        tid = None
    if tid is None:
        # Outside request context (tests/scripts), fall back to the sole active
        # tenant when unambiguous.
        tid = _single_active_tenant_id()
    if tid is None:
        return
    for obj in list(session.new):
        try:
            if not is_tenant_owned_model(obj.__class__):
                continue
            if getattr(obj, 'tenant_id', None) in (None, ''):
                setattr(obj, 'tenant_id', int(tid))
        except Exception:
            continue


def register_tenant_listeners():
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    if getattr(register_tenant_listeners, '_done', False):
        return
    event.listen(Session, 'before_flush', stamp_new_objects)
    register_tenant_listeners._done = True


def scoped_execution_context(context: dict | None = None) -> dict:
    """Ensure a query/command context carries tenant scope."""
    context = dict(context or {})
    actor = context.get('actor')
    ctx = tenant_context_for_actor(actor)
    context.setdefault('tenant_id', ctx.tenant_id)
    context.setdefault('tenant_slug', ctx.tenant_slug)
    context.setdefault('org_id', ctx.org_id)
    context.setdefault('facility_id', ctx.facility_id)
    context.setdefault('tenant', ctx.as_dict())
    context.setdefault('org', {'id': ctx.org_id} if ctx.org_id else None)
    context.setdefault('facility', {'id': ctx.facility_id} if ctx.facility_id else None)
    return context
