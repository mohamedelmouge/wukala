"""The Arabic web UI (Django templates, no front-end framework).

Pages: the run list with the start form, one run's stages and files, one
artifact, cancel and resume. Every page needs a staff login; runs are
scoped to their owner unless the viewer is a superuser (see
wk_web.middleware.AccessMiddleware).
"""
from __future__ import annotations

from django.contrib import messages
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from wk_runs.models import Run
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
    return render(
        request,
        "wk_web/run_detail.html",
        {
            "run": run,
            "stages": stages,
            "artifacts": artifacts,
            "events": events,
            "deliverable": deliverable[:200],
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
    path = (run.dir / name).resolve()
    if not path.is_file() or not path.is_relative_to(run.dir.resolve()):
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
    start_run_background(resume_run_id=run.run_id)
    return redirect("wk_web:run_detail", run_id=run_id)
