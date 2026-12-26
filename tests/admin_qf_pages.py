"""Administrator QF page index test.

Proves the Administration → QF pages tab is a Qrokflow page that lists every
published QF page and links to the standalone builder.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault(
    'DATABASE_URL', f'sqlite:///{ROOT / "instance" / "test-suite.db"}')
os.environ['QF_AUTO_MIGRATE'] = '0'
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import User  # noqa: E402
from hms.services.pages import sync_pages  # noqa: E402

with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    sync_pages(admin.id)
    db.session.commit()

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
assert client.post('/auth/login',
                   data={'username': 'admin', 'password': 'admin123'},
                   follow_redirects=False).status_code == 302
response = client.get('/q/admin.qf_pages')
assert response.status_code == 200, response.status_code
html = response.get_data(as_text=True)
for marker in ('QF pages', 'admin.qf_pages', 'patient.list',
               'Open QF Builder', 'All pages', 'Published QF pages'):
    assert marker in html, marker
assert 'href="/builder"' in html
response = client.get('/q/system.admin/qf-pages')
assert response.status_code == 200, response.status_code
system_html = response.get_data(as_text=True)
assert 'Published QF pages' in system_html
assert 'admin.qf_pages' in system_html
print('OK administrator QF pages page and System administration tab')
print('ADMIN QF PAGES TEST PASSED')
