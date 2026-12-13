"""The approval gate on the reviewer's proposals (M110), written fresh.

The original's approval screen lived in the repo's experimental Django app,
which this rebuild replaces rather than ports, so there is no old test to
port. What is asserted here is what the original's own comment promised:
nothing is applied automatically, approved items become
`09-approved-changes.md`, and a follow-up run can be built from them.
"""
import json

import pytest
from django.conf import settings as dj_settings
from django.contrib.auth import get_user_model

from wk_runs import suggestions as sugg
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


def _run(tmp_path, user, items=None, run_id="r1", status="done"):
    run_dir = tmp_path / "runs" / run_id
    (run_dir / "deliverable").mkdir(parents=True)
    run = Run.objects.create(
        run_id=run_id,
        idea="تطبيق مصاريف",
        status=status,
        owner=user,
        run_dir=str(run_dir),
        client_name="كافيه النور",
    )
    if items is not None:
        (run_dir / "suggestions.json").write_text(
            json.dumps(items, ensure_ascii=False), encoding="utf-8"
        )
    return run


def _items():
    return [
        {"id": "s1", "priority": "HIGH", "title": "تصدير Excel", "reason": "العميل طلبه", "status": "pending"},
        {"id": "s2", "priority": "LOW", "title": "وضع ليلي", "reason": "", "status": "pending"},
    ]


def test_load_is_tolerant_of_junk(tmp_path, user):
    run = _run(tmp_path, user, items=None)
    assert sugg.load(run) == []
    (run.dir / "suggestions.json").write_text("{not json", encoding="utf-8")
    assert sugg.load(run) == []
    (run.dir / "suggestions.json").write_text('{"a": 1}', encoding="utf-8")
    assert sugg.load(run) == []
    (run.dir / "suggestions.json").write_text(
        json.dumps([{"title": "x", "status": "weird"}, {"no": "title"}]), encoding="utf-8"
    )
    loaded = sugg.load(run)
    assert len(loaded) == 1 and loaded[0]["status"] == "pending"


def test_approve_writes_the_changes_file(tmp_path, user):
    run = _run(tmp_path, user, items=_items())
    items = sugg.decide(run, "s1", "approve")
    assert [i["status"] for i in items] == ["approved", "pending"]
    text = (run.dir / "09-approved-changes.md").read_text(encoding="utf-8")
    assert "تصدير Excel" in text and "العميل طلبه" in text
    assert "وضع ليلي" not in text
    # nothing was applied to the deliverable itself
    assert not (run.dir / "deliverable" / "09-approved-changes.md").exists()
    assert (run.dir / "deliverable").exists()


def test_reject_all_removes_the_file_again(tmp_path, user):
    run = _run(tmp_path, user, items=_items())
    sugg.decide(run, "s1", "approve")
    assert (run.dir / "09-approved-changes.md").exists()
    sugg.decide(run, "s1", "reject")
    assert not (run.dir / "09-approved-changes.md").exists()
    # and a reset puts it back to pending without leaving a file
    sugg.decide(run, "s2", "reset")
    assert not (run.dir / "09-approved-changes.md").exists()


def test_unknown_item_and_action(tmp_path, user):
    run = _run(tmp_path, user, items=_items())
    assert sugg.decide(run, "nope", "approve") is None
    with pytest.raises(ValueError):
        sugg.decide(run, "s1", "delete")


def test_followup_idea_only_carries_approved_items(tmp_path, user):
    run = _run(tmp_path, user, items=_items())
    assert sugg.followup_idea(run) == ""
    sugg.decide(run, "s1", "approve")
    idea = sugg.followup_idea(run)
    assert "تصدير Excel" in idea
    assert "وضع ليلي" not in idea
    assert "تطبيق مصاريف" in idea
    assert run.run_id in idea


def test_api_lists_and_decides(client_logged, tmp_path, user):
    run = _run(tmp_path, user, items=_items())
    listed = client_logged.get(f"/api/runs/{run.run_id}/suggestions").json()
    assert [i["id"] for i in listed["suggestions"]] == ["s1", "s2"]
    assert listed["approved"] == 0

    ok = client_logged.post(
        f"/api/runs/{run.run_id}/suggestions/s1",
        data=json.dumps({"action": "approve"}),
        content_type="application/json",
    )
    assert ok.status_code == 200
    assert ok.json()["approved"] == 1
    assert (run.dir / "09-approved-changes.md").exists()

    assert (
        client_logged.post(
            f"/api/runs/{run.run_id}/suggestions/s1",
            data=json.dumps({"action": "nope"}),
            content_type="application/json",
        ).status_code
        == 400
    )
    assert (
        client_logged.post(
            f"/api/runs/{run.run_id}/suggestions/zzz",
            data=json.dumps({"action": "approve"}),
            content_type="application/json",
        ).status_code
        == 404
    )
    assert client_logged.get("/api/runs/nope/suggestions").status_code == 404


def test_api_followup_starts_a_run(client_logged, tmp_path, user, monkeypatch):
    monkeypatch.setattr(dj_settings, "WUKALA_PROVIDER", "mock")
    run = _run(tmp_path, user, items=_items())
    assert client_logged.post(f"/api/runs/{run.run_id}/followup").status_code == 409

    sugg.decide(run, "s2", "approve")
    resp = client_logged.post(f"/api/runs/{run.run_id}/followup")
    assert resp.status_code == 201
    new_id = resp.json()["id"]
    new_run = Run.objects.get(run_id=new_id)
    assert "وضع ليلي" in new_run.idea
    assert new_run.stack  # the pipeline detects one when the idea has none
    assert new_run.client_name == run.client_name
    assert new_run.owner == user


def test_the_run_page_offers_the_gate(client_logged, tmp_path, user, monkeypatch):
    monkeypatch.setattr(dj_settings, "WUKALA_PROVIDER", "mock")
    run = _run(tmp_path, user, items=_items())
    page = client_logged.get(f"/app/runs/{run.run_id}/").content.decode()
    assert "تعديلات مقترحة من المراجع" in page
    assert f"/app/runs/{run.run_id}/suggestions/s1/decide/" in page
    assert "جولة تعديلات" not in page  # nothing approved yet

    resp = client_logged.post(
        f"/app/runs/{run.run_id}/suggestions/s1/decide/", {"action": "approve"}
    )
    assert resp.status_code == 302
    page = client_logged.get(f"/app/runs/{run.run_id}/").content.decode()
    assert "ابدأ جولة تعديلات (1)" in page

    started = client_logged.post(f"/app/runs/{run.run_id}/followup/")
    assert started.status_code == 302
    assert Run.objects.count() == 2


def test_no_suggestions_means_no_card(client_logged, tmp_path, user):
    run = _run(tmp_path, user, items=None)
    page = client_logged.get(f"/app/runs/{run.run_id}/").content.decode()
    assert "تعديلات مقترحة" not in page


def test_a_resumed_delivery_does_not_wipe_the_client_decisions(tmp_path, user, monkeypatch):
    """Delivery can run twice (a resume after a later stage failed). The
    reviewer's new proposals must not overwrite an approval."""
    from wk_runs.gates import suggestions as gate_mod

    run = _run(tmp_path, user, items=_items())
    sugg.decide(run, "s1", "approve")
    assert (run.dir / "09-approved-changes.md").exists()

    class _Engine:
        config = type("C", (), {"raw": {"pipeline": {}}})()
        config.raw = {"pipeline": {}}

        def _activity(self, run, line):
            self.last = line

    engine = _Engine()
    out, model = gate_mod.gate(engine, run, "delivery", "readme text", [], "m", 0.2)
    assert out == "readme text"
    assert sugg.load(run)[0]["status"] == "approved"
    assert "مش هتتكتب تاني" in engine.last


def test_a_run_whose_folder_vanished_does_not_crash_anything(tmp_path, user):
    """The folder gone means no suggestions to decide - an answer, not a 500."""
    run = _run(tmp_path, user, items=_items())
    import shutil

    shutil.rmtree(run.dir)
    assert sugg.load(run) == []
    assert sugg.decide(run, "s1", "approve") is None
    assert sugg.followup_idea(run) == ""
