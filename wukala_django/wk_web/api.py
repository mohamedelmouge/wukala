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
import shutil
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
from wk_runs import ops
from wk_runs.models import Client, Run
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
        "pinned": bool(run.pinned),
        "archived": bool(run.archived),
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
    # archived runs are hidden by default; ?archived=only shows just those
    archived_mode = request.GET.get("archived", "").strip().lower()
    qs = _runs_for(request.user).prefetch_related("stages")
    if status_filter:
        qs = qs.filter(status=status_filter)
    if archived_mode in ("", "0", "no"):
        qs = qs.filter(archived=False)
    elif archived_mode in ("1", "yes", "only"):
        qs = qs.filter(archived=True)
    runs = []
    for run in qs:
        if q and q not in str(run.idea or "").lower() and q not in _note(run.dir).lower():
            continue
        runs.append(_summary(run))
    runs.sort(key=lambda r: (not r["pinned"], -r["created_at"]))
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
    try:
        target = (run.dir / rel_path).resolve()
        inside = target.is_relative_to(run.dir.resolve())
    except (ValueError, OSError):
        # a null byte or a path the OS refuses raises here; it is a bad
        # request, not a server error (found by the ported security test)
        return _not_found()
    if not inside or not target.is_file():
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
def run_note(request, run_id):
    """Set or clear the note on a run. Empty text removes it."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    data, error = _body(request)
    if error:
        return error
    note = str(data.get("note", "")).strip()[:2000]
    run.dir.mkdir(parents=True, exist_ok=True)
    target = run.dir / "note.txt"
    try:
        if note:
            target.write_text(note, encoding="utf-8")
        else:
            target.unlink(missing_ok=True)
    except OSError:
        return _json({"error": "could not save the note"}, code=500)
    return _json({"ok": True, "note": note})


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


@csrf_exempt
@require_POST
def run_resume(request, run_id):
    """Pick a failed run back up. The original answered 409 for anything that
    is not failed, and that is still the rule."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    if run.status != "failed":
        return _json({"error": "الاستكمال متاح للتشغيلات اللي فشلت بس."}, code=409)
    from wk_runs.services import RunBusy

    try:
        start_run_background(resume_run_id=run.run_id)
    except RunBusy:
        return _json({"error": "التشغيلة دي شغالة بالفعل"}, code=409)
    return _json({"ok": True, "id": run.run_id}, code=202)


@require_GET
def run_suggestions(request, run_id):
    """The reviewer's proposals for this run and where each one stands."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    from wk_runs import suggestions as sugg

    items = sugg.load(run)
    return _json(
        {
            "suggestions": items,
            "approved": len(sugg.approved(items)),
            "approved_file": (Path(run.dir) / sugg.APPROVED_FILE).exists(),
        }
    )


@csrf_exempt
@require_POST
def run_suggestion_decide(request, run_id, suggestion_id):
    """Approve, reject or reset one proposal. Nothing is applied here."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    data, error = _body(request)
    if error:
        return error
    action = str(data.get("action", "")).strip().lower()
    from wk_runs import suggestions as sugg

    if action not in sugg.ACTIONS:
        return _json(
            {"error": "action لازم تكون واحدة من: " + ", ".join(sorted(sugg.ACTIONS))},
            code=400,
        )
    try:
        items = sugg.decide(run, suggestion_id, action)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    if items is None:
        return _json({"error": "مفيش اقتراح بالرقم ده"}, code=404)
    return _json(
        {"ok": True, "suggestions": items, "approved": len(sugg.approved(items))}
    )


@csrf_exempt
@require_POST
def run_followup(request, run_id):
    """Start a follow-up run from the approved changes."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    from wk_runs import suggestions as sugg

    idea = sugg.followup_idea(run)
    if not idea:
        return _json({"error": "مفيش تعديلات موافق عليها تعمل منها جولة جديدة"}, code=409)
    try:
        new_run = start_run_background(
            idea,
            client_name=run.client_name or "",
            client=run.client or "",
            stack=run.stack or "",
            owner=run.owner,
        )
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json({"ok": True, "id": new_run.run_id, "from": run.run_id}, code=201)


@csrf_exempt
@require_POST
def run_delete(request, run_id):
    """Delete a finished run: its row and its folder, as the original's
    /api/runs/<id>/delete did. A run that is still executing is refused."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    if run.status == "running":
        return _json({"error": "التشغيلة شغالة - استناها تخلص أو الغيها الأول."}, code=409)
    run_dir = run.dir
    if run_dir.exists():
        from wk_core.fsutil import rmtree_retry

        try:
            rmtree_retry(run_dir)
        except OSError:
            return _json(
                {"error": "مش قادر أحذف فولدر التشغيلة - يمكن ملف مفتوح فيه."}, code=409
            )
    run.delete()
    return _json({"ok": True, "deleted": True})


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
    raw = _raw_body(request)
    if raw is None:
        return _json({"error": "الجسم أكبر من الحد المسموح"}, code=400)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return _json({"error": "invalid JSON"}, code=400)
    if not isinstance(data, dict):
        return _json({"error": "invalid JSON"}, code=400)
    idea = str(data.get("idea", "")).strip()
    if not idea:
        return _json({"error": "idea is required"}, code=400)
    client_name = str(data.get("client_name", "")).strip()
    client_brief = ""
    client_id = str(data.get("client_id", "")).strip()
    if client_id:
        client = Client.objects.filter(public_id=client_id).first()
        if client is not None:
            client_name, client_brief = ops.client_brief(client)
    try:
        run = start_run_background(
            idea,
            client_name=client_name,
            client=client_brief,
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


def _health_payload(timeout: int = 3) -> dict:
    """{provider, endpoint, reachable, models} - one answer for three pages."""
    cfg = _config()
    provider = getattr(settings, "WUKALA_PROVIDER", "openai")
    base_url = getattr(cfg, "base_url", "") or ""
    if provider == "mock" or not base_url:
        return {"provider": "mock", "endpoint": None, "reachable": True, "models": []}
    client = OpenAICompatibleClient(
        base_url, api_key=getattr(cfg, "api_key", "") or "", timeout=timeout
    )
    try:
        models = client.list_models()
    except Exception:  # noqa: BLE001 - unreachable is the answer, not an error
        return {"provider": "openai", "endpoint": base_url, "reachable": False, "models": []}
    return {"provider": "openai", "endpoint": base_url, "reachable": True, "models": models}


def _config_path() -> Path:
    from wk_core.config import DEFAULT_CONFIG_PATH

    return Path(getattr(settings, "WUKALA_CONFIG", "") or DEFAULT_CONFIG_PATH)


def _write_notifications(clean: dict) -> None:
    """Merge the notifications block into the config file, atomically.

    Every other key is left exactly as it was; a crash while writing cannot
    leave a half-written config because the file is replaced by a rename.
    """
    from wk_core.config import load_config

    path = _config_path()
    try:
        raw = dict(load_config(path).raw) if path.exists() else {}
    except Exception:  # noqa: BLE001 - an unreadable file is replaced, not merged
        raw = {}
    block = dict(raw.get("notifications") or {})
    block.update(clean)
    raw["notifications"] = block
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from wk_core.fsutil import replace_with_retry

    replace_with_retry(tmp, path)


def _write_models_and_roles(models: dict, roles: dict) -> None:
    """Merge the models block and the given role entries into the config.

    The same rule as the webhook: only these two blocks are touched, everything
    else in the file stays byte for byte, and the file is replaced by a rename
    so a crash cannot leave half a config behind. Nothing here can change how
    code gets executed (`run_tests`, `test_runner`, host execution stay out of
    reach), which is why the writer lives here and not in a generic endpoint.
    """
    path = _config_path()
    try:
        # the file's own JSON, not load_config's defaults: writing the merged
        # view back would materialise every default into his file and change
        # keys this page never touched
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, ValueError):
        raw = {}
    if models:
        block = dict(raw.get("models") or {})
        block.update(models)
        raw["models"] = block
    if roles:
        block = dict(raw.get("roles") or {})
        for key, value in roles.items():
            entry = dict(block.get(key) or {})
            entry.update(value)
            block[key] = entry
        raw["roles"] = block
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from wk_core.fsutil import replace_with_retry

    replace_with_retry(tmp, path)


def config_write(request):
    """The one writable field: the notification webhook."""
    from urllib.parse import urlparse

    from wk_core.notify import validate_notifications

    from wk_runs.models import ConfigChange

    if not request.user.is_superuser:
        return _json({"error": "superuser only"}, code=403)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return _json({"error": "bad json"}, code=400)
    if not isinstance(data, dict) or set(data) != {"notifications"}:
        return _json(
            {
                "error": "الإعداد ده مش قابل للتعديل من الويب — "
                "الوحيد القابل للتعديل هو notifications"
            },
            code=400,
        )
    clean, error = validate_notifications(data["notifications"])
    if error:
        return _json({"error": error}, code=400)
    _write_notifications(clean)
    host = urlparse(clean.get("webhook_url") or "").hostname or "-"
    ConfigChange.objects.create(
        user=request.user,
        key="notifications",
        summary=f"webhook -> {host} ({clean.get('webhook_url') or 'اتشال'})",
    )
    return _json({"ok": True, "notifications": clean})


@require_GET
def health(request):
    """Is the model server reachable, and what models does it offer?"""
    if not request.user.is_authenticated:
        return _denied()
    return _json(_health_payload())


@require_GET
def search(request):
    """Substring search over every run's text artifacts."""
    if not request.user.is_authenticated:
        return _denied()
    q = request.GET.get("q", "")
    archived = request.GET.get("archived", "").strip().lower() in ("1", "yes", "only")
    try:
        limit = int(request.GET.get("limit", "50"))
        matches = search_artifacts(q, limit=limit, include_archived=archived)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json({"query": q, "matches": matches})


# -- pins and archives ------------------------------------------------------


@csrf_exempt
@require_POST
def run_pin(request, run_id):
    """Pin or unpin a run; the list puts pinned runs first."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    return _json({"pinned": ops.toggle_pin(run)})


@csrf_exempt
@require_POST
def run_archive(request, run_id):
    """Archive or unarchive a run; archived runs leave the default list."""
    if not request.user.is_authenticated:
        return _denied()
    run = _get_run(request, run_id)
    if run is None:
        return _not_found()
    return _json({"archived": ops.toggle_archive(run)})


# -- clients ----------------------------------------------------------------


def _raw_body(request):
    """request.body, or None when it is over Django's upload limit.

    Django raises RequestDataTooBig when the body passes
    DATA_UPLOAD_MAX_MEMORY_SIZE, and left alone that comes back as an HTML 400
    page - which a JSON client cannot parse. The API answers JSON for every
    other refusal, so it answers JSON for this one too.
    """
    from django.core.exceptions import RequestDataTooBig

    try:
        return request.body
    except RequestDataTooBig:
        return None


def _body(request):
    """(data, error_response). A JSON object is required, as before."""
    raw = _raw_body(request)
    if raw is None:
        return None, _json({"error": "الجسم أكبر من الحد المسموح"}, code=400)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return None, _json({"error": "invalid JSON"}, code=400)
    if not isinstance(data, dict):
        return None, _json({"error": "invalid JSON"}, code=400)
    return data, None


def clients_collection(request):
    """GET lists clients, POST creates or updates one - one URL, as before."""
    if request.method == "POST":
        return clients_save(request)
    return clients_list(request)


@require_GET
def clients_list(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json({"clients": [ops.client_dict(c) for c in ops.list_clients()]})


@csrf_exempt
@require_POST
def clients_save(request):
    if not request.user.is_authenticated:
        return _denied()
    data, error = _body(request)
    if error:
        return error
    try:
        client = ops.save_client(data)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json(ops.client_dict(client), code=201)


@csrf_exempt
@require_POST
def clients_delete(request, client_id):
    if not request.user.is_authenticated:
        return _denied()
    if not ops.delete_client(client_id):
        return _not_found()
    return _json({"ok": True})


# -- ideas inbox ------------------------------------------------------------


def ideas_collection(request):
    """GET lists the inbox, POST adds an idea - one URL, as before."""
    if request.method == "POST":
        return ideas_add(request)
    return ideas_list(request)


@require_GET
def ideas_list(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json({"ideas": [ops.idea_dict(i) for i in ops.list_ideas()]})


@csrf_exempt
@require_POST
def ideas_add(request):
    if not request.user.is_authenticated:
        return _denied()
    data, error = _body(request)
    if error:
        return error
    try:
        idea = ops.add_idea(data, owner=request.user)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json(ops.idea_dict(idea), code=201)


@csrf_exempt
@require_POST
def ideas_delete(request, idea_id):
    if not request.user.is_authenticated:
        return _denied()
    if not ops.delete_idea(idea_id):
        return _not_found()
    return _json({"ok": True})


@csrf_exempt
@require_POST
def ideas_start(request, idea_id):
    if not request.user.is_authenticated:
        return _denied()
    run = ops.start_idea(idea_id, owner=request.user)
    if run is None:
        return _json({"error": "idea not found or already started"}, code=409)
    return _json({"ok": True, "id": run.run_id})


# -- the run queue ----------------------------------------------------------


def queue_collection(request):
    """GET lists the queue, POST enqueues - one URL, as before."""
    if request.method == "POST":
        return queue_add(request)
    return queue_list(request)


@require_GET
def queue_list(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json({"queue": [ops.queue_dict(i) for i in ops.list_queue()]})


@csrf_exempt
@require_POST
def queue_add(request):
    if not request.user.is_authenticated:
        return _denied()
    data, error = _body(request)
    if error:
        return error
    try:
        item = ops.enqueue(data, owner=request.user)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json(ops.queue_dict(item), code=201)


@csrf_exempt
@require_POST
def queue_delete(request, qid):
    if not request.user.is_authenticated:
        return _denied()
    if not ops.dequeue(qid):
        return _json({"error": "not queued anymore"}, code=409)
    return _json({"ok": True})


# -- schedules --------------------------------------------------------------


def schedules_collection(request):
    """GET lists schedules, POST adds one - one URL, as before."""
    if request.method == "POST":
        return schedules_save(request)
    return schedules_list(request)


@require_GET
def schedules_list(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json({"schedules": [ops.schedule_dict(s) for s in ops.list_schedules()]})


@csrf_exempt
@require_POST
def schedules_save(request):
    if not request.user.is_authenticated:
        return _denied()
    data, error = _body(request)
    if error:
        return error
    try:
        schedule = ops.save_schedule(data, owner=request.user)
    except ValueError as exc:
        return _json({"error": str(exc)}, code=400)
    return _json(ops.schedule_dict(schedule), code=201)


@csrf_exempt
@require_POST
def schedules_delete(request, sid):
    if not request.user.is_authenticated:
        return _denied()
    if not ops.delete_schedule(sid):
        return _not_found()
    return _json({"ok": True})


def _doctor_payload() -> dict:
    """Local pre-flight checks: endpoint, storage, workload.

    The original's `_doctor`. Nothing here writes anything: it probes the runs
    folder with a temporary file and counts what is waiting.
    """
    import shutil

    from wk_runs.models import QueueItem, Schedule

    health = _health_payload(timeout=5)
    runs_dir = Path(settings.WUKALA_RUNS_DIR)
    runs_dir.mkdir(parents=True, exist_ok=True)
    writable = False
    probe = runs_dir / ".doctor-probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError:
        pass
    try:
        free_mb = int(shutil.disk_usage(runs_dir).free / (1024 * 1024))
    except OSError:
        free_mb = -1
    return {
        "provider": health["provider"],
        "endpoint": health["endpoint"],
        "reachable": health["reachable"],
        "models_count": len(health["models"]),
        "runs_dir": str(runs_dir),
        "runs_dir_writable": writable,
        "disk_free_mb": free_mb,
        "queued": QueueItem.objects.filter(status="queued").count(),
        "schedules_active": Schedule.objects.filter(enabled=True).count(),
    }


@require_GET
def doctor(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json(_doctor_payload())


def _onboarding_payload() -> dict:
    """The first-run checklist with live status. Purely informational."""
    from wk_core.config import DEFAULT_CONFIG_PATH

    from wk_runs.models import Client

    cfg = _config()
    cfg_path = Path(getattr(settings, "WUKALA_CONFIG", "") or DEFAULT_CONFIG_PATH)
    config_file = cfg_path.exists()

    demo = getattr(settings, "WUKALA_PROVIDER", "openai") == "mock"
    health = _health_payload(timeout=5)
    reachable = health["reachable"]
    served_models = health["models"]

    default_model = str((cfg.raw.get("models") or {}).get("default", ""))
    if demo:
        endpoint_hint = "وضع تجريبي (mock) — وصّل Ollama من الإعدادات لما تجهز"
        model_ready = True
        model_hint = "الوضع التجريبي مش محتاج موديلات"
    elif reachable:
        endpoint_hint = "متصل بسيرفر الموديلات"
        model_ready = default_model in served_models
        model_hint = (
            f"الموديل {default_model} جاهز"
            if model_ready
            else f"نزّل الموديل: ollama pull {default_model or '<model>'}"
        )
    else:
        endpoint_hint = "سيرفر الموديلات مش متوصل — شغّل Ollama، أو صحّح base_url من الإعدادات"
        model_ready = False
        model_hint = "وصّل الاتصال الأول، وبعدها نزّل الموديل"

    first_run = Run.objects.exists()
    first_done = Run.objects.filter(status="done").exists()
    steps = [
        {
            "key": "config",
            "label": "ملف الإعدادات",
            "done": config_file,
            "hint": "شغّل wukala init من الترمينال — بيكشف Ollama ويكتب الكونفيج بإعدادات آمنة",
        },
        {"key": "endpoint", "label": "الاتصال بالموديل", "done": reachable, "hint": endpoint_hint},
        {"key": "model", "label": "موديل متنزّل", "done": model_ready, "hint": model_hint},
        {
            "key": "first_run",
            "label": "أول تشغيلة",
            "done": first_run,
            "hint": "اكتب فكرة في اللوحة فوق وسيب الشركة تشتغل",
        },
        {
            "key": "first_done",
            "label": "أول تسليم ناجح",
            "done": first_done,
            "hint": "استنى السبرينت يكمّل — التقرير بيطلع في صفحة التشغيلة",
        },
        {
            "key": "first_client",
            "label": "أول عميل",
            "done": Client.objects.exists(),
            "hint": "ضيف عميل من الإعدادات عشان التقارير تتوجه باسمه",
        },
    ]
    done_count = sum(1 for step in steps if step["done"])
    return {
        "steps": steps,
        "done_count": done_count,
        "total": len(steps),
        "all_done": done_count == len(steps),
        "demo": demo,
    }


@require_GET
def onboarding(request):
    if not request.user.is_authenticated:
        return _denied()
    return _json(_onboarding_payload())


@csrf_exempt
def config_view(request):
    """What the company is configured to do.

    Everything here is read-only except one field: the notification webhook,
    which the user asked to be able to set from the page. Mohamed's rule still
    holds - a web form must never be able to change how code gets executed, so
    `run_tests` is reported, not set, and any POST that mentions anything but
    notifications is refused whole.

    Setting a webhook points an outbound channel somewhere, so it is superuser
    only (the middleware already enforces that for this path), the value is
    validated before it is written, and every accepted change is recorded in
    ConfigChange with who made it and which host it points at.
    """
    if not request.user.is_authenticated:
        return _denied()
    if request.method == "POST":
        return config_write(request)
    if request.method != "GET":
        return _json({"error": "method not allowed"}, code=405)

    from wk_core.config import int_setting

    cfg = _config()
    raw = cfg.raw or {}
    pipe = raw.get("pipeline") or {}
    return _json(
        {
            "models": raw.get("models", {}),
            "roles": {
                key: {"model": (role or {}).get("model", "default")}
                for key, role in (raw.get("roles") or {}).items()
            },
            "endpoint": {"base_url": cfg.base_url},
            "pipeline_readonly": {
                "run_tests": bool(pipe.get("run_tests", False)),
                "test_runner": pipe.get("test_runner", "none"),
                "dev_count": int_setting(pipe, "dev_count", 1, minimum=1),
            },
            "notifications": {
                "webhook_url": str((raw.get("notifications") or {}).get("webhook_url") or ""),
                "webhook_events": list(
                    (raw.get("notifications") or {}).get("webhook_events")
                    or ["done", "failed"]
                ),
            },
            "config_changes": _recent_config_changes(),
            "path": str(getattr(cfg, "path", "") or ""),
        }
    )


def _recent_config_changes(limit: int = 5) -> list:
    """Who changed the webhook last, and where to. Newest first."""
    from wk_runs.models import ConfigChange

    return [
        {
            "at": c.at.isoformat(),
            "user": getattr(c.user, "username", "") if c.user else "",
            "key": c.key,
            "summary": c.summary,
        }
        for c in ConfigChange.objects.select_related("user")[:limit]
    ]
