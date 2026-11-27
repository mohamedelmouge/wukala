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
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path, cfg
    srv.shutdown()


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
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _steps(data):
    return {s["key"]: s for s in data["steps"]}


def test_onboarding_fresh_mock_server(server):
    base, _, _ = server
    data = _get(base, "/api/onboarding")
    assert data["demo"] is True
    assert data["total"] == 6
    steps = _steps(data)
    assert set(steps) == {"config", "endpoint", "model", "first_run", "first_done", "first_client"}
    # demo mode: endpoint and model checks pass without Ollama
    assert steps["endpoint"]["done"] is True
    assert steps["model"]["done"] is True
    # nothing set up yet
    assert steps["config"]["done"] is False
    assert steps["first_run"]["done"] is False
    assert steps["first_done"]["done"] is False
    assert steps["first_client"]["done"] is False
    assert data["all_done"] is False
    # every step carries Arabic label and hint
    for step in data["steps"]:
        assert step["label"] and step["hint"]


def test_onboarding_progresses(server):
    base, tmp_path, cfg = server
    # write the config file
    cfg.path.write_text(json.dumps({"models": {"default": "x"}}), encoding="utf-8")
    # add a client
    status, _ = _post(base, "/api/clients", {"name": "أحمد"})
    assert status in (200, 201)
    # run one idea to completion (mock pipeline is fast)
    status, run = _post(base, "/api/runs", {"idea": "تطبيق تجريبي"})
    assert status in (200, 201)
    run_id = run["id"]
    deadline = time.time() + 60
    while time.time() < deadline:
        if _get(base, f"/api/runs/{run_id}")["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    data = _get(base, "/api/onboarding")
    steps = _steps(data)
    assert steps["config"]["done"] is True
    assert steps["first_client"]["done"] is True
    assert steps["first_run"]["done"] is True
    assert steps["first_done"]["done"] is True
    assert data["all_done"] is True
    assert data["done_count"] == data["total"]


def test_onboarding_openai_unreachable(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    # closed port -> fast connection refused
    cfg.raw["endpoint"]["base_url"] = "http://127.0.0.1:9/v1"
    srv = CompanyServer(("127.0.0.1", 0), cfg, "openai", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        data = _get(base, "/api/onboarding")
        assert data["demo"] is False
        steps = _steps(data)
        assert steps["endpoint"]["done"] is False
        assert steps["model"]["done"] is False
        assert "ollama" in steps["endpoint"]["hint"].lower() or "Ollama" in steps["endpoint"]["hint"]
        assert data["all_done"] is False
    finally:
        srv.shutdown()
