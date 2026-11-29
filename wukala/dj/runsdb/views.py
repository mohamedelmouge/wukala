"""Native Django-template Arabic UI (M87) - the first pages of the
React-SPA replacement, built on the runsdb mirror with the official
Django template language (docs.djangoproject.com/en/5.2/topics/
templates/). The runs/ files stay canonical; the mirror is refreshed
best-effort on each read so the page, the admin and the terminal never
disagree. Loopback-local like the rest of the tool: no login here, the
admin keeps its own.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.http import Http404, HttpResponseNotAllowed
from django.shortcuts import redirect, render

from ..context import CTX
from ...state import RunState
from .models import Run, Stage
from .sync import sync_all, sync_run

_STATUS_AR = {
    "running": "شغالة",
    "done": "خلصت",
    "failed": "فشلت",
    "canceled": "اتلغت",
    "pending": "مستنية",
}


def _label(obj):
    obj.status_label = _STATUS_AR.get(obj.status, obj.status)
    return obj


def _refresh(run_id=None):
    """Best-effort mirror refresh; a missing DB never breaks the page."""
    try:
        if run_id is None:
            sync_all(CTX.ops.runs_root)
        else:
            run_dir = CTX.ops.runs_root / run_id
            if (run_dir / "state.json").exists():
                sync_run(RunState.load(run_dir))
    except Exception:
        pass


def run_list_page(request):
    _refresh()
    runs = [_label(r) for r in Run.objects.all()[:200]]
    return render(request, "runsdb/run_list.html", {"runs": runs})


def start_run_page(request):
    """POST form on /app/: start a run natively (M88). Uses the same
    Ops service the JSON API uses - the run executes IN-PROCESS on the
    threading WSGI server (no task queue): fine solo, not multi-user.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    idea = request.POST.get("idea", "").strip()
    if not idea:
        return redirect("runsdb-run-list-page")
    run_id = CTX.ops.start_run(idea)
    return redirect("runsdb-run-detail-page", run_id=run_id)


def run_detail_page(request, run_id: str):
    _refresh(run_id)
    try:
        run = Run.objects.get(run_id=run_id)
    except Run.DoesNotExist:
        raise Http404("run not found")
    _label(run)
    stages = []
    for stage in run.stages.all():
        _label(stage)
        if stage.started_at and stage.finished_at:
            seconds = (stage.finished_at - stage.started_at).total_seconds()
            stage.duration_label = f"{seconds:.0f} ث"
        else:
            stage.duration_label = "-"
        stages.append(stage)
    artifacts = list(run.artifacts.all())
    activity = _activity_tail(run)
    votes = _votes_summary(run)
    canvas = _canvas_card(run)
    fit = _fit_summary(run)
    spec = _spec_card(run)
    assumptions = _assumptions_card(run)
    suggestions = _load_suggestions(run.run_dir)
    investor = _investor_card(run)
    return render(
        request,
        "runsdb/run_detail.html",
        {
            "run": run,
            "stages": stages,
            "artifacts": artifacts,
            "activity": activity,
            "is_running": run.status == "running",
            "votes": votes,
            "canvas": canvas,
            "fit": fit,
            "spec": spec,
            "assumptions": assumptions,
            "suggestions": suggestions,
            "investor": investor,
            "suggestions_approved": any(
                x.get("status") == "approved" for x in suggestions
            ),
        },
    )


def _activity_tail(run, lines: int = 30) -> str:
    """Last lines of the run's live activity log (M89). The files stay
    canonical - this reads 00-activity.log straight from the run dir.
    """
    try:
        log = Path(run.run_dir) / "00-activity.log"
        if not log.is_file():
            return ""
        tail = log.read_text(encoding="utf-8").splitlines()[-lines:]
        return "\n".join(tail)
    except Exception:
        return ""


def _votes_summary(run):
    """Vote tally for the run page (M98): how the reviewer actually voted
    (self-consistency, Wang et al., arXiv:2203.11171 - M57; ESC
    early-stopping, Li et al., arXiv:2401.10480 - M74), parsed from the
    run's own 06b-verdict-votes.md. None when no vote happened yet.
    """
    import re

    try:
        path = Path(run.run_dir) / "06b-verdict-votes.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^Votes: (\d+) of (\d+) -> (.+)$", text, re.M)
    if not m:
        return None
    taken, total, tally = m.groups()
    items = []
    for pair in tally.split(","):
        if ":" not in pair:
            continue
        key, n = pair.split(":", 1)
        key = key.strip()
        label = (
            "موافقة"
            if key == "APPROVED"
            else ("طلب تعديلات" if key == "CHANGES REQUESTED" else key)
        )
        items.append({"label": label, "n": n.strip(), "approve": key == "APPROVED"})
    if not items:
        return None
    return {
        "taken": taken,
        "total": total,
        "items": items,
        "esc": "Early-stopping" in text,
        "name": "06b-verdict-votes.md",
    }


def _canvas_card(run):
    """Business canvas card (M102): the canvas the researcher wrote for
    the idea's own business (M99, MaRGen arXiv:2508.01370), shown on the
    run page with a short preview. None when the run has no canvas.
    """
    try:
        path = Path(run.run_dir) / "01a-business-canvas.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    preview = text[:500]
    if len(text) > 500:
        preview += " ..."
    return {"preview": preview, "name": "01a-business-canvas.md"}


def _assumptions_card(run):
    """Assumptions card (M108): the open questions the researcher found in
    the idea and the assumption taken for each (ClarifyGPT,
    arXiv:2310.10996). None when the section was skipped.
    """
    try:
        path = Path(run.run_dir) / "01b-assumptions.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    preview = text[:500]
    if len(text) > 500:
        preview += " ..."
    return {"preview": preview, "name": "01b-assumptions.md"}


def _spec_card(run):
    """Perceived-spec card (M106): what the dev understood it must build
    (M105, Specine arXiv:2509.01313), shown on the run page with a short
    preview so spec drift is visible without opening files. None when
    the dev skipped the section.
    """
    try:
        path = Path(run.run_dir) / "04c-perceived-spec.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    preview = text[:500]
    if len(text) > 500:
        preview += " ..."
    return {"preview": preview, "name": "04c-perceived-spec.md"}


def _fit_summary(run):
    """Product-fit card (M102): the post-build check against the canvas
    MVP scope (M101, ReqToCode arXiv:2603.13999), with its verdict as a
    colored pill. None when no fit check was written for the run.
    """
    import re

    try:
        path = Path(run.run_dir) / "05p-product-fit.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"Fit:\s*(YES|PARTIAL|NO)", text)
    verdict = m.group(1) if m else ""
    label = {"YES": "مطابق للنطاق", "PARTIAL": "مطابق جزئيا", "NO": "غير مطابق"}.get(
        verdict, ""
    )
    return {
        "verdict": verdict,
        "label": label,
        "css": {"YES": "done", "PARTIAL": "pending", "NO": "failed"}.get(
            verdict, "pending"
        ),
        "name": "05p-product-fit.md",
    }


def stats_page(request):
    """Native stats page (M91): aggregates over the runsdb mirror -
    totals, status breakdown, per-stack counts and token usage. The
    mirror refreshes best-effort on read like every /app/ page.
    """
    _refresh()
    from django.db.models import Count, Sum

    runs = Run.objects.all()
    by_status = [
        (row["status"], _STATUS_AR.get(row["status"], row["status"]), row["n"])
        for row in runs.values("status").annotate(n=Count("id")).order_by("-n")
    ]
    by_stack = list(
        runs.exclude(stack="")
        .values("stack")
        .annotate(n=Count("id"))
        .order_by("-n")
    )
    tokens = Stage.objects.aggregate(
        prompt=Sum("tokens_prompt"), completion=Sum("tokens_completion")
    )
    fit_trend = _fit_trend()
    return render(
        request,
        "runsdb/stats.html",
        {
            "total": runs.count(),
            "by_status": by_status,
            "by_stack": by_stack,
            "tokens_prompt": tokens["prompt"] or 0,
            "tokens_completion": tokens["completion"] or 0,
            "fit_trend": fit_trend,
        },
    )


def _fit_trend():
    """Product-fit trend for the stats page (M104): the M101 checks
    (ReqToCode traceability, arXiv:2603.13999) aggregated across runs -
    how often the company builds inside its own MVP scope. None when no
    run has a fit check yet. File reads only.
    """
    import re

    from ...state import list_runs

    counts = {"YES": 0, "PARTIAL": 0, "NO": 0, "NONE": 0}
    checked = 0
    for run_id in list_runs(CTX.ops.runs_root)[:200]:
        path = CTX.ops.runs_root / run_id / "05p-product-fit.md"
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        checked += 1
        m = re.search(r"Fit:\s*(YES|PARTIAL|NO)", text)
        counts[m.group(1) if m else "NONE"] += 1
    if not checked:
        return None
    return {
        "checked": checked,
        "yes": counts["YES"],
        "partial": counts["PARTIAL"],
        "no": counts["NO"],
        "unparsed": counts["NONE"],
    }


def _investor_card(run):
    """Investor view card (M111): for/against arguments, verdict and the
    riskiest-assumption test the canvas call produced (DIALECTIC
    arXiv:2603.12274 adapted; Synthetic Founders arXiv:2509.02605).
    None when the model skipped the sections."""
    import re as _re

    try:
        path = Path(run.run_dir) / "01c-investor-view.md"
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    m = _re.search(r"Verdict:\s*(GO|PIVOT|STOP)", text, _re.I)
    label = {"GO": "ماشي", "PIVOT": "غيّر الاتجاه", "STOP": "وقّف"}
    verdict = m.group(1).upper() if m else ""
    preview = text[:700] + (" ..." if len(text) > 700 else "")
    return {
        "preview": preview,
        "verdict": verdict,
        "verdict_label": label.get(verdict, ""),
        "name": "01c-investor-view.md",
    }


def _load_suggestions(run_dir):
    """Model-proposed modifications awaiting the client's decision (M110)."""
    try:
        path = Path(run_dir) / "suggestions.json"
        if not path.is_file():
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in data if isinstance(x, dict) and x.get("id")]


def _write_approved(run_dir, items):
    approved = [x for x in items if x.get("status") == "approved"]
    target = Path(run_dir) / "09-approved-changes.md"
    if not approved:
        target.unlink(missing_ok=True)
        return
    lines = ["# التعديلات اللي العميل وافق عليها", ""]
    for x in approved:
        why = f" - {x['reason']}" if x.get("reason") else ""
        lines.append(f"- {x['title']}{why}")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def suggestion_decide_page(request, run_id: str, sid: str, decision: str):
    """Approve or reject one model-proposed modification (M110). Only the
    client's click changes a status; nothing is applied by itself."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    if decision not in ("approve", "reject", "reset"):
        raise Http404("bad decision")
    _refresh(run_id)
    try:
        run = Run.objects.get(run_id=run_id)
    except Run.DoesNotExist:
        raise Http404("run not found")
    items = _load_suggestions(run.run_dir)
    hit = False
    for x in items:
        if x["id"] == sid:
            x["status"] = {"approve": "approved", "reject": "rejected", "reset": "pending"}[decision]
            hit = True
    if not hit:
        raise Http404("suggestion not found")
    Path(run.run_dir, "suggestions.json").write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_approved(run.run_dir, items)
    return redirect("runsdb-run-detail-page", run_id=run_id)


def suggestion_apply_page(request, run_id: str):
    """Start a follow-up run whose brief is the original idea plus the
    approved modifications (M110)."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    _refresh(run_id)
    try:
        run = Run.objects.get(run_id=run_id)
    except Run.DoesNotExist:
        raise Http404("run not found")
    approved = [x for x in _load_suggestions(run.run_dir) if x.get("status") == "approved"]
    if not approved:
        return redirect("runsdb-run-detail-page", run_id=run_id)
    brief = (run.idea or "").strip() + "\n\nتعديلات معتمدة من العميل على النسخة السابقة:\n"
    brief += "\n".join(f"- {x['title']}" for x in approved)
    new_id = CTX.ops.start_run(brief)
    return redirect("runsdb-run-detail-page", run_id=new_id)


def cancel_run_page(request, run_id: str):
    """Cancel button on the native run page (M90) - same Ops call the
    JSON API uses, so the terminal, the old dashboard and /app/ agree.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.cancel_run(run_id)
    return redirect("runsdb-run-detail-page", run_id=run_id)


def resume_run_page(request, run_id: str):
    """Resume button (M90): only a failed/inactive run can be resumed
    (Ops enforces it); the page just returns to the run either way.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.resume_run(run_id)
    return redirect("runsdb-run-detail-page", run_id=run_id)


def artifact_page(request, run_id: str, name: str):
    """View one run artifact in the browser (M89), HTML-escaped in a
    <pre>. The path is re-resolved under the run dir, same guard as the
    admin download - a tampered name cannot escape it.
    """
    _refresh(run_id)
    try:
        run = Run.objects.get(run_id=run_id)
    except Run.DoesNotExist:
        raise Http404("run not found")
    artifact = run.artifacts.filter(name=name).first()
    if artifact is None:
        raise Http404("artifact not found")
    base = Path(run.run_dir).resolve()
    target = (base / artifact.name).resolve()
    if base not in target.parents or not target.is_file():
        raise Http404("file not found")
    try:
        content = target.read_text(encoding="utf-8")
    except (UnicodeDecodeError, ValueError):
        content = "(ملف ثنائي مش بيتعرض هنا)"
    return render(
        request,
        "runsdb/artifact.html",
        {"run": run, "artifact": artifact, "content": content},
    )


_IDEA_STATUS_AR = {"inbox": "في الصندوق", "started": "اتحولت لجولة"}


def _stamp(item):
    import time

    item["created_label"] = time.strftime(
        "%Y-%m-%d %H:%M", time.localtime(item.get("created_at", 0) or 0)
    )
    return item


def ideas_page(request):
    """Native ideas inbox (M93): the same JSON store the JSON API and
    the old dashboard use, so every interface agrees. No mirror here -
    the files ARE the store, read fresh on each request.
    """
    ideas = [_stamp(dict(i)) for i in CTX.ops.list_ideas()]
    clients = CTX.ops.list_clients()
    names = {c["id"]: c["name"] for c in clients}
    for i in ideas:
        i["status_label"] = _IDEA_STATUS_AR.get(i["status"], i["status"])
        i["client_name"] = names.get(i.get("client_id", ""), "")
    return render(
        request, "runsdb/ideas.html", {"ideas": ideas, "clients": clients}
    )


def idea_add_page(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.add_idea(
        {
            "text": request.POST.get("text", ""),
            "client_id": request.POST.get("client_id", ""),
        }
    )
    return redirect("runsdb-ideas-page")


def idea_start_page(request, idea_id: str):
    """Turn an inbox idea into a run natively (same Ops.start_idea the
    JSON API uses). Runs in-process like the start form on /app/."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    run_id = CTX.ops.start_idea(idea_id)
    if run_id:
        return redirect("runsdb-run-detail-page", run_id=run_id)
    return redirect("runsdb-ideas-page")


def idea_delete_page(request, idea_id: str):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.delete_idea(idea_id)
    return redirect("runsdb-ideas-page")


def clients_page(request):
    """Native clients page (M93) over the same clients JSON store."""
    clients = [_stamp(dict(c)) for c in CTX.ops.list_clients()]
    return render(request, "runsdb/clients.html", {"clients": clients})


def client_add_page(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.save_client(
        {
            "name": request.POST.get("name", ""),
            "company": request.POST.get("company", ""),
            "notes": request.POST.get("notes", ""),
        }
    )
    return redirect("runsdb-clients-page")


def client_delete_page(request, cid: str):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.delete_client(cid)
    return redirect("runsdb-clients-page")


_QUEUE_STATUS_AR = {
    "queued": "في الطابور",
    "running": "شغالة",
    "done": "خلصت",
    "failed": "فشلت",
}


def queue_page(request):
    """Native run-queue page (M94) over the same wukala.queue.json the
    JSON API uses. Enqueueing here pumps the queue exactly like the old
    dashboard: the next idea starts when nothing is running.
    """
    import time

    items = []
    for i in CTX.ops.list_queue():
        i = dict(i)
        i["created_label"] = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(i.get("added_at", 0) or 0)
        )
        i["status_label"] = _QUEUE_STATUS_AR.get(i["status"], i["status"])
        items.append(i)
    clients = CTX.ops.list_clients()
    names = {c["id"]: c["name"] for c in clients}
    for i in items:
        i["client_name"] = names.get(i.get("client_id", ""), "")
    return render(
        request, "runsdb/queue.html", {"items": items, "clients": clients}
    )


def queue_add_page(request):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.enqueue(
        {
            "idea": request.POST.get("idea", ""),
            "stack": request.POST.get("stack", ""),
            "client_id": request.POST.get("client_id", ""),
        }
    )
    return redirect("runsdb-queue-page")


def queue_delete_page(request, qid: str):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    CTX.ops.dequeue(qid)
    return redirect("runsdb-queue-page")


def memory_page(request):
    """Native memory page (M95): browsable cross-run memory cards - the
    GraphRAG-style distilled summaries (Edge et al., arXiv:2404.16130,
    M58) the agency writes after each run. Cards are plain files
    (09-memory-card.md) in the run dirs; files stay canonical.
    """
    from ...state import RunState, list_runs

    cards = []
    for run_id in list_runs(CTX.ops.runs_root)[:100]:
        card = CTX.ops.runs_root / run_id / "09-memory-card.md"
        if not card.is_file():
            continue
        try:
            content = card.read_text(encoding="utf-8")
        except OSError:
            continue
        try:
            idea = RunState.load(CTX.ops.runs_root / run_id).idea
        except Exception:
            idea = ""
        cards.append({"run_id": run_id, "idea": idea, "content": content})
    return render(request, "runsdb/memory.html", {"cards": cards})


def search_page(request):
    """Native cross-run search (M96): instant substring search over every
    run's artifacts and memory cards - the same on-disk store the RAG
    retrieval (Lewis et al., arXiv:2005.11401) reads for the agents, now
    searchable by the user. No LLM calls.
    """
    from ...search import search_artifacts

    q = request.GET.get("q", "").strip()
    results = []
    if q:
        try:
            results = search_artifacts(CTX.ops.runs_root, q, limit=50)
        except ValueError:
            results = []
        for r in results:
            # the native artifact viewer only takes top-level file names
            r["viewable"] = "/" not in r["file"] and r["file"].endswith(".md")
    return render(request, "runsdb/search.html", {"q": q, "results": results})


def competitors_page(request):
    """Native competitors page (M103): every competitor the live market
    search surfaced across all runs - the data behind the grounded
    competitors section of the business canvas (M100; RAG grounding,
    Lewis et al., arXiv:2005.11401) - grouped by competitor with the
    runs that found each. Reads run files directly; no model calls.
    """
    import re

    from ...state import list_runs

    groups: dict = {}
    for run_id in list_runs(CTX.ops.runs_root)[:100]:
        research = CTX.ops.runs_root / run_id / "01-research.md"
        if not research.is_file():
            continue
        try:
            text = research.read_text(encoding="utf-8")
        except OSError:
            continue
        idx = text.find("## نتائج السوق والمنافسين")
        if idx < 0:
            continue
        section = text[idx:]
        for m in re.finditer(r"^\d+\.\s+(.+?)\n\s+(\S+)", section, re.M):
            title, url = m.group(1).strip(), m.group(2).strip()
            key = title.lower()
            g = groups.setdefault(key, {"title": title, "url": url, "runs": []})
            if run_id not in g["runs"]:
                g["runs"].append(run_id)
    competitors = sorted(
        groups.values(), key=lambda g: (-len(g["runs"]), g["title"])
    )
    return render(
        request, "runsdb/competitors.html", {"competitors": competitors}
    )


def digest_page(request):
    """Native digest page (M97): the period report of what the company
    shipped, generated from persisted run states only (no LLM calls) -
    the same digest the API serves at /api/digest, now a native Arabic
    page. The reports it summarizes are ALCE-grounded (Gao et al.,
    arXiv:2305.14627, M83).
    """
    from ...digest import build_digest

    try:
        days = int(request.GET.get("days", "7"))
    except ValueError:
        days = 7
    if days not in (1, 7, 30):
        days = 7
    digest = build_digest(CTX.ops.runs_root, days=days)
    return render(
        request, "runsdb/digest.html", {"digest": digest, "days": days}
    )
