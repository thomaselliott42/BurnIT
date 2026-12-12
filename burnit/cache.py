"""Downloaded audio, kept as FLAC files named after each track's key.

FLAC because it's lossless (the CD is made from it later), plays in every web view
the app runs in, and is a third the size of WAV.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from .storage import read_json, write_json

KEY = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


def valid_key(key: str) -> bool:
    return bool(KEY.match(key or ""))


class AudioCache:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.clips = self.folder / "clips"
        self.work = self.folder / "work"
        self.tidy()

    def tidy(self) -> None:
        """Half-written files left by a crash or a forced quit. Only one BurnIT runs at a time
        (see instance.py), so none of these is still being written."""
        for p in self.folder.glob("*.part"):
            try:
                p.unlink()
            except OSError:
                pass

    def path(self, key: str) -> Path:
        if not valid_key(key):
            raise ValueError(f"bad audio key: {key!r}")
        return self.folder / f"{key}.flac"

    def has(self, key: str) -> bool:
        return valid_key(key) and self.path(key).is_file()

    def keys(self) -> set[str]:
        return {p.stem for p in self.folder.glob("*.flac") if valid_key(p.stem)}

    def meta(self, key: str) -> dict:
        """What's known about a cached track: loudness (lufs, peak) and duration."""
        if not valid_key(key):
            return {}
        data = read_json(self.folder / f"{key}.json", {})
        return data if isinstance(data, dict) else {}

    def save_meta(self, key: str, meta: dict) -> None:
        if valid_key(key):
            write_json(self.folder / f"{key}.json", meta)

    def clip(self, key: str) -> Path:
        return self.clips / f"{self.path(key).stem}.wav"

    def remove(self, key: str) -> None:
        if not valid_key(key):
            return
        for p in (self.path(key), self.clips / f"{key}.wav", self.folder / f"{key}.json"):
            try:
                p.unlink()
            except OSError:
                pass

    def size(self) -> int:
        return sum(p.stat().st_size for p in self.folder.glob("*.flac") if p.is_file())

    def clear(self, keep: set[str] = frozenset()) -> int:
        """Delete everything except the keys in `keep`. Returns the bytes freed."""
        freed = 0
        for p in self.folder.glob("*.flac"):
            if p.stem in keep:
                continue
            try:
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                pass
            try:
                (self.folder / f"{p.stem}.json").unlink()
            except OSError:
                pass
        shutil.rmtree(self.clips, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)
        self.tidy()
        return freed

    def scratch_dir(self, name: str) -> Path:
        """A fresh folder for in-between files (downloads in progress, converted tracks)."""
        folder = self.work / name
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        return folder
