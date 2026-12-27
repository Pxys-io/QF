"""Core auth ORM mapping.

Only the auth models live in the core: User and Role. Every other table is a
generic-pack or vertical-pack model registered through qf_models.
"""
from hms.extensions import db, TenantOwned
from flask_login import UserMixin
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Numeric
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP

_MODELS_READY = False

class User(UserMixin, TenantOwned, db.Model):
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True)
    username = Column(String(50), nullable=False)
    email = Column(String(100), nullable=False)
    password_hash = Column(String(256), nullable=False)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    employee_id = Column(String(50))
    department_id = Column(Integer)  # clinic id
    doctor_level = Column(String(30), default='specialist')
    role_id = Column(Integer, db.ForeignKey('roles.id'))
    active = Column(Boolean, default=True)
    last_login = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    
    # Relationships
    role = db.relationship('Role', backref='users')

    @property
    def clinic(self):
        """Pack-aware clinic lookup; the healthcare model is optional."""
        from hms.services.qf_models import get_model
        Clinic = get_model('Clinic')
        return (db.session.get(Clinic, self.department_id)
                if Clinic is not None and self.department_id else None)
    
    @property
    def is_active(self):
        """Required by Flask-Login UserMixin"""
        return self.active

    @is_active.setter
    def is_active(self, value):
        """Allow legacy code to keep using is_active as a column alias."""
        self.active = value

class Role(TenantOwned, db.Model):
    __tablename__ = 'roles'
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    description = Column(Text)
    permissions = Column(JSON)  # General system permissions
    table_permissions = Column(JSON)  # Table-specific permissions
    module_permissions = Column(JSON)  # Module-specific permissions
    is_system_role = Column(Boolean, default=False)
    is_db_admin = Column(Boolean, default=False)  # Full database access
    created_at = Column(TIMESTAMP, default=func.current_timestamp())




class Tenant(db.Model):
    """Top-level tenant in the multi-tenancy hierarchy."""
    __tablename__ = 'tenants'

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    slug = Column(String(80), unique=True, nullable=False)
    status = Column(String(30), default='active')
    is_active = Column(Boolean, default=True)
    config = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())


class Organisation(TenantOwned, db.Model):
    """Organisation / company inside a tenant."""
    __tablename__ = 'organisations'

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    code = Column(String(80), nullable=False)
    kind = Column(String(40), default='company')
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'code',
                            name='uq_organisations_tenant_code'),
    )


class Facility(TenantOwned, db.Model):
    """Facility / site / branch inside an organisation."""
    __tablename__ = 'facilities'

    id = Column(Integer, primary_key=True)
    organisation_id = Column(Integer, db.ForeignKey('organisations.id'),
                             nullable=False, index=True)
    name = Column(String(200), nullable=False)
    code = Column(String(80), nullable=False)
    facility_type = Column(String(40), default='hospital')
    is_active = Column(Boolean, default=True)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'code',
                            name='uq_facilities_tenant_code'),
    )
    organisation = db.relationship('Organisation', backref='facilities')


def __getattr__(name):
    if not _MODELS_READY:
        raise AttributeError(name)
    """Lazy compatibility resolver for pack models.

    The core defines only User/Role. Generic and vertical models live in packs;
    this PEP 562 hook lets existing ``from hms.models import Patient`` imports
    resolve after the configured packs have loaded, without a core re-export.
    """
    from hms.services.qf_models import get_model
    model = get_model(name)
    if model is None:
        from hms.services.qf_connectors import LOADED_PACKS, load_packs
        if not LOADED_PACKS:
            load_packs()
        model = get_model(name)
    if model is None:
        raise AttributeError(name)
    return model

_MODELS_READY = True
