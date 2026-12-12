"""Keeping the computer awake while a disc burns: sleeping mid-burn ruins the disc.

  macOS    caffeinate (built in)
  Windows  SetThreadExecutionState, held by a thread of its own
  Linux    systemd-inhibit, where systemd is there

Nothing here ever stops a burn: if the system won't hold off sleep, the burn just goes ahead.
The helper processes also end by themselves if BurnIT itself stops, so a crash can't leave the
computer unable to sleep.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import threading

log = logging.getLogger(__name__)

# SetThreadExecutionState flags
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def command(platform: str, pid: int) -> list[str] | None:
    """The helper to run on macOS or Linux, or None if there isn't one."""
    if platform == "darwin":
        # -i: no idle sleep, -s: no sleep at all on mains power, -m: keep the disks up.
        # -w: stop when BurnIT does.
        return ["/usr/bin/caffeinate", "-i", "-s", "-m", "-w", str(pid)]
    if platform.startswith("linux"):
        tool = shutil.which("systemd-inhibit")
        if not tool:
            return None
        watch = f"while kill -0 {pid} 2>/dev/null; do sleep 5; done"  # ends when BurnIT does
        return [tool, "--what=sleep:idle", "--who=BurnIT", "--why=Burning a CD", "--mode=block",
                "sh", "-c", watch]
    return None


class KeepAwake:
    """start() holds off sleep until stop(). Both are safe to call more than once."""

    def __init__(self, platform: str = sys.platform):
        self._platform = platform
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._release: threading.Event | None = None

    def start(self) -> None:
        with self._lock:
            if self._proc is not None or self._release is not None:
                return
            try:
                if self._platform == "win32":
                    self._release = threading.Event()
                    threading.Thread(target=self._hold_windows, args=(self._release,), daemon=True).start()
                else:
                    cmd = command(self._platform, os.getpid())
                    if cmd:
                        # A group of its own, so stop() ends the helper and anything it started.
                        self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                      stderr=subprocess.DEVNULL, start_new_session=True)
            except Exception:  # never let this get in the way of a burn
                log.warning("couldn't keep the computer awake", exc_info=True)
                self._proc = self._release = None

    def stop(self) -> None:
        with self._lock:
            proc, release = self._proc, self._release
            self._proc = self._release = None
        if release is not None:
            release.set()
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    @staticmethod
    def _hold_windows(release: threading.Event) -> None:
        # The setting belongs to the thread that makes it, so this thread lives as long as the hold.
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            release.wait()
        finally:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)


class NoKeepAwake:
    """For the demo and the tests: nothing burns, so nothing needs to stay awake."""

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass
