"""Search across run artifacts: find where something was said or built.

Ported from `wukala/search.py`. Reads only files already on disk - no LLM
calls, instant and free. Runs come from the database, newest first.

Skipped: the metadata files, snapshots/ (old build attempts duplicate the
deliverable), and binary or oversized files.
"""
from __future__ import annotations

from pathlib import Path

SKIP_NAMES = {"state.json"}
SKIP_DIRS = {"snapshots"}
MAX_FILE_BYTES = 512 * 1024
SNIPPET_LEN = 200


def _iter_text_files(run_dir: Path):
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(run_dir)
        if path.name in SKIP_NAMES or any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        yield str(rel), raw.decode("utf-8", errors="replace")


def search_artifacts(
    query: str, limit: int = 50, include_archived: bool = False
) -> list[dict]:
    """Case-insensitive substring search over every run's text artifacts.

    Returns matches newest-run-first: [{run_id, file, line_no, snippet}].
    Archived runs are hidden unless asked for, as in the original - a run he
    put away should not turn up in a search.
    """
    from .models import Run

    query = (query or "").strip()
    if not query:
        raise ValueError("query must not be empty")
    if limit < 1:
        raise ValueError("limit must be >= 1")
    needle = query.lower()

    matches: list[dict] = []
    runs = Run.objects.all() if include_archived else Run.objects.filter(archived=False)
    for run in runs:
        for rel, text in _iter_text_files(run.dir):
            for line_no, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    snippet = line.strip()
                    if len(snippet) > SNIPPET_LEN:
                        at = snippet.lower().find(needle)
                        start = max(0, at - SNIPPET_LEN // 2)
                        snippet = ("…" if start else "") + snippet[
                            start : start + SNIPPET_LEN
                        ]
                    matches.append(
                        {
                            "run_id": run.run_id,
                            "file": rel,
                            "line_no": line_no,
                            "snippet": snippet,
                        }
                    )
                    if len(matches) >= limit:
                        return matches
    return matches
