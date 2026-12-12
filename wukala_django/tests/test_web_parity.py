"""The original's `test_web.py`, ported endpoint for endpoint.

The original started a real stdlib HTTP server and talked to it over urllib.
This build's server is Django, so the transport is Django's test client, but
the URLs, the payload shapes and the guards are the ones the original asserted.

Two translations are marked where they happen:
- the original UI was one bundled React app served at `/` (`id="root"`,
  `/static/app.js`); this build has server-rendered Arabic pages and no
  static bundle, so the two asset tests check the page shell and the
  file route's traversal guard instead of a bundle that no longer exists.
- the original let the API write models/roles/endpoint and only pinned
  `pipeline`; Mohamed's later rule is that a web form must never change how
  code gets executed, so the API is read-only except the notification
  webhook. The config test asserts that stricter rule.
"""
import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.conf import settings as dj_settings

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline
from wk_runs.models import QueueItem, Run, Stage


@pytest.fixture
def server(runs_dir, db, client, monkeypatch):
    """One finished run to look at, and a logged-in client in front of it.

    The original's fixture ran the pipeline once with the mock model; same
    here. The viewer is a superuser because the seeded run has no owner, and
    the original server had no per-user scoping at all."""
    monkeypatch.setattr(dj_settings, "WUKALA_PROVIDER", "mock")
    user = get_user_model().objects.create_user(
        "mona", password="x", is_staff=True, is_superuser=True
    )
    cfg = load_config(Path(runs_dir).parent / "missing.json")
    run = Pipeline(cfg, MockLLM(), runs_root=runs_dir).start("فكرة تجريبية")
    client.force_login(user)
    return client, run


def test_index_serves_the_spa(server):
    """Translation: the original served one React bundle at `/`; this build
    serves the Arabic run list there, with the same job - a start form and
    the list of runs."""
    client, _ = server
    body = client.get("/").content.decode()
    assert "وكالة" in body
    assert "/app/start/" in body


def test_static_assets_served_and_traversal_blocked(server):
    """Translation: there is no static bundle to fetch any more, so what has
    to hold is that a real artifact serves and a traversal path does not."""
    client, run = server
    served = client.get(f"/app/runs/{run.run_id}/files/deliverable/main.py")
    assert served.status_code == 200
    for bad in ("../state.json", "..%2F..%2Fetc%2Fpasswd", "/etc/passwd"):
        assert client.get(f"/app/runs/{run.run_id}/files/{bad}").status_code == 404
    assert client.get(f"/app/runs/{run.run_id}/files/bad%00name").status_code == 404


def test_api_lists_runs(server):
    client, run = server
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert len(runs) == 1
    row = runs[0]
    assert row["idea"] == "فكرة تجريبية"
    assert row["status"] == "done"
    assert row["stages_done"] == row["stages_total"] == 9


def test_api_run_detail(server):
    client, run = server
    resp = client.get(f"/api/runs/{run.run_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "done"
    assert len(data["stages"]) == 9
    titles = {s["title_ar"] for s in data["stages"]}
    assert "البحث" in titles and "تقرير العميل" in titles
    assert any(s["role_title_ar"] == "المطور" for s in data["stages"])
    assert "main.py" in data["deliverable"]
    assert data["report"] is True


def test_api_file_view_and_traversal_blocked(server):
    client, run = server
    resp = client.get(f"/api/runs/{run.run_id}/file", {"p": "deliverable/main.py"})
    assert resp.status_code == 200
    assert "hello from wukala" in resp.json()["content"]
    for bad in ("../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "/etc/passwd"):
        assert client.get(f"/api/runs/{run.run_id}/file", {"p": bad}).status_code == 404


def test_api_unknown_run_is_404(server):
    client, _ = server
    assert client.get("/api/runs/nope").status_code == 404


def test_api_post_starts_a_run(server):
    client, _ = server
    resp = client.post(
        "/api/runs", data=json.dumps({"idea": "مشروع جديد"}), content_type="application/json"
    )
    assert resp.status_code == 201
    run_id = resp.json()["id"]
    for _ in range(100):
        data = client.get(f"/api/runs/{run_id}").json()
        if data["status"] == "done":
            break
        time.sleep(0.1)
    else:
        raise AssertionError("run did not finish in time")


def test_api_post_requires_idea(server):
    client, _ = server
    resp = client.post(
        "/api/runs", data=json.dumps({"idea": "  "}), content_type="application/json"
    )
    assert resp.status_code == 400


def test_api_health_mock(server):
    client, _ = server
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["provider"] == "mock" and data["reachable"] is True


def test_api_activity_log(server):
    client, run = server
    resp = client.get(f"/api/runs/{run.run_id}/log")
    assert resp.status_code == 200
    log = resp.json()["log"]
    assert "بدأ" in log and "خلص" in log
    assert "التشغيلة خلصت بنجاح" in log


def test_api_activity_log_survives_non_utf8_bytes(server):
    # M151: one stray byte in the activity log (a redirected console write,
    # a half-written line) used to 500 the whole run page
    client, run = server
    log = run.dir / "00-activity.log"
    log.write_bytes(log.read_bytes() + b"\n\xff\xfe broken \x80\n")
    resp = client.get(f"/api/runs/{run.run_id}/log")
    assert resp.status_code == 200
    assert "broken" in resp.json()["log"]


def test_api_tokens_and_durations(server):
    client, run = server
    data = client.get(f"/api/runs/{run.run_id}").json()
    assert data["tokens"] > 0
    assert data["duration"] >= 0
    build = next(s for s in data["stages"] if s["key"] == "build")
    assert build["tokens_prompt"] > 0
    assert build["started_at"] and build["finished_at"]


def test_config_view_and_update(server, tmp_path, monkeypatch):
    """Translation of the original's writable-config test.

    The original wrote models/roles/endpoint over the API and pinned only
    `pipeline`. Mohamed's rule since then: a web form must never be able to
    change how code gets executed, so this API is read-only except the
    notification webhook. The assertions keep the original's shape - what is
    visible, what a write may change, what must stay untouched - with the
    stricter rule applied: a write that mentions anything but notifications
    is refused whole, and `run_tests` never moves."""
    client, _ = server
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"run_tests": False}}), encoding="utf-8")
    monkeypatch.setattr(dj_settings, "WUKALA_CONFIG", str(cfg_file))

    view = client.get("/api/config").json()
    assert "models" in view and "endpoint" in view
    assert view["pipeline_readonly"]["run_tests"] is False

    refused = client.post(
        "/api/config",
        data=json.dumps(
            {
                "models": {"default": "qwen2.5-coder:7b"},
                "roles": {"dev": {"model": "default"}},
                "endpoint": {"base_url": "http://192.168.1.5:11434/v1"},
                "pipeline": {"run_tests": True},
            }
        ),
        content_type="application/json",
    )
    assert refused.status_code == 400
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["pipeline"]["run_tests"] is False  # untouched
    assert "models" not in saved  # nothing half-written either

    # the one field that is writable, and it is recorded
    ok = client.post(
        "/api/config",
        data=json.dumps({"notifications": {"webhook_url": "https://example.com/hook"}}),
        content_type="application/json",
    )
    assert ok.status_code == 200
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["notifications"]["webhook_url"] == "https://example.com/hook"
    assert saved["pipeline"]["run_tests"] is False


def test_resume_and_delete_guards(server):
    client, run = server
    # a finished run cannot be resumed
    assert client.post(f"/api/runs/{run.run_id}/resume").status_code == 409
    # but it can be deleted, folder and all
    assert client.post(f"/api/runs/{run.run_id}/delete").status_code == 200
    assert not run.dir.exists()
    assert not Run.objects.filter(run_id=run.run_id).exists()


def test_download_deliverable_zip(server):
    client, run = server
    resp = client.get(f"/api/runs/{run.run_id}/download")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
    assert "deliverable/main.py" in names


@pytest.mark.parametrize(
    "payload",
    [b"[1, 2, 3]", b"\xff\xfe\x00bad", b"123", b"x" * (1024 * 1024 + 10)],
)
def test_api_post_rejects_unusable_bodies_with_400(server, payload):
    # M144: list/number JSON, non-UTF-8 bytes and an oversized body are a
    # plain 400, never a 500 or an unbounded read.
    client, _ = server
    resp = client.post("/api/runs", data=payload, content_type="application/json")
    assert resp.status_code == 400


def test_corrupt_state_does_not_break_run_list(server):
    # M145: one truncated state.json must not 500 GET /api/runs. The rows are
    # the source of truth now, so what has to hold is that a leftover broken
    # folder on disk changes nothing about the list.
    client, _ = server
    bad = Path(dj_settings.WUKALA_RUNS_DIR) / "corrupt-run"
    bad.mkdir(parents=True, exist_ok=True)
    (bad / "state.json").write_text("{trunc", encoding="utf-8")
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    assert isinstance(resp.json()["runs"], list)
    assert client.get("/api/runs/corrupt-run").status_code == 404


def test_queue_rejects_unknown_stack_with_400(server):
    # M146: validated at enqueue, not a background-thread traceback.
    client, _ = server
    resp = client.post(
        "/api/queue",
        data=json.dumps({"idea": "فكرة", "stack": "bogus-stack"}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert QueueItem.objects.count() == 0


def test_bad_state_fields_do_not_break_the_dashboard(server, runs_dir):
    # M158: null idea / created_at / stage token counts in a hand-edited
    # state.json used to 500 the runs list, the search filter, the stats and
    # the digest. Same rule for a row that arrived half-filled.
    client, _ = server
    bad = Run.objects.create(run_id="20261206-120000-bad111", idea="", status="weird", run_dir=str(runs_dir / "bad"))
    Stage.objects.create(run=bad, key="build", role="dev", model="m", status="done", attempts=1)
    for path in ("/api/runs", "/api/runs?q=zzz", "/api/stats", "/api/digest", "/api/search?q=zzz"):
        assert client.get(path).status_code == 200, path


def test_run_page_offers_delete_and_the_form_removes_the_run(server):
    """The original's run page had a delete button; the API endpoint alone
    would leave the page without the action, so both are checked here."""
    client, run = server
    page = client.get(f"/app/runs/{run.run_id}/").content.decode()
    assert f"/app/runs/{run.run_id}/delete/" in page
    assert "حذف التشغيلة" in page
    resp = client.post(f"/app/runs/{run.run_id}/delete/")
    assert resp.status_code == 302
    assert resp["Location"].endswith("/")
    assert not Run.objects.filter(run_id=run.run_id).exists()
    assert not run.dir.exists()


def test_a_running_run_cannot_be_deleted(server):
    """Deleting a live run would pull the folder out from under the worker."""
    client, run = server
    run.status = "running"
    run.save(update_fields=["status"])
    assert client.post(f"/api/runs/{run.run_id}/delete").status_code == 409
    assert Run.objects.filter(run_id=run.run_id).exists()
