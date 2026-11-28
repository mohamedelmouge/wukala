"""M85 (Django port, milestone 1): real project settings + a database
mirror of the run JSON files (runs stay file-canonical), browsable in
the Django admin and queryable with the ORM.

This module sorts before the other Django test files alphabetically, so
it picks the test database; if another test configured Django first, it
simply migrates whatever database is active.
"""
import os

from django.conf import settings as dj_settings

if not dj_settings.configured:
    import tempfile

    os.environ.setdefault(
        "WUKALA_DJ_DB",
        os.path.join(tempfile.mkdtemp(prefix="wk-djdb-"), "test.sqlite3"),
    )
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "wukala.dj.settings")

import django

django.setup()

from django.core.management import call_command  # noqa: E402

call_command("migrate", verbosity=0)

from wukala.dj.runsdb.models import Artifact, Run, Stage  # noqa: E402
from wukala.dj.runsdb.sync import sync_all, sync_run  # noqa: E402
from wukala.state import RunState, StageRecord  # noqa: E402


def _make_run(tmp_path, run_id_suffix="abc123"):
    state = RunState.new("تطبيق مصاريف", runs_root=tmp_path / "runs")
    state.run_id = state.run_id + run_id_suffix
    state.status = "done"
    state.stack = "django"
    state.stages["build"] = StageRecord(
        stage="build",
        role="dev",
        model="mock",
        status="done",
        artifact="05-build.md",
        summary="built",
        attempts=1,
        started_at=state.created_at,
        finished_at=state.created_at + 1,
        tokens_prompt=10,
        tokens_completion=20,
        validation_retries=2,
    )
    state.dir.mkdir(parents=True)
    (state.dir / "05-build.md").write_text("# build\n", encoding="utf-8")
    state.save()
    return state


def test_settings_are_a_real_project():
    assert "django.contrib.admin" in dj_settings.INSTALLED_APPS
    assert "wukala.dj.runsdb" in dj_settings.INSTALLED_APPS
    assert dj_settings.MIDDLEWARE[0].endswith("SecurityMiddleware")
    assert dj_settings.DEBUG is False
    assert dj_settings.DATABASES["default"]["ENGINE"].endswith("sqlite3")


def test_sync_run_mirrors_state(tmp_path):
    state = _make_run(tmp_path, "m1")
    run = sync_run(state)
    assert run.run_id == state.run_id
    assert run.status == "done" and run.stack == "django"
    stage = run.stages.get(stage="build")
    assert stage.validation_retries == 2
    assert stage.tokens_completion == 20
    assert run.artifacts.get(name="05-build.md").size > 0


def test_sync_is_idempotent(tmp_path):
    state = _make_run(tmp_path, "m2")
    sync_run(state)
    state.status = "failed"  # files changed; mirror follows them
    state.save()
    sync_run(state)
    assert Run.objects.filter(run_id=state.run_id).count() == 1
    assert Run.objects.get(run_id=state.run_id).status == "failed"
    assert Stage.objects.filter(run__run_id=state.run_id).count() == 1


def test_sync_all_scans_the_runs_root(tmp_path):
    _make_run(tmp_path, "m3a")
    _make_run(tmp_path, "m3b")
    before = Run.objects.count()
    assert sync_all(tmp_path / "runs") == 2
    assert Run.objects.count() == before + 2
    assert sync_all(tmp_path / "missing") == 0


def test_admin_is_registered():
    from django.contrib import admin

    assert Run in admin.site._registry
    inlines = admin.site._registry[Run].inlines
    assert any(i.model is Stage for i in inlines)
    assert any(i.model is Artifact for i in inlines)


def test_run_detail_keeps_the_mirror_warm(tmp_path, monkeypatch):
    from wukala.dj.context import set_context
    from wukala.dj import views_runs
    from wukala.config import load_config

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    set_context(config=cfg, provider="mock", runs_root=tmp_path / "runs")
    state = _make_run(tmp_path, "m4")
    Run.objects.filter(run_id=state.run_id).delete()

    class Req:
        method = "GET"
        body = b""

    resp = views_runs.run_detail(Req(), state.run_id)
    assert resp.status_code == 200
    assert Run.objects.filter(run_id=state.run_id).exists()
