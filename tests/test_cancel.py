import threading
import time

import pytest

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


def make_pipeline(tmp_path, monkeypatch, llm=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    return Pipeline(cfg, llm or MockLLM(), runs_root=tmp_path / "runs")


def test_cancel_marker_stops_run_at_stage_boundary(tmp_path, monkeypatch):
    calls = {"n": 0}

    def responder(system, messages):
        calls["n"] += 1
        if calls["n"] == 1:
            # after the first stage's LLM call, request cancellation
            runs = sorted(tmp_path.glob("runs/*/"))
            assert runs, "run dir should exist by the first stage"
            (runs[0] / "CANCEL").touch()
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, monkeypatch, llm=MockLLM(responder))
    state = pipe.start("فكرة هتتلغي")
    assert state.status == "canceled"
    assert state.stages["research"].status == "done"
    # the next stage never started
    assert state.stages.get("plan") is None or state.stages["plan"].status in (
        "pending",
        "failed",
    )
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ألغيت التشغيلة" in log


def test_cancel_endpoint_and_guards(tmp_path, monkeypatch):
    import json
    import urllib.error
    import urllib.request

    from wukala.web import CompanyServer

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    srv = CompanyServer(("127.0.0.1", 0), cfg, "mock", tmp_path / "runs")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        def post(path):
            req = urllib.request.Request(
                base + path,
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status
            except urllib.error.HTTPError as e:
                return e.code

        assert post("/api/runs/no-such/cancel") == 404

        # a finished run is not active -> 409
        run_id = srv.start_run("تشغيلة هتخلص")
        deadline = time.time() + 60
        while time.time() < deadline:
            with urllib.request.urlopen(
                base + f"/api/runs/{run_id}", timeout=10
            ) as resp:
                if json.loads(resp.read())["status"] in ("done", "failed"):
                    break
            time.sleep(0.5)
        assert post(f"/api/runs/{run_id}/cancel") == 409

        # a manually-tracked active run gets its marker
        hold = threading.Event()
        worker = threading.Thread(target=hold.wait, daemon=True)
        worker.start()
        srv.active["fake-run"] = worker
        run_dir = tmp_path / "runs" / "fake-run"
        run_dir.mkdir(parents=True)
        (run_dir / "state.json").write_text("{}", encoding="utf-8")
        assert srv.cancel_run("fake-run") is True
        assert (run_dir / "CANCEL").exists()
        hold.set()
    finally:
        srv.shutdown()
