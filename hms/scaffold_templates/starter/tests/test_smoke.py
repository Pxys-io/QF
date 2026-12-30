"""Starter smoke test for a QF-scaffolded project.

Run via: qf test
Or directly: python tests/test_smoke.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Ensure project root is importable
sys.path.insert(0, str(ROOT))

# Configure project environment before importing the app.
os.environ.setdefault('QF_PROJECT_DIR', str(ROOT))
os.environ.setdefault('QF_APP_DIR', str(ROOT / 'qf'))
os.environ.setdefault('QF_DB_DIR', str(ROOT / 'qf' / 'db'))
os.environ.setdefault('QF_DB_MANIFEST', str(ROOT / 'qf' / 'db' / 'manifest.yaml'))
os.environ.setdefault('QF_PAGES_DIR', str(ROOT / 'pages'))
os.environ.setdefault('QF_PACKS', 'core_platform')
os.environ.setdefault('QF_SEED_PROFILE', 'default')
# Use an isolated temp DB unless DATABASE_URL already points somewhere explicit.
if not os.environ.get('DATABASE_URL'):
    os.environ['DATABASE_URL'] = 'sqlite:///' + str(ROOT / 'instance' / 'test.db')
os.environ.setdefault('QF_AUTO_MIGRATE', '0')

# Ensure instance dir exists for sqlite
db_url = os.environ['DATABASE_URL']
if db_url.startswith('sqlite:///') and not db_url.startswith('sqlite:////'):
    db_path = Path(db_url[len('sqlite:///'):])
    if not db_path.is_absolute():
        db_path = (ROOT / db_path).resolve()
        os.environ['DATABASE_URL'] = 'sqlite:///' + db_path.as_posix()
    db_path.parent.mkdir(parents=True, exist_ok=True)

from hms import create_app  # noqa: E402
from hms.extensions import db  # noqa: E402


def main() -> None:
    app = create_app(auto_migrate=False)
    app.config['WTF_CSRF_ENABLED'] = False
    app.config['TESTING'] = True

    with app.app_context():
        db.drop_all()
        from hms.services.qf_schema import ensure_schema
        result = ensure_schema(db.engine)
        assert isinstance(result, dict) and 'tables_created' in result, result
        # seed admin
        from qf_cli import _seed_baseline
        _seed_baseline(app)
        # sync pages
        import hms.services.pages as pages_mod
        pages_mod.PAGE_DIRS[:] = [os.environ['QF_PAGES_DIR']]
        from hms.services.pages import sync_pages
        sync_pages()
        db.session.commit()

    client = app.test_client()

    # login page renders
    r = client.get('/auth/login')
    assert r.status_code == 200, r.status_code
    body = r.get_data(as_text=True)
    assert '__QF_TITLE__' in body

    # login
    r = client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=False)
    assert r.status_code == 302, r.status_code

    # dashboard renders with widget
    r = client.get('/q/home.dashboard')
    assert r.status_code == 200, r.status_code
    dash = r.get_data(as_text=True)
    assert 'Total items' in dash or 'Dashboard' in dash

    # items list renders
    r = client.get('/q/starter.items')
    assert r.status_code == 200, r.status_code

    # create item
    r = client.post('/q/starter.items/action/starter.item.create', data={
        'sku': 'SKU-001',
        'name': 'Demo Item',
        'category': 'General',
        'quantity': '5',
        'unit_price': '10.00',
        'is_active': '1',
        'notes': 'Created by smoke test',
    }, follow_redirects=False)
    assert r.status_code == 302, r.status_code

    # list shows item
    r = client.get('/q/starter.items')
    assert r.status_code == 200
    assert 'Demo Item' in r.get_data(as_text=True)

    # edit form renders
    with app.app_context():
        from hms.services.qf_models import get_model
        Items = get_model('Items')
        item = Items.query.filter_by(sku='SKU-001').one()
        item_id = item.id

    r = client.get(f'/q/starter.items?tab=edit&item_id={item_id}')
    assert r.status_code == 200

    # update
    r = client.post('/q/starter.items/action/starter.item.update', data={
        'item_id': str(item_id),
        'sku': 'SKU-001',
        'name': 'Demo Item Updated',
        'category': 'General',
        'quantity': '7',
        'unit_price': '12.00',
        'is_active': '1',
        'notes': 'Updated',
    }, follow_redirects=False)
    assert r.status_code == 302

    r = client.get('/q/starter.items')
    assert 'Demo Item Updated' in r.get_data(as_text=True)

    print('STARTER SMOKE TEST PASSED')


if __name__ == '__main__':
    main()
