"""Where Skymoney keeps its data. One private folder in the user's home."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    root = Path(os.environ.get("SKYMONEY_HOME") or Path.home() / ".skymoney")
    root.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        root.chmod(0o700)
    return root


def resource(*parts: str) -> Path:
    """Path of a bundled file, both from source and inside the packaged app."""
    base = Path(getattr(sys, "_MEIPASS", "")) / "skymoney" if hasattr(sys, "_MEIPASS") else Path(__file__).parent
    return base.joinpath(*parts)
