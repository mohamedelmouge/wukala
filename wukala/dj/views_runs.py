"""Django views for the runs API group. Ported from web.py (D3).

Response shapes match the legacy stdlib server exactly, so the React
dashboard works unchanged against either backend.
"""
from __future__ import annotations

import difflib
import io
import json
import zipfile

from django.http import HttpResponse, JsonResponse

from ..state import RunState, list_runs
from ..web import _read_text, _run_detail, _run_note, _run_summary
from .context import CTX


def _load_state(run_id: str):
    if not run_id or "/" in run_id or ".." in run_id:
        return None
    run_dir = CTX.ops.runs_root / run_id
    if not (run_dir / "state.json").exists():
        return None
    return RunState.load(run_dir)


def _not_found():
    return JsonResponse({"error": "not found"}, status=404)


def _json_body(request):
    try:
        raw = request.body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        return json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return None


def runs_collection(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        idea = str(data.get("idea", "")).strip()
        if not idea:
            return JsonResponse({"error": "idea is required"}, status=400)
        client_name, client_brief = "", ""
        client_id = str(data.get("client_id", "")).strip()
        if client_id:
            client_name, client_brief = ops.client_brief(client_id)
        try:
            run_id = ops.start_run(
                idea,
                client_name=client_name,
                client=client_brief,
                stack=str(data.get("stack", "")).strip(),
            )
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        if not run_id:
            return JsonResponse({"error": "could not start the run"}, status=500)
        return JsonResponse({"id": run_id}, status=201)

    q = request.GET.get("q", "").strip().lower()
    status_filter = request.GET.get("status", "").strip().lower()
    archived_mode = request.GET.get("archived", "").strip().lower()
    archived_ids = set(ops.list_archives())
    runs = []
    for run_id in list_runs(ops.runs_root):
        state = _load_state(run_id)
        if not state:
            continue
        is_archived = run_id in archived_ids
        if archived_mode in ("", "0", "no") and is_archived:
            continue
        if archived_mode in ("1", "yes", "only") and not is_archived:
            continue
        if status_filter and state.status != status_filter:
            continue
        if q and q not in state.idea.lower() and q not in _run_note(state.dir).lower():
            continue
        runs.append(_run_summary(state))
    pins = set(ops.list_pins())
    for summary in runs:
        summary["pinned"] = summary["id"] in pins
        summary["archived"] = summary["id"] in archived_ids
    runs.sort(key=lambda r: (not r["pinned"]))
    return JsonResponse({"runs": runs})


def run_detail(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    try:  # best-effort: keep the admin mirror (M85) warm on reads
        from .runsdb.sync import sync_run

        sync_run(state)
    except Exception:
        pass  # the files stay canonical; a missing DB never breaks the API
    return JsonResponse(_run_detail(state))


def run_live(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    live_file = state.dir / "10-live.json"
    if not live_file.exists():
        return JsonResponse({"stage": None})
    try:
        data = json.loads(live_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return JsonResponse({"stage": None})
    return JsonResponse(data)


def run_diff(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    build_rec = state.stages.get("build")
    attempts = build_rec.attempts if build_rec else 0
    try:
        attempt = int(request.GET.get("attempt", ""))
    except ValueError:
        attempt = 0
    if attempt < 2 or attempt > attempts:
        return JsonResponse({"error": "invalid attempt"}, status=400)
    old_dir = state.dir / "snapshots" / f"attempt-{attempt - 1}"
    new_dir = (
        state.dir / "deliverable"
        if attempt == attempts
        else state.dir / "snapshots" / f"attempt-{attempt}"
    )
    if not old_dir.is_dir() or not new_dir.is_dir():
        return _not_found()
    files = []
    paths = sorted(
        {str(f.relative_to(old_dir)) for f in old_dir.rglob("*") if f.is_file()}
        | {str(f.relative_to(new_dir)) for f in new_dir.rglob("*") if f.is_file()}
    )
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
    return JsonResponse({"attempt": attempt, "previous": attempt - 1, "files": files})


def _zip_response(body: bytes, filename: str) -> HttpResponse:
    resp = HttpResponse(body, content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def run_download(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    deliv = state.dir / "deliverable"
    if not deliv.exists():
        return _not_found()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(deliv.rglob("*")):
            if (
                path.is_file() and not path.is_symlink()
                and "__pycache__" not in path.parts
                and ".pytest_cache" not in path.parts
            ):
                zf.write(path, f"deliverable/{path.relative_to(deliv).as_posix()}")
    return _zip_response(buf.getvalue(), f"wukala-{run_id}-deliverable.zip")


def run_export(request, run_id: str):
    """Zip the whole run folder: artifacts, deliverable, state, notes."""
    state = _load_state(run_id)
    if not state:
        return _not_found()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(state.dir.rglob("*")):
            if (
                path.is_file() and not path.is_symlink()
                and "__pycache__" not in path.parts
                and ".pytest_cache" not in path.parts
            ):
                zf.write(path, f"{run_id}/{path.relative_to(state.dir).as_posix()}")
    return _zip_response(buf.getvalue(), f"wukala-{run_id}-export.zip")


def run_log(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    log_path = state.dir / "00-activity.log"
    text = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    return JsonResponse({"log": text})


def run_file(request, run_id: str):
    state = _load_state(run_id)
    rel_path = request.GET.get("p", "")
    if not state or not rel_path:
        return _not_found()
    try:
        target = (state.dir / rel_path).resolve()
        inside = target.is_relative_to(state.dir.resolve())
    except (ValueError, OSError):
        return _not_found()
    if not inside or not target.is_file():
        return _not_found()
    try:
        content = target.read_text(encoding="utf-8")
    except (UnicodeDecodeError, ValueError):
        content = "(ملف ثنائي مش بيتعرض هنا)"
    return JsonResponse({"path": rel_path, "content": content})


def run_resume(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    if not CTX.ops.resume_run(run_id):
        return JsonResponse(
            {"error": "only a failed, inactive run can be resumed"}, status=409
        )
    return JsonResponse({"ok": True, "id": run_id})


def run_note(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    data = _json_body(request)
    if data is None:
        return JsonResponse({"error": "invalid JSON"}, status=400)
    note = str(data.get("note", "")).strip()[:2000]
    try:
        if note:
            (state.dir / "note.txt").write_text(note, encoding="utf-8")
        else:
            (state.dir / "note.txt").unlink(missing_ok=True)
    except OSError:
        return JsonResponse({"error": "could not save the note"}, status=500)
    return JsonResponse({"ok": True, "note": note})


def run_cancel(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    if not CTX.ops.cancel_run(run_id):
        return JsonResponse({"error": "run is not active"}, status=409)
    return JsonResponse({"ok": True})


def run_pin(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    return JsonResponse({"pinned": CTX.ops.toggle_pin(run_id)})


def run_archive(request, run_id: str):
    state = _load_state(run_id)
    if not state:
        return _not_found()
    return JsonResponse({"archived": CTX.ops.toggle_archive(run_id)})


def run_delete(request, run_id: str):
    if not CTX.ops.delete_run(run_id):
        return JsonResponse({"error": "cannot delete this run"}, status=409)
    return JsonResponse({"ok": True})
