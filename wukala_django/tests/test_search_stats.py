"""Search and stats (ported from tests/test_search.py, test_run_search.py and
test_stats.py).

Search reads only files already on disk - no model calls. These tests cover
the unit (which files are read, what is skipped, how matches are ordered and
limited), the /api/search route, the run list's q/status filters, and the
/api/stats payload.

Two translations, both marked where they happen: the original built a run
folder with a state.json and asserted it is not searched (here the run's state
is in the database, so the file is written by the test to stand for a folder
copied from the old tool), and the original's server was the stdlib one where
this build answers through Django's test client.
"""
import time
import urllib.parse

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Run
from wk_runs.search import search_artifacts


def _make_run(tmp_path, run_id, idea, files, archived=False):
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    Run.objects.create(
        run_id=run_id,
        idea=idea,
        status="done",
        run_dir=str(run_dir),
        archived=archived,
    )
    for rel, content in files.items():
        path = run_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return run_dir


# -- the unit --------------------------------------------------------------


def test_finds_across_runs(tmp_path, db):
    _make_run(tmp_path, "r1", "قديمة", {"02-product.md": "ليه المنافسين مهمين"})
    _make_run(tmp_path, "r2", "جديدة", {"01-research.md": "السوق كبير\nالمنافسين قليل"})
    matches = search_artifacts("المنافسين")
    assert len(matches) == 2
    # newest run first
    assert matches[0]["run_id"] == "r2"
    assert matches[0]["file"] == "01-research.md"
    assert matches[0]["line_no"] == 2
    assert matches[1]["run_id"] == "r1"


def test_case_insensitive_and_code(tmp_path, db):
    _make_run(tmp_path, "r1", "كود", {"deliverable/main.py": "def FastAPI_App():\n    pass"})
    matches = search_artifacts("fastapi_app")
    assert len(matches) == 1
    assert matches[0]["file"] == "deliverable/main.py"


def test_skips_state_snapshots_and_binary(tmp_path, db):
    run_dir = _make_run(
        tmp_path,
        "r1",
        "كلمة سرية في العنوان",
        {
            "01-research.md": "سطر عادي",
            "snapshots/attempt-1/main.py": "كلمة_مخفية",
            # translation: a folder copied from the old tool still carries
            # state.json, and its content must never be searched
            "state.json": '{"idea": "كلمة سرية"}',
        },
    )
    (run_dir / "blob.bin").write_bytes(b"\x00\x01\x02data")
    assert search_artifacts("سرية") == []
    assert search_artifacts("كلمة_مخفية") == []


def test_archived_runs_excluded_unless_asked(tmp_path, db):
    _make_run(tmp_path, "r1", "في الأرشيف", {"01-research.md": "كنز مدفون"}, archived=True)
    assert search_artifacts("كنز") == []
    matches = search_artifacts("كنز", include_archived=True)
    assert len(matches) == 1


def test_limit_and_validation(tmp_path, db):
    _make_run(tmp_path, "r1", "كتير", {"01-research.md": "تكرار\n" * 100})
    assert len(search_artifacts("تكرار", limit=5)) == 5
    with pytest.raises(ValueError):
        search_artifacts("   ")
    with pytest.raises(ValueError):
        search_artifacts("x", limit=0)


# -- the API ---------------------------------------------------------------


@pytest.fixture
def user(db):
    # /api/search and /api/stats are superuser-only here (the middleware list
    # the parent approved); the original server had no login at all
    return get_user_model().objects.create_user(
        "mona", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def client_logged(client, user, settings, tmp_path):
    settings.WUKALA_PROVIDER = "mock"  # no network, the original tests' provider
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(user)
    return client


def test_api_search(client_logged, tmp_path, user):
    _make_run(tmp_path, "r1", "عيادة", {"01-research.md": "الحجز أونلاين منتشر"})
    data = client_logged.get(
        "/api/search?q=" + urllib.parse.quote("الحجز")
    ).json()
    assert data["query"] == "الحجز"
    assert len(data["matches"]) == 1
    assert data["matches"][0]["run_id"] == "r1"


def test_api_search_empty_query_400(client_logged):
    assert client_logged.get("/api/search?q=").status_code == 400


def _post_run(client_logged, idea):
    resp = client_logged.post(
        "/api/runs", data={"idea": idea}, content_type="application/json"
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def _wait_done(client_logged, run_id, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client_logged.get(f"/api/runs/{run_id}").json()
        if data["status"] in ("done", "failed"):
            return data
        time.sleep(0.2)
    raise AssertionError("run never finished")


def test_search_filters_by_idea_text(client_logged):
    first = _post_run(client_logged, "متجر إلكتروني للعطور")
    _wait_done(client_logged, first)
    second = _post_run(client_logged, "نظام حجز مواعيد")
    _wait_done(client_logged, second)

    all_runs = client_logged.get("/api/runs").json()["runs"]
    assert len(all_runs) == 2

    hits = client_logged.get(
        "/api/runs?" + urllib.parse.urlencode({"q": "عطور"})
    ).json()["runs"]
    assert [r["id"] for r in hits] == [first]

    none = client_logged.get(
        "/api/runs?" + urllib.parse.urlencode({"q": "مش موجود"})
    ).json()["runs"]
    assert none == []


def test_status_filter(client_logged):
    run_id = _post_run(client_logged, "فكرة للفلترة")
    _wait_done(client_logged, run_id)

    done = client_logged.get("/api/runs?status=done").json()["runs"]
    assert [r["id"] for r in done] == [run_id]
    failed = client_logged.get("/api/runs?status=failed").json()["runs"]
    assert failed == []


def test_search_and_status_combine(client_logged):
    run_id = _post_run(client_logged, "تطبيق دليفري سريع")
    _wait_done(client_logged, run_id)
    qs = urllib.parse.urlencode({"q": "دليفري", "status": "done"})
    assert [r["id"] for r in client_logged.get(f"/api/runs?{qs}").json()["runs"]] == [run_id]
    qs = urllib.parse.urlencode({"q": "دليفري", "status": "failed"})
    assert client_logged.get(f"/api/runs?{qs}").json()["runs"] == []


# -- stats -----------------------------------------------------------------


def test_stats_empty(client_logged):
    stats = client_logged.get("/api/stats").json()
    assert stats == {
        "total_runs": 0,
        "completed": 0,
        "failed": 0,
        "running": 0,
        "success_rate": None,
        "total_tokens": 0,
        "avg_duration": None,
    }


def test_stats_counts_completed_runs(client_logged):
    first = _post_run(client_logged, "فكرة أولى")
    second = _post_run(client_logged, "فكرة تانية")
    _wait_done(client_logged, first)
    _wait_done(client_logged, second)

    stats = client_logged.get("/api/stats").json()
    assert stats["total_runs"] == 2
    assert stats["completed"] == 2
    assert stats["failed"] == 0
    assert stats["running"] == 0
    assert stats["success_rate"] == 100
    assert stats["total_tokens"] > 0
    assert stats["avg_duration"] is not None and stats["avg_duration"] >= 0
