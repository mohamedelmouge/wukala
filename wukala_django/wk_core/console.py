"""Make console output safe for Arabic and emoji on any code page.

A Windows console defaults to a legacy code page (cp1256 in Egypt, cp437
elsewhere). Printing a line like "التشغيلة خلصت بنجاح 🎉" to it raises
UnicodeEncodeError and takes the whole command down after the work has
already succeeded - the worst possible moment to lose the run.

Nothing about the content changes here: only the error policy, so a
character the console cannot draw becomes "?" instead of a traceback. Streams
that cannot be reconfigured (StringIO in tests, a pipe wrapper, a captured
stream) are left alone, and a stream already on UTF-8 is left alone too.
"""
from __future__ import annotations

import sys


def harden(stream):
    """Set errors="replace" on a text stream. Returns the same stream."""
    if stream is None:
        return stream
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return stream
    encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
    if encoding in ("utf8", "utf8sig"):
        return stream
    try:
        reconfigure(errors="replace")
    except (ValueError, OSError):
        # a closed or detached stream, or one that refuses reconfiguration
        pass
    return stream


def harden_streams(streams=None) -> None:
    """Harden stdout and stderr (or the streams given)."""
    targets = streams if streams is not None else (sys.stdout, sys.stderr)
    for stream in targets:
        harden(stream)
