"""Hostile sizes: the API answers JSON even when Django refuses the body.

Found by probing the API with bad input: a body over Django's upload limit
came back as an HTML 400 page, while every other refusal is JSON, so a JSON
client crashed on it. Django's limit itself is unchanged and still does the
refusing - only the shape of the answer changed.

The run start is stubbed here on purpose: these tests are about what the API
accepts, and a real background run would keep executing after the test ends
and leak process-wide state into whatever runs next.

Note on what is deliberately NOT here: the idea has no length limit of its
own, because the original build had none and this rebuild keeps the same
features. A very long idea does fill the model's context on every stage, and
that is recorded in PORTING.md as a possible opt-in safeguard for Mohamed to
approve, not something added on the rebuild's own authority.
"""
import json

import pytest
from django.conf import settings as dj
from django.contrib.auth import get_user_model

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
def started(monkeypatch):
    """Record what the API handed to the run starter, without running it."""
    calls = []

    def fake_start(idea="", client_name="", client="", stack="", owner=None,
                   resume_run_id="", provider="", on_done=None):
        run = Run.objects.create(idea=idea, status="running", owner=owner, run_dir="")
        calls.append(idea)
        return run

    monkeypatch.setattr("wk_web.api.start_run_background", fake_start)
    monkeypatch.setattr("wk_web.views.start_run_background", fake_start)
    return calls


def test_a_body_over_the_upload_limit_is_json_not_an_html_page(client_logged, monkeypatch):
    monkeypatch.setattr(dj, "DATA_UPLOAD_MAX_MEMORY_SIZE", 1024)
    resp = client_logged.post(
        "/api/runs", data=b"x" * 4096, content_type="application/json"
    )
    assert resp.status_code == 400
    assert resp["Content-Type"].startswith("application/json")
    assert resp.json()["error"]


def test_the_limit_is_still_djangos_and_it_still_refuses(client_logged, started, monkeypatch):
    """A body just under the limit is parsed normally, one over is refused."""
    monkeypatch.setattr(dj, "DATA_UPLOAD_MAX_MEMORY_SIZE", 4096)
    ok = client_logged.post(
        "/api/runs",
        data=json.dumps({"idea": "فكرة"}),
        content_type="application/json",
    )
    assert ok.status_code == 201  # under the limit, a normal start
    assert started == ["فكرة"]
    over = client_logged.post(
        "/api/runs", data=b"x" * 8192, content_type="application/json"
    )
    assert over.status_code == 400
    assert over["Content-Type"].startswith("application/json")


def test_a_long_idea_is_still_accepted_as_the_original_did(client_logged, started):
    """No new ceiling: the rebuild keeps the original's behaviour."""
    idea = "ف" * 200000
    resp = client_logged.post(
        "/api/runs", data=json.dumps({"idea": idea}), content_type="application/json"
    )
    assert resp.status_code == 201
    assert started == [idea]  # passed through whole, not cut
    assert Run.objects.get(run_id=resp.json()["id"]).idea == idea


def test_the_start_form_accepts_the_same_long_idea(client_logged, started):
    idea = "ف" * 200000
    resp = client_logged.post("/app/start/", {"idea": idea})
    assert resp.status_code == 302
    assert started == [idea]
