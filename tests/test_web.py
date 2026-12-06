import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline
from wukala.web import CompanyServer


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    # one finished run to look at
    Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("فكرة تجريبية")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as resp:
        return resp.status, resp.read().decode("utf-8")


def get_json(base, path):
    status, body = get(base, path)
    return status, json.loads(body)


def test_index_serves_the_spa(server):
    base, _ = server
    status, body = get(base, "/")
    assert status == 200
    assert 'id="root"' in body
    assert "/static/app.js" in body


def test_static_assets_served_and_traversal_blocked(server):
    base, _ = server
    for asset in ("app.js", "style.css"):
        status, body = get(base, f"/static/{asset}")
        assert status == 200
        assert len(body) > 100
    with pytest.raises(urllib.error.HTTPError) as exc:
        get(base, "/static/../web.py")
    assert exc.value.code == 404


def test_api_lists_runs(server):
    base, _ = server
    status, data = get_json(base, "/api/runs")
    assert status == 200
    assert len(data["runs"]) == 1
    run = data["runs"][0]
    assert run["idea"] == "فكرة تجريبية"
    assert run["status"] == "done"
    assert run["stages_done"] == run["stages_total"] == 9


def test_api_run_detail(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, data = get_json(base, f"/api/runs/{run_id}")
    assert status == 200
    assert data["status"] == "done"
    assert len(data["stages"]) == 9
    titles = {s["title_ar"] for s in data["stages"]}
    assert "البحث" in titles and "تقرير العميل" in titles
    assert any(s["role_title_ar"] == "المطور" for s in data["stages"])
    assert "main.py" in data["deliverable"]
    assert data["report"] is True


def test_api_file_view_and_traversal_blocked(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, data = get_json(base, f"/api/runs/{run_id}/file?p=deliverable/main.py")
    assert status == 200
    assert "hello from wukala" in data["content"]
    for bad in ("../../etc/passwd", "..%2F..%2Fetc%2Fpasswd", "/etc/passwd"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            get(base, f"/api/runs/{run_id}/file?p={bad}")
        assert exc.value.code == 404


def test_api_unknown_run_is_404(server):
    base, _ = server
    with pytest.raises(urllib.error.HTTPError) as exc:
        get(base, "/api/runs/nope")
    assert exc.value.code == 404


def test_api_post_starts_a_run(server):
    base, tmp_path = server
    body = json.dumps({"idea": "مشروع جديد"}).encode()
    req = urllib.request.Request(
        base + "/api/runs",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 201
        run_id = json.loads(resp.read().decode())["id"]
    # wait for the background run to finish (mock is instant)
    for _ in range(50):
        _, data = get_json(base, f"/api/runs/{run_id}")
        if data["status"] == "done":
            break
        time.sleep(0.1)
    else:
        raise AssertionError("run did not finish in time")


def test_api_post_requires_idea(server):
    base, _ = server
    req = urllib.request.Request(
        base + "/api/runs",
        data=json.dumps({"idea": "  "}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 400


def test_api_health_mock(server):
    base, _ = server
    status, data = get_json(base, "/api/health")
    assert status == 200
    assert data["provider"] == "mock" and data["reachable"] is True


def test_api_activity_log(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    status, data = get_json(base, f"/api/runs/{run_id}/log")
    assert status == 200
    assert "بدأ" in data["log"] and "خلص" in data["log"]
    assert "التشغيلة خلصت بنجاح" in data["log"]


def test_api_activity_log_survives_non_utf8_bytes(server):
    # M151: one stray byte in the activity log (a redirected console write,
    # a half-written line) used to 500 the whole run page
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    log = tmp_path / "runs" / run_id / "00-activity.log"
    log.write_bytes(log.read_bytes() + b"\n\xff\xfe broken \x80\n")
    status, data = get_json(base, f"/api/runs/{run_id}/log")
    assert status == 200
    assert "broken" in data["log"]


def test_api_tokens_and_durations(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    _, data = get_json(base, f"/api/runs/{run_id}")
    assert data["tokens"] > 0
    assert data["duration"] >= 0
    build = next(s for s in data["stages"] if s["key"] == "build")
    assert build["tokens_prompt"] > 0
    assert build["started_at"] and build["finished_at"]


def test_config_view_and_update(tmp_path, monkeypatch):
    """Models/roles/endpoint writable via API; pipeline section is not."""
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"run_tests": False}}))
    cfg = load_config(cfg_file)
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        _, view = get_json(base, "/api/config")
        assert "models" in view and "endpoint" in view
        assert view["pipeline_readonly"]["run_tests"] is False
        body = json.dumps(
            {
                "models": {"default": "qwen2.5-coder:7b"},
                "roles": {"dev": {"model": "default"}},
                "endpoint": {"base_url": "http://192.168.1.5:11434/v1"},
                "pipeline": {"run_tests": True},  # must be ignored
            }
        ).encode()
        req = urllib.request.Request(
            base + "/api/config",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200
        saved = json.loads(cfg_file.read_text(encoding="utf-8"))
        assert saved["models"]["default"] == "qwen2.5-coder:7b"
        assert saved["roles"]["dev"]["model"] == "default"
        assert saved["endpoint"]["base_url"] == "http://192.168.1.5:11434/v1"
        assert saved["pipeline"]["run_tests"] is False  # untouched
        assert cfg.model_for("dev") == "qwen2.5-coder:7b"  # live config updated
    finally:
        srv.shutdown()


def test_resume_and_delete_guards(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    body = json.dumps({}).encode()
    # a finished run cannot be resumed
    req = urllib.request.Request(base + f"/api/runs/{run_id}/resume", data=body, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 409
    # but it can be deleted
    req = urllib.request.Request(base + f"/api/runs/{run_id}/delete", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
    assert not (tmp_path / "runs" / run_id).exists()


def test_download_deliverable_zip(server):
    base, tmp_path = server
    run_id = next((tmp_path / "runs").iterdir()).name
    with urllib.request.urlopen(base + f"/api/runs/{run_id}/download", timeout=10) as resp:
        assert resp.status == 200
        assert resp.headers["Content-Type"] == "application/zip"
        data = resp.read()
    import io
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "deliverable/main.py" in names


@pytest.mark.parametrize(
    "payload",
    [b"[1, 2, 3]", b"\xff\xfe\x00bad", b"123", b"x" * (1024 * 1024 + 10)],
)
def test_api_post_rejects_unusable_bodies_with_400(server, payload):
    # M144: list/number JSON, non-UTF-8 bytes and an oversized body are a
    # plain 400, never a 500 or an unbounded read.
    base, _ = server
    req = urllib.request.Request(
        base + "/api/runs", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    # An oversized body is refused before it is read, so the server may
    # close the socket while the client is still sending: that race shows
    # up as a reset/broken pipe instead of the 400. Both mean "refused".
    try:
        urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as exc:
        assert exc.code == 400
    except (ConnectionError, urllib.error.URLError):
        assert len(payload) > 1024 * 1024
    else:
        raise AssertionError("request was accepted")


def test_corrupt_state_does_not_break_run_list(server):
    # M145: one truncated state.json must not 500 GET /api/runs.
    base, tmp_path = server
    bad = tmp_path / "runs" / "corrupt-run"
    bad.mkdir(parents=True)
    (bad / "state.json").write_text("{trunc", encoding="utf-8")
    code, data = get_json(base, "/api/runs")
    assert code == 200 and isinstance(data["runs"], list)
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(base + "/api/runs/corrupt-run", timeout=10)
    assert exc.value.code == 404


def test_queue_rejects_unknown_stack_with_400(server):
    # M146: validated at enqueue, not a background-thread traceback.
    base, tmp_path = server
    req = urllib.request.Request(
        base + "/api/queue",
        data=json.dumps({"idea": "فكرة", "stack": "bogus-stack"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 400
    assert not (tmp_path / "wukala.queue.json").exists()


def test_bad_state_fields_do_not_break_the_dashboard(server):
    # M158: null idea / created_at / stage token counts in a hand-edited
    # state.json used to 500 the runs list, the search filter, the stats and
    # the digest
    base, tmp_path = server
    bad = tmp_path / "runs" / "20261206-120000-bad111"
    bad.mkdir()
    (bad / "state.json").write_text(
        json.dumps(
            {
                "run_id": bad.name,
                "idea": None,
                "created_at": None,
                "runs_root": str(tmp_path / "runs"),
                "status": None,
                "client_name": None,
                "stages": {
                    "build": {
                        "stage": "build",
                        "role": "dev",
                        "model": "m",
                        "status": "done",
                        "attempts": 1,
                        "tokens_prompt": None,
                        "tokens_completion": None,
                        "started_at": None,
                        "finished_at": None,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    for path in ("/api/runs", "/api/runs?q=zzz", "/api/stats", "/api/digest"):
        status, _ = get_json(base, path)
        assert status == 200, path

