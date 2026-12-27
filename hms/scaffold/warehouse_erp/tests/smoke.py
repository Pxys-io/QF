"""Generated smoke test for the warehouse_erp QF template.

Verifies login, the widget dashboard and every warehouse CRUD page render from
the isolated database. Item create/update commands are covered by the starter
template; warehouse laws require the Bend binary in full deployments.
"""
from __future__ import annotations

from hms import create_app

app = create_app()
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()

login_page = client.get('/auth/login')
assert login_page.status_code == 200
html = login_page.get_data(as_text=True)
assert 'Warehouse ERP' in html and 'HealthOS' not in html
response = client.post('/auth/login',
                       data={'username': 'admin', 'password': 'admin123'},
                       follow_redirects=False)
assert response.status_code == 302, ('login', response.status_code)

pages = [
    '/q/home.dashboard',
    '/q/warehouse.items',
    '/q/warehouse.warehouses',
    '/q/warehouse.stock',
    '/q/warehouse.partners',
    '/q/warehouse.purchase_orders',
    '/q/warehouse.sales_orders',
    '/q/warehouse.shipments',
]
for path in pages:
    response = client.get(path)
    assert response.status_code == 200, (path, response.status_code)
print('OK warehouse pages render', len(pages))
print('WAREHOUSE ERP SMOKE TEST PASSED')
