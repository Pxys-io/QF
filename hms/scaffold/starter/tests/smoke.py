"""Generated QF smoke test: login, dashboard, list, create, edit and update.

Run via `qf test` (which provisions an isolated temporary SQLite database), or
directly with the project QF environment already configured.
"""
from __future__ import annotations

from hms import create_app
from hms.extensions import db
from hms.services.qf_models import get_model

app = create_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

login_page = client.get('/auth/login')
assert login_page.status_code == 200, login_page.status_code
response = client.post('/auth/login',
                       data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=False)
assert response.status_code == 302, ('login', response.status_code)
print('OK login')

response = client.get('/q/home.dashboard')
assert response.status_code == 200, ('dashboard', response.status_code)
html = response.get_data(as_text=True)
assert 'Total items' in html and 'Items' in html
print('OK widget dashboard renders')

response = client.get('/q/starter.items')
assert response.status_code == 200, ('list', response.status_code)
list_html = response.get_data(as_text=True)
assert 'No items yet' in list_html
assert 'name="q"' in list_html, 'boolean search: true must render a search input'
print('OK CRUD list renders with search input')

response = client.post('/q/starter.items/action/starter.item.create', data={
    'name': 'Starter Widget',
    'sku': 'ST-001',
    'category_id': '',
    'quantity': '3',
    'unit_price': '12.50',
    'notes': 'Created by generated smoke test',
    'is_active': '1',
}, follow_redirects=False)
assert response.status_code == 302, ('create', response.status_code)
StarterItems = get_model('StarterItems')
with app.app_context():
    rows = StarterItems.query.all()
    assert len(rows) == 1, len(rows)
    item_id = rows[0].id
    assert rows[0].name == 'Starter Widget'
    assert rows[0].quantity == 3
print('OK create')

response = client.get(f'/q/starter.items/edit?item_id={item_id}')
assert response.status_code == 200, ('edit page', response.status_code)
html = response.get_data(as_text=True)
assert 'Starter Widget' in html and 'ST-001' in html
assert f'value="{item_id}"' in html
print('OK edit form is prefilled from the single query')

response = client.post('/q/starter.items/action/starter.item.update', data={
    'item_id': str(item_id),
    'name': 'Starter Widget Updated',
    'sku': 'ST-001',
    'category_id': '',
    'quantity': '7',
    'unit_price': '15.75',
    'notes': 'Updated by generated smoke test',
    'is_active': '1',
}, follow_redirects=False)
assert response.status_code == 302, ('update', response.status_code)
with app.app_context():
    db.session.expire_all()
    rows = StarterItems.query.all()
    assert len(rows) == 1, f'update must not insert a duplicate: {len(rows)}'
    assert rows[0].id == item_id
    assert rows[0].name == 'Starter Widget Updated'
    assert rows[0].quantity == 7
    assert abs(float(rows[0].unit_price) - 15.75) < 0.001
print('OK update edits the existing row without duplicating it')

response = client.get('/q/starter.items')
assert response.status_code == 200
assert 'Starter Widget Updated' in response.get_data(as_text=True)
print('OK list reflects the updated row')
print('STARTER SMOKE TEST PASSED')
