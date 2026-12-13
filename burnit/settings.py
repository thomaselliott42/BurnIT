"""User settings, saved in settings.json."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .storage import read_json, write_json

DEFAULTS: dict[str, Any] = {
    "default_mode": "audio",   # audio | mp3
    "disc_minutes": 80,        # 74 | 80
    "burn_speed": "16",        # max | 24 | 16 | 8
    "level_volume": True,
    "verify": True,
    "cd_text": True,           # write each song's name and artist onto audio CDs, where the burner can
    "eject": True,
    "auto_start": True,        # start burning as soon as a blank disc goes in
    "auto_update": True,
    "keep_audio": True,
    "sounds": True,
    "burn_preview": True,      # play a bit of each song as the laser reaches it
    "spin_sound": True,        # the scratchy sound a disc makes when spun where there's no music
    "disc_music": True,        # the disc on the Burn and Done screens plays its songs as it turns
    "animations": True,
    "accent": "#2D4BFF",
    "setup_done": False,
    # Switches for the demo engine, so the error screens can be tried out.
    "demo_no_disc": False,
    "demo_fail_burn": False,
    "demo_fail_check": False,
    "demo_mini_disc": False,
    "demo_two_drives": False,
}

CHOICES: dict[str, tuple] = {
    "default_mode": ("audio", "mp3"),
    "disc_minutes": (74, 80),
    "burn_speed": ("max", "24", "16", "8"),
    "accent": ("#2D4BFF", "#7A3CFF", "#D6246E"),
}


def _valid(key: str, value: Any) -> bool:
    if key in CHOICES:
        return value in CHOICES[key]
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, type(default))


class Settings:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._values = dict(DEFAULTS)
        saved = read_json(self._path, {})
        if isinstance(saved, dict):
            for key, value in saved.items():
                if key in DEFAULTS and _valid(key, value):
                    self._values[key] = value

    def get(self, key: str) -> Any:
        with self._lock:
            return self._values[key]

    def set(self, key: str, value: Any) -> None:
        if key not in DEFAULTS:
            raise KeyError(f"Unknown setting: {key}")
        if not _valid(key, value):
            raise ValueError(f"Bad value for {key}: {value!r}")
        with self._lock:
            self._values[key] = value
            write_json(self._path, self._values)

    def to_dict(self) -> dict:
        with self._lock:
            return dict(self._values)
