"""Shared test path setup for repo-level test suites."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOTS = [
    PROJECT_ROOT / "libs/application/src",
    PROJECT_ROOT / "libs/contracts/src",
    PROJECT_ROOT / "libs/db/src",
    PROJECT_ROOT / "libs/domain/src",
    PROJECT_ROOT / "libs/execution/src",
]

for source_root in SOURCE_ROOTS:
    source_path = str(source_root)
    if source_path not in sys.path:
        sys.path.insert(0, source_path)
