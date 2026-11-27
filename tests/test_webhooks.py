"""M37: webhook notifications when a run reaches a final state."""
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wukala.config import Config, load_config
from wukala.notify import build_payload, notify_run_finished, valid_webhook_url
from wukala.ops import CompanyOps
from wukala.state import RunState


class _Receiver:
    def __init__(self):
        self.payloads = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                outer.payloads.append(json.loads(self.rfile.read(length).decode()))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_port}/hook"


def _ops(tmp_path, notifications):
    cfg = load_config(tmp_path / "missing.json")
    cfg.raw["notifications"] = notifications
    return CompanyOps(cfg, "mock", tmp_path / "runs")


def _wait_run(ops, run_id, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = RunState.load(ops.runs_root / run_id)
        if state.status in ("done", "failed", "canceled"):
            return state
        time.sleep(0.5)
    raise AssertionError("run did not finish")


def test_url_validation():
    assert valid_webhook_url("http://127.0.0.1:9000/hook")
    assert valid_webhook_url("https://example.com/x")
    assert not valid_webhook_url("ftp://example.com")
    assert not valid_webhook_url("file:///etc/passwd")
    assert not valid_webhook_url("not a url")
    assert not valid_webhook_url("")


def test_webhook_fires_on_run_completion(tmp_path):
    receiver = _Receiver()
    ops = _ops(tmp_path, {"webhook_url": receiver.url, "webhook_events": ["done", "failed"]})
    run_id = ops.start_run("فكرة للويب هوك")
    state = _wait_run(ops, run_id)
    deadline = time.time() + 10
    while not receiver.payloads and time.time() < deadline:
        time.sleep(0.2)
    assert len(receiver.payloads) == 1
    payload = receiver.payloads[0]
    assert payload["event"] == "run_finished"
    assert payload["run_id"] == run_id
    assert payload["status"] == state.status
    assert payload["idea"] == "فكرة للويب هوك"
    assert "tokens" in payload and "finished_at" in payload


def test_webhook_event_filter_skips_other_states(tmp_path):
    receiver = _Receiver()
    # only "canceled" subscribed: a normal done/failed run sends nothing
    ops = _ops(tmp_path, {"webhook_url": receiver.url, "webhook_events": ["canceled"]})
    run_id = ops.start_run("فكرة بدون إشعار")
    _wait_run(ops, run_id)
    time.sleep(1.5)
    assert receiver.payloads == []


def test_dead_webhook_never_breaks_run(tmp_path):
    ops = _ops(tmp_path, {"webhook_url": "http://127.0.0.1:1/hook", "webhook_timeout": 1})
    run_id = ops.start_run("فكرة مع ويب هوك ميت")
    state = _wait_run(ops, run_id)
    assert state.status in ("done", "failed")


def test_update_config_validates_webhook(tmp_path):
    cfg = load_config(tmp_path / "missing.json")
    cfg.path = tmp_path / "wukala.config.json"
    ops = CompanyOps(cfg, "mock", tmp_path / "runs")
    ops.update_config({"notifications": {"webhook_url": "https://hooks.example.com/x"}})
    assert ops.config.raw["notifications"]["webhook_url"] == "https://hooks.example.com/x"
    with pytest.raises(ValueError):
        ops.update_config({"notifications": {"webhook_url": "ftp://bad"}})
    with pytest.raises(ValueError):
        ops.update_config({"notifications": {"webhook_events": ["exploded"]}})
    # rejected writes never touched the file
    saved = json.loads(cfg.path.read_text(encoding="utf-8"))
    assert saved["notifications"]["webhook_url"] == "https://hooks.example.com/x"


def test_config_view_exposes_notifications(tmp_path, monkeypatch):
    import threading as th
    import urllib.request as ur

    from wukala.dj.runner import make_dj_server

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    cfg.path = tmp_path / "wukala.config.json"
    httpd = make_dj_server(cfg, "mock", "127.0.0.1", 0, tmp_path / "runs")
    th.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    try:
        with ur.urlopen(base + "/api/config", timeout=10) as resp:
            data = json.loads(resp.read().decode())
        assert data["notifications"]["webhook_url"] == ""
        assert data["notifications"]["webhook_events"] == ["done", "failed"]
        req = ur.Request(
            base + "/api/config",
            data=json.dumps({"notifications": {"webhook_url": "gopher://x"}}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            ur.urlopen(req, timeout=10)
        assert excinfo.value.code == 400
    finally:
        httpd.shutdown()
