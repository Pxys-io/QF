"""Shared Flask extensions and SQLite connection policy."""

import sqlite3

from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import Column, Integer, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class TenantOwned:
    """Mixin adding the mandatory row-level tenant discriminator.

    Every tenant-owned ORM model inherits this mixin so ``tenant_id`` is part
    of both the ORM model and the YAML-owned physical schema.  The default is
    the seed tenant id 1; QF runtime events overwrite it with the authenticated
    actor's tenant on insert.
    """

    tenant_id = Column(Integer, nullable=False, default=1)


db = SQLAlchemy(model_class=Base)
migrate = Migrate()
login_manager = LoginManager()
csrf = CSRFProtect()


@event.listens_for(Engine, 'connect')
def _set_sqlite_pragmas(dbapi_connection, connection_record):
    """WAL + busy timeout keep multi-threaded SQLite writes reliable."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.execute('PRAGMA synchronous=NORMAL')
        cursor.execute('PRAGMA foreign_keys=ON')
        cursor.execute('PRAGMA busy_timeout=30000')
        cursor.close()
