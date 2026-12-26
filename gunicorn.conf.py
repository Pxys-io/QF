"""Gunicorn configuration for HMS.

Runs a single worker with threads (SQLite friendly) and reloads the worker
whenever Python files, templates or static assets change.
"""

import glob
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

bind = os.environ.get('BIND', '0.0.0.0:5000')
workers = int(os.environ.get('WEB_WORKERS', '1'))
threads = int(os.environ.get('WEB_THREADS', '4'))
timeout = int(os.environ.get('WEB_TIMEOUT', '120'))
graceful_timeout = 30
keepalive = 5

# Reload on source/template/static changes (development default).
reload = os.environ.get('GUNICORN_RELOAD', '1').lower() in ('1', 'true', 'on', 'yes')
reload_extra_files = (
    glob.glob(os.path.join(BASE_DIR, 'templates', '**', '*.html'), recursive=True)
    + glob.glob(os.path.join(BASE_DIR, 'static', '**', '*.*'), recursive=True)
)

accesslog = os.path.join(BASE_DIR, 'logs', 'access.log')
errorlog = os.path.join(BASE_DIR, 'logs', 'error.log')
loglevel = os.environ.get('LOG_LEVEL', 'info')
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s %(L)ss'

preload_app = False
