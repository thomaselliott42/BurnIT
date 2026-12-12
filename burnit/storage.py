"""Small helpers for reading and writing JSON files safely."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def read_json(path: Path, default: Any) -> Any:
    """Load a JSON file, or return `default` if it is missing.

    A damaged file is renamed to *.bad so the app can start fresh instead of crashing.
    """
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        try:
            os.replace(path, path.with_suffix(path.suffix + ".bad"))
        except OSError:
            pass
        return default


def write_json(path: Path, data: Any) -> None:
    """Write to a temporary file, then swap it in, so a crash can't leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())  # on the disk before the swap: a power cut can't leave an empty file
    os.replace(tmp, path)
