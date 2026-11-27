import json
import threading
import time
import urllib.error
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
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def _run(base, idea):
    _, data = _post(base, "/api/runs", {"idea": idea})
    deadline = time.time() + 60
    while time.time() < deadline:
        if _get(base, f"/api/runs/{data['id']}")["status"] in ("done", "failed"):
            return data["id"]
        time.sleep(0.5)
    raise AssertionError("run never finished")


def test_note_roundtrip_and_summary(server):
    base, _ = server
    run_id = _run(base, "فكرة بملاحظة")

    status, res = _post(base, f"/api/runs/{run_id}/note", {"note": "مهم لعميل جاي الخميس"})
    assert status == 200 and res["note"] == "مهم لعميل جاي الخميس"

    detail = _get(base, f"/api/runs/{run_id}")
    assert detail["note"] == "مهم لعميل جاي الخميس"
    summary = next(r for r in _get(base, "/api/runs")["runs"] if r["id"] == run_id)
    assert summary["note"] == "مهم لعميل جاي الخميس"

    # clearing the note removes it
    status, res = _post(base, f"/api/runs/{run_id}/note", {"note": ""})
    assert status == 200 and res["note"] == ""
    assert _get(base, f"/api/runs/{run_id}")["note"] == ""


def test_search_matches_note_text(server):
    base, _ = server
    run_id = _run(base, "فكرة عادية")
    _post(base, f"/api/runs/{run_id}/note", {"note": "نسخة العرض التقديمي"})

    hits = _get(base, "/api/runs?" + urllib.parse.urlencode({"q": "العرض"}))["runs"]
    assert [r["id"] for r in hits] == [run_id]


def test_note_unknown_run_404(server):
    base, _ = server
    status, _ = _post(base, "/api/runs/no-such/note", {"note": "x"})
    assert status == 404
