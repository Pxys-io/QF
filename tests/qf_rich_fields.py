"""P1.19 rich field types: coercion, validation, formatting, sanitization,
composite round-trip, builder manifest/parity, and form rendering."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# --- Pure runtime tests (no DB/app bootstrap required) ----------------------
from hms.services.qf_language import (
    FIELD_TYPES, coerce_field_value, format_field_display,
    render_richtext_html, _sanitize_html, _render_markdown_safe,
    _validate_json_schema_value,
)

# field type registry
for name in ('currency', 'quantity', 'unit', 'address', 'color', 'richtext',
             'markdown', 'json', 'json_schema', 'duration', 'timezone',
             'geolocation', 'coded', 'secret', 'masked'):
    assert name in FIELD_TYPES, name

# currency
v, err = coerce_field_value({'key': 'price', 'label': 'Price', 'type': 'currency', 'required': True},
                            None, {'price__amount': '12.5', 'price__currency': 'usd'})
assert err is None, err
assert v == {'amount': '12.5', 'currency': 'USD'}
assert format_field_display(v, {'type': 'currency'}) == 'USD 12.50'
v, err = coerce_field_value({'key': 'price', 'label': 'Price', 'type': 'currency'},
                            None, {'price__amount': 'x', 'price__currency': 'USD'})
assert err and 'number' in err.lower(), err
v, err = coerce_field_value({'key': 'price', 'label': 'Price', 'type': 'currency'},
                            None, {'price__amount': '10', 'price__currency': 'US'})
assert err and 'iso' in err.lower(), err

# quantity/unit
v, err = coerce_field_value({'key': 'dose', 'label': 'Dose', 'type': 'quantity', 'required': True},
                            None, {'dose__value': '5', 'dose__unit': 'mg'})
assert err is None, err
assert v == {'value': '5', 'unit': 'mg'}
assert format_field_display(v, {'type': 'quantity'}) == '5 mg'
v, err = coerce_field_value({'key': 'dose', 'label': 'Dose', 'type': 'quantity'},
                            None, {'dose__value': '5', 'dose__unit': ''})
assert err and 'unit' in err.lower(), err

# address
v, err = coerce_field_value({'key': 'addr', 'label': 'Address', 'type': 'address'},
                            None, {'addr__line1': '1 Main', 'addr__city': 'Nairobi', 'addr__country': 'KE'})
assert err is None, err
assert format_field_display(v, {'type': 'address'}) == '1 Main, Nairobi, KE'

# geolocation
v, err = coerce_field_value({'key': 'geo', 'label': 'Location', 'type': 'geolocation'},
                            None, {'geo__lat': '-1.286389', 'geo__lng': '36.817223'})
assert err is None, err
assert format_field_display(v, {'type': 'geolocation'}) == '-1.286389, 36.817223'
v, err = coerce_field_value({'key': 'geo', 'label': 'Location', 'type': 'geolocation'},
                            None, {'geo__lat': '999', 'geo__lng': '1'})
assert err and 'latitude' in err.lower(), err

# color
v, err = coerce_field_value({'key': 'c', 'label': 'Color', 'type': 'color'}, '#AAbb00', {})
assert err is None and v == '#aabb00'
v, err = coerce_field_value({'key': 'c', 'label': 'Color', 'type': 'color'}, 'nope', {})
assert err and 'color' in err.lower()

# email / url / timezone / duration
assert coerce_field_value({'key': 'e', 'label': 'Email', 'type': 'email'}, 'a@b.com', {})[1] is None
assert coerce_field_value({'key': 'e', 'label': 'Email', 'type': 'email'}, 'bad', {})[1]
assert coerce_field_value({'key': 'u', 'label': 'URL', 'type': 'url'}, 'https://example.com/x', {})[1] is None
assert coerce_field_value({'key': 'u', 'label': 'URL', 'type': 'url'}, 'javascript:alert(1)', {})[1]
assert coerce_field_value({'key': 'tz', 'label': 'Timezone', 'type': 'timezone'}, 'Africa/Nairobi', {})[1] is None
assert coerce_field_value({'key': 'tz', 'label': 'Timezone', 'type': 'timezone'}, 'Bad/Zone!!', {})[1]
assert coerce_field_value({'key': 'd', 'label': 'Duration', 'type': 'duration'}, 'PT30M', {})[1] is None
assert coerce_field_value({'key': 'd', 'label': 'Duration', 'type': 'duration'}, '01:30', {})[1] is None
assert coerce_field_value({'key': 'd', 'label': 'Duration', 'type': 'duration'}, 'banana', {})[1]

# json / json_schema
v, err = coerce_field_value({'key': 'j', 'label': 'JSON', 'type': 'json'}, '{"a":1}', {})
assert err is None and '"a":1' in v
v, err = coerce_field_value({'key': 'j', 'label': 'JSON', 'type': 'json'}, '{bad', {})
assert err and 'json' in err.lower()
schema = {'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string'}, 'age': {'type': 'integer'}}}
v, err = coerce_field_value({'key': 'j', 'label': 'Meta', 'type': 'json_schema', 'schema': schema}, '{"name":"ok","age":3}', {})
assert err is None
v, err = coerce_field_value({'key': 'j', 'label': 'Meta', 'type': 'json_schema', 'schema': schema}, '{"name":2}', {})
assert err and 'type' in err.lower()
v, err = coerce_field_value({'key': 'j', 'label': 'Meta', 'type': 'json_schema', 'schema': schema}, '{}', {})
assert err and 'required' in err.lower()

# richtext/markdown sanitization (XSS-safe)
bad = '<p>Hello</p><script>alert(1)</script><img src=x onerror=alert(1)><a href="javascript:alert(1)">x</a>'
safe = _sanitize_html(bad)
assert '<script' not in safe.lower()
assert 'onerror' not in safe.lower()
assert 'javascript:' not in safe.lower()
assert '<p>Hello</p>' in safe
md = _render_markdown_safe('# Hi\n\n**Bold** and *it* and [ok](https://e.com) and [bad](javascript:alert(1))\n\n- one')
assert '<h1>' in md
assert '<strong>Bold</strong>' in md
assert '<em>it</em>' in md
assert '<li>one</li>' in md
assert 'javascript:' not in md
assert 'href="https://e.com"' in md
assert render_richtext_html('<script>x</script><b>ok</b>', 'richtext').find('<script') == -1

# secret/masked display
v, err = coerce_field_value({'key': 's', 'label': 'Secret', 'type': 'secret'}, 'supersecret', {})
assert err is None
masked = format_field_display('supersecret', {'type': 'secret'})
assert masked.startswith('••••') and 'super' not in masked
assert format_field_display('abc', {'type': 'masked'}) == '••••'

# coded picker accepts value
v, err = coerce_field_value({'key': 'c', 'label': 'Code', 'type': 'coded'}, 'A01', {})
assert err is None and v == 'A01'

print('OK rich field pure coercion/validation/format/sanitization')

# --- App/DB integration tests ---------------------------------------------
os.environ.setdefault('DATABASE_URL', 'sqlite:////tmp/qf_rich_fields.db')
from app import app
from hms.extensions import db
from hms.services.qf_builder import language_manifest

app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'},
            follow_redirects=True)

manifest = language_manifest()
for name in ('currency', 'quantity', 'unit', 'address', 'color', 'richtext',
             'markdown', 'json', 'json_schema', 'duration', 'timezone',
             'geolocation', 'coded', 'secret', 'masked'):
    assert name in manifest['field_types'], name
assert 'schema' in manifest['field_keys']
assert 'currencies' in manifest['field_keys']
assert manifest['parity_errors'] == [], manifest['parity_errors']
print('OK rich field types present in builder manifest with no parity errors')

# form rendering smoke: create a temp page with rich fields and render it
from hms.services.pages import load_page_file
import yaml

page = {
    'key': 'test.rich_fields',
    'version': 1,
    'status': 'published',
    'name': 'Rich fields test',
    'page': {
        'title': 'Rich fields test',
        'tabs': [{'key': 'form', 'label': 'Form', 'view': 'rf.form', 'default': True}],
    },
    'actions': {
        'save': {'command_spec': {'operation': 'create', 'model': 'SystemSetting',
                                  'fields': {'name': {'field': 'name'}},
                                  'required': ['name']},
                 'message': 'Saved', 'redirect': {'page': 'test.rich_fields'}},
    },
    'views': {
        'rf.form': {
            'type': 'form',
            'action': 'save',
            'fields': [
                {'key': 'name', 'label': 'Name', 'type': 'text', 'required': True},
                {'key': 'price', 'label': 'Price', 'type': 'currency'},
                {'key': 'dose', 'label': 'Dose', 'type': 'quantity'},
                {'key': 'addr', 'label': 'Address', 'type': 'address'},
                {'key': 'color', 'label': 'Color', 'type': 'color'},
                {'key': 'notes_md', 'label': 'Notes', 'type': 'markdown'},
                {'key': 'meta', 'label': 'Meta', 'type': 'json'},
                {'key': 'meta2', 'label': 'Meta2', 'type': 'json_schema',
                 'schema': {'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string'}}}},
                {'key': 'dur', 'label': 'Duration', 'type': 'duration'},
                {'key': 'tz', 'label': 'Timezone', 'type': 'timezone'},
                {'key': 'geo', 'label': 'Location', 'type': 'geolocation'},
                {'key': 'code', 'label': 'Code', 'type': 'coded', 'options_query': 'clinical.codes'},
                {'key': 'secret', 'label': 'Secret', 'type': 'secret'},
            ],
        },
    },
}

# render through the template by writing a temp page definition into the pages dir
import tempfile, shutil, pathlib
pages_dir = pathlib.Path('hms/pages/definitions')
tmp_name = '_test_rich_fields_tmp.yaml'
tmp_path = pages_dir / tmp_name
try:
    tmp_path.write_text(yaml.safe_dump(page, sort_keys=False), encoding='utf-8')
    # load and validate
    from hms.services.pages import load_page_file as lpf
    loaded = lpf(str(tmp_path))
    assert loaded['views']['rf.form']['fields'][1]['type'] == 'currency'
    print('OK rich field page definition loads and validates')

    # hit the rendered page (it will be discovered once loaded by key; easier to render via view route after registering)
    # register it by loading through pages loader
    from hms.services.pages import load_pages, _page_cache, PAGE_DEFS
    # direct render via test client: /q/<key> needs the page in DB or published pages; easier to use the builder? No.
    # We'll just render via Jinja directly using Flask test request context.
    from flask import render_template_string
    from jinja2 import Environment, FileSystemLoader
    env = Environment(loader=FileSystemLoader('templates'))
    # simpler: use the actual app rendering by monkeypatching page lookup
    # Instead, verify the template contains the expected markup by rendering the form template directly.
    with app.test_request_context('/q/test.rich_fields'):
        from flask import render_template
        html = render_template('pages/views/form.html',
                               page={'key': 'test.rich_fields'},
                               view=loaded['views']['rf.form'],
                               view_data={},
                               form_error=None)
    assert 'name="price__amount"' in html
    assert 'name="price__currency"' in html
    assert 'name="dose__value"' in html
    assert 'name="dose__unit"' in html
    assert 'name="addr__line1"' in html
    assert 'name="geo__lat"' in html
    assert 'name="geo__lng"' in html
    assert 'type="color"' in html
    assert 'data-richtext="markdown"' in html
    assert 'data-json-editor="1"' in html
    assert 'name="dur"' in html
    assert 'name="tz"' in html
    assert 'data-autocomplete-query="clinical.codes"' in html
    assert 'data-toggle-secret="field-secret"' in html
    print('OK rich field types render expected form inputs')
finally:
    if tmp_path.exists():
        tmp_path.unlink()

# detail rendering of composite values
with app.test_request_context('/q/test.rich_fields'):
    from flask import render_template
    html = render_template('pages/views/detail.html',
                           view={'sections': []},
                           view_data={'price': {'amount': '12.50', 'currency': 'USD'},
                                      'addr': {'line1': '1 Main', 'city': 'Nairobi', 'country': 'KE'},
                                      'geo': {'lat': '1.2', 'lng': '3.4'},
                                      'dose': {'value': '5', 'unit': 'mg'}})
assert 'USD 12.50' in html
assert '1 Main, Nairobi, KE' in html
assert '1.2, 3.4' in html
assert '5 mg' in html
print('OK composite fields render as single-line display in detail view')

# server-side validation / composite coercion via enforce_payload
from hms.services.qf_permissions import enforce_payload
view = {'fields': [
    {'key': 'price', 'label': 'Price', 'type': 'currency', 'required': True},
    {'key': 'meta', 'label': 'Meta', 'type': 'json_schema',
     'schema': {'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string'}}}},
    {'key': 'email', 'label': 'Email', 'type': 'email'},
]}
# valid composite
data = {'price__amount': '99.5', 'price__currency': 'KES', 'meta': '{"name":"x"}', 'email': 'a@b.com'}
errors = enforce_payload(view, data, None)
assert errors == [], errors
assert data['price'] == {'amount': '99.5', 'currency': 'KES'}
assert '"name":"x"' in data['meta']
print('OK enforce_payload coerces composite and validates json_schema/email')

# invalid cases
bad = {'price__amount': 'xx', 'price__currency': 'USD', 'meta': '{"name":2}', 'email': 'nope'}
errors = enforce_payload({'fields': view['fields']}, bad, None)
assert any('number' in e.lower() for e in errors), errors
assert any('type' in e.lower() or 'required' in e.lower() for e in errors), errors
assert any('email' in e.lower() for e in errors), errors
print('OK invalid rich field values produce friendly errors')

# missing required composite
errors = enforce_payload({'fields': [{'key': 'price', 'label': 'Price', 'type': 'currency', 'required': True}]},
                         {'price__amount': '', 'price__currency': ''}, None)
assert any('required' in e.lower() for e in errors), errors
print('OK required composite field enforced')

print('QF_RICH_FIELDS_OK')
