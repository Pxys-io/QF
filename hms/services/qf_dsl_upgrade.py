"""Qrokflow DSL versioning, compatibility checks and upgrade codemods.

This module is the single source of truth for QF DSL evolution:

* ``CURRENT_SPEC_VERSION`` / ``SUPPORTED_SPEC_VERSIONS`` define the compatibility
  window (current + previous = N/N-1).
* ``DEPRECATIONS`` is the registry of deprecated syntax. Each entry carries a
  precise location kind, a human replacement, an issue reference and the
  version where the syntax will be removed.
* ``validate_dsl`` reports diagnostics (warnings by default, errors in strict
  mode) without mutating the document.
* ``upgrade_document`` / ``upgrade_file`` / ``upgrade_tree`` apply deterministic
  codemods. They are idempotent, support dry-run diffs, and write atomically
  with an optional ``.bak`` backup.

The engine is generic: it operates on any QF YAML document (page, shared
fragment, app manifest, db manifest, service definition). Domain behaviour
stays in YAML; this module only owns language evolution.
"""
from __future__ import annotations

import copy
import difflib
import os
import shutil
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import yaml

_YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, 'CSafeDumper', yaml.SafeDumper)

# ---------------------------------------------------------------------------
# Version policy
# ---------------------------------------------------------------------------

CURRENT_SPEC_VERSION = '1.1'
# N / N-1 compatibility window. Older versions may still be upgraded but are
# outside the supported validation window and are reported explicitly.
SUPPORTED_SPEC_VERSIONS = ('1.0', '1.1')
# Historical versions the upgrader knows how to lift into the current window.
KNOWN_SPEC_VERSIONS = ('1.0', '1.1')

SPEC_VERSION_POLICY = {
    'current': CURRENT_SPEC_VERSION,
    'supported': list(SUPPORTED_SPEC_VERSIONS),
    'known': list(KNOWN_SPEC_VERSIONS),
    'compatibility': 'N/N-1 (current and previous spec versions are validated; older known versions are upgradeable)',
    'strict_mode': 'qf-validate --strict (or QF_DSL_STRICT=1) escalates deprecation/compatibility warnings to errors',
}


def _version_tuple(value: Any) -> tuple[int, ...]:
    text = str(value or '').strip()
    if not text:
        return ()
    parts = []
    for piece in text.replace('_', '.').split('.'):
        if piece == '':
            continue
        if not piece.isdigit():
            return ()
        parts.append(int(piece))
    return tuple(parts)


def normalize_spec_version(value: Any) -> str | None:
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return f'{value}.0'
    if isinstance(value, float):
        # YAML may parse 1.1 as float; keep a stable string form.
        text = format(value, '.12g')
        if '.' not in text:
            text = f'{text}.0'
        return text
    text = str(value).strip()
    return text or None


def is_supported_spec_version(version: str | None) -> bool:
    if version is None:
        # Missing is handled as a deprecation/migration diagnostic, not a hard
        # runtime incompatibility for legacy documents.
        return True
    return version in SUPPORTED_SPEC_VERSIONS


def strict_mode_enabled() -> bool:
    """Return True when QF_DSL_STRICT escalates DSL warnings to errors."""
    return os.environ.get('QF_DSL_STRICT', '').lower() in ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------

SEVERITY_WARNING = 'warning'
SEVERITY_ERROR = 'error'


@dataclass
class DSLDiagnostic:
    code: str
    message: str
    severity: str = SEVERITY_WARNING
    path: str = '<document>'
    location: str = '<root>'
    replacement: str | None = None
    issue: str | None = None
    removal: str | None = None
    current: Any = None
    line: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            'code': self.code,
            'severity': self.severity,
            'path': self.path,
            'location': self.location,
            'line': self.line,
            'message': self.message,
            'replacement': self.replacement,
            'issue': self.issue,
            'removal': self.removal,
            'current': self.current,
        }

    def format(self) -> str:
        prefix = f'{self.path}:{self.line}' if self.line else self.path
        bits = [f'{prefix}:{self.location}: {self.severity} [{self.code}] {self.message}']
        if self.replacement:
            bits.append(f'  replacement: {self.replacement}')
        if self.issue:
            bits.append(f'  issue: {self.issue}')
        if self.removal:
            bits.append(f'  removal: {self.removal}')
        return '\n'.join(bits)


def _diag(code: str, message: str, *, path: str, location: str,
          severity: str = SEVERITY_WARNING, replacement: str | None = None,
          issue: str | None = None, removal: str | None = None,
          current: Any = None, line: int | None = None) -> DSLDiagnostic:
    return DSLDiagnostic(code=code, message=message, severity=severity,
                         path=path, location=location, replacement=replacement,
                         issue=issue, removal=removal, current=current,
                         line=line)


# ---------------------------------------------------------------------------
# Deprecation registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Deprecation:
    code: str
    message: str
    replacement: str
    issue: str
    removal: str
    deprecated_in: str
    match: Callable[[dict[str, Any]], Iterable[str]]


def _deprecated_keys(*keys: str) -> Callable[[dict[str, Any]], Iterable[str]]:
    def matcher(document: dict[str, Any]) -> list[str]:
        return [key for key in keys if key in document]
    return matcher


# Registry is intentionally data-driven. Add new entries here; the validator and
# docs table read from this single list.
DEPRECATIONS: tuple[Deprecation, ...] = (
    Deprecation(
        code='DSL001',
        message='Top-level "spec" is deprecated; use "spec_version".',
        replacement='Rename top-level "spec" to "spec_version" with the current supported version.',
        issue='QF-DSL-001',
        removal='2.0',
        deprecated_in='1.1',
        match=_deprecated_keys('spec'),
    ),
    Deprecation(
        code='DSL002',
        message='Top-level "dsl_version" is deprecated; use "spec_version".',
        replacement='Rename top-level "dsl_version" to "spec_version" with the current supported version.',
        issue='QF-DSL-002',
        removal='2.0',
        deprecated_in='1.1',
        match=_deprecated_keys('dsl_version'),
    ),
)


def deprecation_table() -> list[dict[str, str]]:
    return [
        {
            'code': dep.code,
            'deprecated_in': dep.deprecated_in,
            'removal': dep.removal,
            'issue': dep.issue,
            'replacement': dep.replacement,
            'message': dep.message,
        }
        for dep in DEPRECATIONS
    ]

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _is_page_like(document: dict[str, Any]) -> bool:
    # A page definition or shared page fragment. Shared fragments start with
    # '_' on disk but we also accept content shape.
    return any(key in document for key in ('page', 'views', 'queries', 'commands', 'actions', 'widgets', 'definitions'))


def _is_qf_document(document: dict[str, Any]) -> bool:
    if not isinstance(document, dict):
        return False
    if _is_page_like(document):
        return True
    # App / manifest / DB / service metadata documents.
    return any(key in document for key in (
        'app', 'navigation', 'services', 'tables', 'relations',
        'migrations', 'permissions', 'rules', 'fields', 'paths', 'packs',
        'locale', 'metering', 'qf_services', 'spec_version', 'spec',
        'dsl_version',
    ))


def yaml_key_lines(text: str) -> dict[str, int]:
    """Map top-level YAML mapping keys to their 1-based source line numbers."""
    try:
        node = yaml.compose(text, Loader=_YAML_LOADER)
    except yaml.YAMLError:
        return {}
    if not isinstance(node, yaml.MappingNode):
        return {}
    lines: dict[str, int] = {}
    for key_node, _value_node in node.value:
        if isinstance(key_node, yaml.ScalarNode):
            lines.setdefault(str(key_node.value), key_node.start_mark.line + 1)
    return lines


def _yaml_error_line(exc: Exception) -> int | None:
    mark = getattr(exc, 'problem_mark', None)
    if mark is None:
        return None
    try:
        return int(mark.line) + 1
    except (TypeError, ValueError):
        return None


def validate_dsl(document: Any, *, source: str = '<document>',
                 strict: bool = False,
                 key_lines: dict[str, int] | None = None) -> list[DSLDiagnostic]:
    """Return diagnostics for a QF DSL document.

    Missing ``spec_version`` is reported for page-like documents because the
    runtime can default it, but source control should pin it explicitly.
    Unknown/unsupported versions are reported as compatibility diagnostics.
    Deprecated keys are reported with replacement/issue/removal metadata.
    ``key_lines`` optionally maps top-level keys to 1-based line numbers.
    """
    diagnostics: list[DSLDiagnostic] = []
    if not isinstance(document, dict):
        return diagnostics
    if not _is_qf_document(document):
        return diagnostics

    lines = key_lines or {}
    location = 'spec_version'
    raw_version = document.get('spec_version')
    explicit_missing = raw_version is None
    # Legacy aliases are recognised but deprecated.
    alias = None
    if raw_version is None:
        for candidate in ('spec', 'dsl_version'):
            if candidate in document:
                alias = candidate
                raw_version = document.get(candidate)
                location = candidate
                break

    version = normalize_spec_version(raw_version)

    if explicit_missing and alias is None and _is_page_like(document):
        diagnostics.append(_diag(
            'DSL100',
            f'Missing spec_version; QF {CURRENT_SPEC_VERSION} is the current DSL version.',
            path=source,
            location='spec_version',
            severity=SEVERITY_ERROR if strict else SEVERITY_WARNING,
            replacement=f'Add top-level "spec_version: \"{CURRENT_SPEC_VERSION}\"".',
            issue='QF-DSL-100',
            removal=None,
            current=None,
            line=lines.get('spec_version') or 1,
        ))
    elif version is None and alias is not None:
        diagnostics.append(_diag(
            'DSL101',
            f'Empty {alias} value; expected a supported spec version.',
            path=source,
            location=location,
            severity=SEVERITY_ERROR,
            replacement=f'Set "{alias}" to "{CURRENT_SPEC_VERSION}" or rename it to "spec_version".',
            issue='QF-DSL-101',
            removal='2.0',
            current=raw_version,
            line=lines.get(location),
        ))
    elif version is not None and version not in KNOWN_SPEC_VERSIONS:
        diagnostics.append(_diag(
            'DSL102',
            f'Unknown spec_version {version!r}; supported versions: {", ".join(SUPPORTED_SPEC_VERSIONS)}.',
            path=source,
            location=location,
            severity=SEVERITY_ERROR,
            replacement=f'Use a supported spec_version ({", ".join(SUPPORTED_SPEC_VERSIONS)}) or run qf-upgrade.',
            issue='QF-DSL-102',
            removal=None,
            current=raw_version,
            line=lines.get(location),
        ))
    elif version is not None and version not in SUPPORTED_SPEC_VERSIONS:
        diagnostics.append(_diag(
            'DSL103',
            f'spec_version {version!r} is outside the supported N/N-1 window ({", ".join(SUPPORTED_SPEC_VERSIONS)}).',
            path=source,
            location=location,
            severity=SEVERITY_ERROR if strict else SEVERITY_WARNING,
            replacement=f'Run qf-upgrade to migrate this document to spec_version "{CURRENT_SPEC_VERSION}".',
            issue='QF-DSL-103',
            removal=None,
            current=raw_version,
            line=lines.get(location),
        ))

    for dep in DEPRECATIONS:
        for match_location in dep.match(document):
            diagnostics.append(_diag(
                dep.code,
                dep.message,
                path=source,
                location=match_location,
                severity=SEVERITY_ERROR if strict else SEVERITY_WARNING,
                replacement=dep.replacement,
                issue=dep.issue,
                removal=dep.removal,
                current=document.get(match_location),
                line=lines.get(match_location),
            ))

    # Escalate all warnings in strict mode for a single policy knob.
    if strict:
        for diag in diagnostics:
            if diag.severity != SEVERITY_ERROR:
                diag.severity = SEVERITY_ERROR
    return diagnostics


def has_errors(diagnostics: list[DSLDiagnostic]) -> bool:
    return any(item.severity == SEVERITY_ERROR for item in diagnostics)


def format_diagnostics(diagnostics: list[DSLDiagnostic]) -> str:
    return '\n'.join(item.format() for item in diagnostics)

# ---------------------------------------------------------------------------
# Codemods / upgrade registry
# ---------------------------------------------------------------------------

@dataclass
class UpgradeChange:
    path: str
    location: str
    action: str
    before: Any = None
    after: Any = None


Codemod = Callable[[dict[str, Any], str], list[UpgradeChange]]


def _codemod_rename_legacy_version_keys(document: dict[str, Any], source: str) -> list[UpgradeChange]:
    changes: list[UpgradeChange] = []
    for alias in ('spec', 'dsl_version'):
        if alias not in document:
            continue
        value = normalize_spec_version(document.get(alias)) or CURRENT_SPEC_VERSION
        if 'spec_version' not in document:
            document['spec_version'] = value
            changes.append(UpgradeChange(source, alias, f'renamed {alias} -> spec_version', document.get(alias), value))
        else:
            changes.append(UpgradeChange(source, alias, f'removed deprecated alias {alias} (spec_version already present)', document.get(alias), None))
        del document[alias]
    return changes


def _codemod_normalize_spec_version(document: dict[str, Any], source: str) -> list[UpgradeChange]:
    changes: list[UpgradeChange] = []
    if 'spec_version' not in document:
        if _is_page_like(document):
            # Insert spec_version near the top by rebuilding the mapping in a
            # deterministic position (after 'version', else after 'key', else
            # first).
            ordered: dict[str, Any] = {}
            inserted = False
            for key, value in document.items():
                ordered[key] = value
                if not inserted and key == 'version':
                    ordered['spec_version'] = CURRENT_SPEC_VERSION
                    inserted = True
            if not inserted:
                ordered2: dict[str, Any] = {}
                inserted2 = False
                for key, value in document.items():
                    ordered2[key] = value
                    if not inserted2 and key == 'key':
                        ordered2['spec_version'] = CURRENT_SPEC_VERSION
                        inserted2 = True
                if not inserted2:
                    ordered2 = {'spec_version': CURRENT_SPEC_VERSION, **ordered2}
                ordered = ordered2
            document.clear()
            document.update(ordered)
            changes.append(UpgradeChange(source, 'spec_version', 'added missing spec_version', None, CURRENT_SPEC_VERSION))
        return changes

    current = document.get('spec_version')
    normalized = normalize_spec_version(current)
    if normalized is None:
        document['spec_version'] = CURRENT_SPEC_VERSION
        changes.append(UpgradeChange(source, 'spec_version', 'set empty spec_version to current', current, CURRENT_SPEC_VERSION))
        return changes
    if normalized != current:
        document['spec_version'] = normalized
        changes.append(UpgradeChange(source, 'spec_version', 'normalized spec_version type/format', current, normalized))
    # Lift known old versions to current.
    if normalized in KNOWN_SPEC_VERSIONS and normalized != CURRENT_SPEC_VERSION:
        before = document['spec_version']
        document['spec_version'] = CURRENT_SPEC_VERSION
        changes.append(UpgradeChange(source, 'spec_version', f'upgraded spec_version {normalized} -> {CURRENT_SPEC_VERSION}', before, CURRENT_SPEC_VERSION))
    return changes


# Ordered registry. Each codemod must be idempotent.
CODEMODS: tuple[tuple[str, Codemod], ...] = (
    ('rename_legacy_version_keys', _codemod_rename_legacy_version_keys),
    ('normalize_spec_version', _codemod_normalize_spec_version),
)


def upgrade_document(document: Any, *, source: str = '<document>') -> tuple[Any, list[UpgradeChange]]:
    """Apply deterministic codemods and return (new_document, changes)."""
    if not isinstance(document, dict):
        return document, []
    if not _is_qf_document(document):
        return document, []
    new_doc = copy.deepcopy(document)
    changes: list[UpgradeChange] = []
    # Run to a fixed point (with a small cap) for idempotence/composition.
    for _ in range(5):
        pass_changes: list[UpgradeChange] = []
        for _name, codemod in CODEMODS:
            pass_changes.extend(codemod(new_doc, source))
        changes.extend(pass_changes)
        if not pass_changes:
            break
    return new_doc, changes

# ---------------------------------------------------------------------------
# File / tree operations
# ---------------------------------------------------------------------------

def _load_yaml_text(text: str) -> Any:
    return yaml.load(text, Loader=_YAML_LOADER) or {}


def _dump_yaml(data: Any) -> str:
    return yaml.dump(data, Dumper=_YAML_DUMPER, sort_keys=False,
                     allow_unicode=True, default_flow_style=False)


def _atomic_write(path: str, text: str, *, backup: bool = True) -> None:
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    if backup and os.path.exists(path):
        shutil.copy2(path, path + '.bak')
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(text)
    os.replace(tmp, path)


def unified_diff(before: str, after: str, *, path: str) -> str:
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f'a/{path}',
        tofile=f'b/{path}',
    )
    return ''.join(lines)


def upgrade_file(path: str, *, dry_run: bool = False, backup: bool = True) -> dict[str, Any]:
    """Upgrade one YAML file. Returns a report dict.

    Idempotent: a second run produces no changes and no write.
    Atomic: writes via temp file + os.replace.
    Dry-run: computes diff/report but does not write.
    """
    with open(path, encoding='utf-8') as handle:
        before_text = handle.read()
    try:
        data = _load_yaml_text(before_text)
    except yaml.YAMLError as exc:
        diag = _diag(
            'DSL900', f'YAML parse error: {exc}', path=path,
            location='<file>', severity=SEVERITY_ERROR,
            replacement='Fix YAML syntax.', issue='QF-DSL-900',
            line=_yaml_error_line(exc))
        return {
            'path': path,
            'changed': False,
            'dry_run': dry_run,
            'backup': False,
            'changes': [],
            'diff': '',
            'diagnostics': [diag.as_dict()],
        }
    upgraded, changes = upgrade_document(data, source=path)
    # Only rewrite when codemods actually changed something. Comparing
    # serialized YAML would flag every file whose formatting differs from the
    # dumper's canonical style even though no semantic upgrade is required.
    changed = bool(changes) and isinstance(upgraded, dict)
    after_text = _dump_yaml(upgraded) if changed else before_text
    diff = unified_diff(before_text, after_text, path=path) if changed else ''
    if changed and not dry_run:
        _atomic_write(path, after_text, backup=backup)
    document = upgraded if isinstance(upgraded, dict) else data
    source_text = after_text if (changed and not dry_run) else before_text
    diagnostics = validate_dsl(
        document, source=path, strict=False,
        key_lines=yaml_key_lines(source_text))
    return {
        'path': path,
        'changed': changed,
        'dry_run': dry_run,
        'backup': backup and changed and not dry_run,
        'changes': [change.__dict__ for change in changes],
        'diff': diff,
        'diagnostics': [item.as_dict() for item in diagnostics],
    }


def iter_yaml_files(paths: Iterable[str]) -> list[str]:
    files: list[str] = []
    for root in paths:
        if os.path.isfile(root):
            if root.endswith(('.yaml', '.yml')):
                files.append(root)
            continue
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, names in os.walk(root):
            for name in sorted(names):
                if name.endswith(('.yaml', '.yml')):
                    files.append(os.path.join(dirpath, name))
    # Deterministic order.
    return sorted(set(files))


def upgrade_tree(paths: Iterable[str], *, dry_run: bool = False,
                 backup: bool = True) -> dict[str, Any]:
    reports = [upgrade_file(path, dry_run=dry_run, backup=backup)
               for path in iter_yaml_files(paths)]
    return {
        'files': reports,
        'changed': [r['path'] for r in reports if r['changed']],
        'unchanged': [r['path'] for r in reports if not r['changed']],
        'dry_run': dry_run,
    }


def validate_tree(paths: Iterable[str], *, strict: bool = False) -> dict[str, Any]:
    diagnostics: list[DSLDiagnostic] = []
    files = iter_yaml_files(paths)
    for path in files:
        try:
            with open(path, encoding='utf-8') as handle:
                text = handle.read()
            data = _load_yaml_text(text)
        except Exception as exc:
            diagnostics.append(_diag(
                'DSL900', f'YAML parse error: {exc}', path=path,
                location='<file>', severity=SEVERITY_ERROR,
                replacement='Fix YAML syntax.',
                issue='QF-DSL-900', removal=None, current=None,
                line=_yaml_error_line(exc)))
            continue
        diagnostics.extend(validate_dsl(
            data, source=path, strict=strict, key_lines=yaml_key_lines(text)))
    return {
        'files': files,
        'diagnostics': [item.as_dict() for item in diagnostics],
        'errors': [item.as_dict() for item in diagnostics if item.severity == SEVERITY_ERROR],
        'warnings': [item.as_dict() for item in diagnostics if item.severity == SEVERITY_WARNING],
        'ok': not has_errors(diagnostics),
        'strict': strict,
    }


def format_validation_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    for item in report.get('diagnostics') or []:
        diag = DSLDiagnostic(**item)
        lines.append(diag.format())
    lines.append(
        f"checked {len(report.get('files') or [])} file(s): "
        f"{len(report.get('errors') or [])} error(s), {len(report.get('warnings') or [])} warning(s)"
        + (' [strict]' if report.get('strict') else ''))
    return '\n'.join(lines)
