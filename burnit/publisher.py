"""Sends the app's state to the window, at most about ten times a second.

Downloads and burns report progress constantly. Sending every tick would make the
window stutter, so changes are gathered up and only the latest one is sent.
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class StatePublisher:
    def __init__(self, push: Callable[[dict], None], min_interval: float = 0.1):
        self._push = push
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._sending = threading.Lock()  # one push at a time, so they reach the window in order
        self._pending: dict | None = None
        self._timer: threading.Timer | None = None
        self._last_sent = 0.0

    def publish(self, snapshot: dict) -> None:
        with self._lock:
            self._pending = snapshot
            if self._timer is not None:
                return
            wait = max(0.0, self._min_interval - (time.monotonic() - self._last_sent))
            self._timer = threading.Timer(wait, self._flush)
            self._timer.daemon = True
            self._timer.start()

    def _flush(self) -> None:
        # A push can take a while (the window is busy). One that starts meanwhile waits for it,
        # then sends the newest state: an older one never lands after a newer one.
        with self._sending:
            with self._lock:
                snapshot, self._pending = self._pending, None
                self._timer = None
                self._last_sent = time.monotonic()
            if snapshot is not None:
                self._push(snapshot)
