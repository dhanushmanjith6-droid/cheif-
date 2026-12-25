"""Root entrypoint for Chief v2.1 (`python chief.py` or `chief`)."""

from __future__ import annotations

import os
import sys

# Ensure windowless pythonw.exe never crashes on print/logging/library writes
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

_ROOT = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_ROOT, "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from chief.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
