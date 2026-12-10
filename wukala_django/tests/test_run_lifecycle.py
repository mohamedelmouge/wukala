"""The original's run-lifecycle tests: notes, stage timings, export, and the
durability that state.json used to provide."""
import io
import time
import urllib.parse
import zipfile

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def api(client, user, settings, tmp_path):
    settings.WUKALA_PROVIDER = "mock"
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(user)
    return client


def _post(api, path, payload):
    import json

    response = api.post(path, data=json.dumps(payload), content_type="application/json")
    return response.status_code, response.json()


def _get(api, path):
    return api.get(path).json()


def _run(api, idea="فكرة"):
    _, data = _post(api, "/api/runs", {"idea": idea})
    deadline = time.time() + 90
    while time.time() < deadline:
        detail = _get(api, f"/api/runs/{data['id']}")
        if detail["status"] in ("done", "failed"):
            return data["id"]
        time.sleep(0.05)
    raise AssertionError("run never finished")


def _make_run(tmp_path, run_id, files, owner=None):
    run_dir = tmp_path / "runs" / run_id
    for name, content in files.items():
        path = run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return Run.objects.create(
        run_id=run_id, idea="تشغيلة", status="done", run_dir=str(run_dir), owner=owner
    )


FILES = {
    "01-research.md": "بحث السوق",
    "deliverable/main.py": "print('اهلا')",
    "deliverable/tests/test_main.py": "def test_x(): pass",
    "note.txt": "ملاحظة مهمة",
}


# -- notes (tests/test_notes.py) --------------------------------------------


def test_note_roundtrip_and_summary(api):
    run_id = _run(api, "فكرة بملاحظة")

    status, res = _post(api, f"/api/runs/{run_id}/note", {"note": "مهم لعميل جاي الخميس"})
    assert status == 200 and res["note"] == "مهم لعميل جاي الخميس"

    detail = _get(api, f"/api/runs/{run_id}")
    assert detail["note"] == "مهم لعميل جاي الخميس"
    summary = next(r for r in _get(api, "/api/runs")["runs"] if r["id"] == run_id)
    assert summary["note"] == "مهم لعميل جاي الخميس"

    # clearing the note removes it
    status, res = _post(api, f"/api/runs/{run_id}/note", {"note": ""})
    assert status == 200 and res["note"] == ""
    assert _get(api, f"/api/runs/{run_id}")["note"] == ""


def test_search_matches_note_text(api):
    run_id = _run(api, "فكرة عادية")
    _post(api, f"/api/runs/{run_id}/note", {"note": "نسخة العرض التقديمي"})

    hits = _get(api, "/api/runs?" + urllib.parse.urlencode({"q": "العرض"}))["runs"]
    assert [r["id"] for r in hits] == [run_id]


def test_note_unknown_run_404(api):
    assert _post(api, "/api/runs/no-such/note", {"note": "x"})[0] == 404


def test_note_survives_a_failed_write(api, monkeypatch):
    """test_state.py's intent: a failed save must not destroy what was there.

    The original wrote state.json through write-then-rename. Django keeps the
    run's state in the database, so the file that can still be damaged is the
    note; the rule is the same - a failed write leaves the old note alone.
    """
    run_id = _run(api, "فكرة")
    assert _post(api, f"/api/runs/{run_id}/note", {"note": "القديمة"})[0] == 200

    from pathlib import Path

    def boom(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)
    status, res = _post(api, f"/api/runs/{run_id}/note", {"note": "الجديدة"})
    assert status == 500 and "error" in res
    monkeypatch.undo()
    assert _get(api, f"/api/runs/{run_id}")["note"] == "القديمة"


# -- stage timings (tests/test_stage_timing.py) -----------------------------


def test_stage_durations_present_and_consistent(api):
    run_id = _run(api, "فكرة التوقيت")
    detail = _get(api, f"/api/runs/{run_id}")
    assert detail["status"] == "done"
    for stage in detail["stages"]:
        assert stage["status"] == "done"
        assert stage["duration"] is not None and stage["duration"] >= 0
        expected = round(stage["finished_at"] - stage["started_at"], 1)
        assert abs(stage["duration"] - expected) < 0.2


# -- export (tests/test_export.py) ------------------------------------------


def test_api_export_zip_contents(api, tmp_path, user):
    _make_run(tmp_path, "r1", FILES, owner=user)
    response = api.get("/api/runs/r1/export")
    assert response.status_code == 200
    assert response["Content-Type"] == "application/zip"
    assert "wukala-r1-export.zip" in response["Content-Disposition"]
    zf = zipfile.ZipFile(io.BytesIO(response.content))
    names = set(zf.namelist())
    assert "r1/01-research.md" in names
    assert "r1/deliverable/main.py" in names
    assert "r1/deliverable/tests/test_main.py" in names
    assert "r1/note.txt" in names
    assert zf.read("r1/01-research.md").decode() == "بحث السوق"


def test_api_export_unknown_run_404(api, db):
    assert api.get("/api/runs/nope/export").status_code == 404


def test_cli_export(api, tmp_path, user, monkeypatch):
    from io import StringIO

    from django.core.management import call_command
    from django.core.management.base import CommandError

    _make_run(tmp_path, "r1", FILES, owner=user)
    monkeypatch.chdir(tmp_path)

    out = StringIO()
    call_command("wukala_export", "r1", stdout=out)
    assert out.getvalue().strip() == "wrote wukala-export-r1.zip"
    zf = zipfile.ZipFile(tmp_path / "wukala-export-r1.zip")
    assert "r1/deliverable/main.py" in zf.namelist()
    assert "r1/note.txt" in zf.namelist()

    call_command("wukala_export", "r1", "--out", "custom.zip", stdout=StringIO())
    assert (tmp_path / "custom.zip").exists()

    with pytest.raises(CommandError) as missing:
        call_command("wukala_export", "ghost", stdout=StringIO())
    assert "no run named ghost" in str(missing.value)


def test_cli_export_skips_caches(api, tmp_path, user, monkeypatch):
    from io import StringIO

    from django.core.management import call_command

    run = _make_run(tmp_path, "r1", FILES, owner=user)
    cache = run.dir / "deliverable" / "__pycache__"
    cache.mkdir()
    (cache / "main.cpython-310.pyc").write_bytes(b"\x00\x01")
    monkeypatch.chdir(tmp_path)

    call_command("wukala_export", "r1", "--out", "clean.zip", stdout=StringIO())
    zf = zipfile.ZipFile(tmp_path / "clean.zip")
    assert not any("__pycache__" in n for n in zf.namelist())
