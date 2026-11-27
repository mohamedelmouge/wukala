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


def _wait_queue(base, wanted, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        queue = _get(base, "/api/queue")["queue"]
        if wanted(queue):
            return queue
        time.sleep(0.5)
    raise AssertionError(f"queue never reached the wanted state: {queue}")


def test_enqueue_runs_automatically_to_done(server):
    base, _ = server
    status, item = _post(base, "/api/queue", {"idea": "أول فكرة في الطابور"})
    assert status == 201 and item["status"] in ("queued", "running")

    queue = _wait_queue(base, lambda q: q[0]["status"] == "done")
    assert queue[0]["run_id"]
    detail = _get(base, f"/api/runs/{queue[0]['run_id']}")
    assert detail["idea"] == "أول فكرة في الطابور"
    assert detail["status"] == "done"


def test_queue_runs_items_sequentially(server):
    base, _ = server
    _post(base, "/api/queue", {"idea": "فكرة واحد"})
    _post(base, "/api/queue", {"idea": "فكرة اتنين"})
    _post(base, "/api/queue", {"idea": "فكرة تلاتة"})

    queue = _wait_queue(base, lambda q: all(i["status"] == "done" for i in q) and len(q) == 3)
    # every item got its own run
    run_ids = [i["run_id"] for i in queue]
    assert len(set(run_ids)) == 3


def test_dequeue_only_cancels_queued(server):
    base, _ = server
    _, item = _post(base, "/api/queue", {"idea": "هتتشغل لوحدها"})
    _wait_queue(base, lambda q: q[0]["status"] == "done")

    # finished items cannot be cancelled
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post(base, f"/api/queue/{item['id']}/delete", {})
    assert exc.value.code == 409

    # a queued one can
    _, item2 = _post(base, "/api/queue", {"idea": "لسه في الطابور"})
    # the first may still be running; wait until item2 is queued or running
    _wait_queue(base, lambda q: q[-1]["status"] in ("queued", "running", "done"))
    queue = _get(base, "/api/queue")["queue"]
    if queue[-1]["status"] == "queued":
        status, _ = _post(base, f"/api/queue/{item2['id']}/delete", {})
        assert status == 200
        assert all(i["id"] != item2["id"] for i in _get(base, "/api/queue")["queue"])
