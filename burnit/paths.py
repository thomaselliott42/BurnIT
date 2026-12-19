"""Where BurnIT keeps its files."""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

from . import APP_NAME

log = logging.getLogger(__name__)


def data_dir() -> Path:
    """Per-user folder for the library, settings, covers and logs.

    Never next to the app itself: Program Files and /Applications aren't writable for
    normal users, and a moved app would lose its library.
    Set BURNIT_DATA_DIR to point it somewhere else (the tests do this).
    """
    override = os.environ.get("BURNIT_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def local_dir() -> Path:
    """Per-user folder for what's big and belongs to this computer: the downloaded audio and the
    download tools. On Windows that's Local AppData, which stays on this computer. Roaming AppData
    can be copied to a server at every sign-in on a work PC. Elsewhere it's data_dir()."""
    if os.environ.get("BURNIT_DATA_DIR") or sys.platform != "win32":
        return data_dir()
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


# Kept in local_dir(). An older BurnIT kept them in data_dir(): move_local_folders brings them over.
LOCAL_FOLDERS = ("audio", "tools")
# In-between files in the audio folder, made again when needed: never worth copying.
THROWAWAY = ("work", "play", "clips")


def move_local_folders(data: Path, local: Path) -> None:
    """Bring the audio and tools kept in data (by an older BurnIT) over to local."""
    for name in LOCAL_FOLDERS:
        move_in(data / name, local / name, skip=THROWAWAY if name == "audio" else ())


def move_in(old: Path, new: Path, skip: tuple[str, ...] = ()) -> bool:
    """Move everything in the folder old into the folder new, keeping what new already has.

    On one disk that's a rename, done at once. Across disks each file is copied, and deleted from
    old only once it's whole in new: stopped halfway, nothing is lost and the next start carries
    on. Things named in skip (at old's top level) are deleted, not moved. True if old is gone."""
    try:
        if not old.is_dir() or _overlap(old, new):
            return not old.exists()
        for name in skip:
            shutil.rmtree(old / name, ignore_errors=True)
        new.parent.mkdir(parents=True, exist_ok=True)
        if not new.exists():
            try:
                os.rename(old, new)  # the whole folder at once
                return True
            except OSError:
                pass  # another disk (or held open): file by file
        _move_tree(old, new)
        return True
    except OSError:
        log.warning("Couldn't move %s to %s; trying again at the next start", old, new, exc_info=True)
        return False


def _move_tree(old: Path, new: Path) -> None:
    new.mkdir(parents=True, exist_ok=True)
    for item in list(old.iterdir()):
        target = new / item.name
        if item.is_dir() and not item.is_symlink():
            _move_tree(item, target)
            continue
        if target.exists():
            if os.path.samefile(item, target):
                continue
            item.unlink()  # already there: moved before, or made since in new (the one to keep)
            continue
        try:
            os.replace(item, target)
        except OSError:
            part = target.with_name(target.name + ".moving")
            try:
                shutil.copy2(item, part)
                os.replace(part, target)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            item.unlink()
    old.rmdir()


def _overlap(a: Path, b: Path) -> bool:
    """The same folder, or one inside the other: nothing to move (and moving would lose files)."""
    a, b = a.resolve(), b.resolve()
    return a == b or a in b.parents or b in a.parents


def resource_dir() -> Path:
    """Folder holding the bundled ui/ files, from source or from a PyInstaller build."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
