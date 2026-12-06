"""Make `kgfv` importable when pytest runs from the repository root.

pyproject.toml's `pythonpath = [".", "tests"]` applies only when pytest takes its configuration from
this folder (`pytest formal-verification/tests`). Run from the root of ibn-agentic-ai-eval (`pytest -q`),
the root has no pytest configuration, and without this the nine test modules fail to import `kgfv`.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for path in (HERE.parent, HERE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
