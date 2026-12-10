"""The ops API: clients, the ideas inbox, the run queue, schedules, pins and
archives. Same payload shapes as the original stdlib server."""
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.utils import timezone

from wk_runs import ops
from wk_runs.models import Client, Idea, QueueItem, Run, Schedule


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def client_logged(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def no_pipeline(monkeypatch):
    """Never execute a real pipeline: a fake start that writes a running row."""
    calls = []

    def fake_start(idea, client_name="", client="", stack="", owner=None, **kw):
        calls.append({"idea": idea, "client_name": client_name, "client": client, "stack": stack})
        run = Run.objects.create(
            run_id=f"run-{len(calls)}", idea=idea, status="running",
            client_name=client_name, client=client, stack=stack,
        )
        return run

    monkeypatch.setattr(ops, "start_run_background", fake_start)
    import wk_web.api as api_module

    monkeypatch.setattr(api_module, "start_run_background", fake_start)
    return calls


def test_anonymous_gets_401(client, db):
    for path in ("/api/queue", "/api/schedules", "/api/ideas", "/api/clients"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/queue", data="{}", content_type="application/json").status_code == 401


def test_ops_pages_are_staff_only(client, db):
    nobody = get_user_model().objects.create_user("plain", password="x")
    client.force_login(nobody)
    assert client.get("/api/queue").status_code == 403


def test_client_create_update_and_list(client_logged, db):
    created = client_logged.post(
        "/api/clients",
        data='{"name": "كافيه النور", "company": "النور", "notes": "بيحب البساطة"}',
        content_type="application/json",
    )
    assert created.status_code == 201
    row = created.json()
    for key in ("id", "name", "company", "notes", "templates", "created_at"):
        assert key in row
    assert row["created_at"] > 0
    listed = client_logged.get("/api/clients").json()["clients"]
    assert [c["id"] for c in listed] == [row["id"]]

    # the same id updates in place instead of adding a second client
    updated = client_logged.post(
        "/api/clients",
        data='{"id": "%s", "name": "كافيه النور", "templates": ["تقرير قصير"]}' % row["id"],
        content_type="application/json",
    )
    assert updated.status_code == 201
    assert updated.json()["templates"] == ["تقرير قصير"]
    assert len(client_logged.get("/api/clients").json()["clients"]) == 1


def test_client_needs_a_name_and_deletes(client_logged, db):
    assert client_logged.post(
        "/api/clients", data='{"name": "  "}', content_type="application/json"
    ).status_code == 400
    cid = client_logged.post(
        "/api/clients", data='{"name": "متجر"}', content_type="application/json"
    ).json()["id"]
    assert client_logged.post(f"/api/clients/{cid}/delete").json() == {"ok": True}
    assert client_logged.post(f"/api/clients/{cid}/delete").status_code == 404


def test_client_brief_reaches_the_run(client_logged, db, no_pipeline):
    cid = client_logged.post(
        "/api/clients",
        data='{"name": "كافيه النور", "company": "النور", "notes": "بساطة"}',
        content_type="application/json",
    ).json()["id"]
    started = client_logged.post(
        "/api/runs",
        data='{"idea": "تطبيق كافيه", "client_id": "%s"}' % cid,
        content_type="application/json",
    )
    assert started.status_code == 201
    call = no_pipeline[0]
    assert call["client_name"] == "كافيه النور"
    assert call["client"] == "Name: كافيه النور\nCompany: النور\nNotes: بساطة"


def test_idea_inbox_add_list_and_text_required(client_logged, db):
    first = client_logged.post(
        "/api/ideas", data='{"text": "تطبيق حجز"}', content_type="application/json"
    )
    assert first.status_code == 201
    row = first.json()
    assert row["status"] == "inbox" and row["run_id"] == "" and row["client_id"] == ""
    client_logged.post(
        "/api/ideas", data='{"text": "متجر ملابس"}', content_type="application/json"
    )
    ideas = client_logged.get("/api/ideas").json()["ideas"]
    assert [i["text"] for i in ideas] == ["متجر ملابس", "تطبيق حجز"]  # newest first
    assert client_logged.post(
        "/api/ideas", data='{"text": ""}', content_type="application/json"
    ).status_code == 400
    assert client_logged.post(
        "/api/ideas", data="not json", content_type="application/json"
    ).status_code == 400


def test_idea_start_and_its_guards(client_logged, db, no_pipeline):
    iid = client_logged.post(
        "/api/ideas", data='{"text": "تطبيق حجز"}', content_type="application/json"
    ).json()["id"]
    started = client_logged.post(f"/api/ideas/{iid}/start")
    assert started.status_code == 200
    assert started.json()["id"] == "run-1"
    idea = Idea.objects.get(public_id=iid)
    assert idea.status == "started" and idea.run is not None
    # already started, and unknown
    assert client_logged.post(f"/api/ideas/{iid}/start").status_code == 409
    assert client_logged.post("/api/ideas/nope/start").status_code == 409


def test_idea_delete(client_logged, db):
    iid = client_logged.post(
        "/api/ideas", data='{"text": "فكرة"}', content_type="application/json"
    ).json()["id"]
    assert client_logged.post(f"/api/ideas/{iid}/delete").json() == {"ok": True}
    assert client_logged.post(f"/api/ideas/{iid}/delete").status_code == 404


def test_queue_add_list_and_shape(client_logged, db, no_pipeline):
    added = client_logged.post(
        "/api/queue", data='{"idea": "تطبيق كافيه"}', content_type="application/json"
    )
    assert added.status_code == 201
    row = added.json()
    for key in ("id", "idea", "stack", "client_id", "added_at", "status", "run_id"):
        assert key in row
    # nothing was running, so the item went straight in and started
    assert row["status"] == "running" and row["run_id"] == "run-1"
    assert len(client_logged.get("/api/queue").json()["queue"]) == 1


def test_queue_validates_stack_and_idea(client_logged, db, no_pipeline):
    bad = client_logged.post(
        "/api/queue", data='{"idea": "حاجة", "stack": "nonsense"}', content_type="application/json"
    )
    assert bad.status_code == 400
    assert "known:" in bad.json()["error"]
    assert client_logged.post(
        "/api/queue", data='{"idea": ""}', content_type="application/json"
    ).status_code == 400


def test_queue_starts_one_at_a_time(client_logged, db, no_pipeline):
    first = client_logged.post(
        "/api/queue", data='{"idea": "أول"}', content_type="application/json"
    ).json()
    second = client_logged.post(
        "/api/queue", data='{"idea": "تاني"}', content_type="application/json"
    ).json()
    assert first["status"] == "running"
    assert second["status"] == "queued"  # a run is already going
    assert len(no_pipeline) == 1


def test_queue_delete_only_when_still_queued(client_logged, db, no_pipeline):
    running = client_logged.post(
        "/api/queue", data='{"idea": "أول"}', content_type="application/json"
    ).json()
    waiting = client_logged.post(
        "/api/queue", data='{"idea": "تاني"}', content_type="application/json"
    ).json()
    assert client_logged.post(f"/api/queue/{waiting['id']}/delete").json() == {"ok": True}
    assert client_logged.post(f"/api/queue/{running['id']}/delete").status_code == 409


def test_settle_queue_marks_done_and_starts_the_next(client_logged, db, no_pipeline):
    first = client_logged.post(
        "/api/queue", data='{"idea": "أول"}', content_type="application/json"
    ).json()
    client_logged.post("/api/queue", data='{"idea": "تاني"}', content_type="application/json")
    Run.objects.filter(run_id=first["run_id"]).update(status="done")
    assert ops.settle_queue() is True
    items = {i.idea: i for i in QueueItem.objects.all()}
    assert items["أول"].status == "done"
    assert items["تاني"].status == "running"
    assert len(no_pipeline) == 2


def test_settle_queue_marks_a_failed_run_failed(client_logged, db, no_pipeline):
    first = client_logged.post(
        "/api/queue", data='{"idea": "أول"}', content_type="application/json"
    ).json()
    Run.objects.filter(run_id=first["run_id"]).update(status="failed")
    ops.settle_queue()
    assert QueueItem.objects.get(public_id=first["id"]).status == "failed"


def test_schedule_save_list_and_validation(client_logged, db):
    before = timezone.now()
    saved = client_logged.post(
        "/api/schedules",
        data='{"idea": "تقرير أسبوعي", "every_minutes": 60}',
        content_type="application/json",
    )
    assert saved.status_code == 201
    row = saved.json()
    for key in ("id", "idea", "client_id", "every_minutes", "next_fire",
                "enabled", "last_fired", "created_at"):
        assert key in row
    assert row["every_minutes"] == 60 and row["enabled"] is True and row["last_fired"] == 0
    assert row["next_fire"] >= before.timestamp()
    assert len(client_logged.get("/api/schedules").json()["schedules"]) == 1

    for body in ('{"idea": ""}', '{"idea": "x", "every_minutes": 0.5}',
                 '{"idea": "x", "every_minutes": 20000}'):
        assert client_logged.post(
            "/api/schedules", data=body, content_type="application/json"
        ).status_code == 400, body


def test_schedule_delete(client_logged, db):
    sid = client_logged.post(
        "/api/schedules", data='{"idea": "حاجة", "in_minutes": 5}',
        content_type="application/json",
    ).json()["id"]
    assert client_logged.post(f"/api/schedules/{sid}/delete").json() == {"ok": True}
    assert client_logged.post(f"/api/schedules/{sid}/delete").status_code == 404


def test_fire_due_once_disables_and_recurring_rearms(client_logged, db, no_pipeline):
    once = client_logged.post(
        "/api/schedules", data='{"idea": "مرة واحدة", "in_minutes": 0}',
        content_type="application/json",
    ).json()
    repeating = client_logged.post(
        "/api/schedules", data='{"idea": "كل ساعة", "every_minutes": 60}',
        content_type="application/json",
    ).json()
    Schedule.objects.filter(public_id=repeating["id"]).update(
        next_fire=timezone.now() - timedelta(seconds=1)
    )
    queued = ops.fire_due_schedules()
    assert sorted(i.idea for i in queued) == ["كل ساعة", "مرة واحدة"]

    one = Schedule.objects.get(public_id=once["id"])
    assert one.enabled is False and one.last_fired is not None
    repeat = Schedule.objects.get(public_id=repeating["id"])
    assert repeat.enabled is True
    assert repeat.next_fire > timezone.now()

    # nothing is due a second time
    assert ops.fire_due_schedules() == []


def test_pin_puts_a_run_first_and_archive_hides_it(client_logged, db, tmp_path, user):
    from tests.test_api import _run

    _run(tmp_path, user, "old", "قديمة")
    _run(tmp_path, user, "new", "جديدة")
    assert client_logged.get("/api/runs").json()["runs"][0]["id"] == "new"

    assert client_logged.post("/api/runs/old/pin").json() == {"pinned": True}
    assert client_logged.get("/api/runs").json()["runs"][0]["id"] == "old"
    assert client_logged.post("/api/runs/old/pin").json() == {"pinned": False}

    assert client_logged.post("/api/runs/new/archive").json() == {"archived": True}
    assert [r["id"] for r in client_logged.get("/api/runs").json()["runs"]] == ["old"]
    assert [r["id"] for r in client_logged.get("/api/runs?archived=only").json()["runs"]] == ["new"]
    assert len(client_logged.get("/api/runs?archived=all").json()["runs"]) == 2


def test_pin_and_archive_are_owner_scoped(client_logged, db, tmp_path):
    from django.contrib.auth import get_user_model

    from tests.test_api import _run

    other = get_user_model().objects.create_user("other", password="x", is_staff=True)
    _run(tmp_path, other, "theirs", "بتاعة حد تاني")
    assert client_logged.post("/api/runs/theirs/pin").status_code == 404
    assert client_logged.post("/api/runs/theirs/archive").status_code == 404
    assert client_logged.post("/api/runs/missing/pin").status_code == 404


def test_tick_command_fires_a_due_schedule(client_logged, db, no_pipeline):
    client_logged.post(
        "/api/schedules", data='{"idea": "نبضة", "in_minutes": 0}',
        content_type="application/json",
    )
    call_command("wukala_tick", verbosity=0)
    assert [i.idea for i in QueueItem.objects.all()] == ["نبضة"]
    assert no_pipeline[0]["idea"] == "نبضة"
