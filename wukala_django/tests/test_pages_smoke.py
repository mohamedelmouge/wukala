"""Every page renders, with an empty database and with hand-edited rows.

Probed first, then kept: a template that reads a field the row does not have
turns a page into a 500, and the original's own history has that exact bug
(M158 - null idea, null timestamps, null token counts). This walks the pages a
person actually opens.
"""
import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Client, Idea, QueueItem, Run, Schedule, Stage

PAGES = [
    "/",
    "/app/",
    "/app/queue/",
    "/app/schedules/",
    "/app/ideas/",
    "/app/clients/",
    "/app/doctor/",
    "/app/onboarding/",
    "/app/cleanup/",
]


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        "mona", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


def test_every_page_renders_on_an_empty_database(client_logged):
    for path in PAGES:
        resp = client_logged.get(path)
        assert resp.status_code == 200, path


def test_every_page_renders_with_half_filled_rows(client_logged, user, tmp_path):
    run_dir = tmp_path / "runs" / "r1"
    run_dir.mkdir(parents=True)
    run = Run.objects.create(
        run_id="r1", idea="", status="weird", owner=user, run_dir=str(run_dir)
    )
    Stage.objects.create(run=run, key="research", status="weird")
    Client.objects.create(name="", public_id="cl1")
    Idea.objects.create(text="")
    QueueItem.objects.create(idea="", status="weird")
    Schedule.objects.create(idea="", every_minutes=0, next_fire="2000-01-01T00:00:00Z")
    for path in PAGES:
        assert client_logged.get(path).status_code == 200, path


def test_a_run_page_renders_for_a_half_filled_run(client_logged, user, tmp_path):
    run_dir = tmp_path / "runs" / "r2"
    run_dir.mkdir(parents=True)
    Run.objects.create(run_id="r2", idea="", status="weird", owner=user, run_dir=str(run_dir))
    assert client_logged.get("/app/runs/r2/").status_code == 200


def test_an_unknown_run_page_is_404_not_500(client_logged):
    assert client_logged.get("/app/runs/nope/").status_code == 404
