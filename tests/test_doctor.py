import json
import threading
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


def test_doctor_mock_mode(server):
    base, _ = server
    doc = _get(base, "/api/doctor")
    assert doc["provider"] == "mock"
    assert doc["reachable"] is True
    assert doc["endpoint"] is None
    assert doc["models_count"] == 0
    assert doc["runs_dir_writable"] is True
    assert doc["disk_free_mb"] > 0
    assert doc["queued"] == 0
    assert doc["schedules_active"] == 0


def test_doctor_counts_workload(server):
    base, _ = server
    import urllib.request as u

    def post(path, payload):
        req = u.Request(
            base + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with u.urlopen(req, timeout=10):
            pass

    post("/api/schedules", {"idea": "مجدولة", "in_minutes": 90})
    doc = _get(base, "/api/doctor")
    assert doc["schedules_active"] == 1
