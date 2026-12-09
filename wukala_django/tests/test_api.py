"""The JSON API: same shapes as the original stdlib server's /api surface."""
import io
import zipfile

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Run, Stage


@pytest.fixture
def user(db):
    # the web app is staff-only (wk_web.middleware.AccessMiddleware)
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


def _run(tmp_path, user, run_id="r1", idea="تطبيق كافيه", status="done"):
    run_dir = tmp_path / "runs" / run_id
    (run_dir / "deliverable").mkdir(parents=True)
    run = Run.objects.create(
        run_id=run_id,
        idea=idea,
        status=status,
        owner=user,
        run_dir=str(run_dir),
        client_name="كافيه النور",
    )
    Stage.objects.create(
        run=run, key="research", role="researcher", status="done",
        artifact="01-research.md", summary="ملخص البحث",
        tokens_prompt=10, tokens_completion=5,
    )
    (run_dir / "01-research.md").write_text("بحث", encoding="utf-8")
    (run_dir / "00-activity.log").write_text("بدأت\n", encoding="utf-8")
    (run_dir / "deliverable" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    return run


def test_anonymous_gets_401(client, db):
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/digest").status_code == 401


def test_runs_list_shape_and_filters(client_logged, tmp_path, user):
    _run(tmp_path, user, "r1", "تطبيق كافيه")
    _run(tmp_path, user, "r2", "متجر ملابس", status="failed")
    data = client_logged.get("/api/runs").json()
    assert [r["id"] for r in data["runs"]] == ["r2", "r1"] or len(data["runs"]) == 2
    first = data["runs"][0]
    for key in ("id", "idea", "status", "created_at", "stages_done", "stages_total",
                "client_name", "note", "stack", "tokens", "duration", "pinned", "archived"):
        assert key in first
    assert client_logged.get("/api/runs?status=failed").json()["runs"][0]["id"] == "r2"
    assert [r["id"] for r in client_logged.get("/api/runs?q=كافيه").json()["runs"]] == ["r1"]


def test_runs_are_scoped_to_their_owner(client_logged, tmp_path, user, db):
    other = get_user_model().objects.create_user("sam", password="x")
    _run(tmp_path, other, "r9", "بتاع حد تاني")
    assert client_logged.get("/api/runs").json()["runs"] == []
    assert client_logged.get("/api/runs/r9").status_code == 404


def test_run_detail_has_stages_deliverable_and_report(client_logged, tmp_path, user):
    run = _run(tmp_path, user)
    (run.dir / "09-client-report-ar.md").write_text("تقرير", encoding="utf-8")
    data = client_logged.get("/api/runs/r1").json()
    assert data["id"] == "r1"
    assert len(data["stages"]) == 9
    research = next(s for s in data["stages"] if s["key"] == "research")
    assert research["status"] == "done" and research["tokens_prompt"] == 10
    assert data["deliverable"] == ["main.py"]
    assert data["report"] is True


def test_file_endpoint_reads_and_guards(client_logged, tmp_path, user):
    _run(tmp_path, user)
    ok = client_logged.get("/api/runs/r1/file?p=01-research.md").json()
    assert ok["content"] == "بحث"
    assert client_logged.get("/api/runs/r1/file?p=../secret.txt").status_code == 404
    assert client_logged.get("/api/runs/r1/file").status_code == 404
    (tmp_path / "runs" / "r1" / "blob.bin").write_bytes(b"\xff\xfe\x00")
    binary = client_logged.get("/api/runs/r1/file?p=blob.bin").json()
    assert "ثنائي" in binary["content"]


def test_log_endpoint(client_logged, tmp_path, user):
    _run(tmp_path, user)
    assert "بدأت" in client_logged.get("/api/runs/r1/log").json()["log"]


def test_export_zip_skips_symlinks(client_logged, tmp_path, user):
    run = _run(tmp_path, user)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET", encoding="utf-8")
    (run.dir / "deliverable" / "leak.txt").symlink_to(secret)
    resp = client_logged.get("/api/runs/r1/export")
    assert resp.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
    assert any(n.endswith("01-research.md") for n in names)
    assert not any("leak" in n for n in names)
    assert not any("secret" in n for n in names)


def test_download_zip_is_the_deliverable_only(client_logged, tmp_path, user):
    _run(tmp_path, user)
    resp = client_logged.get("/api/runs/r1/download")
    names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
    assert names == ["deliverable/main.py"]


def test_cancel_endpoint_guards(client_logged, tmp_path, user):
    assert client_logged.post("/api/runs/nope/cancel").status_code == 404
    _run(tmp_path, user, "done-run", status="done")
    assert client_logged.post("/api/runs/done-run/cancel").status_code == 409
    run = _run(tmp_path, user, "live-run", status="running")
    resp = client_logged.post("/api/runs/live-run/cancel")
    assert resp.status_code == 200 and resp.json()["canceled"] is True
    assert (run.dir / "CANCEL").exists()


def test_digest_endpoint(client, tmp_path, db):
    # /api/digest is superuser-only, like the aggregate pages
    boss = get_user_model().objects.create_user("boss", password="x", is_staff=True, is_superuser=True)
    _run(tmp_path, boss)
    client.force_login(boss)
    data = client.get("/api/digest?days=7").json()
    assert data["days"] == 7
    assert "تقرير وكالة" in data["markdown"]
    assert "تطبيق كافيه" in data["markdown"]
    assert client.get("/api/digest?days=0").status_code == 400
