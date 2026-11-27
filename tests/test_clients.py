import json
import threading
import urllib.request

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.state import RunState
from wukala.web import CompanyServer


def test_run_state_roundtrips_client(tmp_path):
    state = RunState.new("idea", runs_root=tmp_path / "runs",
                         client_name="أحمد", client="Name: أحمد\nNotes: بيفضل البساطة")
    state.save()
    loaded = RunState.load(state.dir)
    assert loaded.client_name == "أحمد"
    assert "بيفضل البساطة" in loaded.client


def test_old_state_files_without_client_load_fine(tmp_path):
    state = RunState.new("idea", runs_root=tmp_path / "runs")
    state.save()
    data = json.loads((state.dir / "state.json").read_text(encoding="utf-8"))
    del data["client"], data["client_name"]
    (state.dir / "state.json").write_text(json.dumps(data), encoding="utf-8")
    loaded = RunState.load(state.dir)
    assert loaded.client == "" and loaded.client_name == ""


def test_pipeline_injects_client_profile(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = load_config(tmp_path / "missing.json")
    llm = MockLLM()
    state = Pipeline(cfg, llm, runs_root=tmp_path / "runs").start(
        "idea", client_name="أحمد", client="Name: أحمد\nNotes: عايز تقارير PDF"
    )
    assert state.status == "done"
    research_call = next(
        c for c in llm.calls if "researcher" in (c["messages"][0]["content"])
    )
    assert any(
        "CLIENT PROFILE" in m["content"] and "تقارير PDF" in m["content"]
        for m in research_call["messages"]
    )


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


def test_client_crud(server):
    base, _ = server
    status, client = _post(base, "/api/clients", {"name": "أحمد", "company": "عيادة الشفاء", "notes": "بيحب البساطة"})
    assert status == 201
    assert client["id"] and client["name"] == "أحمد"

    clients = _get(base, "/api/clients")["clients"]
    assert len(clients) == 1

    status, updated = _post(base, "/api/clients", {"id": client["id"], "name": "أحمد", "notes": "updated"})
    assert updated["notes"] == "updated"
    assert len(_get(base, "/api/clients")["clients"]) == 1

    status, _ = _post(base, f"/api/clients/{client['id']}/delete", {})
    assert status == 200
    assert _get(base, "/api/clients")["clients"] == []


def test_start_run_with_client(server, tmp_path):
    base, tmp = server
    _, client = _post(base, "/api/clients", {"name": "منى", "notes": "عايزة عربي كامل"})
    status, data = _post(base, "/api/runs", {"idea": "فكرة", "client_id": client["id"]})
    assert status == 201
    detail = _get(base, f"/api/runs/{data['id']}")
    assert detail["client_name"] == "منى"
    runs = _get(base, "/api/runs")["runs"]
    assert runs[0]["client_name"] == "منى"
