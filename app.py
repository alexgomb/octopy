"""Backward-compatible launcher for OCToPy (`python app.py`)."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parent / "src"
if _SRC_DIR.is_dir() and str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from octopy.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
