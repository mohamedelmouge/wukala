"""The original's pins, archive, ideas and clients tests, assertion for
assertion, on the Django API. Runs use the mock provider and really execute,
so a started run reaches "done" the way it did before.
"""
import time
import urllib.parse

import pytest
from django.contrib.auth import get_user_model

from wk_runs.models import Idea, Run


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def api(client, user, settings, tmp_path):
    settings.WUKALA_PROVIDER = "mock"
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    settings.WUKALA_RUNS_DIR = str(runs)
    client.force_login(user)
    return client


def _post(api, path, payload=None):
    import json

    response = api.post(path, data=json.dumps(payload or {}), content_type="application/json")
    return response.status_code, (response.json() if response.content else {})


def _get(api, path):
    return api.get(path).json()


def _run(api, idea):
    _, data = _post(api, "/api/runs", {"idea": idea})
    deadline = time.time() + 90
    while time.time() < deadline:
        if _get(api, f"/api/runs/{data['id']}")["status"] in ("done", "failed"):
            return data["id"]
        time.sleep(0.05)
    raise AssertionError("run never finished")


def _ids(api, path="/api/runs"):
    return {r["id"] for r in _get(api, path)["runs"]}


# -- pins (tests/test_pins.py) ----------------------------------------------


def test_pin_toggle_and_sort(api):
    first = _run(api, "أول تشغيلة")
    second = _run(api, "تاني تشغيلة")

    _, res = _post(api, f"/api/runs/{first}/pin")
    assert res["pinned"] is True

    runs = _get(api, "/api/runs")["runs"]
    assert runs[0]["id"] == first and runs[0]["pinned"] is True
    assert runs[1]["id"] == second and runs[1]["pinned"] is False

    _, res = _post(api, f"/api/runs/{first}/pin")
    assert res["pinned"] is False
    runs = _get(api, "/api/runs")["runs"]
    assert {r["id"] for r in runs} == {first, second}
    assert all(r["pinned"] is False for r in runs)


def test_pin_unknown_run_404(api):
    assert _post(api, "/api/runs/no-such-run/pin")[0] == 404


# -- archive (tests/test_archive.py) ----------------------------------------


def test_archive_hides_from_default_list(api):
    keep = _run(api, "شغل ظاهر")
    gone = _run(api, "شغل متأرشف")
    assert _ids(api) == {keep, gone}

    _, data = _post(api, f"/api/runs/{gone}/archive")
    assert data["archived"] is True
    assert _ids(api) == {keep}
    assert _ids(api, "/api/runs?archived=only") == {gone}

    _, data = _post(api, f"/api/runs/{gone}/archive")
    assert data["archived"] is False
    assert _ids(api) == {keep, gone}


def test_archived_flag_in_summary(api):
    rid = _run(api, "تشغيلة للعلم")
    _post(api, f"/api/runs/{rid}/archive")
    runs = _get(api, "/api/runs?archived=only")["runs"]
    assert runs[0]["archived"] is True
    assert runs[0]["id"] == rid


def test_archive_unknown_run_404(api):
    assert _post(api, "/api/runs/no-such-run/archive")[0] == 404


def test_archived_persists_and_combines_with_filters(api):
    rid = _run(api, "عشاء مع صلصة")
    _post(api, f"/api/runs/{rid}/archive")
    # the archive is a row now, not a sidecar file
    assert Run.objects.get(run_id=rid).archived is True
    # q filter still applies within the archived view
    assert _ids(api, "/api/runs?archived=only&q=" + urllib.parse.quote("صلصة")) == {rid}
    assert _ids(api, "/api/runs?archived=only&q=" + urllib.parse.quote("غيرموجود")) == set()
    # status filter still applies
    assert _ids(api, "/api/runs?archived=only&status=failed") == set()


def test_cli_archive_and_list(api, tmp_path):
    from io import StringIO

    from django.core.management import call_command

    rid = _run(api, "شغل من الترمينال")

    out = StringIO()
    call_command("wukala", "archive", rid, stdout=out)
    assert out.getvalue().strip() == "archived"

    out = StringIO()
    call_command("wukala", "list", stdout=out)
    assert rid not in out.getvalue()

    out = StringIO()
    call_command("wukala", "list", "--archived", stdout=out)
    assert rid in out.getvalue()

    out = StringIO()
    call_command("wukala", "archive", rid, stdout=out)
    assert out.getvalue().strip() == "unarchived"

    out = StringIO()
    call_command("wukala", "list", stdout=out)
    assert rid in out.getvalue()


# -- ideas (tests/test_ideas.py) --------------------------------------------


def test_ideas_add_list_delete(api):
    status, item = _post(api, "/api/ideas", {"text": "تطبيق توصيل أكل لحي مدينتي"})
    assert status == 201 and item["status"] == "inbox"

    ideas = _get(api, "/api/ideas")["ideas"]
    assert [i["id"] for i in ideas] == [item["id"]]

    status, _ = _post(api, f"/api/ideas/{item['id']}/delete")
    assert status == 200
    assert _get(api, "/api/ideas")["ideas"] == []


def test_idea_requires_text(api):
    assert _post(api, "/api/ideas", {"text": "   "})[0] == 400


def test_start_idea_launches_run_and_marks_it(api):
    _, client = _post(api, "/api/clients", {"name": "منى", "notes": "عايزة عربي"})
    _, item = _post(api, "/api/ideas", {"text": "فكرة من الصندوق", "client_id": client["id"]})

    status, data = _post(api, f"/api/ideas/{item['id']}/start")
    assert status == 200 and data["id"]

    idea = _get(api, "/api/ideas")["ideas"][0]
    assert idea["status"] == "started" and idea["run_id"] == data["id"]

    detail = _get(api, f"/api/runs/{data['id']}")
    assert detail["idea"] == "فكرة من الصندوق"
    assert detail["client_name"] == "منى"

    # starting the same idea again is refused
    assert _post(api, f"/api/ideas/{item['id']}/start")[0] == 409


# -- clients (tests/test_clients.py) ----------------------------------------


def test_client_crud(api):
    status, client = _post(
        api, "/api/clients",
        {"name": "أحمد", "company": "عيادة الشفاء", "notes": "بيحب البساطة"},
    )
    assert status == 201
    assert client["id"] and client["name"] == "أحمد"

    clients = _get(api, "/api/clients")["clients"]
    assert len(clients) == 1

    _, updated = _post(api, "/api/clients", {"id": client["id"], "name": "أحمد", "notes": "updated"})
    assert updated["notes"] == "updated"
    assert len(_get(api, "/api/clients")["clients"]) == 1

    status, _ = _post(api, f"/api/clients/{client['id']}/delete")
    assert status == 200
    assert _get(api, "/api/clients")["clients"] == []


def test_start_run_with_client(api):
    _, client = _post(api, "/api/clients", {"name": "منى", "notes": "عايزة عربي كامل"})
    status, data = _post(api, "/api/runs", {"idea": "فكرة", "client_id": client["id"]})
    assert status == 201
    detail = _get(api, f"/api/runs/{data['id']}")
    assert detail["client_name"] == "منى"
    runs = _get(api, "/api/runs")["runs"]
    assert runs[0]["client_name"] == "منى"
