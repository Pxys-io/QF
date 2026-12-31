"""QF DSL versioning, compatibility, diagnostics and upgrade codemods.

This module owns the *syntax* lifecycle of declarative QF specs (pages,
queries, commands, widgets, tables, permissions, services). It is deliberately
separate from data/schema migrations (``qf_migrations.py`` / ``qf_schema.py``).

Contract
--------
* Every spec carries ``spec_version`` (current: ``1.1``). Missing means legacy
  ``1.0``.
* Compatibility policy: current (N) and previous (N-1) are accepted. Older
  versions are upgraded by the codemod framework before validation/render.
* Deprecations carry a stable code, location, replacement, issue link and a
  removal schedule. Strict mode turns active deprecations into errors.
* Upgrades are deterministic, idempotent, dry-runnable and preserve unknown
  keys. Format is preserved where feasible; structured YAML round-trip is used
  when a text-level rewrite is not safe.

The module is generic: page specs are the first registered kind, but the
registry/diagnostic model is per spec kind so other YAML specs can opt in.
"""
from __future__ import annotations

import copy
import difflib
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)

# ---------------------------------------------------------------------------
# Version policy
# ---------------------------------------------------------------------------

CURRENT_SPEC_VERSION = '1.1'
SUPPORTED_SPEC_VERSIONS = ('1.0', '1.1')  # N, N-1
REMOVED_SPEC_VERSIONS: tuple[str, ...] = ()
SPEC_VERSION_ORDER = {'1.0': 0, '1.1': 1}

# Default removal target for 1.0-era deprecations. Kept explicit so app
# authors see a schedule, not an open-ended warning.
DEFAULT_REMOVAL_VERSION = '2.0'

COMPATIBILITY_POLICY = {
    'current': CURRENT_SPEC_VERSION,
    'supported': list(SUPPORTED_SPEC_VERSIONS),
    'removed': list(REMOVED_SPEC_VERSIONS),
    'policy': 'N/N-1: current and previous spec versions are accepted; '
              'older versions require qf-upgrade. Deprecated syntax is '
              'accepted in default mode and rejected by --strict / '
              'qf validate --strict until upgraded.',
    'upgrade_command': 'python manage.py qf-upgrade --path <file-or-dir>',
    'validate_command': 'python manage.py qf-validate --strict',
}


class DSLUpgradeError(ValueError):
    """A DSL spec cannot be upgraded or is unsupported."""


@dataclass
class Diagnostic:
    code: str
    message: str
    level: str = 'warning'  # warning | error
    source: str = ''
    path: str = ''          # logical key path, e.g. views.items.list.type
    line: int | None = None
    spec_kind: str = 'page'
    spec_version: str = ''
    replacement: str = ''
    issue: str = ''
    removal: str = ''

    def to_dict(self) -> dict:
        return {
            'code': self.code,
            'level': self.level,
            'message': self.message,
            'source': self.source,
            'path': self.path,
            'line': self.line,
            'spec_kind': self.spec_kind,
            'spec_version': self.spec_version,
            'replacement': self.replacement,
            'issue': self.issue,
            'removal': self.removal,
        }

    def format(self) -> str:
        where = self.source or '<memory>'
        if self.line:
            where = f'{where}:{self.line}'
        if self.path:
            where = f'{where} ({self.path})'
        out = f'{self.level.upper()} {self.code} {where}: {self.message}'
        if self.replacement:
            out += f' Replacement: {self.replacement}.'
        if self.removal:
            out += f' Removal: {self.removal}.'
        if self.issue:
            out += f' Issue: {self.issue}.'
        return out


@dataclass
class UpgradeChange:
    path: str
    message: str
    before: Any = None
    after: Any = None

    def to_dict(self) -> dict:
        return {'path': self.path, 'message': self.message,
                'before': self.before, 'after': self.after}


# ---------------------------------------------------------------------------
# Source/line helpers
# ---------------------------------------------------------------------------

def _find_key_line(text: str, key_path: str) -> int | None:
    """Best-effort line number for a dotted key path in YAML text."""
    if not text or not key_path:
        return None
    parts = [p for p in key_path.split('.') if p and not p.isdigit()]
    if not parts:
        return None
    # Prefer the leaf key; fall back to the nearest parent.
    for needle in (parts[-1], parts[0]):
        pattern = re.compile(rf'^(\s*){re.escape(needle)}\s*:', re.MULTILINE)
        match = pattern.search(text)
        if match:
            return text[:match.start()].count('\n') + 1
    return None


def _norm_version(value: Any) -> str | None:
    if value is None or value == '':
        return None
    if isinstance(value, (int, float)):
        # YAML may parse 1.1 as float.
        text = format(value, '.1f') if isinstance(value, float) else str(value)
        return text
    text = str(value).strip()
    return text or None


def _version_index(version: str | None) -> int:
    if version is None:
        return SPEC_VERSION_ORDER.get('1.0', 0)
    return SPEC_VERSION_ORDER.get(version, 10_000)


# ---------------------------------------------------------------------------
# Spec-kind registry
# ---------------------------------------------------------------------------

@dataclass
class SpecKind:
    name: str
    # Return (new_data, [UpgradeChange]) for one migration step.
    migrations: dict[tuple[str, str], Callable[[dict], tuple[dict, list[UpgradeChange]]]] = field(default_factory=dict)
    # Return [Diagnostic] for the given data.
    detectors: list[Callable[[dict, str, str], list[Diagnostic]]] = field(default_factory=list)


SPEC_KINDS: dict[str, SpecKind] = {}


def register_spec_kind(kind: SpecKind) -> None:
    SPEC_KINDS[kind.name] = kind


def get_spec_kind(name: str) -> SpecKind:
    kind = SPEC_KINDS.get(name)
    if kind is None:
        # Unknown kinds still get version diagnostics; no structural migrations.
        kind = SpecKind(name=name)
        SPEC_KINDS[name] = kind
    return kind


# ---------------------------------------------------------------------------
# Page spec migrations / deprecations
# ---------------------------------------------------------------------------

def _walk_views(data: dict):
    views = data.get('views') or {}
    if isinstance(views, dict):
        for name, view in views.items():
            if isinstance(view, dict):
                yield name, view


def _detect_page_deprecations(data: dict, source: str, source_text: str = '') -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    version = _norm_version(data.get('spec_version'))
    kind = 'page'

    if version is None:
        diagnostics.append(Diagnostic(
            code='QF-DSL-001',
            level='warning',
            message='Missing spec_version; treated as legacy 1.0 for compatibility.',
            source=source,
            path='spec_version',
            line=_find_key_line(source_text, 'key') or 1,
            spec_kind=kind,
            spec_version='1.0',
            replacement='Set spec_version: "1.1" (run qf-upgrade).',
            issue='https://github.com/Pxys-io/QF/issues/54',
            removal=DEFAULT_REMOVAL_VERSION,
        ))
    elif version == '1.0':
        diagnostics.append(Diagnostic(
            code='QF-DSL-002',
            level='warning',
            message='spec_version 1.0 is supported under the N/N-1 policy but is deprecated.',
            source=source,
            path='spec_version',
            line=_find_key_line(source_text, 'spec_version'),
            spec_kind=kind,
            spec_version=version,
            replacement='Upgrade to spec_version: "1.1".',
            issue='https://github.com/Pxys-io/QF/issues/54',
            removal=DEFAULT_REMOVAL_VERSION,
        ))
    elif version not in SUPPORTED_SPEC_VERSIONS:
        if _version_index(version) > _version_index(CURRENT_SPEC_VERSION):
            diagnostics.append(Diagnostic(
                code='QF-DSL-099',
                level='error',
                message=f'spec_version {version!r} is newer than supported {CURRENT_SPEC_VERSION!r}; upgrade QF.',
                source=source,
                path='spec_version',
                line=_find_key_line(source_text, 'spec_version'),
                spec_kind=kind,
                spec_version=version,
                replacement=f'Use a QF runtime that supports spec_version {version}.',
                issue='https://github.com/Pxys-io/QF/issues/54',
            ))
        else:
            diagnostics.append(Diagnostic(
                code='QF-DSL-098',
                level='error',
                message=f'spec_version {version!r} is no longer supported; run qf-upgrade.',
                source=source,
                path='spec_version',
                line=_find_key_line(source_text, 'spec_version'),
                spec_kind=kind,
                spec_version=version,
                replacement='Run qf-upgrade to migrate this spec to a supported version.',
                issue='https://github.com/Pxys-io/QF/issues/54',
            ))

    # Deprecated view type alias: table -> list
    for name, view in _walk_views(data):
        vtype = view.get('type')
        if vtype == 'table':
            diagnostics.append(Diagnostic(
                code='QF-DSL-010',
                level='warning',
                message=f'View {name!r} uses deprecated type "table"; use "list".',
                source=source,
                path=f'views.{name}.type',
                line=_find_key_line(source_text, 'type'),
                spec_kind=kind,
                spec_version=version or '1.0',
                replacement='Rename view type "table" to "list".',
                issue='https://github.com/Pxys-io/QF/issues/54',
                removal=DEFAULT_REMOVAL_VERSION,
            ))
        # Deprecated key alias: view.query_name -> view.query
        if 'query_name' in view and 'query' not in view:
            diagnostics.append(Diagnostic(
                code='QF-DSL-011',
                level='warning',
                message=f'View {name!r} uses deprecated key "query_name"; use "query".',
                source=source,
                path=f'views.{name}.query_name',
                line=_find_key_line(source_text, 'query_name'),
                spec_kind=kind,
                spec_version=version or '1.0',
                replacement='Rename "query_name" to "query".',
                issue='https://github.com/Pxys-io/QF/issues/54',
                removal=DEFAULT_REMOVAL_VERSION,
            ))

    # Deprecated action key: command_name -> command
    actions = data.get('actions') or {}
    if isinstance(actions, dict):
        for name, action in actions.items():
            if isinstance(action, dict) and 'command_name' in action and 'command' not in action:
                diagnostics.append(Diagnostic(
                    code='QF-DSL-012',
                    level='warning',
                    message=f'Action {name!r} uses deprecated key "command_name"; use "command".',
                    source=source,
                    path=f'actions.{name}.command_name',
                    line=_find_key_line(source_text, 'command_name'),
                    spec_kind=kind,
                    spec_version=version or '1.0',
                    replacement='Rename "command_name" to "command".',
                    issue='https://github.com/Pxys-io/QF/issues/54',
                    removal=DEFAULT_REMOVAL_VERSION,
                ))

    # Deprecated top-level key: specVersion (camelCase) -> spec_version
    if 'specVersion' in data and 'spec_version' not in data:
        diagnostics.append(Diagnostic(
            code='QF-DSL-013',
            level='warning',
            message='Top-level "specVersion" is deprecated; use "spec_version".',
            source=source,
            path='specVersion',
            line=_find_key_line(source_text, 'specVersion'),
            spec_kind=kind,
            spec_version=version or '1.0',
            replacement='Rename "specVersion" to "spec_version".',
            issue='https://github.com/Pxys-io/QF/issues/54',
            removal=DEFAULT_REMOVAL_VERSION,
        ))

    return diagnostics


def _migrate_page_1_0_to_1_1(data: dict) -> tuple[dict, list[UpgradeChange]]:
    out = copy.deepcopy(data)
    changes: list[UpgradeChange] = []

    # specVersion -> spec_version
    if 'specVersion' in out and 'spec_version' not in out:
        out['spec_version'] = out.pop('specVersion')
        changes.append(UpgradeChange('specVersion', 'Renamed specVersion to spec_version',
                                     'specVersion', 'spec_version'))

    # Missing spec_version -> 1.1
    current = _norm_version(out.get('spec_version'))
    if current is None or current == '1.0':
        before = out.get('spec_version')
        out['spec_version'] = '1.1'
        changes.append(UpgradeChange('spec_version', 'Set spec_version to "1.1"', before, '1.1'))

    # view.type table -> list
    views = out.get('views')
    if isinstance(views, dict):
        for name, view in views.items():
            if not isinstance(view, dict):
                continue
            if view.get('type') == 'table':
                view['type'] = 'list'
                changes.append(UpgradeChange(f'views.{name}.type',
                                             'Renamed deprecated view type "table" to "list"',
                                             'table', 'list'))
            if 'query_name' in view and 'query' not in view:
                view['query'] = view.pop('query_name')
                changes.append(UpgradeChange(f'views.{name}.query_name',
                                             'Renamed query_name to query',
                                             'query_name', 'query'))

    # action.command_name -> command
    actions = out.get('actions')
    if isinstance(actions, dict):
        for name, action in actions.items():
            if not isinstance(action, dict):
                continue
            if 'command_name' in action and 'command' not in action:
                action['command'] = action.pop('command_name')
                changes.append(UpgradeChange(f'actions.{name}.command_name',
                                             'Renamed command_name to command',
                                             'command_name', 'command'))

    return out, changes


_PAGE_KIND = SpecKind(
    name='page',
    migrations={('1.0', '1.1'): _migrate_page_1_0_to_1_1},
    detectors=[lambda data, source, text='': _detect_page_deprecations(data, source, text)],
)
register_spec_kind(_PAGE_KIND)


def _detect_generic_deprecations(data: dict, source: str, source_text: str = '', *, spec_kind: str = 'spec') -> list[Diagnostic]:
    """Version-contract diagnostics for any QF YAML spec kind."""
    diagnostics = []
    version = _norm_version(data.get('spec_version'))
    if version is None:
        diagnostics.append(Diagnostic(
            code='QF-DSL-001', level='warning',
            message=f'Missing spec_version; treated as legacy 1.0 for compatibility ({spec_kind} spec).',
            source=source, path='spec_version', line=_find_key_line(source_text, 'version') or 1,
            spec_kind=spec_kind, spec_version='1.0',
            replacement='Set spec_version: "1.1" (run qf-upgrade).',
            issue='https://github.com/Pxys-io/QF/issues/54', removal=DEFAULT_REMOVAL_VERSION))
    elif version == '1.0':
        diagnostics.append(Diagnostic(
            code='QF-DSL-002', level='warning',
            message=f'spec_version 1.0 is supported under the N/N-1 policy but is deprecated ({spec_kind} spec).',
            source=source, path='spec_version', line=_find_key_line(source_text, 'spec_version'),
            spec_kind=spec_kind, spec_version=version,
            replacement='Upgrade to spec_version: "1.1".',
            issue='https://github.com/Pxys-io/QF/issues/54', removal=DEFAULT_REMOVAL_VERSION))
    elif version not in SUPPORTED_SPEC_VERSIONS:
        if _version_index(version) > _version_index(CURRENT_SPEC_VERSION):
            diagnostics.append(Diagnostic(
                code='QF-DSL-099', level='error',
                message=f'spec_version {version!r} is newer than supported {CURRENT_SPEC_VERSION!r}; upgrade QF.',
                source=source, path='spec_version', line=_find_key_line(source_text, 'spec_version'),
                spec_kind=spec_kind, spec_version=version,
                replacement=f'Use a QF runtime that supports spec_version {version}.',
                issue='https://github.com/Pxys-io/QF/issues/54'))
        else:
            diagnostics.append(Diagnostic(
                code='QF-DSL-098', level='error',
                message=f'spec_version {version!r} is no longer supported; run qf-upgrade.',
                source=source, path='spec_version', line=_find_key_line(source_text, 'spec_version'),
                spec_kind=spec_kind, spec_version=version,
                replacement='Run qf-upgrade to migrate this spec to a supported version.',
                issue='https://github.com/Pxys-io/QF/issues/54'))
    return diagnostics


def _migrate_generic_1_0_to_1_1(data: dict) -> tuple[dict, list[UpgradeChange]]:
    out = copy.deepcopy(data)
    changes: list[UpgradeChange] = []
    if 'specVersion' in out and 'spec_version' not in out:
        out['spec_version'] = out.pop('specVersion')
        changes.append(UpgradeChange('specVersion', 'Renamed specVersion to spec_version', 'specVersion', 'spec_version'))
    current = _norm_version(out.get('spec_version'))
    if current is None or current == '1.0':
        before = out.get('spec_version')
        out['spec_version'] = '1.1'
        changes.append(UpgradeChange('spec_version', 'Set spec_version to "1.1"', before, '1.1'))
    return out, changes


for _kind in ('table', 'permission', 'service', 'query', 'command', 'widget'):
    register_spec_kind(SpecKind(
        name=_kind,
        migrations={('1.0', '1.1'): _migrate_generic_1_0_to_1_1},
        detectors=[lambda data, source, text='', k=_kind: _detect_generic_deprecations(data, source, text, spec_kind=k)],
    ))



# ---------------------------------------------------------------------------
# Public diagnostics / validation API
# ---------------------------------------------------------------------------

def collect_diagnostics(data: dict, *, source: str = '', source_text: str = '',
                        strict: bool = False, spec_kind: str = 'page') -> list[Diagnostic]:
    """Return deprecation/compatibility diagnostics for a spec document."""
    if not isinstance(data, dict):
        return [Diagnostic(code='QF-DSL-000', level='error',
                           message='Spec document must be a mapping.',
                           source=source, spec_kind=spec_kind)]
    kind = get_spec_kind(spec_kind)
    diagnostics: list[Diagnostic] = []
    for detector in kind.detectors:
        try:
            diagnostics.extend(detector(data, source, source_text))
        except TypeError:
            # Backward-compatible detector signature (data, source).
            diagnostics.extend(detector(data, source))
    # A missing detector registration should still report version issues.
    if not kind.detectors:
        diagnostics.extend(_detect_page_deprecations(data, source, source_text))

    if strict:
        for diag in diagnostics:
            if diag.level == 'warning':
                diag.level = 'error'
    return diagnostics


def validate_spec(data: dict, *, source: str = '', source_text: str = '',
                  strict: bool = False, spec_kind: str = 'page') -> list[Diagnostic]:
    """Validate a spec and return diagnostics (errors include incompatibilities)."""
    return collect_diagnostics(data, source=source, source_text=source_text,
                               strict=strict, spec_kind=spec_kind)


def has_errors(diagnostics: list[Diagnostic]) -> bool:
    return any(d.level == 'error' for d in diagnostics)


# ---------------------------------------------------------------------------
# Upgrade engine
# ---------------------------------------------------------------------------

def _target_version_for(data: dict) -> str:
    version = _norm_version(data.get('spec_version'))
    if version is None:
        return '1.0'
    return version


def upgrade_document(data: dict, *, spec_kind: str = 'page', source: str = '') -> tuple[dict, list[UpgradeChange]]:
    """Upgrade a parsed spec document to CURRENT_SPEC_VERSION.

    The operation is deterministic and idempotent: running it again returns the
    same document and no changes.
    """
    if not isinstance(data, dict):
        raise DSLUpgradeError(f'{source or "spec"}: document must be a mapping')
    kind = get_spec_kind(spec_kind)
    current = _target_version_for(data)
    if current not in SPEC_VERSION_ORDER and current not in SUPPORTED_SPEC_VERSIONS:
        # Unknown but maybe newer/older; allow migration only when we know a path.
        pass
    if _version_index(current) > _version_index(CURRENT_SPEC_VERSION):
        raise DSLUpgradeError(
            f'{source or "spec"}: spec_version {current!r} is newer than supported '
            f'{CURRENT_SPEC_VERSION!r}')

    out = copy.deepcopy(data)
    changes: list[UpgradeChange] = []
    version = _target_version_for(out)

    # Step through registered migrations until current.
    guard = 0
    while version != CURRENT_SPEC_VERSION:
        guard += 1
        if guard > 20:
            raise DSLUpgradeError(f'{source or "spec"}: upgrade loop detected at {version!r}')
        # Find next migration from version.
        next_step = None
        for (src, dst), fn in kind.migrations.items():
            if src == version:
                next_step = (src, dst, fn)
                break
        if next_step is None:
            # No explicit step; if it's a supported legacy version, at least stamp current.
            if version in SUPPORTED_SPEC_VERSIONS and _version_index(version) < _version_index(CURRENT_SPEC_VERSION):
                before = out.get('spec_version')
                out['spec_version'] = CURRENT_SPEC_VERSION
                changes.append(UpgradeChange('spec_version',
                                             f'Set spec_version to {CURRENT_SPEC_VERSION!r}',
                                             before, CURRENT_SPEC_VERSION))
                break
            raise DSLUpgradeError(
                f'{source or "spec"}: no migration path from spec_version {version!r} to {CURRENT_SPEC_VERSION!r}')
        _, dst, fn = next_step
        out, step_changes = fn(out)
        changes.extend(step_changes)
        version = _norm_version(out.get('spec_version')) or dst

    # Normalise: always ensure current version is present.
    final_version = _norm_version(out.get('spec_version'))
    if final_version != CURRENT_SPEC_VERSION:
        before = out.get('spec_version')
        out['spec_version'] = CURRENT_SPEC_VERSION
        if not any(c.path == 'spec_version' and c.after == CURRENT_SPEC_VERSION for c in changes):
            changes.append(UpgradeChange('spec_version',
                                         f'Set spec_version to {CURRENT_SPEC_VERSION!r}',
                                         before, CURRENT_SPEC_VERSION))
    return out, changes


def upgrade_text(text: str, *, spec_kind: str = 'page', source: str = '') -> tuple[str, list[UpgradeChange]]:
    """Upgrade YAML text to the current spec version.

    Preserves unknown keys. Format is preserved where feasible by using a
    structured YAML round-trip (stable key order is not guaranteed by PyYAML,
    but semantic content and unknown keys are preserved). The function is
    idempotent.
    """
    data = yaml.load(text, Loader=_YAML_LOADER)
    if not isinstance(data, dict):
        raise DSLUpgradeError(f'{source or "spec"}: YAML document must be a mapping')
    upgraded, changes = upgrade_document(data, spec_kind=spec_kind, source=source)
    if not changes:
        return text, []
    dumped = yaml.dump(upgraded, Dumper=_YAML_DUMPER, sort_keys=False,
                       allow_unicode=True, default_flow_style=False)
    # Ensure trailing newline.
    if not dumped.endswith('\n'):
        dumped += '\n'
    return dumped, changes


def _yaml_dump(data: dict) -> str:
    dumped = yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=False,
                       allow_unicode=True, default_flow_style=False)
    if not dumped.endswith('\n'):
        dumped += '\n'
    return dumped


def plan_file_upgrade(path: str | Path, *, spec_kind: str = 'page') -> dict:
    """Return a dry-run report for upgrading one YAML file."""
    path = Path(path)
    text = path.read_text(encoding='utf-8')
    data = yaml.load(text, Loader=_YAML_LOADER) or {}
    if not isinstance(data, dict):
        raise DSLUpgradeError(f'{path}: YAML document must be a mapping')
    before_version = _norm_version(data.get('spec_version')) or '1.0'
    upgraded, changes = upgrade_document(data, spec_kind=spec_kind, source=str(path))
    new_text = _yaml_dump(upgraded) if changes else text
    diff = ''.join(difflib.unified_diff(
        text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=str(path),
        tofile=str(path),
    ))
    diagnostics = collect_diagnostics(data, source=str(path), source_text=text,
                                      spec_kind=spec_kind)
    return {
        'path': str(path),
        'spec_kind': spec_kind,
        'before_version': before_version,
        'after_version': _norm_version(upgraded.get('spec_version')) or CURRENT_SPEC_VERSION,
        'changed': bool(changes),
        'changes': [c.to_dict() for c in changes],
        'diagnostics': [d.to_dict() for d in diagnostics],
        'diff': diff,
        'new_text': new_text,
    }


def upgrade_file(path: str | Path, *, spec_kind: str = 'page', dry_run: bool = False,
                 backup: bool = True) -> dict:
    """Upgrade one YAML file. Atomic write; optional .bak backup.

    Idempotent: a second run reports changed=False and leaves the file alone.
    """
    plan = plan_file_upgrade(path, spec_kind=spec_kind)
    path = Path(path)
    result = {
        'path': str(path),
        'spec_kind': spec_kind,
        'before_version': plan['before_version'],
        'after_version': plan['after_version'],
        'changed': plan['changed'],
        'changes': plan['changes'],
        'diagnostics': plan['diagnostics'],
        'diff': plan['diff'],
        'dry_run': dry_run,
        'backup': None,
        'written': False,
    }
    if not plan['changed'] or dry_run:
        return result

    if backup:
        backup_path = path.with_suffix(path.suffix + '.bak')
        shutil.copy2(path, backup_path)
        result['backup'] = str(backup_path)

    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(plan['new_text'], encoding='utf-8')
    tmp.replace(path)
    result['written'] = True
    return result


def _iter_spec_files(root: str | Path, *, spec_kind: str = 'page') -> list[Path]:
    root = Path(root)
    if root.is_file():
        return [root]
    files: list[Path] = []
    if not root.is_dir():
        return files
    for dirpath, _dirs, names in os.walk(root):
        for name in sorted(names):
            if not name.endswith(('.yaml', '.yml')):
                continue
            # Skip private/shared fragments? No - they are specs too (have spec_version).
            files.append(Path(dirpath) / name)
    return sorted(files)


def upgrade_path(root: str | Path, *, spec_kind: str = 'page', dry_run: bool = False,
                 backup: bool = True) -> dict:
    """Upgrade all YAML specs under a file or directory."""
    files = _iter_spec_files(root, spec_kind=spec_kind)
    results = []
    for path in files:
        try:
            results.append(upgrade_file(path, spec_kind=spec_kind,
                                        dry_run=dry_run, backup=backup))
        except Exception as exc:
            results.append({
                'path': str(path), 'spec_kind': spec_kind, 'changed': False,
                'error': str(exc), 'diagnostics': [], 'changes': [], 'diff': '',
                'dry_run': dry_run,
            })
    return {
        'root': str(root),
        'spec_kind': spec_kind,
        'dry_run': dry_run,
        'files': len(results),
        'changed': sum(1 for r in results if r.get('changed')),
        'errors': [r for r in results if r.get('error')],
        'results': results,
    }


def validate_path(root: str | Path, *, spec_kind: str = 'page', strict: bool = False) -> dict:
    """Validate all YAML specs under a file or directory."""
    files = _iter_spec_files(root, spec_kind=spec_kind)
    results = []
    for path in files:
        text = path.read_text(encoding='utf-8')
        try:
            data = yaml.load(text, Loader=_YAML_LOADER) or {}
        except Exception as exc:
            diagnostics = [Diagnostic(code='QF-DSL-000', level='error',
                                      message=f'Invalid YAML: {exc}',
                                      source=str(path), spec_kind=spec_kind)]
            results.append({'path': str(path), 'ok': False,
                            'diagnostics': [d.to_dict() for d in diagnostics]})
            continue
        if not isinstance(data, dict):
            diagnostics = [Diagnostic(code='QF-DSL-000', level='error',
                                      message='YAML document must be a mapping.',
                                      source=str(path), spec_kind=spec_kind)]
            results.append({'path': str(path), 'ok': False,
                            'diagnostics': [d.to_dict() for d in diagnostics]})
            continue
        diagnostics = collect_diagnostics(data, source=str(path), source_text=text,
                                          strict=strict, spec_kind=spec_kind)
        results.append({'path': str(path), 'ok': not has_errors(diagnostics),
                        'diagnostics': [d.to_dict() for d in diagnostics]})
    errors = [r for r in results if not r['ok']]
    warnings = [d for r in results for d in r['diagnostics'] if d['level'] == 'warning']
    return {
        'root': str(root),
        'spec_kind': spec_kind,
        'strict': strict,
        'files': len(results),
        'ok': not errors,
        'errors': len(errors),
        'warnings': len(warnings),
        'results': results,
    }


def format_upgrade_report(report: dict) -> str:
    lines = []
    mode = 'dry-run' if report.get('dry_run') else 'apply'
    lines.append(f"QF DSL upgrade ({mode}): {report['root']}")
    lines.append(f"Files scanned: {report['files']}  changed: {report['changed']}  errors: {len(report.get('errors') or [])}")
    for result in report.get('results') or []:
        if result.get('error'):
            lines.append(f"ERROR {result['path']}: {result['error']}")
            continue
        if not result.get('changed'):
            continue
        lines.append(f"UPGRADE {result['path']} {result.get('before_version')} -> {result.get('after_version')}")
        for change in result.get('changes') or []:
            lines.append(f"  - {change['path']}: {change['message']}")
    for err in report.get('errors') or []:
        if err.get('error'):
            continue
    return '\n'.join(lines)


def format_validation_report(report: dict) -> str:
    lines = []
    mode = 'strict' if report.get('strict') else 'default'
    lines.append(f"QF DSL validate ({mode}): {report['root']}")
    lines.append(f"Files scanned: {report['files']}  errors: {report['errors']}  warnings: {report['warnings']}")
    for result in report.get('results') or []:
        for diag in result.get('diagnostics') or []:
            d = Diagnostic(**{k: v for k, v in diag.items() if k in Diagnostic.__dataclass_fields__})
            lines.append(d.format())
    lines.append('OK' if report['ok'] else 'FAILED')
    return '\n'.join(lines)


def migration_registry() -> list[dict]:
    """Return the registered migration steps for docs/tooling."""
    rows = []
    for kind_name, kind in SPEC_KINDS.items():
        for (src, dst), fn in sorted(kind.migrations.items()):
            rows.append({
                'spec_kind': kind_name,
                'from': src,
                'to': dst,
                'function': f'{fn.__module__}.{fn.__name__}',
            })
    return rows
