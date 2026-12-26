"""Core auth ORM mapping.

Only the auth models live in the core: User and Role. Every other table is a
generic-pack or vertical-pack model registered through qf_models.
"""
from hms.extensions import db
from datetime import datetime
from flask_login import UserMixin
from sqlalchemy import Column, Integer, String, Boolean, Text, Date, JSON, Numeric
from sqlalchemy.sql import func
from sqlalchemy import TIMESTAMP

_MODELS_READY = False

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True)
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(100), unique=True, nullable=False)
    password_hash = Column(String(256), nullable=False)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    employee_id = Column(String(50), unique=True)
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
    
    id = Column(Integer, primary_key=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text)
    permissions = Column(JSON)  # General system permissions
    table_permissions = Column(JSON)  # Table-specific permissions
    module_permissions = Column(JSON)  # Module-specific permissions
    is_system_role = Column(Boolean, default=False)
    is_db_admin = Column(Boolean, default=False)  # Full database access
    requires_2fa = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())



class AuthProvider(db.Model):
    __tablename__ = 'auth_providers'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    slug = Column(String(80), unique=True, nullable=False)
    type = Column(String(40), nullable=False)
    is_active = Column(Boolean, default=True)
    config = Column(JSON)
    secret_blob = Column(Text)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())


class UserAuthIdentity(db.Model):
    __tablename__ = 'user_auth_identities'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    provider_id = Column(Integer, db.ForeignKey('auth_providers.id', ondelete='CASCADE'), nullable=False)
    provider_subject = Column(String(255), nullable=False)
    email = Column(String(100))
    email_verified = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    last_used_at = Column(TIMESTAMP)
    user = db.relationship('User', backref='auth_identities')
    provider = db.relationship('AuthProvider')


class UserTwoFactor(db.Model):
    __tablename__ = 'user_two_factor'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id', ondelete='CASCADE'), unique=True, nullable=False)
    secret_blob = Column(Text, nullable=False)
    enabled = Column(Boolean, default=False)
    enrolled_at = Column(TIMESTAMP)
    last_used_at = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    user = db.relationship('User', backref='two_factor', uselist=False)


class RecoveryCode(db.Model):
    __tablename__ = 'recovery_codes'
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    code_hash = Column(String(128), nullable=False)
    used_at = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    user = db.relationship('User', backref='recovery_codes')


class ApiToken(db.Model):
    __tablename__ = 'api_tokens'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    token_hash = Column(String(128), unique=True, nullable=False)
    scopes = Column(JSON)
    user_id = Column(Integer, db.ForeignKey('users.id', ondelete='CASCADE'))
    service_account_id = Column(Integer, db.ForeignKey('service_accounts.id', ondelete='CASCADE'))
    expires_at = Column(TIMESTAMP)
    last_used_at = Column(TIMESTAMP)
    revoked_at = Column(TIMESTAMP)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    user = db.relationship('User', foreign_keys=[user_id])
    service_account = db.relationship('ServiceAccount', foreign_keys=[service_account_id])
    @property
    def is_revoked(self):
        return self.revoked_at is not None
    @property
    def is_expired(self):
        if not self.expires_at:
            return False
        return self.expires_at < datetime.utcnow()


class ServiceAccount(db.Model):
    __tablename__ = 'service_accounts'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    description = Column(Text)
    role_id = Column(Integer, db.ForeignKey('roles.id'))
    active = Column(Boolean, default=True)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(), onupdate=func.current_timestamp())
    role = db.relationship('Role')
    @property
    def is_active(self):
        return self.active
    @property
    def is_authenticated(self):
        return True
    @property
    def is_anonymous(self):
        return False
    def get_id(self):
        return f'sa:{self.id}'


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
