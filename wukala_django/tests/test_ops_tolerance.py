"""The original's tolerance on schedules and the queue, pinned.

Read while probing these endpoints: the original's `save_schedule` accepted a
non-numeric `every_minutes` (treating it as a one-shot) and did not validate
`stack`, while the queue did validate it. That asymmetry is the original's, so
it is kept - these tests exist so nobody "fixes" it into a divergence later,
and so the refusals that do exist stay put.
"""
import json

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import QueueItem, Schedule


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        "mona", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


def _post(client, path, body):
    return client.post(path, data=json.dumps(body), content_type="application/json")


def test_a_non_numeric_schedule_interval_is_a_one_shot_not_an_error(client_logged):
    resp = _post(client_logged, "/api/schedules", {"idea": "فكرة", "every_minutes": "abc"})
    assert resp.status_code == 201
    assert Schedule.objects.get().every_minutes == 0


def test_a_negative_interval_is_refused(client_logged):
    resp = _post(client_logged, "/api/schedules", {"idea": "فكرة", "every_minutes": -5})
    assert resp.status_code == 400
    assert Schedule.objects.count() == 0


def test_a_schedule_keeps_a_stack_the_queue_would_refuse(client_logged):
    """The original validated the stack at enqueue only, not on a schedule."""
    assert _post(client_logged, "/api/schedules", {"idea": "فكرة", "stack": "bogus"}).status_code == 201
    assert Schedule.objects.count() == 1
    assert _post(client_logged, "/api/queue", {"idea": "فكرة", "stack": "bogus"}).status_code == 400
    assert QueueItem.objects.count() == 0


def test_an_empty_idea_is_refused_on_both(client_logged):
    assert _post(client_logged, "/api/schedules", {"idea": "  "}).status_code == 400
    assert _post(client_logged, "/api/queue", {"idea": "  "}).status_code == 400


def test_search_refuses_an_empty_query_but_accepts_an_odd_one(client_logged):
    assert client_logged.get("/api/search?q=").status_code == 400
    assert client_logged.get("/api/search?q=%00").status_code == 200
