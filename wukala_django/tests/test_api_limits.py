"""Hostile sizes: the API answers JSON, and an idea has a ceiling.

Two things found by probing the API with bad input:
- a body over Django's upload limit came back as an HTML 400 page, which a
  JSON client cannot parse, while every other refusal is JSON;
- an idea had no ceiling at all: 200,000 characters were accepted, stored and
  then put into every stage's prompt.
"""
import json

import pytest
from django.conf import settings as dj
from django.contrib.auth import get_user_model

from wk_runs import ops
from wk_runs.models import Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        "mona", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def mock_provider(monkeypatch):
    monkeypatch.setattr(dj, "WUKALA_PROVIDER", "mock")


def test_a_body_over_the_upload_limit_is_json_not_an_html_page(client_logged, monkeypatch):
    monkeypatch.setattr(dj, "DATA_UPLOAD_MAX_MEMORY_SIZE", 1024)
    resp = client_logged.post(
        "/api/runs", data=b"x" * 4096, content_type="application/json"
    )
    assert resp.status_code == 400
    assert resp["Content-Type"].startswith("application/json")
    assert resp.json()["error"]


def test_an_over_long_idea_is_refused_not_silently_cut(client_logged, mock_provider):
    too_long = "ف" * (ops.MAX_RUN_IDEA_CHARS + 1)
    resp = client_logged.post(
        "/api/runs", data=json.dumps({"idea": too_long}), content_type="application/json"
    )
    assert resp.status_code == 400
    assert str(ops.MAX_RUN_IDEA_CHARS) in resp.json()["error"]
    assert Run.objects.count() == 0


def test_a_long_but_allowed_idea_still_starts(client_logged, mock_provider):
    idea = "ف" * ops.MAX_RUN_IDEA_CHARS
    resp = client_logged.post(
        "/api/runs", data=json.dumps({"idea": idea}), content_type="application/json"
    )
    assert resp.status_code == 201
    assert Run.objects.get(run_id=resp.json()["id"]).idea == idea


def test_the_start_form_refuses_the_same_way(client_logged, user):
    too_long = "ف" * (ops.MAX_RUN_IDEA_CHARS + 1)
    resp = client_logged.post("/app/start/", {"idea": too_long})
    assert resp.status_code == 302  # back to the list with a message
    assert Run.objects.count() == 0


def test_the_service_truncates_as_a_backstop(monkeypatch, tmp_path):
    """Whatever calls it, the idea that reaches the model is bounded."""
    import wk_runs.services as services

    monkeypatch.setattr(dj, "WUKALA_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(services, "make_pipeline", lambda provider: _StubPipeline(tmp_path))
    run = services.start_run_background("ف" * (ops.MAX_RUN_IDEA_CHARS + 500), provider="mock")
    assert len(run.idea) == ops.MAX_RUN_IDEA_CHARS


class _StubPipeline:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path

    def create_run(self, idea, client_name="", client="", stack="", owner=None):
        return Run.objects.create(
            idea=idea,  # stored verbatim: the truncation must come from services
            status="running",
            owner=owner,
            run_dir=str(self.tmp_path / "runs" / "stub"),
        )

    def execute(self, run):
        return run
