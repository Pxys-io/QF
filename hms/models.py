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
    created_at = Column(TIMESTAMP, default=func.current_timestamp())



class ReportJob(db.Model):
    __tablename__ = 'report_jobs'

    id = Column(Integer, primary_key=True)
    page_key = Column(String(200), nullable=False)
    export_key = Column(String(200), nullable=False)
    format = Column(String(20), default='csv')
    status = Column(String(20), default='queued')
    progress = Column(Integer, default=0)
    params = Column(JSON)
    filename = Column(String(255))
    mime_type = Column(String(100))
    file_path = Column(String(500))
    row_count = Column(Integer, default=0)
    error = Column(Text)
    created_by = Column(Integer)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    started_at = Column(TIMESTAMP)
    completed_at = Column(TIMESTAMP)
    expires_at = Column(TIMESTAMP)


class ScheduledReport(db.Model):
    __tablename__ = 'scheduled_reports'

    id = Column(Integer, primary_key=True)
    name = Column(String(200))
    page_key = Column(String(200), nullable=False)
    export_key = Column(String(200), nullable=False)
    cron = Column(String(100))
    format = Column(String(20), default='csv')
    filters = Column(JSON)
    recipients = Column(JSON)
    active = Column(Boolean, default=True)
    created_by = Column(Integer)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    last_run_at = Column(TIMESTAMP)


class ReportRun(db.Model):
    __tablename__ = 'report_runs'

    id = Column(Integer, primary_key=True)
    scheduled_report_id = Column(Integer)
    job_id = Column(Integer)
    page_key = Column(String(200), nullable=False)
    export_key = Column(String(200), nullable=False)
    format = Column(String(20), default='csv')
    status = Column(String(20), default='queued')
    params = Column(JSON)
    row_count = Column(Integer, default=0)
    file_path = Column(String(500))
    error = Column(Text)
    triggered_by = Column(Integer)
    started_at = Column(TIMESTAMP, default=func.current_timestamp())
    completed_at = Column(TIMESTAMP)


class ReportDelivery(db.Model):
    __tablename__ = 'report_deliveries'

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer)
    recipient = Column(String(255))
    channel = Column(String(50), default='email')
    status = Column(String(20), default='queued')
    adapter = Column(String(50), default='test')
    payload = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    sent_at = Column(TIMESTAMP)


class ReportCache(db.Model):
    __tablename__ = 'report_cache'

    id = Column(Integer, primary_key=True)
    cache_key = Column(String(500), unique=True, nullable=False)
    page_key = Column(String(200))
    query_name = Column(String(200))
    params = Column(JSON)
    result = Column(JSON)
    created_at = Column(TIMESTAMP, default=func.current_timestamp())
    expires_at = Column(TIMESTAMP)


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
