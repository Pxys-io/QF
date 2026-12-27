"""Consolidated DB registry loader and validator (Plan 21 / Plan 23).

``qf/db/manifest.yaml`` is the single source of truth for tables and relations.
This module reads it, resolves the pack files and validates the whole registry
before the schema engine or any other consumer uses it.

Public contract::

    load_manifest(path=None) -> dict
    load_tables(manifest=None, path=None, include_sources=False) -> dict
    load_relations(manifest=None, path=None, include_sources=False) -> dict
    pack_for_table(table, manifest=None, path=None) -> str
    validate(path=None) -> dict

Malformed input always raises ``QFDBError`` with the file, table or relation in
the message so the offending YAML can be fixed without guessing.
"""
from __future__ import annotations

import os

import re
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.resolver import BaseResolver


class QFDBError(Exception):
    """Raised for a missing manifest file, duplicate entry or bad reference."""


def default_manifest() -> Path:
    try:
        from hms.services.qf_releases import active_runtime_paths
        override = active_runtime_paths()
        if override and override.get('manifest'):
            return Path(override['manifest']).resolve()
    except ImportError:
        pass
    if os.environ.get('QF_DB_MANIFEST'):
        return Path(os.environ['QF_DB_MANIFEST']).resolve()
    if os.environ.get('QF_DB_DIR'):
        return Path(os.environ['QF_DB_DIR']).resolve() / 'manifest.yaml'
    if os.environ.get('QF_APP_DIR'):
        base = Path(os.environ['QF_APP_DIR']).resolve()
        if (base / 'qf' / 'db' / 'manifest.yaml').is_file():
            return base / 'qf' / 'db' / 'manifest.yaml'
        if (base / 'db' / 'manifest.yaml').is_file():
            return base / 'db' / 'manifest.yaml'
    return (Path(__file__).resolve().parents[2] / 'qf' / 'db' /
            'manifest.yaml')


DEFAULT_MANIFEST = default_manifest()

RELATION_TYPES = frozenset({'belongs_to', 'has_many', 'many_to_many'})
NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


# ---------------------------------------------------------------------------
# YAML helpers
# ---------------------------------------------------------------------------

class _UniqueKeyLoader(getattr(yaml, 'CSafeLoader',
                             yaml.SafeLoader)):
    """SafeLoader that rejects duplicate mapping keys instead of last-wins."""


def _construct_mapping(loader, node, deep=False):
    loader.flatten_mapping(node)
    mapping: dict = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ConstructorError(
                'while constructing a mapping', node.start_mark,
                f'found duplicate key {key!r}', key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _read_yaml(path: Path) -> dict:
    try:
        with path.open(encoding='utf-8') as handle:
            data = yaml.load(handle, Loader=_UniqueKeyLoader)
    except ConstructorError as exc:
        mark = getattr(exc, 'problem_mark', None)
        where = f'{path.name}:{mark.line + 1}' if mark else path.name
        raise QFDBError(f'{where}: {exc.problem}') from exc
    except yaml.YAMLError as exc:
        raise QFDBError(f'{path.name}: invalid YAML: {exc}') from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise QFDBError(f'{path.name}: top level must be a mapping')
    return data


def _resolve_manifest(manifest: dict | str | Path | None,
                      path: str | Path | None) -> tuple[dict, Path]:
    """Return ``(manifest dict, qf/db base directory)``."""
    if isinstance(manifest, dict):
        base = (Path(path).parent if path is not None
                else default_manifest().parent)
        return manifest, base

    candidate = manifest if manifest is not None else (
        path or default_manifest())
    candidate = Path(candidate)
    if candidate.is_dir():
        candidate = candidate / 'manifest.yaml'
    loaded = load_manifest(candidate)
    return loaded, candidate.parent


def _shape(manifest: dict, base: Path) -> None:
    where = str(base / 'manifest.yaml')
    paths = manifest.get('paths')
    if not isinstance(paths, dict):
        raise QFDBError(f'{where}: paths must be a mapping')
    for kind in ('tables', 'relations'):
        value = paths.get(kind)
        if not isinstance(value, str) or not value:
            raise QFDBError(f'{where}: paths.{kind} must be a non-empty string')
    packs = manifest.get('packs')
    if not isinstance(packs, dict) or not packs:
        raise QFDBError(f'{where}: packs must be a non-empty mapping')
    for pack, spec in packs.items():
        if not isinstance(spec, dict):
            raise QFDBError(f'{where}: pack {pack!r} must be a mapping')
        for kind in ('tables', 'relations'):
            files = spec.get(kind)
            if not isinstance(files, list):
                raise QFDBError(
                    f'{where}: pack {pack!r} must list {kind} files')


def _pack_files(manifest: dict, base: Path,
                kind: str) -> list[tuple[str, Path, str]]:
    """Resolve every pack file and prove it exists."""
    paths = manifest['paths']
    folder = base / paths[kind]
    result: list[tuple[str, Path, str]] = []
    for pack, spec in manifest['packs'].items():
        for filename in spec[kind]:
            if not isinstance(filename, str) or not filename:
                raise QFDBError(
                    f'{base / "manifest.yaml"}: pack {pack!r} has an invalid '
                    f'{kind} filename')
            file_path = folder / filename
            if not file_path.is_file():
                raise QFDBError(
                    f'{base / "manifest.yaml"}: pack {pack!r} {kind} file '
                    f'not found: {file_path}')
            try:
                label = str(file_path.relative_to(base))
            except ValueError:  # pragma: no cover - defensive
                label = str(file_path)
            result.append((pack, file_path, label))
    return result


# ---------------------------------------------------------------------------
# Public loaders
# ---------------------------------------------------------------------------

def load_manifest(path: str | Path | None = None) -> dict:
    """Load and shape-check the registry manifest."""
    manifest_path = Path(path) if path is not None else default_manifest()
    if manifest_path.is_dir():
        manifest_path = manifest_path / 'manifest.yaml'
    if not manifest_path.is_file():
        raise QFDBError(f'manifest not found: {manifest_path}')
    manifest = _read_yaml(manifest_path)
    _shape(manifest, manifest_path.parent)
    return manifest


def _load_tables(manifest: dict, base: Path) -> tuple[dict[str, dict], dict[str, str],
                                                      dict[str, str]]:
    tables: dict[str, dict] = {}
    sources: dict[str, str] = {}
    packs: dict[str, str] = {}
    for pack, file_path, label in _pack_files(manifest, base, 'tables'):
        data = _read_yaml(file_path)
        raw_tables = data.get('tables') or {}
        if not isinstance(raw_tables, dict):
            raise QFDBError(f'{label}: tables must be a mapping')
        for raw_name, spec in raw_tables.items():
            name = str(raw_name)
            if not NAME_RE.fullmatch(name):
                raise QFDBError(f'{label}: invalid table name {name!r}')
            if name in tables:
                raise QFDBError(
                    f'{label}:{name}: duplicate table already defined in '
                    f'{sources[name]}')
            if not isinstance(spec, dict) or not spec.get('columns'):
                raise QFDBError(
                    f'{label}:{name}: table needs a non-empty columns mapping')
            tables[name] = spec
            sources[name] = label
            packs[name] = pack
    return tables, sources, packs


def load_tables(manifest: dict | str | Path | None = None,
                path: str | Path | None = None,
                include_sources: bool = False):
    """Load every table spec declared by the manifest.

    Returns ``{table: spec}``. With ``include_sources=True`` returns
    ``({table: spec}, {table: source_file})``.
    """
    loaded, base = _resolve_manifest(manifest, path)
    tables, sources, _ = _load_tables(loaded, base)
    if include_sources:
        return tables, sources
    return tables


def _load_relations(manifest: dict, base: Path) -> tuple[dict[str, dict],
                                                         dict[str, str]]:
    relations: dict[str, dict] = {}
    sources: dict[str, str] = {}
    for _pack, file_path, label in _pack_files(manifest, base, 'relations'):
        data = _read_yaml(file_path)
        raw_relations = data.get('relations') or {}
        if not isinstance(raw_relations, dict):
            raise QFDBError(f'{label}: relations must be a mapping')
        for raw_name, entry in raw_relations.items():
            name = str(raw_name)
            if not NAME_RE.fullmatch(name):
                raise QFDBError(f'{label}: invalid relation name {name!r}')
            if name in relations:
                raise QFDBError(
                    f'{label}:{name}: duplicate relation already defined in '
                    f'{sources[name]}')
            if not isinstance(entry, dict):
                raise QFDBError(f'{label}:{name}: relation must be a mapping')
            relations[name] = entry
            sources[name] = label
    return relations, sources


def load_relations(manifest: dict | str | Path | None = None,
                   path: str | Path | None = None,
                   include_sources: bool = False):
    """Load every relation declared by the manifest.

    Returns ``{relation: spec}``. With ``include_sources=True`` returns
    ``({relation: spec}, {relation: source_file})``.
    """
    loaded, base = _resolve_manifest(manifest, path)
    relations, sources = _load_relations(loaded, base)
    if include_sources:
        return relations, sources
    return relations


def pack_for_table(table: str, manifest: dict | str | Path | None = None,
                   path: str | Path | None = None) -> str:
    """Return the pack that owns *table*; raise when it is unassigned."""
    loaded, base = _resolve_manifest(manifest, path)
    _, sources, packs = _load_tables(loaded, base)
    if table not in packs:
        raise QFDBError(
            f'{base / "manifest.yaml"}: table {table!r} is not assigned to a '
            'pack')
    return packs[table]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _columns_of(table_spec: dict) -> set[str]:
    return set((table_spec.get('columns') or {}).keys())


def _validate_foreign_keys(tables: dict[str, dict], sources: dict[str, str],
                           errors: list[str]) -> None:
    for table_name, spec in tables.items():
        where = f'{sources[table_name]}:{table_name}'
        columns = _columns_of(spec)
        for index, fk in enumerate(spec.get('foreign_keys') or []):
            if not isinstance(fk, dict):
                errors.append(f'{where}: foreign key #{index + 1} must be a mapping')
                continue
            fk_columns = fk.get('columns')
            if not isinstance(fk_columns, list) or not fk_columns:
                errors.append(f'{where}: foreign key #{index + 1} needs columns')
                continue
            for column in fk_columns:
                if column not in columns:
                    errors.append(
                        f'{where}: foreign key #{index + 1} references unknown '
                        f'column {column!r}')
            target = fk.get('target')
            if not isinstance(target, str) or target.count('.') != 1:
                errors.append(
                    f'{where}: foreign key #{index + 1} target must be '
                    '"table.column"')
                continue
            target_table, target_column = target.split('.', 1)
            if target_table not in tables:
                errors.append(
                    f'{where}: foreign key target table {target_table!r} is '
                    'not defined')
                continue
            if target_column not in _columns_of(tables[target_table]):
                errors.append(
                    f'{where}: foreign key target column {target!r} does not '
                    'exist')
                continue


def _validate_relations(tables: dict[str, dict], relations: dict[str, dict],
                        sources: dict[str, str], errors: list[str]) -> None:
    known_columns = {name: _columns_of(spec) for name, spec in tables.items()}
    for name, entry in relations.items():
        where = f'{sources[name]}:{name}'
        relation_type = entry.get('type')
        if relation_type not in RELATION_TYPES:
            errors.append(
                f'{where}: type must be one of {sorted(RELATION_TYPES)}')
            continue
        source = entry.get('from')
        target = entry.get('to')
        if source not in tables:
            errors.append(f'{where}: from table {source!r} is not defined')
            continue
        if target not in tables:
            errors.append(f'{where}: to table {target!r} is not defined')
            continue

        if relation_type == 'many_to_many':
            secondary = entry.get('secondary')
            if secondary not in tables:
                errors.append(
                    f'{where}: secondary table {secondary!r} is not defined')
        else:
            foreign_key = entry.get('foreign_key')
            if isinstance(foreign_key, str):
                columns = [foreign_key]
            elif isinstance(foreign_key, list) and foreign_key:
                columns = [str(column) for column in foreign_key]
            else:
                errors.append(f'{where}: foreign_key must be a string or list')
                continue
            holder = source if relation_type == 'belongs_to' else target
            for column in columns:
                if column not in known_columns[holder]:
                    errors.append(
                        f'{where}: foreign key column {column!r} does not exist '
                        f'on {holder}')

        order = entry.get('order')
        if isinstance(order, dict):
            for column in order:
                if column not in known_columns[target] and column not in known_columns[source]:
                    errors.append(
                        f'{where}: order column {column!r} exists on neither '
                        f'{source} nor {target}')


def validate(manifest: dict | str | Path | None = None,
             path: str | Path | None = None) -> dict:
    """Validate the whole registry and return a summary.

    Raises ``QFDBError`` with every problem found, each carrying its file and
    table/relation context.
    """
    loaded, base = _resolve_manifest(manifest, path)
    tables, table_sources, table_packs = _load_tables(loaded, base)
    relations, relation_sources = _load_relations(loaded, base)

    errors: list[str] = []

    # Every table belongs to exactly one pack.
    assignments: dict[str, list[str]] = {}
    for pack, _file_path, label in _pack_files(loaded, base, 'tables'):
        data = _read_yaml(_file_path)
        for table in (data.get('tables') or {}):
            assignments.setdefault(str(table), []).append(pack)
    for table, packs in assignments.items():
        if len(packs) != 1:
            errors.append(
                f'{table_sources.get(table, "<unknown>")}:{table}: assigned to '
                f'{len(packs)} packs ({", ".join(packs)}) instead of exactly one')
    for table in tables:
        if table not in assignments:
            errors.append(f'{table_sources[table]}:{table}: not assigned to a pack')

    _validate_foreign_keys(tables, table_sources, errors)
    _validate_relations(tables, relations, relation_sources, errors)

    if errors:
        raise QFDBError(
            f'registry validation failed ({len(errors)} problem(s)):\n'
            + '\n'.join(f'  - {error}' for error in errors))

    pack_counts = {pack: 0 for pack in loaded['packs']}
    for pack in table_packs.values():
        pack_counts[pack] = pack_counts.get(pack, 0) + 1
    return {
        'tables': len(tables),
        'relations': len(relations),
        'packs': pack_counts,
        'table_sources': table_sources,
        'relation_sources': relation_sources,
    }
