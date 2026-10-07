"""Shared test helpers: find the integration and load its pure modules without Home Assistant.

The integration lives at custom_components/readiness in its own repository and at
config/custom_components/readiness inside a Home Assistant config repository; the tests
work from either. Run them from the repository root with
    python3 -m unittest discover -s tests            (standalone repository)
    python3 -m unittest discover -s tests/readiness  (Home Assistant config repository)
"""

from __future__ import annotations

import importlib
import json
import sys
import types
from pathlib import Path
from typing import Any

ROOT = next(
    base / sub
    for base in Path(__file__).resolve().parents
    for sub in ("custom_components/readiness", "config/custom_components/readiness")
    if (base / sub / "manifest.json").exists()
)

# Load the pure modules (engine, ops, barcode) as a package without running the
# Home Assistant-dependent __init__.py
_pkg = types.ModuleType("rd")
_pkg.__path__ = [str(ROOT)]
sys.modules.setdefault("rd", _pkg)


def module(name: str):
    return importlib.import_module(f"rd.{name}")


def data(name: str) -> dict[str, Any]:
    return json.loads((ROOT / "data" / name).read_text())
