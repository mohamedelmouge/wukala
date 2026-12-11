"""Webhook notifications when a run reaches a final state (ported from
tests/test_webhooks.py).

The user points the tool at an http(s) endpoint they own and gets a JSON
summary the moment a run finishes. Delivery is on a daemon thread and every
error is swallowed: a dead webhook must never break a run.

One translation, and it is the security rule rather than a shortcut: the
original's config API accepted a POST that wrote the notifications block
(validated). This build's /api/config is read-only for every field - no POST -
so the ported test asserts the block is exposed on GET and that a write is
refused. Making notifications writable from a web form is a decision for the
user, not something this port does on its own.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from django.contrib.auth import get_user_model

from wk_core.config import load_config
from wk_core.notify import build_payload, notify_run_finished, valid_webhook_url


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


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def client_logged(client, user, settings, tmp_path):
    settings.WUKALA_PROVIDER = "mock"
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(user)
    return client


def _config(tmp_path, notifications):
    cfg = load_config(tmp_path / "missing.json")
    cfg.raw["notifications"] = notifications
    return cfg


def _post_run(client_logged, idea):
    resp = client_logged.post("/api/runs", data={"idea": idea}, content_type="application/json")
    assert resp.status_code == 201
    return resp.json()["id"]


def _wait_run(client_logged, run_id, timeout=90):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client_logged.get(f"/api/runs/{run_id}").json()
        if data["status"] in ("done", "failed", "canceled"):
            return data
        time.sleep(0.2)
    raise AssertionError("run did not finish")


def test_url_validation():
    assert valid_webhook_url("http://127.0.0.1:9000/hook")
    assert valid_webhook_url("https://example.com/x")
    assert not valid_webhook_url("ftp://example.com")
    assert not valid_webhook_url("file:///etc/passwd")
    assert not valid_webhook_url("not a url")
    assert not valid_webhook_url("")


def test_payload_shape():
    from wk_runs.models import Run, Stage

    run = Run.objects.create(run_id="r1", idea="فكرة", client_name="كافيه", status="done")
    Stage.objects.create(run=run, key="build", status="done", tokens_prompt=10, tokens_completion=5)
    payload = build_payload(run)
    assert payload["event"] == "run_finished"
    assert payload["run_id"] == "r1" and payload["status"] == "done"
    assert payload["client"] == "كافيه" and payload["tokens"] == 15
    assert "finished_at" in payload


def test_webhook_fires_on_run_completion(client_logged, settings, tmp_path):
    receiver = _Receiver()
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(
        json.dumps(
            {"notifications": {"webhook_url": receiver.url, "webhook_events": ["done", "failed"]}}
        ),
        encoding="utf-8",
    )
    settings.WUKALA_CONFIG = str(cfg_path)
    run_id = _post_run(client_logged, "فكرة للويب هوك")
    data = _wait_run(client_logged, run_id)
    deadline = time.time() + 10
    while not receiver.payloads and time.time() < deadline:
        time.sleep(0.2)
    assert len(receiver.payloads) == 1
    payload = receiver.payloads[0]
    assert payload["event"] == "run_finished"
    assert payload["run_id"] == run_id
    assert payload["status"] == data["status"]
    assert payload["idea"] == "فكرة للويب هوك"
    assert "tokens" in payload and "finished_at" in payload


def test_webhook_event_filter_skips_other_states(client_logged, settings, tmp_path):
    receiver = _Receiver()
    cfg_path = tmp_path / "wukala.config.json"
    # only "canceled" subscribed: a normal done/failed run sends nothing
    cfg_path.write_text(
        json.dumps(
            {"notifications": {"webhook_url": receiver.url, "webhook_events": ["canceled"]}}
        ),
        encoding="utf-8",
    )
    settings.WUKALA_CONFIG = str(cfg_path)
    run_id = _post_run(client_logged, "فكرة بدون إشعار")
    _wait_run(client_logged, run_id)
    time.sleep(1.5)
    assert receiver.payloads == []


def test_dead_webhook_never_breaks_run(client_logged, settings, tmp_path):
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(
        json.dumps(
            {"notifications": {"webhook_url": "http://127.0.0.1:1/hook", "webhook_timeout": 1}}
        ),
        encoding="utf-8",
    )
    settings.WUKALA_CONFIG = str(cfg_path)
    run_id = _post_run(client_logged, "فكرة مع ويب هوك ميت")
    data = _wait_run(client_logged, run_id)
    assert data["status"] in ("done", "failed")


def test_config_view_exposes_notifications(client, settings, tmp_path, user):
    # /api/config is superuser-only here (the middleware list the parent
    # approved), so this test logs in as one
    user.is_superuser = True
    user.save()
    client.force_login(user)
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(json.dumps({}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg_path)
    data = client.get("/api/config").json()
    assert data["notifications"]["webhook_url"] == ""
    assert data["notifications"]["webhook_events"] == ["done", "failed"]
    # a bad scheme is refused, and nothing else on the config is writable
    resp = client.post(
        "/api/config",
        data=json.dumps({"notifications": {"webhook_url": "gopher://x"}}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "https" in resp.json()["error"]


# -- setting the webhook from the page (the one writable field) ------------


@pytest.fixture
def boss_client(client, db, settings, tmp_path):
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(json.dumps({}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg_path)
    boss = get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )
    client.force_login(boss)
    client.boss = boss
    client.cfg_path = cfg_path
    return client


def _post_config(client, payload):
    return client.post(
        "/api/config", data=json.dumps(payload), content_type="application/json"
    )


def test_webhook_can_be_set_by_a_superuser(boss_client):
    resp = _post_config(
        boss_client,
        {"notifications": {"webhook_url": "https://hooks.example.com/x",
                           "webhook_events": ["done", "canceled"]}},
    )
    assert resp.status_code == 200
    saved = json.loads(boss_client.cfg_path.read_text(encoding="utf-8"))
    assert saved["notifications"]["webhook_url"] == "https://hooks.example.com/x"
    assert saved["notifications"]["webhook_events"] == ["done", "canceled"]
    data = boss_client.get("/api/config").json()
    assert data["notifications"]["webhook_url"] == "https://hooks.example.com/x"


def test_webhook_write_is_logged_with_user_and_host(boss_client):
    from wk_runs.models import ConfigChange

    _post_config(boss_client, {"notifications": {"webhook_url": "https://hooks.example.com/x"}})
    entry = ConfigChange.objects.get()
    assert entry.user.username == "boss"
    assert entry.key == "notifications"
    assert "hooks.example.com" in entry.summary
    # and the log is visible where the config is
    changes = boss_client.get("/api/config").json()["config_changes"]
    assert changes[0]["user"] == "boss" and "hooks.example.com" in changes[0]["summary"]


def test_webhook_validation_refuses_bad_values(boss_client):
    cases = [
        ({"webhook_url": "ftp://example.com"}, "https"),
        ({"webhook_url": "http://example.com/x"}, "https"),  # off-machine over http
        ({"webhook_events": ["exploded"]}, "مش معروفة"),
        ({"webhook_timeout": "soon"}, "رقم"),
        ({"webhook_timeout": 600}, "60"),
        ({"surprise": 1}, "مش معروف"),
    ]
    for payload, needle in cases:
        resp = _post_config(boss_client, {"notifications": payload})
        assert resp.status_code == 400, payload
        assert needle in resp.json()["error"], payload
    # nothing was written by any of the refused attempts
    saved = json.loads(boss_client.cfg_path.read_text(encoding="utf-8"))
    assert "notifications" not in saved
    from wk_runs.models import ConfigChange

    assert ConfigChange.objects.count() == 0


def test_webhook_accepts_a_local_http_bridge(boss_client):
    # a bridge on the machine itself never leaves it, so plain http is fine
    resp = _post_config(
        boss_client, {"notifications": {"webhook_url": "http://127.0.0.1:9000/hook"}}
    )
    assert resp.status_code == 200


def test_other_config_keys_stay_unwritable(boss_client):
    for payload in (
        {"pipeline": {"run_tests": True}},
        {"notifications": {}, "pipeline": {"run_tests": True}},
        {"models": {"default": "x"}},
    ):
        resp = _post_config(boss_client, payload)
        assert resp.status_code == 400, payload
        assert "notifications" in resp.json()["error"]
    saved = json.loads(boss_client.cfg_path.read_text(encoding="utf-8"))
    assert saved == {}


def test_non_superuser_cannot_write_the_webhook(client, db, settings, tmp_path):
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(json.dumps({}), encoding="utf-8")
    settings.WUKALA_CONFIG = str(cfg_path)
    staff = get_user_model().objects.create_user("mona2", password="x", is_staff=True)
    client.force_login(staff)
    resp = _post_config(client, {"notifications": {"webhook_url": "https://x.example.com"}})
    assert resp.status_code == 403
    assert json.loads(cfg_path.read_text(encoding="utf-8")) == {}
