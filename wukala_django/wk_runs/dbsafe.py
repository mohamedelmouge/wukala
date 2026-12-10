"""Writes that survive sqlite's "database is locked".

One company runs in one process, but a run finishes in its own thread and the
next one starts from that same thread's callback, so for an instant two
threads write the run rows. On sqlite a writer that loses that race gets
`OperationalError: database is locked` instead of waiting, and the stage or the
status update it was making is simply lost - which showed up as a run marked
failed for no reason the model caused.

`write()` retries exactly that error, for a bounded time, and lets every other
database error through untouched: a real constraint violation must still fail.
"""
from __future__ import annotations

import time

from django.db import OperationalError

LOCKED_MARKERS = ("database is locked", "database table is locked", "database is busy")


def is_lock_error(exc: Exception) -> bool:
    return any(marker in str(exc).lower() for marker in LOCKED_MARKERS)


def write(call, attempts: int = 40, base_delay: float = 0.02, max_delay: float = 0.5):
    """Call a write, waiting out a locked database. Returns what `call` returns."""
    for attempt in range(attempts):
        try:
            return call()
        except OperationalError as exc:
            if not is_lock_error(exc) or attempt == attempts - 1:
                raise
            time.sleep(min(base_delay * (attempt + 1), max_delay))
    return None
