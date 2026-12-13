"""The burn speed that suits each drive, remembered between burns in drive-speeds.json.

By drive name: the speed to start at next time, the last speed that burned all right, and the
speeds that failed. A burn that fails makes that drive start one step slower next time (max, 24,
16, then 8); one that works keeps its speed. Drives with no record use the speed in Settings.

Some blank discs like slower burns than others, so where the system says who made the disc
(wodim -atip does), the same is also kept for each maker within a drive, and used for that
maker's discs."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from .storage import read_json, write_json

STEPS = ("max", "24", "16", "8")  # fastest first
WHY = ("worked", "failed", "chosen")
KEEP_DRIVES = 20
KEEP_MAKERS = 20

log = logging.getLogger(__name__)


def _clean(record) -> dict | None:
    """A saved record, or None if it isn't one (an older or hand-edited file)."""
    if not isinstance(record, dict) or record.get("speed") not in STEPS or record.get("why") not in WHY:
        return None
    return {
        "speed": record["speed"],
        "why": record["why"],
        "failed": record.get("failed") if record.get("failed") in STEPS else "",
        "good": record.get("good") if record.get("good") in STEPS else "",
        "bad": [s for s in STEPS if s in (record.get("bad") or [])],
    }


class DriveSpeeds:
    def __init__(self, path: Path | None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        self._drives: dict[str, dict] = {}
        saved = read_json(self._path, {}) if self._path else {}
        drives = saved.get("drives") if isinstance(saved, dict) else None
        for name, record in (drives if isinstance(drives, dict) else {}).items():
            clean = _clean(record)
            if isinstance(name, str) and clean:
                makers = record.get("makers") if isinstance(record.get("makers"), dict) else {}
                clean["makers"] = {m: r for m, r in ((m, _clean(r)) for m, r in makers.items()) if isinstance(m, str) and r}
                self._drives[name] = clean

    def advice(self, drive: str, maker: str, default: str) -> dict:
        """The speed to burn at, and why: {"speed", "why", "failed", "maker"}.

        why is settings (no record), worked, failed (then "failed" is the speed that did) or
        chosen. "maker" is set when the record for that maker's discs was used."""
        with self._lock:
            record = self._drives.get(drive)
            if record is None:
                return {"speed": default if default in STEPS else "16", "why": "settings", "failed": "", "maker": ""}
            by_maker = record["makers"].get(maker) if maker else None
            use = by_maker or record
            return {"speed": use["speed"], "why": use["why"], "failed": use["failed"], "maker": maker if by_maker else ""}

    def worked(self, drive: str, maker: str, speed: str) -> None:
        def update(r: dict) -> None:
            r.update(speed=speed, why="worked", failed="", good=speed)
            r["bad"] = [s for s in r["bad"] if s != speed]  # it works now

        self._update(drive, maker, speed, update)

    def failed(self, drive: str, maker: str, speed: str) -> None:
        def update(r: dict) -> None:
            bad = set(r["bad"]) | {speed}
            r["bad"] = [s for s in STEPS if s in bad]
            r.update(speed=slower(speed, bad), why="failed", failed=speed)

        self._update(drive, maker, speed, update)

    def choose(self, drive: str, maker: str, speed: str, default: str) -> None:
        """The person picked a speed for this drive: for the maker of the disc in it, or with no
        blank disc in (no maker), for every disc it burns."""
        if self.advice(drive, maker, default)["speed"] == speed:
            return  # already what it'd use: keep the reason it gives

        def update(r: dict) -> None:
            r.update(speed=speed, why="chosen", failed="")

        self._update(drive, maker, speed, update, every_maker=not maker)

    def _update(self, drive: str, maker: str, speed: str, update, every_maker: bool = False) -> None:
        if speed not in STEPS or not drive:
            return
        with self._lock:
            # The drive's own record always changes: it's what discs from a new maker start with.
            record = self._drives.pop(drive, None) or {**_blank(), "makers": {}}
            self._drives[drive] = record  # newest last, so the oldest go first
            update(record)
            if every_maker:
                for own in record["makers"].values():
                    update(own)
            if maker:
                own = record["makers"].pop(maker, None) or _blank()
                record["makers"][maker] = own
                update(own)
                while len(record["makers"]) > KEEP_MAKERS:
                    record["makers"].pop(next(iter(record["makers"])))
            while len(self._drives) > KEEP_DRIVES:
                self._drives.pop(next(iter(self._drives)))
            if self._path:
                try:
                    write_json(self._path, {"drives": self._drives})
                except OSError:  # kept for now all the same; the burn mustn't stop over it
                    log.exception("couldn't save the drive speeds")


def _blank() -> dict:
    return {"speed": "16", "why": "worked", "failed": "", "good": "", "bad": []}


def slower(speed: str, bad: set[str] | None = None) -> str:
    """One step slower than speed, passing over any that failed before. 8x is as slow as it goes."""
    bad = bad or set()
    at = STEPS.index(speed) if speed in STEPS else 0
    for s in STEPS[at + 1:]:
        if s not in bad:
            return s
    return STEPS[-1]
