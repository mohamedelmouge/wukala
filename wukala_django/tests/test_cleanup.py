"""Cleanup, Arabic dates, and the export buttons on a run's page."""
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from datetime import timedelta

from wk_runs.cleanup import delete_runs, find_stale_runs
from wk_runs.models import Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def boss(db):
    return get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def logged(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def boss_logged(client, boss):
    client.force_login(boss)
    return client


def _run(tmp_path, run_id, status="failed", age_days=40, with_dir=True, owner=None):
    run_dir = tmp_path / "runs" / run_id
    if with_dir:
        (run_dir / "deliverable").mkdir(parents=True)
        (run_dir / "deliverable" / "main.py").write_text("print(1)\n", encoding="utf-8")
        (run_dir / "01-research.md").write_text("بحث", encoding="utf-8")
    run = Run.objects.create(
        run_id=run_id, idea=f"فكرة {run_id}", status=status, run_dir=str(run_dir), owner=owner
    )
    Run.objects.filter(pk=run.pk).update(created_at=timezone.now() - timedelta(days=age_days))
    run.refresh_from_db()
    return run


def test_find_stale_only_old_failed_and_canceled(tmp_path, db):
    _run(tmp_path, "old-failed", "failed", 40)
    _run(tmp_path, "old-canceled", "canceled", 40)
    _run(tmp_path, "old-done", "done", 40)
    _run(tmp_path, "old-running", "running", 40)
    _run(tmp_path, "new-failed", "failed", 2)
    stale = find_stale_runs(days=30)
    assert sorted(row["id"] for row in stale) == ["old-canceled", "old-failed"]
    assert all(row["idea"] and row["created_at"] for row in stale)


def test_find_stale_rejects_a_bad_window(db):
    with pytest.raises(ValueError):
        find_stale_runs(days=0)


def test_delete_runs_removes_folder_and_row_only_for_deletable(tmp_path, db):
    doomed = _run(tmp_path, "doomed", "failed", 40)
    kept = _run(tmp_path, "kept", "done", 40)
    assert delete_runs(["doomed", "kept", "missing"]) == 1
    assert Run.objects.filter(run_id="doomed").exists() is False
    assert doomed.dir.exists() is False
    assert Run.objects.filter(run_id="kept").exists() is True
    assert kept.dir.exists() is True


def test_delete_runs_survives_a_missing_folder(tmp_path, db):
    run = _run(tmp_path, "gone", "failed", 40, with_dir=False)
    assert run.dir.exists() is False
    assert delete_runs(["gone"]) == 1  # the row goes; there was no folder
    assert Run.objects.count() == 0


def test_cleanup_command_is_dry_by_default(tmp_path, db, capsys):
    from io import StringIO

    from django.core.management import call_command

    _run(tmp_path, "doomed", "failed", 40)
    out = StringIO()
    call_command("wukala_cleanup", stdout=out)
    assert "doomed" in out.getvalue()
    assert "--yes" in out.getvalue()
    assert Run.objects.count() == 1

    out = StringIO()
    call_command("wukala_cleanup", "--yes", stdout=out)
    assert "1" in out.getvalue()
    assert Run.objects.count() == 0


def test_cleanup_command_with_nothing_to_do(db):
    from io import StringIO

    from django.core.management import call_command

    out = StringIO()
    call_command("wukala_cleanup", stdout=out)
    assert "مفيش" in out.getvalue()


def test_wukala_entry_point_forwards_cleanup(tmp_path, db):
    from io import StringIO

    from django.core.management import call_command

    _run(tmp_path, "doomed", "failed", 40)
    out = StringIO()
    call_command("wukala", "cleanup", stdout=out)
    assert "doomed" in out.getvalue()
    assert Run.objects.count() == 1  # still a dry run through the entry point


def test_cleanup_page_is_superuser_only(client, db):
    staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/app/cleanup/").status_code == 403


def test_cleanup_page_lists_then_deletes(tmp_path, db, boss_logged):
    _run(tmp_path, "doomed", "failed", 40)
    page = boss_logged.get("/app/cleanup/")
    assert page.status_code == 200
    body = page.content.decode()
    assert "doomed" in body and "امسحهم" in body
    assert Run.objects.count() == 1

    deleted = boss_logged.post("/app/cleanup/", {"days": "30"})
    assert deleted.status_code == 302
    assert Run.objects.count() == 0
    assert "مفيش حاجة تتنضف" in boss_logged.get("/app/cleanup/").content.decode()


def test_cleanup_page_respects_the_days_window(tmp_path, db, boss_logged):
    _run(tmp_path, "young", "failed", 3)
    assert "young" not in boss_logged.get("/app/cleanup/").content.decode()
    assert "young" in boss_logged.get("/app/cleanup/?days=1").content.decode()


def test_arabic_date_filter():
    from datetime import datetime

    from wk_web.templatetags.ar_dates import ar_date, ar_datetime

    moment = timezone.make_aware(datetime(2026, 12, 10, 15, 20))
    assert ar_date(moment) == "10 ديسمبر 2026"
    assert ar_datetime(moment) == "10 ديسمبر 2026 - 15:20"
    assert ar_date(None) == "" and ar_datetime(None) == ""


def test_pages_show_arabic_dates_not_iso(tmp_path, db, logged, user):
    _run(tmp_path, "r1", "failed", 3, owner=user)
    body = logged.get("/").content.decode()
    assert "ديسمبر" in body or "نوفمبر" in body
    assert "2026-" not in body


def test_run_detail_has_the_export_buttons(tmp_path, db, logged, user):
    run = _run(tmp_path, "r1", "done", 1, owner=user)
    body = logged.get(f"/app/runs/{run.run_id}/").content.decode()
    assert f"/api/runs/{run.run_id}/export" in body
    assert f"/api/runs/{run.run_id}/download" in body
    assert "تصدير كل التشغيلة" in body
