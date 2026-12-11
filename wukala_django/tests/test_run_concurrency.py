"""Two runs must never execute the same run at once, and a Windows file lock
must not lose a write.

Both come from a real report off his Windows machine: two worker threads
called resume for the same run together, both entered the save, and the second
rename died with WinError 32 ("used by another process"), leaving the run
stuck. In this build the run's state lives in the database, so the state.json
collision cannot happen - but the same two-resume race could still start the
same run twice, and the temp-then-rename writes it does still make can hit the
same Windows lock.
"""
import json
import threading
import time
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

from wk_core.fsutil import replace_with_retry
from wk_runs import services
from wk_runs.models import Run


def _winerror_32() -> PermissionError:
    exc = PermissionError(32, "The process cannot access the file")
    exc.winerror = 32
    return exc


# -- one execution per run -------------------------------------------------


class _BlockingPipeline:
    """A pipeline whose resume() waits, so two callers overlap."""

    def __init__(self, gate: threading.Event):
        self.gate = gate
        self.started = threading.Event()

    def resume(self, run_id):
        self.started.set()
        self.gate.wait(timeout=5)

    def execute(self, run):
        self.gate.wait(timeout=5)


def test_a_second_resume_of_a_running_run_is_refused(db, monkeypatch):
    run = Run.objects.create(run_id="r1", idea="x", status="failed")
    gate = threading.Event()
    pipe = _BlockingPipeline(gate)
    monkeypatch.setattr(services, "make_pipeline", lambda provider="": pipe)

    services.start_run_background(resume_run_id=run.run_id)
    assert pipe.started.wait(timeout=5), "the first resume never started"
    with pytest.raises(services.RunBusy):
        services.start_run_background(resume_run_id=run.run_id)
    gate.set()
    # once it finishes the id is free again
    deadline = time.time() + 5
    while services.is_running(run.run_id) and time.time() < deadline:
        time.sleep(0.02)
    assert not services.is_running(run.run_id)


def test_two_different_runs_still_run_in_parallel(db, monkeypatch):
    first = Run.objects.create(run_id="r1", idea="a", status="failed")
    second = Run.objects.create(run_id="r2", idea="b", status="failed")
    gate = threading.Event()
    pipe = _BlockingPipeline(gate)
    monkeypatch.setattr(services, "make_pipeline", lambda provider="": pipe)

    services.start_run_background(resume_run_id=first.run_id)
    services.start_run_background(resume_run_id=second.run_id)  # must not raise
    assert services.is_running(first.run_id) and services.is_running(second.run_id)
    gate.set()


# -- the Windows rename lock ----------------------------------------------


def test_replace_retries_a_windows_sharing_violation(tmp_path, monkeypatch):
    src = tmp_path / "a.tmp"
    dst = tmp_path / "a.json"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")
    real = Path.replace
    calls = {"n": 0}

    def flaky(self, target):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _winerror_32()
        return real(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    replace_with_retry(src, dst)
    assert calls["n"] == 3
    assert dst.read_text(encoding="utf-8") == "new"


def test_replace_gives_up_on_a_persistent_error(tmp_path, monkeypatch):
    src = tmp_path / "a.tmp"
    dst = tmp_path / "a.json"
    src.write_text("new", encoding="utf-8")

    def always(self, target):
        raise _winerror_32()

    monkeypatch.setattr(Path, "replace", always)
    with pytest.raises(PermissionError):
        replace_with_retry(src, dst, attempts=3, delay=0)


def test_replace_does_not_swallow_other_permission_errors(tmp_path, monkeypatch):
    src = tmp_path / "a.tmp"
    dst = tmp_path / "a.json"
    src.write_text("new", encoding="utf-8")
    calls = {"n": 0}

    def denied(self, target):
        calls["n"] += 1
        raise PermissionError(13, "Permission denied")  # no winerror: a real denial

    monkeypatch.setattr(Path, "replace", denied)
    with pytest.raises(PermissionError):
        replace_with_retry(src, dst)
    assert calls["n"] == 1  # not retried


def test_setting_the_webhook_survives_a_locked_rename(db, client, monkeypatch, settings, tmp_path):
    """The config write is temp-then-rename; one Windows lock must not lose it."""
    cfg = tmp_path / "wukala.config.json"
    cfg.write_text(json.dumps({}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg)
    boss = get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )
    client.force_login(boss)
    real = Path.replace
    calls = {"n": 0}

    def flaky(self, target):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _winerror_32()
        return real(self, target)

    monkeypatch.setattr(Path, "replace", flaky)
    resp = client.post(
        "/api/config",
        data=json.dumps({"notifications": {"webhook_url": "https://hooks.example.com/x"}}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert json.loads(cfg.read_text(encoding="utf-8"))["notifications"]["webhook_url"] == (
        "https://hooks.example.com/x"
    )
