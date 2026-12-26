"""Guard against endpoint-name leaks in dynamic navigation/quick actions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DATABASE_URL', 'sqlite:///' + os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'instance', 'test.db'))
from app import app

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
c.post('/auth/login', data={'username': 'admin', 'password': 'admin123'}, follow_redirects=True)

# A route name that is NOT in static/js/main.js's legacy hardcoded map.
c.post('/q/system.admin/action/system.menu.save', data={
    'name': 'audit_menu_check', 'display_name': 'Audit Check',
    'menu_type': 'link', 'action_type': 'path',
    'action_target': '/q/reports.overview/audit', 'sort_order': '99',
})
c.post('/q/system.admin/action/system.quick.save', data={
    'name': 'modules_quick_check', 'display_name': 'Modules Check',
    'icon': 'fas fa-cog', 'color': 'primary', 'action_type': 'path',
    'action_target': '/q/system.admin', 'is_active': 'y', 'sort_order': '99',
})


def flatten(items):
    for item in items:
        yield item
        yield from flatten(item.get('children', []))


menu = c.get('/q/api/query/system.menu_items').get_json()['menu_items']
item = next(i for i in flatten(menu) if i['name'] == 'audit_menu_check')
assert item['url'] == '/q/reports.overview/audit', item
assert item['url'].startswith('/') and item['url'] != '#', item

actions = c.get('/q/api/query/system.quick_actions_api').get_json()['actions']
action = next(a for a in actions if a['name'] == 'modules_quick_check')
assert action['url'] == '/q/system.admin', action
assert action['url'].startswith('/') and action['url'] != '#', action
assert action['display_name'] == 'Modules Check', action

print('NAVIGATION RESOLUTION PASSED')
