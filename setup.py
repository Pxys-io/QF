#!/usr/bin/env python3
"""Compatibility setup.py — packaging metadata lives in pyproject.toml."""
from __future__ import annotations

import os
from pathlib import Path

from setuptools import find_packages, setup


def _data_files():
    # Install root-level app data for non-editable installs (wheel).
    # The runtime also looks next to the source tree, so editable installs work
    # without this.
    data = []
    root = Path(__file__).resolve().parent
    for name in ("templates", "static", "migrations", "qf", "packs"):
        base = root / name
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts and not path.suffix == ".pyc":
                rel_parent = path.parent.relative_to(root)
                data.append((str(Path("share/qf") / rel_parent), [str(path.relative_to(root))]))
    return data


# Read requirements for compatibility
reqs = []
req_path = Path(__file__).resolve().parent / "requirements.txt"
if req_path.is_file():
    for line in req_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            reqs.append(line)

# Ensure core deps present
for dep in ("pyyaml>=6.0",):
    if not any(dep.split(">=")[0].lower() in r.lower() for r in reqs):
        reqs.append(dep)

setup(
    name="qf",
    version="1.1.0",
    description="QF / Qrokflow — declarative low-code application platform and CLI",
    packages=find_packages(include=["hms*", "qf_builder_app*", "packs*"]),
    include_package_data=True,
    install_requires=reqs,
    python_requires=">=3.11",
    entry_points={"console_scripts": ["qf=hms.cli:main"]},
    data_files=_data_files(),
)
