"""Login, staff access and per-user ownership of runs."""
from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache

from wk_runs.models import Run


@pytest.fixture
def users(db):
    User = get_user_model()
    return {
        "boss": User.objects.create_superuser("boss", "", "s3cret-pass-1"),
        "staff": User.objects.create_user("staff", "", "s3cret-pass-2", is_staff=True),
        "other": User.objects.create_user("other", "", "s3cret-pass-3", is_staff=True),
        "plain": User.objects.create_user("plain", "", "s3cret-pass-4"),
    }


def test_anonymous_browser_is_sent_to_the_login_page(client):
    resp = client.get("/app/")
    assert resp.status_code == 302
    assert resp["Location"].startswith("/accounts/login/")


def test_anonymous_api_call_gets_json_401(client):
    resp = client.get("/api/runs")
    assert resp.status_code == 401
    assert resp.json()["error"] == "login required"


def test_login_page_renders(client):
    resp = client.get("/accounts/login/")
    assert resp.status_code == 200
    assert "دخول" in resp.content.decode("utf-8")


def test_wrong_password_locks_out_after_five_tries(client, users):
    cache.clear()
    for _ in range(5):
        resp = client.post("/accounts/login/", {"username": "staff", "password": "wrong"})
        assert resp.status_code == 200
    resp = client.post("/accounts/login/", {"username": "staff", "password": "s3cret-pass-2"})
    assert resp.status_code == 429


def test_right_password_logs_in(client, users):
    cache.clear()
    resp = client.post("/accounts/login/", {"username": "staff", "password": "s3cret-pass-2"})
    assert resp.status_code == 302
    assert resp["Location"] == "/app/"
    assert client.get("/app/").status_code == 200


def test_non_staff_user_is_refused(client, users):
    client.force_login(users["plain"])
    assert client.get("/app/").status_code == 403


def test_staff_sees_only_own_runs(client, users):
    mine = Run.objects.create(run_id="r-mine", idea="فكرتي", owner=users["staff"])
    theirs = Run.objects.create(run_id="r-theirs", idea="فكرة تانية", owner=users["other"])
    client.force_login(users["staff"])
    body = client.get("/app/").content.decode("utf-8")
    assert "فكرتي" in body
    assert "فكرة تانية" not in body
    assert client.get(f"/app/runs/{mine.run_id}/").status_code == 200
    assert client.get(f"/app/runs/{theirs.run_id}/").status_code == 404


def test_superuser_sees_every_run(client, users):
    theirs = Run.objects.create(run_id="r-theirs", idea="فكرة تانية", owner=users["other"])
    client.force_login(users["boss"])
    assert client.get(f"/app/runs/{theirs.run_id}/").status_code == 200


def test_logout_requires_post(client, users):
    client.force_login(users["staff"])
    assert client.get("/accounts/logout/").status_code == 405
    assert client.post("/accounts/logout/").status_code == 302
