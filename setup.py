#!/usr/bin/env python3
"""Setup script for QF platform / HealthOS."""

from pathlib import Path

from setuptools import find_packages, setup

ROOT = Path(__file__).resolve().parent


def _read_requirements():
    req = ROOT / "requirements.txt"
    if not req.exists():
        return []
    return [line.strip() for line in req.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]


def _data_files():
    """Ship repo-root resource trees for non-editable installs.

    Resources are installed under share/qf/<tree>/... so the CLI/runtime can
    locate them via sys.prefix. This must include examples (needed by
    `qf new --template warehouse_erp`) and the qf/templates/static trees.
    """
    data_files = []
    for tree in ("qf", "templates", "static", "examples", "packs", "docs"):
        base = ROOT / tree
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and not path.name.endswith(".pyc"):
                rel_parent = path.parent.relative_to(ROOT)
                data_files.append((str(Path("share/qf") / rel_parent), [str(path.relative_to(ROOT))]))
    # top-level project config files useful for reference installs
    for name in ("config.toml",):
        p = ROOT / name
        if p.is_file():
            data_files.append(("share/qf", [name]))
    return data_files


setup(
    name="qf",
    version="1.1.0",
    description="Qrokflow (QF) — declarative low-code application platform and CLI",
    long_description=(ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").exists() else "",
    long_description_content_type="text/markdown",
    packages=find_packages(include=["hms*", "qf_builder_app*"]),
    python_requires=">=3.11",
    install_requires=_read_requirements(),
    extras_require={
        "dev": ["pytest>=7.0.0", "pytest-flask>=1.2.0"],
        "postgres": ["psycopg2-binary>=2.9.10"],
    },
    entry_points={"console_scripts": ["qf=hms.cli:main"]},
    include_package_data=True,
    package_data={
        "hms": ["**/*.yaml", "**/*.yml", "**/*.json", "**/*.html", "**/*.css", "**/*.js"],
        "qf_builder_app": ["**/*.yaml", "**/*.yml", "**/*.json", "**/*.html", "**/*.css", "**/*.js"],
    },
    data_files=_data_files(),
)
