"""Standalone QF Builder application test.

The builder must run as its own Flask application, authenticate administrators
against the shared user table, expose only builder routes, and stay out of the
HMS application surface.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
os.environ['QF_PROJECTS_DIR'] = '/tmp/qf-builder-standalone-projects'
shutil.rmtree(os.environ['QF_PROJECTS_DIR'], ignore_errors=True)
sys.path.insert(0, str(ROOT))

from qf_builder_app import create_builder_app  # noqa: E402

builder = create_builder_app()
builder.config['WTF_CSRF_ENABLED'] = False
client = builder.test_client()
response = client.get('/builder')
assert response.status_code == 302, response.status_code
assert '/builder/auth/login' in response.headers['Location']
assert client.get('/builder/auth/login').status_code == 200
assert client.post('/builder/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302
assert client.get('/builder').status_code == 200
assert client.get('/builder/language').status_code == 200
html = client.get('/builder').get_data(as_text=True)
assert 'QF Builder' in html
assert 'app-sidebar' not in html  # no HMS shell/navigation
assert 'qf_builder_session' in builder.config['SESSION_COOKIE_NAME']
print('OK standalone builder app and isolated session')

response = client.post('/builder/projects',
                       data={'name': 'Standalone Check',
                             'slug': 'standalone-check'},
                       follow_redirects=False)
assert response.status_code == 302
assert client.get('/builder/standalone-check').status_code == 200
assert client.get('/q/patient.list').status_code == 404
assert client.post('/builder/standalone-check/delete',
                   follow_redirects=False).status_code == 302
print('OK builder project flow without HMS page routes')

from app import app as hms_app  # noqa: E402
hms = hms_app.test_client()
redirected = hms.get('/builder')
assert redirected.status_code == 302
assert '5001/builder' in redirected.headers['Location']
assert hms.get('/builder/language').status_code == 404
print('OK HMS redirects to the standalone builder, no builder pages')
print('STANDALONE BUILDER TEST PASSED')
