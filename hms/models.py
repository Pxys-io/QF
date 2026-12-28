"""Core auth ORM mapping.

Only the auth models live in the core: User and Role. Every other table is a
generic-pack or vertical-pack model registered through qf_models.
"""
from hms.extensions import db
from flask_login import UserMixin
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Numeric
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP

_MODELS_READY = False

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    __table_args__ = (
        db.Index('ix_users_tenant_id', 'tenant_id'),
        db.Index('ix_users_org_id', 'organisation_id'),
        db.Index('ix_users_facility_id', 'facility_id'),
    )

    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    organisation_id = Column(Integer, db.ForeignKey('organisations.id'))
    facility_id = Column(Integer, db.ForeignKey('facilities.id'))
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(100), unique=True, nullable=False)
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

class Role(db.Model):
    __tablename__ = 'roles'
    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'name', name='uq_roles_tenant_name'),
        db.Index('ix_roles_tenant_id', 'tenant_id'),
    )
    
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, db.ForeignKey('tenants.id'))
    name = Column(String(100), nullable=False)
    description = Column(Text)
    permissions = Column(JSON)  # General system permissions
    table_permissions = Column(JSON)  # Table-specific permissions
    module_permissions = Column(JSON)  # Module-specific permissions
    is_system_role = Column(Boolean, default=False)
    is_db_admin = Column(Boolean, default=False)  # Full database access
    created_at = Column(TIMESTAMP, default=func.current_timestamp())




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
