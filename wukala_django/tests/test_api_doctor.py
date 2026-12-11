"""Doctor, onboarding, the read-only config view, and the `wukala` entry point."""
import json

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Client, QueueItem, Run, Schedule


@pytest.fixture
def boss(db):
    return get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def boss_client(client, boss):
    client.force_login(boss)
    return client


@pytest.fixture
def demo(settings):
    """Mock provider: no network, the way a fresh install runs."""
    settings.WUKALA_PROVIDER = "mock"
    return settings


def _queue(n=1, status="queued"):
    for i in range(n):
        QueueItem.objects.create(idea=f"فكرة {i}", status=status)


def test_doctor_shape_and_counts(boss_client, db):
    _queue(2)
    _queue(1, status="running")
    Schedule.objects.create(idea="كل يوم", next_fire="2026-12-11T00:00:00Z", enabled=True)
    Schedule.objects.create(idea="اتلغت", next_fire="2026-12-11T00:00:00Z", enabled=False)
    data = boss_client.get("/api/doctor").json()
    for key in ("provider", "endpoint", "reachable", "models_count", "runs_dir",
                "runs_dir_writable", "disk_free_mb", "queued", "schedules_active"):
        assert key in data
    assert data["queued"] == 2  # the running one does not count
    assert data["schedules_active"] == 1
    assert data["runs_dir_writable"] is True
    assert data["disk_free_mb"] > 0
    assert data["runs_dir"]


def test_doctor_reports_an_unreachable_server(boss_client, db, settings, monkeypatch):
    settings.WUKALA_PROVIDER = "openai"
    monkeypatch.setattr(
        "wk_web.api.OpenAICompatibleClient.list_models",
        lambda self: (_ for _ in ()).throw(RuntimeError("no server")),
    )
    data = boss_client.get("/api/doctor").json()
    assert data["reachable"] is False
    assert data["models_count"] == 0
    assert data["provider"] == "openai" and data["endpoint"]


def test_doctor_and_config_are_superuser_only(client, db):
    staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/api/doctor").status_code == 403
    assert client.get("/api/config").status_code == 403


def test_onboarding_is_staff_only(client, db):
    assert client.get("/api/onboarding").status_code == 401


def test_onboarding_demo_steps(boss_client, db, demo):
    data = boss_client.get("/api/onboarding").json()
    assert data["demo"] is True
    assert data["total"] == 6
    assert [s["key"] for s in data["steps"]] == [
        "config", "endpoint", "model", "first_run", "first_done", "first_client"
    ]
    by_key = {s["key"]: s for s in data["steps"]}
    assert by_key["endpoint"]["done"] is True
    assert by_key["model"]["done"] is True
    assert by_key["first_run"]["done"] is False
    assert data["done_count"] == sum(1 for s in data["steps"] if s["done"])
    assert data["all_done"] is (data["done_count"] == 6)


def test_onboarding_reflects_real_progress(boss_client, db, demo, tmp_path):
    Run.objects.create(run_id="r1", idea="تطبيق", status="done")
    Client.objects.create(name="كافيه النور")
    data = boss_client.get("/api/onboarding").json()
    by_key = {s["key"]: s for s in data["steps"]}
    assert by_key["first_run"]["done"] is True
    assert by_key["first_done"]["done"] is True
    assert by_key["first_client"]["done"] is True


def test_onboarding_with_no_config_file_and_no_server(boss_client, db, settings, tmp_path, monkeypatch):
    settings.WUKALA_PROVIDER = "openai"
    settings.WUKALA_CONFIG = str(tmp_path / "missing.json")
    monkeypatch.setattr(
        "wk_web.api.OpenAICompatibleClient.list_models",
        lambda self: (_ for _ in ()).throw(RuntimeError("no server")),
    )
    data = boss_client.get("/api/onboarding").json()
    by_key = {s["key"]: s for s in data["steps"]}
    assert data["demo"] is False
    assert by_key["config"]["done"] is False
    assert by_key["endpoint"]["done"] is False
    assert by_key["model"]["done"] is False
    assert "الاتصال" in by_key["model"]["hint"]
    assert "Ollama" in by_key["endpoint"]["hint"]


def test_config_view_shape_and_read_only(boss_client, db, demo):
    data = boss_client.get("/api/config").json()
    # notifications joined the payload with the webhook port, and since batch
    # 39 that one block is writable; everything else is reported, never set
    assert set(data) == {
        "models", "roles", "endpoint", "pipeline_readonly", "notifications",
        "config_changes", "path",
    }
    assert set(data["pipeline_readonly"]) == {"run_tests", "test_runner", "dev_count"}
    assert data["endpoint"]["base_url"]
    # a web form must never be able to change how code gets executed
    resp = boss_client.post(
        "/api/config",
        data=json.dumps({"pipeline": {"run_tests": True}}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "notifications" in resp.json()["error"]


# -- the `wukala` entry point in front of the management commands ----------


def test_wukala_list_matches_the_runs_command(capsys):
    from io import StringIO

    from django.core.management import call_command

    direct = StringIO()
    call_command("wukala_runs", stdout=direct)
    via = StringIO()
    call_command("wukala", "list", stdout=via)
    assert via.getvalue() == direct.getvalue()


def test_wukala_show_forwards_to_show(db):
    from io import StringIO

    from django.core.management import call_command
    from django.core.management.base import CommandError

    run = Run.objects.create(run_id="20261210-111111-aaaaaa", idea="تطبيق", status="done")
    out = StringIO()
    call_command("wukala", "show", run.run_id, stdout=out)
    assert run.run_id in out.getvalue()
    with pytest.raises(CommandError):
        call_command("wukala", "show", "missing", stdout=StringIO())


def test_wukala_unknown_command():
    from io import StringIO

    from django.core.management import call_command
    from django.core.management.base import CommandError

    with pytest.raises(CommandError) as unknown:
        call_command("wukala", "nonsense", stdout=StringIO())
    assert "مش معروف" in str(unknown.value)
    # every word the original CLI had is a real command now, so the NOT_YET
    # table is empty; what is left is the unknown-word path, which names what
    # does exist
    with pytest.raises(CommandError) as unknown_too:
        call_command("wukala", "not-a-command", stdout=StringIO())
    assert "المتاح" in str(unknown_too.value)


def test_wukala_without_a_command_lists_them():
    from io import StringIO

    from django.core.management import call_command

    out = StringIO()
    call_command("wukala", stdout=out)
    assert "run" in out.getvalue() and "doctor" in out.getvalue()
