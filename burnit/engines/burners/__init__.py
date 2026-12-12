"""Burning CDs and reading them, using what each operating system already has.

  Windows  IMAPI2 (built into Windows) for burning; the drive's own commands for reading.
  macOS    drutil (built in) for burning; audio CDs show up as AIFF files for reading.
  Linux    wodim or cdrecord for burning, cdparanoia for reading (install from the
           distribution's packages); the kernel's CD-ROM interface for drive status.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from ...audio import hidden_window
from .. import Cancelled, EngineError

SPEEDS = {"max": None, "24": 24, "16": 16, "8": 8}


def system_burner():
    if sys.platform == "win32":
        from .windows import WindowsBurner

        return WindowsBurner()
    if sys.platform == "darwin":
        from .macos import MacBurner

        return MacBurner()
    if sys.platform.startswith("linux"):
        from .linux import LinuxBurner

        return LinuxBurner()
    return Unsupported()


def system_reader():
    if sys.platform == "win32":
        from .windows import WindowsReader

        return WindowsReader()
    if sys.platform == "darwin":
        from .macos import MacReader

        return MacReader()
    if sys.platform.startswith("linux"):
        from .linux import LinuxReader

        return LinuxReader()
    return Unsupported()


class Unsupported:
    audio_format = "wav"

    def available(self) -> tuple[bool, str]:
        return False, "BurnIT can’t burn discs on this system yet."

    def drives(self):
        return []

    def close_tray(self, drive_id):
        pass

    def eject(self, drive_id):
        pass

    def erase(self, *args, **kwargs):
        raise EngineError("burn", "Erasing discs isn’t supported here.")

    def burn(self, *args, **kwargs):
        raise EngineError("burn", "Burning isn’t supported on this system.")

    def read(self, drive_id):
        raise EngineError("disc", "Reading discs isn’t supported on this system.")

    def extract(self, *args, **kwargs):
        raise EngineError("disc", "Reading discs isn’t supported on this system.")


def run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, **hidden_window())


def stream(cmd: list[str], on_line: Callable[[str], None], cancel: threading.Event | None,
           cwd: Path | None = None, log: Callable[[str], None] | None = None) -> tuple[int, str]:
    """Run a burning tool, handing each line (or \\r-separated progress update) to on_line.

    Returns (exit code, the last part of its output). If cancel is set the tool is stopped
    and Cancelled is raised; on a CD-R that ruins the disc. log, if given, gets the command
    and every line the tool prints, and how it ended, for the burn log.
    """
    log = log or (lambda line: None)
    log("$ " + " ".join(quoted(part) for part in cmd))
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd,
                                **hidden_window())
    except OSError as e:
        raise EngineError("burn", f"Couldn’t start {Path(cmd[0]).name}: {e.strerror or e}") from e

    def stop_on_cancel() -> None:
        while proc.poll() is None:
            if cancel.wait(0.25):
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return

    if cancel is not None:
        threading.Thread(target=stop_on_cancel, daemon=True).start()
    tail: list[str] = []
    buffer = b""
    try:
        while True:
            chunk = proc.stdout.read1(4096)
            if not chunk:
                break
            buffer += chunk
            parts = re.split(rb"[\r\n]", buffer)
            buffer = parts.pop()
            for raw in parts:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    tail.append(line)
                    del tail[:-30]
                    log(line)
                    on_line(line)
        proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        raise
    if buffer.strip():
        last = buffer.decode("utf-8", "replace").strip()
        tail.append(last)
        log(last)
    log(f"(it ended with exit code {proc.returncode})")
    if cancel is not None and cancel.is_set() and proc.returncode != 0:
        raise Cancelled()  # (Cancel pressed just as the tool finished well: the disc is fine)
    return proc.returncode, "\n".join(tail[-8:])


def quoted(part: str) -> str:
    return f'"{part}"' if (" " in part or not part) else part


def last_error(output: str) -> str:
    """The most useful line of a tool's output to show when it fails."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if re.search(r"error|fail|cannot|can't|unable|denied|abort", ln, re.I):
            return ln[:200]
    return lines[-1][:200] if lines else "no details"


def overall(durations: list[float], index: int, fraction: float) -> float:
    """Progress through the whole disc, given progress through track `index` (0-based)."""
    total = sum(durations) or 1.0
    done = sum(durations[:index]) + durations[index] * max(0.0, min(1.0, fraction)) if index < len(durations) else total
    return max(0.0, min(1.0, done / total))
