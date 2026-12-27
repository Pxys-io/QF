import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
INSTANCE_DIR = os.path.join(BASE_DIR, 'instance')
os.makedirs(INSTANCE_DIR, exist_ok=True)

DEFAULT_DATABASE_URI = 'sqlite:///' + os.path.join(INSTANCE_DIR, 'hms.db')


def _database_uri():
    """Return the configured database URI, normalising legacy postgres URLs.

    The project currently targets SQLite for local development. If a
    PostgreSQL URL is still present in the environment we keep it as-is so the
    app can be pointed at Postgres again later.
    """
    uri = os.environ.get('DATABASE_URL') or DEFAULT_DATABASE_URI

    # Heroku-style postgres:// URLs are not understood by SQLAlchemy 2.x.
    if uri.startswith('postgres://'):
        uri = uri.replace('postgres://', 'postgresql://', 1)

    return uri


class Config:
    """Base configuration class"""

    SECRET_KEY = (os.environ.get('SECRET_KEY')
                  or os.environ.get('SESSION_SECRET')
                  or 'hospital-mgmt-dev-secret-key')

    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {}

    if SQLALCHEMY_DATABASE_URI.startswith('sqlite'):
        SQLALCHEMY_ENGINE_OPTIONS = {
            'connect_args': {'timeout': 30},
            'pool_pre_ping': True,
            'pool_recycle': 300,
            'pool_size': 10,
            'max_overflow': 20,
        }
    # Connection pooling options are only valid for server databases.
    else:
        SQLALCHEMY_ENGINE_OPTIONS = {
            'pool_recycle': 300,
            'pool_pre_ping': True,
            'pool_size': 10,
            'max_overflow': 20,
        }

    # Session configuration / hardening
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_COOKIE_SECURE = (
        os.environ.get('SESSION_COOKIE_SECURE', '').lower() in ('1', 'true', 'yes', 'on')
    )
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.environ.get('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_IDLE_TIMEOUT_MINUTES = int(os.environ.get('SESSION_IDLE_TIMEOUT_MINUTES') or 30)
    SESSION_ABSOLUTE_TIMEOUT_HOURS = int(os.environ.get('SESSION_ABSOLUTE_TIMEOUT_HOURS') or 8)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE

    # File upload configuration (always absolute so send_from_directory is stable)
    _upload_folder = os.environ.get('UPLOAD_FOLDER') or 'uploads'
    UPLOAD_FOLDER = (_upload_folder if os.path.isabs(_upload_folder)
                     else os.path.join(BASE_DIR, _upload_folder))
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # 50MB max file size
    ALLOWED_EXTENSIONS = {
        'image': {'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'svg'},
        'video': {'mp4', 'avi', 'mov', 'wmv', 'flv', 'webm', 'mkv'},
        'document': {'pdf', 'doc', 'docx', 'txt', 'rtf', 'odt'},
        'spreadsheet': {'xls', 'xlsx', 'csv', 'ods'},
        'presentation': {'ppt', 'pptx', 'odp'},
        'archive': {'zip', 'rar', '7z', 'tar', 'gz'},
        'audio': {'mp3', 'wav', 'ogg', 'flac', 'aac'},
    }

    # Security configuration
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600  # 1 hour

    # Pagination configuration
    RECORDS_PER_PAGE = 20
    MAX_RECORDS_PER_PAGE = 100

    # Application settings
    HOSPITAL_NAME = os.environ.get('HOSPITAL_NAME') or 'HealthOS'
    HOSPITAL_ADDRESS = os.environ.get('HOSPITAL_ADDRESS') or '123 Healthcare Ave, Medical City'
    HOSPITAL_PHONE = os.environ.get('HOSPITAL_PHONE') or '+1-555-HOSPITAL'

    # Email configuration (for future use)
    MAIL_SERVER = os.environ.get('MAIL_SERVER')
    MAIL_PORT = int(os.environ.get('MAIL_PORT') or 587)
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'true').lower() in ['true', 'on', '1']
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')

    # Audit log retention (days)
    AUDIT_LOG_RETENTION_DAYS = int(os.environ.get('AUDIT_LOG_RETENTION_DAYS') or 2555)  # 7 years

    # Backup configuration
    BACKUP_ENABLED = os.environ.get('BACKUP_ENABLED', 'false').lower() in ['true', 'on', '1']
    BACKUP_SCHEDULE = os.environ.get('BACKUP_SCHEDULE') or 'daily'
    BACKUP_RETENTION_DAYS = int(os.environ.get('BACKUP_RETENTION_DAYS') or 30)


class DevelopmentConfig(Config):
    """Development configuration"""
    DEBUG = True
    SQLALCHEMY_ECHO = False  # Set to True to log SQL queries


class ProductionConfig(Config):
    """Production configuration"""
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    WTF_CSRF_SSL_STRICT = True


class TestingConfig(Config):
    """Testing configuration"""
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False


# Configuration dictionary
config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig,
}
