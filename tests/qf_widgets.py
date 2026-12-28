"""Qrokflow page widget regressions.

Runs the real app against an isolated SQLite database and an isolated QF pages
directory under /tmp. It exercises all six page widget types (metric, list,
chart, detail, quick_actions, custom), shared `_*.yaml` widgets and page
overrides, view-level widget overrides/inline widgets, permissions, query error
degradation, validation and legacy dashboard/widget behaviour.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parent.parent
PAGES = Path('/tmp/qf-widgets-pages')
BAD_DIR = Path('/tmp/qf-widgets-bad-pages')
DB = Path('/tmp/qf-widgets-test.db')
for suffix in ('', '-wal', '-shm'):
    Path(str(DB) + suffix).unlink(missing_ok=True)
shutil.rmtree(PAGES, ignore_errors=True)
shutil.rmtree(BAD_DIR, ignore_errors=True)

# Start from the real page definitions (so legacy system.admin widget preview
# and existing queries stay available) and add/override test pages.
PAGES.mkdir(parents=True, exist_ok=True)
for pack_folder in (ROOT / 'packs' / 'core_platform' / 'pages',
                    ROOT / 'packs' / 'healthcare' / 'pages'):
    for source in sorted(pack_folder.glob('*.yaml')):
        destination = PAGES / source.name
        if source.name.startswith('_') and destination.exists():
            incoming = yaml.safe_load(source.read_text(encoding='utf-8')) or {}
            merged = yaml.safe_load(destination.read_text(encoding='utf-8')) or {}
            for key, value in incoming.items():
                if isinstance(value, dict) and isinstance(merged.get(key), dict):
                    merged[key] = {**merged[key], **value}
                else:
                    merged[key] = value
            destination.write_text(yaml.safe_dump(merged, sort_keys=False),
                                   encoding='utf-8')
        else:
            shutil.copyfile(source, destination)
BAD_DIR.mkdir(parents=True, exist_ok=True)

ENV = {
    **os.environ,
    'DATABASE_URL': f'sqlite:///{DB}',
    'QF_PAGES_DIR': str(PAGES),
    'QF_AUTO_MIGRATE': '0',
    'TZ': 'UTC',
}
for stray in ('QF_APP_DIR', 'QF_DB_DIR', 'QF_DB_MANIFEST', 'QF_SEED_PROFILE'):
    ENV.pop(stray, None)
os.environ.update(ENV)


def dump(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')


# ---------------------------------------------------------------------------
# Shared widgets, queries and reusable definitions
# ---------------------------------------------------------------------------
shared = {
    'version': 1,
    'description': 'Shared widget fixtures for the isolated test project.',
    'definitions': {
        'widget_quick_item': {
            'params': {'label': 'Open items'},
            'value': {
                'label': '{{ label }}',
                'icon': 'fas fa-box',
                'page': 'test.widgets',
                'params': {'q': '$q', 'id': '=5'},
            },
        },
    },
    'widgets': {
        'shared_metric': {
            'type': 'metric',
            'title': 'Shared metric widget',
            'query': 'widgets.facts',
            'value': 'users',
            'col': 3,
            'icon': 'fas fa-users',
        },
        # _shared.yaml default; home_dashboard.yaml overrides this same key.
        'overridden': {
            'type': 'metric',
            'title': 'Shared override title',
            'query': 'widgets.facts',
            'expr': 'data.users + 10000',
            'col': 3,
        },
        'param_metric': {
            'type': 'metric',
            'title': 'Param metric',
            'query': 'widgets.param_echo',
            'value': 'chosen',
            'params': {'chosen': 'default-value'},
            'col': 4,
        },
    },
    'queries': {
        'widgets.facts': {
            'permission': 'view_dashboard',
            'constant': {'users': 4217, 'total': 709, 'marker': 'facts-marker'},
        },
        'widgets.param_echo': {
            'permission': 'view_dashboard',
            'constant': {
                'chosen': {'param': 'chosen', 'default': 'none'},
            },
        },
        'widgets.rows': {
            'permission': 'view_dashboard',
            'model': 'User',
            'rows': {
                'id': 'id',
                'username': 'username',
                'name': {'expr': "record.first_name + ' ' + record.last_name"},
            },
            'order': [{'field': 'username'}],
            'paginate': False,
        },
        'widgets.detail': {
            'permission': 'view_dashboard',
            'model': 'User',
            'rows': {
                'id': 'id',
                'username': 'username',
                'name': {'expr': "record.first_name + ' ' + record.last_name"},
            },
            'order': [{'field': 'id'}],
            'limit': 1,
            'paginate': False,
        },
        'widgets.chart': {
            'permission': 'view_dashboard',
            'constant': {
                'series': [{
                    'key': 'monthly',
                    'label': 'Monthly signups',
                    'color': '#0d6efd',
                    'points': [
                        {'x': '2026-01', 'y': 3},
                        {'x': '2026-02', 'y': 5},
                    ],
                }],
            },
        },
        'widgets.auto': {
            'permission': 'view_dashboard',
            'constant': {'value': 7771, 'other': 'ignored'},
        },
        'widgets.custom': {
            'permission': 'view_dashboard',
            'constant': {'message': 'hello-custom-payload', 'total': 99},
        },
        # A declared query whose execution fails; the widget must degrade.
        'widgets.boom': {
            'permission': 'view_dashboard',
            'service': 'widgets_missing_service',
        },
        'widgets.legacy_stats': {
            'permission': 'view_dashboard',
            'constant': {
                'stats': {'value': {'total_patients': 987654}},
            },
        },
    },
}
dump(PAGES / '_widgets_shared.yaml', shared)

# ---------------------------------------------------------------------------
# Widget definitions reused by the dashboard and the normal view page
# ---------------------------------------------------------------------------
common_widgets = {
    'metric_widget': {
        'type': 'metric',
        'title': 'Active accounts',
        'subtitle': 'All registered users',
        'icon': 'fas fa-users',
        'query': 'widgets.facts',
        'value': 'users',
        'col': 4,
        'link': {'page': 'test.widgets', 'params': {'q': 'metrics'}},
    },
    'expr_metric': {
        'type': 'metric',
        'title': 'Computed metric',
        'query': 'widgets.facts',
        'expr': 'data.total * 2',
        'col': 4,
    },
    'auto_metric': {
        'type': 'metric',
        'title': 'Auto metric',
        'query': 'widgets.auto',
        'col': 4,
    },
    'secret_widget': {
        'type': 'metric',
        'title': 'Secret metric',
        'query': 'widgets.facts',
        'expr': 'data.users + 30000',
        'permission': 'widget_secret_perm',
        'col': 4,
    },
    'broken_widget': {
        'type': 'metric',
        'title': 'Broken metric',
        'query': 'widgets.boom',
        'empty': 'Metric unavailable',
        'col': 4,
    },
    'list_widget': {
        'type': 'list',
        'title': 'Recent accounts',
        'query': 'widgets.rows',
        'limit': 5,
        'columns': [
            'username',
            {'key': 'name', 'label': 'Full name'},
        ],
        'row_page': 'test.widgets',
        'row_tab': 'main',
        'row_param': 'user_id',
        'row_key': 'id',
        'empty': 'No accounts',
        'col': 6,
    },
    'detail_widget': {
        'type': 'detail',
        'title': 'Account detail',
        'query': 'widgets.detail',
        'fields': [
            {'label': 'Username', 'field': 'username'},
            {'label': 'Full name', 'field': 'name'},
        ],
        'empty': 'No account detail',
        'col': 6,
    },
    'chart_widget': {
        'type': 'chart',
        'title': 'Signup chart',
        'query': 'widgets.chart',
        'col': 6,
    },
    'quick_widget': {
        'type': 'quick_actions',
        'title': 'Quick links',
        'actions': [
            {'use': 'widget_quick_item', 'with': {'label': 'Open widgets'}},
            {'label': 'External docs', 'icon': 'fas fa-book',
             'url': 'https://example.test/docs'},
            {'label': 'Secret action', 'icon': 'fas fa-lock',
             'page': 'test.widgets', 'permission': 'widget_secret_perm'},
        ],
        'col': 6,
    },
    'custom_widget': {
        'type': 'custom',
        'key': 'test.custom_widget',
        'title': 'Custom widget card',
        'query': 'widgets.custom',
        'col': 12,
    },
}

home_widgets = {
    **common_widgets,
    # Page-level override wins over _shared.yaml's `overridden`.
    'overridden': {
        'type': 'metric',
        'title': 'Page override title',
        'query': 'widgets.facts',
        'expr': 'data.users + 20000',
        'col': 4,
    },
}
dump(PAGES / 'home_dashboard.yaml', {
    'key': 'home.dashboard',
    'version': 1,
    'status': 'published',
    'name': 'Widget dashboard',
    'description': 'Widget test dashboard.',
    'page': {
        'title': 'Widget dashboard',
        'tabs': [{
            'key': 'overview',
            'label': 'Overview',
            'view': 'dashboard.widgets',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'widgets': home_widgets,
    'views': {
        'dashboard.widgets': {
            'type': 'dashboard',
            'query': 'widgets.legacy_stats',
            'widgets': [
                'metric_widget',
                'expr_metric',
                'auto_metric',
                'shared_metric',
                'overridden',
                'secret_widget',
                'broken_widget',
                'list_widget',
                'detail_widget',
                'chart_widget',
                'quick_widget',
                'custom_widget',
            ],
        },
    },
})

dump(PAGES / 'widgets_lab.yaml', {
    'key': 'test.widgets',
    'version': 1,
    'status': 'published',
    'name': 'Widgets lab',
    'description': 'Normal view with a widgets block.',
    'page': {
        'title': 'Widgets lab',
        'tabs': [{
            'key': 'main',
            'label': 'Main',
            'view': 'widgets.view',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'widgets': common_widgets,
    'views': {
        'widgets.view': {
            'type': 'list',
            'query': 'widgets.rows',
            'columns': [{'key': 'username', 'label': 'Username'}],
            'empty': 'No users',
            'widgets': [
                'metric_widget',
                'expr_metric',
                'auto_metric',
                'shared_metric',
                {
                    'widget': 'param_metric',
                    'col': 6,
                    'params': {'chosen': '=override-value'},
                    'title': 'Param overridden',
                },
                'list_widget',
                'detail_widget',
                'chart_widget',
                'quick_widget',
                'custom_widget',
                'secret_widget',
                {
                    'type': 'metric',
                    'title': 'Inline metric',
                    'query': 'widgets.facts',
                    'value': 'total',
                    'col': 4,
                },
            ],
        },
    },
})

dump(PAGES / 'widget_single.yaml', {
    'key': 'test.single',
    'version': 1,
    'status': 'published',
    'name': 'Single widget view',
    'description': 'View with a single widget key.',
    'page': {
        'title': 'Single widget view',
        'tabs': [{
            'key': 'main',
            'label': 'Main',
            'view': 'single.view',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'views': {
        'single.view': {
            'type': 'list',
            'query': 'widgets.rows',
            'columns': ['username'],
            'widget': 'shared_metric',
        },
    },
})

dump(PAGES / 'widget_header.yaml', {
    'key': 'test.header',
    'version': 1,
    'status': 'published',
    'name': 'Header widget page',
    'description': 'Page header widget area.',
    'page': {
        'title': 'Header widget page',
        'header_widgets': ['metric_widget'],
        'tabs': [{
            'key': 'main',
            'label': 'Main',
            'view': 'header.view',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'widgets': {'metric_widget': common_widgets['metric_widget']},
    'views': {
        'header.view': {
            'type': 'list',
            'query': 'widgets.rows',
            'columns': ['username'],
        },
    },
})

dump(PAGES / 'widget_view.yaml', {
    'key': 'test.widget_view',
    'version': 1,
    'status': 'published',
    'name': 'Widget view',
    'description': 'Widget view with a widget renders a grid.',
    'page': {
        'title': 'Widget view',
        'tabs': [{
            'key': 'main',
            'label': 'Main',
            'view': 'widget.view',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'views': {
        'widget.view': {
            'type': 'widget',
            'widget': 'shared_metric',
        },
    },
})

dump(PAGES / 'legacy_dashboard.yaml', {
    'key': 'test.legacy_dashboard',
    'version': 1,
    'status': 'published',
    'name': 'Legacy dashboard',
    'description': 'Dashboard without widgets keeps the legacy renderer.',
    'page': {
        'title': 'Legacy dashboard',
        'tabs': [{
            'key': 'main',
            'label': 'Main',
            'view': 'legacy.dashboard',
            'permission': 'view_dashboard',
            'default': True,
        }],
    },
    'views': {
        'legacy.dashboard': {
            'type': 'dashboard',
            'query': 'widgets.legacy_stats',
        },
    },
})

# ---------------------------------------------------------------------------
# Reset isolated DB + import app
# ---------------------------------------------------------------------------
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'reset-db'],
               cwd=ROOT, env=ENV, check=True, capture_output=True, text=True)

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from hms.extensions import db  # noqa: E402
from hms.models import QrokflowWidget, Role, User  # noqa: E402
from hms.services.pages import PageError, load_page_file  # noqa: E402
from hms.services.qf_language import QFLanguageError  # noqa: E402

app.config['WTF_CSRF_ENABLED'] = False

with app.app_context():
    admin = User.query.filter_by(username='admin').one()
    admin_id = admin.id

    widget = QrokflowWidget.query.filter_by(key='test.custom_widget').first()
    if widget is None:
        widget = QrokflowWidget(key='test.custom_widget')
        db.session.add(widget)
    widget.name = 'Custom widget test'
    widget.category = 'test'
    widget.description = 'Custom widget fixture'
    widget.status = 'published'
    widget.html_template = '<div class="custom-widget-html-marker">Custom</div>'
    widget.css = '.custom-widget-css-marker { color: red; }'
    widget.js = 'console.log("custom-widget-js-marker");'
    widget.csp = "default-src 'none';"
    widget.height = 220
    widget.preview_data = {}
    db.session.commit()
    custom_widget_id = widget.id

    # A viewer role that lacks the widget's secret permission.
    viewer_role = Role.query.filter_by(name='Widget Viewer').first()
    if viewer_role is None:
        viewer_role = Role(name='Widget Viewer', is_system_role=False)
        db.session.add(viewer_role)
    viewer_role.description = 'Sees only permitted widgets'
    viewer_role.permissions = {'view_dashboard': True}
    viewer_role.table_permissions = {}
    viewer_role.module_permissions = {}
    viewer_role.is_db_admin = False
    db.session.flush()
    viewer = User.query.filter_by(username='widgetviewer').first()
    if viewer is None:
        viewer = User(username='widgetviewer',
                      email='widgetviewer@widgets.local')
        db.session.add(viewer)
    viewer.first_name = 'Widget'
    viewer.last_name = 'Viewer'
    viewer.password_hash = generate_password_hash('viewer123')
    viewer.role_id = viewer_role.id
    viewer.active = True
    db.session.commit()

client = app.test_client()
login = client.post('/auth/login',
                    data={'username': 'admin', 'password': 'admin123'},
                    follow_redirects=False)
assert login.status_code == 302, login.status_code
print('OK isolated widget database seeded and admin signed in')


def get(path: str, test_client=None) -> str:
    response = (test_client or client).get(path)
    assert response.status_code == 200, (path, response.status_code)
    body = response.get_data(as_text=True)
    assert 'Traceback' not in body, path
    return body


# ---------------------------------------------------------------------------
# Dashboard widgets
# ---------------------------------------------------------------------------
body = get('/')
for expected in (
    # metric: value, expr and auto value
    'Active accounts', '4217',
    'Computed metric', '1418',
    'Auto metric', '7771',
    # shared widget + page override
    'Shared metric widget', 'Page override title', '24217',
    # list rows and row link
    'Recent accounts', 'admin', 'System Administrator',
    f'/q/test.widgets/main?user_id={admin_id}',
    # detail fields
    'Account detail', 'Username', 'Full name',
    # chart canvas + series JSON
    'Signup chart', '<canvas', 'Monthly signups', '2026-02',
    # quick actions
    'Quick links', 'Open widgets', 'External docs',
    'https://example.test/docs',
    # custom widget iframe
    'Custom widget card', '<iframe', 'sandbox', 'QROKFLOW_DATA',
    'test.custom_widget', 'custom-widget-html-marker',
    'custom-widget-css-marker', 'custom-widget-js-marker',
    'default-src', 'hello-custom-payload',
    # visible secret widget for admin
    'Secret metric', '34217',
    # metric link
    '/q/test.widgets?q=metrics',
):
    assert expected in body, f'missing {expected!r} on widget dashboard'
assert '<dl' in body, 'detail widget must render a dl card'
assert 'Shared override title' not in body, 'page widget override must win'
assert '14217' not in body, 'shared widget definition must not render over page override'
assert '987654' not in body, 'dashboard with widgets must replace legacy dashboard'
assert 'Appointments today' not in body, 'legacy dashboard leaked into widget dashboard'
assert 'Metric unavailable' in body or 'Broken metric' in body, \
    'broken query widget must degrade visibly'
print('OK all six widget types render on the dashboard')

# ---------------------------------------------------------------------------
# Normal (list) view with a `widgets:` block renders grid above content
# ---------------------------------------------------------------------------
body = get('/q/test.widgets?q=hello')
for expected in (
    'Active accounts', '4217', 'Computed metric', '1418', 'Auto metric', '7771',
    'Shared metric widget', 'Param overridden', 'override-value',
    'Inline metric', '709', 'Recent accounts', 'System Administrator',
    'Account detail', '<dl', 'Signup chart', '<canvas', 'Monthly signups',
    'Quick links', 'Open widgets', 'External docs',
    'https://example.test/docs',
    'Custom widget card', '<iframe', 'QROKFLOW_DATA',
    'hello-custom-payload', 'Secret metric', '34217',
):
    assert expected in body, f'missing {expected!r} on normal view widgets'
assert ('/q/test.widgets?q=hello&id=5' in body
        or '/q/test.widgets?id=5&q=hello' in body), \
    'quick action params must build the page link'
assert 'Param metric' not in body, 'widget title override must win'
assert 'Username' in body, 'normal view content must still render below widgets'
print('OK normal view renders named/override/inline widgets above content')

# Single `widget:` shorthand and widget view grid rendering.
body = get('/q/test.single')
assert 'Shared metric widget' in body and '4217' in body
assert 'admin' in body, 'the list view content still renders'
print('OK single widget shorthand renders')

header_body = get('/q/test.header')
assert 'Active accounts' in header_body and '4217' in header_body, \
    'page header widgets must render on every tab'
print('OK page header widgets render above the tab content')

body = get('/q/test.widget_view')
assert 'Shared metric widget' in body and '4217' in body
print('OK widget view with widget renders the widget grid')

# ---------------------------------------------------------------------------
# Permission-hidden widgets and actions
# ---------------------------------------------------------------------------
viewer_client = app.test_client()
assert viewer_client.post('/auth/login',
                          data={'username': 'widgetviewer',
                                'password': 'viewer123'},
                          follow_redirects=False).status_code == 302
viewer_body = get('/', viewer_client)
assert 'Active accounts' in viewer_body and '4217' in viewer_body
assert 'Shared metric widget' in viewer_body
assert 'Quick links' in viewer_body and 'Open widgets' in viewer_body
assert 'Secret metric' not in viewer_body
assert '34217' not in viewer_body
assert 'Secret action' not in viewer_body
body = get('/')
assert 'Secret action' in body, 'admin should see all quick actions'
assert 'Secret metric' in body
print('OK permission-hidden widgets and actions are not rendered')


# ---------------------------------------------------------------------------
# Query errors degrade the widget without a 500
# ---------------------------------------------------------------------------
response = client.get('/')
assert response.status_code == 200
body = response.get_data(as_text=True)
assert 'Active accounts' in body and '4217' in body, \
    'sibling widgets must still render when one query fails'
assert 'Metric unavailable' in body or 'Broken metric' in body
print('OK widget query error degrades the widget (page stays 200)')

# ---------------------------------------------------------------------------
# Validation rejects malformed widget definitions/references
# ---------------------------------------------------------------------------
def invalid(reason: str, **extra) -> None:
    doc = {
        'key': f'test.bad.{reason}',
        'version': 1,
        'status': 'published',
        'name': 'Bad widget page',
        'page': {
            'title': 'Bad widget page',
            'tabs': [{
                'key': 'main',
                'label': 'Main',
                'view': 'bad.main',
                'permission': 'view_dashboard',
                'default': True,
            }],
        },
        'views': {'bad.main': {'type': 'dashboard'}},
        'queries': {},
    }
    doc.update(extra)
    path = BAD_DIR / f'{reason}.yaml'
    dump(path, doc)
    try:
        load_page_file(str(path))
    except (PageError, QFLanguageError):
        return
    raise AssertionError(f'validation accepted malformed widgets: {reason}')


invalid('unknown_type', **{
    'widgets': {'bad': {'type': 'spinner', 'title': 'Bad'}},
    'views': {'bad.main': {'type': 'dashboard', 'widgets': ['bad']}},
})
invalid('bad_col', **{
    'widgets': {'bad': {
        'type': 'metric', 'title': 'Bad', 'query': 'widgets.facts',
        'value': 'users', 'col': 13,
    }},
    'views': {'bad.main': {'type': 'dashboard', 'widgets': ['bad']}},
})
invalid('missing_ref', **{
    'views': {'bad.main': {'type': 'dashboard', 'widgets': ['ghost_widget']}},
})
invalid('malformed_widgets', **{
    'widgets': ['not-a-mapping'],
})
invalid('malformed_definition', **{
    'widgets': {'bad': 'not-a-mapping'},
    'views': {'bad.main': {'type': 'dashboard', 'widgets': ['bad']}},
})
invalid('missing_header_ref', **{
    'page': {
        'title': 'Bad header',
        'header_widgets': ['ghost_widget'],
        'tabs': [{'key': 'main', 'label': 'Main', 'view': 'bad.main',
                  'permission': 'view_dashboard', 'default': True}],
    },
})
print('OK widget validation rejects bad type/col/ref/malformed mapping')

# ---------------------------------------------------------------------------
# Legacy dashboard and legacy widget preview remain intact
# ---------------------------------------------------------------------------
legacy_body = get('/q/test.legacy_dashboard')
assert '987654' in legacy_body, 'legacy dashboard renderer must be untouched'
assert 'Shared metric widget' not in legacy_body
print('OK legacy dashboard without widgets still renders')

preview = get(f'/q/system.admin/widget-preview?widget_id={custom_widget_id}')
assert 'qrokflow-custom-widget' in preview
assert client.get('/q/system.admin/widgets').status_code == 200
print('OK legacy widget preview and widget catalogue still render')

print('QF WIDGET TESTS PASSED')
