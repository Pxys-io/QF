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
    totp_secret = Column(String(128))
    totp_enabled = Column(Boolean, default=False)
    recovery_codes = Column(JSON)
    webauthn_credentials = Column(JSON)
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
    name = Column(String(120), unique=True, nullable=False)
    provider_type = Column(String(40), nullable=False)
    tenant = Column(String(120))
    app_key = Column(String(120))
    enabled = Column(Boolean, default=True)
    config = Column(JSON)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                       onupdate=func.current_timestamp())


class ServiceAccount(db.Model, UserMixin):
    __tablename__ = 'service_accounts'

    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    description = Column(Text)
    role_id = Column(Integer, db.ForeignKey('roles.id'), nullable=False)
    active = Column(Boolean, default=True)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                       onupdate=func.current_timestamp())

    role = db.relationship('Role', backref='service_accounts')

    @property
    def is_active(self):
        return self.active

    @is_active.setter
    def is_active(self, value):
        self.active = value

    @property
    def username(self):
        return self.name

    @property
    def email(self):
        return None


class ApiToken(db.Model):
    __tablename__ = 'api_tokens'

    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    token_hash = Column(String(256), unique=True, nullable=False)
    token_prefix = Column(String(32))
    user_id = Column(Integer, db.ForeignKey('users.id'))
    service_account_id = Column(Integer, db.ForeignKey('service_accounts.id'))
    scopes = Column(JSON)
    expires_at = Column(TIMESTAMP)
    revoked_at = Column(TIMESTAMP)
    last_used_at = Column(TIMESTAMP)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    user = db.relationship('User', foreign_keys=[user_id], backref='api_tokens')
    service_account = db.relationship('ServiceAccount', backref='api_tokens')

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    def is_expired(self, now=None):
        from datetime import datetime
        now = now or datetime.utcnow()
        return self.expires_at is not None and self.expires_at < now

    @property
    def principal(self):
        if self.service_account_id:
            return self.service_account
        return self.user


# Backwards/issue-friendly aliases.
PersonalAccessToken = ApiToken
AccessToken = ApiToken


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
