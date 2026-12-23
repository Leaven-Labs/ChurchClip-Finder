"""A lock that one running copy of the app holds while it may send videos.

The app and ``churchclips serve`` can be open at once on the same data. Each would think it
is the only one sending, call the other's uploads unfinished, and offer to send them again.
The system lets go of the lock when the program ends, however it ends.
"""

from __future__ import annotations

import errno
import sys
from pathlib import Path
from typing import IO

_TAKEN = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}


class OnlyOne:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: IO[bytes] | None = None

    def take(self) -> bool:
        """Take the lock, or say that another copy has it."""
        if self._file is not None:
            return True
        file = self._path.open("ab")
        try:
            if sys.platform == "win32":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in _TAKEN:
                file.close()
                return False
            # A disk without locks (some network drives): as before there was a lock.
        self._file = file
        return True
