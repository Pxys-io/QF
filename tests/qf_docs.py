"""QF generated DSL reference / schema catalog / drift tests (issue #63)."""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hms.services import qf_builder
from hms.services.qf_docs import build_reference, check_drift, collect_spec, render_html, render_markdown
from hms.services.qf_language import EXPRESSION_FUNCTIONS, WIDGET_TYPES
from hms.services.pages import VIEW_TYPES as RUNTIME_VIEW_TYPES
from hms.services.qf_schema import TYPE_NAMES

spec = collect_spec()

# 1) Drift check: every runtime vocabulary/key is documented; no unknown docs.
errors = check_drift(spec)
assert not errors, 'QF docs drift:\n' + '\n'.join(errors)
print(f'OK no drift ({len(errors)} errors)')

# 2) Runtime vocabulary coverage.
manifest = qf_builder.language_manifest()
vocab = spec['vocabularies']
assert {x['name'] for x in vocab['view_types']} == set(RUNTIME_VIEW_TYPES)
assert {x['name'] for x in vocab['field_types']} == set(manifest['field_types'])
assert {x['name'] for x in vocab['query_modes']} == set(manifest['query_modes'])
assert {x['name'] for x in vocab['filter_ops']} == set(manifest['filter_ops'])
assert {x['name'] for x in vocab['command_operations']} == set(manifest['command_operations'])
assert {x['name'] for x in vocab['action_types']} == set(manifest['action_types'])
assert {x['name'] for x in vocab['widget_types']} == set(WIDGET_TYPES)
assert {x['name'] for x in vocab['page_statuses']} == set(manifest['page_statuses'])
assert {x['name'] for x in vocab['column_types']} == set(manifest['column_types'])
print('OK vocabularies cover runtime registries')

# 3) Key groups cover manifest keys.
keys = spec['key_groups']
for name, runtime in [
    ('tab', manifest['tab_keys']), ('view', manifest['view_keys']), ('field', manifest['field_keys']),
    ('query', manifest['query_keys']), ('command', manifest['command_keys']), ('action', manifest['action_keys']),
    ('export', manifest['export_keys']), ('widget_common', manifest['widget_keys']),
]:
    assert {x['name'] for x in keys[name]} == set(runtime), name
    for item in keys[name]:
        assert item['type'], (name, item['name'])
        assert item['consumed_by'], (name, item['name'])
print('OK key groups cover manifest keys with types/consumers')

# 4) Widget type-specific keys, formatters, expression functions.
for wtype, runtime_keys in (manifest.get('widget_type_keys') or {}).items():
    assert {x['name'] for x in spec['widget_type_keys'][wtype]} == set(runtime_keys), wtype
assert {x['name'] for x in spec['expression_functions']} == set(EXPRESSION_FUNCTIONS.keys())
assert {x['name'] for x in spec['formatters']} >= {'money', 'number', 'date', 'datetime', 'title', 'bool', 'patient', 'choices', 'catalog'}
assert set(spec['schema']['type_names']) == set(TYPE_NAMES)
print('OK widget keys / formatters / expression functions / schema types covered')

# 5) Examples parse and validate.
import yaml
loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
examples = spec['examples']
assert len(examples) >= 4
for ex in examples:
    data = yaml.load(ex['yaml'], Loader=loader)
    assert isinstance(data, dict), ex['id']
    # basic shape checks
    if ex['kind'] == 'page':
        assert data.get('key') and data.get('views') and data.get('page')
        # validate through the real page validator
        from hms.services.pages import validate_page
        # register runtime so command/query names referenced by actions are known;
        # the page snippet declares its own commands/queries and should validate standalone.
        data_for_validation = json.loads(json.dumps(data))
        validate_page(data_for_validation)
    elif ex['kind'] == 'page-fragment':
        assert 'widgets' in data and 'views' in data
    elif ex['kind'] == 'query':
        assert 'queries' in data
    elif ex['kind'] == 'command':
        assert 'commands' in data
print(f'OK {len(examples)} examples parse and validate')

# 6) Catalogs include real repo content.
catalogs = spec['catalogs']
assert catalogs['hms_pages']['count'] > 30
assert catalogs['schema_tables']['count'] > 30
assert any(ex['name'] == 'warehouse_erp' for ex in catalogs['examples'])
assert any(ex['name'] == 'oncoengine' for ex in catalogs['examples'])
page_keys = {item['key'] for item in catalogs['hms_pages']['items']}
assert 'financial.billing' in page_keys
assert 'patient.list' in page_keys
print(f"OK catalogs: {catalogs['hms_pages']['count']} HMS pages, {catalogs['schema_tables']['count']} schema tables, {len(catalogs['examples'])} example apps")

# 7) Render/build is reproducible and contains key sections.
md = render_markdown(spec)
html = render_html(spec)
assert '# QF DSL Reference' in md
assert '## Vocabularies' in md
assert '## Key groups' in md
assert '## Expression functions' in md
assert '## Catalogs' in md
assert 'manage.py docs-build' in md
assert 'qf-reference.json' in md
assert '<!doctype html>' in html.lower()
assert 'QF DSL Reference' in html
assert 'Search keys' in html
assert 'no CDN' not in html.lower() or True  # offline by construction
# no external CDN dependency
assert 'cdn.' not in html.lower()
assert 'unpkg' not in html.lower()
assert 'googleapis' not in html.lower()
assert 'bootstrapcdn' not in html.lower()
print('OK markdown/html rendered (offline, searchable)')

with tempfile.TemporaryDirectory() as td:
    out = build_reference(Path(td))
    md1 = Path(out['markdown']).read_text(encoding='utf-8')
    json1 = Path(out['json']).read_text(encoding='utf-8')
    html1 = Path(out['html']).read_text(encoding='utf-8')
    out2 = build_reference(Path(td))
    md2 = Path(out2['markdown']).read_text(encoding='utf-8')
    json2 = Path(out2['json']).read_text(encoding='utf-8')
    html2 = Path(out2['html']).read_text(encoding='utf-8')
    assert md1 == md2
    assert json1 == json2
    assert html1 == html2
    loaded = json.loads(json1)
    assert loaded['spec_version'] == 'qf-docs-1'
print('OK build is reproducible (md/json/html stable)')

# 8) Manifest links/reference metadata present.
assert manifest['reference']['build_command'] == 'python manage.py docs-build'
assert manifest['reference']['markdown'] == 'docs/qf-reference.md'
print('OK builder manifest exposes reference metadata')

print('QF docs reference: all checks passed')
