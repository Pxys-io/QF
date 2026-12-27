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
    requires_2fa = Column(Boolean, default=False)  # Enforce TOTP for this role
    created_at = Column(TIMESTAMP, default=func.current_timestamp())


class AuthProvider(db.Model):
    """Configurable authentication provider (local, OAuth2/OIDC, SAML, LDAP)."""
    __tablename__ = 'auth_providers'

    id = Column(Integer, primary_key=True)
    slug = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    provider_type = Column(String(30), nullable=False, default='oidc')
    enabled = Column(Boolean, default=True)
    config = Column(JSON)
    secret_config = Column(Text)
    allowed_domains = Column(JSON)
    unmatched_policy = Column(String(20), default='deny')
    default_role_id = Column(Integer, db.ForeignKey('roles.id'))
    last_tested_at = Column(TIMESTAMP)
    last_test_ok = Column(Boolean)
    last_test_message = Column(String(500))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    __table_args__ = (
        db.Index('ix_auth_providers_slug', 'slug', unique=True),
        db.Index('ix_auth_providers_provider_type', 'provider_type'),
    )

    default_role = db.relationship('Role', foreign_keys=[default_role_id])


class ServiceAccount(db.Model):
    """Non-human identity bound to a role for machine-to-machine access."""
    __tablename__ = 'service_accounts'

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    slug = Column(String(80), nullable=False)
    description = Column(Text)
    role_id = Column(Integer, db.ForeignKey('roles.id'), nullable=False)
    active = Column(Boolean, default=True)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    __table_args__ = (
        db.Index('ix_service_accounts_slug', 'slug', unique=True),
        db.Index('ix_service_accounts_role_id', 'role_id'),
    )

    role = db.relationship('Role', foreign_keys=[role_id],
                           backref='service_accounts')
    creator = db.relationship('User', foreign_keys=[created_by])


class ApiToken(db.Model):
    """Scoped personal or service-account token. Only the hash is stored."""
    __tablename__ = 'api_tokens'

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    token_hash = Column(String(128), nullable=False)
    token_prefix = Column(String(20))
    user_id = Column(Integer, db.ForeignKey('users.id'))
    service_account_id = Column(Integer, db.ForeignKey('service_accounts.id'))
    scopes = Column(JSON)
    expires_at = Column(TIMESTAMP)
    revoked_at = Column(TIMESTAMP)
    last_used_at = Column(TIMESTAMP)
    created_by = Column(Integer, db.ForeignKey('users.id'))
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.Index('ix_api_tokens_token_hash', 'token_hash', unique=True),
        db.Index('ix_api_tokens_user_id', 'user_id'),
        db.Index('ix_api_tokens_service_account_id', 'service_account_id'),
    )

    user = db.relationship('User', foreign_keys=[user_id],
                           backref='api_tokens')
    service_account = db.relationship(
        'ServiceAccount', foreign_keys=[service_account_id], backref='tokens')
    creator = db.relationship('User', foreign_keys=[created_by])


class UserAuthIdentity(db.Model):
    """External identity linked to a local user by provider + subject."""
    __tablename__ = 'user_auth_identities'

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id'), nullable=False)
    provider_id = Column(Integer, db.ForeignKey('auth_providers.id'),
                         nullable=False)
    provider_subject = Column(String(255), nullable=False)
    email = Column(String(200))
    email_verified = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    last_login_at = Column(TIMESTAMP)

    __table_args__ = (
        db.Index('ix_user_auth_identities_user_id', 'user_id'),
        db.Index('ix_user_auth_identities_provider_id', 'provider_id'),
        db.UniqueConstraint('provider_id', 'provider_subject',
                            name='uq_user_auth_identity_subject'),
    )

    user = db.relationship('User', foreign_keys=[user_id],
                           backref='auth_identities')
    provider = db.relationship('AuthProvider', foreign_keys=[provider_id],
                               backref='identities')


class UserTwoFactor(db.Model):
    """TOTP enrollment and encrypted secret for one user."""
    __tablename__ = 'user_two_factor'

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id'), nullable=False)
    secret_encrypted = Column(Text, nullable=False)
    enabled = Column(Boolean, default=False)
    confirmed_at = Column(TIMESTAMP)
    last_used_at = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    updated_at = Column(TIMESTAMP, default=func.current_timestamp(),
                        onupdate=func.current_timestamp())

    __table_args__ = (
        db.Index('ix_user_two_factor_user_id', 'user_id', unique=True),
    )

    user = db.relationship('User', foreign_keys=[user_id],
                           backref=db.backref('two_factor', uselist=False))


class RecoveryCode(db.Model):
    """One-time, hashed 2FA recovery code."""
    __tablename__ = 'recovery_codes'

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey('users.id'), nullable=False)
    code_hash = Column(String(128), nullable=False)
    used_at = Column(TIMESTAMP)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())

    __table_args__ = (
        db.Index('ix_recovery_codes_user_id', 'user_id'),
        db.UniqueConstraint('code_hash', name='uq_recovery_codes_code_hash'),
    )

    user = db.relationship('User', foreign_keys=[user_id],
                           backref='recovery_codes')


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
