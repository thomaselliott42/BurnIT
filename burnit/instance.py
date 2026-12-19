"""Only one BurnIT at a time for each data folder.

Two at once would each keep their own copy of the library and overwrite the other's, and one
could tidy away audio the other is still using. The lock is the operating system's own, on a
file in the data folder, so it goes by itself when BurnIT quits or crashes.
"""

from __future__ import annotations

import errno
import sys
from pathlib import Path


class InstanceLock:
    def __init__(self, folder: Path):
        self.path = Path(folder) / "burnit.lock"
        self._file = None

    def acquire(self) -> bool:
        """True if this is the only BurnIT using the folder (and now it holds the lock)."""
        if self._file is not None:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            f = open(self.path, "a+b")
        except OSError:
            return True  # can't even make the file: run anyway rather than not at all
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            # Held by another BurnIT. Any other error is a folder that can't be locked at all (on
            # some network drives): run anyway rather than never open.
            return sys.platform != "win32" and e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES)
        self._file = f
        return True

    def release(self) -> None:
        if self._file is not None:
            self._file.close()  # closing the file lets go of the lock
            self._file = None
