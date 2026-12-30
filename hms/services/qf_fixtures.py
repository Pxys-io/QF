"""Fixture helpers and CSV/data generators for QF seed profiles."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from hms.services.qf_seeds import load_seed_profile


def profile_records(profile: Any, base: Any = None) -> list[dict]:
    prof = load_seed_profile(profile, base=base)
    return [dict(item) for item in (prof.get('records') or [])]


def profile_to_rows(profile: Any, base: Any = None) -> list[dict]:
    """Flatten a seed profile into row-like dictionaries for fixture/import tests."""
    rows = []
    for record in profile_records(profile, base=base):
        values = record.get('values') or record.get('fields') or record.get('data') or {}
        if not isinstance(values, dict):
            values = {}
        row = {'model': record.get('model') or record.get('table')}
        row.update(values)
        rows.append(row)
    return rows


def to_csv(rows: list[dict], path: str | Path | None = None) -> str:
    if not rows:
        text = ''
    else:
        fieldnames = []
        for row in rows:
            for key in row.keys():
                if key not in fieldnames:
                    fieldnames.append(key)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, '') for key in fieldnames})
        text = buffer.getvalue()
    if path is not None:
        Path(path).write_text(text, encoding='utf-8')
    return text


def to_json(rows: list[dict], path: str | Path | None = None) -> str:
    text = json.dumps(rows, indent=2, default=str)
    if path is not None:
        Path(path).write_text(text, encoding='utf-8')
    return text


def generate_fixture(profile: Any, *, fmt: str = 'csv', path: str | Path | None = None,
                     base: Any = None) -> Any:
    rows = profile_to_rows(profile, base=base)
    if fmt.lower() == 'json':
        return to_json(rows, path)
    return to_csv(rows, path)


# Aliases
def fixture(*args, **kwargs):
    return generate_fixture(*args, **kwargs)


def csv_for_profile(*args, **kwargs):
    return generate_fixture(*args, fmt='csv', **kwargs)
