"""Django runs API (D3): same shapes and guards as the legacy server."""
import io
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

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
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _post_status(base, path, payload):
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


def _wait_done(base, run_id, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = _get(base, f"/api/runs/{run_id}")["status"]
        if status in ("done", "failed", "canceled"):
            return status
        time.sleep(0.5)
    raise AssertionError("run did not finish in time")


def test_create_run_and_detail(dserver):
    status, data = _post(dserver, "/api/runs", {"idea": "تطبيق تجريبي"})
    assert status == 201
    run_id = data["id"]
    detail = _get(dserver, f"/api/runs/{run_id}")
    assert detail["idea"] == "تطبيق تجريبي"
    assert detail["id"] == run_id
    assert _wait_done(dserver, run_id) == "done"


def test_create_run_requires_idea(dserver):
    status, data = _post_status(dserver, "/api/runs", {"idea": "   "})
    assert status == 400
    assert "error" in data
    status, _ = _post_status(dserver, "/api/runs", {})
    assert status == 400


def test_runs_list_filters_and_pin_archive(dserver):
    _, run = _post(dserver, "/api/runs", {"idea": "متجر إلكتروني"})
    run_id = run["id"]
    _wait_done(dserver, run_id)

    runs = _get(dserver, "/api/runs")["runs"]
    assert any(r["id"] == run_id for r in runs)
    assert all(not r["archived"] for r in runs)

    # q filter
    assert _get(dserver, "/api/runs?q=" + urllib.parse.quote("متجر"))["runs"]
    assert _get(dserver, "/api/runs?q=" + urllib.parse.quote("مش-موجود"))["runs"] == []
    # status filter
    assert all(r["status"] == "done" for r in _get(dserver, "/api/runs?status=done")["runs"])
    assert _get(dserver, "/api/runs?status=running")["runs"] == []

    # pin toggles and floats the run
    _, pinned = _post(dserver, f"/api/runs/{run_id}/pin", {})
    assert pinned["pinned"] is True
    _, unpinned = _post(dserver, f"/api/runs/{run_id}/pin", {})
    assert unpinned["pinned"] is False

    # archive hides from default list, visible with archived=only
    _, archived = _post(dserver, f"/api/runs/{run_id}/archive", {})
    assert archived["archived"] is True
    assert all(r["id"] != run_id for r in _get(dserver, "/api/runs")["runs"])
    only = _get(dserver, "/api/runs?archived=only")["runs"]
    assert [r["id"] for r in only] == [run_id]
    assert only[0]["archived"] is True


def test_note_roundtrip(dserver):
    _, run = _post(dserver, "/api/runs", {"idea": "تجربة الملاحظات"})
    run_id = run["id"]
    _, res = _post(dserver, f"/api/runs/{run_id}/note", {"note": "ملاحظة مهمة"})
    assert res["note"] == "ملاحظة مهمة"
    # the note is searchable through the list endpoint
    _wait_done(dserver, run_id)
    hits = _get(dserver, "/api/runs?q=" + urllib.parse.quote("ملاحظة"))["runs"]
    assert any(r["id"] == run_id for r in hits)
    # clearing removes it
    _, res = _post(dserver, f"/api/runs/{run_id}/note", {"note": ""})
    assert res["note"] == ""


def test_guards_resume_cancel_delete_on_finished(dserver):
    _, run = _post(dserver, "/api/runs", {"idea": "تجربة الحماية"})
    run_id = run["id"]
    _wait_done(dserver, run_id)
    status, _ = _post_status(dserver, f"/api/runs/{run_id}/resume", {})
    assert status == 409
    status, _ = _post_status(dserver, f"/api/runs/{run_id}/cancel", {})
    assert status == 409
    status, res = _post_status(dserver, f"/api/runs/{run_id}/delete", {})
    assert status == 200
    assert res["ok"] is True
    status, _ = _post_status(dserver, f"/api/runs/{run_id}/delete", {})
    assert status == 409


def test_not_found_shapes(dserver):
    for path in ("/api/runs/nope", "/api/runs/nope/live", "/api/runs/nope/log"):
        try:
            urllib.request.urlopen(dserver + path, timeout=10)
            assert False, f"expected 404 for {path}"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    status, _ = _post_status(dserver, "/api/runs/nope/pin", {})
    assert status == 404
    # path traversal in the id is rejected
    try:
        urllib.request.urlopen(dserver + "/api/runs/..%2F..%2Fetc", timeout=10)
        assert False
    except urllib.error.HTTPError as exc:
        assert exc.code == 404


def test_log_file_and_live_endpoints(dserver):
    _, run = _post(dserver, "/api/runs", {"idea": "تجربة الملفات"})
    run_id = run["id"]
    assert _wait_done(dserver, run_id) == "done"

    log = _get(dserver, f"/api/runs/{run_id}/log")
    assert "log" in log

    live = _get(dserver, f"/api/runs/{run_id}/live")
    assert "stage" in live

    # state.json is servable through the file endpoint
    f = _get(dserver, f"/api/runs/{run_id}/file?p=state.json")
    assert f["path"] == "state.json"
    assert json.loads(f["content"])["idea"] == "تجربة الملفات"
    # traversal is blocked
    try:
        urllib.request.urlopen(dserver + f"/api/runs/{run_id}/file?p=../../wukala.config.json", timeout=10)
        assert False
    except urllib.error.HTTPError as exc:
        assert exc.code == 404


def test_export_zip_and_diff_guard(dserver):
    _, run = _post(dserver, "/api/runs", {"idea": "تجربة التصدير"})
    run_id = run["id"]
    assert _wait_done(dserver, run_id) == "done"

    with urllib.request.urlopen(dserver + f"/api/runs/{run_id}/export", timeout=15) as resp:
        assert resp.headers["Content-Type"] == "application/zip"
        body = resp.read()
    zf = zipfile.ZipFile(io.BytesIO(body))
    names = zf.namelist()
    assert any(n.endswith("state.json") for n in names)
    assert all("__pycache__" not in n for n in names)

    # diff with an invalid attempt is a 400
    try:
        urllib.request.urlopen(dserver + f"/api/runs/{run_id}/diff?attempt=99", timeout=10)
        assert False
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
