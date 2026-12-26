"""Structural audit for the Qrokflow 1.1 migration.

This test does not touch the live database. It catches the failure modes that
parallel migration creates:

* duplicate YAML keys (a later block silently replacing an earlier one)
* the same query/command declared in two page files
* a page referencing an unregistered query or command
* legacy Python option queries left in page definitions
"""
import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import app
from hms.services.qf_queries import QUERIES
from hms.capabilities.registry import COMMANDS
from hms.services.pages import page_files, register_page_runtime


class UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(
                f'duplicate YAML key {key!r} at line {key_node.start_mark.line + 1}')
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)

queries = {}
commands = {}
errors = []

for path in page_files():
    try:
        data = yaml.load(Path(path).read_text(), Loader=UniqueKeyLoader) or {}
    except Exception as exc:
        errors.append(f'{os.path.basename(path)}: {exc}')
        continue
    for name in (data.get('queries') or {}):
        queries.setdefault(name, []).append(os.path.basename(path))
    for name in (data.get('commands') or {}):
        commands.setdefault(name, []).append(os.path.basename(path))

for name, paths in queries.items():
    if len(paths) > 1:
        errors.append(f'query {name!r} declared in multiple files: {paths}')
for name, paths in commands.items():
    if len(paths) > 1:
        errors.append(f'command {name!r} declared in multiple files: {paths}')

with app.app_context():
    documents = register_page_runtime()
    for document in documents:
        page_key = document.get('key')
        for view_key, view in (document.get('views') or {}).items():
            for field in ('query', 'summary_query', 'chips_query', 'banner_query',
                          'columns_query', 'fields_query'):
                name = view.get(field)
                if name and name not in QUERIES:
                    errors.append(
                        f'{page_key}/{view_key}: unknown {field} {name!r}')
            for field in (view.get('fields') or []):
                name = field.get('options_query')
                if name and name not in QUERIES:
                    errors.append(
                        f'{page_key}/{view_key}: unknown field query {name!r}')
                if name == 'settings.catalog_item_options':
                    errors.append(
                        f'{page_key}/{view_key}: legacy catalog query on {field.get("key")}')
            for filter_item in (view.get('filters') or []):
                name = filter_item.get('options_query')
                if name and name not in QUERIES:
                    errors.append(
                        f'{page_key}/{view_key}: unknown filter query {name!r}')
        for action_key, action in (document.get('actions') or {}).items():
            name = action.get('command')
            if name and not action.get('command_spec') and name not in COMMANDS:
                errors.append(
                    f'{page_key}: action {action_key!r} unknown command {name!r}')

if errors:
    print('QF MIGRATION AUDIT FAILED')
    for error in errors:
        print(' -', error)
    raise SystemExit(1)

print(f'QF MIGRATION AUDIT PASSED: {len(documents)} pages, '
      f'{len(queries)} YAML queries, {len(commands)} YAML commands')
