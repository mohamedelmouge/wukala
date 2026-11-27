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


def _post(base, path, payload=None):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _run(base, idea):
    _, data = _post(base, "/api/runs", {"idea": idea})
    deadline = time.time() + 60
    while time.time() < deadline:
        if _get(base, f"/api/runs/{data['id']}")["status"] in ("done", "failed"):
            return data["id"]
        time.sleep(0.5)
    raise AssertionError("run never finished")


def test_pin_toggle_and_sort(server):
    base, _ = server
    first = _run(base, "أول تشغيلة")
    second = _run(base, "تاني تشغيلة")

    _, res = _post(base, f"/api/runs/{first}/pin")
    assert res["pinned"] is True

    runs = _get(base, "/api/runs")["runs"]
    assert runs[0]["id"] == first and runs[0]["pinned"] is True
    assert runs[1]["id"] == second and runs[1]["pinned"] is False

    _, res = _post(base, f"/api/runs/{first}/pin")
    assert res["pinned"] is False
    runs = _get(base, "/api/runs")["runs"]
    # both unpinned again (same-second timestamps make exact order racy)
    assert {r["id"] for r in runs} == {first, second}
    assert all(r["pinned"] is False for r in runs)


def test_pin_unknown_run_404(server):
    base, _ = server
    import urllib.error

    req = urllib.request.Request(
        base + "/api/runs/no-such-run/pin",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 404
