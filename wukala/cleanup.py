"""Cleanup: delete old failed/canceled runs.

Dry-run by default: `find_stale_runs` only lists what would go.
`delete_runs` removes them and drops their pins/archives entries.
Running and done runs are never touched.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .state import RunState, list_runs

DELETABLE_STATUSES = ("failed", "canceled")


def find_stale_runs(
    runs_root: Path,
    days: int = 30,
    statuses: tuple = DELETABLE_STATUSES,
    now: float | None = None,
) -> list[dict]:
    """Runs matching `statuses` created more than `days` ago."""
    if days < 1:
        raise ValueError("days must be >= 1")
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    stale = []
    for run_id in list_runs(runs_root):
        try:
            state = RunState.load(runs_root / run_id)
        except (OSError, ValueError, TypeError):
            # M140: an unreadable state (e.g. corrupted before atomic saves)
            # must not crash the whole cleanup, and a run we cannot read is
            # never a run we can prove deletable.
            continue
        if state.status not in statuses:
            continue
        # M159: a null or wrong-typed created_at used to raise TypeError and
        # kill the whole listing. A run whose age we cannot read is never
        # listed as stale (deleting it would be a guess).
        try:
            created_at = float(state.created_at)
        except (TypeError, ValueError):
            continue
        if created_at >= cutoff:
            continue
        stale.append(
            {
                "id": run_id,
                "status": state.status,
                "idea": str(state.idea or ""),
                "created_at": created_at,
            }
        )
    return stale


def _sidecar_list(path: Path) -> list:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def delete_runs(runs_root: Path, run_ids: list[str]) -> int:
    """Remove run folders and their pins/archives entries. Returns count."""
    removed_ids = []
    for run_id in run_ids:
        run_dir = runs_root / run_id
        state_file = run_dir / "state.json"
        if not state_file.exists():
            continue
        try:
            state = RunState.load(run_dir)
        except (OSError, ValueError, TypeError):
            continue  # M140: unreadable state - never guess deletability
        if state.status not in DELETABLE_STATUSES:
            continue  # never delete running/done via cleanup
        try:
            shutil.rmtree(run_dir)
        except OSError:
            # M159: one locked or undeletable folder (a file open in an
            # editor on Windows) used to abort the whole cleanup with a
            # traceback, before the pins/archives entries were fixed up.
            # Skip it and keep going.
            continue
        removed_ids.append(run_id)
    if removed_ids:
        gone = set(removed_ids)
        for name in ("wukala.pins.json", "wukala.archives.json"):
            path = runs_root.parent / name
            entries = _sidecar_list(path)
            kept = [e for e in entries if e not in gone]
            if len(kept) != len(entries):
                # M159: write-then-rename, like every other sidecar (M142),
                # so a crash here cannot leave a truncated pins file
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
                tmp.replace(path)
    return len(removed_ids)
