"""Tenant resolution and fail-closed scoping helpers.

Tenant context is derived ONLY from the authenticated user record. Request
headers, query arguments and form values are never trusted for tenant
selection because they allow cross-tenant access by crafted requests.
"""
from __future__ import annotations

from flask import g, has_request_context
from flask_login import current_user

from hms.services.qf_models import get_model


class TenancyError(Exception):
    """Tenant context is missing or invalid."""


def _actor(actor=None):
    if actor is not None:
        return actor
    try:
        if current_user and getattr(current_user, 'is_authenticated', False):
            return current_user
    except Exception:
        return None
    return None


def _default_tenant_id_cached():
    if has_request_context():
        cached = getattr(g, '_default_tenant_id', None)
        if cached is not None:
            return cached or None
    try:
        Tenant = get_model('Tenants') or get_model('Tenant')
        if Tenant is None:
            return None
        row = Tenant.query.filter_by(is_default=True).first()
        if row is None:
            row = Tenant.query.order_by(Tenant.id.asc()).first()
        value = row.id if row is not None else 0
    except Exception:
        value = 0
    if has_request_context():
        g._default_tenant_id = value
    return value or None


def actor_tenant_id(actor=None) -> int | None:
    """Return the tenant id bound to the authenticated actor.

    Legacy users with no tenant_id are mapped to the default tenant so
    single-tenant deployments and existing tests remain compatible while
    explicit tenant bindings remain fail-closed.
    """
    user = _actor(actor)
    if user is None:
        return None
    tenant_id = getattr(user, 'tenant_id', None)
    if tenant_id in (None, '', False):
        # Authenticated but unbound (legacy) -> default tenant.
        return _default_tenant_id_cached()
    try:
        return int(tenant_id)
    except (TypeError, ValueError):
        return None


def require_tenant_id(actor=None) -> int:
    tenant_id = actor_tenant_id(actor)
    if tenant_id is None:
        raise TenancyError('Tenant context is required.')
    return tenant_id


def _get(model_name: str, record_id):
    Model = get_model(model_name)
    if Model is None:
        # try plural/singular variants
        variants = {
            'Tenant': 'Tenants', 'Tenants': 'Tenant',
            'Organisation': 'Organisations', 'Organisations': 'Organisation',
            'Facility': 'Facilities', 'Facilities': 'Facility',
        }
        alt = variants.get(model_name)
        if alt:
            Model = get_model(alt)
    if Model is None or record_id in (None, '', False):
        return None
    try:
        return Model.query.get(int(record_id))
    except Exception:
        return None


def current_tenant(actor=None):
    tenant_id = actor_tenant_id(actor)
    return _get('Tenant', tenant_id)


def current_org(actor=None):
    user = _actor(actor)
    return _get('Organisation', getattr(user, 'org_id', None)) if user else None


def current_facility(actor=None):
    user = _actor(actor)
    return _get('Facility', getattr(user, 'facility_id', None)) if user else None


def tenant_context(actor=None) -> dict:
    """Context payload exposed to QF pages/queries/commands."""
    user = _actor(actor)
    tenant = current_tenant(user)
    org = current_org(user)
    facility = current_facility(user)
    return {
        'tenant_id': actor_tenant_id(user),
        'tenant': {
            'id': tenant.id,
            'name': tenant.name,
            'slug': tenant.slug,
        } if tenant else None,
        'org_id': getattr(user, 'org_id', None) if user else None,
        'org': {
            'id': org.id,
            'name': org.name,
            'slug': org.slug,
        } if org else None,
        'facility_id': getattr(user, 'facility_id', None) if user else None,
        'facility': {
            'id': facility.id,
            'name': facility.name,
            'slug': facility.slug,
        } if facility else None,
    }


def bind_request_tenant(actor=None) -> dict:
    """Store tenant context on flask.g for the current request.

    The value is derived only from the authenticated user.
    """
    ctx = tenant_context(actor)
    if has_request_context():
        g.tenant_id = ctx.get('tenant_id')
        g.tenant = ctx.get('tenant')
        g.org_id = ctx.get('org_id')
        g.org = ctx.get('org')
        g.facility_id = ctx.get('facility_id')
        g.facility = ctx.get('facility')
        g.tenant_context = ctx
    return ctx


def request_tenant_id() -> int | None:
    if has_request_context():
        value = getattr(g, 'tenant_id', None)
        if value not in (None, '', False):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return actor_tenant_id(None)


def scoped_tenant_id(actor=None) -> int | None:
    """Tenant id for data scoping.

    Prefer the bound request context (which itself came from the user),
    then fall back to the actor. Never reads request parameters.
    """
    tid = request_tenant_id() if actor is None else None
    if tid is not None:
        return tid
    return actor_tenant_id(actor)


def model_has_tenant(model) -> bool:
    return hasattr(model, 'tenant_id')


def _bypass():
    if has_request_context():
        return bool(getattr(g, 'tenant_bypass', False))
    return False


def system_scope():
    """Context manager for trusted system operations (migrations/seed/provisioning).

    Never controlled by request input.
    """
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        if has_request_context():
            old = getattr(g, 'tenant_bypass', False)
            g.tenant_bypass = True
            try:
                yield
            finally:
                g.tenant_bypass = old
        else:
            yield
    return _ctx()


def scope_query(query, model, actor=None, tenant_id=None):
    """Apply tenant filter when the model is tenant-owned.

    Fails closed for authenticated request contexts without a tenant. Allows
    trusted system/CLI contexts (no request context) so migrations and
    provisioning can operate.
    """
    if not model_has_tenant(model):
        return query
    if _bypass():
        return query
    tid = tenant_id if tenant_id is not None else scoped_tenant_id(actor)
    if tid is None:
        if has_request_context():
            # Fail closed for authenticated users with no tenant binding.
            try:
                from flask_login import current_user
                authed = bool(current_user and getattr(current_user, 'is_authenticated', False))
            except Exception:
                authed = False
            if authed:
                return query.filter(model.tenant_id == -1)
            # Unauthenticated request/test context: do not leak across tenants by
            # explicit filtering, but don't break login/system internals.
            return query
        # Trusted CLI/script context.
        return query
    return query.filter(model.tenant_id == tid)


def assert_tenant_access(record, actor=None, tenant_id=None):
    """Raise when a record belongs to another tenant."""
    if record is None or not model_has_tenant(record.__class__):
        return record
    tid = tenant_id if tenant_id is not None else scoped_tenant_id(actor)
    if tid is None or getattr(record, 'tenant_id', None) != tid:
        raise TenancyError('Record not found.')
    return record


def stamp_tenant(data: dict, model, actor=None, tenant_id=None) -> dict:
    """Ensure tenant-owned payloads are stamped with the current tenant."""
    if not model_has_tenant(model):
        return data
    tid = tenant_id if tenant_id is not None else scoped_tenant_id(actor)
    if tid is None:
        if has_request_context():
            try:
                from flask_login import current_user
                authed = bool(current_user and getattr(current_user, 'is_authenticated', False))
            except Exception:
                authed = False
            if authed:
                raise TenancyError('Tenant context is required.')
            return data
        return data
    # Never trust a caller-supplied tenant_id.
    data['tenant_id'] = tid
    return data

def stamp_record(record, actor=None, tenant_id=None):
    if not model_has_tenant(record.__class__):
        return record
    if _bypass():
        return record
    tid = tenant_id if tenant_id is not None else scoped_tenant_id(actor)
    if tid is None:
        if has_request_context():
            raise TenancyError('Tenant context is required.')
        return record
    current = getattr(record, 'tenant_id', None)
    if current not in (None, tid):
        raise TenancyError('Record not found.')
    record.tenant_id = tid
    return record

def _fk_target_model(model, column_name: str):
    """Return mapped model class targeted by a FK column, or None."""
    try:
        table = model.__table__
        col = table.c.get(column_name)
        if col is None:
            return None
        for fk in col.foreign_keys:
            target_table = fk.column.table
            from hms.extensions import db
            for mapper in db.Model.registry.mappers:
                cls = mapper.class_
                if getattr(cls, '__table__', None) is target_table:
                    return cls
    except Exception:
        return None
    return None


def validate_tenant_references(record, actor=None, tenant_id=None):
    """Fail closed when a tenant-owned FK points outside the current tenant.

    Prevents crafted IDs from linking records across tenants.
    """
    if record is None or _bypass():
        return record
    model = record.__class__
    tid = tenant_id if tenant_id is not None else scoped_tenant_id(actor)
    if tid is None:
        return record
    try:
        table = model.__table__
    except Exception:
        return record
    for col in table.columns:
        if col.name == 'tenant_id':
            continue
        if not col.foreign_keys:
            continue
        value = getattr(record, col.name, None)
        if value in (None, '', False):
            continue
        target = _fk_target_model(model, col.name)
        if target is None or not model_has_tenant(target):
            continue
        try:
            target_obj = target.query.get(int(value))
        except Exception:
            target_obj = None
        if target_obj is None or getattr(target_obj, 'tenant_id', None) != tid:
            raise TenancyError('Record not found.')
    return record


def install_guards(db):
    from sqlalchemy import event, inspect as sa_inspect

    @event.listens_for(db.session, 'before_flush')
    def _tenant_guard(session, flush_context, instances):
        if _bypass():
            return
        tid = request_tenant_id() if has_request_context() else None
        # No-request contexts (tests/CLI): do not block, but stamp default tenant
        # on new tenant-owned rows when tenant_id was not explicitly set.
        if tid is None and not has_request_context():
            default_id = None
            for obj in list(session.new):
                if not model_has_tenant(obj.__class__):
                    continue
                if getattr(obj, 'tenant_id', None) is not None:
                    continue
                if default_id is None:
                    try:
                        Tenant = get_model('Tenants') or get_model('Tenant')
                        default = Tenant.query.filter_by(is_default=True).first() if Tenant else None
                        if default is None and Tenant is not None:
                            default = Tenant.query.order_by(Tenant.id.asc()).first()
                        default_id = default.id if default is not None else None
                    except Exception:
                        default_id = None
                if default_id is not None:
                    obj.tenant_id = default_id
            return
        # Unauthenticated request context: behave like no-request context.
        if tid is None and has_request_context():
            try:
                from flask_login import current_user
                authed = bool(current_user and getattr(current_user, 'is_authenticated', False))
            except Exception:
                authed = False
            if not authed:
                default_id = None
                for obj in list(session.new):
                    if not model_has_tenant(obj.__class__):
                        continue
                    if getattr(obj, 'tenant_id', None) is not None:
                        continue
                    if default_id is None:
                        try:
                            Tenant = get_model('Tenants') or get_model('Tenant')
                            default = Tenant.query.filter_by(is_default=True).first() if Tenant else None
                            if default is None and Tenant is not None:
                                default = Tenant.query.order_by(Tenant.id.asc()).first()
                            default_id = default.id if default is not None else None
                        except Exception:
                            default_id = None
                    if default_id is not None:
                        obj.tenant_id = default_id
                return
        for obj in list(session.new) + list(session.dirty) + list(session.deleted):
            if not model_has_tenant(obj.__class__):
                continue
            if tid is None:
                raise TenancyError('Tenant context is required.')
            current = getattr(obj, 'tenant_id', None)
            if obj in session.new:
                if current is None:
                    obj.tenant_id = tid
                    current = tid
            if current != tid:
                raise TenancyError('Record not found.')
            if obj not in session.deleted:
                validate_tenant_references(obj, tenant_id=tid)


def _slugify(value: str) -> str:
    import re
    value = (value or '').strip().lower()
    value = re.sub(r'[^a-z0-9]+', '-', value).strip('-')
    return value or 'tenant'


def ensure_default_tenant(name='Default Tenant', slug='default'):
    from hms.extensions import db
    Tenant = get_model('Tenants') or get_model('Tenant')
    Organisation = get_model('Organisations') or get_model('Organisation')
    Facility = get_model('Facilities') or get_model('Facility')
    if Tenant is None:
        return None
    tenant = Tenant.query.filter_by(slug=slug).first()
    if tenant is None:
        tenant = Tenant.query.filter_by(is_default=True).first()
    if tenant is None:
        tenant = Tenant(name=name, slug=slug, is_active=True, is_default=True, config={})
        db.session.add(tenant)
        db.session.flush()
    if Organisation is not None:
        org = Organisation.query.filter_by(tenant_id=tenant.id, slug='default').first()
        if org is None:
            org = Organisation(tenant_id=tenant.id, name=f'{tenant.name} Organisation', slug='default', is_active=True)
            db.session.add(org)
            db.session.flush()
    else:
        org = None
    if Facility is not None:
        fac = Facility.query.filter_by(tenant_id=tenant.id, slug='default').first()
        if fac is None:
            fac = Facility(tenant_id=tenant.id, organisation_id=getattr(org, 'id', None),
                           name=f'{tenant.name} Facility', slug='default', is_active=True)
            db.session.add(fac)
            db.session.flush()
    else:
        fac = None
    db.session.commit()
    return tenant


def provision_tenant(name, slug=None, admin_username=None, admin_password='ChangeMe123!',
                     admin_email=None):
    from hms.extensions import db
    from werkzeug.security import generate_password_hash
    Tenant = get_model('Tenants') or get_model('Tenant')
    Organisation = get_model('Organisations') or get_model('Organisation')
    Facility = get_model('Facilities') or get_model('Facility')
    User = get_model('User')
    Role = get_model('Role')
    if Tenant is None:
        raise TenancyError('Tenant model is not available.')
    slug = _slugify(slug or name)
    tenant = Tenant.query.filter_by(slug=slug).first()
    if tenant is None:
        tenant = Tenant(name=name, slug=slug, is_active=True, is_default=False, config={})
        db.session.add(tenant)
        db.session.flush()
    org = None
    if Organisation is not None:
        org = Organisation.query.filter_by(tenant_id=tenant.id, slug='default').first()
        if org is None:
            org = Organisation(tenant_id=tenant.id, name=f'{name} Organisation', slug='default', is_active=True)
            db.session.add(org)
            db.session.flush()
    fac = None
    if Facility is not None:
        fac = Facility.query.filter_by(tenant_id=tenant.id, slug='default').first()
        if fac is None:
            fac = Facility(tenant_id=tenant.id, organisation_id=getattr(org, 'id', None),
                           name=f'{name} Facility', slug='default', is_active=True)
            db.session.add(fac)
            db.session.flush()

    # Seed default roles for tenant
    from hms.services.qf_permission_catalog import DEFAULT_ROLE_PERMISSIONS, ROLE_DESCRIPTIONS, DB_ADMIN_ROLES
    for role_name, permission_names in DEFAULT_ROLE_PERMISSIONS.items():
        role = Role.query.filter_by(name=role_name, tenant_id=tenant.id).first()
        if not role:
            role = Role(name=role_name, tenant_id=tenant.id, is_system_role=True,
                        table_permissions={}, module_permissions={})
            db.session.add(role)
        role.description = ROLE_DESCRIPTIONS.get(role_name, role.description)
        role.permissions = {permission: True for permission in sorted(permission_names)}
        role.is_db_admin = role_name in DB_ADMIN_ROLES
        role.is_system_role = True
    db.session.flush()

    # Seed catalogs for tenant
    try:
        from packs.core_platform.services.catalogs import ensure_catalogs
        ensure_catalogs(tenant_id=tenant.id)
    except Exception:
        pass

    admin_username = admin_username or f'admin-{slug}'
    admin_email = admin_email or f'{admin_username}@{slug}.local'
    admin_role = Role.query.filter_by(name='Admin', tenant_id=tenant.id).first()
    user = User.query.filter_by(username=admin_username).first()
    if user is None:
        user = User(username=admin_username, email=admin_email,
                    password_hash=generate_password_hash(admin_password),
                    first_name='Tenant', last_name='Administrator',
                    employee_id=f'EMP-{slug[:8].upper()}-001',
                    role_id=admin_role.id if admin_role else None,
                    active=True, tenant_id=tenant.id,
                    organisation_id=getattr(org, 'id', None),
                    facility_id=getattr(fac, 'id', None))
        db.session.add(user)
    else:
        user.tenant_id = tenant.id
        user.organisation_id = getattr(org, 'id', None)
        user.facility_id = getattr(fac, 'id', None)
        if admin_role:
            user.role_id = admin_role.id
        user.active = True

    db.session.commit()
    return {'tenant': tenant, 'organisation': org, 'facility': fac, 'admin_username': admin_username}


def backfill_default_tenant(tenant_id=None):
    from hms.extensions import db
    from sqlalchemy import text
    Tenant = get_model('Tenants') or get_model('Tenant')
    if Tenant is None:
        return {'updated': 0}
    tenant = None
    if tenant_id is not None:
        tenant = Tenant.query.get(int(tenant_id))
    if tenant is None:
        tenant = Tenant.query.filter_by(is_default=True).first() or Tenant.query.order_by(Tenant.id.asc()).first()
    if tenant is None:
        tenant = ensure_default_tenant()
    if tenant is None:
        return {'updated': 0}
    tid = tenant.id
    updated = 0
    # Backfill tables that have tenant_id column.
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    for table_name in insp.get_table_names():
        if table_name in ('tenants', 'qf_schema_migrations'):
            continue
        cols = [c['name'] for c in insp.get_columns(table_name)]
        if 'tenant_id' not in cols:
            continue
        try:
            result = db.session.execute(
                text(f'UPDATE "{table_name}" SET tenant_id = :tid WHERE tenant_id IS NULL'),
                {'tid': tid})
            updated += int(result.rowcount or 0)
        except Exception:
            db.session.rollback()
    db.session.commit()
    return {'tenant_id': tid, 'updated': updated}
