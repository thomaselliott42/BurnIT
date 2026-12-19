"""Music files dropped on the window, and which of them the system really dropped.

Only Python can see where a dropped file lives. pywebview hears from the system which paths
were dropped, then fills in each file's full path (pywebviewFullPath) on the drop event the page
reports, matching them up by name. The page could put a path there itself, so a path is only
believed if the system gave it to pywebview, and then only once.
"""

from __future__ import annotations

import logging
import urllib.parse


class NativeDrops(list):
    """Stands in for pywebview's list of dropped (name, path) pairs, noting each path the system gives it."""

    def __init__(self) -> None:
        super().__init__()
        self._given: dict[str, int] = {}

    def __iadd__(self, items):  # how each platform's pywebview code adds what the system dropped
        items = list(items)
        for item in items:
            try:
                path = urllib.parse.unquote(str(item[1]))
            except (IndexError, TypeError):
                continue
            self._given[path] = self._given.get(path, 0) + 1
        return super().__iadd__(items)

    def take(self, path: str) -> bool:
        """Whether the system dropped this path (each drop is believed once)."""
        n = self._given.get(path, 0)
        if n <= 0:
            return False
        if n == 1:
            del self._given[path]
        else:
            self._given[path] = n - 1
        return True


def install() -> NativeDrops:
    """Put a NativeDrops where pywebview keeps its dropped paths. That's inside pywebview, so a
    version that keeps them elsewhere only stops drops: each one then says to use Add files."""
    drops = NativeDrops()
    try:
        from webview.dom import _dnd_state

        _dnd_state["paths"] = drops
    except Exception:
        logging.getLogger(__name__).warning("Couldn't take over pywebview's dropped files", exc_info=True)
    return drops


def dropped_paths(event: dict, drops: NativeDrops) -> tuple[list[str], int]:
    """From the drop event pywebview hands Python: the paths the system really dropped, and how
    many dropped files had none (dragged out of a web page, say)."""
    transfer = event.get("dataTransfer") if isinstance(event, dict) else None
    files = [f for f in ((transfer or {}).get("files") or []) if isinstance(f, dict)]
    paths = []
    for f in files:
        path = f.get("pywebviewFullPath")
        if isinstance(path, str) and path and drops.take(path):
            paths.append(path)
    return paths, len(files) - len(paths)
