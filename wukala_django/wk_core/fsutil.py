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

import hashlib
import os
import shutil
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


def rmtree_retry(path, attempts: int = 6, delay: float = 0.05, ignore_errors: bool = False) -> bool:
    """`shutil.rmtree` that survives Windows' read-only files and held handles.

    A folder can hold a file with the read-only attribute (something unzipped,
    a git checkout, an editor's backup) or a handle that closes a moment
    later. On Windows both come back as PermissionError and the whole delete
    fails - a run that cannot be removed is a run that stays in the list
    forever. Clearing the attribute and retrying briefly fixes the common
    case; anything else raises exactly as before unless ignore_errors is set.
    """
    target = Path(path)
    for attempt in range(attempts):
        try:
            shutil.rmtree(target)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt == attempts - 1:
                if ignore_errors:
                    return False
                raise
            _clear_readonly(target)
            time.sleep(delay * (attempt + 1))
    return False


def _clear_readonly(root: Path) -> None:
    """Make a tree writable so it can be deleted. Best effort, never raises."""
    candidates = [root]
    try:
        candidates.extend(root.rglob("*"))
    except OSError:
        pass
    for item in candidates:
        try:
            mode = 0o700 if item.is_dir() else 0o600
            item.chmod(mode)
        except OSError:
            pass


# Names Windows refuses whatever the extension: a model that writes "aux.py"
# would otherwise lose that file silently on his machine.
WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_ILLEGAL = '<>:"|?*'


def safe_rel_path(rel: str) -> str:
    """A generated relative path that Windows will actually accept.

    Drops control characters and the characters Windows forbids, strips the
    trailing dots and spaces Windows silently removes, and gives a reserved
    device name a suffix. Normal paths come back unchanged, so a Linux run
    writes exactly what it wrote before.
    """
    parts: list[str] = []
    for raw in str(rel).replace("\\", "/").split("/"):
        if raw in ("", ".", ".."):
            continue
        cleaned = "".join(ch for ch in raw if ch not in _ILLEGAL and ord(ch) >= 32)
        cleaned = cleaned.rstrip(" .")
        if not cleaned:
            continue
        stem, dot, ext = cleaned.partition(".")
        if stem.lower() in WINDOWS_RESERVED:
            cleaned = f"{stem}_{dot}{ext}"
        parts.append(cleaned)
    return "/".join(parts)


# Windows refuses a path longer than 260 characters unless long-path support
# is switched on machine-wide, which is not something a tool may assume. The
# runs folder already sits deep inside his home directory, so a model that
# emits "src/features/auth/components/login_form.py" can pass the limit.
WINDOWS_MAX_PATH = 240  # room left for the drive, separators and the folder


def _shorten(segment: str, keep: int = 24) -> str:
    """`name` -> `name-ab12cd34.ext`: recognisable, unique, still a file."""
    stem, dot, ext = segment.rpartition(".")
    if not dot:
        stem, ext = segment, ""
    digest = hashlib.sha1(segment.encode("utf-8")).hexdigest()[:8]
    head = stem[:keep].rstrip(" .") or "file"
    return f"{head}-{digest}" + (f".{ext}" if ext else "")


def fit_windows_path(base, rel: str, limit: int = WINDOWS_MAX_PATH, windows: bool | None = None) -> str:
    """`rel`, shortened only if `base/rel` would be too long for Windows.

    Shortening walks from the deepest segment upwards, once each, keeping a
    short hash so two long names never collide. On POSIX, and for any path
    that fits, the input comes back untouched.
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return rel
    root = str(base).rstrip("/\\")
    parts = [p for p in str(rel).split("/") if p]
    if not parts:
        return rel
    too_long = lambda: len(root + os.sep + os.sep.join(parts)) > limit
    index = len(parts) - 1
    while too_long() and index >= 0:
        keep = 24 if index == len(parts) - 1 else 16
        parts[index] = _shorten(parts[index], keep=keep)
        index -= 1
    if too_long():
        # even every segment shortened: keep only the file name and its hash
        parts = [_shorten(parts[-1], keep=8)]
    return "/".join(parts)
