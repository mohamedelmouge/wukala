"""One-way sync: run JSON files -> database mirror (M85).

The runs/ folder is canonical; this module is the only writer into the
mirror. Upserts make it idempotent - safe to call after every run or
from the syncruns management command.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from ...state import RunState


def _ts(value):
    if value is None:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc)


def sync_run(state: RunState):
    """Upsert one run (its stages and artifact list) into the mirror."""
    from .models import Artifact, Run, Stage

    run, _ = Run.objects.update_or_create(
        run_id=state.run_id,
        defaults={
            "idea": state.idea,
            "status": state.status,
            "stack": state.stack,
            "client_name": state.client_name,
            "run_dir": str(state.dir),
            "created_at": _ts(state.created_at),
        },
    )
    for name, rec in state.stages.items():
        Stage.objects.update_or_create(
            run=run,
            stage=name,
            defaults={
                "role": rec.role,
                "model": rec.model,
                "status": rec.status,
                "attempts": rec.attempts,
                "validation_retries": rec.validation_retries,
                "summary": rec.summary,
                "tokens_prompt": rec.tokens_prompt,
                "tokens_completion": rec.tokens_completion,
                "started_at": _ts(rec.started_at),
                "finished_at": _ts(rec.finished_at),
            },
        )
    run.artifacts.all().delete()
    run_dir = Path(state.dir)
    Artifact.objects.bulk_create(
        [
            Artifact(run=run, name=f.name, path=str(f), size=f.stat().st_size)
            for f in sorted(run_dir.glob("*.md"))
        ]
    )
    return run


def sync_all(runs_root) -> int:
    """Sync every run under runs_root. Returns the number synced."""
    root = Path(runs_root)
    if not root.is_dir():
        return 0
    count = 0
    for run_dir in sorted(root.iterdir()):
        if (run_dir / "state.json").exists():
            sync_run(RunState.load(run_dir))
            count += 1
    return count
