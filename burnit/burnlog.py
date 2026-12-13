"""A plain-text record of each burn, kept in <data folder>/logs.

BurnIT's burners have had little time on real drives. When a burn fails, the log shows what
the drive and the burning tool (drutil, wodim or IMAPI2) actually said, and the Burn failed
screen can copy it for someone who's helping.

The newest KEEP logs stay; older ones are deleted as each new one starts.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

KEEP = 20


class BurnLog:
    def __init__(self, folder: Path | None):
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self.path: Path | None = None
        self._lines: list[str] = []  # kept here too, for when there's no folder (or it can't be written)
        self._home = str(Path.home())
        if folder is None:
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
            path = folder / f"burn-{stamp}.log"
            n = 2
            while path.exists():  # two burns within a second (a quick retry)
                path = folder / f"burn-{stamp}-{n}.log"
                n += 1
            path.touch()
            self.path = path
            prune(folder)
        except OSError:
            self.path = None

    def write(self, text: str) -> None:
        """One line, after the time since the burn started."""
        elapsed = time.monotonic() - self._started
        stamp = f"{int(elapsed // 60):3d}:{elapsed % 60:06.3f}"
        # The person's own folder names aren't anyone else's business: "~" stands in for home.
        line = f"{stamp}  {text}".replace(self._home, "~").rstrip()
        with self._lock:
            self._lines.append(line)
            if self.path is not None:
                try:
                    with open(self.path, "a", encoding="utf-8") as f:
                        f.write(line + "\n")
                except OSError:
                    self.path = None

    def step(self, name: str) -> None:
        self.write(f"== {name} (at {datetime.now().strftime('%H:%M:%S')})")

    def tool(self, line: str) -> None:
        """A line the burning tool printed."""
        self.write(f"   | {line}")

    def text(self) -> str:
        with self._lock:
            return "\n".join(self._lines) + "\n"


def prune(folder: Path, keep: int = KEEP) -> None:
    logs = sorted(folder.glob("burn-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in logs[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def describe_drive(drive) -> str:
    """'D: DVD-RW drive (pretend), blank CD-R' for the log's opening lines."""
    if drive is None:
        return "no drive found"
    disc = {"blank": "a blank disc", "used": "a disc with something on it", "none": "no disc",
            "wrong": "a DVD or Blu-ray, not a CD"}.get(drive.media, drive.media)
    extra = ", rewritable (CD-RW)" if drive.rewritable else ""
    extra += f", made by {drive.maker}" if getattr(drive, "maker", "") else ""
    return f"{drive.name} (id {drive.id}), holding {disc}{extra}"
