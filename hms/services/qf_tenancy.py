"""Multi-tenancy, organisation and facility data-scope enforcement.

This module is the single runtime authority for tenant identity:

* the authenticated user's ``tenant_id`` is the only trusted tenant source for
  an authenticated request (client headers/query/form values are ignored);
* every tenant-owned ORM model carries ``tenant_id``; reads are automatically
  filtered by SQLAlchemy ``with_loader_criteria`` while a tenant scope is
  active, and writes are stamped/validated in ``before_flush``;
* QF query/command/step/connector execution establishes the scope from the QF
  context actor and exposes ``context.tenant``/``context.org``/
  ``context.facility``;
* provisioning/backfill helpers create tenants, the default tenant hierarchy
  and migrate existing single-tenant rows without losing data.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from flask import g, has_request_context, request
from flask_login import current_user
from sqlalchemy import event, inspect as sa_inspect, text
from sqlalchemy.orm import Session, with_loader_criteria

from hms.capabilities.registry import WorkflowError
from hms.extensions import db

DEFAULT_TENANT_SLUG = 'default'
DEFAULT_TENANT_NAME = 'Default Organisation'
GLOBAL_TABLES = frozenset({'tenants'})


class TenantError(WorkflowError):
    """A tenant-scope or cross-tenant reference was rejected."""


_SCOPE: ContextVar = ContextVar('qf_active_tenant_id', default=None)
_BYPASS: ContextVar = ContextVar('qf_tenant_bypass', default=False)
_TOKEN_ATTR = '_qf_tenant_scope_token'


def active_tenant_id():
    """Return the tenant id currently enforced on ORM statements, if any."""
    if _BYPASS.get():
        return None
    return _SCOPE.get()


def bypass_active() -> bool:
    return bool(_BYPASS.get())


def _expunge_foreign_objects(keep_tenant_id=None, keep_objects=None):
    """Drop clean persistent objects from the identity map on scope change.

    ``Session.get`` can return an object already present in the identity map
    without executing SQL, so switching tenant scope in the same session must
    not leave another tenant's instance cached.  Pending/dirty objects are
    never touched so writes in progress are preserved.  The authenticated
    request user and the context actor are kept when they belong to the new
    scope.
    """
    try:
        from hms.extensions import TenantOwned
        session = db.session
        pending = set(session.new) | set(session.dirty) | set(session.deleted)
        keep = set()
        protected = list(keep_objects or [])
        try:
            protected.append(g.get('_login_user'))
        except Exception:
            pass
        for obj in protected:
            if (obj is not None and keep_tenant_id is not None
                    and getattr(obj, 'tenant_id', None) == keep_tenant_id):
                keep.add(obj)
        for obj in list(session.identity_map.values()):
            if obj in pending or obj in keep:
                continue
            if not isinstance(obj, TenantOwned):
                continue
            obj_tid = getattr(obj, 'tenant_id', None)
            if keep_tenant_id is not None and obj_tid == keep_tenant_id:
                continue
            session.expunge(obj)
    except Exception:
        pass


@contextmanager
def tenant_scope(tenant_id):
    """Enforce *tenant_id* for every ORM read/write inside the block."""
    new_tid = int(tenant_id) if tenant_id not in (None, '') else None
    old_tid = _SCOPE.get()
    if old_tid != new_tid:
        _expunge_foreign_objects(keep_tenant_id=new_tid)
    token = _SCOPE.set(new_tid)
    try:
        yield tenant_id
    finally:
        _SCOPE.reset(token)


@contextmanager
def without_tenant_scope():
    """Temporarily disable tenant filtering (login, provisioning, backfill)."""
    token = _BYPASS.set(True)
    try:
        yield
    finally:
        _BYPASS.reset(token)


def tenant_id_of(actor):
    """Extract a tenant id from an actor (ORM user, dict or object)."""
    if actor is None:
        return None
    if isinstance(actor, dict):
        value = actor.get('tenant_id')
        if value is None:
            tenant = actor.get('tenant')
            if isinstance(tenant, dict):
                value = tenant.get('id')
            elif tenant is not None:
                value = getattr(tenant, 'id', None)
        return int(value) if value not in (None, '') else None
    value = getattr(actor, 'tenant_id', None)
    if value is None:
        tenant = getattr(actor, 'tenant', None)
        if tenant is not None and not isinstance(tenant, (str, int)):
            value = getattr(tenant, 'id', None)
    try:
        return int(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None


def _tenant_model():
    from hms.models import Tenant
    return Tenant


def _default_tenant_row_id(session=None):
    """Find the default tenant id without raising when the table is absent."""
    Tenant = _tenant_model()
    try:
        if session is not None:
            cached = session.info.get('_qf_default_tenant_id')
            if cached:
                return cached
            row = session.connection().execute(
                text('SELECT id FROM tenants WHERE slug = :slug'),
                {'slug': DEFAULT_TENANT_SLUG}).first()
            if row:
                session.info['_qf_default_tenant_id'] = int(row[0])
                return int(row[0])
            return None
        row = db.session.execute(
            text('SELECT id FROM tenants WHERE slug = :slug'),
            {'slug': DEFAULT_TENANT_SLUG}).first()
        return int(row[0]) if row else None
    except Exception:
        return None


def ensure_default_tenant(commit=False):
    """Create and return the default tenant used for single-tenant installs."""
    from hms.models import Tenant
    try:
        with without_tenant_scope():
            row = Tenant.query.filter_by(slug=DEFAULT_TENANT_SLUG).first()
            if row is None:
                row = Tenant(name='Default Organisation',
                             slug=DEFAULT_TENANT_SLUG, status='active',
                             is_active=True, config=None)
                db.session.add(row)
                if commit:
                    db.session.commit()
                else:
                    db.session.flush()
    except Exception:
        db.session.rollback()
        raise
    return row


def _default_tenant_id_for_runtime():
    """Default tenant id for actor-less internal/QF execution (fail closed)."""
    try:
        row = ensure_default_tenant()
        return int(row.id)
    except Exception:
        db.session.rollback()
        return None


def resolve_active_tenant_id(context=None):
    """Choose the tenant id for a QF runtime invocation or request.

    An authenticated browser request is always scoped to that user's own
    tenant; context actors (used by CLI/background callers) cannot widen or
    override an authenticated request.
    """
    if has_request_context():
        try:
            if getattr(current_user, 'is_authenticated', False):
                tid = getattr(current_user, 'tenant_id', None)
                if tid not in (None, ''):
                    return int(tid)
        except Exception:
            pass
    if isinstance(context, dict):
        tid = tenant_id_of(context.get('actor'))
        if tid is not None:
            return tid
    tid = active_tenant_id()
    if tid is not None:
        return int(tid)
    return _default_tenant_id_for_runtime()


def prepare_context(context, tenant_id=None):
    """Attach ``tenant``/``org``/``facility`` to a QF context dictionary."""
    if not isinstance(context, dict):
        context = {}
    tid = tenant_id if tenant_id is not None else resolve_active_tenant_id(context)
    context['tenant_id'] = tid
    tenant = None
    if tid is not None:
        try:
            tenant = db.session.get(_tenant_model(), int(tid))
        except Exception:
            tenant = None
    context['tenant'] = tenant
    org = None
    facility = None
    if tid is not None:
        from hms.models import Facility, Organisation
        org_id = None
        facility_id = None
        if has_request_context():
            from flask import session as flask_session
            try:
                org_id = flask_session.get('_qf_org_id')
                facility_id = flask_session.get('_qf_facility_id')
            except Exception:
                org_id = facility_id = None
        if org_id not in (None, ''):
            candidate = db.session.get(Organisation, int(org_id))
            if candidate is not None and candidate.tenant_id == int(tid):
                org = candidate
        if org is None:
            org = (Organisation.query
                   .filter_by(tenant_id=int(tid), is_active=True)
                   .order_by(Organisation.id.asc()).first())
        if facility_id not in (None, ''):
            candidate = db.session.get(Facility, int(facility_id))
            if (candidate is not None and candidate.tenant_id == int(tid)
                    and (org is None or candidate.organisation_id == org.id)):
                facility = candidate
        if facility is None:
            query = Facility.query.filter_by(tenant_id=int(tid),
                                             is_active=True)
            if org is not None:
                query = query.filter_by(organisation_id=org.id)
            facility = query.order_by(Facility.id.asc()).first()
    context['org'] = org
    context['facility'] = facility
    return context


@contextmanager
def tenant_runtime(context=None):
    """Establish tenant scope for a QF invocation and enrich its context."""
    tid = resolve_active_tenant_id(context)
    if _SCOPE.get() != tid:
        keep = []
        if isinstance(context, dict):
            keep.append(context.get('actor'))
        _expunge_foreign_objects(keep_tenant_id=tid, keep_objects=keep)
    token = _SCOPE.set(tid)
    try:
        if isinstance(context, dict):
            prepare_context(context, tid)
        yield tid
    finally:
        _SCOPE.reset(token)


def scoped_runtime(function):
    """Decorator enforcing tenant scope from the function's ``context`` arg."""
    from functools import wraps

    @wraps(function)
    def wrapper(*args, **kwargs):
        context = kwargs.get('context')
        if context is None and len(args) > 1 and isinstance(args[1], dict):
            context = args[1]
            args = args[:1] + (context,) + args[2:]
        elif context is None and len(args) == 1 and isinstance(args[0], dict):
            context = args[0]
        with tenant_runtime(context):
            return function(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# Request middleware (derives tenant from authenticated user only)
# ---------------------------------------------------------------------------

def _request_tenant_slug(login_only=False):
    """Extract an untrusted tenant-selector hint (login/branding only)."""
    hint = None
    try:
        host = (request.host or '').split(':')[0].lower()
        if host and '.' in host and not host.startswith('www.'):
            candidate = host.split('.')[0]
            if candidate not in ('localhost', '127', '0'):
                hint = candidate
    except Exception:
        pass
    if not hint:
        import os
        hint = (os.environ.get('QF_TENANT_SLUG')
                or os.environ.get('QF_DEFAULT_TENANT'))
    if login_only and not hint:
        try:
            hint = (request.headers.get('X-Tenant-Slug')
                    or request.args.get('tenant')
                    or request.args.get('tenant_slug'))
            if request.method == 'POST':
                hint = (hint or request.form.get('tenant')
                        or request.form.get('tenant_slug'))
        except Exception:
            hint = None
    return str(hint).strip() if hint not in (None, '') else None


def _request_tenant_hint(login_only=False):
    """Resolve a tenant hint for login/branding, never for authorization."""
    hint = _request_tenant_slug(login_only=login_only)
    if not hint:
        return None
    try:
        return _tenant_model().query.filter_by(slug=hint).first()
    except Exception:
        return None


def requested_login_tenant_slug():
    """Return the explicit tenant slug supplied for login, if any."""
    return _request_tenant_slug(login_only=True)


def login_tenant_hint():
    """Tenant selector accepted only for the login credential check."""
    return _request_tenant_hint(login_only=True)


def clear_tenant_session_state():
    """Drop tenant-scoped session keys on login/logout/user switch."""
    if not has_request_context():
        return
    try:
        from flask import session as flask_session
        for key in list(flask_session.keys()):
            if (key in ('patient_context_id', '_qf_org_id', '_qf_facility_id')
                    or str(key).startswith('_qf_tenant_')):
                flask_session.pop(key, None)
    except Exception:
        pass


def authenticate_user(username, password, tenant_hint=None):
    """Authenticate credentials inside exactly one tenant.

    Candidate credentials are read as scalar columns while tenant filtering is
    bypassed so no foreign tenant ORM object enters the session identity map.
    On success the request is activated for the user's own tenant and the ORM
    user is loaded under that scope.
    """
    from werkzeug.security import check_password_hash
    from hms.models import User
    username = (username or '').strip()
    if not username:
        return None
    with without_tenant_scope():
        candidates = db.session.query(
            User.id, User.tenant_id, User.password_hash, User.active
        ).filter_by(username=username).all()
    if tenant_hint is not None:
        candidates = [candidate for candidate in candidates
                      if candidate.tenant_id == tenant_hint.id]
    matches = [candidate for candidate in candidates
               if candidate.active
               and candidate.tenant_id not in (None, 0)
               and check_password_hash(candidate.password_hash,
                                       password or '')]
    if len(matches) != 1:
        return None
    selected = matches[0]
    with without_tenant_scope():
        from hms.models import Tenant
        tenant = db.session.get(Tenant, selected.tenant_id)
        if (tenant is None or not tenant.is_active
                or str(tenant.status or '').lower() not in ('active', 'enabled')):
            return None
    if has_request_context():
        activate_request_tenant(selected.tenant_id)
    else:
        old_tid = _SCOPE.get()
        _SCOPE.set(int(selected.tenant_id))
    try:
        user = db.session.get(User, selected.id)
    finally:
        if not has_request_context():
            _SCOPE.set(old_tid)
    return user


def current_request_tenant():
    """The authenticated request's tenant row (or hinted branding tenant)."""
    if not has_request_context():
        return None
    tenant = getattr(g, 'tenant', None)
    if tenant is not None:
        return tenant
    try:
        if getattr(current_user, 'is_authenticated', False):
            tid = getattr(current_user, 'tenant_id', None)
            if tid not in (None, ''):
                return db.session.get(_tenant_model(), int(tid))
    except Exception:
        pass
    return _request_tenant_hint()


def activate_request_tenant(tenant_id, tenant=None):
    """Set the request tenant scope (used after login and in middleware)."""
    if not has_request_context():
        return
    old_token = getattr(g, _TOKEN_ATTR, None)
    if old_token is not None:
        try:
            _SCOPE.reset(old_token)
        except Exception:
            pass
    if _SCOPE.get() != (int(tenant_id) if tenant_id not in (None, '') else None):
        _expunge_foreign_objects(
            keep_tenant_id=int(tenant_id) if tenant_id not in (None, '') else None)
    token = _SCOPE.set(int(tenant_id) if tenant_id not in (None, '') else None)
    setattr(g, _TOKEN_ATTR, token)
    g._tenant_id = int(tenant_id) if tenant_id not in (None, '') else None
    if tenant is None and tenant_id not in (None, ''):
        from hms.services.qf_tenancy import without_tenant_scope
        with without_tenant_scope():
            tenant = db.session.get(_tenant_model(), int(tenant_id))
    g.tenant = tenant
    if tenant is not None:
        from hms.models import Facility, Organisation
        org = (Organisation.query.filter_by(tenant_id=int(tenant_id),
                                            is_active=True)
               .order_by(Organisation.id.asc()).first())
        facility = None
        if org is not None:
            facility = (Facility.query
                        .filter_by(tenant_id=int(tenant_id),
                                   organisation_id=org.id, is_active=True)
                        .order_by(Facility.id.asc()).first())
        g.org = org
        g.facility = facility
    else:
        g.org = None
        g.facility = None


def begin_request_tenant():
    """Flask ``before_request`` hook: scope requests from the session user."""
    if not has_request_context():
        return
    # Anonymous requests have no tenant scope; they can still resolve a
    # branding/login hint from the subdomain or trusted env config.
    g.org = None
    g.facility = None
    g._tenant_id = None
    try:
        authenticated = bool(getattr(current_user, 'is_authenticated', False))
    except Exception:
        authenticated = False
    if authenticated:
        tid = getattr(current_user, 'tenant_id', None)
        if tid in (None, ''):
            # Fail closed for a tenantless authenticated account.
            from flask_login import logout_user
            logout_user()
            g.tenant = None
            return
        activate_request_tenant(int(tid))
        if (getattr(g, 'tenant', None) is None
                or not getattr(g.tenant, 'is_active', True)
                or str(getattr(g.tenant, 'status', 'active') or '').lower()
                not in ('active', 'enabled')):
            from flask_login import logout_user
            logout_user()
            g.tenant = None
            return
    else:
        try:
            endpoint = request.endpoint or ''
            login_page = endpoint in ('auth.login', 'builder_auth.login')
        except Exception:
            login_page = False
        g.tenant = _request_tenant_hint(login_only=login_page)


def end_request_tenant(exc=None):
    """Flask ``teardown_request`` hook: clear the context variable token."""
    if not has_request_context():
        return
    token = getattr(g, _TOKEN_ATTR, None)
    if token is not None:
        try:
            _SCOPE.reset(token)
        except Exception:
            pass
        try:
            setattr(g, _TOKEN_ATTR, None)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# ORM scope + write guards
# ---------------------------------------------------------------------------

def _tenant_owned_classes():
    from hms.extensions import TenantOwned
    seen = []
    try:
        mappers = db.Model.registry.mappers
    except Exception:
        return seen
    for mapper in mappers:
        cls = mapper.class_
        if issubclass(cls, TenantOwned):
            seen.append(cls)
    return seen


@event.listens_for(Session, 'do_orm_execute')
def _apply_tenant_loader_criteria(orm_execute_state):
    if bypass_active():
        return
    tid = active_tenant_id()
    if tid is None:
        return
    from hms.extensions import TenantOwned
    if orm_execute_state.is_update or orm_execute_state.is_delete:
        mapper = (getattr(orm_execute_state, 'bind_mapper', None)
                  or getattr(orm_execute_state, 'mapper', None))
        if mapper is not None and issubclass(mapper.class_, TenantOwned):
            cls = mapper.class_
            statement = orm_execute_state.statement
            if not getattr(statement, '_qf_tenant_scoped', False):
                statement = statement.where(cls.tenant_id == tid)
                try:
                    statement._qf_tenant_scoped = True
                except Exception:
                    pass
                orm_execute_state.statement = statement
        return
    if not (orm_execute_state.is_select or orm_execute_state.is_column_load):
        return
    try:
        orm_execute_state.statement = orm_execute_state.statement.options(
            with_loader_criteria(
                TenantOwned,
                lambda cls: cls.tenant_id == tid,
                include_aliases=True))
    except Exception:
        # Never leak if the criteria option cannot be applied.
        raise


def _default_tenant_id_in_flush(session):
    cached = session.info.get('_qf_default_tenant_id')
    if cached:
        return cached
    try:
        conn = session.connection()
        row = conn.execute(
            text('SELECT id FROM tenants WHERE slug = :slug'),
            {'slug': DEFAULT_TENANT_SLUG}).first()
        if row:
            session.info['_qf_default_tenant_id'] = int(row[0])
            return int(row[0])
        from hms.models import Tenant
        result = conn.execute(Tenant.__table__.insert().values(
            name=DEFAULT_TENANT_NAME, slug=DEFAULT_TENANT_SLUG,
            status='active', is_active=True))
        try:
            tid = result.inserted_primary_key[0]
        except Exception:
            tid = None
        if tid is None:
            row = conn.execute(
                text('SELECT id FROM tenants WHERE slug = :slug'),
                {'slug': DEFAULT_TENANT_SLUG}).first()
            tid = row[0] if row else None
        if tid is not None:
            session.info['_qf_default_tenant_id'] = int(tid)
        return int(tid) if tid is not None else None
    except Exception:
        return None


def _tenant_table_info():
    """Map table name -> set of FK (column, target_table, target_col)."""
    info = {}
    for table in db.metadata.tables.values():
        if table.name in GLOBAL_TABLES or 'tenant_id' not in table.c:
            continue
        refs = []
        for fk in table.foreign_keys:
            col = fk.parent
            target = fk.column
            refs.append((col.name, target.table.name, target.name))
        info[table.name] = refs
    return info


@event.listens_for(Session, 'before_flush')
def _enforce_tenant_on_flush(session, flush_context, instances):
    from hms.extensions import TenantOwned
    tid = active_tenant_id()
    bypass = bypass_active()
    for obj in list(session.new):
        if not isinstance(obj, TenantOwned):
            continue
        current = getattr(obj, 'tenant_id', None)
        if tid is not None:
            if current in (None, '', 0):
                obj.tenant_id = tid
            elif int(current) != int(tid):
                raise TenantError(
                    'Cross-tenant write rejected: row belongs to another tenant.')
        elif current in (None, '', 0):
            default_tid = _default_tenant_id_in_flush(session)
            if default_tid is not None:
                obj.tenant_id = default_tid
    for obj in list(session.dirty):
        if not isinstance(obj, TenantOwned):
            continue
        state = sa_inspect(obj)
        history = state.attrs.tenant_id.history
        if history.has_changes():
            raise TenantError('The tenant of a record cannot be changed.')
        if tid is not None and int(getattr(obj, 'tenant_id', -1)) != int(tid):
            raise TenantError(
                'Cross-tenant write rejected: row belongs to another tenant.')
    for obj in list(session.deleted):
        if not isinstance(obj, TenantOwned):
            continue
        if tid is not None and int(getattr(obj, 'tenant_id', -1)) != int(tid):
            raise TenantError(
                'Cross-tenant delete rejected: row belongs to another tenant.')
    if bypass:
        return
    # Validate cross-tenant foreign key references on new/dirty objects.
    if tid is None:
        tid_scope = None
    else:
        tid_scope = int(tid)
    if tid_scope is None:
        return
    new_keys = {}
    for obj in session.new:
        if not isinstance(obj, TenantOwned):
            continue
        table = getattr(obj, '__table__', None)
        if table is None:
            continue
        new_keys[(table.name, getattr(obj, 'id', None))] = obj
    table_info = _tenant_table_info()
    cache = {}
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, TenantOwned):
            continue
        table = getattr(obj, '__table__', None)
        if table is None:
            continue
        refs = table_info.get(table.name) or []
        if not refs:
            continue
        obj_tid = getattr(obj, 'tenant_id', tid_scope)
        if obj_tid is None:
            obj_tid = tid_scope
        for column_name, target_table, target_column in refs:
            if target_table in GLOBAL_TABLES:
                continue
            if target_table not in table_info:
                continue
            value = getattr(obj, column_name, None)
            if value in (None, ''):
                continue
            if (target_table, value) in new_keys:
                continue
            key = (target_table, target_column, value)
            if key not in cache:
                try:
                    conn = session.connection()
                    row = conn.execute(
                        text(f'SELECT tenant_id FROM "{target_table}" '
                             f'WHERE "{target_column}" = :value'),
                        {'value': value}).first()
                    cache[key] = int(row[0]) if row and row[0] is not None else None
                except Exception:
                    cache[key] = None
            target_tid = cache[key]
            if target_tid is not None and int(target_tid) != int(obj_tid):
                raise TenantError(
                    f'Cross-tenant reference rejected: {table.name}.'
                    f'{column_name} points to another tenant\'s '
                    f'{target_table}.')


# ---------------------------------------------------------------------------
# Helpers for lookup / reference validation in QF runtime
# ---------------------------------------------------------------------------

def tenant_get(model, ident, tenant_id=None):
    """Fetch a record by id only when it belongs to the active tenant."""
    if ident in (None, ''):
        return None
    try:
        ident = int(ident)
    except (TypeError, ValueError):
        return None
    try:
        record = db.session.get(model, ident)
    except Exception:
        return None
    if record is None:
        return None
    table = getattr(model, '__table__', None)
    if table is not None and 'tenant_id' in table.c:
        tid = tenant_id if tenant_id is not None else active_tenant_id()
        if tid is None:
            tid = resolve_active_tenant_id()
        if tid is not None and int(getattr(record, 'tenant_id', -1)) != int(tid):
            return None
    return record


def validate_tenant_fields(model, data):
    """Reject payloads trying to select another tenant."""
    if not isinstance(data, dict):
        return
    table = getattr(model, '__table__', None)
    if table is None or 'tenant_id' not in table.c:
        return
    tid = active_tenant_id()
    if tid is None:
        return
    supplied = data.get('tenant_id')
    if supplied not in (None, '') and str(supplied) != str(tid):
        raise TenantError(
            'Cross-tenant write rejected: tenant_id does not match your tenant.')


def stamp_record(record):
    """Force a tenant-owned instance onto the active tenant."""
    from hms.extensions import TenantOwned
    if not isinstance(record, TenantOwned):
        return
    tid = active_tenant_id()
    if tid is not None:
        record.tenant_id = int(tid)


# ---------------------------------------------------------------------------
# Provisioning, hierarchy and backfill
# ---------------------------------------------------------------------------

def ensure_tenant_hierarchy(tenant, org_name=None, org_code='main',
                            facility_name=None, facility_code='main'):
    """Create a default organisation and facility for *tenant* if absent."""
    from hms.models import Facility, Organisation
    with tenant_scope(tenant.id):
        org = Organisation.query.filter_by(
            tenant_id=tenant.id, code=org_code).first()
        if org is None:
            org = Organisation(
                tenant_id=tenant.id,
                name=org_name or f'{tenant.name} Organisation',
                code=org_code)
            db.session.add(org)
            db.session.flush()
        facility = Facility.query.filter_by(
            tenant_id=tenant.id, code=facility_code).first()
        if facility is None:
            facility = Facility(
                tenant_id=tenant.id,
                organisation_id=org.id,
                name=facility_name or f'{tenant.name} Main Facility',
                code=facility_code)
            db.session.add(facility)
            db.session.flush()
    return org, facility


def tenant_tables():
    """Names of every tenant-owned table from the schema/ORM registries."""
    names = set()
    try:
        from hms.services.qf_schema import load_schema
        names.update(name for name in load_schema()
                     if name not in GLOBAL_TABLES)
    except Exception:
        pass
    try:
        names.update(name for name, table in db.metadata.tables.items()
                     if name not in GLOBAL_TABLES and 'tenant_id' in table.c)
    except Exception:
        pass
    return sorted(names)


def backfill_tenant_id(engine=None):
    """Assign default-tenant ids to legacy rows without losing data.

    Each table update runs in its own transaction so a failure on one table
    never rolls back earlier tables; counts are reported only for committed
    updates.  The default tenant is created first when missing.
    """
    if engine is None:
        engine = db.engine
    from sqlalchemy import inspect as sa_inspect
    try:
        live = set(sa_inspect(engine).get_table_names())
    except Exception:
        live = set()
    if 'tenants' not in live:
        return {'default_tenant_id': None, 'updated': {}, 'failed': []}

    names = [name for name in tenant_tables() if name in live and name != 'tenants']
    result = {'default_tenant_id': None, 'updated': {}, 'failed': []}
    dialect = engine.dialect.name
    preparer = engine.dialect.identifier_preparer

    # 1. Ensure the default tenant exists in its own transaction.
    try:
        with engine.begin() as conn:
            row = conn.execute(text(
                'SELECT id FROM tenants WHERE slug = :slug'),
                {'slug': DEFAULT_TENANT_SLUG}).first()
            if row:
                default_id = int(row[0])
            else:
                conn.execute(text(
                    'INSERT INTO tenants (name, slug, status, is_active) '
                    'VALUES (:name, :slug, :status, :active)'),
                    {'name': DEFAULT_TENANT_NAME,
                     'slug': DEFAULT_TENANT_SLUG,
                     'status': 'active', 'active': True})
                row = conn.execute(text(
                    'SELECT id FROM tenants WHERE slug = :slug'),
                    {'slug': DEFAULT_TENANT_SLUG}).first()
                default_id = int(row[0])
    except Exception as exc:
        result['failed'].append({'table': 'tenants', 'error': str(exc)})
        return result
    result['default_tenant_id'] = default_id

    # 2. Backfill each tenant-owned table in its own transaction.
    for table in names:
        q_table = preparer.quote(table)
        q_tid = preparer.quote('tenant_id')
        try:
            with engine.begin() as conn:
                outcome = conn.execute(text(
                    f'UPDATE {q_table} SET {q_tid} = :tid '
                    f'WHERE {q_tid} IS NULL OR {q_tid} = 0'),
                    {'tid': default_id})
                updated = outcome.rowcount if outcome.rowcount and outcome.rowcount > 0 else 0
            if updated:
                result['updated'][table] = updated
        except Exception as exc:
            # A missing column on a legacy table is tolerated/reported.
            result['failed'].append({'table': table, 'error': str(exc)})
    return result


def tenant_branding_context():
    """Return tenant/org/facility context for templates and JSON."""
    if not has_request_context():
        return {'current_tenant': None, 'current_org': None,
                'current_facility': None}
    return {
        'current_tenant': getattr(g, 'tenant', None),
        'current_org': getattr(g, 'org', None),
        'current_facility': getattr(g, 'facility', None),
    }


def startup_tenancy():
    """Idempotent startup hook: ensure default tenant and backfill null rows."""
    try:
        from sqlalchemy import inspect as sa_inspect
        if 'tenants' not in set(sa_inspect(db.engine).get_table_names()):
            return None
        ensure_default_tenant(commit=True)
        return backfill_tenant_id(db.engine)
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return None
