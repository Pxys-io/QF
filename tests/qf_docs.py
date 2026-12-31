"""QF DSL reference generation and drift checks (P1.27 / #63)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import yaml

# Import qf_docs directly by file path to avoid importing hms.__init__ (Flask).
import importlib.util
_spec = importlib.util.spec_from_file_location(
    'qf_docs', os.path.join(ROOT, 'hms', 'services', 'qf_docs.py'))
qf_docs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qf_docs)

EXPRESSION_FUNCTION_DOCS = qf_docs.EXPRESSION_FUNCTION_DOCS
FILTER_OP_DOCS = qf_docs.FILTER_OP_DOCS
FORMATTER_DOCS = qf_docs.FORMATTER_DOCS
WIDGET_TYPE_DOCS = qf_docs.WIDGET_TYPE_DOCS
SNIPPET_PAGE_YAML = qf_docs.SNIPPET_PAGE_YAML
SNIPPET_TABLE_YAML = qf_docs.SNIPPET_TABLE_YAML
REFERENCE_HTML = qf_docs.REFERENCE_HTML
REFERENCE_JSON = qf_docs.REFERENCE_JSON
REFERENCE_MD = qf_docs.REFERENCE_MD
build_docs = qf_docs.build_docs
check_drift = qf_docs.check_drift
collect_examples = qf_docs.collect_examples
collect_pages = qf_docs.collect_pages
collect_schema_catalog = qf_docs.collect_schema_catalog
collect_spec = qf_docs.collect_spec
render_html = qf_docs.render_html
render_json = qf_docs.render_json
render_markdown = qf_docs.render_markdown



spec = collect_spec()
vocab = spec['vocabulary']

# --- widget types (includes search, FSO blocker #1) ---
widget_names = [item['name'] for item in vocab['widget_types']]
for name in ('metric', 'list', 'chart', 'detail', 'quick_actions', 'custom', 'search'):
    assert name in widget_names, widget_names
assert len(widget_names) == len(set(widget_names))
assert all(item.get('description') and not item.get('missing_doc') for item in vocab['widget_types'])
print('OK widget types cover runtime including search')

# --- expression functions (all runtime functions, not regex-truncated) ---
expr_names = [item['name'] for item in vocab['expression_functions']]
# FSO named these as missing before
for name in ('action_url', 'age', 'collect', 'decimal', 'pluck', 'days', 'title', 'to_json',
             't', 'translate', 'is_rtl', 'format_date', 'format_number', 'format_money',
             'max_priority', 'metric_rows', 'flatten_dict', 'number_series'):
    assert name in expr_names, name
# Must match runtime source of truth.
# Prefer live runtime when importable; fall back to AST-parsed source count.
runtime_expr = None
try:
    from hms.services.qf_language import EXPRESSION_FUNCTIONS as _EF
    runtime_expr = list(_EF.keys())
except Exception:
    # Fallback: parse source via qf_docs extractor
    runtime_expr = qf_docs._ast_assign_dict_keys(
        (qf_docs.ROOT / 'hms/services/qf_language.py').read_text(encoding='utf-8'),
        'EXPRESSION_FUNCTIONS')
assert set(expr_names) == set(runtime_expr), (
    f'missing={sorted(set(runtime_expr)-set(expr_names))} extra={sorted(set(expr_names)-set(runtime_expr))}')
assert len(expr_names) == len(runtime_expr)
assert len(expr_names) >= 63, f'expected full expression registry, got {len(expr_names)}'
assert all(not item.get('missing_doc') for item in vocab['expression_functions'])
print(f'OK expression functions cover full runtime ({len(expr_names)})')

# --- formatters / filter ops / command ops / modes ---
formatter_names = [item['name'] for item in vocab['formatters']]
for name in ('money', 'number', 'date', 'datetime', 'title', 'bool', 'patient', 'choices', 'catalog'):
    assert name in formatter_names, formatter_names
assert all(not item.get('missing_doc') for item in vocab['formatters'])

filter_names = [item['name'] for item in vocab['filter_ops']]
for name in ('within', 'date', 'date_eq', 'column_lte', 'column_gte', 'exists', 'empty', 'in_query', 'period'):
    assert name in filter_names, filter_names
mode_names = [item['name'] for item in vocab['runtime_filter_modes']]
assert mode_names == ['empty', 'exists'] or set(mode_names) == {'empty', 'exists'}, mode_names
runtime_filter_names = [item['name'] for item in vocab['runtime_filter_ops']]
for name in ('within', 'date', 'date_eq', 'column_lte', 'column_gte'):
    assert name in runtime_filter_names, runtime_filter_names

command_names = [item['name'] for item in vocab['command_operations']]
for name in ('create', 'update', 'upsert', 'delete', 'soft_delete', 'settings', 'session', 'service'):
    assert name in command_names, command_names
print('OK filter/formatter/command vocab covers runtime')

# --- schema catalog completeness ---
schema = spec['schema_catalog']
assert schema['table_count'] > 0
assert 'report_cache' in schema['tables']
for t in ('report_deliveries', 'report_jobs', 'report_runs', 'report_schedules'):
    assert t in schema['tables'], t
schema_vocab = vocab['schema']
for key in ('type_names', 'column_keys', 'table_keys', 'index_keys', 'unique_keys', 'foreign_key_keys'):
    assert schema_vocab.get(key), key
assert 'name' in schema_vocab['unique_keys']
assert 'name' in schema_vocab['index_keys']
print(f'OK schema catalog covers {schema["table_count"]} tables and schema keys')

# --- page catalog (HMS pages) ---
pages = spec['page_catalog']
page_files = [p['file'] for p in pages if p.get('kind') == 'page']
assert 'system_search.yaml' in page_files, page_files
assert len(page_files) >= 40
# fragments present
fragment_files = [p['file'] for p in pages if p.get('kind') == 'fragment']
assert '_shared.yaml' in fragment_files
print(f'OK page catalog covers {len(page_files)} HMS pages')

# --- examples catalog ---
examples = spec['examples_catalog']
example_names = [e['name'] for e in examples]
assert 'warehouse_erp' in example_names, example_names
# oncoengine/HMS pages are cataloged via page_catalog; an oncoengine example dir may not exist.
warehouse = next(e for e in examples if e['name'] == 'warehouse_erp')
assert warehouse['pages'], 'warehouse_erp should expose pages'
assert any(p.get('file') == 'items.yaml' for p in warehouse['pages'])
print(f'OK examples catalog covers {example_names}')

# --- snippets are valid YAML and structurally meaningful ---
page_snippet = yaml.safe_load(SNIPPET_PAGE_YAML)
assert page_snippet['key'] == 'docs.sample'
assert page_snippet['page']['tabs'][0]['view'] == 'sample.list'
assert 'sample.list' in page_snippet['views']
assert page_snippet['views']['sample.list']['type'] == 'list'
assert 'sample.rows' in page_snippet['queries']
assert page_snippet['queries']['sample.rows']['model'] == 'User'
table_snippet = yaml.safe_load(SNIPPET_TABLE_YAML)
assert 'sample_item' in table_snippet['tables']
assert table_snippet['tables']['sample_item']['columns']['id']['primary_key'] is True
print('OK docs snippets parse as valid YAML')

# --- generated output is reproducible and drift-free ---
md = render_markdown(spec)
js = render_json(spec)
html = render_html(spec)
assert '# Qrokflow DSL Reference' in md
assert 'search' in md.lower()
assert 'format_date' in md
assert 'warehouse_erp' in md
assert 'system_search.yaml' in md
assert 'report_schedules' in md
assert 'docs-build' in md
assert 'docs-check' in md
parsed = json.loads(js)
assert parsed['format'] == 'qf-dsl-reference-v1'
assert len(parsed['vocabulary']['expression_functions']) == len(runtime_expr)
assert 'cdn.' not in html.lower()
assert 'unpkg' not in html.lower()
assert 'warehouse_erp' in html
assert 'search' in html
print('OK rendered reference contains required sections/examples')

# --- drift check catches missing/extra curated docs ---
bad = collect_spec()
# inject a fake runtime item by mutating a copy-like structure
bad_vocab = bad['vocabulary']
# missing doc: add a fake expression function entry
bad_vocab['expression_functions'] = bad_vocab['expression_functions'] + [
    {'name': '__fake_new__', 'description': 'MISSING CURATED DOC FOR expression_function: __fake_new__', 'missing_doc': True}
]
errs = check_drift(bad)
assert any('__fake_new__' in e for e in errs), errs
# extra curated doc: temporarily monkeypatch by checking function directly
orig = dict(qf_docs.FORMATTER_DOCS)
qf_docs.FORMATTER_DOCS['__bogus__'] = 'bogus'
try:
    errs2 = check_drift(collect_spec())
    assert any('__bogus__' in e and 'unknown runtime item' in e for e in errs2), errs2
finally:
    del qf_docs.FORMATTER_DOCS['__bogus__']
    qf_docs.FORMATTER_DOCS.update(orig)
print('OK drift check fails on missing/unknown curated docs')

# --- build/check commands and checked-in files ---
# build docs, then ensure check passes
result = build_docs()
assert Path(REFERENCE_JSON).exists()
assert Path(REFERENCE_MD).exists()
assert Path(REFERENCE_HTML).exists()
errs = check_drift(collect_spec())
assert errs == [], errs
print(f"OK docs-build generated files and docs-check is clean ({result})")

# --- builder manifest alignment sanity (search widget, filter ops) ---
builder_src = (qf_docs.ROOT / 'hms/services/qf_builder.py').read_text(encoding='utf-8')
builder_filter_ops = qf_docs._ast_tuple_strings(builder_src, 'FILTER_OPS')
builder_command_ops = qf_docs._ast_tuple_strings(builder_src, 'COMMAND_OPERATIONS')
builder_widget_types = qf_docs._ast_tuple_strings(builder_src, '_LOCAL_WIDGET_TYPES')
# builder also pulls WIDGET_TYPES from runtime; source should expose search in language
lang_src = (qf_docs.ROOT / 'hms/services/qf_language.py').read_text(encoding='utf-8')
lang_widget_types = qf_docs._ast_tuple_strings(lang_src, 'WIDGET_TYPES')
assert 'search' in lang_widget_types
for op in ('within', 'date', 'date_eq', 'column_lte', 'column_gte'):
    assert op in builder_filter_ops, builder_filter_ops
assert 'session' in builder_command_ops
print('OK builder/runtime source vocab includes runtime search/filter/command ops')

print('QF docs tests passed')
