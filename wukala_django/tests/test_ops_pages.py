"""The ops pages: queue, schedules, ideas, clients, doctor, onboarding."""
import pytest
from django.contrib.auth import get_user_model

from wk_runs import ops
from wk_runs.models import Client, Idea, QueueItem, Run, Schedule


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user("mona", password="x", is_staff=True)


@pytest.fixture
def boss(db):
    return get_user_model().objects.create_user(
        "boss", password="x", is_staff=True, is_superuser=True
    )


@pytest.fixture
def logged(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def no_pipeline(monkeypatch):
    calls = []

    def fake_start(idea, client_name="", client="", stack="", owner=None, **kw):
        calls.append(idea)
        return Run.objects.create(run_id=f"run-{len(calls)}", idea=idea, status="running")

    monkeypatch.setattr(ops, "start_run_background", fake_start)
    return calls


def test_pages_need_a_login(client, db):
    for path in ("/app/queue/", "/app/schedules/", "/app/ideas/", "/app/clients/",
                 "/app/onboarding/", "/app/doctor/"):
        response = client.get(path)
        assert response.status_code in (302, 403), path


def test_pages_are_staff_only(client, db):
    nobody = get_user_model().objects.create_user("plain", password="x")
    client.force_login(nobody)
    assert client.get("/app/queue/").status_code == 403


def test_queue_page_lists_and_adds(logged, db, no_pipeline):
    page = logged.get("/app/queue/")
    assert page.status_code == 200
    assert "الطابور فاضي" in page.content.decode()
    added = logged.post("/app/queue/", {"idea": "لوحة تحكم"})
    assert added.status_code == 302
    assert QueueItem.objects.count() == 1
    page = logged.get("/app/queue/").content.decode()
    assert "لوحة تحكم" in page


def test_queue_page_refuses_a_bad_stack(logged, db, no_pipeline):
    logged.post("/app/queue/", {"idea": "حاجة", "stack": "nonsense"})
    assert QueueItem.objects.count() == 0
    assert "known:" in logged.get("/app/queue/").content.decode()


def test_queue_cancel_from_the_page(logged, db, no_pipeline):
    logged.post("/app/queue/", {"idea": "أول"})
    logged.post("/app/queue/", {"idea": "تاني"})
    waiting = QueueItem.objects.get(idea="تاني")
    assert logged.post(f"/app/queue/{waiting.public_id}/delete/").status_code == 302
    assert QueueItem.objects.filter(public_id=waiting.public_id).exists() is False


def test_schedules_page_add_and_delete(logged, db):
    page = logged.get("/app/schedules/")
    assert page.status_code == 200
    logged.post("/app/schedules/", {"idea": "تقرير", "every_minutes": "60"})
    schedule = Schedule.objects.get()
    assert schedule.every_minutes == 60
    assert "تقرير" in logged.get("/app/schedules/").content.decode()
    assert logged.post(f"/app/schedules/{schedule.public_id}/delete/").status_code == 302
    assert Schedule.objects.count() == 0


def test_schedules_page_shows_the_validation_error(logged, db):
    logged.post("/app/schedules/", {"idea": "x", "every_minutes": "0.5"})
    assert Schedule.objects.count() == 0
    assert "1-10080" in logged.get("/app/schedules/").content.decode()


def test_ideas_page_add_start_and_delete(logged, db, no_pipeline):
    assert logged.get("/app/ideas/").status_code == 200
    logged.post("/app/ideas/", {"text": "تطبيق حجز"})
    idea = Idea.objects.get()
    page = logged.get("/app/ideas/").content.decode()
    assert "تطبيق حجز" in page and "ابدأها" in page

    started = logged.post(f"/app/ideas/{idea.public_id}/start/")
    assert started.status_code == 302 and "/app/runs/run-1/" in started["Location"]
    idea.refresh_from_db()
    assert idea.status == "started" and no_pipeline == ["تطبيق حجز"]

    assert logged.post(f"/app/ideas/{idea.public_id}/delete/").status_code == 302
    assert Idea.objects.count() == 0


def test_clients_page_create_edit_and_delete(logged, db):
    assert logged.get("/app/clients/").status_code == 200
    logged.post("/app/clients/", {"name": "كافيه النور", "company": "النور",
                                  "notes": "بساطة", "templates": "تقرير قصير\nسعر\n"})
    client = Client.objects.get()
    assert client.templates == ["تقرير قصير", "سعر"]
    page = logged.get("/app/clients/").content.decode()
    assert "كافيه النور" in page

    edit = logged.get(f"/app/clients/?edit={client.public_id}")
    assert edit.status_code == 200
    assert "كافيه النور" in edit.content.decode()

    logged.post("/app/clients/", {"id": client.public_id, "name": "اسم تاني"})
    assert Client.objects.get().name == "اسم تاني"
    assert Client.objects.count() == 1

    logged.post(f"/app/clients/{client.public_id}/delete/")
    assert Client.objects.count() == 0


def test_clients_page_needs_a_name(logged, db):
    logged.post("/app/clients/", {"name": "  "})
    assert Client.objects.count() == 0
    assert "name is required" in logged.get("/app/clients/").content.decode()


def test_doctor_page_is_superuser_only(client, db, boss):
    staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/app/doctor/").status_code == 403
    client.force_login(boss)
    page = client.get("/app/doctor/")
    assert page.status_code == 200
    body = page.content.decode()
    assert "فحص قبل التشغيل" in body and "مستنيين في الطابور" in body


def test_onboarding_page_shows_the_six_steps(logged, db, settings):
    settings.WUKALA_PROVIDER = "mock"
    page = logged.get("/app/onboarding/")
    assert page.status_code == 200
    body = page.content.decode()
    for label in ("ملف الإعدادات", "الاتصال بالموديل", "موديل متنزّل",
                  "أول تشغيلة", "أول تسليم ناجح", "أول عميل"):
        assert label in body, label


def test_nav_links_reach_the_new_pages(logged, db):
    body = logged.get("/app/queue/").content.decode()
    for path in ("/app/queue/", "/app/schedules/", "/app/ideas/", "/app/clients/",
                 "/app/onboarding/"):
        assert f'href="{path}"' in body, path


def test_posted_forms_carry_a_csrf_token(logged, db):
    body = logged.get("/app/queue/").content.decode()
    assert "csrfmiddlewaretoken" in body
