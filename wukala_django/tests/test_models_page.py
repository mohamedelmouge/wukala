"""The models screen: change which model each role uses, without a terminal.

He asked how to change the models and how to run the thing, and he does not use
a terminal, so both answers are clicks. This page is the models half: one row
per role, the models the server actually offers, a save that writes only the
`models` and `roles` blocks, and a test button that sends one small prompt.

The security line does not move: superuser only, and the pipeline switches
(run_tests, test_runner, host execution) are not reachable from this page.
"""
import json
from pathlib import Path

import pytest
from django.conf import settings as dj_settings
from django.contrib.auth import get_user_model

from wk_core.config import load_config


@pytest.fixture
def boss(client, db):
    user = get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )
    client.force_login(user)
    return client


@pytest.fixture
def cfg(tmp_path, db, monkeypatch):
    path = tmp_path / "wukala.config.json"
    path.write_text(json.dumps({"models": {"default": "qwen2.5-coder:1.5b"}}))
    monkeypatch.setattr(dj_settings, "WUKALA_CONFIG", str(path))
    monkeypatch.setattr(dj_settings, "WUKALA_PROVIDER", "mock")
    return path


def test_the_page_lists_every_role(boss, cfg):
    body = boss.get("/app/models/").content.decode()
    assert "الموديلات" in body
    for role in ("researcher", "architect", "designer", "dev", "reviewer", "reporter"):
        assert role in body
    assert 'name="role_dev"' in body


def test_a_staff_non_superuser_cannot_open_it(client, db):
    user = get_user_model().objects.create_user("staff", password="x", is_staff=True)
    client.force_login(user)
    resp = client.get("/app/models/")
    # the middleware refuses before the view runs, like every superuser page
    assert resp.status_code == 403
    assert b"role_dev" not in resp.content


def test_saving_writes_only_models_and_roles(boss, cfg):
    before = json.loads(cfg.read_text())
    before["pipeline"] = {"run_tests": False, "dev_count": 2}
    cfg.write_text(json.dumps(before))

    resp = boss.post(
        "/app/models/",
        {"action": "save", "role_dev": "qwen3.5:4b", "role_designer": "qwen3.5:4b"},
    )
    assert resp.status_code == 302
    raw = json.loads(cfg.read_text())
    assert raw["roles"]["dev"]["model"] == "qwen3.5:4b"
    assert raw["roles"]["designer"]["model"] == "qwen3.5:4b"
    # untouched
    assert raw["pipeline"] == {"run_tests": False, "dev_count": 2}
    assert raw["models"]["default"] == "qwen2.5-coder:1.5b"
    # and the pipeline now resolves the role to the new model
    assert load_config(Path(cfg)).model_for("dev") == "qwen3.5:4b"


def test_saving_records_who_changed_it(boss, cfg):
    from wk_runs.models import ConfigChange

    boss.post("/app/models/", {"action": "save", "role_qa": "qwen3.5:4b"})
    change = ConfigChange.objects.latest("id")
    assert change.key == "models"
    assert "qa" in change.summary
    assert change.user.get_username() == "boss"


def test_an_unknown_role_is_refused_whole(boss, cfg):
    before = cfg.read_text()
    resp = boss.post(
        "/app/models/", {"action": "save", "role_dev": "m", "role_hacker": "evil"}
    )
    assert resp.status_code == 302
    assert cfg.read_text() == before


def test_a_model_name_with_spaces_is_refused(boss, cfg):
    before = cfg.read_text()
    boss.post("/app/models/", {"action": "save", "role_dev": "rm -rf / ; echo"})
    assert cfg.read_text() == before


def test_the_page_cannot_touch_execution_switches(boss, cfg):
    before = cfg.read_text()
    boss.post(
        "/app/models/",
        {"action": "save", "role_dev": "m", "pipeline.run_tests": "true", "run_tests": "true"},
    )
    raw = json.loads(cfg.read_text())
    assert "pipeline" not in raw
    assert raw != json.loads(before) or "roles" in raw


def test_the_default_model_can_be_changed(boss, cfg):
    boss.post("/app/models/", {"action": "save", "models_default": "qwen3.5:4b"})
    assert json.loads(cfg.read_text())["models"]["default"] == "qwen3.5:4b"


def test_the_test_button_reports_success(boss, cfg, monkeypatch):
    from wk_core.llm import OpenAICompatibleClient

    monkeypatch.setattr(
        OpenAICompatibleClient, "chat", lambda self, model, msgs, **k: "تمام"
    )
    monkeypatch.setattr(
        OpenAICompatibleClient, "list_models", lambda self: ["qwen3.5:4b"]
    )
    resp = boss.post("/app/models/", {"action": "test", "model": "qwen3.5:4b"}, follow=True)
    body = resp.content.decode()
    assert "شغال" in body and "qwen3.5:4b" in body


def test_the_test_button_reports_failure_without_crashing(boss, cfg, monkeypatch):
    from wk_core.llm import OpenAICompatibleClient

    def boom(self, model, msgs, **k):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(OpenAICompatibleClient, "chat", boom)
    monkeypatch.setattr(OpenAICompatibleClient, "list_models", lambda self: [])
    resp = boss.post("/app/models/", {"action": "test", "model": "qwen3.5:4b"}, follow=True)
    body = resp.content.decode()
    assert "مردش" in body
