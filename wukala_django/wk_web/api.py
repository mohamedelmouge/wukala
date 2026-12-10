"""The JSON API the tool's own client talks to.

Ported from the original stdlib server's `/api/...` surface, endpoint for
endpoint, with the same payload shapes. Django owns the state now, so the
run rows are the source of truth and the run folder supplies the files.

Read-only except for starting and cancelling runs: pipeline config is never
writable over the API (Mohamed's rule - a web form must not be able to
change how code gets executed).
"""
from __future__ import annotations

import difflib
import io
import json
import zipfile
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from wk_core.config import load_config
from wk_core.llm import OpenAICompatibleClient
from wk_runs.digest import build_digest
from wk_runs.engine import STAGE_TITLES_AR, STAGES
from wk_runs.models import Run
from wk_runs.search import search_artifacts
from wk_runs.services import start_run_background
from wk_teams.roles import ROLE_BY_KEY
from wk_teams.stacks import profile_for

from .auth import visible_to

SKIP_PARTS = {"__pycache__", ".pytest_cache"}
BINARY_NOTE = "(ملف ثنائي مش بيتعرض هنا)"


def _json(data, code: int = 200):
    return JsonResponse(data, status=code, safe=False, json_dumps_params={"ensure_ascii": False})


def _denied():
    return _json({"error": "لازم تسجل دخول الأول"}, code=401)


def _not_found():
    return _json({"error": "not found"}, code=404)


def _runs_for(user):
    qs = Run.objects.all()
    if user is not None and user.is_authenticated and not user.is_superuser:
        qs = qs.filter(owner__username=user.get_username())
    return qs


def _get_run(request, run_id):
    try:
        run = Run.objects.get(run_id=run_id)
    except Run.DoesNotExist:
        return None
    owner = run.owner.get_username() if run.owner else ""
    if not visible_to(request.user, owner):
        return None
    return run


def _note(run_dir: Path) -> str:
    try:
        return (run_dir / "note.txt").read_text(encoding="utf-8").strip()[:2000]
    except OSError:
        return ""


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _totals(run) -> dict:
    tokens = 0
    finished = []
    for rec in run.stages.all():
        try:
            tokens += int(rec.tokens_prompt or 0) + int(rec.tokens_completion or 0)
        except (TypeError, ValueError):
            continue
        if rec.finished_at:
            finished.append(rec.finished_at.timestamp())
    created_at = run.created_at.timestamp() if run.created_at else None
    duration = (max(finished) - created_at) if finished and created_at is not None else None
    if duration is not None and duration < 0:
        duration = None
    return {"tokens": tokens, "duration": duration}


def _summary(run) -> dict:
    stages = run.stage_map
    done = sum(1 for key, _ in STAGES if key in stages and stages[key].status == "done")
    summary = {
        "id": run.run_id,
        "idea": run.idea,
        "status": run.status,
        "created_at": run.created_at.timestamp() if run.created_at else None,
        "stages_done": done,
        "stages_total": len(STAGES),
        "client_name": run.client_name,
        "note": _note(run.dir),
        "stack": run.stack,
        "stack_title_ar": profile_for(run.stack).title_ar if run.stack else "",
        "pinned": False,   # pins are an ops-page feature, not ported yet
        "archived": False,  # archives are an ops-page feature, not ported yet
    }
    summary.update(_totals(run))
    return summary


def _detail(run) -> dict:
    stages = run.stage_map
    rows = []
    for stage_key, role_key in STAGES:
        rec = stages.get(stage_key)
        role = ROLE_BY_KEY.get(role_key)
        rows.append(
            {
                "key": stage_key,
                "title_ar": STAGE_TITLES_AR[stage_key],
                "role_key": role_key,
                "role_title_ar": role.title_ar if role else role_key,
                "status": rec.status if rec else "pending",
                "summary": rec.summary if rec else "",
                "attempts": rec.attempts if rec else 0,
                "artifact": rec.artifact if rec else None,
                "model": rec.model if rec else "",
                "started_at": rec.started_at.timestamp() if rec and rec.started_at else None,
                "finished_at": rec.finished_at.timestamp() if rec and rec.finished_at else None,
                "tokens_prompt": rec.tokens_prompt if rec else 0,
                "tokens_completion": rec.tokens_completion if rec else 0,
                "duration": (
                    round((rec.finished_at - rec.started_at).total_seconds(), 1)
                    if rec and rec.started_at and rec.finished_at
                    else None
                ),
            }
        )
    files = []
    deliv = run.dir / "deliverable"
    if deliv.exists():
        for path in sorted(deliv.rglob("*")):
            if (
                path.is_file()
                and not path.is_symlink()
                and not (SKIP_PARTS & set(path.parts))
            ):
                files.append(path.relative_to(deliv).as_posix())
    detail = _summary(run)
    detail.update(
        {
            "stages": rows,
            "deliverable": files,
            "report": (run.dir / "09-client-report-ar.md").exists(),
        }
    )
    return detail


def runs_collection(request):
    """GET lists runs, POST starts one - the original API used one URL."""
    if request.method == "POST":
        return runs_start(request)
    return runs_list(request)


@require_GET
def runs_list(request):
    if not request.user.is_authenticated:
        return _denied()
    q = request.GET.get("q", "").strip().lower()
    status_filter = request.GET.get("status", "").strip().lower()
    qs = _runs_for(request.user).prefetch_related("stages")
    if status_filter:
        qs = qs.filter(status=status_filter)
    runs = []
    for run in qs:
        if q and q not in str(run.idea or "").lower() and q not in _note(run.dir).lower():
            continue
        runs.append(_summary(run))
    return _json({"runs": runs})


@require_GET
def run_detail(request, run_id):
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    return _json(_detail(run))


@require_GET
def run_log(request, run_id):
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    return _json({"log": _read_text(run.dir / "00-activity.log")})


@require_GET
def run_file(request, run_id):
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    rel_path = request.GET.get("p", "")
    if run is None or not rel_path:
        return _not_found()
    target = (run.dir / rel_path).resolve()
    if not target.is_relative_to(run.dir.resolve()) or not target.is_file():
        return _not_found()
    try:
        content = target.read_text(encoding="utf-8")
    except (UnicodeDecodeError, ValueError):
        content = BINARY_NOTE
    return _json({"path": rel_path, "content": content})


def _zip_response(paths, root: Path, prefix: str, filename: str) -> HttpResponse:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in paths:
            if path.is_file() and not path.is_symlink() and not (SKIP_PARTS & set(path.parts)):
                zf.write(path, f"{prefix}/{path.relative_to(root).as_posix()}")
    body = buf.getvalue()
    resp = HttpResponse(body, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp["Content-Length"] = str(len(body))
    return resp


@require_GET
def run_export(request, run_id):
    """Zip the whole run folder: artifacts, deliverable, notes."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    return _zip_response(
        sorted(run.dir.rglob("*")), run.dir, run.run_id, f"wukala-{run.run_id}-export.zip"
    )


@require_GET
def run_download(request, run_id):
    """Zip only the deliverable, ready to hand to a client."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    deliv = run.dir / "deliverable"
    if not deliv.exists():
        return _not_found()
    return _zip_response(
        sorted(deliv.rglob("*")), deliv, "deliverable", f"wukala-{run.run_id}-deliverable.zip"
    )


@csrf_exempt
@require_POST
def run_cancel(request, run_id):
    """Ask a running run to stop at the next stage boundary."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    if run.status in ("done", "failed", "canceled"):
        return _json({"error": "التشغيلة مش شغالة دلوقتي"}, code=409)
    run.dir.mkdir(parents=True, exist_ok=True)
    (run.dir / "CANCEL").touch()
    return _json({"canceled": True})


@require_GET
def digest(request):
    if not request.user.is_authenticated:
        return _denied()
    try:
        days = int(request.GET.get("days", "7"))
        md = build_digest(days=days, client=request.GET.get("client", ""))
    except ValueError:
        return _json({"error": "days must be an integer >= 1"}, code=400)
    return _json({"markdown": md, "days": days})


def _config():
    """The same wukala.config.json the pipeline reads; defaults when absent."""
    raw = getattr(settings, "WUKALA_CONFIG", "") or "wukala.config.json"
    return load_config(Path(raw))


@csrf_exempt
@require_POST
def runs_start(request):
    """Start a run: 201 {"id": ...} on success."""
    if not request.user.is_authenticated:
        return _denied()
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return _json({"error": "invalid JSON"}, code=400)
    if not isinstance(data, dict):
        return _json({"error": "invalid JSON"}, code=400)
    idea = str(data.get("idea", "")).strip()
    if not idea:
        return _json({"error": "idea is required"}, code=400)
    try:
        run = start_run_background(
            idea,
            client_name=str(data.get("client_name", "")).strip(),
            stack=str(data.get("stack", "")).strip(),
            owner=request.user if request.user.is_authenticated else None,
        )
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json({"id": run.run_id}, code=201)


@require_GET
def run_live(request, run_id):
    """The stage the model is writing right now, if a run is mid-call."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    live_file = run.dir / "10-live.json"
    if not live_file.exists():
        return _json({"stage": None})
    try:
        return _json(json.loads(live_file.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return _json({"stage": None})


@require_GET
def run_diff(request, run_id):
    """Unified diff between one build attempt and the one before it."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    build_rec = run.stage_map.get("build")
    attempts = build_rec.attempts if build_rec else 0
    try:
        attempt = int(request.GET.get("attempt", "0"))
    except ValueError:
        attempt = 0
    if attempt < 2 or attempt > attempts:
        return _json({"error": "invalid attempt"}, code=400)
    old_dir = run.dir / "snapshots" / f"attempt-{attempt - 1}"
    new_dir = (
        run.dir / "deliverable"
        if attempt == attempts
        else run.dir / "snapshots" / f"attempt-{attempt}"
    )
    if not old_dir.is_dir() or not new_dir.is_dir():
        return _not_found()
    paths = sorted(
        {p.relative_to(old_dir).as_posix() for p in old_dir.rglob("*") if p.is_file()}
        | {p.relative_to(new_dir).as_posix() for p in new_dir.rglob("*") if p.is_file()}
    )
    files = []
    for rel in paths:
        old_text = _read_text(old_dir / rel)
        new_text = _read_text(new_dir / rel)
        if old_text == new_text:
            continue
        diff = list(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
                lineterm="",
                n=2,
            )
        )
        joined = "\n".join(diff)
        if len(joined) > 40000:
            joined = joined[:40000] + "\n... (مقصوص للعرض)"
        files.append({"path": rel, "diff": joined})
    return _json({"attempt": attempt, "previous": attempt - 1, "files": files})


@require_GET
def stats(request):
    """Aggregate stats across the runs this user can see."""
    if not request.user.is_authenticated:
        return _denied()
    total = completed = failed = running = tokens = 0
    durations = []
    for run in _runs_for(request.user).prefetch_related("stages"):
        total += 1
        if run.status == "done":
            completed += 1
        elif run.status == "failed":
            failed += 1
        elif run.status == "running":
            running += 1
        totals = _totals(run)
        tokens += totals["tokens"]
        if run.status == "done" and totals["duration"] is not None:
            durations.append(totals["duration"])
    decided = completed + failed
    return _json(
        {
            "total_runs": total,
            "completed": completed,
            "failed": failed,
            "running": running,
            "success_rate": round(100 * completed / decided) if decided else None,
            "total_tokens": tokens,
            "avg_duration": round(sum(durations) / len(durations), 1) if durations else None,
        }
    )


@require_GET
def health(request):
    """Is the model server reachable, and what models does it offer?"""
    if not request.user.is_authenticated:
        return _denied()
    cfg = _config()
    provider = getattr(settings, "WUKALA_PROVIDER", "openai")
    base_url = getattr(cfg, "base_url", "") or ""
    if provider == "mock" or not base_url:
        return _json({"provider": "mock", "endpoint": None, "reachable": True, "models": []})
    client = OpenAICompatibleClient(
        base_url, api_key=getattr(cfg, "api_key", "") or "", timeout=3
    )
    try:
        models = client.list_models()
    except Exception:  # noqa: BLE001 - unreachable is the answer, not an error
        return _json(
            {"provider": "openai", "endpoint": base_url, "reachable": False, "models": []}
        )
    return _json(
        {"provider": "openai", "endpoint": base_url, "reachable": True, "models": models}
    )


@require_GET
def search(request):
    """Substring search over every run's text artifacts."""
    if not request.user.is_authenticated:
        return _denied()
    q = request.GET.get("q", "")
    try:
        limit = int(request.GET.get("limit", "50"))
        matches = search_artifacts(q, limit=limit)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json({"query": q, "matches": matches})
