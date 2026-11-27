"""Django views for config, doctor, onboarding, stats, search, digest (D5).

Same shapes as the legacy server. The pipeline config section (test
execution, security flags) stays NOT writable through the API - that is a
security posture decision, not an implementation detail.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from django.http import JsonResponse

from ..config import DEFAULT_CONFIG_PATH
from ..llm import OpenAICompatibleClient
from ..state import list_runs
from ..web import _aggregate_stats
from .context import CTX
from .views_runs import _json_body, _load_state


def config_view(request):
    ops = CTX.ops
    if request.method == "POST":
        data = _json_body(request)
        if data is None:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        try:
            ops.update_config(data)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse({"ok": True})
    raw = ops.config.raw
    pipe = raw.get("pipeline", {})
    return JsonResponse(
        {
            "models": raw.get("models", {}),
            "roles": {
                key: {"model": (cfg or {}).get("model", "default")}
                for key, cfg in raw.get("roles", {}).items()
            },
            "endpoint": {"base_url": ops.config.base_url},
            "pipeline_readonly": {
                "run_tests": bool(pipe.get("run_tests", False)),
                "test_runner": pipe.get("test_runner", "none"),
                "dev_count": int(pipe.get("dev_count", 1)),
            },
            "notifications": {
                "webhook_url": str(
                    (raw.get("notifications") or {}).get("webhook_url", "")
                ),
                "webhook_events": (raw.get("notifications") or {}).get(
                    "webhook_events", ["done", "failed"]
                ),
            },
            "path": str(ops.config.path or ""),
        }
    )


def doctor(request):
    """Local pre-flight checks: endpoint, models, storage, workload."""
    ops = CTX.ops
    health = {"provider": ops.provider, "endpoint": None, "reachable": True, "models": []}
    if ops.provider != "mock":
        client = OpenAICompatibleClient(
            ops.config.base_url, api_key=ops.config.api_key, timeout=5
        )
        try:
            models = client.list_models()
            health = {
                "provider": "openai",
                "endpoint": ops.config.base_url,
                "reachable": True,
                "models": models,
            }
        except Exception:
            health = {
                "provider": "openai",
                "endpoint": ops.config.base_url,
                "reachable": False,
                "models": [],
            }
    ops.runs_root.mkdir(parents=True, exist_ok=True)
    writable = False
    probe = ops.runs_root / ".doctor-probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError:
        pass
    try:
        free_mb = int(shutil.disk_usage(ops.runs_root).free / (1024 * 1024))
    except OSError:
        free_mb = -1
    queued = sum(1 for i in ops.list_queue() if i.get("status") == "queued")
    active_schedules = sum(1 for s in ops.list_schedules() if s.get("enabled"))
    return JsonResponse(
        {
            "provider": health["provider"],
            "endpoint": health["endpoint"],
            "reachable": health["reachable"],
            "models_count": len(health["models"]),
            "runs_dir": str(ops.runs_root),
            "runs_dir_writable": writable,
            "disk_free_mb": free_mb,
            "queued": queued,
            "schedules_active": active_schedules,
        }
    )


def onboarding(request):
    """First-run checklist with live status. Purely informational."""
    ops = CTX.ops
    cfg_path = Path(ops.config.path or DEFAULT_CONFIG_PATH)
    config_file = cfg_path.exists()

    demo = ops.provider == "mock"
    reachable = True
    served_models = []
    if not demo:
        client = OpenAICompatibleClient(
            ops.config.base_url, api_key=ops.config.api_key, timeout=5
        )
        try:
            served_models = client.list_models()
        except Exception:
            reachable = False

    default_model = str(ops.config.raw.get("models", {}).get("default", ""))
    if demo:
        endpoint_hint = "وضع تجريبي (mock) — وصّل Ollama من الإعدادات لما تجهز"
    elif reachable:
        endpoint_hint = "متصل بسيرفر الموديلات"
    else:
        endpoint_hint = "سيرفر الموديلات مش متوصل — شغّل Ollama، أو صحّح base_url من الإعدادات"

    if demo:
        model_ready = True
        model_hint = "الوضع التجريبي مش محتاج موديلات"
    elif not reachable:
        model_ready = False
        model_hint = "وصّل الاتصال الأول، وبعدها نزّل الموديل"
    elif default_model in served_models:
        model_ready = True
        model_hint = f"الموديل {default_model} جاهز"
    else:
        model_ready = False
        model_hint = f"نزّل الموديل: ollama pull {default_model or '<model>'}"

    first_run = False
    first_done = False
    for run_id in list_runs(ops.runs_root):
        state = _load_state(run_id)
        if not state:
            continue
        first_run = True
        if state.status == "done":
            first_done = True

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
            "done": len(ops.list_clients()) > 0,
            "hint": "ضيف عميل من الإعدادات عشان التقارير تتوجه باسمه",
        },
    ]
    done_count = sum(1 for s in steps if s["done"])
    return JsonResponse(
        {
            "steps": steps,
            "done_count": done_count,
            "total": len(steps),
            "all_done": done_count == len(steps),
            "demo": demo,
        }
    )


def stats(request):
    return JsonResponse(_aggregate_stats(CTX.ops.runs_root))


def search(request):
    from ..search import search_artifacts

    q = request.GET.get("q", "")
    try:
        limit = int(request.GET.get("limit", "50"))
        matches = search_artifacts(CTX.ops.runs_root, q, limit=limit)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"query": q, "matches": matches})


def digest(request):
    from ..digest import build_digest

    try:
        days = int(request.GET.get("days", "7"))
        md = build_digest(
            CTX.ops.runs_root,
            days=days,
            client=request.GET.get("client", ""),
        )
    except ValueError:
        return JsonResponse({"error": "days must be an integer >= 1"}, status=400)
    return JsonResponse({"markdown": md, "days": days})
