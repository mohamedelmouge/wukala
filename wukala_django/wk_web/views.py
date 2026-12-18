"""The Arabic web UI (Django templates, no front-end framework).

Pages: the run list with the start form, one run's stages and files, one
artifact, cancel and resume, and the company's own pages - the queue,
schedules, the ideas inbox, clients, the pre-flight check and the first-run
checklist. Every page needs a staff login; runs are scoped to their owner
unless the viewer is a superuser (see wk_web.middleware.AccessMiddleware).
"""
from __future__ import annotations

import re
import time

from django.contrib import messages
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from wk_runs import ops
from wk_runs.models import Client, QueueItem, Run, Schedule
from wk_runs.services import start_run_background

from .auth import visible_to

STATUS_AR = {"running": "شغالة", "done": "خلصت", "failed": "فشلت", "canceled": "اتلغت"}


def _runs_for(user):
    qs = Run.objects.all()
    if user is not None and user.is_authenticated and not user.is_superuser:
        qs = qs.filter(owner__username=user.get_username())
    return qs


def run_list(request):
    qs = _runs_for(request.user)
    status = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()
    if status:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(idea__icontains=q) | Q(client_name__icontains=q))
    runs = list(qs[:200])
    for run in runs:
        run.status_ar = STATUS_AR.get(run.status, run.status)
    counts = {row["status"]: row["n"] for row in _runs_for(request.user).values("status").annotate(n=Count("id"))}
    return render(
        request,
        "wk_web/run_list.html",
        {"runs": runs, "counts": counts, "status": status, "q": q, "status_choices": STATUS_AR},
    )


@require_POST
def start_run(request):
    idea = request.POST.get("idea", "").strip()
    if not idea:
        messages.error(request, "اكتب فكرة العميل الأول.")
        return redirect("wk_web:run_list")
    client_name = request.POST.get("client_name", "").strip()
    stack = request.POST.get("stack", "").strip()
    try:
        run = start_run_background(idea, client_name=client_name, stack=stack, owner=request.user if request.user.is_authenticated else None)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("wk_web:run_list")
    return redirect("wk_web:run_detail", run_id=run.run_id)


def _get_run(request, run_id):
    run = get_object_or_404(Run, run_id=run_id)
    owner = run.owner.get_username() if run.owner else ""
    if not visible_to(request.user, owner):
        raise Http404("run not found")
    return run


def run_detail(request, run_id):
    run = _get_run(request, run_id)
    stages = list(run.stages.all())
    for stage in stages:
        stage.status_ar = STATUS_AR.get(stage.status, stage.status)
        if stage.started_at and stage.finished_at:
            stage.seconds = int((stage.finished_at - stage.started_at).total_seconds())
        else:
            stage.seconds = None
    artifacts = list(run.artifacts.all())
    events = list(run.events.all()[:80])
    deliverable = []
    deliv = run.dir / "deliverable"
    if deliv.exists():
        for path in sorted(deliv.rglob("*")):
            if path.is_file():
                deliverable.append(str(path.relative_to(deliv)))
    run.status_ar = STATUS_AR.get(run.status, run.status)
    from wk_runs import suggestions as sugg

    items = sugg.load(run)
    return render(
        request,
        "wk_web/run_detail.html",
        {
            "suggestions": items,
            "approved_count": len(sugg.approved(items)),
            "has_approved_file": (run.dir / sugg.APPROVED_FILE).exists(),
            "run": run,
            "stages": stages,
            "artifacts": artifacts,
            "events": events,
            "deliverable": deliverable[:200],
            "report": (run.dir / "09-client-report-ar.md").exists(),
            "note": (run.dir / "note.txt").read_text(encoding="utf-8") if (run.dir / "note.txt").exists() else "",
            "cancel_file": (run.dir / "CANCEL").exists(),
        },
    )


def artifact(request, run_id, name):
    run = _get_run(request, run_id)
    row = run.artifacts.filter(name=name).first()
    if row is not None:
        return render(
            request, "wk_web/artifact.html", {"run": run, "name": name, "text": row.content}
        )
    try:
        path = (run.dir / name).resolve()
        inside = path.is_relative_to(run.dir.resolve())
    except (ValueError, OSError):
        # an embedded null byte or an unreadable path is a bad request
        raise Http404("bad path")
    if not path.is_file() or not inside:
        raise Http404("artifact not found")
    return FileResponse(open(path, "rb"), as_attachment=False, filename=name)


@require_POST
def cancel_run(request, run_id):
    run = _get_run(request, run_id)
    (run.dir).mkdir(parents=True, exist_ok=True)
    (run.dir / "CANCEL").write_text("cancel\n", encoding="utf-8")
    messages.info(request, "هتتوقف عند نهاية المرحلة الحالية.")
    return redirect("wk_web:run_detail", run_id=run_id)


@require_POST
def resume_run(request, run_id):
    run = _get_run(request, run_id)
    if run.status != "failed":
        messages.error(request, "الاستكمال متاح للتشغيلات اللي فشلت بس.")
        return redirect("wk_web:run_detail", run_id=run_id)
    from wk_runs.services import RunBusy

    try:
        start_run_background(resume_run_id=run.run_id)
    except RunBusy:
        messages.error(
            request, "التشغيلة دي شغالة بالفعل - استنى لما تخلص بدل ما تفتحها مرتين."
        )
    return redirect("wk_web:run_detail", run_id=run_id)


@require_POST
def delete_run(request, run_id):
    """Delete one finished run from its page, with its folder."""
    import shutil

    run = _get_run(request, run_id)
    if run.status == "running":
        messages.error(request, "التشغيلة شغالة - استناها تخلص أو الغيها الأول.")
        return redirect("wk_web:run_detail", run_id=run_id)
    run_dir = run.dir
    if run_dir.exists():
        from wk_core.fsutil import rmtree_retry

        try:
            rmtree_retry(run_dir)
        except OSError:
            messages.error(request, "مش قادر أحذف فولدر التشغيلة - يمكن ملف مفتوح فيه.")
            return redirect("wk_web:run_detail", run_id=run_id)
    run.delete()
    messages.info(request, "التشغيلة اتحذفت.")
    return redirect("wk_web:run_list")


@require_POST
def suggestion_decide(request, run_id, sid):
    """Approve or reject one of the reviewer's proposals on the run page."""
    from wk_runs import suggestions as sugg

    run = _get_run(request, run_id)
    action = (request.POST.get("action") or "").strip().lower()
    if action not in sugg.ACTIONS:
        messages.error(request, "طلب غير معروف.")
        return redirect("wk_web:run_detail", run_id=run_id)
    items = sugg.decide(run, sid, action)
    if items is None:
        messages.error(request, "مفيش اقتراح بالرقم ده.")
    elif action == "approve":
        messages.info(request, "التعديل اتسجل في 09-approved-changes.md.")
    elif action == "reject":
        messages.info(request, "التعديل اترفض.")
    else:
        messages.info(request, "التعديل رجع في الانتظار.")
    return redirect("wk_web:run_detail", run_id=run_id)


@require_POST
def followup_run(request, run_id):
    """Start a follow-up run from the approved changes."""
    from wk_runs import suggestions as sugg

    run = _get_run(request, run_id)
    idea = sugg.followup_idea(run)
    if not idea:
        messages.error(request, "مفيش تعديلات موافق عليها تعمل منها جولة جديدة.")
        return redirect("wk_web:run_detail", run_id=run_id)
    try:
        new_run = start_run_background(
            idea,
            client_name=run.client_name or "",
            client=run.client or "",
            stack=run.stack or "",
            owner=run.owner,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("wk_web:run_detail", run_id=run_id)
    messages.info(request, "جولة التعديلات بدأت.")
    return redirect("wk_web:run_detail", run_id=new_run.run_id)


# -- the company's own pages ------------------------------------------------


def _ints(raw, default=0):
    try:
        return float(raw or default)
    except (TypeError, ValueError):
        return default


def queue_page(request):
    """The run queue: what is waiting, and one more idea to wait."""
    if request.method == "POST":
        try:
            ops.enqueue(
                {
                    "idea": request.POST.get("idea", ""),
                    "stack": request.POST.get("stack", ""),
                    "client_id": request.POST.get("client_id", ""),
                },
                owner=request.user,
            )
            messages.success(request, "دخل الطابور.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("wk_web:queue")
    items = ops.list_queue()
    return render(
        request,
        "wk_web/queue.html",
        {
            "items": items,
            "clients": ops.list_clients(),
            "queued": sum(1 for i in items if i.status == "queued"),
        },
    )


@require_POST
def queue_cancel(request, qid):
    if ops.dequeue(qid):
        messages.success(request, "اتشال من الطابور.")
    else:
        messages.error(request, "الطلب ده مش في الطابور خلاص.")
    return redirect("wk_web:queue")


def schedules_page(request):
    """Scheduled ideas: fire once, or repeat."""
    if request.method == "POST":
        try:
            ops.save_schedule(
                {
                    "idea": request.POST.get("idea", ""),
                    "client_id": request.POST.get("client_id", ""),
                    "in_minutes": _ints(request.POST.get("in_minutes")),
                    "every_minutes": _ints(request.POST.get("every_minutes")),
                },
                owner=request.user,
            )
            messages.success(request, "اتجدولت.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("wk_web:schedules")
    return render(
        request,
        "wk_web/schedules.html",
        {"schedules": ops.list_schedules(), "clients": ops.list_clients()},
    )


@require_POST
def schedule_delete(request, sid):
    if ops.delete_schedule(sid):
        messages.success(request, "الجدولة اتشالت.")
    else:
        messages.error(request, "مفيش جدولة بالمعرّف ده.")
    return redirect("wk_web:schedules")


def ideas_page(request):
    """The ideas inbox: write it now, start it later."""
    if request.method == "POST":
        try:
            ops.add_idea(
                {"text": request.POST.get("text", ""), "client_id": request.POST.get("client_id", "")},
                owner=request.user,
            )
            messages.success(request, "الفكرة اتخزنت.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("wk_web:ideas")
    return render(
        request,
        "wk_web/ideas.html",
        {"ideas": ops.list_ideas(), "clients": ops.list_clients()},
    )


@require_POST
def idea_delete(request, idea_id):
    if ops.delete_idea(idea_id):
        messages.success(request, "الفكرة اتشالت.")
    else:
        messages.error(request, "مفيش فكرة بالمعرّف ده.")
    return redirect("wk_web:ideas")


@require_POST
def idea_start(request, idea_id):
    run = ops.start_idea(idea_id, owner=request.user)
    if run is None:
        messages.error(request, "الفكرة دي اتعملت خلاص أو مش موجودة.")
        return redirect("wk_web:ideas")
    return redirect("wk_web:run_detail", run_id=run.run_id)


def clients_page(request):
    """Client profiles: the brief a run is given."""
    editing = None
    edit_id = request.GET.get("edit", "").strip()
    if edit_id:
        editing = Client.objects.filter(public_id=edit_id).first()
    if request.method == "POST":
        data = {
            "id": request.POST.get("id", ""),
            "name": request.POST.get("name", ""),
            "company": request.POST.get("company", ""),
            "notes": request.POST.get("notes", ""),
            "templates": [
                line.strip()
                for line in request.POST.get("templates", "").splitlines()
                if line.strip()
            ],
        }
        try:
            ops.save_client(data)
            messages.success(request, "العميل اتحفظ.")
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("wk_web:clients")
    return render(
        request,
        "wk_web/clients.html",
        {"clients": ops.list_clients(), "editing": editing},
    )


@require_POST
def client_delete(request, client_id):
    if ops.delete_client(client_id):
        messages.success(request, "العميل اتشال.")
    else:
        messages.error(request, "مفيش عميل بالمعرّف ده.")
    return redirect("wk_web:clients")


def doctor_page(request):
    """The pre-flight check as a page (superuser-only, like the API)."""
    from .api import _doctor_payload

    return render(request, "wk_web/doctor.html", {"data": _doctor_payload()})


def onboarding_page(request):
    """The first-run checklist, the same six steps the API reports."""
    from .api import _onboarding_payload

    return render(request, "wk_web/onboarding.html", {"data": _onboarding_payload()})


def models_page(request):
    """Choose the model each role uses, from the models on this machine.

    He asked to change models without a terminal, so this is the screen: one
    row per role, a list of what the model server actually offers, a save
    button, and a test button that sends one small prompt to the chosen model
    and says what came back.

    Superuser only, because it writes the config file - the same rule the
    webhook follows. Only `models` and `roles` are writable here; the pipeline
    switches (run_tests, test_runner, host execution) are not reachable from
    this page at all.
    """
    from wk_teams.roles import ROLES

    from .api import _config, _health_payload, _write_models_and_roles

    if not request.user.is_superuser:
        messages.error(request, "الشاشة دي للأدمن بس.")
        return redirect("wk_web:run_list")

    cfg = _config()
    health = _health_payload()
    available = list(health.get("models") or [])

    if request.method == "POST":
        action = (request.POST.get("action") or "save").strip()
        if action == "test":
            model = (request.POST.get("model") or "").strip()
            ok, text = _test_model(cfg, model)
            (messages.success if ok else messages.error)(request, text)
            return redirect("wk_web:models")
        if action == "save":
            roles, models_map, error = _clean_model_choices(request.POST, available)
            if error:
                messages.error(request, error)
            else:
                from wk_runs.models import ConfigChange

                _write_models_and_roles(models_map, roles)
                summary = "، ".join(f"{k} → {v.get('model')}" for k, v in roles.items()) or "من غير تغيير"
                ConfigChange.objects.create(
                    user=request.user, key="models", summary=summary[:400]
                )
                messages.success(request, "اتحفظ. التشغيلات الجديدة هتستخدم الموديلات دي.")
            return redirect("wk_web:models")

    rows = []
    for role in ROLES:
        current = cfg.model_for(role.key)
        choices = list(dict.fromkeys([current, *available]))
        rows.append(
            {
                "key": role.key,
                "title_ar": role.title_ar,
                "title": role.title,
                "current": current,
                "choices": choices,
                "missing": bool(available) and current not in available,
            }
        )
    return render(
        request,
        "wk_web/models.html",
        {
            "rows": rows,
            "available": available,
            "reachable": bool(health.get("reachable")),
            "endpoint": health.get("endpoint") or "",
            "default_model": (cfg.raw.get("models") or {}).get("default", ""),
        },
    )


MODEL_NAME_RE = re.compile(r"^[\w][\w.:/@+\-]{0,119}$")


def _clean_model_choices(post, available):
    """Validate what the form sent. Returns (roles, models, error)."""
    from wk_teams.roles import ROLE_BY_KEY

    roles = {}
    for field, value in post.items():
        if not field.startswith("role_"):
            continue
        key = field[len("role_"):]
        if key not in ROLE_BY_KEY:
            return {}, {}, f"دور مش معروف: {key[:40]}"
        name = (value or "").strip()
        if name == "default":
            roles[key] = {"model": "default"}
            continue
        if not name:
            return {}, {}, "اختار موديل لكل دور."
        if not MODEL_NAME_RE.match(name):
            return {}, {}, f"اسم الموديل «{name[:40]}» مش صالح (مسافات أو رموز غريبة)."
        roles[key] = {"model": name}
    models_map = {}
    default = (post.get("models_default") or "").strip()
    if default:
        if not MODEL_NAME_RE.match(default):
            return {}, {}, "اسم الموديل الافتراضي مش صالح."
        models_map["default"] = default
    if not roles and not models_map:
        return {}, {}, "مفيش حاجة تتغير."
    return roles, models_map, ""


def _test_model(cfg, model):
    """One small prompt to one model. Returns (ok, arabic message)."""
    from wk_core.llm import OpenAICompatibleClient

    if not model or not MODEL_NAME_RE.match(model):
        return False, "اسم الموديل مش صالح."
    base_url = getattr(cfg, "base_url", "") or ""
    if not base_url:
        return False, "مفيش سيرفر موديلات مضبوط."
    client = OpenAICompatibleClient(
        base_url, api_key=getattr(cfg, "api_key", "") or "", timeout=30
    )
    started = time.time()
    try:
        answer = client.chat(
            model, [{"role": "user", "content": "اكتب كلمة واحدة: تمام"}], temperature=0
        )
    except Exception as exc:  # noqa: BLE001 - the answer is the message, not a crash
        return False, f"«{model}» مردش: {str(exc)[:160]}"
    seconds = time.time() - started
    return True, f"«{model}» شغال، رد في {seconds:.1f} ثانية: {answer.strip()[:60]}"


def cleanup_page(request):
    """Old failed/canceled runs: see them first, then delete on purpose."""
    from wk_runs.cleanup import delete_runs, find_stale_runs

    try:
        days = int(request.GET.get("days") or request.POST.get("days") or 30)
    except (TypeError, ValueError):
        days = 30
    days = max(1, days)
    if request.method == "POST":
        stale = find_stale_runs(days=days)
        removed = delete_runs([row["id"] for row in stale])
        messages.success(request, f"اتشالوا {removed} تشغيلة.")
        return redirect(f"{request.path}?days={days}")
    return render(
        request,
        "wk_web/cleanup.html",
        {"stale": find_stale_runs(days=days), "days": days},
    )


@require_POST
def run_note(request, run_id):
    """The note box on a run's page: set it, or clear it with an empty box."""
    run = _get_run(request, run_id)
    note = request.POST.get("note", "").strip()[:2000]
    target = run.dir / "note.txt"
    try:
        run.dir.mkdir(parents=True, exist_ok=True)
        if note:
            target.write_text(note, encoding="utf-8")
        else:
            target.unlink(missing_ok=True)
        messages.success(request, "الملاحظة اتحفظت." if note else "الملاحظة اتشالت.")
    except OSError:
        messages.error(request, "مش قادر أحفظ الملاحظة.")
    return redirect("wk_web:run_detail", run_id=run.run_id)
