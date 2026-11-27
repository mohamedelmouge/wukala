"""Django company APIs (D4): clients, ideas, queue, schedules."""
import json
import threading
import time
import urllib.error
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
    yield f"http://127.0.0.1:{httpd.server_port}"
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


def test_clients_crud(dserver):
    status, client = _post(dserver, "/api/clients", {"name": "أحمد", "company": "عيادة"})
    assert status == 201
    assert client["name"] == "أحمد"
    clients = _get(dserver, "/api/clients")["clients"]
    assert len(clients) == 1
    # update keeps the same id
    status, updated = _post(dserver, "/api/clients", {"id": client["id"], "name": "أحمد", "notes": "x"})
    assert status == 201
    assert updated["notes"] == "x"
    assert len(_get(dserver, "/api/clients")["clients"]) == 1
    # name required
    status, _ = _post(dserver, "/api/clients", {"name": " "})
    assert status == 400
    # delete
    status, _ = _post(dserver, f"/api/clients/{client['id']}/delete", {})
    assert status == 200
    status, _ = _post(dserver, f"/api/clients/{client['id']}/delete", {})
    assert status == 404


def test_ideas_flow(dserver):
    assert _get(dserver, "/api/ideas")["ideas"] == []
    status, _ = _post(dserver, "/api/ideas", {"text": "  "})
    assert status == 400
    status, idea = _post(dserver, "/api/ideas", {"text": "فكرة جديدة"})
    assert status == 201
    assert _get(dserver, "/api/ideas")["ideas"][0]["text"] == "فكرة جديدة"
    # starting the idea creates a run
    status, started = _post(dserver, f"/api/ideas/{idea['id']}/start", {})
    assert status == 200
    assert started["ok"] and started["id"]
    # starting again is rejected
    status, _ = _post(dserver, f"/api/ideas/{idea['id']}/start", {})
    assert status == 409


def test_idea_delete(dserver):
    _, idea = _post(dserver, "/api/ideas", {"text": "هتتمسح"})
    status, _ = _post(dserver, f"/api/ideas/{idea['id']}/delete", {})
    assert status == 200
    assert _get(dserver, "/api/ideas")["ideas"] == []
    status, _ = _post(dserver, f"/api/ideas/{idea['id']}/delete", {})
    assert status == 404


def test_queue_flow(dserver):
    status, _ = _post(dserver, "/api/queue", {"idea": ""})
    assert status == 400
    status, item = _post(dserver, "/api/queue", {"idea": "حاجة في الطابور"})
    assert status == 201
    queue = _get(dserver, "/api/queue")["queue"]
    assert any(q["id"] == item["id"] for q in queue)
    status, _ = _post(dserver, f"/api/queue/{item['id']}/delete", {})
    assert status in (200, 409)  # the pump may have started it already
    status, _ = _post(dserver, "/api/queue/nope/delete", {})
    assert status == 409


def test_schedules_flow(dserver):
    status, _ = _post(dserver, "/api/schedules", {"idea": ""})
    assert status == 400
    status, _ = _post(dserver, "/api/schedules", {"idea": "x", "every_minutes": 99999})
    assert status == 400
    status, item = _post(dserver, "/api/schedules", {"idea": "تقرير يومي", "every_minutes": 60})
    assert status == 201
    assert item["enabled"] is True
    scheds = _get(dserver, "/api/schedules")["schedules"]
    assert len(scheds) == 1
    status, _ = _post(dserver, f"/api/schedules/{item['id']}/delete", {})
    assert status == 200
    assert _get(dserver, "/api/schedules")["schedules"] == []
    status, _ = _post(dserver, "/api/schedules/nope/delete", {})
    assert status == 404
