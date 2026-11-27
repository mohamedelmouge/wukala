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


def _post(base, path, payload):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_client_templates_saved_and_returned(server):
    base, _ = server
    templates = ["تطبيق حجز مواعيد", "  نظام متابعة مرضى  ", ""]
    status, client = _post(base, "/api/clients", {"name": "أحمد", "templates": templates})
    assert status in (200, 201)
    # trimmed, empties dropped
    assert client["templates"] == ["تطبيق حجز مواعيد", "نظام متابعة مرضى"]
    clients = _get(base, "/api/clients")["clients"]
    assert clients[0]["templates"] == ["تطبيق حجز مواعيد", "نظام متابعة مرضى"]


def test_client_templates_preserved_when_omitted(server):
    base, _ = server
    _, client = _post(base, "/api/clients", {"name": "أحمد", "templates": ["قالب أول"]})
    # edit notes only, no templates key -> templates kept
    _, updated = _post(base, "/api/clients", {"id": client["id"], "name": "أحمد", "notes": "ملاحظة"})
    assert updated["templates"] == ["قالب أول"]
    # explicit empty list clears them
    _, cleared = _post(base, "/api/clients", {"id": client["id"], "name": "أحمد", "templates": []})
    assert cleared["templates"] == []


def test_client_templates_capped_and_non_list_ignored(server):
    base, _ = server
    many = [f"قالب {i}" for i in range(30)]
    _, client = _post(base, "/api/clients", {"name": "سامي", "templates": many})
    assert len(client["templates"]) == 12
    # non-list value resets to empty rather than crashing
    _, client2 = _post(base, "/api/clients", {"name": "سامي", "templates": "مش قائمة"})
    assert client2["templates"] == []
    # overlong entries are truncated to 300 chars
    _, client3 = _post(base, "/api/clients", {"name": "سامي", "templates": ["x" * 500]})
    assert len(client3["templates"][0]) == 300
