"""Cleanup: dry-run listing and safe deletion of old failed/canceled runs."""

import json
import time
from pathlib import Path

import pytest

from wukala.cleanup import delete_runs, find_stale_runs
from wukala.state import RunState

NOW = time.time()
DAY = 86400


def _make_run(root: Path, run_id: str, status: str, age_days: float) -> RunState:
    state = RunState.new("تجربة", runs_root=root)
    state.run_id = run_id
    state.status = status
    state.created_at = NOW - age_days * DAY
    state.save()
    return state


def test_finds_only_old_failed_and_canceled(tmp_path):
    _make_run(tmp_path, "old-failed", "failed", 40)
    _make_run(tmp_path, "old-canceled", "canceled", 35)
    _make_run(tmp_path, "old-done", "done", 60)
    _make_run(tmp_path, "new-failed", "failed", 5)
    _make_run(tmp_path, "old-running", "running", 90)
    stale = {r["id"] for r in find_stale_runs(tmp_path, days=30, now=NOW)}
    assert stale == {"old-failed", "old-canceled"}


def test_days_validation(tmp_path):
    with pytest.raises(ValueError):
        find_stale_runs(tmp_path, days=0)


def test_delete_removes_dirs_and_sidecars(tmp_path):
    _make_run(tmp_path, "old-failed", "failed", 40)
    _make_run(tmp_path, "keep-done", "done", 60)
    _make_run(tmp_path, "keep-running", "running", 90)
    (tmp_path.parent / "wukala.pins.json").write_text(
        json.dumps(["old-failed", "keep-done"]), encoding="utf-8"
    )
    (tmp_path.parent / "wukala.archives.json").write_text(
        json.dumps(["old-failed"]), encoding="utf-8"
    )

    removed = delete_runs(tmp_path, ["old-failed", "keep-done", "keep-running", "ghost"])
    assert removed == 1
    assert not (tmp_path / "old-failed").exists()
    assert (tmp_path / "keep-done").exists()  # done is never cleanup-deleted
    assert (tmp_path / "keep-running").exists()
    pins = json.loads((tmp_path.parent / "wukala.pins.json").read_text())
    assert pins == ["keep-done"]
    archives = json.loads((tmp_path.parent / "wukala.archives.json").read_text())
    assert archives == []


def test_cli_cleanup_dry_run_then_yes(tmp_path, monkeypatch, capsys):
    _make_run(tmp_path / "runs", "old-failed", "failed", 40)
    _make_run(tmp_path / "runs", "new-failed", "failed", 2)
    monkeypatch.chdir(tmp_path)

    from wukala.cli import main

    assert main(["cleanup", "--days", "30"]) == 0
    out = capsys.readouterr().out
    assert "old-failed" in out
    assert "new-failed" not in out
    assert "would be deleted" in out
    assert (tmp_path / "runs" / "old-failed").exists()  # dry-run deletes nothing

    assert main(["cleanup", "--days", "30", "--yes"]) == 0
    assert "deleted 1 run(s)" in capsys.readouterr().out
    assert not (tmp_path / "runs" / "old-failed").exists()

    # nothing left
    assert main(["cleanup", "--days", "30", "--yes"]) == 0
    assert "no failed/canceled runs older than 30 days" in capsys.readouterr().out


def test_cleanup_skips_unreadable_state(tmp_path):
    # M140: one corrupt state.json (from before atomic saves, or a hand edit)
    # must not crash cleanup, and must never be deleted blindly.
    _make_run(tmp_path, "old-failed", "failed", 40)
    bad = tmp_path / "corrupt-run"
    bad.mkdir()
    (bad / "state.json").write_text('{"run_id": "corrupt-run", "stat', encoding="utf-8")

    stale = {r["id"] for r in find_stale_runs(tmp_path, days=30, now=NOW)}
    assert stale == {"old-failed"}
    assert delete_runs(tmp_path, ["corrupt-run"]) == 0
    assert bad.exists()  # unreadable is not proof of deletable
