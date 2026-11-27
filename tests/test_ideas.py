import json
import threading
import urllib.error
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


def _post(base, path, payload):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_ideas_add_list_delete(server):
    base, _ = server
    status, item = _post(base, "/api/ideas", {"text": "تطبيق توصيل أكل لحي مدينتي"})
    assert status == 201 and item["status"] == "inbox"

    ideas = _get(base, "/api/ideas")["ideas"]
    assert [i["id"] for i in ideas] == [item["id"]]

    status, _ = _post(base, f"/api/ideas/{item['id']}/delete", {})
    assert status == 200
    assert _get(base, "/api/ideas")["ideas"] == []


def test_idea_requires_text(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base, "/api/ideas", {"text": "   "})
    assert exc.value.code == 400


def test_start_idea_launches_run_and_marks_it(server):
    base, _ = server
    _, client = _post(base, "/api/clients", {"name": "منى", "notes": "عايزة عربي"})
    _, item = _post(base, "/api/ideas", {"text": "فكرة من الصندوق", "client_id": client["id"]})

    status, data = _post(base, f"/api/ideas/{item['id']}/start", {})
    assert status == 200 and data["id"]

    idea = _get(base, "/api/ideas")["ideas"][0]
    assert idea["status"] == "started" and idea["run_id"] == data["id"]

    detail = _get(base, f"/api/runs/{data['id']}")
    assert detail["idea"] == "فكرة من الصندوق"
    assert detail["client_name"] == "منى"

    # starting the same idea again is refused
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base, f"/api/ideas/{item['id']}/start", {})
    assert exc.value.code == 409
