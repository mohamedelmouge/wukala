import json
import threading
import time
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
        return json.loads(resp.read().decode("utf-8"))


def _wait_done(base, run_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = _get(base, f"/api/runs/{run_id}")
        if detail["status"] in ("done", "failed"):
            return detail
        time.sleep(0.5)
    raise AssertionError("run never finished")


def test_stats_empty(server):
    base, _ = server
    stats = _get(base, "/api/stats")
    assert stats == {
        "total_runs": 0,
        "completed": 0,
        "failed": 0,
        "running": 0,
        "success_rate": None,
        "total_tokens": 0,
        "avg_duration": None,
    }


def test_stats_counts_completed_runs(server):
    base, _ = server
    first = _post_run(base, "فكرة أولى")
    second = _post_run(base, "فكرة تانية")
    _wait_done(base, first["id"])
    _wait_done(base, second["id"])

    stats = _get(base, "/api/stats")
    assert stats["total_runs"] == 2
    assert stats["completed"] == 2
    assert stats["failed"] == 0
    assert stats["running"] == 0
    assert stats["success_rate"] == 100
    assert stats["total_tokens"] > 0
    assert stats["avg_duration"] is not None and stats["avg_duration"] >= 0
