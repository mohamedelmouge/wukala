"""M85 (Django port, milestone 1): real project settings + a database
mirror of the run JSON files (runs stay file-canonical), browsable in
the Django admin and queryable with the ORM.

This module sorts before the other Django test files alphabetically, so
it picks the test database; if another test configured Django first, it
simply migrates whatever database is active.
"""
import os

from django.conf import settings as dj_settings

if not dj_settings.configured:
    import tempfile

    os.environ.setdefault(
        "WUKALA_DJ_DB",
        os.path.join(tempfile.mkdtemp(prefix="wk-djdb-"), "test.sqlite3"),
    )
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "wukala.dj.settings")

import django

django.setup()

from django.core.management import call_command  # noqa: E402

call_command("migrate", verbosity=0)

from wukala.dj.runsdb.models import Artifact, Run, Stage  # noqa: E402
from wukala.dj.runsdb.sync import sync_all, sync_run  # noqa: E402
from wukala.state import RunState, StageRecord  # noqa: E402


def _make_run(tmp_path, run_id_suffix="abc123"):
    state = RunState.new("تطبيق مصاريف", runs_root=tmp_path / "runs")
    state.run_id = state.run_id + run_id_suffix
    state.status = "done"
    state.stack = "django"
    state.stages["build"] = StageRecord(
        stage="build",
        role="dev",
        model="mock",
        status="done",
        artifact="05-build.md",
        summary="built",
        attempts=1,
        started_at=state.created_at,
        finished_at=state.created_at + 1,
        tokens_prompt=10,
        tokens_completion=20,
        validation_retries=2,
    )
    state.dir.mkdir(parents=True)
    (state.dir / "05-build.md").write_text("# build\n", encoding="utf-8")
    state.save()
    return state


def test_settings_are_a_real_project():
    assert "django.contrib.admin" in dj_settings.INSTALLED_APPS
    assert "wukala.dj.runsdb" in dj_settings.INSTALLED_APPS
    assert dj_settings.MIDDLEWARE[0].endswith("SecurityMiddleware")
    assert dj_settings.DEBUG is False
    assert dj_settings.DATABASES["default"]["ENGINE"].endswith("sqlite3")


def test_sync_run_mirrors_state(tmp_path):
    state = _make_run(tmp_path, "m1")
    run = sync_run(state)
    assert run.run_id == state.run_id
    assert run.status == "done" and run.stack == "django"
    stage = run.stages.get(stage="build")
    assert stage.validation_retries == 2
    assert stage.tokens_completion == 20
    assert run.artifacts.get(name="05-build.md").size > 0


def test_sync_is_idempotent(tmp_path):
    state = _make_run(tmp_path, "m2")
    sync_run(state)
    state.status = "failed"  # files changed; mirror follows them
    state.save()
    sync_run(state)
    assert Run.objects.filter(run_id=state.run_id).count() == 1
    assert Run.objects.get(run_id=state.run_id).status == "failed"
    assert Stage.objects.filter(run__run_id=state.run_id).count() == 1


def test_sync_all_scans_the_runs_root(tmp_path):
    _make_run(tmp_path, "m3a")
    _make_run(tmp_path, "m3b")
    before = Run.objects.count()
    assert sync_all(tmp_path / "runs") == 2
    assert Run.objects.count() == before + 2
    assert sync_all(tmp_path / "missing") == 0


def test_admin_is_registered():
    from django.contrib import admin

    assert Run in admin.site._registry
    inlines = admin.site._registry[Run].inlines
    assert any(i.model is Stage for i in inlines)
    assert any(i.model is Artifact for i in inlines)


def test_run_detail_keeps_the_mirror_warm(tmp_path, monkeypatch):
    from wukala.dj.context import set_context
    from wukala.dj import views_runs
    from wukala.config import load_config

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    set_context(config=cfg, provider="mock", runs_root=tmp_path / "runs")
    state = _make_run(tmp_path, "m4")
    Run.objects.filter(run_id=state.run_id).delete()

    class Req:
        method = "GET"
        body = b""

    resp = views_runs.run_detail(Req(), state.run_id)
    assert resp.status_code == 200
    assert Run.objects.filter(run_id=state.run_id).exists()


# ---------------------------------------------------------------------------
# M86: styled admin on the CLI server + artifact downloads from the admin


def _client():
    from django.test import Client
    from django.test.utils import override_settings

    return Client(), override_settings(
        ALLOWED_HOSTS=["testserver", "127.0.0.1", "localhost"]
    )


def test_admin_static_assets_served_without_debug(tmp_path):
    client, hosts = _client()
    with hosts:
        resp = client.get("/static/admin/css/base.css")
        assert resp.status_code == 200
        assert "text/css" in resp["Content-Type"]
        resp = client.get("/static/admin/../../etc/passwd")
        assert resp.status_code == 404
        resp = client.get("/static/admin/")
        assert resp.status_code == 404


def test_admin_artifact_download(tmp_path):
    from django.contrib.auth.models import User
    from django.urls import reverse

    state = _make_run(tmp_path, "m6")
    run = sync_run(state)
    user = User.objects.create_superuser("admin6", password="x")
    client, hosts = _client()
    with hosts:
        client.force_login(user)
        url = reverse("admin:runsdb_run_artifact", args=[run.pk, "05-build.md"])
        resp = client.get(url)
        assert resp.status_code == 200
        assert b"# build" in b"".join(resp.streaming_content)
        assert "attachment" in resp["Content-Disposition"]


def test_admin_artifact_download_cannot_escape_the_run_dir(tmp_path):
    from django.contrib import admin as dj_admin
    from django.http import HttpResponseNotFound

    state = _make_run(tmp_path, "m7")
    run = sync_run(state)
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    Artifact.objects.create(run=run, name="../secret.txt", path=str(secret))
    # the <str:name> URL converter cannot even express a slash, so call
    # the guard directly as a tampered DB row would reach it
    model_admin = dj_admin.site._registry[Run]
    resp = model_admin.artifact_download(None, run.pk, "../secret.txt")
    assert isinstance(resp, HttpResponseNotFound)


def test_admin_changelist_renders(tmp_path):
    from django.contrib.auth.models import User

    sync_run(_make_run(tmp_path, "m8"))
    user = User.objects.create_superuser("admin8", password="x")
    client, hosts = _client()
    with hosts:
        client.force_login(user)
        resp = client.get("/admin/runsdb/run/")
        assert resp.status_code == 200
        assert "m8" in resp.content.decode("utf-8")


# ---------------------------------------------------------------------------
# M87: native Django-template Arabic UI (first SPA-replacement pages)


def _set_ctx(tmp_path, monkeypatch):
    from wukala.config import load_config
    from wukala.dj.context import set_context

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    set_context(config=cfg, provider="mock", runs_root=tmp_path / "runs")


def test_run_list_page_renders_rtl_and_runs(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "n1")
    Run.objects.filter(run_id=state.run_id).delete()  # page syncs itself
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert 'dir="rtl"' in html and 'lang="ar"' in html
        assert state.run_id in html
        assert "خلصت" in html  # done status in Arabic


def test_run_list_page_empty_state(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    Run.objects.all().delete()  # the module shares one test database
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/")
        assert resp.status_code == 200
        assert "مفيش جولات" in resp.content.decode("utf-8")


def test_run_detail_page_shows_stages_and_download(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "n2")
    (state.dir / "deliverable").mkdir(exist_ok=True)
    (state.dir / "deliverable" / "app.py").write_text("x=1\n", encoding="utf-8")
    client, hosts = _client()
    with hosts:
        resp = client.get(f"/app/runs/{state.run_id}/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "build" in html
        assert "تنزيل التسليم" in html
        assert "05-build.md" in html
        assert f"/api/runs/{state.run_id}/download" in html


def test_run_detail_page_unknown_run_is_404(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/runs/20990101-000000-zzzzzz/")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# M88: start-a-run form on the native page


def test_start_run_form_starts_a_run(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        resp = client.post("/app/start/", {"idea": "تطبيق مصاريف"})
        assert resp.status_code == 302
        assert resp["Location"].startswith("/app/runs/")
        run_id = resp["Location"].rstrip("/").rsplit("/", 1)[-1]
        assert (tmp_path / "runs" / run_id).is_dir()


def test_start_run_form_rejects_get_and_empty(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        assert client.get("/app/start/").status_code == 405
        resp = client.post("/app/start/", {"idea": "   "})
        assert resp.status_code == 302
        assert resp["Location"] == "/app/"


# ---------------------------------------------------------------------------
# M89: live progress + in-browser artifact viewer on the native page


def test_running_run_page_autorefreshes_and_shows_activity(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "p1")
    state.status = "running"
    (state.dir / "00-activity.log").write_text(
        "خطوة 1: البحث\nخطوة 2: البناء\n", encoding="utf-8"
    )
    state.save()
    client, hosts = _client()
    with hosts:
        resp = client.get(f"/app/runs/{state.run_id}/")
        html = resp.content.decode("utf-8")
        assert '<meta http-equiv="refresh" content="5">' in html
        assert "خطوة 2: البناء" in html


def test_done_run_page_does_not_autorefresh(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "p2")  # status done
    client, hosts = _client()
    with hosts:
        resp = client.get(f"/app/runs/{state.run_id}/")
        assert "http-equiv" not in resp.content.decode("utf-8")


def test_artifact_page_renders_content_escaped(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "p3")
    (state.dir / "07-qa.md").write_text(
        "# QA <b>not bold</b>\nاختبارات ناجحة\n", encoding="utf-8"
    )
    state.save()
    client, hosts = _client()
    with hosts:
        resp = client.get(f"/app/runs/{state.run_id}/files/07-qa.md")
        html = resp.content.decode("utf-8")
        assert resp.status_code == 200
        assert "&lt;b&gt;not bold&lt;/b&gt;" in html  # autoescaped
        assert "اختبارات ناجحة" in html
        # the detail page links to the viewer
        detail = client.get(f"/app/runs/{state.run_id}/")
        assert f"/app/runs/{state.run_id}/files/07-qa.md" in detail.content.decode("utf-8")


def test_artifact_page_unknown_and_escape_are_404(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "p4")
    client, hosts = _client()
    with hosts:
        assert client.get(f"/app/runs/{state.run_id}/files/nope.md").status_code == 404
        # tampered DB row cannot escape the run dir (same guard as admin)
        Artifact.objects.create(
            run=Run.objects.get(run_id=state.run_id),
            name="../x.md", path=str(tmp_path / "x.md"),
        )
        (tmp_path / "x.md").write_text("secret", encoding="utf-8")
        resp = client.get(f"/app/runs/{state.run_id}/files/..%2Fx.md")
        assert resp.status_code in (404, 400)


# ---------------------------------------------------------------------------
# M90: cancel / resume buttons on the native run page


def test_cancel_button_stops_a_running_run(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c1")
    state.status = "running"
    state.save()
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "إلغاء الجولة" in html and "استكمال" not in html
        resp = client.post(f"/app/runs/{state.run_id}/cancel/")
        assert resp.status_code == 302
        assert resp["Location"] == f"/app/runs/{state.run_id}/"


def test_resume_button_shows_only_for_failed_or_canceled(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c2")  # status done
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "إلغاء الجولة" not in html and "استكمال الجولة" not in html
    state.status = "failed"
    state.save()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "استكمال الجولة" in html


def test_cancel_and_resume_reject_get(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c3")
    client, hosts = _client()
    with hosts:
        assert client.get(f"/app/runs/{state.run_id}/cancel/").status_code == 405
        assert client.get(f"/app/runs/{state.run_id}/resume/").status_code == 405


# ---------------------------------------------------------------------------
# M91: native stats page


def test_stats_page_aggregates_the_mirror(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    Run.objects.all().delete()
    _make_run(tmp_path, "s1")  # done, stack django, tokens 10/20
    state2 = _make_run(tmp_path, "s2")
    state2.status = "failed"
    state2.save()
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/stats/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "إجمالي الجولات" in html
        assert "خلصت" in html and "فشلت" in html
        assert "django" in html
        assert "20 / 40" in html  # token totals: two runs x 10/20


def test_stats_page_empty_state(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    Run.objects.all().delete()
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/stats/")
        assert resp.status_code == 200
        assert "مفيش جولات" in resp.content.decode("utf-8")


# ---------------------------------------------------------------------------
# M93: native ideas inbox + clients pages on /app/


def test_ideas_add_list_start_delete(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        resp = client.post(
            "/app/clients/add/",
            {"name": "أحمد", "company": "شركة التوصيل", "notes": "عميل مهم"},
        )
        assert resp.status_code == 302
        from wukala.dj.context import CTX

        cid = CTX.ops.list_clients()[0]["id"]
        resp = client.post(
            "/app/ideas/add/", {"text": "تطبيق دليفري للأكل", "client_id": cid}
        )
        assert resp.status_code == 302
        resp = client.get("/app/ideas/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "تطبيق دليفري للأكل" in html
        assert "أحمد" in html
        assert "في الصندوق" in html
        # start it natively: redirects to the new run's page
        idea_id = CTX.ops.list_ideas()[0]["id"]
        resp = client.post(f"/app/ideas/{idea_id}/start/")
        assert resp.status_code == 302
        assert resp["Location"].startswith("/app/runs/")
        idea = CTX.ops.list_ideas()[0]
        assert idea["status"] == "started"
        assert idea["run_id"]
        # started idea links to its run and shows the client brief flowed in
        resp = client.get("/app/ideas/")
        html = resp.content.decode("utf-8")
        assert "اتحولت لجولة" in html
        # delete works
        resp = client.post(f"/app/ideas/{idea_id}/delete/")
        assert resp.status_code == 302
        assert CTX.ops.list_ideas() == []


def test_ideas_post_only_and_empty_state(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        assert client.get("/app/ideas/add/").status_code == 405
        resp = client.get("/app/ideas/")
        assert resp.status_code == 200
        assert "الصندوق فاضي" in resp.content.decode("utf-8")


def test_clients_add_list_delete(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/clients/")
        assert "مفيش عملاء" in resp.content.decode("utf-8")
        resp = client.post(
            "/app/clients/add/",
            {"name": "منى", "company": "استوديو", "notes": "بتحب البساطة"},
        )
        assert resp.status_code == 302
        resp = client.get("/app/clients/")
        html = resp.content.decode("utf-8")
        assert "منى" in html and "استوديو" in html and "بتحب البساطة" in html
        from wukala.dj.context import CTX

        cid = CTX.ops.list_clients()[0]["id"]
        resp = client.post(f"/app/clients/{cid}/delete/")
        assert resp.status_code == 302
        assert CTX.ops.list_clients() == []
        assert client.get("/app/clients/add/").status_code == 405


def test_nav_links_ideas_and_clients(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        html = client.get("/app/").content.decode("utf-8")
        assert "/app/ideas/" in html
        assert "/app/clients/" in html


# ---------------------------------------------------------------------------
# M94: native queue page on /app/


def test_queue_add_list_dequeue(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    from wukala.dj.context import CTX

    monkeypatch.setattr(CTX.ops, "_pump_queue", lambda: None)  # keep items queued
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/queue/")
        assert "الطابور فاضي" in resp.content.decode("utf-8")
        resp = client.post("/app/clients/add/", {"name": "سامي"})
        cid = CTX.ops.list_clients()[0]["id"]
        resp = client.post(
            "/app/queue/add/",
            {"idea": "موقع مطعم", "stack": "django", "client_id": cid},
        )
        assert resp.status_code == 302
        resp = client.get("/app/queue/")
        html = resp.content.decode("utf-8")
        assert "موقع مطعم" in html and "سامي" in html and "في الطابور" in html
        qid = CTX.ops.list_queue()[0]["id"]
        resp = client.post(f"/app/queue/{qid}/delete/")
        assert resp.status_code == 302
        assert CTX.ops.list_queue() == []
        assert client.get("/app/queue/add/").status_code == 405


def test_queue_enqueue_pumps_a_run(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    from wukala.dj.context import CTX

    client, hosts = _client()
    with hosts:
        resp = client.post("/app/queue/add/", {"idea": "لعبة ذاكرة"})
        assert resp.status_code == 302
        items = CTX.ops.list_queue()
        assert len(items) == 1
        # the pump started it in-process; status moved past plain queuing
        assert items[0]["status"] in ("queued", "running", "done", "failed")


def test_nav_link_queue(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        html = client.get("/app/").content.decode("utf-8")
        assert "/app/queue/" in html


# ---------------------------------------------------------------------------
# M95: native memory-cards page on /app/


def test_memory_page_lists_cards_with_run_links(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "mm1")
    (state.dir / "09-memory-card.md").write_text(
        "قرار: استخدمنا جانجو عشان العميل طلبه\n", encoding="utf-8"
    )
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/memory/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "ذاكرة الشركة" in html
        assert "استخدمنا جانجو" in html
        assert f"/app/runs/{state.run_id}/" in html
        assert "تطبيق مصاريف" in html


def test_memory_page_empty_state_and_missing_cards(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    _make_run(tmp_path, "mm2")  # a run without a memory card
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/memory/")
        assert resp.status_code == 200
        assert "لسه مفيش كروت ذاكرة" in resp.content.decode("utf-8")


def test_nav_link_memory(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        html = client.get("/app/").content.decode("utf-8")
        assert "/app/memory/" in html


# ---------------------------------------------------------------------------
# M96: native cross-run search page on /app/


def test_search_page_finds_artifact_text(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "s1")
    (state.dir / "09-memory-card.md").write_text(
        "العميل طلب بوابة دفع إلكتروني\n", encoding="utf-8"
    )
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/search/", {"q": "بوابة دفع"})
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "بوابة دفع" in html
        assert "09-memory-card.md" in html
        assert f"/app/runs/{state.run_id}/" in html
        # memory cards are top-level .md files, so they link to the viewer
        assert f"/app/runs/{state.run_id}/files/09-memory-card.md" in html


def test_search_page_no_query_and_no_results(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/search/")
        assert resp.status_code == 200
        assert "بحث في كل الجولات" in resp.content.decode("utf-8")
        resp = client.get("/app/search/", {"q": "كلمهمشموجودةأبداً"})
        assert "مفيش نتائج" in resp.content.decode("utf-8")


def test_nav_link_search(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        html = client.get("/app/").content.decode("utf-8")
        assert "/app/search/" in html


# ---------------------------------------------------------------------------
# M97: native digest page on /app/


def test_digest_page_renders_period_report(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    _make_run(tmp_path, "d1")  # a done run inside the default window
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/digest/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "ملخص الشغل" in html
        assert "تطبيق مصاريف" in html  # the run's idea appears in the digest
        resp = client.get("/app/digest/", {"days": "30"})
        assert resp.status_code == 200
        resp = client.get("/app/digest/", {"days": "abc"})  # falls back to 7
        assert resp.status_code == 200


def test_nav_link_digest(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    client, hosts = _client()
    with hosts:
        html = client.get("/app/").content.decode("utf-8")
        assert "/app/digest/" in html


# ---------------------------------------------------------------------------
# M98: verdict votes visible on the native run page

VOTES_DOC = """# Verdict self-consistency vote (Wang et al., arXiv:2203.11171)

Early-stopping (ESC, arXiv:2401.10480): stopped after 2 of 3 samples - the rest could not change the majority.

Guided decoding (Outlines, arXiv:2307.09702): 2/2 samples schema-valid.

Votes: 2 of 3 -> APPROVED: 2

## Sample 1 (verdict: APPROVED)
looks good

Verdict: APPROVED
"""


def test_run_page_shows_verdict_votes(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "v1")
    (state.dir / "06b-verdict-votes.md").write_text(VOTES_DOC, encoding="utf-8")
    client, hosts = _client()
    with hosts:
        resp = client.get(f"/app/runs/{state.run_id}/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "تصويت المراجع" in html
        assert "موافقة: 2" in html
        assert "إيقاف مبكر (ESC)" in html
        assert f"/app/runs/{state.run_id}/files/06b-verdict-votes.md" in html


def test_run_page_without_votes_file_has_no_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "v2")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "تصويت المراجع" not in html


CANVAS_DOC = """# كانفس البيزنس
## شرائح العملاء
أصحاب المحلات الصغيرة
## المشكلة
صعوبة تتبع الطلبات
## نطاق الـ MVP
تطبيق طلبات بسيط
"""

FIT_DOC = """# فحص ملاءمة المنتج
## داخل نطاق الـ MVP
تطبيق الطلبات اتبنى
## خارج النطاق
لوحة تحليلات
## ناقص من الـ MVP
إشعارات
Fit: PARTIAL
"""


def test_run_page_shows_business_canvas_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c1")
    (state.dir / "01a-business-canvas.md").write_text(CANVAS_DOC, encoding="utf-8")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "كانفس البيزنس" in html
        assert "شرائح العملاء" in html
        assert f"/app/runs/{state.run_id}/files/01a-business-canvas.md" in html


def test_run_page_shows_product_fit_verdict(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c2")
    (state.dir / "05p-product-fit.md").write_text(FIT_DOC, encoding="utf-8")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "ملاءمة المنتج لنطاق الـ MVP" in html
        assert "مطابق جزئيا" in html
        assert f"/app/runs/{state.run_id}/files/05p-product-fit.md" in html


def test_run_page_without_business_files_has_no_cards(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "c3")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "كانفس البيزنس" not in html
        assert "ملاءمة المنتج لنطاق الـ MVP" not in html


RESEARCH_WITH_MARKET = """# بحث
نتائج البحث العلمية هنا

## نتائج السوق والمنافسين (عبر duckduckgo)

1. Acme Food Delivery
   https://acme.example
   منافس في توصيل الأكل
2. QuickCart
   https://quickcart.example
   منافس تاني
"""


def test_competitors_page_aggregates_across_runs(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    a = _make_run(tmp_path, "comp-a")
    (a.dir / "01-research.md").write_text(RESEARCH_WITH_MARKET, encoding="utf-8")
    b = _make_run(tmp_path, "comp-b")
    (b.dir / "01-research.md").write_text(RESEARCH_WITH_MARKET, encoding="utf-8")
    client, hosts = _client()
    with hosts:
        resp = client.get("/app/competitors/")
        assert resp.status_code == 200
        html = resp.content.decode("utf-8")
        assert "المنافسون" in html
        assert "Acme Food Delivery" in html
        assert "https://acme.example" in html
        assert "2 جولة" in html  # found in both runs
        assert a.run_id in html and b.run_id in html


def test_competitors_page_empty_without_market_results(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    _make_run(tmp_path, "comp-c")
    client, hosts = _client()
    with hosts:
        html = client.get("/app/competitors/").content.decode("utf-8")
        assert "لسه مفيش منافسين" in html


def test_stats_page_shows_fit_trend(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    a = _make_run(tmp_path, "fit-a")
    (a.dir / "05p-product-fit.md").write_text(
        "# فحص\nFit: YES\n", encoding="utf-8"
    )
    b = _make_run(tmp_path, "fit-b")
    (b.dir / "05p-product-fit.md").write_text(
        "# فحص\nFit: PARTIAL\n", encoding="utf-8"
    )
    client, hosts = _client()
    with hosts:
        html = client.get("/app/stats/").content.decode("utf-8")
        assert "ملاءمة المنتج للـ MVP" in html
        assert "مطابق: 1" in html
        assert "مطابق جزئيا: 1" in html
        assert "غير مطابق: 0" in html
        assert "2 جولة اتفحصت" in html


def test_stats_page_hides_fit_trend_without_checks(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    _make_run(tmp_path, "fit-c")
    client, hosts = _client()
    with hosts:
        html = client.get("/app/stats/").content.decode("utf-8")
        assert "ملاءمة المنتج للـ MVP" not in html


def test_run_page_shows_perceived_spec_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "sp1")
    (state.dir / "04c-perceived-spec.md").write_text(
        "## PERCEIVED SPEC\n- تتبع المصاريف\n- خارج النطاق: PDF\n",
        encoding="utf-8",
    )
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "المواصفة اللي المبرمج فهمها" in html
        assert "تتبع المصاريف" in html
        assert f"/app/runs/{state.run_id}/files/04c-perceived-spec.md" in html


def test_run_page_without_perceived_spec_has_no_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "sp2")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "المواصفة اللي المبرمج فهمها" not in html


def test_run_page_shows_assumptions_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "as1")
    (state.dir / "01b-assumptions.md").write_text(
        "## OPEN QUESTIONS AND ASSUMPTIONS\n- افترضنا: ويب\n", encoding="utf-8"
    )
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "أسئلة مفتوحة وافتراضات الفريق" in html
        assert f"/app/runs/{state.run_id}/files/01b-assumptions.md" in html


def test_run_page_without_assumptions_has_no_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "as2")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "أسئلة مفتوحة وافتراضات الفريق" not in html


def _write_suggestions(state):
    import json as _json

    (state.dir / "suggestions.json").write_text(
        _json.dumps(
            [
                {"id": "s1", "priority": "HIGH", "title": "إضافة بحث", "reason": "أسهل", "status": "pending"},
                {"id": "s2", "priority": "LOW", "title": "ألوان", "reason": "", "status": "pending"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_run_page_shows_suggestions_and_approve_writes_file(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "sg1")
    _write_suggestions(state)
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "تعديلات مقترحة من الموديل" in html and "إضافة بحث" in html
        assert "ابدأ جولة بالتعديلات المعتمدة" not in html
        r = client.post(f"/app/runs/{state.run_id}/suggestions/s1/approve/")
        assert r.status_code == 302
        client.post(f"/app/runs/{state.run_id}/suggestions/s2/reject/")
        text = (state.dir / "09-approved-changes.md").read_text(encoding="utf-8")
        assert "إضافة بحث" in text and "ألوان" not in text
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "موافَق عليه" in html and "مرفوض" in html
        assert "ابدأ جولة بالتعديلات المعتمدة" in html
        assert client.get(f"/app/runs/{state.run_id}/suggestions/s1/approve/").status_code == 405


def test_apply_starts_followup_run_with_approved_only(tmp_path, monkeypatch):
    from wukala.dj import runsdb
    from wukala.dj.runsdb import views as v

    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "sg2")
    _write_suggestions(state)
    got = {}

    class FakeOps:
        runs_root = tmp_path / "runs"

        def start_run(self, idea):
            got["idea"] = idea
            return "newrun"

    monkeypatch.setattr(v.CTX, "ops", FakeOps(), raising=False)
    client, hosts = _client()
    with hosts:
        client.post(f"/app/runs/{state.run_id}/suggestions/s1/approve/")
        r = client.post(f"/app/runs/{state.run_id}/suggestions/apply/")
        assert r.status_code == 302 and r["Location"].endswith("/app/runs/newrun/")
    assert "إضافة بحث" in got["idea"] and "ألوان" not in got["idea"]
    assert "تطبيق مصاريف" in got["idea"]


def test_no_suggestions_no_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "sg3")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "تعديلات مقترحة من الموديل" not in html


def test_run_page_shows_investor_card_with_verdict(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "iv1")
    (state.dir / "01c-investor-view.md").write_text(
        "## INVESTOR CASE: حجج مع وضد\nFOR: سوق\nVerdict: GO\n", encoding="utf-8"
    )
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "رؤية المستثمر" in html and "الحكم: ماشي" in html
        assert f"/app/runs/{state.run_id}/files/01c-investor-view.md" in html


def test_run_page_without_investor_view_has_no_card(tmp_path, monkeypatch):
    _set_ctx(tmp_path, monkeypatch)
    state = _make_run(tmp_path, "iv2")
    client, hosts = _client()
    with hosts:
        html = client.get(f"/app/runs/{state.run_id}/").content.decode("utf-8")
        assert "رؤية المستثمر" not in html
