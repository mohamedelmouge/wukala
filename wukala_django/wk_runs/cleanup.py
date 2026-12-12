"""Cleanup: delete old failed/canceled runs.

Ported from `wukala/cleanup.py`. Dry-run by default: `find_stale_runs` only
lists what would go, `delete_runs` removes it. Running and done runs are never
touched, and a run whose age cannot be read is never listed - deleting it
would be a guess.
"""
from __future__ import annotations

import shutil
from datetime import timedelta

from django.utils import timezone

from .models import Run

DELETABLE_STATUSES = ("failed", "canceled")


def find_stale_runs(days: int = 30, statuses=DELETABLE_STATUSES, now=None) -> list[dict]:
    """Runs matching `statuses` created more than `days` ago."""
    if days < 1:
        raise ValueError("days must be >= 1")
    now = now or timezone.now()
    cutoff = now - timedelta(days=days)
    stale = []
    for run in Run.objects.filter(status__in=statuses, created_at__lt=cutoff):
        if run.created_at is None:
            continue
        stale.append(
            {
                "id": run.run_id,
                "status": run.status,
                "idea": str(run.idea or ""),
                "created_at": run.created_at.timestamp(),
                "dir": run.dir,
            }
        )
    return stale


def delete_runs(run_ids) -> int:
    """Remove the run folders and their rows. Returns how many went."""
    removed = 0
    for run_id in run_ids:
        run = Run.objects.filter(run_id=run_id).first()
        if run is None:
            continue
        if run.status not in DELETABLE_STATUSES:
            continue  # never delete running/done through cleanup
        run_dir = run.dir
        if run_dir.exists():
            from wk_core.fsutil import rmtree_retry

            try:
                rmtree_retry(run_dir)
            except OSError:
                # one locked folder (a file open in an editor on Windows) must
                # not abort the whole cleanup, and a row whose folder is still
                # there is not deleted either
                continue
        run.delete()  # stages, artifacts and events go with it
        removed += 1
    return removed
