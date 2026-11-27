import json
import threading
import time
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
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path, srv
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


def test_schedule_crud(server):
    base, _, _ = server
    status, item = _post(base, "/api/schedules", {"idea": "فكرة مجدولة", "in_minutes": 60})
    assert status == 201
    assert item["enabled"] is True and item["every_minutes"] == 0
    assert item["next_fire"] > time.time() + 3500

    listed = _get(base, "/api/schedules")["schedules"]
    assert [s["id"] for s in listed] == [item["id"]]

    status, _ = _post(base, f"/api/schedules/{item['id']}/delete", {})
    assert status == 200
    assert _get(base, "/api/schedules")["schedules"] == []
    status, _ = _post(base, f"/api/schedules/{item['id']}/delete", {})
    assert status == 404


def test_schedule_validation(server):
    base, _, _ = server
    status, _ = _post(base, "/api/schedules", {"idea": ""})
    assert status == 400
    status, _ = _post(base, "/api/schedules", {"idea": "x", "every_minutes": 0.5})
    assert status == 400
    status, _ = _post(base, "/api/schedules", {"idea": "x", "every_minutes": 99999})
    assert status == 400


def test_one_shot_fires_into_queue_and_disables(server):
    base, _, srv = server
    _, item = _post(base, "/api/schedules", {"idea": "اشتغل فورا", "in_minutes": 0})
    srv._fire_due_schedules()
    queue = _get(base, "/api/queue")["queue"]
    assert queue and queue[0]["idea"] == "اشتغل فورا"
    listed = _get(base, "/api/schedules")["schedules"]
    assert listed[0]["enabled"] is False and listed[0]["last_fired"] > 0

    # firing again must not re-enqueue a disabled one-shot
    before = len(_get(base, "/api/queue")["queue"])
    srv._fire_due_schedules()
    assert len(_get(base, "/api/queue")["queue"]) == before


def test_recurring_reschedules(server):
    base, _, srv = server
    _, item = _post(
        base, "/api/schedules", {"idea": "كل شوية", "every_minutes": 30}
    )
    srv._fire_due_schedules(now=item["next_fire"] + 1)
    listed = _get(base, "/api/schedules")["schedules"]
    assert listed[0]["enabled"] is True
    assert listed[0]["next_fire"] > item["next_fire"] + 1700
    assert _get(base, "/api/queue")["queue"][0]["idea"] == "كل شوية"


def test_not_yet_due_stays_put(server):
    base, _, srv = server
    _post(base, "/api/schedules", {"idea": "لسه بدري", "in_minutes": 120})
    srv._fire_due_schedules()
    assert _get(base, "/api/queue")["queue"] == []
    listed = _get(base, "/api/schedules")["schedules"]
    assert listed[0]["enabled"] is True and listed[0]["last_fired"] == 0
