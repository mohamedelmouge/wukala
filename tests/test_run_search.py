import json
import threading
import time
import urllib.parse
import urllib.request

import pytest

from wukala.config import load_config
from wukala.web import CompanyServer


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_run(base, idea):
    req = urllib.request.Request(
        base + "/api/runs",
        data=json.dumps({"idea": idea}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))["id"]


def _wait_done(base, run_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _get(base, f"/api/runs/{run_id}")["status"] in ("done", "failed"):
            return
        time.sleep(0.5)
    raise AssertionError("run never finished")


def test_search_filters_by_idea_text(server):
    base, _ = server
    first = _post_run(base, "متجر إلكتروني للعطور")
    _wait_done(base, first)
    second = _post_run(base, "نظام حجز مواعيد")
    _wait_done(base, second)

    all_runs = _get(base, "/api/runs")["runs"]
    assert len(all_runs) == 2

    hits = _get(base, "/api/runs?" + urllib.parse.urlencode({"q": "عطور"}))["runs"]
    assert [r["id"] for r in hits] == [first]

    none = _get(base, "/api/runs?" + urllib.parse.urlencode({"q": "مش موجود"}))["runs"]
    assert none == []


def test_status_filter(server):
    base, _ = server
    run_id = _post_run(base, "فكرة للفلترة")
    _wait_done(base, run_id)

    done = _get(base, "/api/runs?status=done")["runs"]
    assert [r["id"] for r in done] == [run_id]
    failed = _get(base, "/api/runs?status=failed")["runs"]
    assert failed == []


def test_search_and_status_combine(server):
    base, _ = server
    run_id = _post_run(base, "تطبيق دليفري سريع")
    _wait_done(base, run_id)
    qs = urllib.parse.urlencode({"q": "دليفري", "status": "done"})
    assert [r["id"] for r in _get(base, f"/api/runs?{qs}")["runs"]] == [run_id]
    qs = urllib.parse.urlencode({"q": "دليفري", "status": "failed"})
    assert _get(base, f"/api/runs?{qs}")["runs"] == []
