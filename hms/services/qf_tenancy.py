"""Tenant / organisation / facility resolution and row-scope enforcement.

This is the generic multi-tenancy layer for Qrokflow. It resolves the active
tenant from request/env/config, exposes it to the QF context, and enforces
row-level isolation for tenant-owned models.

Resolution order (first match wins):
1. explicit request header: ``X-Tenant-Slug`` or ``X-Tenant-ID``
2. request subdomain (left-most label, when it is not a reserved host label)
3. environment / config: ``QF_TENANT`` or ``QF_DEFAULT_TENANT``
4. the default tenant row (``is_default``) or the only active tenant

The resolved values are stored on ``flask.g`` as ``qf_tenant``, ``qf_org`` and
``qf_facility`` and surfaced to Qrokflow as ``context.tenant``,
``context.org`` and ``context.facility``.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from flask import g, has_request_context, request

from hms.extensions import db


RESERVED_SUBDOMAINS = {'www', 'app', 'api', 'admin', 'localhost'}


class TenantError(Exception):
    """Tenant resolution or isolation failure."""


class TenantIsolationError(TenantError):
    """A cross-tenant read or write was attempted."""


@dataclass
class TenantContext:
    tenant: object | None = None
    organisation: object | None = None
    facility: object | None = None

    @property
    def tenant_id(self):
        return getattr(self.tenant, 'id', None)

    @property
    def organisation_id(self):
        return getattr(self.organisation, 'id', None)

    @property
    def facility_id(self):
        return getattr(self.facility, 'id', None)

    def as_dict(self):
        return {
            'tenant': self.tenant,
            'org': self.organisation,
            'facility': self.facility,
            'tenant_id': self.tenant_id,
            'org_id': self.organisation_id,
            'facility_id': self.facility_id,
        }


def _model(name):
    from hms.services.qf_models import get_model
    return get_model(name)


def tenant_model():
    return _model('Tenant') or _model('Tenants')


def organisation_model():
    return _model('Organisation') or _model('Organisations')


def facility_model():
    return _model('Facility') or _model('Facilities')


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _header(name):
    if not has_request_context():
        return None
    return _clean(request.headers.get(name))


def _arg(name):
    if not has_request_context():
        return None
    return _clean(request.args.get(name)) or _clean(request.form.get(name))


def _subdomain():
    if not has_request_context():
        return None
    host = (request.host or '').split(':', 1)[0].strip().lower()
    if not host or host in ('localhost', '127.0.0.1'):
        return None
    parts = [p for p in host.split('.') if p]
    if len(parts) < 3:
        return None
    candidate = parts[0]
    if candidate in RESERVED_SUBDOMAINS:
        return None
    return candidate


def _configured_slug():
    for key in ('QF_TENANT', 'QF_DEFAULT_TENANT', 'DEFAULT_TENANT_SLUG'):
        value = _clean(os.environ.get(key))
        if value:
            return value
    try:
        from flask import current_app
        for key in ('QF_TENANT', 'QF_DEFAULT_TENANT', 'DEFAULT_TENANT_SLUG'):
            value = _clean(current_app.config.get(key))
            if value:
                return value
    except Exception:
        pass
    return None


def _find_tenant(slug=None, tenant_id=None):
    Tenant = tenant_model()
    if Tenant is None:
        return None
    query = Tenant.query.filter_by(is_active=True)
    if tenant_id not in (None, ''):
        try:
            return query.filter_by(id=int(tenant_id)).first()
        except (TypeError, ValueError):
            return None
    if slug:
        return query.filter_by(slug=str(slug)).first()
    # fall back to default / only tenant
    tenant = query.filter_by(is_default=True).order_by(Tenant.id.asc()).first()
    if tenant is not None:
        return tenant
    rows = query.order_by(Tenant.id.asc()).limit(2).all()
    if len(rows) == 1:
        return rows[0]
    return None


def _find_org(tenant_id, org_id=None, org_code=None):
    Org = organisation_model()
    if Org is None or not tenant_id:
        return None
    query = Org.query.filter_by(tenant_id=int(tenant_id), is_active=True)
    if org_id not in (None, ''):
        try:
            return query.filter_by(id=int(org_id)).first()
        except (TypeError, ValueError):
            return None
    if org_code:
        return query.filter_by(code=str(org_code)).first()
    return query.order_by(Org.id.asc()).first()


def _find_facility(tenant_id, facility_id=None, facility_code=None, org_id=None):
    Facility = facility_model()
    if Facility is None or not tenant_id:
        return None
    query = Facility.query.filter_by(tenant_id=int(tenant_id), is_active=True)
    if org_id not in (None, ''):
        try:
            query = query.filter_by(organisation_id=int(org_id))
        except (TypeError, ValueError):
            return None
    if facility_id not in (None, ''):
        try:
            return query.filter_by(id=int(facility_id)).first()
        except (TypeError, ValueError):
            return None
    if facility_code:
        return query.filter_by(code=str(facility_code)).first()
    return query.order_by(Facility.id.asc()).first()


def resolve_tenant_context(*, required=False):
    """Resolve the active tenant/org/facility for the current request/env."""
    tenant_id = _header('X-Tenant-ID') or _arg('tenant_id')
    slug = _header('X-Tenant-Slug') or _arg('tenant_slug') or _subdomain() or _configured_slug()
    tenant = _find_tenant(slug=slug, tenant_id=tenant_id)
    if tenant is None and required:
        raise TenantError('Tenant context is required but no active tenant was resolved.')
    org_id = _header('X-Org-ID') or _arg('org_id')
    org_code = _header('X-Org-Code') or _arg('org_code')
    facility_id = _header('X-Facility-ID') or _arg('facility_id')
    facility_code = _header('X-Facility-Code') or _arg('facility_code')
    org = _find_org(getattr(tenant, 'id', None), org_id=org_id, org_code=org_code)
    facility = _find_facility(getattr(tenant, 'id', None), facility_id=facility_id,
                              facility_code=facility_code,
                              org_id=getattr(org, 'id', None))
    return TenantContext(tenant=tenant, organisation=org, facility=facility)


def current_tenant_context(*, refresh=False, required=False):
    # Respect explicit context set on g (scripts/provisioning/tests).
    try:
        cached = getattr(g, 'qf_tenant_context', None)
    except Exception:
        cached = None
    if not refresh and cached is not None:
        return cached
    if has_request_context():
        ctx = resolve_tenant_context(required=required)
        g.qf_tenant_context = ctx
        g.qf_tenant = ctx.tenant
        g.qf_org = ctx.organisation
        g.qf_facility = ctx.facility
        return ctx
    ctx = resolve_tenant_context(required=required)
    try:
        g.qf_tenant_context = ctx
        g.qf_tenant = ctx.tenant
        g.qf_org = ctx.organisation
        g.qf_facility = ctx.facility
    except Exception:
        pass
    return ctx


def current_tenant(*, refresh=False, required=False):
    return current_tenant_context(refresh=refresh, required=required).tenant


def current_org(*, refresh=False):
    return current_tenant_context(refresh=refresh).organisation


def current_facility(*, refresh=False):
    return current_tenant_context(refresh=refresh).facility


def tenant_context_dict(*, refresh=False, required=False):
    return current_tenant_context(refresh=refresh, required=required).as_dict()


def apply_request_context():
    """Flask before_request hook."""
    try:
        current_tenant_context(refresh=False, required=False)
    except Exception:
        # Do not break public/health endpoints because of tenant lookup issues;
        # enforcement happens at query/command boundaries.
        if has_request_context():
            g.qf_tenant_context = TenantContext(None, None, None)
            g.qf_tenant = None
            g.qf_org = None
            g.qf_facility = None


def model_has_tenant(model) -> bool:
    return model is not None and hasattr(model, 'tenant_id')


def require_tenant_id(*, allow_missing=False):
    ctx = current_tenant_context(required=False)
    tenant_id = ctx.tenant_id
    if tenant_id is None and not allow_missing:
        raise TenantIsolationError(
            'Tenant context is required for this operation.')
    return tenant_id


def scope_query(model, query, tenant_id=None):
    """Apply tenant filter to a SQLAlchemy query when the model is tenant-owned."""
    if not model_has_tenant(model):
        return query
    if tenant_id is None:
        tenant_id = require_tenant_id()
    return query.filter(getattr(model, 'tenant_id') == int(tenant_id))


def ensure_record_tenant(record, tenant_id=None, *, action='access'):
    """Fail closed when a record belongs to another tenant."""
    if record is None or not hasattr(record, 'tenant_id'):
        return record
    if tenant_id is None:
        tenant_id = require_tenant_id()
    record_tid = getattr(record, 'tenant_id', None)
    if record_tid is None or int(record_tid) != int(tenant_id):
        raise TenantIsolationError(
            f'Cross-tenant {action} denied for this record.')
    return record


def assign_tenant(record, tenant_id=None):
    if record is None or not hasattr(record, 'tenant_id'):
        return record
    if tenant_id is None:
        tenant_id = require_tenant_id()
    if getattr(record, 'tenant_id', None) in (None, ''):
        setattr(record, 'tenant_id', int(tenant_id))
    else:
        # Never silently move a record across tenants.
        ensure_record_tenant(record, tenant_id, action='write')
    return record


def validate_cross_tenant_references(record, tenant_id=None):
    """Reject foreign-key references that point to another tenant's rows.

    This is a generic fail-closed guard used by native command execution.
    """
    if record is None:
        return
    model = record.__class__
    if not hasattr(model, 'tenant_id'):
        return
    if tenant_id is None:
        tenant_id = require_tenant_id()
    mapper = getattr(model, '__mapper__', None)
    if mapper is None:
        return
    for column in mapper.columns:
        if column.name in ('tenant_id', 'id'):
            continue
        if not column.name.endswith('_id'):
            continue
        value = getattr(record, column.name, None)
        if value in (None, ''):
            continue
        for fk in column.foreign_keys:
            target_table = fk.column.table
            target_name = target_table.name
            if target_name == 'tenants':
                continue
            # resolve target model by table name
            target_model = _model_for_table(target_name)
            if target_model is None or not hasattr(target_model, 'tenant_id'):
                continue
            try:
                target = db.session.get(target_model, int(value))
            except Exception:
                target = None
            if target is None:
                # let normal FK/validation handle missing rows
                continue
            target_tid = getattr(target, 'tenant_id', None)
            if target_tid is None:
                # Legacy unmigrated row: allow only for default tenant.
                try:
                    from hms.services.qf_tenancy import current_tenant_context
                    cur = current_tenant_context().tenant
                    if cur is not None and getattr(cur, 'is_default', False) and int(getattr(cur, 'id', 0)) == int(tenant_id):
                        continue
                except Exception:
                    pass
                raise TenantIsolationError(
                    'Cross-tenant reference denied for this record.')
            if int(target_tid) != int(tenant_id):
                raise TenantIsolationError(
                    'Cross-tenant reference denied for this record.')


def _model_for_table(table_name):
    from hms.services.qf_models import get_model, _class_name
    # try class name
    model = get_model(_class_name(table_name))
    if model is not None and getattr(model, '__tablename__', None) == table_name:
        return model
    # fallback: scan registry
    from hms.services.qf_models import MODELS
    for m in MODELS.values():
        if getattr(m, '__tablename__', None) == table_name:
            return m
    return None


def ensure_default_tenant(*, name='Default Tenant', slug='default'):
    """Ensure a default tenant exists and return it."""
    Tenant = tenant_model()
    if Tenant is None:
        raise TenantError('Tenant model is not available. Run migrations/schema load first.')
    tenant = Tenant.query.filter_by(slug=slug).first()
    if tenant is None:
        tenant = Tenant.query.filter_by(is_default=True).order_by(Tenant.id.asc()).first()
    if tenant is None:
        tenant = Tenant(name=name, slug=slug, is_active=True, is_default=True,
                        settings={})
        db.session.add(tenant)
        db.session.flush()
    else:
        changed = False
        if not tenant.is_active:
            tenant.is_active = True
            changed = True
        if not tenant.is_default:
            # only mark default if there is no other default
            other = Tenant.query.filter(Tenant.id != tenant.id, Tenant.is_default.is_(True)).first()
            if other is None:
                tenant.is_default = True
                changed = True
        if changed:
            db.session.flush()
    return tenant


def backfill_tenant_id(tenant_id):
    """Assign tenant_id to existing rows that have no tenant.

    This is the legacy single-tenant migration path. It is idempotent and only
    fills NULL/empty tenant_id values.
    """
    from sqlalchemy import inspect, text

    updated = {}
    inspector = inspect(db.engine)
    table_names = set(inspector.get_table_names())
    for table_name in sorted(table_names):
        try:
            cols = {c['name'] for c in inspector.get_columns(table_name)}
        except Exception:
            continue
        if 'tenant_id' not in cols or table_name == 'tenants':
            continue
        try:
            result = db.session.execute(
                text(f'UPDATE "{table_name}" SET tenant_id = :tid WHERE tenant_id IS NULL'),
                {'tid': int(tenant_id)})
            if result.rowcount:
                updated[table_name] = int(result.rowcount)
        except Exception:
            # Keep going; table may be engine-managed or incompatible.
            db.session.rollback()
    if updated:
        db.session.commit()
    return updated


def provision_tenant(*, name, slug, admin_username=None, admin_email=None,
                     admin_password=None, admin_first_name='Tenant',
                     admin_last_name='Admin', make_default=False):
    """Create a tenant with default org/facility and optional admin user."""
    Tenant = tenant_model()
    Org = organisation_model()
    Facility = facility_model()
    if Tenant is None:
        raise TenantError('Tenant model is unavailable.')
    existing = Tenant.query.filter_by(slug=slug).first()
    if existing:
        raise TenantError(f'Tenant slug {slug!r} already exists.')
    tenant = Tenant(name=name, slug=slug, is_active=True, is_default=bool(make_default),
                    settings={})
    db.session.add(tenant)
    db.session.flush()

    org = None
    if Org is not None:
        org = Org(tenant_id=tenant.id, name=f'{name} Organisation',
                  code=f'{slug}-org'.upper()[:80], is_active=True, settings={})
        db.session.add(org)
        db.session.flush()
    facility = None
    if Facility is not None:
        facility = Facility(tenant_id=tenant.id,
                            organisation_id=getattr(org, 'id', None),
                            name=f'{name} Facility',
                            code=f'{slug}-facility'.upper()[:80],
                            facility_type='default',
                            is_active=True, settings={})
        db.session.add(facility)
        db.session.flush()

    # Seed default roles/catalogs for tenant by scoping current context.
    from flask import has_app_context
    if not has_app_context():
        raise TenantError('Tenant provisioning requires an application context.')
    g.qf_tenant_context = TenantContext(tenant=tenant, organisation=org, facility=facility)
    g.qf_tenant = tenant
    g.qf_org = org
    g.qf_facility = facility

    # Seed default roles for this tenant.
    Role = _model('Role')
    if Role is not None:
        try:
            from hms.services.qf_permission_catalog import (
                DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS, DB_ADMIN_ROLES)
            for name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
                q = Role.query.filter_by(name=name)
                if hasattr(Role, 'tenant_id'):
                    q = q.filter_by(tenant_id=tenant.id)
                role = q.first()
                if not role:
                    role = Role(name=name, is_system_role=True,
                                table_permissions={}, module_permissions={})
                    if hasattr(role, 'tenant_id'):
                        role.tenant_id = tenant.id
                    db.session.add(role)
                role.description = ROLE_DESCRIPTIONS.get(name, getattr(role, 'description', None))
                role.permissions = {p: True for p in sorted(permission_names)}
                role.is_db_admin = name in DB_ADMIN_ROLES
                role.is_system_role = True
            db.session.flush()
        except Exception:
            pass

    # Seed catalogs for this tenant.
    try:
        from hms.services.qf_catalogs import ensure_catalogs
        ensure_catalogs()
        db.session.flush()
    except Exception:
        db.session.rollback()
        # Retry once in a clean state.
        try:
            ensure_catalogs()
            db.session.flush()
        except Exception:
            pass

    user = None
    if admin_username and admin_password:
        User = _model('User')
        Role = _model('Role')
        if User is None:
            raise TenantError('User model is unavailable.')
        existing_user = User.query.filter_by(tenant_id=tenant.id, username=admin_username).first()
        if existing_user:
            user = existing_user
        else:
            admin_role = None
            if Role is not None:
                admin_role = Role.query.filter_by(tenant_id=tenant.id, name='Admin').first()
                if admin_role is None:
                    admin_role = Role.query.filter_by(name='Admin').first()
            from werkzeug.security import generate_password_hash
            user = User(tenant_id=tenant.id,
                        username=admin_username,
                        email=admin_email or f'{admin_username}@{slug}.local',
                        password_hash=generate_password_hash(admin_password),
                        first_name=admin_first_name,
                        last_name=admin_last_name,
                        role_id=getattr(admin_role, 'id', None),
                        active=True)
            db.session.add(user)
            db.session.flush()

    db.session.commit()
    return {'tenant': tenant, 'organisation': org, 'facility': facility, 'admin_user': user}
