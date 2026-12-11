"""The first-run checklist and client templates (ported from
tests/test_onboarding.py and tests/test_client_templates.py).

The onboarding payload is the six-step checklist the page shows: config file,
model server, model, first run started, first run done, first client. In demo
mode (the mock provider) the endpoint and model steps pass without Ollama.

Client templates are the saved briefs a client starts from: trimmed, empties
dropped, capped at twelve of 300 characters, kept when the edit omits them, and
cleared by an explicit empty list.
"""
import json
import time

import pytest
from django.contrib.auth import get_user_model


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


def _steps(data):
    return {s["key"]: s for s in data["steps"]}


# -- onboarding ------------------------------------------------------------


def test_onboarding_fresh_mock_server(client_logged, settings, tmp_path):
    cfg_path = tmp_path / "wukala.config.json"  # does not exist yet
    settings.WUKALA_CONFIG = str(cfg_path)
    data = client_logged.get("/api/onboarding").json()
    assert data["demo"] is True
    assert data["total"] == 6
    steps = _steps(data)
    assert set(steps) == {
        "config", "endpoint", "model", "first_run", "first_done", "first_client",
    }
    # demo mode: endpoint and model checks pass without Ollama
    assert steps["endpoint"]["done"] is True
    assert steps["model"]["done"] is True
    # nothing set up yet
    assert steps["config"]["done"] is False
    assert steps["first_run"]["done"] is False
    assert steps["first_done"]["done"] is False
    assert steps["first_client"]["done"] is False
    assert data["all_done"] is False
    # every step carries an Arabic label and hint
    for step in data["steps"]:
        assert step["label"] and step["hint"]


def test_onboarding_progresses(client_logged, settings, tmp_path):
    cfg_path = tmp_path / "wukala.config.json"
    settings.WUKALA_CONFIG = str(cfg_path)
    # write the config file
    cfg_path.write_text(json.dumps({"models": {"default": "x"}}), encoding="utf-8")
    # add a client
    resp = client_logged.post(
        "/api/clients", data={"name": "أحمد"}, content_type="application/json"
    )
    assert resp.status_code in (200, 201)
    # run one idea to completion
    resp = client_logged.post(
        "/api/runs", data={"idea": "تطبيق تجريبي"}, content_type="application/json"
    )
    assert resp.status_code in (200, 201)
    run_id = resp.json()["id"]
    deadline = time.time() + 90
    while time.time() < deadline:
        if client_logged.get(f"/api/runs/{run_id}").json()["status"] in ("done", "failed"):
            break
        time.sleep(0.2)
    data = client_logged.get("/api/onboarding").json()
    steps = _steps(data)
    assert steps["config"]["done"] is True
    assert steps["first_client"]["done"] is True
    assert steps["first_run"]["done"] is True
    assert steps["first_done"]["done"] is True
    assert data["all_done"] is True
    assert data["done_count"] == data["total"]


def test_onboarding_openai_unreachable(client_logged, settings, tmp_path):
    # a closed port -> a fast connection refused, so the endpoint step fails
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(
        json.dumps({"endpoint": {"base_url": "http://127.0.0.1:9/v1"}}),
        encoding="utf-8",
    )
    settings.WUKALA_CONFIG = str(cfg_path)
    settings.WUKALA_PROVIDER = "openai"
    data = client_logged.get("/api/onboarding").json()
    assert data["demo"] is False
    steps = _steps(data)
    assert steps["endpoint"]["done"] is False
    assert steps["model"]["done"] is False
    assert "ollama" in steps["endpoint"]["hint"].lower()
    assert data["all_done"] is False


# -- client templates ------------------------------------------------------


def test_client_templates_saved_and_returned(client_logged):
    templates = ["تطبيق حجز مواعيد", "  نظام متابعة مرضى  ", ""]
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"name": "أحمد", "templates": templates}),
        content_type="application/json",
    )
    assert resp.status_code in (200, 201)
    client = resp.json()
    # trimmed, empties dropped
    assert client["templates"] == ["تطبيق حجز مواعيد", "نظام متابعة مرضى"]
    clients = client_logged.get("/api/clients").json()["clients"]
    assert clients[0]["templates"] == ["تطبيق حجز مواعيد", "نظام متابعة مرضى"]


def test_client_templates_preserved_when_omitted(client_logged):
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"name": "أحمد", "templates": ["قالب أول"]}),
        content_type="application/json",
    )
    client = resp.json()
    # edit notes only, no templates key -> templates kept
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"id": client["id"], "name": "أحمد", "notes": "ملاحظة"}),
        content_type="application/json",
    )
    assert resp.json()["templates"] == ["قالب أول"]
    # explicit empty list clears them
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"id": client["id"], "name": "أحمد", "templates": []}),
        content_type="application/json",
    )
    assert resp.json()["templates"] == []


def test_client_templates_capped_and_non_list_ignored(client_logged):
    many = [f"قالب {i}" for i in range(30)]
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"name": "سامي", "templates": many}),
        content_type="application/json",
    )
    assert len(resp.json()["templates"]) == 12
    # a non-list value resets to empty rather than crashing
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"name": "سامي", "templates": "مش قائمة"}),
        content_type="application/json",
    )
    assert resp.json()["templates"] == []
    # overlong entries are truncated to 300 characters
    resp = client_logged.post(
        "/api/clients",
        data=json.dumps({"name": "سامي", "templates": ["x" * 500]}),
        content_type="application/json",
    )
    assert len(resp.json()["templates"][0]) == 300
