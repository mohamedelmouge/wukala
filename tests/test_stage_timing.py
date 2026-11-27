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


def test_stage_durations_present_and_consistent(server):
    base, _ = server
    req = urllib.request.Request(
        base + "/api/runs",
        data=json.dumps({"idea": "فكرة التوقيت"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        run_id = json.loads(resp.read().decode("utf-8"))["id"]
    deadline = time.time() + 60
    while time.time() < deadline:
        detail = _get(base, f"/api/runs/{run_id}")
        if detail["status"] in ("done", "failed"):
            break
        time.sleep(0.5)

    assert detail["status"] == "done"
    for stage in detail["stages"]:
        assert stage["status"] == "done"
        assert stage["duration"] is not None and stage["duration"] >= 0
        expected = round(stage["finished_at"] - stage["started_at"], 1)
        assert abs(stage["duration"] - expected) < 0.2
