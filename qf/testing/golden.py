"""Golden/contract snapshot assertions."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _normalize(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_normalize(v) for v in value)
    if hasattr(value, 'isoformat'):
        try:
            return value.isoformat()
        except Exception:
            pass
    if hasattr(value, 'item'):
        try:
            return value.item()
        except Exception:
            pass
    return value


def _render(value: Any) -> str:
    return json.dumps(_normalize(value), indent=2, ensure_ascii=False, sort_keys=True) + '\n'


def _diff_text(expected: str, actual: str, path: Path) -> str:
    import difflib
    diff = ''.join(difflib.unified_diff(
        expected.splitlines(keepends=True),
        actual.splitlines(keepends=True),
        fromfile=f'{path} (golden)',
        tofile=f'{path} (actual)',
    ))
    return diff or '(no textual diff, but values differed)'


def assert_golden(name: str, actual: Any, *, golden_dir: str | Path = 'tests/goldens',
                  update: bool | None = None) -> Path:
    """Compare ``actual`` to a golden JSON snapshot.

    Set ``update=True`` or env ``QF_UPDATE_GOLDENS=1`` to approve/write the snapshot.
    """
    golden_path = Path(golden_dir)
    golden_path.mkdir(parents=True, exist_ok=True)
    path = golden_path / (name if name.endswith('.json') else f'{name}.json')
    rendered = _render(actual)
    should_update = update if update is not None else os.environ.get('QF_UPDATE_GOLDENS') == '1'
    if should_update or not path.exists():
        path.write_text(rendered, encoding='utf-8')
        return path
    expected = path.read_text(encoding='utf-8')
    if expected != rendered:
        raise AssertionError(
            f'Golden mismatch: {path}\n{_diff_text(expected, rendered, path)}\n'
            f'To approve: QF_UPDATE_GOLDENS=1 <test command>')
    return path
