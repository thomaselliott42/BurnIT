"""Starting and stopping helper programs so that stopping one stops everything it started.

yt-dlp's release builds are a small launcher that unpacks and starts the real program. Killing
the launcher outright can't be passed on, so the real one would keep downloading. Each such
tool is started in its own process group (a new session on macOS and Linux), and stopped as a
group: politely first, then firmly. On Windows, taskkill /T does the same for the whole tree.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys

from .audio import hidden_window


def group_kwargs() -> dict:
    """Popen arguments that keep a tool and its children together, and hide its console on Windows."""
    if sys.platform == "win32":
        return dict(hidden_window())
    return {"start_new_session": True}


def stop_tree(proc: subprocess.Popen, grace: float = 5.0) -> None:
    """Stop a tool started with group_kwargs(), and everything it started, then reap it."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=15,
                           **hidden_window())
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    if sys.platform != "win32":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass


def run_tool(cmd: list[str], timeout: float, env: dict | None = None) -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True, text=True), but a timeout stops the whole tool."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", env=env, **group_kwargs())
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        stop_tree(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
