"""Discs you've burnt, kept in library.json so you can burn them again, and discs saved to burn
later (with no burned_at, and saved_at instead)."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from pathlib import Path

from .storage import read_json, write_json


class Library:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        data = read_json(self._path, [])
        self._entries: list[dict] = [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []

    def add(self, name: str, mode: str, tracks: list[dict], total: float, burned_at: str | None = None) -> dict:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "name": name,
            "mode": mode,
            "burned_at": burned_at or datetime.now().isoformat(timespec="seconds"),
            "total": round(total, 1),
            "tracks": tracks,  # each: url, title, artist, duration, color, key, source
        }
        with self._lock:
            self._entries.insert(0, entry)
            write_json(self._path, self._entries)
        return entry

    def put(self, disc_id: str, name: str, mode: str, tracks: list[dict], total: float, burned: bool,
            cover: str = "") -> dict:
        """Keep a disc under this id, first on the shelf: burned just now, or saved to burn later.
        One kept under the same id before (saved for later, say) is replaced. cover: as Disc.cover."""
        now = datetime.now().isoformat(timespec="seconds")
        entry = {"id": disc_id, "name": name, "mode": mode, "burned_at": now if burned else "",
                 **({} if burned else {"saved_at": now}), "total": round(total, 1), "tracks": tracks,
                 **({"cover": cover} if cover else {})}
        with self._lock:
            entries = [entry] + [e for e in self._entries if e.get("id") != disc_id]
            write_json(self._path, entries)
            self._entries = entries
        return entry

    def get(self, disc_id: str) -> dict | None:
        with self._lock:
            return next((dict(e) for e in self._entries if e.get("id") == disc_id), None)

    def rename(self, disc_id: str, name: str) -> bool:
        with self._lock:
            entry = next((e for e in self._entries if e.get("id") == disc_id), None)
            if entry is None:
                return False
            entry["name"] = name
            write_json(self._path, self._entries)
        return True

    def set_cover(self, disc_id: str, cover: str) -> bool:
        """A disc's own cover picked, or ("") taken off again (see Disc.cover)."""
        with self._lock:
            entry = next((e for e in self._entries if e.get("id") == disc_id), None)
            if entry is None:
                return False
            if cover:
                entry["cover"] = cover
            else:
                entry.pop("cover", None)
            write_json(self._path, self._entries)
        return True

    def ids(self) -> set[str]:
        with self._lock:
            return {str(e.get("id")) for e in self._entries}

    def remove(self, disc_id: str) -> bool:
        """Forget a disc. Its downloaded audio stays, as other discs may use it too."""
        with self._lock:
            kept = [e for e in self._entries if e.get("id") != disc_id]
            if len(kept) == len(self._entries):
                return False
            self._entries = kept
            write_json(self._path, self._entries)
        return True

    def keys(self) -> set[str]:
        """The audio every disc in the library is made of."""
        with self._lock:
            return {str(t.get("key")) for e in self._entries for t in e.get("tracks", []) if t.get("key")}

    def is_empty(self) -> bool:
        with self._lock:
            return not self._entries

    def summaries(self) -> list[dict]:
        """What the library screen needs, without every track's details."""
        with self._lock:
            return [
                {
                    "id": e.get("id"),
                    "name": e.get("name", "Untitled mix"),
                    "mode": e.get("mode", "audio"),
                    "burned_at": e.get("burned_at", ""),  # "" until it's burned
                    "saved_at": e.get("saved_at", ""),
                    "total": e.get("total", 0),
                    "count": len(e.get("tracks", [])),
                    "colors": [t.get("color", i) for i, t in enumerate(e.get("tracks", [])[:4])],
                    "cover": str(e.get("cover") or ""),
                    # enough to spin the disc and hear it: which audio, how long, what colour
                    "tracks": [{"key": str(t.get("key") or ""), "duration": float(t.get("duration") or 0),
                                "color": t.get("color", i)} for i, t in enumerate(e.get("tracks", []))],
                }
                for e in self._entries
            ]
