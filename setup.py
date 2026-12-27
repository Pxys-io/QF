#!/usr/bin/env python3
"""Compatibility shim for tools that still invoke setup.py.

All package metadata, dependencies and package data live in pyproject.toml.
"""
from setuptools import setup

if __name__ == "__main__":
    setup()
