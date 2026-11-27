"""Django insights APIs (D5): config, doctor, onboarding, stats, search, digest."""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from wukala.config import load_config
from wukala.dj.runner import make_dj_server


@pytest.fixture
def dserver(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    httpd = make_dj_server(cfg, "mock", "127.0.0.1", 0, tmp_path / "runs")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}", tmp_path, cfg
    httpd.shutdown()


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post(base, path, payload):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _finish_one_run(base):
    _post(base, "/api/runs", {"idea": "تشغيلة للإحصائيات"})
    deadline = time.time() + 90
    while time.time() < deadline:
        runs = _get(base, "/api/runs")["runs"]
        if runs and runs[0]["status"] in ("done", "failed"):
            return runs[0]["id"]
        time.sleep(0.5)
    raise AssertionError("run did not finish")


def test_config_view_and_post(dserver):
    base, _, _ = dserver
    cfg = _get(base, "/api/config")
    assert "models" in cfg and "roles" in cfg and "endpoint" in cfg
    assert set(cfg["pipeline_readonly"]) == {"run_tests", "test_runner", "dev_count"}
    # pipeline section is read-only through the API
    status, _ = _post(base, "/api/config", {"pipeline": {"run_tests": True}})
    assert status == 200
    cfg2 = _get(base, "/api/config")
    assert cfg2["pipeline_readonly"]["run_tests"] is False
    # but models ARE writable
    status, _ = _post(base, "/api/config", {"models": {"default": "qwen2.5-coder:7b"}})
    assert status == 200
    assert _get(base, "/api/config")["models"]["default"] == "qwen2.5-coder:7b"


def test_doctor_mock(dserver):
    base, _, _ = dserver
    doc = _get(base, "/api/doctor")
    assert doc["provider"] == "mock"
    assert doc["reachable"] is True
    assert doc["runs_dir_writable"] is True
    assert doc["disk_free_mb"] > 0
    assert doc["queued"] == 0
    assert doc["schedules_active"] == 0


def test_onboarding_progression(dserver):
    base, _, _ = dserver
    data = _get(base, "/api/onboarding")
    assert data["demo"] is True
    assert data["total"] == 6
    steps = {s["key"]: s for s in data["steps"]}
    assert steps["first_run"]["done"] is False
    _finish_one_run(base)
    _post(base, "/api/clients", {"name": "عميل"})
    data = _get(base, "/api/onboarding")
    steps = {s["key"]: s for s in data["steps"]}
    assert steps["first_run"]["done"] is True
    assert steps["first_done"]["done"] is True
    assert steps["first_client"]["done"] is True


def test_stats_search_digest(dserver):
    base, _, _ = dserver
    run_id = _finish_one_run(base)
    stats = _get(base, "/api/stats")
    assert stats["total_runs"] == 1
    assert stats["success_rate"] in (0, 100)

    res = _get(base, "/api/search?q=" + urllib.parse.quote("تشغيلة"))
    assert res["query"] == "تشغيلة"
    assert "matches" in res

    dig = _get(base, "/api/digest?days=7")
    assert dig["days"] == 7
    assert "markdown" in dig and dig["markdown"]
    # days must be a positive integer
    try:
        urllib.request.urlopen(base + "/api/digest?days=abc", timeout=10)
        assert False
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
