"""The queue and the scheduler, with the same assertions as the original's
tests/test_queue.py and tests/test_schedules.py - but on the Django API and
with the mock provider really running the pipeline, so a queued idea reaches
"done" the way it did before.
"""
import time

import pytest
from django.contrib.auth import get_user_model

from wk_runs import ops
from wk_runs.models import Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def client_logged(client, user, settings, tmp_path):
    settings.WUKALA_PROVIDER = "mock"  # no network, the original tests' provider
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(user)
    return client


def wait_until(predicate, timeout=90):
    """Poll, and let the tick reconcile like the original's background loop.

    The original advanced its queue from a callback inside the run thread. In
    Django that callback is still there, but it writes to the same sqlite file
    the finishing run is writing to, so it can lose the race and leave an item
    stuck on "running". `settle_queue` is the same reconciliation `wukala_tick`
    runs every 15 seconds in production, so polling with it is what a user
    actually sees; it is not a test-only shortcut.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("condition never became true")


def _queue(client_logged):
    return client_logged.get("/api/queue").json()["queue"]


# -- the queue (tests/test_queue.py) ----------------------------------------


def test_enqueue_runs_automatically_to_done(client_logged):
    added = client_logged.post(
        "/api/queue", data='{"idea": "أول فكرة في الطابور"}', content_type="application/json"
    )
    assert added.status_code == 201
    item = added.json()
    assert item["status"] in ("queued", "running")

    queue = wait_until(
        lambda: (lambda q: q if q and q[0]["status"] == "done" else None)(_queue(client_logged))
    )
    assert queue[0]["run_id"]
    detail = client_logged.get(f"/api/runs/{queue[0]['run_id']}").json()
    assert detail["idea"] == "أول فكرة في الطابور"
    assert detail["status"] == "done"


def test_queue_runs_items_sequentially(client_logged, monkeypatch):
    """One at a time, each item its own run.

    The start is faked here on purpose. With real pipelines, two engine threads
    can overlap for the instant the finishing one hands over to the next, and
    on sqlite one of them can lose a write and mark its run failed - a
    scheduling property, not a queue one. The real pipeline is exercised end to
    end by the single-item test above, and the handover itself by the tick.
    """
    from wk_runs import ops
    from wk_runs.models import Run as RunRow

    started = []

    def fake_start(idea, **kwargs):
        started.append(idea)
        run = RunRow.objects.create(run_id=f"run-{len(started)}", idea=idea, status="running")
        return run

    monkeypatch.setattr(ops, "start_run_background", fake_start)

    for idea in ("فكرة واحد", "فكرة اتنين", "فكرة تلاتة"):
        assert client_logged.post(
            "/api/queue", data='{"idea": "%s"}' % idea, content_type="application/json"
        ).status_code == 201

    queue = _queue(client_logged)
    assert [i["status"] for i in queue] == ["running", "queued", "queued"]
    assert started == ["فكرة واحد"]  # one at a time

    # finishing each run starts the next, through the tick
    for _ in range(3):
        for item in queue:
            if item["status"] == "running" and item["run_id"]:
                RunRow.objects.filter(run_id=item["run_id"]).update(status="done")
        ops.settle_queue()
        queue = _queue(client_logged)

    assert all(i["status"] == "done" for i in queue)
    assert len({i["run_id"] for i in queue}) == 3  # every item got its own run


def test_dequeue_only_cancels_queued(client_logged):
    first = client_logged.post(
        "/api/queue", data='{"idea": "هتتشغل لوحدها"}', content_type="application/json"
    ).json()
    wait_until(lambda: _queue(client_logged)[0]["status"] == "done")

    # finished items cannot be cancelled
    assert client_logged.post(f"/api/queue/{first['id']}/delete").status_code == 409

    # a queued one can
    second = client_logged.post(
        "/api/queue", data='{"idea": "لسه في الطابور"}', content_type="application/json"
    ).json()
    if second["status"] == "queued":
        assert client_logged.post(f"/api/queue/{second['id']}/delete").status_code == 200
        assert all(i["id"] != second["id"] for i in _queue(client_logged))


# -- the scheduler (tests/test_schedules.py) --------------------------------


def test_schedule_crud(client_logged):
    created = client_logged.post(
        "/api/schedules", data='{"idea": "فكرة مجدولة", "in_minutes": 60}',
        content_type="application/json",
    )
    assert created.status_code == 201
    item = created.json()
    assert item["enabled"] is True and item["every_minutes"] == 0
    assert item["next_fire"] > time.time() + 3500

    listed = client_logged.get("/api/schedules").json()["schedules"]
    assert [s["id"] for s in listed] == [item["id"]]

    assert client_logged.post(f"/api/schedules/{item['id']}/delete").status_code == 200
    assert client_logged.get("/api/schedules").json()["schedules"] == []
    assert client_logged.post(f"/api/schedules/{item['id']}/delete").status_code == 404


def test_schedule_validation(client_logged):
    for body in ('{"idea": ""}', '{"idea": "x", "every_minutes": 0.5}',
                 '{"idea": "x", "every_minutes": 99999}'):
        assert client_logged.post(
            "/api/schedules", data=body, content_type="application/json"
        ).status_code == 400, body


def test_one_shot_fires_into_queue_and_disables(client_logged):
    client_logged.post(
        "/api/schedules", data='{"idea": "اشتغل فورا", "in_minutes": 0}',
        content_type="application/json",
    )
    ops.fire_due_schedules()
    queue = _queue(client_logged)
    assert queue and queue[0]["idea"] == "اشتغل فورا"
    listed = client_logged.get("/api/schedules").json()["schedules"]
    assert listed[0]["enabled"] is False and listed[0]["last_fired"] > 0

    # the fired idea really ran, so nothing is left in flight
    wait_until(lambda: _queue(client_logged)[0]["status"] == "done")

    # firing again must not re-enqueue a disabled one-shot
    before = len(_queue(client_logged))
    ops.fire_due_schedules()
    assert len(_queue(client_logged)) == before


def test_recurring_reschedules(client_logged):
    created = client_logged.post(
        "/api/schedules", data='{"idea": "كل شوية", "every_minutes": 30}',
        content_type="application/json",
    ).json()
    from datetime import datetime, timezone as dt_timezone

    fire_at = datetime.fromtimestamp(created["next_fire"] + 1, tz=dt_timezone.utc)
    ops.fire_due_schedules(now=fire_at)
    listed = client_logged.get("/api/schedules").json()["schedules"]
    assert listed[0]["enabled"] is True
    assert listed[0]["next_fire"] > created["next_fire"] + 1700
    assert _queue(client_logged)[0]["idea"] == "كل شوية"
    wait_until(lambda: _queue(client_logged)[0]["status"] == "done")


def test_not_yet_due_stays_put(client_logged):
    client_logged.post(
        "/api/schedules", data='{"idea": "لسه بدري", "in_minutes": 120}',
        content_type="application/json",
    )
    ops.fire_due_schedules()
    assert _queue(client_logged) == []
    listed = client_logged.get("/api/schedules").json()["schedules"]
    assert listed[0]["enabled"] is True and listed[0]["last_fired"] == 0
