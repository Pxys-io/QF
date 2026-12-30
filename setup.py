#!/usr/bin/env python3
"""
HealthOS (Healthcare Operating System) Setup Script
"""

from setuptools import setup, find_packages

with open("requirements.txt", "r", encoding="utf-8") as fh:
    requirements = [line.strip() for line in fh if line.strip() and not line.startswith("#")]

setup(
    name="healthos",
    version="1.1.0",
    author="HealthOS Development Team",
    author_email="dev@healthos.com",
    description="Healthcare Operating System with dynamic forms and file upload capabilities",
    url="https://github.com/Pxys-io/HealthOS",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Healthcare Industry",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Framework :: Flask",
        "Topic :: Internet :: WWW/HTTP :: Dynamic Content",
        "Topic :: Office/Business :: Healthcare",
    ],
    python_requires=">=3.11",
    install_requires=requirements,
    entry_points={"console_scripts": ["qf=qf_cli:main"]},
    extras_require={
        "dev": [
            "pytest>=7.0.0",
            "pytest-flask>=1.2.0",
            "black>=22.0.0",
            "flake8>=4.0.0",
            "mypy>=0.950",
        ],
        "production": [
            "gunicorn>=20.1.0",
        ],
    },
    include_package_data=True,
    package_data={
        "": ["templates/**/*", "static/**/*", "migrations/**/*"],
    },
)