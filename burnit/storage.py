"""Small helpers for reading and writing JSON files safely."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any


def read_json(path: Path, default: Any) -> Any:
    """Load a JSON file, or return `default` if it is missing.

    A damaged file is renamed to *.bad so the app can start fresh instead of crashing. One that
    can't be opened for a moment (on Windows, a virus scanner or a backup holding it) is tried
    again first: a library that looked empty would be written over.
    """
    for attempt in range(5):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except ValueError:  # damaged (UnicodeDecodeError is one too)
            break
        except OSError:
            if attempt == 4:
                break
            time.sleep(0.2)
    try:
        os.replace(path, path.with_suffix(path.suffix + ".bad"))
    except OSError:
        pass
    return default


def replace(src: Path, dest: Path) -> None:
    """os.replace, tried again for a moment on Windows, where a file that's open (a virus scanner
    looking at a new program, the window fetching a picture) can't be replaced."""
    for attempt in range(10):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if sys.platform != "win32" or attempt == 9:
                raise
            time.sleep(0.1 * (attempt + 1))


def write_json(path: Path, data: Any) -> None:
    """Write to a temporary file, then swap it in, so a crash can't leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())  # on the disk before the swap: a power cut can't leave an empty file
    os.replace(tmp, path)
