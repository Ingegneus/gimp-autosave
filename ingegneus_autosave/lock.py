"""Cross-platform advisory file lock.

The running daemon holds the lock of its session for its whole lifetime. The
OS releases it when the process dies, however it dies, so "lock is free" means
"that GIMP session is over" -- which is how crashed sessions are detected.
"""

from __future__ import annotations

import os
from pathlib import Path


class FileLock:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def acquire(self) -> bool:
        """Try to take the lock without blocking. Returns True on success."""
        if self._fh is not None:
            return True
        fh = open(self.path, "a+b")  # noqa: SIM115 -- held open for the lock's lifetime
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                # flock (not lockf): conflicts between descriptors of the same
                # process too, which keeps behaviour identical in tests.
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            fh.close()


def is_locked(path: Path) -> bool:
    """True if another live process holds the lock at ``path``."""
    path = Path(path)
    if not path.exists():
        return False
    probe = FileLock(path)
    if probe.acquire():
        probe.release()
        return False
    return True
