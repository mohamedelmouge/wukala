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


def test_digest_skips_unreadable_state(tmp_path):
    # M143: a corrupt state.json must not crash the digest report.
    from wukala.digest import build_digest

    _make_run(tmp_path, "good", "done", 1)
    bad = tmp_path / "corrupt-run"
    bad.mkdir()
    (bad / "state.json").write_text('{"run_id": "corr', encoding="utf-8")
    md = build_digest(tmp_path, days=7, now=NOW)
    assert "إجمالي التشغيلات: 1" in md


def test_stats_and_list_skip_unreadable_state(tmp_path, monkeypatch, capsys):
    from wukala.cli import main
    from wukala.web import _aggregate_stats

    _make_run(tmp_path / "runs", "good", "done", 1)
    bad = tmp_path / "runs" / "corrupt-run"
    bad.mkdir()
    (bad / "state.json").write_text("{trunc", encoding="utf-8")
    assert _aggregate_stats(tmp_path / "runs")["total_runs"] == 1
    monkeypatch.chdir(tmp_path)
    assert main(["list"]) == 0
    assert main(["stats"]) == 0


def test_config_with_bom_loads_and_bad_json_is_a_clear_error(tmp_path, capsys):
    # M147: Notepad's BOM must load; a typo is a plain Arabic message, not a traceback.
    from wukala.cli import main
    from wukala.config import ConfigError, load_config

    ok = tmp_path / "bom.json"
    ok.write_bytes(b"\xef\xbb\xbf" + '{"models": {"default": "m1"}}'.encode())
    assert load_config(ok).raw["models"]["default"] == "m1"

    bad = tmp_path / "bad.json"
    bad.write_text('{"models": {"default": "x",}}', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)
    assert main(["--config", str(bad), "doctor"]) == 2
    err = capsys.readouterr().err
    assert "سطر 1" in err and "Traceback" not in err

    lst = tmp_path / "list.json"
    lst.write_text("[1]", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(lst)


def test_config_accessors_tolerate_hand_edited_bad_values(tmp_path):
    # M148: a typo in a number or a null section must not crash a run halfway.
    from wukala.config import load_config

    f = tmp_path / "c.json"
    f.write_text(
        '{"pipeline": {"max_retries": "abc", "request_timeout": "x"},'
        ' "roles": {"dev": null, "qa": {"temperature": "hot"}}, "models": null}',
        encoding="utf-8",
    )
    c = load_config(f)
    assert c.max_retries == 2
    assert c.request_timeout is None
    assert c.temperature_for("qa") == 0.2
    assert c.temperature_for("dev") == 0.2
    assert c.model_for("dev") == "qwen2.5-coder:1.5b"
    assert c.fallbacks_for("dev") == []


def test_int_settings_tolerate_bad_values(tmp_path):
    # M149: dev_count / test_timeout typed as text or null fall back, never crash.
    from wukala.config import Config, int_setting
    from wukala.pipeline import Pipeline
    from wukala.llm import MockLLM

    assert int_setting({"a": "x"}, "a", 5) == 5
    assert int_setting({"a": None}, "a", 5) == 5
    assert int_setting({"a": 0}, "a", 5, minimum=1) == 1
    assert int_setting({"a": "7"}, "a", 5) == 7
    cfg = Config()
    cfg.raw["pipeline"]["dev_count"] = "two"
    p = Pipeline(cfg, MockLLM(lambda *a, **k: "x"), tmp_path / "runs")
    assert p._dev_count() == 1


def test_stale_listing_skips_a_run_without_a_readable_date(tmp_path):
    # M159: a null created_at raised TypeError and killed the whole listing
    _make_run(tmp_path, "old-failed", "failed", 40)
    bad = _make_run(tmp_path, "no-date", "failed", 40)
    state_file = bad.dir / "state.json"
    data = json.loads(state_file.read_text(encoding="utf-8"))
    data["created_at"] = None
    state_file.write_text(json.dumps(data), encoding="utf-8")
    assert [r["id"] for r in find_stale_runs(tmp_path, days=30, now=NOW)] == [
        "old-failed"
    ]


def test_delete_skips_an_undeletable_run_and_still_cleans_pins(tmp_path):
    # M159: one locked folder (a file open in an editor on Windows) used to
    # abort the whole cleanup with a traceback, before the pins/archives
    # entries were fixed up
    import os

    locked = _make_run(tmp_path, "locked", "failed", 40)
    removable = _make_run(tmp_path, "removable", "failed", 40)
    pins = tmp_path.parent / "wukala.pins.json"
    pins.write_text(json.dumps(["locked", "removable"]), encoding="utf-8")
    blocked = locked.dir / "deliverable"
    blocked.mkdir()
    (blocked / "x.txt").write_text("1", encoding="utf-8")
    os.chmod(blocked, 0o500)
    try:
        assert delete_runs(tmp_path, ["locked", "removable"]) == 1
    finally:
        os.chmod(blocked, 0o700)
    assert locked.dir.exists()
    assert not removable.dir.exists()
    assert json.loads(pins.read_text(encoding="utf-8")) == ["locked"]

