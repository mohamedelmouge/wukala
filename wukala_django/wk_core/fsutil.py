"""File helpers for writes that must survive Windows' file locks.

Every sidecar file (the config, the audit report, the bench report) is written
to a `.tmp` beside it and renamed over the target, so a crash cannot leave a
half-written file. On Windows the rename can fail with WinError 32 ("the
process cannot access the file because it is being used by another process")
when another thread or an antivirus scanner still holds the target open for a
moment - POSIX does not do that, so the same code that is fine on Linux fails
on his machine.

`replace_with_retry` retries only that case, briefly. Everything else raises
exactly as before: a real permission problem must not be papered over.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

WINERROR_SHARING_VIOLATION = 32
WINERROR_LOCK_VIOLATION = 33


def _is_windows_lock(exc: PermissionError) -> bool:
    code = getattr(exc, "winerror", None)
    if code in (WINERROR_SHARING_VIOLATION, WINERROR_LOCK_VIOLATION):
        return True
    # Windows can raise a plain PermissionError without winerror from some
    # paths; only treat that as a lock when we are actually on Windows
    return os.name == "nt" and code is None


def replace_with_retry(src, dst, attempts: int = 6, delay: float = 0.05) -> None:
    """`Path(src).replace(dst)`, retrying a Windows sharing violation.

    Six attempts with a growing delay (50ms, 100ms, ... 300ms) is about a
    second in total - long enough for a scanner or a closing handle, short
    enough that a genuinely stuck file still fails the command.
    """
    src_path, dst_path = Path(src), Path(dst)
    for attempt in range(attempts):
        try:
            src_path.replace(dst_path)
            return
        except PermissionError as exc:
            if not _is_windows_lock(exc) or attempt == attempts - 1:
                raise
            time.sleep(delay * (attempt + 1))
