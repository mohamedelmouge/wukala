"""Archive runs: hidden from the default list, restorable, via API and CLI."""

import json
import threading
import time
import urllib.request
import urllib.error
import urllib.parse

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


def _ids(base, path="/api/runs"):
    return {r["id"] for r in _get(base, path)["runs"]}


def test_archive_hides_from_default_list(server):
    base, _ = server
    keep = _run(base, "شغل ظاهر")
    gone = _run(base, "شغل متأرشف")
    assert _ids(base) == {keep, gone}

    _, data = _post(base, f"/api/runs/{gone}/archive")
    assert data["archived"] is True
    assert _ids(base) == {keep}
    assert _ids(base, "/api/runs?archived=only") == {gone}

    # toggle back
    _, data = _post(base, f"/api/runs/{gone}/archive")
    assert data["archived"] is False
    assert _ids(base) == {keep, gone}


def test_archived_flag_in_summary(server):
    base, _ = server
    rid = _run(base, "تشغيلة للعلم")
    _post(base, f"/api/runs/{rid}/archive")
    runs = _get(base, "/api/runs?archived=only")["runs"]
    assert runs[0]["archived"] is True
    assert runs[0]["id"] == rid


def test_archive_unknown_run_404(server):
    base, _ = server
    req = urllib.request.Request(
        base + "/api/runs/no-such-run/archive",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 404


def test_archived_persists_and_combines_with_filters(server):
    base, tmp_path = server
    rid = _run(base, "عشاء مع صلصة")
    _post(base, f"/api/runs/{rid}/archive")
    # archives file lives next to the runs dir
    archives = json.loads(
        (tmp_path / "wukala.archives.json").read_text(encoding="utf-8")
    )
    assert rid in archives
    # q filter still applies within archived view
    assert _ids(base, "/api/runs?archived=only&q=" + urllib.parse.quote("صلصة")) == {rid}
    assert _ids(base, "/api/runs?archived=only&q=" + urllib.parse.quote("غيرموجود")) == set()
    # status filter still applies
    assert _ids(base, "/api/runs?archived=only&status=failed") == set()


def test_cli_archive_and_list(server, monkeypatch, capsys):
    base, tmp_path = server
    rid = _run(base, "شغل من الترمينال")
    monkeypatch.chdir(tmp_path)

    from wukala.cli import main

    assert main(["archive", rid]) == 0
    assert capsys.readouterr().out.strip() == "archived"

    assert main(["list"]) == 0
    assert rid not in capsys.readouterr().out

    assert main(["list", "--archived"]) == 0
    assert rid in capsys.readouterr().out

    assert main(["archive", rid]) == 0
    assert capsys.readouterr().out.strip() == "unarchived"

    assert main(["list"]) == 0
    assert rid in capsys.readouterr().out
