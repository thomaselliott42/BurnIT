"""Where BurnIT keeps its files."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def data_dir() -> Path:
    """Per-user folder for the library, settings, tools and downloaded audio.

    Never next to the app itself: Program Files and /Applications aren't writable for
    normal users, and a moved app would lose its library.
    Set BURNIT_DATA_DIR to point it somewhere else (the tests do this).
    """
    override = os.environ.get("BURNIT_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def resource_dir() -> Path:
    """Folder holding the bundled ui/ files, from source or from a PyInstaller build."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
